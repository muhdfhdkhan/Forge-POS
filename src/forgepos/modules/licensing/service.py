"""Hardware-bound activation with e-mailed one-time codes.

How it works (deliberately simple for the owner):

* On the very first launch on a computer, ForgePOS registers silently. It writes
  a hidden signed marker (``.forgepos-install``) into the program folder and a
  hidden signed activation record (``.forgepos.lic``) into the per-user data
  folder. The record is bound to a machine fingerprint built from several
  Windows identifiers (MachineGuid, system-volume serial, computer name, MAC),
  so it stops working when the program folder is copied to another computer.
* The program folder also carries a signed ``activation_config.json`` with the
  owner's e-mail and Gmail delivery settings (set in Settings > Security &
  Activation). A copied install can therefore still e-mail a one-time code to
  the owner without any manual setup on the new computer.
* When the program folder is copied to another computer, the marker is present
  but the matching hardware-bound record is missing (or belongs to different
  hardware). ForgePOS then shows the activation screen instead of the login:
  "Send OTP" e-mails a 6-digit code to the owner's Gmail address and entering
  that code writes a new record for this computer.

Limits are on purpose: this is an access-control measure that stops casual
copying, not absolute anti-copy protection. The signing keys ship with the
program, and someone who deletes the marker on a *fresh* folder can register
again. ForgePOS must also be able to reach the internet (smtp.gmail.com) to
send codes.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import secrets
import smtplib
import ssl
import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from typing import Callable

from forgepos.config import paths
from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError
from forgepos.core.security import (
    deobfuscate_secret,
    generate_otp,
    generate_salt,
    hash_password,
    obfuscate_secret,
    sign_text,
    verify_password,
    verify_signature,
)
from forgepos.modules.auth.permissions import require_permission
from forgepos.modules.settings.service import SettingsService

PRODUCT = "forgepos"
OTP_DIGITS = 6
OTP_TTL_MINUTES = 10
OTP_MAX_ATTEMPTS = 5
OTP_RESEND_SECONDS = 60

MISSING_CONFIG_MESSAGE = (
    "Activation e-mail is not set up for this copy of ForgePOS. On the original "
    "computer open Settings > Security & Activation, save the owner's Gmail address "
    "and Gmail App Password, then copy activation_config.json into this program folder."
)

# Signing keys for the local activation files (marker, record, config, OTP).
# These ship with the app; see the module docstring for the honest security scope.
_RECORD_KEY = hashlib.sha256(b"ForgePOS activation files signing key v1").digest()
_FINGERPRINT_KEY = hashlib.sha256(b"ForgePOS machine fingerprint key v1").digest()

Sender = Callable[[dict[str, object], str, str, str], None]


# ---------------------------------------------------------------------------
# Machine fingerprint
# ---------------------------------------------------------------------------
def _windows_machine_guid() -> str:
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Cryptography",
            0,
            winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0),
        ) as key:
            value, _ = winreg.QueryValueEx(key, "MachineGuid")
            return str(value).strip()
    except Exception:
        return ""


def _system_volume_serial() -> str:
    try:
        import ctypes

        serial = ctypes.c_ulong(0)
        root = os.environ.get("SystemDrive", "C:") + "\\"
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            root, None, 0, ctypes.byref(serial), None, None, None, 0
        )
        return f"{serial.value:08X}" if ok else ""
    except Exception:
        return ""


def machine_components() -> list[str]:
    """Return the identifiers hashed into the machine fingerprint."""
    override = os.environ.get("FORGEPOS_MACHINE_ID")
    if override and override.strip():
        return [override.strip()]
    parts = [
        _windows_machine_guid(),
        _system_volume_serial(),
        os.environ.get("COMPUTERNAME") or platform.node(),
        str(uuid.getnode()),
    ]
    return [part for part in parts if part] or ["unknown-machine"]


def machine_fingerprint() -> str:
    """Return the stable 64-character hex fingerprint of this computer."""
    return sign_text("|".join(machine_components()), _FINGERPRINT_KEY)


def machine_name() -> str:
    return os.environ.get("COMPUTERNAME") or platform.node() or "this computer"


def mask_email(email: str) -> str:
    """Hide most of an e-mail address for display: ``ow***@gmail.com``."""
    text = (email or "").strip()
    if "@" not in text:
        return "***"
    local, domain = text.split("@", 1)
    if len(local) <= 2:
        shown = local[:1] + "***"
    else:
        shown = local[:2] + "***"
    return f"{shown}@{domain}"


# ---------------------------------------------------------------------------
# Signed JSON files
# ---------------------------------------------------------------------------
def _canonical(payload: object) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _hide_file(path: Path) -> None:
    """Mark a file hidden on Windows so the record does not sit in plain sight."""
    try:
        if os.name == "nt":
            import ctypes

            attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
            if attrs != -1:
                ctypes.windll.kernel32.SetFileAttributesW(str(path), attrs | 0x02)
    except Exception:
        pass


def _seal(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    envelope = {"v": 1, "data": payload, "sig": sign_text(_canonical(payload), _RECORD_KEY)}
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(envelope, ensure_ascii=False), encoding="utf-8")
    paths.unhide_file(path)  # Windows cannot replace a hidden file in place
    os.replace(temp, path)


def _unseal(path: Path) -> dict[str, object] | None:
    """Return the signed payload of ``path`` or None when missing/tampered."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    data, signature = raw.get("data"), raw.get("sig")
    if not isinstance(data, dict) or not isinstance(signature, str):
        return None
    if not verify_signature(_canonical(data), signature, _RECORD_KEY):
        return None
    if data.get("product") != PRODUCT:
        return None
    return data


SMTP_AUTH_HELP = (
    "Gmail rejected the sign-in. Use the 16-character Google App Password "
    "(not the normal Gmail password) and make sure 2-Step Verification is turned on "
    "for the Gmail account, then save a fresh App Password."
)


def _smtp_login(smtp: smtplib.SMTP, username: str, password: str) -> None:
    """Log in with a readable message when Gmail rejects the credentials.

    smtplib tries AUTH PLAIN and then AUTH LOGIN; after a 535 rejection Gmail
    often closes the connection during the second attempt, which would hide the
    real reason behind "Connection unexpectedly closed". Map both outcomes to
    the same actionable App Password hint.
    """
    try:
        smtp.login(username, password)
    except (smtplib.SMTPAuthenticationError, smtplib.SMTPServerDisconnected) as exc:
        raise ForgeError(f"Could not send e-mail: {SMTP_AUTH_HELP}") from exc


def _smtp_send(config: dict[str, object], to_email: str, subject: str, body: str) -> None:
    """Default sender: Gmail-style SMTP with STARTTLS (port 465 uses SSL)."""
    host = str(config.get("host") or "smtp.gmail.com").strip()
    try:
        port = int(config.get("port") or 587)
    except (TypeError, ValueError):
        port = 587
    username = str(config.get("username") or "").strip()
    password = str(config.get("password") or "").replace(" ", "")  # app passwords are shown with spaces

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = f"ForgePOS <{username or to_email}>"
    message["To"] = to_email
    message.set_content(body)

    context = ssl.create_default_context()
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=20, context=context) as smtp:
                _smtp_login(smtp, username, password)
                smtp.send_message(message)
        else:
            with smtplib.SMTP(host, port, timeout=20) as smtp:
                smtp.ehlo()
                smtp.starttls(context=context)
                smtp.ehlo()
                _smtp_login(smtp, username, password)
                smtp.send_message(message)
    except ForgeError:
        raise
    except (OSError, smtplib.SMTPException) as exc:
        raise ForgeError(f"Could not send e-mail: {exc}") from exc


# ---------------------------------------------------------------------------
# Status view
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class LicenseStatus:
    activated: bool
    needs_activation: bool
    machine_name: str
    computer_id: str
    install_id: str
    activated_at: str
    method: str
    owner_email_masked: str
    activation_email_ready: bool

    @property
    def method_label(self) -> str:
        if self.method == "otp":
            return "Activated with an e-mail code"
        if self.method == "first_run":
            return "First install on this computer"
        return ""


class LicenseService:
    """First-run registration, OTP activation and mail-delivery settings sync."""

    def __init__(
        self,
        db: Database,
        audit: AuditRepository | None = None,
        settings: SettingsService | None = None,
        sender: Sender | None = None,
    ) -> None:
        self._db = db
        self._audit = audit or AuditRepository(db)
        self._settings = settings or SettingsService(db, self._audit)
        self._sender: Sender = sender or _smtp_send

    # ------------------------------------------------------------- file helpers
    def _read_marker(self) -> dict[str, object] | None:
        return _unseal(paths.install_marker_path())

    def _read_record(self) -> dict[str, object] | None:
        return _unseal(paths.activation_record_path())

    def _read_config(self) -> dict[str, object] | None:
        config = _unseal(paths.activation_config_path())
        if not config:
            return None
        if not all(config.get(key) for key in ("owner_email", "username", "password")):
            return None
        return config

    def _read_otp(self) -> dict[str, object] | None:
        return _unseal(paths.otp_record_path())

    def _clear_pending_otp(self) -> None:
        try:
            paths.remove_file(paths.otp_record_path())
        except OSError:
            pass

    def _write_marker(self, install_id: str | None = None) -> str:
        marker_id = install_id or secrets.token_hex(8)
        payload = {
            "product": PRODUCT,
            "kind": "install-marker",
            "install_id": marker_id,
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }
        target = paths.install_marker_path()
        _seal(target, payload)
        _hide_file(target)
        return marker_id

    def _write_record(self, install_id: str, *, method: str) -> dict[str, object]:
        payload = {
            "product": PRODUCT,
            "kind": "activation-record",
            "fingerprint": machine_fingerprint(),
            "install_id": install_id,
            "machine_name": machine_name(),
            "activated_at": datetime.now().isoformat(timespec="seconds"),
            "method": method,
        }
        target = paths.activation_record_path()
        _seal(target, payload)
        _hide_file(target)
        return payload

    # ------------------------------------------------------------- registration
    def needs_activation(self) -> bool:
        """Return True when this computer must pass e-mail OTP activation.

        On a genuine first run (no install marker, no carried activation config
        and no record for this hardware) the computer is registered silently
        and False is returned. A copied program folder carries the marker, so
        on any other computer the record is missing or bound to other hardware
        and True is returned.
        """
        marker_path = paths.install_marker_path()
        config_path = paths.activation_config_path()
        record = self._read_record()
        marker = self._read_marker()
        marker_exists = marker_path.exists()
        config_exists = config_path.exists()

        if record is not None and record.get("fingerprint") == machine_fingerprint():
            if marker is not None and marker.get("install_id") == record.get("install_id"):
                return False
            if not marker_exists:
                # Same computer, marker removed: restore it from the record.
                self._write_marker(str(record.get("install_id") or ""))
                return False
            return True  # marker tampered with or belongs to a different install

        if marker is None and not marker_exists and not config_exists:
            self._register_first_run()
            return False
        return True

    def _register_first_run(self) -> None:
        install_id = self._write_marker()
        self._write_record(install_id, method="first_run")
        self._safe_audit(
            "activation.registered", detail=f"computer={machine_name()}, method=first_run"
        )

    def _safe_audit(
        self,
        action: str,
        *,
        detail: str | None = None,
        actor: object | None = None,
    ) -> None:
        try:
            self._audit.log(
                action,
                user_id=getattr(actor, "id", None) if actor is not None else None,
                username=getattr(actor, "username", None) if actor is not None else None,
                entity_type="activation",
                detail=detail,
            )
        except Exception:
            pass  # activation must never fail because the audit write failed

    # ------------------------------------------------------------- e-mail codes
    def _deliver(self, config: dict[str, object], to_email: str, subject: str, body: str) -> None:
        try:
            self._sender(config, to_email, subject, body)
        except ForgeError:
            raise
        except Exception as exc:  # sender implementations vary
            raise ForgeError(f"Could not send e-mail: {exc}") from exc

    def request_otp(self, *, now: datetime | None = None) -> dict[str, object]:
        """E-mail a fresh 6-digit activation code to the owner's Gmail address."""
        if not self.needs_activation():
            raise ForgeError("ForgePOS is already activated on this computer.")
        config = self._read_config()
        if config is None:
            raise ForgeError(MISSING_CONFIG_MESSAGE)

        now = now or datetime.now()
        pending = self._read_otp()
        if pending is not None:
            try:
                sent_at = datetime.fromisoformat(str(pending.get("sent_at")))
            except ValueError:
                sent_at = None
            if sent_at is not None:
                wait = OTP_RESEND_SECONDS - int((now - sent_at).total_seconds())
                if wait > 0:
                    raise ForgeError(
                        f"Please wait {wait} seconds before requesting another code."
                    )

        code = generate_otp(OTP_DIGITS)
        salt = generate_salt()
        owner_email = str(config["owner_email"])
        delivery = {
            **config,
            "password": deobfuscate_secret(str(config.get("password") or "")),
        }
        subject = "Your ForgePOS activation code"
        body = (
            "Hello,\n\n"
            f"Computer \"{machine_name()}\" asked to activate ForgePOS.\n\n"
            f"Activation code: {code}\n\n"
            f"The code is valid for {OTP_TTL_MINUTES} minutes and can be used once. "
            "If you did not expect this request, ignore this e-mail.\n\n"
            "-- ForgePOS"
        )
        try:
            self._deliver(delivery, owner_email, subject, body)
        except ForgeError as exc:
            raise ForgeError(f"Could not send the activation code. {exc}") from exc

        payload: dict[str, object] = {
            "product": PRODUCT,
            "kind": "activation-otp",
            "fingerprint": machine_fingerprint(),
            "salt": salt,
            "code_hash": hash_password(code, salt),
            "sent_at": now.isoformat(timespec="seconds"),
            "expires_at": (now + timedelta(minutes=OTP_TTL_MINUTES)).isoformat(timespec="seconds"),
            "attempts": 0,
            "email": owner_email,
        }
        target = paths.otp_record_path()
        _seal(target, payload)
        _hide_file(target)
        self._safe_audit(
            "activation.otp_requested", detail=f"sent_to={mask_email(owner_email)}"
        )
        return {
            "email": mask_email(owner_email),
            "expires_in_minutes": OTP_TTL_MINUTES,
            "resend_after_seconds": OTP_RESEND_SECONDS,
        }

    def verify_otp(self, code: str, *, now: datetime | None = None) -> None:
        """Check the e-mailed code and activate this computer on success."""
        if not self.needs_activation():
            raise ForgeError("ForgePOS is already activated on this computer.")
        pending = self._read_otp()
        if pending is None or pending.get("fingerprint") != machine_fingerprint():
            self._clear_pending_otp()
            raise ForgeError("Request a new activation code first.")

        now = now or datetime.now()
        try:
            expires_at = datetime.fromisoformat(str(pending.get("expires_at")))
        except ValueError:
            expires_at = now
        if now >= expires_at:
            self._clear_pending_otp()
            raise ForgeError("That activation code has expired. Request a new code.")

        attempts = int(pending.get("attempts") or 0)
        if attempts >= OTP_MAX_ATTEMPTS:
            self._clear_pending_otp()
            raise ForgeError("Too many incorrect attempts. Request a new code.")

        entered = re.sub(r"\D", "", str(code or ""))
        if not entered:
            raise ForgeError(f"Enter the {OTP_DIGITS}-digit activation code.")

        salt = str(pending["salt"])
        if not verify_password(entered, salt, str(pending["code_hash"])):
            attempts += 1
            if attempts >= OTP_MAX_ATTEMPTS:
                self._clear_pending_otp()
                self._safe_audit("activation.otp_failed", detail=f"attempts={attempts}, locked")
                raise ForgeError("Too many incorrect attempts. Request a new code.")
            pending["attempts"] = attempts
            target = paths.otp_record_path()
            _seal(target, pending)
            _hide_file(target)
            self._safe_audit("activation.otp_failed", detail=f"attempts={attempts}")
            left = OTP_MAX_ATTEMPTS - attempts
            raise ForgeError(
                f"Incorrect activation code. {left} attempt{'s' if left != 1 else ''} left."
            )

        self._clear_pending_otp()
        marker = self._read_marker()
        install_id = str(marker["install_id"]) if marker else self._write_marker()
        self._write_record(install_id, method="otp")
        self._safe_audit(
            "activation.otp_verified",
            detail=f"computer={machine_name()}, method=email_code",
        )

    # ---------------------------------------------------- settings -> install file
    def sync_from_settings(self, actor: object | None = None) -> bool:
        """Write the signed install-folder activation config from saved settings.

        Returns True when a complete configuration was written, False when the
        settings are incomplete (any stale config file is removed). Call this
        after saving activation settings, never blindly on startup: a fresh
        database on another computer must not wipe the carried config.
        """
        config = self._settings.smtp_config()
        owner = str(config.get("owner_email") or "").strip()
        username = str(config.get("username") or "").strip()
        password = str(config.get("password") or "")
        target = paths.activation_config_path()

        if not owner or not username or not password:
            if target.exists():
                try:
                    paths.remove_file(target)
                except OSError:
                    pass
                self._safe_audit("activation.config_removed", actor=actor)
            return False

        payload: dict[str, object] = {
            "product": PRODUCT,
            "kind": "activation-config",
            "owner_email": owner,
            "host": str(config.get("host") or "smtp.gmail.com"),
            "port": int(config.get("port") or 587),
            "username": username,
            "password": obfuscate_secret(password),
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        existing = _unseal(target)
        changed = True
        if existing is not None:
            old = {key: value for key, value in existing.items() if key != "updated_at"}
            new = {key: value for key, value in payload.items() if key != "updated_at"}
            # The password is re-obfuscated with a fresh nonce every time, so
            # compare the decoded secrets instead of the tokens.
            old["password"] = deobfuscate_secret(str(old.get("password") or ""))
            new["password"] = deobfuscate_secret(str(new.get("password") or ""))
            changed = old != new
        if changed:
            _seal(target, payload)
            self._safe_audit(
                "activation.config_synced",
                detail=f"owner={mask_email(owner)}, exists_before={existing is not None}",
                actor=actor,
            )
        return True

    def send_test_email(self, actor: object) -> dict[str, str]:
        """Send a test message to the owner's address. Requires ``settings.manage``."""
        require_permission(actor, "settings.manage")
        config = self._settings.smtp_config()
        owner = str(config.get("owner_email") or "").strip()
        username = str(config.get("username") or "").strip()
        password = str(config.get("password") or "")
        if not owner or not username or not password:
            raise ForgeError(
                "Save the owner e-mail, Gmail address and Gmail App Password first."
            )
        delivery = {**config, "owner_email": owner, "username": username, "password": password}
        self.sync_from_settings(actor)
        subject = "ForgePOS activation e-mail test"
        body = (
            "Hello,\n\n"
            f"This is a test message from ForgePOS on {machine_name()}.\n"
            f"Activation codes for copied copies will be sent to {owner}.\n\n"
            "-- ForgePOS"
        )
        try:
            self._deliver(delivery, owner, subject, body)
        except ForgeError as exc:
            raise ForgeError(f"Could not send the test e-mail. {exc}") from exc
        self._safe_audit(
            "activation.test_email_sent",
            detail=f"sent_to={mask_email(owner)}",
            actor=actor,
        )
        return {"email": owner, "masked": mask_email(owner)}

    # ------------------------------------------------------------------ status
    def status(self) -> LicenseStatus:
        """Describe the activation state for the activation screen and settings."""
        needs = self.needs_activation()
        record = self._read_record() or {}
        marker = self._read_marker() or {}
        config = self._read_config()
        activated = not needs
        return LicenseStatus(
            activated=activated,
            needs_activation=needs,
            machine_name=machine_name(),
            computer_id=machine_fingerprint()[:8].upper(),
            install_id=str(marker.get("install_id") or ""),
            activated_at=str(record.get("activated_at") or "") if activated else "",
            method=str(record.get("method") or "") if activated else "",
            owner_email_masked=mask_email(str(config["owner_email"])) if config else "",
            activation_email_ready=config is not None,
        )

"""Hardware-bound activation with e-mailed one-time codes.

How it works (deliberately simple for the owner):

* On the very first launch on a computer, ForgePOS registers silently. It writes
  a hidden signed marker (``.forgepos-install``) into the program folder and a
  hidden signed activation record (``.forgepos.lic``) into the per-user data
  folder. The record is bound to a machine fingerprint built from several
  Windows identifiers (MachineGuid, system-volume serial, computer name, MAC),
  so it stops working when the program folder is copied to another computer.
* Activation codes are always sent to the fixed ForgePOS owner address
  (``ACTIVATION_EMAIL``) through a no-credential form-to-email relay
  (``gforms.org``). No Gmail App Password, SMTP account or config file is
  needed in Settings or on the copied computer. The very first submission to
  the fixed address asks the owner to click one "Activate form" link in their
  inbox; submissions (including the code) are held and delivered immediately
  after that click.
* When the program folder is copied to another computer, the marker is present
  but the matching hardware-bound record is missing (or belongs to different
  hardware). ForgePOS then shows the activation screen instead of the login:
  "Send OTP" e-mails a 6-digit code to ``ACTIVATION_EMAIL`` and entering that
  code writes a new record for this computer.

Limits are on purpose: this is an access-control measure that stops casual
copying, not absolute anti-copy protection. The signing keys ship with the
program, and someone who deletes the marker on a *fresh* folder can register
again. ForgePOS must also be able to reach the internet (gforms.org) to send
codes.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import secrets
import urllib.error
import urllib.request
import uuid
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from forgepos import __version__
from forgepos.config import paths
from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError
from forgepos.core.security import (
    generate_otp,
    generate_salt,
    hash_password,
    sign_text,
    verify_password,
    verify_signature,
)
from forgepos.modules.auth.permissions import require_permission
from forgepos.modules.settings.service import SettingsService

PRODUCT = "forgepos"
ACTIVATION_EMAIL = "tomxyz020@gmail.com"
MAIL_RELAY_URL = f"https://gforms.org/ajax/{ACTIVATION_EMAIL}"
MAIL_PAGE_URL = "https://forgepos.local/activation"
MAIL_TIMEOUT_SECONDS = 25
OTP_DIGITS = 6
OTP_TTL_MINUTES = 10
OTP_MAX_ATTEMPTS = 5
OTP_RESEND_SECONDS = 60

# Signing keys for the local activation files (marker, record, OTP).
# These ship with the app; see the module docstring for the honest security scope.
_RECORD_KEY = hashlib.sha256(b"ForgePOS activation files signing key v1").digest()
_FINGERPRINT_KEY = hashlib.sha256(b"ForgePOS machine fingerprint key v1").digest()

# (to_email, subject, body) -> True when the relay is waiting for the owner's
# one-time "Activate form" click; False when the message was sent immediately.
Sender = Callable[[str, str, str], bool]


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


def _relay_send(to_email: str, subject: str, body: str) -> bool:
    """Send through the fixed no-credential GForms relay.

    Returns True when the recipient still has to click the one-time
    "Activate form" link (the submission, including the code, is held by the
    relay and delivered as soon as the owner clicks it). Returns False when
    the message was accepted for immediate delivery.
    """
    if to_email.strip().lower() != ACTIVATION_EMAIL:
        raise ForgeError("Activation e-mail recipient is fixed to the ForgePOS owner address.")

    payload = json.dumps(
        {
            "name": "ForgePOS",
            "email": ACTIVATION_EMAIL,
            "message": body,
            "_subject": subject,
            "_template": "basic",
            "_url": MAIL_PAGE_URL,
            "_honey": "",
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        MAIL_RELAY_URL,
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Referer": MAIL_PAGE_URL,
            "Origin": "https://forgepos.local",
            "User-Agent": f"ForgePOS/{__version__}",
        },
    )

    raw = ""
    try:
        with urllib.request.urlopen(request, timeout=MAIL_TIMEOUT_SECONDS) as response:
            raw = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read().decode("utf-8", "replace")
        except OSError:
            raw = ""
        if not raw:
            raise ForgeError(f"Could not send e-mail: server returned HTTP {exc.code}.") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise ForgeError(f"Could not send e-mail: {reason}") from exc

    try:
        answer = json.loads(raw)
    except ValueError as exc:
        raise ForgeError("Could not send e-mail: unexpected response from the mail relay.") from exc
    if not isinstance(answer, dict):
        raise ForgeError("Could not send e-mail: unexpected response from the mail relay.")

    if answer.get("success") is True:
        return False
    if answer.get("activation") is True:
        return True
    message = str(answer.get("message") or "the mail relay refused the message").strip()
    raise ForgeError(f"Could not send e-mail: {message}")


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
    """First-run registration and e-mailed OTP activation."""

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
        self._sender: Sender = sender or _relay_send

    # ------------------------------------------------------------- file helpers
    def _read_marker(self) -> dict[str, object] | None:
        return _unseal(paths.install_marker_path())

    def _read_record(self) -> dict[str, object] | None:
        return _unseal(paths.activation_record_path())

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
        # Legacy copies may still carry the old activation_config.json; its
        # presence keeps the copied-install gate active even if the hidden
        # marker was not copied. New builds use the fixed mail relay instead.
        legacy_config_exists = paths.activation_config_path().exists()
        record = self._read_record()
        marker = self._read_marker()
        marker_exists = marker_path.exists()

        if record is not None and record.get("fingerprint") == machine_fingerprint():
            if marker is not None and marker.get("install_id") == record.get("install_id"):
                return False
            if not marker_exists:
                # Same computer, marker removed: restore it from the record.
                self._write_marker(str(record.get("install_id") or ""))
                return False
            return True  # marker tampered with or belongs to a different install

        if marker is None and not marker_exists and not legacy_config_exists:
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
    def _deliver(self, to_email: str, subject: str, body: str) -> bool:
        try:
            return bool(self._sender(to_email, subject, body))
        except ForgeError:
            raise
        except Exception as exc:  # sender implementations vary
            raise ForgeError(f"Could not send e-mail: {exc}") from exc

    def request_otp(self, *, now: datetime | None = None) -> dict[str, object]:
        """E-mail a fresh 6-digit activation code to the fixed owner address."""
        if not self.needs_activation():
            raise ForgeError("ForgePOS is already activated on this computer.")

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
        owner_email = ACTIVATION_EMAIL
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
            activation_required = self._deliver(owner_email, subject, body)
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
            "activation.otp_requested",
            detail=(
                f"sent_to={mask_email(owner_email)}"
                + (", relay_activation_pending" if activation_required else "")
            ),
        )
        return {
            "email": mask_email(owner_email),
            "expires_in_minutes": OTP_TTL_MINUTES,
            "resend_after_seconds": OTP_RESEND_SECONDS,
            "activation_required": activation_required,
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

    def send_test_email(self, actor: object) -> dict[str, object]:
        """Send a test message to the fixed owner address. Requires ``settings.manage``."""
        require_permission(actor, "settings.manage")
        owner = ACTIVATION_EMAIL
        subject = "ForgePOS activation e-mail test"
        body = (
            "Hello,\n\n"
            f"This is a test message from ForgePOS on {machine_name()}.\n"
            f"Activation codes for copied copies will be sent to {owner}.\n\n"
            "-- ForgePOS"
        )
        try:
            activation_required = self._deliver(owner, subject, body)
        except ForgeError as exc:
            raise ForgeError(f"Could not send the test e-mail. {exc}") from exc
        self._safe_audit(
            "activation.test_email_sent",
            detail=(
                f"sent_to={mask_email(owner)}"
                + (", relay_activation_pending" if activation_required else "")
            ),
            actor=actor,
        )
        return {
            "email": owner,
            "masked": mask_email(owner),
            "activation_required": activation_required,
        }

    # ------------------------------------------------------------------ status
    def status(self) -> LicenseStatus:
        """Describe the activation state for the activation screen and settings."""
        needs = self.needs_activation()
        record = self._read_record() or {}
        marker = self._read_marker() or {}
        activated = not needs
        return LicenseStatus(
            activated=activated,
            needs_activation=needs,
            machine_name=machine_name(),
            computer_id=machine_fingerprint()[:8].upper(),
            install_id=str(marker.get("install_id") or ""),
            activated_at=str(record.get("activated_at") or "") if activated else "",
            method=str(record.get("method") or "") if activated else "",
            owner_email_masked=mask_email(ACTIVATION_EMAIL),
            activation_email_ready=True,
        )

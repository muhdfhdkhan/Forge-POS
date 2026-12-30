"""Tests for hardware-bound licensing, OTP activation and mail-delivery config."""

from __future__ import annotations

import json
import re
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from forgepos.config import paths
from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError, PermissionDenied
from forgepos.core.security import obfuscate_secret
from forgepos.modules.licensing import (
    ACTIVATION_EMAIL,
    OTP_MAX_ATTEMPTS,
    OTP_TTL_MINUTES,
    LicenseService,
    machine_components,
    machine_fingerprint,
    machine_name,
    mask_email,
)
from forgepos.modules.licensing.service import (
    _seal,
    activation_mail_config_path,
    load_activation_mail_config,
)
from forgepos.modules.settings import SettingsService

RESTRICTED = SimpleNamespace(id=960, username="cashier", role="cashier", permissions=frozenset())
T0 = datetime(2026, 12, 25, 10, 0, 0)
CODE_PATTERN = re.compile(r"Activation code:\s*(\d{6})")


class Outbox:
    """Fake mail sender that records messages instead of using SMTP."""

    def __init__(self) -> None:
        self.sent: list[dict[str, object]] = []
        self.fail: Exception | None = None

    def __call__(self, config: dict[str, object], to_email: str, subject: str, body: str) -> None:
        if self.fail is not None:
            raise self.fail
        self.sent.append(
            {"config": dict(config), "to": to_email, "subject": subject, "body": body}
        )

    def last_code(self) -> str:
        match = CODE_PATTERN.search(str(self.sent[-1]["body"]))
        assert match is not None, "e-mail body must contain the 6-digit code"
        return match.group(1)


@pytest.fixture(autouse=True)
def isolated_license_paths(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("FORGEPOS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("FORGEPOS_INSTALL_DIR", str(tmp_path / "install"))
    monkeypatch.setenv("FORGEPOS_MACHINE_ID", "PC-A")
    monkeypatch.setenv(
        "FORGEPOS_ACTIVATION_MAIL_CONFIG", str(tmp_path / "activation_mail.json")
    )


@pytest.fixture()
def outbox() -> Outbox:
    return Outbox()


@pytest.fixture()
def settings(db: Database, audit: AuditRepository) -> SettingsService:
    return SettingsService(db, audit)


@pytest.fixture()
def licensing(
    db: Database, audit: AuditRepository, settings: SettingsService, outbox: Outbox
) -> LicenseService:
    return LicenseService(db, audit, settings, sender=outbox)


def configure_mail(
    *_ignored: object,
    password: str = "abcd efgh ijkl mnop",
    port: int = 587,
    username: str = ACTIVATION_EMAIL,
) -> Path:
    """Write the signed built-in sender config used by activation e-mails."""
    path = activation_mail_config_path()
    _seal(
        path,
        {
            "product": "forgepos",
            "kind": "activation-config",
            "owner_email": "ignored-recipient@example.com",
            "host": "smtp.gmail.com",
            "port": port,
            "username": username,
            "password": obfuscate_secret(password),
            "updated_at": "2026-12-30T00:00:00",
        },
    )
    return path


def copy_install_to_other_computer(
    tmp_path: Path, monkeypatch, *, name: str = "PC-B", copy_data: bool = False
) -> tuple[Path, Path]:
    """Simulate copying the program folder to another PC (fresh data folder)."""
    other_install = tmp_path / f"install_{name}"
    shutil.copytree(tmp_path / "install", other_install)
    monkeypatch.setenv("FORGEPOS_INSTALL_DIR", str(other_install))
    if copy_data:
        other_data = tmp_path / f"data_{name}"
        shutil.copytree(tmp_path / "data", other_data)
    else:
        other_data = tmp_path / f"data_{name}"
    monkeypatch.setenv("FORGEPOS_DATA_DIR", str(other_data))
    monkeypatch.setenv("FORGEPOS_MACHINE_ID", name)
    return other_install, other_data


# ------------------------------------------------------------------ fingerprint
def test_machine_fingerprint_is_stable_hex_and_changes_with_machine(monkeypatch) -> None:
    first = machine_fingerprint()
    assert re.fullmatch(r"[0-9a-f]{64}", first)
    assert machine_fingerprint() == first
    assert machine_components() == ["PC-A"]

    monkeypatch.setenv("FORGEPOS_MACHINE_ID", "PC-B")
    assert machine_fingerprint() != first


def test_machine_fingerprint_on_windows_hashes_several_components(monkeypatch) -> None:
    monkeypatch.delenv("FORGEPOS_MACHINE_ID")
    components = machine_components()
    if sys.platform == "win32":
        # MachineGuid + volume serial + computer name + MAC all contribute.
        assert len(components) >= 3
        assert any(len(part) > 10 for part in components)


def test_mask_email_hides_owner_address() -> None:
    assert mask_email("owner@gmail.com") == "ow***@gmail.com"
    assert mask_email("ab@gmail.com") == "a***@gmail.com"
    assert mask_email("not-an-email") == "***"


# --------------------------------------------------------------- first run
def test_first_run_registers_silently_and_writes_hidden_signed_files(
    licensing: LicenseService, audit_actions, tmp_path: Path
) -> None:
    assert licensing.needs_activation() is False

    marker_path = paths.install_marker_path()
    record_path = paths.activation_record_path()
    assert marker_path.is_file()
    assert record_path.is_file()
    assert marker_path.parent == tmp_path / "install"
    assert record_path.parent == tmp_path / "data"

    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    record = json.loads(record_path.read_text(encoding="utf-8"))
    assert marker["data"]["install_id"] == record["data"]["install_id"]
    assert record["data"]["fingerprint"] == machine_fingerprint()
    assert record["data"]["method"] == "first_run"
    assert record["sig"]

    if sys.platform == "win32":
        import ctypes

        for path in (marker_path, record_path):
            attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
            assert attrs != -1 and attrs & 0x02  # FILE_ATTRIBUTE_HIDDEN

    assert audit_actions() == ["activation.registered"]
    # Second check is a no-op: no new files, no new audit entry.
    assert licensing.needs_activation() is False
    assert audit_actions() == ["activation.registered"]


def test_marker_is_restored_when_deleted_on_the_same_computer(licensing: LicenseService) -> None:
    assert licensing.needs_activation() is False
    original = json.loads(paths.activation_record_path().read_text(encoding="utf-8"))
    paths.remove_file(paths.install_marker_path())

    assert licensing.needs_activation() is False
    marker = json.loads(paths.install_marker_path().read_text(encoding="utf-8"))
    assert marker["data"]["install_id"] == original["data"]["install_id"]


def test_tampered_record_forces_activation(licensing: LicenseService) -> None:
    assert licensing.needs_activation() is False
    record_path = paths.activation_record_path()
    envelope = json.loads(record_path.read_text(encoding="utf-8"))
    envelope["data"]["fingerprint"] = "0" * 64
    paths.unhide_file(record_path)
    record_path.write_text(json.dumps(envelope), encoding="utf-8")

    assert licensing.needs_activation() is True


def test_tampered_marker_forces_activation(licensing: LicenseService, tmp_path: Path) -> None:
    assert licensing.needs_activation() is False
    marker_path = paths.install_marker_path()
    paths.unhide_file(marker_path)
    marker_path.write_text("{}", encoding="utf-8")
    assert licensing.needs_activation() is True


# ------------------------------------------------------- copied to another PC
def test_copied_install_on_another_computer_requires_activation(
    licensing: LicenseService, tmp_path: Path, monkeypatch
) -> None:
    assert licensing.needs_activation() is False  # first run on PC-A

    copy_install_to_other_computer(tmp_path, monkeypatch)
    assert licensing.needs_activation() is True
    assert not paths.activation_record_path().exists()  # nothing silently written


def test_copied_install_also_carrying_data_folder_still_requires_activation(
    licensing: LicenseService, tmp_path: Path, monkeypatch
) -> None:
    assert licensing.needs_activation() is False
    copy_install_to_other_computer(tmp_path, monkeypatch, name="PC-C", copy_data=True)
    # Stolen record belongs to PC-A's hardware, so it is rejected on PC-C.
    assert paths.activation_record_path().is_file()
    assert licensing.needs_activation() is True


def test_missing_marker_with_legacy_config_present_does_not_register_silently(
    licensing: LicenseService, tmp_path: Path, monkeypatch
) -> None:
    assert licensing.needs_activation() is False
    _seal(
        paths.activation_config_path(),
        {
            "product": "forgepos",
            "kind": "activation-config",
            "owner_email": ACTIVATION_EMAIL,
        },
    )
    paths.remove_file(paths.install_marker_path())
    assert paths.activation_config_path().is_file()
    monkeypatch.setenv("FORGEPOS_DATA_DIR", str(tmp_path / "fresh_data"))

    assert licensing.needs_activation() is True
    assert not paths.install_marker_path().exists()


# ---------------------------------------------------------------- OTP requests
def test_request_otp_needs_configuration(
    licensing: LicenseService, tmp_path: Path, monkeypatch, outbox: Outbox
) -> None:
    assert licensing.needs_activation() is False
    copy_install_to_other_computer(tmp_path, monkeypatch)

    with pytest.raises(ForgeError, match="Activation e-mail is not built into"):
        licensing.request_otp(now=T0)
    with pytest.raises(ForgeError, match="Request a new activation code first"):
        licensing.verify_otp("123456", now=T0)
    assert outbox.sent == []
    assert not paths.otp_record_path().exists()


def test_otp_activation_flow_emails_owner_and_activates_the_computer(
    licensing: LicenseService, tmp_path: Path, monkeypatch,
    outbox: Outbox, audit_actions,
) -> None:
    assert licensing.needs_activation() is False  # PC-A registered on first run
    configure_mail()
    original_marker = json.loads(paths.install_marker_path().read_text(encoding="utf-8"))
    copy_install_to_other_computer(tmp_path, monkeypatch)

    result = licensing.request_otp(now=T0)
    assert result["email"] == "to***@gmail.com"
    assert result["expires_in_minutes"] == OTP_TTL_MINUTES
    assert len(outbox.sent) == 1
    message = outbox.sent[0]
    assert message["to"] == ACTIVATION_EMAIL
    assert message["subject"] == "Your ForgePOS activation code"
    assert machine_name() in str(message["body"])
    assert message["config"]["password"] == "abcd efgh ijkl mnop"
    code = outbox.last_code()
    stored = paths.otp_record_path().read_text(encoding="utf-8")
    assert code not in stored  # the code itself is never stored
    assert "activation.otp_requested" in audit_actions()

    # Wrong code is rejected and counted.
    wrong = "000000" if code != "000000" else "111111"
    with pytest.raises(ForgeError, match="Incorrect activation code. 4 attempts left."):
        licensing.verify_otp(wrong, now=T0 + timedelta(seconds=3))
    # Spaces and a dash in the correct code are tolerated.
    licensing.verify_otp(f" {code[:3]}-{code[3:]} ", now=T0 + timedelta(seconds=5))

    assert licensing.needs_activation() is False
    assert not paths.otp_record_path().exists()
    record = json.loads(paths.activation_record_path().read_text(encoding="utf-8"))
    assert record["data"]["method"] == "otp"
    assert record["data"]["fingerprint"] == machine_fingerprint()
    assert record["data"]["install_id"] == original_marker["data"]["install_id"]
    actions = audit_actions()
    assert "activation.otp_failed" in actions
    assert actions[-1] == "activation.otp_verified"

    # Single use: the code cannot be replayed.
    with pytest.raises(ForgeError, match="already activated"):
        licensing.verify_otp(code, now=T0 + timedelta(seconds=6))
    with pytest.raises(ForgeError, match="already activated"):
        licensing.request_otp(now=T0 + timedelta(seconds=120))
    assert len(outbox.sent) == 1


def test_otp_request_resend_cooldown_and_expiry(
    licensing: LicenseService, tmp_path: Path, monkeypatch, outbox: Outbox
) -> None:
    assert licensing.needs_activation() is False
    configure_mail()
    copy_install_to_other_computer(tmp_path, monkeypatch)

    licensing.request_otp(now=T0)
    with pytest.raises(ForgeError, match="wait 50 seconds"):
        licensing.request_otp(now=T0 + timedelta(seconds=10))
    assert len(outbox.sent) == 1

    # Exactly at the cooldown boundary a new code is sent.
    licensing.request_otp(now=T0 + timedelta(seconds=60))
    assert len(outbox.sent) == 2
    first_code = CODE_PATTERN.search(str(outbox.sent[0]["body"])).group(1)
    second_code = outbox.last_code()
    if first_code != second_code:
        with pytest.raises(ForgeError, match="Incorrect activation code"):
            licensing.verify_otp(first_code, now=T0 + timedelta(seconds=61))

    # Ten minutes after the second request the code has expired.
    with pytest.raises(ForgeError, match="expired"):
        licensing.verify_otp(second_code, now=T0 + timedelta(seconds=60, minutes=OTP_TTL_MINUTES))
    assert not paths.otp_record_path().exists()
    # Expiry clears the pending record, so a new code can be requested immediately.
    licensing.request_otp(now=T0 + timedelta(seconds=60, minutes=OTP_TTL_MINUTES))
    assert len(outbox.sent) == 3


def test_five_wrong_attempts_lock_the_code(
    licensing: LicenseService, tmp_path: Path, monkeypatch, outbox: Outbox
) -> None:
    assert licensing.needs_activation() is False
    configure_mail()
    copy_install_to_other_computer(tmp_path, monkeypatch)
    licensing.request_otp(now=T0)
    code = outbox.last_code()
    wrong = "000000" if code != "000000" else "111111"

    for attempt in range(1, OTP_MAX_ATTEMPTS):
        left = OTP_MAX_ATTEMPTS - attempt
        with pytest.raises(ForgeError, match=f"{left} attempts? left"):
            licensing.verify_otp(wrong, now=T0 + timedelta(seconds=attempt))
    with pytest.raises(ForgeError, match="Too many incorrect attempts"):
        licensing.verify_otp(wrong, now=T0 + timedelta(seconds=10))
    assert not paths.otp_record_path().exists()

    # Even the real code is now useless until a new one is requested.
    with pytest.raises(ForgeError, match="Request a new activation code first"):
        licensing.verify_otp(code, now=T0 + timedelta(seconds=20))
    assert licensing.needs_activation() is True


def test_blank_code_does_not_consume_an_attempt(
    licensing: LicenseService, tmp_path: Path, monkeypatch
) -> None:
    assert licensing.needs_activation() is False
    configure_mail()
    copy_install_to_other_computer(tmp_path, monkeypatch)
    licensing.request_otp(now=T0)

    with pytest.raises(ForgeError, match="Enter the 6-digit activation code"):
        licensing.verify_otp("  - ", now=T0 + timedelta(seconds=2))
    pending = json.loads(paths.otp_record_path().read_text(encoding="utf-8"))
    assert pending["data"]["attempts"] == 0


def test_pending_code_is_bound_to_the_computer(
    licensing: LicenseService, tmp_path: Path, monkeypatch, outbox: Outbox
) -> None:
    assert licensing.needs_activation() is False
    configure_mail()
    copy_install_to_other_computer(tmp_path, monkeypatch, name="PC-B")
    licensing.request_otp(now=T0)
    code = outbox.last_code()

    # Copy the pending OTP file to a third computer: it must be rejected there.
    third_data = tmp_path / "data_PC-D"
    third_data.mkdir()
    shutil.copy2(paths.otp_record_path(), third_data / ".forgepos-otp.json")
    monkeypatch.setenv("FORGEPOS_DATA_DIR", str(third_data))
    monkeypatch.setenv("FORGEPOS_MACHINE_ID", "PC-D")
    with pytest.raises(ForgeError, match="Request a new activation code first"):
        licensing.verify_otp(code, now=T0 + timedelta(seconds=5))
    assert not (third_data / ".forgepos-otp.json").exists()


def test_send_failure_reports_error_and_allows_retry(
    licensing: LicenseService, tmp_path: Path, monkeypatch, outbox: Outbox
) -> None:
    assert licensing.needs_activation() is False
    configure_mail()
    copy_install_to_other_computer(tmp_path, monkeypatch)

    outbox.fail = ForgeError("Could not send e-mail: SMTP login failed")
    with pytest.raises(ForgeError, match="Could not send the activation code"):
        licensing.request_otp(now=T0)
    assert not paths.otp_record_path().exists()

    # A failed send does not start the resend cooldown.
    outbox.fail = None
    licensing.request_otp(now=T0 + timedelta(seconds=1))
    assert len(outbox.sent) == 1


# ------------------------------------------------ built-in mail config & test e-mail
def test_builtin_mail_config_is_signed_and_always_targets_fixed_email(
    licensing: LicenseService,
) -> None:
    assert load_activation_mail_config() is None

    config_path = configure_mail()
    raw = config_path.read_text(encoding="utf-8")
    envelope = json.loads(raw)
    assert envelope["data"]["password"].startswith("enc:v1:")
    assert "abcd efgh" not in raw  # app password is not stored in clear text

    config = load_activation_mail_config()
    assert config is not None
    assert config["owner_email"] == ACTIVATION_EMAIL
    assert config["owner_email"] != envelope["data"]["owner_email"]
    assert config["username"] == ACTIVATION_EMAIL
    assert config["host"] == "smtp.gmail.com"
    assert config["port"] == 587
    assert config["password"] == "abcd efgh ijkl mnop"

    # A tampered config is ignored.
    tampered = envelope.copy()
    tampered["data"] = dict(envelope["data"], username="attacker@example.com")
    config_path.write_text(json.dumps(tampered), encoding="utf-8")
    assert load_activation_mail_config() is None

    # An incomplete config is ignored too.
    config_path.unlink()
    _seal(
        config_path,
        {
            "product": "forgepos",
            "kind": "activation-config",
            "username": ACTIVATION_EMAIL,
            "password": "",
        },
    )
    assert load_activation_mail_config() is None


def test_send_test_email_requires_permission_and_builtin_config(
    licensing: LicenseService, admin, outbox: Outbox, audit_actions
) -> None:
    with pytest.raises(PermissionDenied):
        licensing.send_test_email(RESTRICTED)
    with pytest.raises(ForgeError, match="Activation e-mail is not built into"):
        licensing.send_test_email(admin)
    assert outbox.sent == []

    configure_mail()
    result = licensing.send_test_email(admin)
    assert result == {"email": ACTIVATION_EMAIL, "masked": "to***@gmail.com"}
    assert len(outbox.sent) == 1
    assert outbox.sent[0]["to"] == ACTIVATION_EMAIL
    assert outbox.sent[0]["subject"] == "ForgePOS activation e-mail test"
    assert audit_actions()[-1] == "activation.test_email_sent"

    outbox.fail = RuntimeError("connection refused")
    with pytest.raises(ForgeError, match="Could not send the test e-mail"):
        licensing.send_test_email(admin)


# ------------------------------------------------------------------- status
def test_status_reports_activation_details(
    licensing: LicenseService, tmp_path: Path, monkeypatch, outbox: Outbox
) -> None:
    status = licensing.status()
    assert status.activated is True
    assert status.needs_activation is False
    assert status.method == "first_run"
    assert status.method_label == "First install on this computer"
    assert re.fullmatch(r"[0-9A-F]{8}", status.computer_id)
    assert len(status.install_id) == 16
    assert status.activation_email_ready is False
    assert status.owner_email_masked == ""
    install_id = status.install_id
    assert status.activated_at

    configure_mail()
    copy_install_to_other_computer(tmp_path, monkeypatch)

    before = licensing.status()
    assert before.activated is False
    assert before.needs_activation is True
    assert before.method == ""
    assert before.activation_email_ready is True
    assert before.owner_email_masked == "to***@gmail.com"
    assert before.install_id == install_id  # marker travelled with the folder

    licensing.request_otp(now=T0)
    licensing.verify_otp(outbox.last_code(), now=T0 + timedelta(seconds=4))
    after = licensing.status()
    assert after.activated is True
    assert after.method == "otp"
    assert after.method_label == "Activated with an e-mail code"


# --------------------------------------------------------- real SMTP transport
class FakeSMTP:
    instances: list["FakeSMTP"] = []

    def __init__(self, host: str, port: int, timeout: float | None = None) -> None:
        self.host, self.port, self.timeout = host, port, timeout
        self.calls: list[object] = []
        self.message = None
        FakeSMTP.instances.append(self)

    def __enter__(self) -> "FakeSMTP":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def ehlo(self) -> None:
        self.calls.append("ehlo")

    def starttls(self, context=None) -> None:
        self.calls.append("starttls")

    def login(self, username: str, password: str) -> None:
        self.calls.append(("login", username, password))

    def send_message(self, message) -> None:
        self.message = message
        self.calls.append("send_message")


def test_smtp_sender_uses_starttls_login_and_strips_app_password_spaces(
    licensing: LicenseService, settings: SettingsService, admin, monkeypatch
) -> None:
    FakeSMTP.instances = []
    monkeypatch.setattr("forgepos.modules.licensing.service.smtplib.SMTP", FakeSMTP)

    configure_mail(password="abcd efgh ijkl mnop")
    # The fixture service uses the outbox, so build one with the default SMTP sender.
    real = LicenseService(licensing._db, licensing._audit, settings)
    real.send_test_email(admin)

    assert len(FakeSMTP.instances) == 1
    smtp = FakeSMTP.instances[0]
    assert (smtp.host, smtp.port, smtp.timeout) == ("smtp.gmail.com", 587, 20)
    assert smtp.calls == [
        "ehlo",
        "starttls",
        "ehlo",
        ("login", ACTIVATION_EMAIL, "abcdefghijklmnop"),
        "send_message",
    ]
    assert smtp.message["To"] == ACTIVATION_EMAIL
    assert smtp.message["From"] == f"ForgePOS <{ACTIVATION_EMAIL}>"
    assert "ForgePOS activation e-mail test" == smtp.message["Subject"]


def test_smtp_sender_uses_ssl_on_port_465_and_wraps_errors(
    licensing: LicenseService, settings: SettingsService, admin, monkeypatch
) -> None:
    import smtplib

    configure_mail(port=465)
    calls: list[object] = []

    class FakeSSL(FakeSMTP):
        def __init__(self, host, port, timeout=None, context=None):
            super().__init__(host, port, timeout)
            calls.append(("ssl_init", host, port, context is not None))

    monkeypatch.setattr("forgepos.modules.licensing.service.smtplib.SMTP_SSL", FakeSSL)
    real = LicenseService(licensing._db, licensing._audit, settings)
    real.send_test_email(admin)
    smtp = FakeSSL.instances[-1]
    assert calls[0][0] == "ssl_init"
    assert ("login", ACTIVATION_EMAIL, "abcdefghijklmnop") in smtp.calls
    assert "starttls" not in smtp.calls

    class FailingSMTP(FakeSMTP):
        def login(self, username, password):
            raise smtplib.SMTPAuthenticationError(535, b"bad credentials")

    monkeypatch.setattr("forgepos.modules.licensing.service.smtplib.SMTP", FailingSMTP)
    configure_mail(port=587)
    with pytest.raises(ForgeError, match="Could not send the test e-mail") as failed:
        real.send_test_email(admin)
    assert "App Password" in str(failed.value)

    # Gmail sometimes drops the connection on the fallback AUTH attempt after
    # rejecting the first one; the user must still see the App Password hint.
    class DroppingSMTP(FakeSMTP):
        def login(self, username, password):
            raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed")

    monkeypatch.setattr("forgepos.modules.licensing.service.smtplib.SMTP", DroppingSMTP)
    with pytest.raises(ForgeError, match="App Password"):
        real.send_test_email(admin)

"""Licensing module: hardware-bound first-run registration and e-mail OTP activation."""

from forgepos.modules.licensing.service import (
    ACTIVATION_EMAIL,
    MISSING_CONFIG_MESSAGE,
    OTP_MAX_ATTEMPTS,
    OTP_RESEND_SECONDS,
    OTP_TTL_MINUTES,
    LicenseService,
    LicenseStatus,
    machine_components,
    machine_fingerprint,
    machine_name,
    mask_email,
)

__all__ = [
    "ACTIVATION_EMAIL",
    "LicenseService",
    "LicenseStatus",
    "MISSING_CONFIG_MESSAGE",
    "OTP_MAX_ATTEMPTS",
    "OTP_RESEND_SECONDS",
    "OTP_TTL_MINUTES",
    "machine_components",
    "machine_fingerprint",
    "machine_name",
    "mask_email",
]

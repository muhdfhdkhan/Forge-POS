"""User-facing error types shared by every ForgePOS service."""

from __future__ import annotations


class ForgeError(Exception):
    """A business-rule error with a safe, plain-language message for the UI."""


class PermissionDenied(ForgeError):
    """The signed-in user's role is not allowed to perform the action."""

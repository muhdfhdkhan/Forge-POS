"""Authentication module: first-run administrator setup and sign-in."""

from forgepos.modules.auth.models import ROLE_LABELS, User
from forgepos.modules.auth.service import AuthError, AuthService, InitialAdminData

__all__ = ["AuthError", "AuthService", "InitialAdminData", "ROLE_LABELS", "User"]

"""Application controller: creates the Tk root and swaps activation/login/workspace views."""

from __future__ import annotations

import tkinter as tk
from dataclasses import dataclass, field
from typing import Callable

from forgepos import APP_NAME
from forgepos.config import paths
from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.modules.auth import AuthService, User
from forgepos.modules.backup import BackupService
from forgepos.modules.customers import CustomerService
from forgepos.modules.expenses import ExpenseService
from forgepos.modules.licensing import LicenseService
from forgepos.modules.orders import OrderService
from forgepos.modules.printing import PrintService
from forgepos.modules.products import ProductService
from forgepos.modules.purchases import PurchaseService
from forgepos.modules.register import RegisterService
from forgepos.modules.reports import ReportService
from forgepos.modules.settings import SettingsService
from forgepos.modules.udhaar import UdhaarService
from forgepos.modules.users import UserService
from forgepos.ui.activation_view import ActivationView
from forgepos.ui.login_view import LoginView
from forgepos.ui.main_view import MainView
from forgepos.ui.theme import COLORS, apply_theme

LOGIN_SIZE = (1000, 660)


def _noop() -> None:
    return None


@dataclass
class AppServices:
    """Every service the workspace shell hands to its pages."""

    db: Database
    audit: AuditRepository
    auth: AuthService
    settings: SettingsService
    customers: CustomerService
    catalog: ProductService
    register: RegisterService
    orders: OrderService
    users: UserService
    printing: PrintService
    purchases: PurchaseService
    expenses: ExpenseService
    udhaar: UdhaarService
    reports: ReportService
    backup: BackupService
    licensing: LicenseService
    # Shell callbacks used by Settings after restore/reset.
    on_restore: Callable[[], None] = field(default=_noop)
    on_reset: Callable[[], None] = field(default=_noop)


def center_window(window: tk.Misc, width: int, height: int, vertical_divisor: int = 3) -> None:
    """Place a window of ``width`` x ``height`` in the middle of the screen."""
    window.update_idletasks()
    screen_width = window.winfo_screenwidth()
    screen_height = window.winfo_screenheight()
    x = max(0, (screen_width - width) // 2)
    y = max(0, (screen_height - height) // vertical_divisor)
    window.geometry(f"{width}x{height}+{x}+{y}")


class ForgePOSApp:
    """Owns the single Tk root window and the currently displayed view."""

    def __init__(self, db: Database | None = None) -> None:
        self.db = db or Database()
        self.db.initialize()
        self.services = self._build_services(self.db)

        self.root = tk.Tk()
        self.root.configure(bg=COLORS["bg"])
        apply_theme(self.root)
        self._apply_window_icon()

        self._view: tk.Widget | None = None
        self._show_start()

    def _apply_window_icon(self) -> None:
        """Use the ForgePOS icon on the main window and every dialog."""
        icon = paths.assets_dir() / "icons" / "forgepos.ico"
        if not icon.exists():
            return
        try:
            self.root.iconbitmap(default=str(icon))
        except tk.TclError:
            pass

    # --------------------------------------------------------------- services
    def _build_services(self, db: Database) -> AppServices:
        """Create every service against ``db`` (also used after restore/reset)."""
        audit = AuditRepository(db)
        auth = AuthService(db, audit)
        settings = SettingsService(db, audit)
        printing = PrintService(db, audit, settings)
        purchases = PurchaseService(db, audit)
        expenses = ExpenseService(db, audit)
        udhaar = UdhaarService(db, audit)
        register = RegisterService(db, audit, settings)
        orders = OrderService(db, audit, settings)
        reports = ReportService(db, audit, settings, register)
        backup = BackupService(db, audit, settings)
        licensing = LicenseService(db, audit, settings)
        self.db = db
        self.audit = audit
        self.auth = auth
        return AppServices(
            db=db,
            audit=audit,
            auth=auth,
            settings=settings,
            customers=CustomerService(db, audit),
            catalog=ProductService(db, audit),
            register=register,
            orders=orders,
            users=UserService(db, auth, audit),
            printing=printing,
            purchases=purchases,
            expenses=expenses,
            udhaar=udhaar,
            reports=reports,
            backup=backup,
            licensing=licensing,
            on_restore=self._handle_restore,
            on_reset=self._handle_reset,
        )

    def _rebuild_services(self) -> None:
        self.services = self._build_services(self.db)

    # ------------------------------------------------------------- view switch
    def _clear_view(self) -> None:
        if self._view is not None:
            self._view.destroy()
            self._view = None

    def _prepare_compact_window(self, title: str) -> None:
        self._clear_view()
        try:
            self.root.state("normal")
        except tk.TclError:
            pass
        width, height = LOGIN_SIZE
        self.root.resizable(False, False)
        self.root.minsize(width, height)
        center_window(self.root, width, height)
        self.root.title(f"{APP_NAME} — {title}")

    def _show_start(self) -> None:
        """Show activation when this copy needs it, otherwise the login view."""
        try:
            needs_activation = self.services.licensing.needs_activation()
        except Exception:  # pragma: no cover - activation must never block startup
            needs_activation = False
        if needs_activation:
            self._show_activation()
        else:
            self._show_login()

    def _show_activation(self) -> None:
        self._prepare_compact_window("Activate")
        self._view = ActivationView(
            self.root,
            licensing=self.services.licensing,
            on_activated=self._handle_activated,
        )
        self._view.pack(fill="both", expand=True)

    def _show_login(self, notice: str | None = None) -> None:
        self._prepare_compact_window("Sign In")
        self._view = LoginView(
            self.root, self.services.auth, on_login=self._show_main, initial_notice=notice
        )
        self._view.pack(fill="both", expand=True)

    def _show_main(self, user: User) -> None:
        self._clear_view()
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        self.root.resizable(True, True)
        self.root.minsize(min(1180, screen_width), min(680, screen_height))
        center_window(
            self.root,
            min(1280, screen_width),
            min(760, screen_height),
            vertical_divisor=2,
        )
        try:
            self.root.state("zoomed")  # maximised by default on Windows
        except tk.TclError:
            pass
        self.root.title(f"{APP_NAME} — Restaurant Management")

        self._view = MainView(self.root, user=user, services=self.services, on_logout=self._handle_logout)
        self._view.pack(fill="both", expand=True)

    # ---------------------------------------------------------- shell callbacks
    def _handle_logout(self) -> None:
        self._show_login(notice="You have been signed out. Sign in again to continue.")

    def _handle_activated(self) -> None:
        self._show_login(notice="This computer is activated. Sign in to continue.")

    def _handle_restore(self) -> None:
        """Rebuild services from the restored database and ask the user to sign in again."""
        self._rebuild_services()
        self._show_login(
            notice="Backup restored successfully. Sign in again with an account from the restored backup."
        )

    def _handle_reset(self) -> None:
        """Start over from the fresh database created by the software reset."""
        self._rebuild_services()
        self._show_login(
            notice="Software reset complete. Create the administrator account to set up ForgePOS again."
        )

    # -------------------------------------------------------------------- run
    def run(self) -> None:
        self.root.mainloop()


def main() -> int:
    """Console-script entry point (``forgepos``)."""
    app = ForgePOSApp()
    app.run()
    return 0

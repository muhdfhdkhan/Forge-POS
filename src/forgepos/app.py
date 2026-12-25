"""Application controller: creates the Tk root and swaps login/workspace views."""

from __future__ import annotations

import tkinter as tk
from dataclasses import dataclass

from forgepos import APP_NAME
from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.modules.auth import AuthService, User
from forgepos.modules.customers import CustomerService
from forgepos.modules.orders import OrderService
from forgepos.modules.products import ProductService
from forgepos.modules.register import RegisterService
from forgepos.modules.settings import SettingsService
from forgepos.modules.users import UserService
from forgepos.ui.login_view import LoginView
from forgepos.ui.main_view import MainView
from forgepos.ui.theme import COLORS, apply_theme

LOGIN_SIZE = (1000, 660)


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
        self.audit = AuditRepository(self.db)
        self.auth = AuthService(self.db, self.audit)
        settings = SettingsService(self.db, self.audit)
        self.services = AppServices(
            db=self.db,
            audit=self.audit,
            auth=self.auth,
            settings=settings,
            customers=CustomerService(self.db, self.audit),
            catalog=ProductService(self.db, self.audit),
            register=RegisterService(self.db, self.audit, settings),
            orders=OrderService(self.db, self.audit, settings),
            users=UserService(self.db, self.auth, self.audit),
        )

        self.root = tk.Tk()
        self.root.configure(bg=COLORS["bg"])
        apply_theme(self.root)

        self._view: tk.Widget | None = None
        self._show_login()

    # ------------------------------------------------------------- view switch
    def _clear_view(self) -> None:
        if self._view is not None:
            self._view.destroy()
            self._view = None

    def _show_login(self, notice: str | None = None) -> None:
        self._clear_view()
        try:
            self.root.state("normal")
        except tk.TclError:
            pass
        width, height = LOGIN_SIZE
        self.root.resizable(False, False)
        self.root.minsize(width, height)
        center_window(self.root, width, height)
        self.root.title(f"{APP_NAME} — Sign In")

        self._view = LoginView(self.root, self.auth, on_login=self._show_main, initial_notice=notice)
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

    def _handle_logout(self) -> None:
        self._show_login(notice="You have been signed out. Sign in again to continue.")

    # -------------------------------------------------------------------- run
    def run(self) -> None:
        self.root.mainloop()


def main() -> int:
    """Console-script entry point (``forgepos``)."""
    app = ForgePOSApp()
    app.run()
    return 0

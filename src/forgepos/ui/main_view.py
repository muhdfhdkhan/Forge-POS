"""Main workspace shell: top header, horizontal navigation bar and page holder.

The shell is deliberately thin. It decides which pages the signed-in user may
open (based on their role permissions), renders the header (restaurant name,
register state, signed-in user, live clock) and swaps page content. All
business rules live in the service layer; the pages only collect input.
"""

from __future__ import annotations

import sqlite3
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk
from typing import TYPE_CHECKING, Callable

from forgepos import APP_NAME
from forgepos.core.branding import resolve_logo
from forgepos.core.errors import ForgeError
from forgepos.modules.auth import User
from forgepos.ui.logo import load_logo_photo
from forgepos.ui.pages import PAGE_CLASSES
from forgepos.ui.theme import COLORS, ui_font

if TYPE_CHECKING:  # pragma: no cover - typing only
    from forgepos.app import AppServices

# (key, label, permission) in the order they appear in the navigation bar.
NAV_ITEMS: tuple[tuple[str, str, str], ...] = (
    ("dashboard", "Dashboard", "dashboard.view"),
    ("pos", "POS", "pos.use"),
    ("orders", "Orders", "orders.manage"),
    ("sales", "Sales", "sales.view"),
    ("products", "Products", "products.manage"),
    ("purchases", "Purchases", "purchases.manage"),
    ("expenses", "Expenses", "purchases.manage"),
    ("customers", "Customers", "customers.manage"),
    ("udhaar", "Udhaar", "udhaar.manage"),
    ("reports", "Reports", "reports.view"),
    ("register", "Register", "shifts.manage"),
    ("users", "Users & Roles", "users.manage"),
    ("settings", "Settings", "settings.manage"),
)

WATCHDOG_INTERVAL_MS = 30_000


class MainView(ttk.Frame):
    """The window content shown after a successful sign-in."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        user: User,
        services: "AppServices",
        on_logout: Callable[[], None],
    ) -> None:
        super().__init__(parent, style="App.TFrame")
        self.user = user
        self.services = services
        self._on_logout = on_logout

        self._page_holder: ttk.Frame | None = None
        self._page: ttk.Frame | None = None
        self._nav_buttons: dict[str, tk.Button] = {}
        self._active_key: str | None = None
        self._clock_job: str | None = None
        self._watchdog_job: str | None = None
        self._clock_var = tk.StringVar()
        self._brand_var = tk.StringVar()
        self._badge_var = tk.StringVar()
        self._header: tk.Frame | None = None
        self._nav: tk.Frame | None = None
        self._chrome_visible = True
        self._brand_badge: tk.Frame | None = None
        self._header_logo_photo: object | None = None

        self._nav_items = [item for item in NAV_ITEMS if self.user.has(item[2])]
        allowed = {key for key, _label, _permission in self._nav_items}
        self._allowed = allowed

        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        self._build_header()
        self._build_nav()
        self._build_body()

        # Close any shift that should already have been auto-closed before we
        # render the register badge and the first page.
        try:
            self.services.register.check_auto_close()
        except (ForgeError, sqlite3.Error):
            pass
        # Run any scheduled backup slot that was missed while ForgePOS was closed.
        try:
            self.services.backup.check_due()
        except (ForgeError, sqlite3.Error, OSError):
            pass
        self.refresh_header()
        self.refresh_shift_status()

        if self._nav_items:
            self.open_page(self._nav_items[0][0])
        else:
            self._show_no_access()
        self._tick()
        self._watchdog_job = self.after(WATCHDOG_INTERVAL_MS, self._watchdog)

    # -------------------------------------------------------------- top header
    def _build_header(self) -> None:
        header = tk.Frame(self, bg=COLORS["workspace"])
        header.grid(row=0, column=0, sticky="ew")
        header.grid_columnconfigure(1, weight=1)
        self._header = header

        # Left: application identity (restaurant logo replaces the FP badge)
        left = tk.Frame(header, bg=COLORS["workspace"])
        left.grid(row=0, column=0, sticky="w", padx=16, pady=7)
        self._brand_badge = tk.Frame(left, bg=COLORS["workspace"])
        self._brand_badge.pack(side="left")
        self._render_brand_badge(None)
        title_box = tk.Frame(left, bg=COLORS["workspace"])
        title_box.pack(side="left", padx=(11, 0))
        tk.Label(
            title_box,
            textvariable=self._brand_var,
            bg=COLORS["workspace"],
            fg=COLORS["text"],
            font=ui_font(14, "bold"),
        ).pack(anchor="w")
        tk.Label(
            title_box,
            text=f"{APP_NAME} · Restaurant Management & POS",
            bg=COLORS["workspace"],
            fg=COLORS["muted"],
            font=ui_font(9),
        ).pack(anchor="w")

        # Right: register state, user, clock, logout (packed right to left)
        right = tk.Frame(header, bg=COLORS["workspace"])
        right.grid(row=0, column=2, sticky="e", padx=16, pady=7)

        ttk.Button(
            right,
            text="Logout",
            style="HeaderButton.TButton",
            command=self._handle_logout,
            cursor="hand2",
        ).pack(side="right", padx=(14, 0))

        tk.Label(
            right,
            textvariable=self._clock_var,
            bg=COLORS["workspace"],
            fg=COLORS["muted"],
            font=ui_font(9),
        ).pack(side="right", padx=(16, 0))

        user_box = tk.Frame(right, bg=COLORS["workspace"])
        user_box.pack(side="right", padx=(16, 0))
        tk.Label(
            user_box,
            text=self.user.full_name,
            bg=COLORS["workspace"],
            fg=COLORS["text"],
            font=ui_font(10, "bold"),
        ).pack(anchor="e")
        tk.Label(
            user_box,
            text=f"{self.user.role_label} · {self.user.username}",
            bg=COLORS["workspace"],
            fg=COLORS["muted"],
            font=ui_font(9),
        ).pack(anchor="e")

        self._badge = tk.Label(
            right,
            textvariable=self._badge_var,
            bg=COLORS["occupied_bg"],
            fg=COLORS["occupied_text"],
            font=ui_font(9, "bold"),
            padx=10,
            pady=5,
        )
        self._badge.pack(side="right")

    # ------------------------------------------------------- navigation bar
    def _build_nav(self) -> None:
        nav = tk.Frame(self, bg=COLORS["sidebar"])
        nav.grid(row=1, column=0, sticky="ew")
        self._nav = nav
        inner = tk.Frame(nav, bg=COLORS["sidebar"])
        inner.pack(fill="x", padx=10)
        for key, label, permission in self._nav_items:
            button = tk.Button(
                inner,
                text=label,
                bg=COLORS["sidebar"],
                fg=COLORS["sidebar_text"],
                activebackground=COLORS["sidebar_hover"],
                activeforeground=COLORS["white"],
                font=ui_font(9, "bold"),
                bd=0,
                relief="flat",
                highlightthickness=0,
                padx=13,
                pady=8,
                cursor="hand2",
                command=lambda target=key: self.open_page(target),
            )
            button.pack(side="left")
            self._nav_buttons[key] = button
        if not self._nav_items:
            tk.Label(
                inner,
                text="No workspace modules are assigned to your role.",
                bg=COLORS["sidebar"],
                fg=COLORS["sidebar_muted"],
                font=ui_font(9),
            ).pack(side="left", padx=6, pady=8)

    # ------------------------------------------------------------- body holder
    def _build_body(self) -> None:
        self._page_holder = ttk.Frame(self, style="App.TFrame")
        self._page_holder.grid(row=2, column=0, sticky="nsew")

    # -------------------------------------------------------------- navigation
    def open_page(self, key: str, **kwargs: object) -> None:
        """Swap the workspace to the page registered under ``key``."""
        if key not in PAGE_CLASSES:
            return
        if key not in self._allowed:
            self._show_error(f"You do not have permission to open the {key} page.")
            return
        if self._page_holder is None:
            return

        for child in self._page_holder.winfo_children():
            child.destroy()
        self._page = None
        self._active_key = key
        self._style_nav()

        page_class = PAGE_CLASSES[key]
        try:
            page = page_class(self._page_holder, self, **kwargs)
        except (ForgeError, sqlite3.Error) as exc:
            self._page = None
            self._show_error(str(exc))
            return
        page.pack(fill="both", expand=True)
        self._page = page
        # POS opens full screen (header and nav hidden) to use the whole window.
        self.set_chrome_visible(key != "pos")

    # -------------------------------------------------------------- full screen
    def set_chrome_visible(self, visible: bool) -> None:
        """Show or hide the top header and navigation bar (POS full screen)."""
        self._chrome_visible = visible
        for widget in (self._header, self._nav):
            if widget is None:
                continue
            try:
                if not widget.winfo_exists():
                    continue
                if visible:
                    widget.grid()
                else:
                    widget.grid_remove()
            except tk.TclError:
                continue

    def _style_nav(self) -> None:
        for key, button in self._nav_buttons.items():
            if key == self._active_key:
                button.configure(
                    bg=COLORS["sidebar_selected"],
                    fg=COLORS["sidebar_selected_text"],
                    activebackground=COLORS["sidebar_selected"],
                    activeforeground=COLORS["sidebar_selected_text"],
                )
            else:
                button.configure(
                    bg=COLORS["sidebar"],
                    fg=COLORS["sidebar_text"],
                    activebackground=COLORS["sidebar_hover"],
                    activeforeground=COLORS["white"],
                )

    def _show_no_access(self) -> None:
        if self._page_holder is None:
            return
        for child in self._page_holder.winfo_children():
            child.destroy()
        card = ttk.Frame(self._page_holder, style="Card.TFrame", padding=(20, 16))
        card.pack(fill="x", padx=16, pady=16)
        ttk.Label(card, text="No modules assigned", style="CardTitle.TLabel").pack(anchor="w")
        ttk.Label(
            card,
            text=(
                "Your role does not currently grant access to any ForgePOS page. "
                "Ask an administrator to review your role permissions."
            ),
            style="CardText.TLabel",
            wraplength=640,
            justify="left",
        ).pack(anchor="w", pady=(4, 0))

    def _show_error(self, message: str) -> None:
        if self._page_holder is None:
            return
        self.set_chrome_visible(True)
        for child in self._page_holder.winfo_children():
            child.destroy()
        self._page = None
        card = ttk.Frame(self._page_holder, style="Card.TFrame", padding=(20, 16))
        card.pack(fill="x", padx=16, pady=16)
        ttk.Label(card, text="Page unavailable", style="CardTitle.TLabel").pack(anchor="w")
        ttk.Label(
            card, text=message, style="CardText.TLabel", wraplength=640, justify="left"
        ).pack(anchor="w", pady=(4, 0))

    # ------------------------------------------------------------- header state
    def _render_brand_badge(self, logo_path) -> None:
        if self._brand_badge is None:
            return
        for child in self._brand_badge.winfo_children():
            child.destroy()
        self._header_logo_photo = None
        photo = load_logo_photo(self._brand_badge, logo_path, 120, 40) if logo_path else None
        if photo is not None:
            self._header_logo_photo = photo
            tk.Label(self._brand_badge, image=photo, bg=COLORS["workspace"]).pack()
            return
        tk.Label(
            self._brand_badge,
            text="FP",
            bg=COLORS["primary"],
            fg=COLORS["white"],
            font=ui_font(13, "bold"),
            padx=9,
            pady=5,
        ).pack()

    def refresh_header(self) -> None:
        """Re-read the restaurant name and logo from settings after a save."""
        try:
            settings = self.services.settings.get_all()
            name = settings.get("restaurant_name") or APP_NAME
            logo_path = resolve_logo(settings)
        except ForgeError:
            name = APP_NAME
            logo_path = None
        self._brand_var.set(name)
        self._render_brand_badge(logo_path)

    def refresh_shift_status(self) -> None:
        """Paint the register badge from the currently open shift, if any."""
        try:
            shift = self.services.register.get_open_shift()
        except (ForgeError, sqlite3.Error):
            shift = None
        if shift is not None:
            self._badge_var.set("REGISTER  OPEN")
            self._badge.configure(bg=COLORS["available_bg"], fg=COLORS["success"])
        else:
            self._badge_var.set("REGISTER  CLOSED")
            self._badge.configure(bg=COLORS["occupied_bg"], fg=COLORS["occupied_text"])

    # ------------------------------------------------------------ periodic work
    def _tick(self) -> None:
        self._clock_var.set(datetime.now().strftime("%a, %d %b %Y  ·  %I:%M:%S %p"))
        self._clock_job = self.after(1000, self._tick)

    def _watchdog(self) -> None:
        """Run periodic work: register auto-close and scheduled backups."""
        try:
            created = self.services.backup.check_due()
        except (ForgeError, sqlite3.Error, OSError):
            created = []
        if created and self._active_key == "settings":
            page = self._page
            reload = getattr(page, "reload_backups", None)
            if callable(reload) and page is not None and page.winfo_exists():
                try:
                    reload()
                except (ForgeError, sqlite3.Error):
                    pass
        closed = None
        try:
            closed = self.services.register.check_auto_close()
        except (ForgeError, sqlite3.Error):
            closed = None
        if closed is not None:
            self.refresh_shift_status()
            if self._active_key in ("register", "dashboard"):
                page = self._page
                reload = getattr(page, "reload", None)
                if callable(reload) and page is not None and page.winfo_exists():
                    try:
                        reload()
                    except (ForgeError, sqlite3.Error) as exc:
                        self._show_error(str(exc))
                else:
                    self.open_page(self._active_key)
        self._watchdog_job = self.after(WATCHDOG_INTERVAL_MS, self._watchdog)

    # ------------------------------------------------------------------ logout
    def _handle_logout(self) -> None:
        try:
            self.services.auth.logout(self.user)
        except Exception as exc:  # pragma: no cover - logout must never trap the user
            messagebox.showwarning("ForgePOS", f"Signed out, but the session log could not be written: {exc}", parent=self)
        self._on_logout()

    def destroy(self) -> None:
        for attribute in ("_clock_job", "_watchdog_job"):
            job = getattr(self, attribute, None)
            if job is not None:
                try:
                    self.after_cancel(job)
                except tk.TclError:
                    pass
                setattr(self, attribute, None)
        super().destroy()

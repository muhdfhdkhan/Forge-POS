"""Administrator workspace shell: header, sidebar navigation and welcome page.

Only the welcome dashboard is functional in this milestone. Every other
sidebar item opens a clearly-labelled placeholder page so navigation can be
reviewed without pretending the module exists.
"""

from __future__ import annotations

import tkinter as tk
from datetime import datetime
from tkinter import ttk
from typing import Callable

from forgepos import APP_NAME, __version__
from forgepos.modules.auth import AuthService, User
from forgepos.ui.theme import COLORS, ui_font

NAV_ITEMS: tuple[tuple[str, str], ...] = (
    ("dashboard", "Dashboard"),
    ("pos", "POS"),
    ("sales", "Sales"),
    ("purchases", "Purchases"),
    ("inventory", "Inventory"),
    ("udhaar", "Udhaar"),
    ("customers", "Customers"),
    ("reports", "Reports"),
    ("users", "Users & Roles"),
    ("settings", "Settings"),
)

MODULE_NOTES: dict[str, str] = {
    "pos": "Takeaway, delivery and dine-in order entry, cart and checkout.",
    "sales": "Completed invoices, reprints and sale reversals.",
    "purchases": "Supplier bills, purchase posting and payables.",
    "inventory": "Stock items, stock movements and low-stock alerts.",
    "udhaar": "Customer credit and employee advance ledgers.",
    "customers": "Customer records, order history and balances.",
    "reports": "Sales, payment, stock and register reports (PDF / Excel).",
    "users": "Staff accounts, roles and permissions.",
    "settings": "Restaurant profile, printers, register rules, backup and activation.",
}

AVAILABLE_NOW: tuple[str, ...] = (
    "Secure sign-in with hashed passwords",
    "First-run administrator setup",
    "Account lockout after failed attempts",
    "Audit log for sign-in events",
    "Folder structure for every module",
)

COMING_NEXT: tuple[tuple[str, str], ...] = (
    ("POS", "Takeaway, delivery and dine-in billing with a live cart."),
    ("Sales & Register", "Invoice history, reprints and cash register sessions."),
    ("Purchases & Inventory", "Supplier bills, stock levels and adjustments."),
    ("Udhaar & Customers", "Credit ledgers, collections and customer accounts."),
    ("Reports", "Daily sales, payments, stock and register summaries."),
    ("Users & Settings", "Roles, printers, backups and machine activation."),
)


def _format_timestamp(value: str | None) -> str:
    """Turn a SQLite localtime string into a friendly display value."""
    if not value:
        return "—"
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(value, pattern).strftime("%d %b %Y, %I:%M %p")
        except ValueError:
            continue
    return value


class MainView(ttk.Frame):
    """The window content shown after a successful sign-in."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        user: User,
        auth: AuthService,
        on_logout: Callable[[], None],
    ) -> None:
        super().__init__(parent, style="App.TFrame")
        self._user = user
        self._auth = auth
        self._on_logout = on_logout

        self._page_holder: ttk.Frame | None = None
        self._nav_buttons: dict[str, tk.Button] = {}
        self._active_key = "dashboard"
        self._clock_job: str | None = None
        self._clock_var = tk.StringVar()

        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        self._build_top()
        self._build_body()
        self._select("dashboard")
        self._tick()

    # -------------------------------------------------------------- top header
    def _build_top(self) -> None:
        top = tk.Frame(self, bg=COLORS["workspace"])
        top.grid(row=0, column=0, sticky="ew")

        header = tk.Frame(top, bg=COLORS["workspace"])
        header.pack(fill="x")
        header.grid_columnconfigure(1, weight=1)

        # Left: application identity
        left = tk.Frame(header, bg=COLORS["workspace"])
        left.grid(row=0, column=0, sticky="w", padx=20, pady=10)
        tk.Label(
            left, text="FP", bg=COLORS["primary"], fg=COLORS["white"], font=ui_font(13, "bold"), padx=9, pady=6
        ).pack(side="left")
        title_box = tk.Frame(left, bg=COLORS["workspace"])
        title_box.pack(side="left", padx=(12, 0))
        tk.Label(
            title_box, text=APP_NAME, bg=COLORS["workspace"], fg=COLORS["text"], font=ui_font(15, "bold")
        ).pack(anchor="w")
        tk.Label(
            title_box, text="Restaurant Management & POS", bg=COLORS["workspace"], fg=COLORS["muted"], font=ui_font(9)
        ).pack(anchor="w")

        # Right: register state, user, clock, logout (packed right to left)
        right = tk.Frame(header, bg=COLORS["workspace"])
        right.grid(row=0, column=2, sticky="e", padx=20, pady=10)

        ttk.Button(
            right, text="Logout", style="HeaderButton.TButton", command=self._handle_logout, cursor="hand2"
        ).pack(side="right", padx=(14, 0))

        tk.Label(
            right, textvariable=self._clock_var, bg=COLORS["workspace"], fg=COLORS["muted"], font=ui_font(9)
        ).pack(side="right", padx=(16, 0))

        user_box = tk.Frame(right, bg=COLORS["workspace"])
        user_box.pack(side="right", padx=(16, 0))
        tk.Label(
            user_box, text=self._user.full_name, bg=COLORS["workspace"], fg=COLORS["text"], font=ui_font(10, "bold")
        ).pack(anchor="e")
        tk.Label(
            user_box,
            text=f"{self._user.role_label} · {self._user.username}",
            bg=COLORS["workspace"],
            fg=COLORS["muted"],
            font=ui_font(9),
        ).pack(anchor="e")

        tk.Label(
            right,
            text="REGISTER  CLOSED",
            bg=COLORS["occupied_bg"],
            fg=COLORS["occupied_text"],
            font=ui_font(9, "bold"),
            padx=10,
            pady=5,
        ).pack(side="right")

        tk.Frame(top, bg=COLORS["border_soft"], height=1).pack(fill="x")

    # ------------------------------------------------------------- body layout
    def _build_body(self) -> None:
        body = ttk.Frame(self, style="App.TFrame")
        body.grid(row=1, column=0, sticky="nsew")
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        sidebar = tk.Frame(body, bg=COLORS["sidebar"], width=212)
        sidebar.grid(row=0, column=0, sticky="ns")
        sidebar.grid_propagate(False)
        sidebar.grid_columnconfigure(0, weight=1)
        sidebar.grid_rowconfigure(1, weight=1)

        tk.Label(
            sidebar, text="MODULES", bg=COLORS["sidebar"], fg=COLORS["sidebar_muted"], font=ui_font(8, "bold")
        ).grid(row=0, column=0, sticky="w", padx=20, pady=(18, 8))

        nav = tk.Frame(sidebar, bg=COLORS["sidebar"])
        nav.grid(row=1, column=0, sticky="new")
        nav.grid_columnconfigure(0, weight=1)
        for index, (key, label) in enumerate(NAV_ITEMS):
            button = tk.Button(
                nav,
                text=label,
                anchor="w",
                bg=COLORS["sidebar"],
                fg=COLORS["sidebar_text"],
                activebackground=COLORS["sidebar_hover"],
                activeforeground=COLORS["white"],
                font=ui_font(10),
                bd=0,
                relief="flat",
                highlightthickness=0,
                padx=20,
                pady=10,
                cursor="hand2",
                command=lambda k=key: self._select(k),
            )
            button.grid(row=index, column=0, sticky="ew")
            self._nav_buttons[key] = button

        footer = tk.Frame(sidebar, bg=COLORS["sidebar"])
        footer.grid(row=2, column=0, sticky="ew", padx=20, pady=16)
        tk.Label(
            footer, text=f"{APP_NAME} v{__version__}", bg=COLORS["sidebar"], fg="#9DB2C2", font=ui_font(9, "bold"), anchor="w"
        ).pack(fill="x")
        tk.Label(
            footer, text="© 2026 National Tech Forge", bg=COLORS["sidebar"], fg="#7E96A8", font=ui_font(8), anchor="w"
        ).pack(fill="x", pady=(2, 0))

        self._page_holder = ttk.Frame(body, style="App.TFrame", padding=(24, 16))
        self._page_holder.grid(row=0, column=1, sticky="nsew")

    # -------------------------------------------------------------- navigation
    def _select(self, key: str) -> None:
        if key not in self._nav_buttons:
            return
        self._active_key = key
        for nav_key, button in self._nav_buttons.items():
            if nav_key == key:
                button.configure(
                    bg=COLORS["sidebar_selected"],
                    fg=COLORS["sidebar_selected_text"],
                    activebackground=COLORS["sidebar_selected"],
                    activeforeground=COLORS["sidebar_selected_text"],
                    font=ui_font(10, "bold"),
                )
            else:
                button.configure(
                    bg=COLORS["sidebar"],
                    fg=COLORS["sidebar_text"],
                    activebackground=COLORS["sidebar_hover"],
                    activeforeground=COLORS["white"],
                    font=ui_font(10),
                )

        if self._page_holder is None:
            return
        for child in self._page_holder.winfo_children():
            child.destroy()

        page = self._build_dashboard() if key == "dashboard" else self._build_placeholder(key)
        page.pack(fill="both", expand=True)

    # --------------------------------------------------------------- dashboard
    def _build_dashboard(self) -> ttk.Frame:
        page = ttk.Frame(self._page_holder, style="App.TFrame")
        page.columnconfigure(0, weight=1)
        page.columnconfigure(1, weight=0)

        ttk.Label(page, text=f"Welcome, {self._user.full_name}", style="PageTitle.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        ttk.Label(
            page,
            text=f"You are signed in as {self._user.role_label} ({self._user.username}).",
            style="PageSub.TLabel",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 12))

        # --- account card ---------------------------------------------------
        account = ttk.Frame(page, style="Card.TFrame", padding=(18, 12))
        account.grid(row=2, column=0, sticky="nsew", padx=(0, 14))
        account.columnconfigure(1, weight=1)
        ttk.Label(account, text="Administrator account", style="CardTitle.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        ttk.Label(
            account,
            text="Your account is active and has full access to ForgePOS on this computer.",
            style="CardText.TLabel",
            wraplength=480,
            justify="left",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 8))

        details = (
            ("Full name", self._user.full_name),
            ("Username", self._user.username),
            ("Role", self._user.role_label),
            ("Last sign-in", _format_timestamp(self._user.last_login_at)),
            ("Account created", _format_timestamp(self._user.created_at)),
        )
        for index, (label, value) in enumerate(details, start=2):
            ttk.Label(account, text=label, style="CardText.TLabel").grid(
                row=index, column=0, sticky="w", pady=2, padx=(0, 28)
            )
            ttk.Label(account, text=value, style="CardStrong.TLabel").grid(
                row=index, column=1, sticky="w", pady=2
            )

        # --- available in this build card -----------------------------------
        available = ttk.Frame(page, style="Card.TFrame", padding=(18, 12))
        available.grid(row=2, column=1, sticky="nsew")
        ttk.Label(available, text="Available in this build", style="CardTitle.TLabel").pack(
            anchor="w", pady=(0, 8)
        )
        for line in AVAILABLE_NOW:
            row = ttk.Frame(available, style="White.TFrame")
            row.pack(fill="x", pady=2)
            tk.Label(
                row, text="✓", bg=COLORS["workspace"], fg=COLORS["success"], font=ui_font(10, "bold")
            ).pack(side="left", padx=(0, 8))
            tk.Label(
                row, text=line, bg=COLORS["workspace"], fg=COLORS["text"], font=ui_font(10)
            ).pack(side="left")

        # --- coming next ----------------------------------------------------
        coming = ttk.Frame(page, style="Card.TFrame", padding=(18, 12))
        coming.grid(row=3, column=0, columnspan=2, sticky="nsew", pady=(12, 0))
        coming.columnconfigure(0, weight=1)
        coming.columnconfigure(1, weight=1)
        ttk.Label(coming, text="Coming next", style="CardTitle.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        ttk.Label(
            coming,
            text="The remaining modules are scaffolded and will be delivered in upcoming milestones.",
            style="CardText.TLabel",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 8))

        for index, (title, description) in enumerate(COMING_NEXT):
            tile = ttk.Frame(coming, style="SoftCard.TFrame", padding=(12, 7))
            tile.grid(
                row=2 + index // 2,
                column=index % 2,
                sticky="nsew",
                padx=(0 if index % 2 == 0 else 8, 0),
                pady=3,
            )
            ttk.Label(tile, text=title, style="TileTitle.TLabel").pack(anchor="w")
            ttk.Label(
                tile, text=description, style="TileText.TLabel", wraplength=400, justify="left"
            ).pack(anchor="w", pady=(2, 0))

        page.rowconfigure(3, weight=1)
        return page

    # -------------------------------------------------------------- placeholder
    def _build_placeholder(self, key: str) -> ttk.Frame:
        label = dict(NAV_ITEMS)[key]
        note = MODULE_NOTES.get(key, "")

        page = ttk.Frame(self._page_holder, style="App.TFrame")
        ttk.Label(page, text=label, style="PageTitle.TLabel").pack(anchor="w")
        ttk.Label(page, text="Planned module", style="PageSub.TLabel").pack(anchor="w", pady=(2, 18))

        card = ttk.Frame(page, style="Card.TFrame", padding=(24, 20))
        card.pack(fill="x")
        ttk.Label(card, text=f"{label} is not available in this build", style="CardTitle.TLabel").pack(
            anchor="w"
        )
        body = (f"{note} " if note else "") + (
            "The module folder is already scaffolded; its screens and business rules "
            f"will arrive in a later milestone (current build: v{__version__})."
        )
        ttk.Label(
            card, text=body, style="CardText.TLabel", wraplength=720, justify="left"
        ).pack(anchor="w", pady=(6, 14))
        ttk.Button(
            card,
            text="Back to Dashboard",
            style="Ghost.TButton",
            command=lambda: self._select("dashboard"),
            cursor="hand2",
        ).pack(anchor="w")
        return page

    # ------------------------------------------------------------------- clock
    def _tick(self) -> None:
        self._clock_var.set(datetime.now().strftime("%a, %d %b %Y  ·  %I:%M:%S %p"))
        self._clock_job = self.after(1000, self._tick)

    def _handle_logout(self) -> None:
        self._auth.logout(self._user)
        self._on_logout()

    def destroy(self) -> None:
        if self._clock_job is not None:
            try:
                self.after_cancel(self._clock_job)
            except tk.TclError:
                pass
            self._clock_job = None
        super().destroy()

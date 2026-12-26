"""Login and first-run administrator setup screen.

The view only collects input and shows messages. Every authentication rule
(password policy, hashing, lockout, audit logging) lives in ``AuthService``.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from forgepos import APP_NAME, __version__
from forgepos.modules.auth import AuthError, AuthService, InitialAdminData, User
from forgepos.ui.theme import COLORS, ui_font

FEATURES: tuple[str, ...] = (
    "Takeaway, Delivery & Dine-in billing",
    "Works offline with local data",
    "Secure role-based staff sign-in",
    "Thermal receipts & business reports",
)

_BRAND_WIDTH = 378
_WRAP = 450


class LoginView(ttk.Frame):
    """Sign-in form, or administrator setup form on first launch."""

    def __init__(
        self,
        parent: tk.Misc,
        auth: AuthService,
        on_login: Callable[[User], None],
        initial_notice: str | None = None,
    ) -> None:
        super().__init__(parent, style="App.TFrame", padding=18)
        self._auth = auth
        self._on_login = on_login
        self._busy = False

        # Per-form widgets (rebuilt when switching between setup and sign-in)
        self._form: ttk.Frame | None = None
        self._error_label: ttk.Label | None = None
        self._submit_button: ttk.Button | None = None
        self._first_entry: ttk.Entry | None = None
        self._password_entry: ttk.Entry | None = None
        self._confirm_entry: ttk.Entry | None = None
        self._show_password = tk.BooleanVar(value=False)
        self._username_var = tk.StringVar()
        self._password_var = tk.StringVar()
        self._confirm_var = tk.StringVar()
        self._fullname_var = tk.StringVar()
        self._initial_notice = initial_notice

        self._build_layout()

        if self._auth.needs_setup():
            self._build_setup_form()
        else:
            self._build_login_form(notice=initial_notice)

    # ----------------------------------------------------------------- layout
    def _build_layout(self) -> None:
        card = tk.Frame(
            self,
            bg=COLORS["workspace"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        card.pack(fill="both", expand=True)
        card.grid_columnconfigure(0, weight=0, minsize=_BRAND_WIDTH)
        card.grid_columnconfigure(1, weight=1)
        card.grid_rowconfigure(0, weight=1)

        brand = tk.Frame(card, bg=COLORS["sidebar"])
        brand.grid(row=0, column=0, sticky="nsew")

        form_panel = ttk.Frame(card, style="Form.TFrame", padding=(44, 30))
        form_panel.grid(row=0, column=1, sticky="nsew")
        form_panel.grid_columnconfigure(0, weight=1)
        form_panel.grid_rowconfigure(0, weight=1)

        self._build_brand(brand)
        self._form = ttk.Frame(form_panel, style="Form.TFrame")
        self._form.grid(row=0, column=0, sticky="nsew")

    def _build_brand(self, parent: tk.Frame) -> None:
        parent.grid_columnconfigure(0, weight=1)

        logo = tk.Label(
            parent,
            text="FP",
            bg=COLORS["primary"],
            fg=COLORS["white"],
            font=ui_font(16, "bold"),
            padx=12,
            pady=8,
        )
        logo.grid(row=0, column=0, sticky="w", padx=34, pady=(36, 18))

        tk.Label(
            parent, text=APP_NAME, bg=COLORS["sidebar"], fg=COLORS["white"], font=ui_font(28, "bold")
        ).grid(row=1, column=0, sticky="w", padx=34)
        tk.Label(
            parent,
            text="Restaurant Management & POS",
            bg=COLORS["sidebar"],
            fg="#B9CBD9",
            font=ui_font(11),
        ).grid(row=2, column=0, sticky="w", padx=34, pady=(2, 22))

        tk.Frame(parent, bg="#3B5064", height=1).grid(row=3, column=0, sticky="ew", padx=34)

        tk.Label(
            parent,
            text="A simple, dependable billing and management system for fast-food restaurants.",
            bg=COLORS["sidebar"],
            fg="#D7E0E8",
            font=ui_font(10),
            justify="left",
            wraplength=300,
        ).grid(row=4, column=0, sticky="w", padx=34, pady=(22, 16))

        for index, feature in enumerate(FEATURES):
            row = tk.Frame(parent, bg=COLORS["sidebar"])
            row.grid(row=5 + index, column=0, sticky="w", padx=34, pady=5)
            tk.Label(
                row, text="■", bg=COLORS["sidebar"], fg="#5FBF8E", font=ui_font(8)
            ).pack(side="left", padx=(0, 9))
            tk.Label(
                row, text=feature, bg=COLORS["sidebar"], fg="#D7E0E8", font=ui_font(10)
            ).pack(side="left")

        footer_row = 6 + len(FEATURES)
        parent.grid_rowconfigure(footer_row - 1, weight=1)  # spacer pushes footer down

        footer = tk.Frame(parent, bg=COLORS["sidebar"])
        footer.grid(row=footer_row, column=0, sticky="ew", padx=34, pady=(12, 28))
        tk.Label(
            footer,
            text="Developed by National Tech Forge",
            bg=COLORS["sidebar"],
            fg="#9DB2C2",
            font=ui_font(9, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            footer,
            text="Copyright © 2026 National Tech Forge. All Rights Reserved.",
            bg=COLORS["sidebar"],
            fg="#8097AA",
            font=ui_font(8),
            anchor="w",
        ).pack(fill="x", pady=(3, 0))

    # ------------------------------------------------------------------ forms
    def _reset_form(self) -> None:
        if self._form is None:
            return
        for child in self._form.winfo_children():
            child.destroy()
        self._error_label = None
        self._submit_button = None
        self._first_entry = None
        self._password_entry = None
        self._confirm_entry = None
        self._show_password.set(False)
        self._busy = False

    def _build_login_form(self, notice: str | None = None, username: str = "") -> None:
        self._reset_form()
        form = self._form
        if form is None:
            return
        form.grid_columnconfigure(0, weight=1)
        row = 0

        ttk.Label(form, text="Sign in", style="FormTitle.TLabel").grid(
            row=row, column=0, sticky="w"
        )
        row += 1
        ttk.Label(
            form,
            text="Welcome back. Enter your credentials to open ForgePOS.",
            style="FormSub.TLabel",
            wraplength=_WRAP,
            justify="left",
        ).grid(row=row, column=0, sticky="w", pady=(4, 16))
        row += 1

        if notice:
            banner = ttk.Frame(form, style="Notice.TFrame", padding=(12, 9))
            banner.grid(row=row, column=0, sticky="ew", pady=(0, 14))
            ttk.Label(
                banner,
                text=notice,
                style="NoticeText.TLabel",
                wraplength=_WRAP - 24,
                justify="left",
            ).pack(fill="x")
            row += 1

        self._username_var = tk.StringVar(value=username)
        self._password_var = tk.StringVar()

        ttk.Label(form, text="Username", style="Field.TLabel").grid(
            row=row, column=0, sticky="w"
        )
        row += 1
        self._first_entry = ttk.Entry(
            form, textvariable=self._username_var, style="Login.TEntry", font=ui_font(11)
        )
        self._first_entry.grid(row=row, column=0, sticky="ew", pady=(5, 13))
        row += 1

        ttk.Label(form, text="Password", style="Field.TLabel").grid(
            row=row, column=0, sticky="w"
        )
        row += 1
        self._password_entry = ttk.Entry(
            form,
            textvariable=self._password_var,
            style="Login.TEntry",
            font=ui_font(11),
            show="•",
        )
        self._password_entry.grid(row=row, column=0, sticky="ew", pady=(5, 6))
        row += 1

        ttk.Checkbutton(
            form,
            text="Show password",
            variable=self._show_password,
            command=self._toggle_password,
            style="Login.TCheckbutton",
            takefocus=False,
        ).grid(row=row, column=0, sticky="w", pady=(0, 10))
        row += 1

        self._error_label = ttk.Label(
            form, text="", style="Error.TLabel", wraplength=_WRAP, justify="left"
        )
        self._error_label.grid(row=row, column=0, sticky="w", pady=(0, 8))
        row += 1

        self._submit_button = ttk.Button(
            form,
            text="Sign In",
            style="Primary.TButton",
            command=self._submit_login,
            cursor="hand2",
        )
        self._submit_button.grid(row=row, column=0, sticky="ew", pady=(2, 0))
        row += 1

        ttk.Separator(form, orient="horizontal").grid(
            row=row, column=0, sticky="ew", pady=(24, 12)
        )
        row += 1
        ttk.Label(
            form,
            text=f"{APP_NAME} v{__version__}  ·  Secure local sign-in",
            style="WhiteMuted.TLabel",
        ).grid(row=row, column=0, sticky="w")

        for entry in (self._first_entry, self._password_entry):
            entry.bind("<Return>", lambda _event: self._submit_login())

        # If the username is already filled (after setup), start at the password.
        if username and self._password_entry is not None:
            self._password_entry.focus_set()
        elif self._first_entry is not None:
            self._first_entry.focus_set()

    def _build_setup_form(self) -> None:
        self._reset_form()
        form = self._form
        if form is None:
            return
        form.grid_columnconfigure(0, weight=1)
        row = 0

        ttk.Label(form, text="Create administrator account", style="FormTitle.TLabel").grid(
            row=row, column=0, sticky="w"
        )
        row += 1
        ttk.Label(
            form,
            text="First-time setup for this computer. This owner account will have full access.",
            style="FormSub.TLabel",
            wraplength=_WRAP,
            justify="left",
        ).grid(row=row, column=0, sticky="w", pady=(4, 12))
        row += 1

        if self._initial_notice:
            banner = ttk.Frame(form, style="Notice.TFrame", padding=(12, 9))
            banner.grid(row=row, column=0, sticky="ew", pady=(0, 12))
            ttk.Label(
                banner,
                text=self._initial_notice,
                style="NoticeText.TLabel",
                wraplength=_WRAP - 24,
                justify="left",
            ).pack(fill="x")
            row += 1

        self._fullname_var = tk.StringVar()
        self._username_var = tk.StringVar()
        self._password_var = tk.StringVar()
        self._confirm_var = tk.StringVar()

        self._fullname_entry, row = self._add_field(form, row, "Full name", self._fullname_var)
        username_entry, row = self._add_field(form, row, "Username", self._username_var)
        username_entry.bind("<Return>", lambda _event: self._submit_setup())

        self._password_entry, row = self._add_field(
            form,
            row,
            "Password",
            self._password_var,
            show="•",
            hint="At least 8 characters, including a letter and a digit.",
        )
        self._password_entry.bind("<Return>", lambda _event: self._submit_setup())

        self._confirm_entry, row = self._add_field(
            form, row, "Confirm password", self._confirm_var, show="•"
        )
        self._confirm_entry.bind("<Return>", lambda _event: self._submit_setup())
        self._fullname_entry.bind("<Return>", lambda _event: self._submit_setup())

        ttk.Checkbutton(
            form,
            text="Show passwords",
            variable=self._show_password,
            command=self._toggle_password,
            style="Login.TCheckbutton",
            takefocus=False,
        ).grid(row=row, column=0, sticky="w", pady=(0, 6))
        row += 1

        self._error_label = ttk.Label(
            form, text="", style="Error.TLabel", wraplength=_WRAP, justify="left"
        )
        self._error_label.grid(row=row, column=0, sticky="w", pady=(0, 6))
        row += 1

        self._submit_button = ttk.Button(
            form,
            text="Create Account & Continue",
            style="Primary.TButton",
            command=self._submit_setup,
            cursor="hand2",
        )
        self._submit_button.grid(row=row, column=0, sticky="ew", pady=(2, 0))
        row += 1

        ttk.Separator(form, orient="horizontal").grid(
            row=row, column=0, sticky="ew", pady=(14, 10)
        )
        row += 1
        ttk.Label(
            form,
            text="Accounts are stored on this computer and passwords are hashed.",
            style="WhiteMuted.TLabel",
            wraplength=_WRAP,
            justify="left",
        ).grid(row=row, column=0, sticky="w")

        if self._fullname_entry is not None:
            self._fullname_entry.focus_set()

    def _add_field(
        self,
        form: ttk.Frame,
        row: int,
        label: str,
        variable: tk.StringVar,
        *,
        show: str | None = None,
        hint: str | None = None,
    ) -> tuple[ttk.Entry, int]:
        ttk.Label(form, text=label, style="Field.TLabel").grid(
            row=row, column=0, sticky="w"
        )
        row += 1
        entry = ttk.Entry(
            form, textvariable=variable, style="Login.TEntry", font=ui_font(11)
        )
        if show:
            entry.configure(show=show)
        entry.grid(row=row, column=0, sticky="ew", pady=(4, 8))
        row += 1
        if hint:
            ttk.Label(
                form,
                text=hint,
                style="Hint.TLabel",
                wraplength=_WRAP,
                justify="left",
            ).grid(row=row, column=0, sticky="w", pady=(0, 7))
            row += 1
        return entry, row

    # ---------------------------------------------------------------- actions
    def _toggle_password(self) -> None:
        mask = "" if self._show_password.get() else "•"
        for entry in (self._password_entry, self._confirm_entry):
            if entry is not None and entry.winfo_exists():
                entry.configure(show=mask)

    def _set_error(self, message: str) -> None:
        if self._error_label is not None and self._error_label.winfo_exists():
            self._error_label.configure(text=message)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        if self._submit_button is not None and self._submit_button.winfo_exists():
            if busy:
                self._submit_button.state(["disabled"])
            else:
                self._submit_button.state(["!disabled"])
        if busy:
            self.update_idletasks()

    def _submit_login(self) -> None:
        if self._busy:
            return
        self._set_error("")
        self._set_busy(True)
        try:
            user = self._auth.authenticate(self._username_var.get(), self._password_var.get())
        except AuthError as exc:
            self._set_busy(False)
            self._set_error(str(exc))
            self._password_var.set("")
            if self._password_entry is not None and self._password_entry.winfo_exists():
                self._password_entry.focus_set()
            return
        self._set_busy(False)
        self._on_login(user)

    def _submit_setup(self) -> None:
        if self._busy:
            return
        self._set_error("")
        data = InitialAdminData(
            full_name=self._fullname_var.get(),
            username=self._username_var.get(),
            password=self._password_var.get(),
            confirm_password=self._confirm_var.get(),
        )
        self._set_busy(True)
        try:
            user = self._auth.create_initial_admin(data)
        except AuthError as exc:
            self._set_busy(False)
            self._set_error(str(exc))
            return
        # Setup complete: show the normal sign-in form with the new username.
        self._build_login_form(
            notice=f'Administrator account "{user.username}" created. Sign in to continue.',
            username=user.username,
        )

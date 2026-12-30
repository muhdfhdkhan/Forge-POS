"""Activation screen shown when a ForgePOS copy is moved to a new computer.

The view only collects the owner's e-mail code. All licensing rules (machine
fingerprint, signed records, OTP hashing, expiry and attempt limits) live in
``LicenseService``.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from forgepos import APP_NAME, __version__
from forgepos.core.errors import ForgeError
from forgepos.modules.licensing import LicenseService, LicenseStatus
from forgepos.ui.theme import COLORS, ui_font

_BRAND_WIDTH = 378
_WRAP = 470


class ActivationView(ttk.Frame):
    """'Send OTP' and 'Enter code' screen for a copied ForgePOS install."""

    def __init__(
        self,
        parent: tk.Misc,
        licensing: LicenseService,
        on_activated: Callable[[], None],
    ) -> None:
        super().__init__(parent, style="App.TFrame", padding=18)
        self._licensing = licensing
        self._on_activated = on_activated
        self._status: LicenseStatus = licensing.status()
        self._busy = False
        self._cooldown_job: str | None = None
        self._cooldown_left = 0

        self._code_var = tk.StringVar()
        self._status_var = tk.StringVar()
        self._cooldown_var = tk.StringVar()

        self._build_layout()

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
        self._build_brand(brand)

        panel = ttk.Frame(card, style="Form.TFrame", padding=(44, 32))
        panel.grid(row=0, column=1, sticky="nsew")
        panel.grid_columnconfigure(0, weight=1)
        self._build_form(panel)

    def _build_brand(self, parent: tk.Frame) -> None:
        parent.grid_columnconfigure(0, weight=1)

        tk.Label(
            parent,
            text="FP",
            bg=COLORS["primary"],
            fg=COLORS["white"],
            font=ui_font(16, "bold"),
            padx=12,
            pady=8,
        ).grid(row=0, column=0, sticky="w", padx=34, pady=(36, 18))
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
            text=(
                "This copy of ForgePOS was moved to another computer. "
                "Ask the owner for the activation code sent to their e-mail, then enter it here."
            ),
            bg=COLORS["sidebar"],
            fg="#D7E0E8",
            font=ui_font(10),
            justify="left",
            wraplength=300,
        ).grid(row=4, column=0, sticky="w", padx=34, pady=(22, 16))

        steps = (
            "1  Press Send OTP",
            "2  Check the ForgePOS owner e-mail inbox",
            "3  Enter the 6-digit code",
        )
        for index, step in enumerate(steps):
            row = tk.Frame(parent, bg=COLORS["sidebar"])
            row.grid(row=5 + index, column=0, sticky="w", padx=34, pady=5)
            tk.Label(
                row, text="■", bg=COLORS["sidebar"], fg="#5FBF8E", font=ui_font(8)
            ).pack(side="left", padx=(0, 9))
            tk.Label(
                row, text=step, bg=COLORS["sidebar"], fg="#D7E0E8", font=ui_font(10)
            ).pack(side="left")

        parent.grid_rowconfigure(5 + len(steps), weight=1)
        footer = tk.Frame(parent, bg=COLORS["sidebar"])
        footer.grid(row=6 + len(steps), column=0, sticky="ew", padx=34, pady=(12, 28))
        tk.Label(
            footer,
            text=f"{APP_NAME} v{__version__}  ·  Hardware-bound activation",
            bg=COLORS["sidebar"],
            fg="#9DB2C2",
            font=ui_font(9, "bold"),
            anchor="w",
        ).pack(fill="x")

    def _build_form(self, form: ttk.Frame) -> None:
        row = 0
        ttk.Label(form, text="Activate this computer", style="FormTitle.TLabel").grid(
            row=row, column=0, sticky="w"
        )
        row += 1
        ttk.Label(
            form,
            text=(
                "ForgePOS only runs on the computer where it was installed. To use this copy here, "
                "send a one-time code to the ForgePOS owner e-mail and enter it below."
            ),
            style="FormSub.TLabel",
            wraplength=_WRAP,
            justify="left",
        ).grid(row=row, column=0, sticky="w", pady=(4, 14))
        row += 1

        info = ttk.Frame(form, style="SoftCard.TFrame", padding=(12, 9))
        info.grid(row=row, column=0, sticky="ew", pady=(0, 14))
        info.grid_columnconfigure(1, weight=1)
        details = (
            ("Computer", self._status.machine_name),
            ("Computer ID", self._status.computer_id or "—"),
            (
                "Activation e-mail",
                self._status.owner_email_masked
                if self._status.activation_email_ready
                else "Not configured on this copy",
            ),
        )
        for index, (label, value) in enumerate(details):
            tk.Label(
                info, text=label.upper(), bg=COLORS["soft"], fg=COLORS["muted"], font=ui_font(8, "bold")
            ).grid(row=index, column=0, sticky="w", padx=(0, 12), pady=2)
            tk.Label(
                info, text=value, bg=COLORS["soft"], fg=COLORS["text"], font=ui_font(10, "bold")
            ).grid(row=index, column=1, sticky="w", pady=2)
        row += 1

        send_row = ttk.Frame(form, style="Form.TFrame")
        send_row.grid(row=row, column=0, sticky="w", pady=(0, 6))
        row += 1
        self._send_button = ttk.Button(
            send_row,
            text="Send OTP",
            style="Primary.TButton",
            command=self._send_otp,
            cursor="hand2",
        )
        self._send_button.pack(side="left")
        self._cooldown_label = ttk.Label(
            send_row, textvariable=self._cooldown_var, style="Hint.TLabel"
        )
        self._cooldown_label.pack(side="left", padx=(10, 0))

        self._status_label = ttk.Label(
            form,
            textvariable=self._status_var,
            style="SmallOk.TLabel",
            wraplength=_WRAP,
            justify="left",
        )
        self._status_label.grid(row=row, column=0, sticky="w", pady=(0, 12))
        row += 1

        ttk.Label(form, text="6-digit activation code", style="Field.TLabel").grid(
            row=row, column=0, sticky="w"
        )
        row += 1
        self._code_entry = ttk.Entry(
            form,
            textvariable=self._code_var,
            style="Login.TEntry",
            font=ui_font(14, "bold"),
            width=14,
        )
        self._code_entry.grid(row=row, column=0, sticky="w", pady=(5, 6))
        self._code_entry.bind("<Return>", lambda _event: self._activate())
        row += 1
        ttk.Label(
            form,
            text="The code is valid for 10 minutes and can be used once.",
            style="Hint.TLabel",
        ).grid(row=row, column=0, sticky="w", pady=(0, 10))
        row += 1

        self._error_label = ttk.Label(
            form, text="", style="Error.TLabel", wraplength=_WRAP, justify="left"
        )
        self._error_label.grid(row=row, column=0, sticky="w", pady=(0, 8))
        row += 1

        self._activate_button = ttk.Button(
            form,
            text="Activate ForgePOS",
            style="Primary.TButton",
            command=self._activate,
            cursor="hand2",
        )
        self._activate_button.grid(row=row, column=0, sticky="w", pady=(0, 0))
        row += 1

        ttk.Separator(form, orient="horizontal").grid(
            row=row, column=0, sticky="ew", pady=(20, 10)
        )
        row += 1
        ttk.Label(
            form,
            text=(
                "Activation codes are sent automatically to the ForgePOS owner e-mail. "
                "No Gmail password or SMTP setup is needed; the computer needs internet access."
            ),
            style="WhiteMuted.TLabel",
            wraplength=_WRAP,
            justify="left",
        ).grid(row=row, column=0, sticky="w")

    # ---------------------------------------------------------------- actions
    def _set_error(self, message: str) -> None:
        if self._error_label.winfo_exists():
            self._error_label.configure(text=message)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        state = ["disabled"] if busy else ["!disabled"]
        for button in (self._send_button, self._activate_button):
            button.state(state)
        if busy:
            self.update_idletasks()

    def _start_cooldown(self, seconds: int) -> None:
        self._cooldown_left = max(0, int(seconds))
        self._tick_cooldown()

    def _tick_cooldown(self) -> None:
        if not self.winfo_exists():
            return
        if self._cooldown_left > 0:
            self._cooldown_var.set(f"You can resend in {self._cooldown_left}s")
            self._send_button.state(["disabled"])
            self._cooldown_left -= 1
            self._cooldown_job = self.after(1000, self._tick_cooldown)
        else:
            self._cooldown_var.set("")
            if not self._busy:
                self._send_button.state(["!disabled"])
            self._cooldown_job = None

    def _send_otp(self) -> None:
        if self._busy:
            return
        self._set_error("")
        self._set_busy(True)
        try:
            result = self._licensing.request_otp()
        except (ForgeError, OSError) as exc:
            self._set_busy(False)
            self._set_error(str(exc))
            return
        self._set_busy(False)
        masked = result.get("email", "the owner's e-mail")
        minutes = result.get("expires_in_minutes", 10)
        if result.get("activation_required"):
            self._status_var.set(
                f"Check {masked} and click the one-time \"Activate form\" link from GForms. "
                f"Your code will then arrive in the same inbox (valid for {minutes} minutes)."
            )
        else:
            self._status_var.set(
                f"Code sent to {masked}. Enter the 6-digit code below (valid for {minutes} minutes)."
            )
        self._start_cooldown(int(result.get("resend_after_seconds", 60)))
        self._code_var.set("")
        self._code_entry.focus_set()

    def _activate(self) -> None:
        if self._busy:
            return
        self._set_error("")
        self._set_busy(True)
        try:
            self._licensing.verify_otp(self._code_var.get())
        except (ForgeError, OSError) as exc:
            self._set_busy(False)
            self._set_error(str(exc))
            self._code_var.set("")
            return
        self._set_busy(False)
        self._on_activated()

    def destroy(self) -> None:
        if self._cooldown_job is not None:
            try:
                self.after_cancel(self._cooldown_job)
            except tk.TclError:
                pass
            self._cooldown_job = None
        super().destroy()

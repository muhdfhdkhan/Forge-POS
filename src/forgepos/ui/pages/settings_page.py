"""Settings page: restaurant profile, receipt/currency, tax, backups and register rules."""

from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, ttk
from typing import Callable

from forgepos.core.errors import ForgeError
from forgepos.ui.pages.base import BasePage
from forgepos.ui.pages.common import ScrollArea
from forgepos.ui.theme import COLORS, ui_font

WIDTH_OPTIONS: tuple[str, ...] = ("80 mm", "58 mm")


class SettingsPage(BasePage):
    def build(self, **_: object) -> None:
        values = self.services.settings.get_all()

        self.name_var = tk.StringVar(value=values.get("restaurant_name", ""))
        self.phone_var = tk.StringVar(value=values.get("restaurant_phone", ""))
        self.address_var = tk.StringVar(value=values.get("restaurant_address", ""))
        self.logo_var = tk.StringVar(value=values.get("restaurant_logo", ""))
        self.code_var = tk.StringVar(value=values.get("currency_code", ""))
        self.symbol_var = tk.StringVar(value=values.get("currency_symbol", ""))
        self.footer_var = tk.StringVar(value=values.get("receipt_footer", ""))
        stored_width = values.get("receipt_width", "80")
        self.width_var = tk.StringVar(value=f"{stored_width} mm")
        self.backup_var = tk.StringVar(value=values.get("backup_location", ""))
        self.tax_enabled_var = tk.BooleanVar(value=values.get("tax_enabled") == "1")
        self.tax_var = tk.StringVar(value=values.get("tax_percent", "0"))
        self.auto_close_var = tk.BooleanVar(value=values.get("auto_close_enabled") == "1")
        self.time_var = tk.StringVar(value=values.get("closing_time", "23:59"))
        self.grace_var = tk.StringVar(value=values.get("auto_close_grace_minutes", "15"))

        # ---- heading with save action ---------------------------------------
        head = ttk.Frame(self, style="App.TFrame")
        head.pack(fill="x", padx=16, pady=(12, 8))
        titles = ttk.Frame(head, style="App.TFrame")
        titles.pack(side="left")
        ttk.Label(titles, text="Settings", style="PageTitle.TLabel").pack(anchor="w")
        ttk.Label(
            titles,
            text="Restaurant profile, receipts, tax, register closing rules and backups. Changes apply immediately after saving.",
            style="PageSub.TLabel",
        ).pack(anchor="w", pady=(1, 0))
        ttk.Button(
            head, text="Save Settings", style="Primary.TButton", command=self._save, cursor="hand2"
        ).pack(side="right")
        self._status_label = tk.Label(
            head,
            text="",
            bg=COLORS["bg"],
            fg=COLORS["success"],
            font=ui_font(10, "bold"),
            wraplength=380,
            justify="right",
        )
        self._status_label.pack(side="right", padx=(0, 12))

        area = ScrollArea(self, bg=COLORS["bg"])
        area.pack(fill="both", expand=True, padx=(16, 8), pady=(0, 12))
        body = ttk.Frame(area.body, style="App.TFrame")
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1, uniform="settings")
        body.columnconfigure(1, weight=1, uniform="settings")
        left = ttk.Frame(body, style="App.TFrame")
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        right = ttk.Frame(body, style="App.TFrame")
        right.grid(row=0, column=1, sticky="nsew", padx=(5, 0))

        # ---- restaurant profile ---------------------------------------------
        profile = self.card(left, padding=(12, 10))
        profile.pack(fill="x", pady=(0, 10))
        self._heading(profile, "Restaurant Profile", "Shown in the header and printed on receipts.")
        grid, add = self._form(profile)
        add("Restaurant name", ttk.Entry(grid, textvariable=self.name_var, style="Form.TEntry"))
        add("Phone", ttk.Entry(grid, textvariable=self.phone_var, style="Form.TEntry"))
        add("Address", ttk.Entry(grid, textvariable=self.address_var, style="Form.TEntry"))
        logo_box = ttk.Frame(grid, style="White.TFrame")
        ttk.Entry(logo_box, textvariable=self.logo_var, style="Form.TEntry").pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(
            logo_box, text="Browse…", style="SmallGhost.TButton", command=self._browse_logo, cursor="hand2"
        ).pack(side="left", padx=(6, 0))
        add("Logo file", logo_box, hint="Optional PNG/JPG image shown on printed receipts.")

        # ---- receipt & currency --------------------------------------------
        receipt = self.card(left, padding=(12, 10))
        receipt.pack(fill="x", pady=(0, 10))
        self._heading(receipt, "Receipt & Currency", "Used for every amount and printed receipt.")
        grid, add = self._form(receipt)
        add("Currency code", ttk.Entry(grid, textvariable=self.code_var, style="Form.TEntry"), stretch=False)
        add("Currency symbol", ttk.Entry(grid, textvariable=self.symbol_var, style="Form.TEntry"), stretch=False)
        add("Receipt footer", ttk.Entry(grid, textvariable=self.footer_var, style="Form.TEntry"))
        width_box = ttk.Combobox(
            grid,
            textvariable=self.width_var,
            values=WIDTH_OPTIONS,
            state="readonly",
            style="Form.TCombobox",
            width=9,
        )
        add("Receipt width", width_box, stretch=False, hint="Thermal paper width: 80 mm standard or 58 mm compact.")

        # ---- backup ---------------------------------------------------------
        backup = self.card(left, padding=(12, 10))
        backup.pack(fill="x")
        self._heading(backup, "Backup Folder", "Where database backup copies will be stored.")
        grid, add = self._form(backup)
        backup_box = ttk.Frame(grid, style="White.TFrame")
        ttk.Entry(backup_box, textvariable=self.backup_var, style="Form.TEntry").pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(
            backup_box, text="Browse…", style="SmallGhost.TButton", command=self._browse_backup, cursor="hand2"
        ).pack(side="left", padx=(6, 0))
        add("Folder", backup_box)

        # ---- tax ------------------------------------------------------------
        tax = self.card(right, padding=(12, 10))
        tax.pack(fill="x", pady=(0, 10))
        self._heading(tax, "Tax", "Tax is calculated on the discounted subtotal and rounded to the nearest paisa.")
        grid, add = self._form(tax)
        add(
            "",
            ttk.Checkbutton(
                grid,
                text="Charge tax on orders",
                variable=self.tax_enabled_var,
                style="Form.TCheckbutton",
            ),
            stretch=False,
        )
        add(
            "Tax percent (%)",
            ttk.Entry(grid, textvariable=self.tax_var, style="Form.TEntry", width=9),
            stretch=False,
            hint="Enter a rate between 0 and 100. Tax must be turned off when the rate is 0.",
        )

        # ---- register closing ----------------------------------------------
        closing = self.card(right, padding=(12, 10))
        closing.pack(fill="x")
        self._heading(
            closing,
            "Register Closing",
            "Automatic end-of-day closing of open shifts. Changes are checked by ForgePOS while it is running.",
        )
        grid, add = self._form(closing)
        add(
            "",
            ttk.Checkbutton(
                grid,
                text="Automatically close open shifts",
                variable=self.auto_close_var,
                style="Form.TCheckbutton",
            ),
            stretch=False,
        )
        add(
            "Closing time (HH:MM)",
            ttk.Entry(grid, textvariable=self.time_var, style="Form.TEntry", width=9),
            stretch=False,
            hint="24-hour format, for example 23:30.",
        )
        add(
            "Grace period (minutes)",
            ttk.Entry(grid, textvariable=self.grace_var, style="Form.TEntry", width=9),
            stretch=False,
            hint="Whole number from 0 to 240 minutes after closing time before the shift is auto-closed.",
        )
        ttk.Label(
            closing,
            text="Auto-close records expected cash only and never invents a counted amount or difference.",
            style="CardText.TLabel",
            wraplength=520,
            justify="left",
        ).pack(anchor="w", pady=(8, 0))

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _heading(card: ttk.Frame, title: str, subtitle: str) -> None:
        ttk.Label(card, text=title, style="CardTitle.TLabel").pack(anchor="w")
        ttk.Label(
            card, text=subtitle, style="CardText.TLabel", wraplength=520, justify="left"
        ).pack(anchor="w", pady=(1, 0))

    @staticmethod
    def _form(card: ttk.Frame) -> tuple[ttk.Frame, Callable[..., None]]:
        grid = ttk.Frame(card, style="White.TFrame")
        grid.pack(fill="x", pady=(7, 0))
        grid.columnconfigure(1, weight=1)
        counter = {"row": 0}

        def add(label: str, widget: tk.Misc, *, hint: str | None = None, stretch: bool = True) -> None:
            row = counter["row"]
            ttk.Label(grid, text=label, style="FieldInline.TLabel").grid(
                row=row, column=0, sticky="w", padx=(0, 12), pady=(0, 5)
            )
            widget.grid(row=row, column=1, sticky="ew" if stretch else "w", pady=(0, 5))
            row += 1
            if hint:
                ttk.Label(
                    grid,
                    text=hint,
                    style="Hint.TLabel",
                    wraplength=340,
                    justify="left",
                ).grid(row=row, column=1, sticky="w", pady=(0, 5))
                row += 1
            counter["row"] = row

        return grid, add

    def _browse_logo(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="Choose restaurant logo",
            filetypes=[("Image files", "*.png *.jpg *.jpeg *.gif *.bmp"), ("All files", "*.*")],
        )
        if path:
            self.logo_var.set(path)

    def _browse_backup(self) -> None:
        path = filedialog.askdirectory(parent=self, title="Choose backup folder")
        if path:
            self.backup_var.set(path)

    def _set_status(self, message: str, *, error: bool) -> None:
        self._status_label.configure(
            text=message, fg=COLORS["error"] if error else COLORS["success"]
        )

    # -------------------------------------------------------------------- save
    def _save(self) -> None:
        width = self.width_var.get().strip().split(" ")[0] if self.width_var.get().strip() else ""
        values: dict[str, str] = {
            "restaurant_name": self.name_var.get(),
            "restaurant_phone": self.phone_var.get(),
            "restaurant_address": self.address_var.get(),
            "restaurant_logo": self.logo_var.get(),
            "currency_code": self.code_var.get(),
            "currency_symbol": self.symbol_var.get(),
            "receipt_footer": self.footer_var.get(),
            "receipt_width": width,
            "backup_location": self.backup_var.get(),
            "tax_enabled": "1" if self.tax_enabled_var.get() else "0",
            "tax_percent": self.tax_var.get(),
            "auto_close_enabled": "1" if self.auto_close_var.get() else "0",
            "closing_time": self.time_var.get(),
            "auto_close_grace_minutes": self.grace_var.get(),
        }
        try:
            updated = self.services.settings.update(self.user, values)
        except (ForgeError, ValueError) as exc:
            self._set_status(str(exc), error=True)
            return
        self.symbol = updated.get("currency_symbol") or "Rs."
        self.shell.refresh_header()
        self._set_status("Settings saved.", error=False)

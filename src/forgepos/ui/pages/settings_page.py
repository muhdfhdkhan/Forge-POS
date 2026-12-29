"""Settings page: restaurant profile, receipts, printing, backups, activation and reset."""

from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Callable

from forgepos.core.branding import resolve_logo, validate_logo_file
from forgepos.core.errors import ForgeError
from forgepos.modules.backup import BackupFile, format_size
from forgepos.modules.settings.service import PRINT_MODES
from forgepos.ui.logo import load_logo_photo
from forgepos.ui.pages.base import BasePage
from forgepos.ui.pages.common import ScrollArea
from forgepos.ui.theme import COLORS, ui_font

WIDTH_OPTIONS: tuple[str, ...] = ("80 mm", "58 mm")
PRINT_MODE_LABELS: dict[str, str] = {
    "customer": "Customer receipt only",
    "kitchen": "Kitchen slip only",
    "both": "Both receipt and kitchen slip",
}
PRINT_MODE_CODES: dict[str, str] = {label: code for code, label in PRINT_MODE_LABELS.items()}
PRINT_TRANSPORT_LABELS: dict[str, str] = {
    "auto": "Auto (thermal ESC/POS or Windows driver)",
    "raw": "Thermal printer (raw ESC/POS)",
    "gdi": "Windows printer driver (graphics)",
}
PRINT_TRANSPORT_CODES: dict[str, str] = {
    label: code for code, label in PRINT_TRANSPORT_LABELS.items()
}


class SettingsPage(BasePage):
    def build(self, **_: object) -> None:
        values = self.services.settings.get_all()

        self.name_var = tk.StringVar(value=values.get("restaurant_name", ""))
        self.phone_var = tk.StringVar(value=values.get("restaurant_phone", ""))
        self.address_var = tk.StringVar(value=values.get("restaurant_address", ""))
        self.logo_var = tk.StringVar(value=values.get("restaurant_logo", ""))
        self.code_var = tk.StringVar(value=values.get("currency_code", ""))
        self.symbol_var = tk.StringVar(value=values.get("currency_symbol", ""))
        stored_width = values.get("receipt_width", "80")
        self.width_var = tk.StringVar(value=f"{stored_width} mm")
        self.backup_var = tk.StringVar(value=values.get("backup_location", ""))
        self.tax_enabled_var = tk.BooleanVar(value=values.get("tax_enabled") == "1")
        self.tax_var = tk.StringVar(value=values.get("tax_percent", "0"))
        self.auto_close_var = tk.BooleanVar(value=values.get("auto_close_enabled") == "1")
        self.time_var = tk.StringVar(value=values.get("closing_time", "23:59"))
        self.grace_var = tk.StringVar(value=values.get("auto_close_grace_minutes", "15"))

        # ---- printing -------------------------------------------------------
        stored_mode = values.get("print_mode", "both")
        self.print_mode_var = tk.StringVar(
            value=PRINT_MODE_LABELS.get(stored_mode, PRINT_MODE_LABELS["both"])
        )
        stored_transport = values.get("print_transport", "auto")
        self.print_transport_var = tk.StringVar(
            value=PRINT_TRANSPORT_LABELS.get(stored_transport, PRINT_TRANSPORT_LABELS["auto"])
        )
        self.receipt_printer_var = tk.StringVar(value=values.get("receipt_printer", ""))
        self.kitchen_printer_var = tk.StringVar(value=values.get("kitchen_printer", ""))
        self.kitchen_prices_var = tk.BooleanVar(value=values.get("kitchen_show_prices") == "1")
        self._print_note_var = tk.StringVar(value="")
        try:
            self._printers: list[str] = list(self.services.printing.available_printers())
        except Exception:  # pragma: no cover - printer lookup must not break Settings
            self._printers = []

        # ---- scheduled backups ---------------------------------------------
        self.backup_enabled_var = tk.BooleanVar(value=values.get("backup_enabled") == "1")
        self.backup_times_var = tk.StringVar(value=values.get("backup_times", ""))
        self.backup_retention_var = tk.StringVar(value=values.get("backup_retention", "30"))
        self._backup_info_var = tk.StringVar(value="")
        self._backup_files: dict[str, BackupFile] = {}

        # ---- activation e-mail ---------------------------------------------
        self.license_email_var = tk.StringVar(value=values.get("license_email", ""))
        self.smtp_host_var = tk.StringVar(value=values.get("smtp_host", "smtp.gmail.com"))
        self.smtp_port_var = tk.StringVar(value=values.get("smtp_port", "587"))
        self.smtp_username_var = tk.StringVar(value=values.get("smtp_username", ""))
        self.smtp_password_var = tk.StringVar()
        self._activation_original = {
            "license_email": values.get("license_email", ""),
            "smtp_host": values.get("smtp_host", "smtp.gmail.com"),
            "smtp_port": values.get("smtp_port", "587"),
            "smtp_username": values.get("smtp_username", ""),
        }
        self._activation_status_var = tk.StringVar(value="")
        self._activation_note_var = tk.StringVar(value="")

        # ---- reset ----------------------------------------------------------
        self._reset_password_var = tk.StringVar()
        self._reset_confirm_var = tk.StringVar()
        self._reset_note_var = tk.StringVar(value="")

        # ---- heading with save action ---------------------------------------
        head = ttk.Frame(self, style="App.TFrame")
        head.pack(fill="x", padx=16, pady=(12, 8))
        titles = ttk.Frame(head, style="App.TFrame")
        titles.pack(side="left")
        ttk.Label(titles, text="Settings", style="PageTitle.TLabel").pack(anchor="w")
        ttk.Label(
            titles,
            text="Restaurant profile, receipts, printing, backups, activation and register rules. Changes apply after saving.",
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

        self._build_profile(left)
        self._build_receipt(left)
        self._build_tax(left)
        self._build_closing(left)
        self._build_reset(left)
        self._build_printing(right)
        self._build_backups(right)
        self._build_activation(right)

        self._refresh_activation_status()
        self.reload_backups()

    # ---------------------------------------------------------------- profile
    def _build_profile(self, column: ttk.Frame) -> None:
        profile = self.card(column, padding=(12, 10))
        profile.pack(fill="x", pady=(0, 10))
        self._heading(profile, "Restaurant Profile", "Shown in the header and printed on receipts.")
        grid, add = self._form(profile)
        add("Restaurant name", ttk.Entry(grid, textvariable=self.name_var, style="Form.TEntry"))
        add(
            "Phone",
            ttk.Entry(grid, textvariable=self.phone_var, style="Form.TEntry"),
            hint="Separate two numbers with a comma to print both on customer receipts.",
        )
        add(
            "Address",
            ttk.Entry(grid, textvariable=self.address_var, style="Form.TEntry"),
            hint="Address line and city, for example: 12 Mall Road, Lahore.",
        )
        logo_box = ttk.Frame(grid, style="White.TFrame")
        ttk.Entry(logo_box, textvariable=self.logo_var, style="Form.TEntry").pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(
            logo_box, text="Browse…", style="SmallGhost.TButton", command=self._browse_logo, cursor="hand2"
        ).pack(side="left", padx=(6, 0))
        ttk.Button(
            logo_box, text="Remove", style="SmallGhost.TButton", command=self._remove_logo, cursor="hand2"
        ).pack(side="left", padx=(4, 0))
        add(
            "Logo file",
            logo_box,
            hint="Optional PNG/JPG image. It is copied into ForgePOS data and shown in the header and on customer receipts.",
        )
        self._logo_photo: object | None = None
        logo_preview = tk.Frame(
            grid,
            bg=COLORS["soft"],
            highlightbackground=COLORS["border_soft"],
            highlightthickness=1,
            height=78,
        )
        logo_preview.grid_propagate(False)
        logo_preview.configure(width=190)
        self._logo_preview_label = tk.Label(
            logo_preview,
            bg=COLORS["soft"],
            fg=COLORS["muted"],
            font=ui_font(9),
            text="No logo selected",
        )
        self._logo_preview_label.pack(expand=True)
        add("", logo_preview, stretch=False)
        self._refresh_logo_preview()

    def _build_receipt(self, column: ttk.Frame) -> None:
        receipt = self.card(column, padding=(12, 10))
        receipt.pack(fill="x", pady=(0, 10))
        self._heading(receipt, "Receipt & Currency", "Used for every amount and printed receipt.")
        grid, add = self._form(receipt)
        add("Currency code", ttk.Entry(grid, textvariable=self.code_var, style="Form.TEntry"), stretch=False)
        add("Currency symbol", ttk.Entry(grid, textvariable=self.symbol_var, style="Form.TEntry"), stretch=False)
        width_box = ttk.Combobox(
            grid,
            textvariable=self.width_var,
            values=WIDTH_OPTIONS,
            state="readonly",
            style="Form.TCombobox",
            width=9,
        )
        add("Receipt width", width_box, stretch=False, hint="Thermal paper width: 80 mm standard or 58 mm compact.")

    def _build_tax(self, column: ttk.Frame) -> None:
        tax = self.card(column, padding=(12, 10))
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

    def _build_closing(self, column: ttk.Frame) -> None:
        closing = self.card(column, padding=(12, 10))
        closing.pack(fill="x", pady=(0, 10))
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

    # ---------------------------------------------------------------- printing
    def _build_printing(self, column: ttk.Frame) -> None:
        printing = self.card(column, padding=(12, 10))
        printing.pack(fill="x", pady=(0, 10))
        self._heading(
            printing,
            "Printing",
            "Choose what the Sale Complete pop-up offers and which Windows printers receive receipts, kitchen slips and vouchers.",
        )
        grid, add = self._form(printing)
        add(
            "Default print choice",
            ttk.Combobox(
                grid,
                textvariable=self.print_mode_var,
                values=tuple(PRINT_MODE_LABELS.values()),
                state="readonly",
                style="Form.TCombobox",
                width=28,
            ),
            stretch=False,
            hint="Pre-selected in the Sale Complete pop-up after every sale. Staff can still pick another option for that sale.",
        )
        add(
            "Printing method",
            ttk.Combobox(
                grid,
                textvariable=self.print_transport_var,
                values=tuple(PRINT_TRANSPORT_LABELS.values()),
                state="readonly",
                style="Form.TCombobox",
                width=38,
            ),
            stretch=False,
            hint="Auto sends raw ESC/POS to thermal receipt printers and uses the Windows printer driver for office printers, PDF and OneNote. Override only if needed.",
        )
        printer_values = tuple(self._printers)
        add(
            "Receipt printer",
            ttk.Combobox(
                grid,
                textvariable=self.receipt_printer_var,
                values=printer_values,
                style="Form.TCombobox",
                width=30,
            ),
            stretch=False,
            hint="Windows printer name for customer receipts, purchase vouchers and reports. Leave blank to preview only.",
        )
        add(
            "Kitchen printer",
            ttk.Combobox(
                grid,
                textvariable=self.kitchen_printer_var,
                values=printer_values,
                style="Form.TCombobox",
                width=30,
            ),
            stretch=False,
            hint="Windows printer name for kitchen slips. Leave blank to skip kitchen printing (slips are still previewed).",
        )
        add(
            "",
            ttk.Checkbutton(
                grid,
                text="Show prices on kitchen slips",
                variable=self.kitchen_prices_var,
                style="Form.TCheckbutton",
            ),
            stretch=False,
        )
        test_row = ttk.Frame(grid, style="White.TFrame")
        ttk.Button(
            test_row,
            text="Print Test Page",
            style="SmallGhost.TButton",
            command=self._print_test_page,
            cursor="hand2",
        ).pack(side="left")
        self._print_note_label = tk.Label(
            test_row,
            textvariable=self._print_note_var,
            bg=COLORS["workspace"],
            fg=COLORS["muted"],
            font=ui_font(9),
            wraplength=300,
            justify="left",
            anchor="w",
        )
        self._print_note_label.pack(side="left", padx=(10, 0))
        add("", test_row)
        if not self._printers:
            ttk.Label(
                printing,
                text="Windows did not report any installed printers. You can still type a printer name above; printed slips stay as previews until a printer is set.",
                style="CardText.TLabel",
                wraplength=520,
                justify="left",
            ).pack(anchor="w", pady=(6, 0))

    def _print_test_page(self) -> None:
        printer = self.receipt_printer_var.get().strip()
        try:
            job = self.services.printing.print_test_page(self.user, printer)
        except (ForgeError, ValueError) as exc:
            self._set_print_note(str(exc), error=True)
            return
        if job.status == "printed":
            self._set_print_note(f"Test page sent to {printer}.", error=False)
        else:
            detail = (job.error or "printer did not respond").rstrip(".")
            self._set_print_note(
                f"Test page failed: {detail}. Check the printer name and that it is online.",
                error=True,
            )

    def _set_print_note(self, message: str, *, error: bool) -> None:
        self._print_note_var.set(message)
        self._print_note_label.configure(fg=COLORS["error"] if error else COLORS["success"])

    # ---------------------------------------------------------------- backups
    def _build_backups(self, column: ttk.Frame) -> None:
        backup = self.card(column, padding=(12, 10))
        backup.pack(fill="x", pady=(0, 10))
        self._heading(
            backup,
            "Backups & Restore",
            "Backup Now copies the database to the chosen folder. Scheduled backups run at the times below while ForgePOS is open (a missed time runs at the next launch).",
        )
        grid, add = self._form(backup)
        backup_box = ttk.Frame(grid, style="White.TFrame")
        ttk.Entry(backup_box, textvariable=self.backup_var, style="Form.TEntry").pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(
            backup_box, text="Browse…", style="SmallGhost.TButton", command=self._browse_backup, cursor="hand2"
        ).pack(side="left", padx=(6, 0))
        add("Backup folder", backup_box, hint="Leave blank to use the default ForgePOS data folder (backups subfolder).")
        add(
            "",
            ttk.Checkbutton(
                grid,
                text="Run automatic backups on this computer",
                variable=self.backup_enabled_var,
                style="Form.TCheckbutton",
            ),
            stretch=False,
        )
        add(
            "Backup times",
            ttk.Entry(grid, textvariable=self.backup_times_var, style="Form.TEntry"),
            hint="One or more 24-hour times separated by commas, for example 14:00, 22:30. Up to 12 times per day.",
        )
        add(
            "Backups to keep",
            ttk.Entry(grid, textvariable=self.backup_retention_var, style="Form.TEntry", width=8),
            stretch=False,
            hint="Oldest automatic and manual backups beyond this number are removed (1–365).",
        )

        buttons = ttk.Frame(backup, style="White.TFrame")
        buttons.pack(fill="x", pady=(8, 0))
        ttk.Button(
            buttons, text="Backup Now", style="SmallPrimary.TButton", command=self._backup_now, cursor="hand2"
        ).pack(side="left")
        ttk.Button(
            buttons, text="Upload Backup & Restore…", style="SmallGhost.TButton", command=self._upload_restore_backup, cursor="hand2"
        ).pack(side="left", padx=(6, 0))
        ttk.Button(
            buttons, text="Restore Selected", style="SmallGhost.TButton", command=self._restore_selected, cursor="hand2"
        ).pack(side="left", padx=(6, 0))
        ttk.Button(
            buttons, text="Refresh List", style="SmallGhost.TButton", command=self.reload_backups, cursor="hand2"
        ).pack(side="left", padx=(6, 0))
        ttk.Label(
            buttons, text="Backup Now uses the saved folder.", style="Hint.TLabel"
        ).pack(side="left", padx=(10, 0))

        self._backup_info_label = tk.Label(
            backup,
            textvariable=self._backup_info_var,
            bg=COLORS["workspace"],
            fg=COLORS["muted"],
            font=ui_font(9),
            anchor="w",
            justify="left",
            wraplength=520,
        )
        self._backup_info_label.pack(fill="x", pady=(7, 5))

        wrap, self._backup_tree = self.make_tree(
            backup,
            ("file", "modified", "size", "kind"),
            {"file": "Backup File", "modified": "Modified", "size": "Size", "kind": "Type"},
            {"file": 250, "modified": 135, "size": 70, "kind": 75},
            anchors={"size": "e"},
            stretch={"file": True},
            height=5,
        )
        wrap.pack(fill="x")
        self._backup_tree.bind("<Double-1>", lambda _event: self._restore_selected())
        ttk.Label(
            backup,
            text="Upload Backup & Restore lets you choose a ForgePOS backup file from anywhere on this PC (for example a USB drive). It is validated, saved into the backup folder as an uploaded copy, then restored with a safety backup first.",
            style="CardText.TLabel",
            wraplength=520,
            justify="left",
        ).pack(anchor="w", pady=(6, 0))

    def reload_backups(self) -> None:
        """Refresh the backup file list and last-run summary."""
        if not hasattr(self, "_backup_tree") or not self._backup_tree.winfo_exists():
            return
        try:
            files = self.services.backup.list_backup_files()
            history = self.services.backup.list_history(limit=1)
            folder = self.services.backup.target_dir()
            retention = self.services.settings.get("backup_retention") or "30"
        except (ForgeError, ValueError) as exc:
            self._backup_info_var.set(str(exc))
            return
        self._backup_files = {item.name: item for item in files}
        self._backup_tree.delete(*self._backup_tree.get_children())
        for index, item in enumerate(files):
            tags: tuple[str, ...] = ("odd",) if index % 2 else ()
            self._backup_tree.insert(
                "",
                "end",
                iid=item.name,
                values=(
                    item.name,
                    item.modified_at,
                    format_size(item.size_bytes),
                    "Safety" if item.is_pre_safety else "Regular",
                ),
                tags=tags,
            )
        last = "never"
        if history:
            record = history[0]
            last = f"{record.created_at} ({record.trigger}, {record.file_name})"
        self._backup_info_var.set(
            f"Folder: {folder}  ·  {len(files)} backup file(s), keeping newest {retention}  ·  Last backup: {last}"
        )

    def _backup_now(self) -> None:
        try:
            record = self.services.backup.backup_now(self.user)
        except (ForgeError, ValueError, OSError) as exc:
            self._set_status(f"Backup failed: {exc}", error=True)
            return
        self.reload_backups()
        self._set_status(f"Backup created: {record.file_name}", error=False)

    def _restore_selected(self) -> None:
        selection = self._backup_tree.selection()
        if not selection:
            self._set_status("Select a backup file to restore first.", error=True)
            return
        item = self._backup_files.get(selection[0])
        if item is None:
            return
        confirmed = messagebox.askyesno(
            "ForgePOS — Restore Backup",
            (
                f"Restore {item.name}?\n\n"
                "The current database, products, sales, staff and settings will be replaced with "
                "the contents of this backup. A safety backup of the current data is saved first. "
                "You will be signed out and must sign in again with an account from the restored backup."
            ),
            parent=self,
        )
        if not confirmed:
            return
        try:
            self.services.backup.restore_backup(self.user, item.path)
        except (ForgeError, ValueError, OSError) as exc:
            self._set_status(f"Restore failed: {exc}", error=True)
            return
        self.services.on_restore()

    def _upload_restore_backup(self) -> None:
        chosen = filedialog.askopenfilename(
            parent=self,
            title="ForgePOS — Upload Backup File to Restore",
            filetypes=(("ForgePOS backups", "*.db"), ("All files", "*.*")),
        )
        if not chosen:
            return
        try:
            source_path = self.services.backup.validate_backup_file(self.user, chosen)
        except (ForgeError, ValueError, OSError) as exc:
            self._set_status(f"Restore failed: {exc}", error=True)
            return
        confirmed = messagebox.askyesno(
            "ForgePOS — Upload & Restore Backup",
            (
                f"Upload and restore {source_path.name}?\n\n"
                "The file is checked and saved into the backup folder as an uploaded copy, then "
                "its contents replace the current database, products, sales, staff and settings. "
                "A safety backup of the current data is saved first. The original file is not changed. "
                "You will be signed out and must sign in again with an account from the restored backup."
            ),
            parent=self,
        )
        if not confirmed:
            return
        try:
            self.services.backup.restore_uploaded_backup(self.user, source_path)
        except (ForgeError, ValueError, OSError) as exc:
            self._set_status(f"Restore failed: {exc}", error=True)
            return
        self.services.on_restore()

    # -------------------------------------------------------------- activation
    def _build_activation(self, column: ttk.Frame) -> None:
        card = self.card(column, padding=(12, 10))
        card.pack(fill="x", pady=(0, 10))
        self._heading(
            card,
            "Security & Activation",
            "This copy is bound to this computer. If its program folder is copied to another computer, ForgePOS asks for a one-time code e-mailed to the owner's Gmail address.",
        )
        self._activation_status_label = tk.Label(
            card,
            textvariable=self._activation_status_var,
            bg=COLORS["soft"],
            fg=COLORS["text"],
            font=ui_font(9),
            anchor="w",
            justify="left",
            padx=10,
            pady=8,
            wraplength=500,
        )
        self._activation_status_label.pack(fill="x", pady=(8, 8))

        grid, add = self._form(card)
        add(
            "Owner e-mail",
            ttk.Entry(grid, textvariable=self.license_email_var, style="Form.TEntry"),
            hint="The Gmail address that receives activation codes (for example owner@gmail.com).",
        )
        add(
            "Gmail address",
            ttk.Entry(grid, textvariable=self.smtp_username_var, style="Form.TEntry"),
            hint="The Gmail account used to send the codes. Usually the same as the owner e-mail.",
        )
        add(
            "Gmail App Password",
            ttk.Entry(grid, textvariable=self.smtp_password_var, style="Form.TEntry", show="•"),
            hint="16-character Google App Password (not the normal Gmail password). Leave blank while saving other settings to keep the stored one.",
        )
        add(
            "SMTP server",
            ttk.Entry(grid, textvariable=self.smtp_host_var, style="Form.TEntry", width=22),
            stretch=False,
            hint="Gmail: smtp.gmail.com",
        )
        add(
            "SMTP port",
            ttk.Entry(grid, textvariable=self.smtp_port_var, style="Form.TEntry", width=8),
            stretch=False,
            hint="Gmail: 587 (TLS).",
        )
        row = ttk.Frame(card, style="White.TFrame")
        row.pack(fill="x", pady=(8, 0))
        ttk.Button(
            row,
            text="Send Test Email",
            style="SmallGhost.TButton",
            command=self._send_test_email,
            cursor="hand2",
        ).pack(side="left")
        self._activation_note_label = tk.Label(
            row,
            textvariable=self._activation_note_var,
            bg=COLORS["workspace"],
            fg=COLORS["muted"],
            font=ui_font(9),
            wraplength=380,
            justify="left",
            anchor="w",
        )
        self._activation_note_label.pack(side="left", padx=(10, 0))

    def _refresh_activation_status(self) -> None:
        try:
            status = self.services.licensing.status()
        except Exception as exc:  # pragma: no cover - status must not break Settings
            self._activation_status_var.set(f"Activation status unavailable: {exc}")
            return
        if status.activated:
            headline = f"Activated on this computer  ·  {status.method_label}"
        else:
            headline = "Activation required on this computer — open a new copy here needs an e-mailed code"
        email_line = (
            f"Activation e-mail ready for copied copies: {status.owner_email_masked}"
            if status.activation_email_ready
            else "Activation e-mail not configured yet — save the fields below to copy them into the program folder."
        )
        lines = [
            headline,
            f"Computer: {status.machine_name}  ·  Computer ID: {status.computer_id or '—'}"
            + (f"  ·  Activated: {status.activated_at}" if status.activated and status.activated_at else ""),
            email_line,
        ]
        self._activation_status_var.set("\n".join(lines))

    def _activation_values(self) -> dict[str, str]:
        values: dict[str, str] = {
            "license_email": self.license_email_var.get(),
            "smtp_host": self.smtp_host_var.get(),
            "smtp_port": self.smtp_port_var.get(),
            "smtp_username": self.smtp_username_var.get(),
        }
        password = self.smtp_password_var.get().strip()
        if password:
            values["smtp_password"] = password
        return values

    def _persist_activation_settings(self) -> bool:
        """Save the activation fields and sync the install-folder config.

        Used by Send Test Email so the owner can type the Gmail details and
        test them without clicking Save Settings first. Returns False and shows
        the reason on the activation note when saving fails.
        """
        try:
            updated = self.services.settings.update(self.user, self._activation_values())
        except (ForgeError, ValueError) as exc:
            self._set_activation_note(str(exc), error=True)
            return False
        config = self.services.settings.smtp_config()
        complete = bool(
            str(config.get("owner_email") or "").strip()
            and str(config.get("username") or "").strip()
            and str(config.get("password") or "")
        )
        if complete:
            try:
                self.services.licensing.sync_from_settings(self.user)
            except (ForgeError, ValueError, OSError) as exc:
                self._set_activation_note(
                    f"Activation settings saved, but the activation config could not be written: {exc}",
                    error=True,
                )
                return False
        self._activation_original = {
            "license_email": updated.get("license_email", ""),
            "smtp_host": updated.get("smtp_host", "smtp.gmail.com"),
            "smtp_port": updated.get("smtp_port", "587"),
            "smtp_username": updated.get("smtp_username", ""),
        }
        self.smtp_password_var.set("")
        self._refresh_activation_status()
        return True

    def _send_test_email(self) -> None:
        self._set_activation_note("Sending test e-mail…", error=False)
        if not self._persist_activation_settings():
            return
        try:
            result = self.services.licensing.send_test_email(self.user)
        except (ForgeError, ValueError, OSError) as exc:
            self._set_activation_note(str(exc), error=True)
            return
        self._refresh_activation_status()
        self._set_activation_note(
            f"Test e-mail sent to {result.get('masked') or result.get('email')}.", error=False
        )

    def _set_activation_note(self, message: str, *, error: bool) -> None:
        self._activation_note_var.set(message)
        self._activation_note_label.configure(
            fg=COLORS["error"] if error else COLORS["success"]
        )

    # ------------------------------------------------------------------- reset
    def _build_reset(self, column: ttk.Frame) -> None:
        reset = self.card(column, padding=(12, 10))
        reset.pack(fill="x")
        self._heading(
            reset,
            "Reset Software",
            "Erases all data — products, sales, customers, staff accounts, settings and local backups list — after saving a safety backup (pre-reset) in the backup folder. This computer's activation is cleared and ForgePOS starts again with first-time setup.",
        )
        grid, add = self._form(reset)
        add(
            "Admin password",
            ttk.Entry(grid, textvariable=self._reset_password_var, style="Form.TEntry", show="•"),
        )
        add(
            "Type RESET to confirm",
            ttk.Entry(grid, textvariable=self._reset_confirm_var, style="Form.TEntry"),
        )
        row = ttk.Frame(reset, style="White.TFrame")
        row.pack(fill="x", pady=(8, 0))
        ttk.Button(
            row,
            text="Reset Software",
            style="SmallDanger.TButton",
            command=self._reset_software,
            cursor="hand2",
        ).pack(side="left")
        self._reset_note_label = ttk.Label(
            row,
            textvariable=self._reset_note_var,
            style="SmallError.TLabel",
            wraplength=380,
            justify="left",
        )
        self._reset_note_label.pack(side="left", padx=(10, 0))

    def _reset_software(self) -> None:
        self._reset_note_var.set("")
        confirmed = messagebox.askyesno(
            "ForgePOS — Reset Software",
            (
                "Reset ForgePOS on this computer?\n\n"
                "All products, sales, customers, staff accounts and settings will be erased. "
                "A pre-reset safety backup is saved in the backup folder first. "
                "This cannot be undone from inside ForgePOS unless you restore a backup."
            ),
            parent=self,
        )
        if not confirmed:
            return
        try:
            result = self.services.backup.reset_software(
                self.user,
                password=self._reset_password_var.get(),
                confirmation=self._reset_confirm_var.get(),
            )
        except (ForgeError, ValueError, OSError) as exc:
            self._reset_note_var.set(str(exc))
            return
        self._reset_password_var.set("")
        self._reset_confirm_var.set("")
        self.services.on_reset()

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

    def _refresh_logo_preview(self) -> None:
        if not hasattr(self, "_logo_preview_label"):
            return
        configured = self.logo_var.get().strip()
        path = resolve_logo(configured)
        self._logo_photo = None
        if path is not None:
            photo = load_logo_photo(self._logo_preview_label, path, 180, 70)
            if photo is not None:
                self._logo_photo = photo
                self._logo_preview_label.configure(image=photo, text="", fg=COLORS["text"])
                return
        if configured:
            self._logo_preview_label.configure(
                image="", text="Logo file not found or not a valid image", fg=COLORS["error"]
            )
        else:
            self._logo_preview_label.configure(
                image="", text="No logo selected", fg=COLORS["muted"]
            )

    def _browse_logo(self) -> None:
        path = filedialog.askopenfilename(
            parent=self.winfo_toplevel(),
            title="Choose restaurant logo",
            filetypes=[("Image files", "*.png *.jpg *.jpeg *.gif *.bmp"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            validated = validate_logo_file(path)
        except ForgeError as exc:
            self._set_status(str(exc), error=True)
            return
        self.logo_var.set(str(validated))
        self._refresh_logo_preview()
        self._set_status("Logo selected. Click Save Settings to apply it.", error=False)

    def _remove_logo(self) -> None:
        self.logo_var.set("")
        self._refresh_logo_preview()
        self._set_status("Logo removed. Click Save Settings to apply it.", error=False)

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
            "receipt_width": width,
            "backup_location": self.backup_var.get(),
            "tax_enabled": "1" if self.tax_enabled_var.get() else "0",
            "tax_percent": self.tax_var.get(),
            "auto_close_enabled": "1" if self.auto_close_var.get() else "0",
            "closing_time": self.time_var.get(),
            "auto_close_grace_minutes": self.grace_var.get(),
            "print_mode": PRINT_MODE_CODES.get(self.print_mode_var.get(), "both"),
            "print_transport": PRINT_TRANSPORT_CODES.get(self.print_transport_var.get(), "auto"),
            "receipt_printer": self.receipt_printer_var.get(),
            "kitchen_printer": self.kitchen_printer_var.get(),
            "kitchen_show_prices": "1" if self.kitchen_prices_var.get() else "0",
            "backup_enabled": "1" if self.backup_enabled_var.get() else "0",
            "backup_times": self.backup_times_var.get(),
            "backup_retention": self.backup_retention_var.get(),
            "license_email": self.license_email_var.get(),
            "smtp_host": self.smtp_host_var.get(),
            "smtp_port": self.smtp_port_var.get(),
            "smtp_username": self.smtp_username_var.get(),
        }
        password = self.smtp_password_var.get().strip()
        if password:
            values["smtp_password"] = password
        try:
            updated = self.services.settings.update(self.user, values)
        except (ForgeError, ValueError) as exc:
            self._set_status(str(exc), error=True)
            return
        self.symbol = updated.get("currency_symbol") or "Rs."
        self.logo_var.set(updated.get("restaurant_logo", ""))
        self._refresh_logo_preview()
        self.shell.refresh_header()

        synced = False
        activation_changed = bool(password) or any(
            values.get(key, "") != self._activation_original.get(key, "")
            for key in ("license_email", "smtp_host", "smtp_port", "smtp_username")
        )
        config = self.services.settings.smtp_config()
        complete = bool(config.get("owner_email") and config.get("username") and config.get("password"))
        if activation_changed or complete:
            try:
                synced = self.services.licensing.sync_from_settings(self.user)
            except (ForgeError, ValueError, OSError) as exc:
                self._set_status(f"Settings saved, but activation config could not be written: {exc}", error=True)
                self.smtp_password_var.set("")
                self._refresh_activation_status()
                return
        self.smtp_password_var.set("")
        self._activation_original = {
            "license_email": values["license_email"],
            "smtp_host": values["smtp_host"],
            "smtp_port": self.services.settings.get("smtp_port"),
            "smtp_username": values["smtp_username"],
        }
        self._refresh_activation_status()
        self.reload_backups()
        message = "Settings saved."
        if synced:
            message += " Activation e-mail configuration copied to the program folder."
        self._set_status(message, error=False)

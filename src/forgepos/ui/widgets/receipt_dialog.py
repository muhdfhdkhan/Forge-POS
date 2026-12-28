"""Sale completion and reprint dialog: choose what to print and preview the slip.

The dialog only collects the choice and shows the same text the printer would
receive. All printing rules (permissions, printer lookup, job logging, failure
handling) live in ``PrintService``.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from forgepos.core.branding import resolve_logo
from forgepos.core.errors import ForgeError
from forgepos.modules.auth.permissions import has_permission
from forgepos.modules.printing.service import (
    format_kitchen_slip,
    format_receipt,
)
from forgepos.ui.logo import load_logo_photo
from forgepos.ui.theme import COLORS, ui_font
from forgepos.ui.widgets.dialogs import ModalDialog

# (setting value / radio key, label)
PRINT_CHOICES: tuple[tuple[str, str], ...] = (
    ("none", "Do not print"),
    ("customer", "Customer receipt"),
    ("kitchen", "Kitchen slip"),
    ("both", "Both receipt and kitchen slip"),
)


def outcome_summary(outcome: object) -> str:
    """One-line status describing what happened to a ``PrintOutcome``."""
    if outcome is None:
        return ""
    parts: list[str] = []
    for job in outcome.printed:
        parts.append(f"{job.job_type_label} sent to {job.printer_name}")
    for job in outcome.previews:
        parts.append(f"{job.job_type_label} previewed (no printer set)")
    for job in outcome.failures:
        parts.append(f"{job.job_type_label} failed: {job.error or 'printer error'}")
    text = "; ".join(parts) or "Nothing was printed."
    if outcome.previews and not outcome.printed:
        text += " — set printers in Settings > Printing."
    return text


class ReceiptDialog(ModalDialog):
    """Shows the sale summary, print options, configured printers and a preview.

    ``show()`` returns the ``PrintOutcome`` from ``PrintService.print_order``
    when printing was attempted, or ``None`` when the user chose "Do not
    print" / closed the dialog.
    """

    def __init__(
        self,
        parent: tk.Misc,
        *,
        order,
        services,
        user,
        summary_lines: tuple[str, ...] | list[str] = (),
        is_reprint: bool = False,
        initial_mode: str | None = None,
    ) -> None:
        self._order = order
        self._services = services
        self._user = user
        self._summary_lines = tuple(summary_lines)
        self._is_reprint = is_reprint
        self._settings = services.settings.get_all()
        default_mode = str(
            initial_mode
            if initial_mode is not None
            else self._settings.get("print_mode", "both")
        ).strip().lower()
        if default_mode not in ("customer", "kitchen", "both"):
            default_mode = "both"
        self._mode_var = tk.StringVar(value=default_mode)
        super().__init__(
            parent,
            f"{'Reprint' if is_reprint else 'Sale Complete'} — {order.invoice_no or order.display_ref}",
            width=680,
            save_text="Reprint" if is_reprint else "Print",
            cancel_text="Close",
        )

    # ------------------------------------------------------------------ layout
    def build(self, body: ttk.Frame) -> None:
        order = self._order

        if self._summary_lines:
            summary = ttk.Frame(body, style="SoftCard.TFrame", padding=(12, 9))
            summary.pack(fill="x", pady=(0, 10))
            for index, line in enumerate(self._summary_lines):
                tk.Label(
                    summary,
                    text=line,
                    bg=COLORS["soft"],
                    fg=COLORS["text"] if index == 0 else COLORS["muted"],
                    font=ui_font(11, "bold") if index == 0 else ui_font(10),
                    anchor="w",
                    justify="left",
                ).pack(fill="x", pady=(0, 2 if index == 0 else 0))
        else:
            summary = ttk.Frame(body, style="SoftCard.TFrame", padding=(12, 9))
            summary.pack(fill="x", pady=(0, 10))
            tk.Label(
                summary,
                text=f"{order.invoice_no or order.display_ref}  ·  {order.order_type_label}  ·  {order.customer_display}",
                bg=COLORS["soft"],
                fg=COLORS["text"],
                font=ui_font(11, "bold"),
                anchor="w",
            ).pack(fill="x")
            tk.Label(
                summary,
                text=f"Total {self._money(order.total_paisa)}  ·  {order.payment_summary}",
                bg=COLORS["soft"],
                fg=COLORS["muted"],
                font=ui_font(10),
                anchor="w",
            ).pack(fill="x")

        # ---- print choice ---------------------------------------------------
        ttk.Label(body, text="Print", style="Field.TLabel").pack(anchor="w")
        choices = ttk.Frame(body, style="Form.TFrame")
        choices.pack(fill="x", pady=(3, 8))
        self._radio_buttons: list[tk.Radiobutton] = []
        for index, (value, label) in enumerate(PRINT_CHOICES):
            radio = tk.Radiobutton(
                choices,
                text=label,
                value=value,
                variable=self._mode_var,
                command=self._refresh,
                bg=COLORS["workspace"],
                activebackground=COLORS["workspace"],
                selectcolor=COLORS["workspace"],
                fg=COLORS["text"],
                activeforeground=COLORS["text"],
                font=ui_font(10),
                highlightthickness=0,
                bd=0,
                anchor="w",
                cursor="hand2",
            )
            radio.grid(row=index // 2, column=index % 2, sticky="w", padx=(0, 24), pady=2)
            self._radio_buttons.append(radio)

        # ---- configured printers -------------------------------------------
        receipt_printer = str(self._settings.get("receipt_printer") or "").strip()
        kitchen_printer = str(self._settings.get("kitchen_printer") or "").strip()
        printer_bits = [
            f"Receipt printer: {receipt_printer or 'not set (preview only)'}",
            f"Kitchen printer: {kitchen_printer or 'not set (preview only)'}",
        ]
        hint_row = ttk.Frame(body, style="Form.TFrame")
        hint_row.pack(fill="x")
        ttk.Label(
            hint_row,
            text="   ·   ".join(printer_bits),
            style="Hint.TLabel",
            wraplength=600,
            justify="left",
        ).pack(side="left")
        if has_permission(self._user, "settings.manage"):
            ttk.Button(
                hint_row,
                text="Change Printers",
                style="SmallGhost.TButton",
                command=self._open_printer_settings,
                cursor="hand2",
            ).pack(side="right")

        # ---- preview --------------------------------------------------------
        preview_head = ttk.Frame(body, style="Form.TFrame")
        preview_head.pack(fill="x", pady=(10, 3))
        ttk.Label(preview_head, text="Preview", style="Field.TLabel").pack(side="left")
        self._preview_caption = ttk.Label(
            preview_head, text="", style="Hint.TLabel"
        )
        self._preview_caption.pack(side="right")

        self._preview_box = tk.Frame(
            body,
            bg=COLORS["soft"],
            highlightbackground=COLORS["border_soft"],
            highlightthickness=1,
        )
        self._preview_box.pack(fill="both", expand=True)
        self._preview_logo_label = tk.Label(self._preview_box, bg=COLORS["soft"])
        logo_path = resolve_logo(self._settings)
        self._preview_logo_photo = (
            load_logo_photo(self._preview_logo_label, logo_path, 200, 90)
            if logo_path is not None
            else None
        )
        self._preview_logo_label.pack(side="top", pady=(8, 0))
        self._preview = tk.Text(
            self._preview_box,
            height=17,
            width=60,
            wrap="none",
            bg=COLORS["soft"],
            fg=COLORS["text"],
            font=("Consolas", 9),
            relief="flat",
            bd=0,
            padx=10,
            pady=8,
            highlightthickness=0,
            cursor="xterm",
        )
        preview_scroll = ttk.Scrollbar(
            self._preview_box, orient="vertical", command=self._preview.yview
        )
        self._preview.configure(yscrollcommand=preview_scroll.set)
        self._preview.pack(side="left", fill="both", expand=True)
        preview_scroll.pack(side="right", fill="y")
        self._preview.bind("<Key>", self._block_typing)
        self._refresh()

    # ----------------------------------------------------------------- actions
    def _money(self, paisa: int) -> str:
        symbol = self._settings.get("currency_symbol") or "Rs."
        from forgepos.core.money import format_money

        return format_money(paisa, symbol)

    def _selected_mode(self) -> str:
        return self._mode_var.get() or "none"

    def preview_text(self) -> str:
        """Return the slip text for the current choice (public for smoke tests)."""
        mode = self._selected_mode()
        if mode == "none":
            return ""
        symbol = self._settings.get("currency_symbol") or "Rs."
        blocks: list[str] = []
        if mode in ("customer", "both"):
            blocks.append(
                format_receipt(self._order, self._settings, symbol, is_reprint=self._is_reprint)
            )
        if mode in ("kitchen", "both"):
            blocks.append(
                format_kitchen_slip(
                    self._order, self._settings, symbol, is_reprint=self._is_reprint
                )
            )
        return "\n".join(blocks)

    def _refresh(self) -> None:
        if not hasattr(self, "_preview") or not self._preview.winfo_exists():
            return
        mode = self._selected_mode()
        text = self.preview_text()
        if hasattr(self, "_preview_logo_label") and self._preview_logo_label.winfo_exists():
            show_logo = mode in ("customer", "both") and self._preview_logo_photo is not None
            if show_logo:
                self._preview_logo_label.configure(image=self._preview_logo_photo)
                self._preview_logo_label.pack(
                    side="top", pady=(8, 0), before=self._preview
                )
            else:
                self._preview_logo_label.pack_forget()
        self._preview.configure(state="normal")
        self._preview.delete("1.0", "end")
        if text:
            self._preview.insert("1.0", text.rstrip("\n"))
            self._preview_caption.configure(text="")
        else:
            self._preview.insert(
                "1.0",
                "Printing is skipped. The sale is already saved and the receipt stays available "
                "from Sales > View Sale Details > Reprint.",
            )
            self._preview_caption.configure(text="")
        self._preview.configure(state="disabled")
        self.set_error("")
        button = getattr(self, "save_button", None)
        if button is not None and button.winfo_exists():
            if mode == "none":
                button.state(["disabled"])
            else:
                button.state(["!disabled"])

    def _block_typing(self, event: tk.Event) -> str | None:
        # Allow navigation keys, block character input in the read-only preview.
        if event.keysym in (
            "Up",
            "Down",
            "Left",
            "Right",
            "Prior",
            "Next",
            "Home",
            "End",
            "Tab",
        ) or (event.state & 0x4):  # Control held (copy / select all)
            return None
        return "break"

    def _apply_focus(self) -> None:
        self._refresh()
        super()._apply_focus()

    def _open_printer_settings(self) -> None:
        """Close the dialog and jump to Settings > Printing (for authorised users)."""
        self.result = "settings"
        self.close()

    # -------------------------------------------------------------------- save
    def on_save(self) -> object:
        mode = self._selected_mode()
        if mode == "none":
            return None
        outcome = self._services.printing.print_order(
            self._user,
            self._order.id,
            mode=mode,
            is_reprint=self._is_reprint,
        )
        if outcome.has_failures:
            details = "; ".join(
                f"{job.job_type_label}: {job.error or 'printer did not respond'}"
                for job in outcome.failures
            )
            raise ForgeError(
                f"Printing failed — {details}. Check the printer name in Settings > Printing, "
                "or choose Do not print and use Sales > View Sale Details > Reprint later."
            )
        return outcome

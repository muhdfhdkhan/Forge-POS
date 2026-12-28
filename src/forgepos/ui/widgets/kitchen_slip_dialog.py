"""Kitchen slip preview dialog styled like the receipt dialog.

Used when a saved dine-in order is sent to the kitchen before payment. The
dialog shows the exact slip text the printer receives; permissions, job
logging, printer lookup and failure handling stay in ``PrintService``.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from forgepos.core.errors import ForgeError
from forgepos.modules.auth.permissions import has_permission
from forgepos.modules.printing.service import format_kitchen_slip
from forgepos.ui.theme import COLORS, ui_font
from forgepos.ui.widgets.dialogs import ModalDialog


class KitchenSlipDialog(ModalDialog):
    """Preview a kitchen slip and send it to the kitchen printer.

    ``show()`` returns the ``PrintJob`` when a print was attempted (sent,
    previewed without a printer, or failed inline), or ``None`` when closed,
    or the string ``"settings"`` when the user chose to open printer settings.
    """

    def __init__(
        self,
        parent: tk.Misc,
        *,
        order,
        services,
        user,
        is_reprint: bool = False,
    ) -> None:
        self._order = order
        self._services = services
        self._user = user
        self._is_reprint = is_reprint
        self._settings = services.settings.get_all()
        super().__init__(
            parent,
            f"{'Reprint' if is_reprint else 'Kitchen Slip'} — {order.order_no or order.display_ref}",
            width=660,
            save_text="Reprint" if is_reprint else "Print",
            cancel_text="Close",
        )

    # ------------------------------------------------------------------ layout
    def build(self, body: ttk.Frame) -> None:
        order = self._order

        summary = ttk.Frame(body, style="SoftCard.TFrame", padding=(12, 9))
        summary.pack(fill="x", pady=(0, 10))
        heading = f"Order {order.order_no or order.display_ref}  ·  {order.order_type_label}"
        if order.table_name:
            heading += f"  ·  Table {order.table_name}"
        tk.Label(
            summary,
            text=heading,
            bg=COLORS["soft"],
            fg=COLORS["text"],
            font=ui_font(11, "bold"),
            anchor="w",
        ).pack(fill="x")
        state = "Open order (not paid yet)" if order.status == "open" else order.status_label
        tk.Label(
            summary,
            text=f"{order.total_quantity} item(s)  ·  {order.customer_display}  ·  {state}",
            bg=COLORS["soft"],
            fg=COLORS["muted"],
            font=ui_font(10),
            anchor="w",
        ).pack(fill="x")

        # ---- configured kitchen printer ------------------------------------
        kitchen_printer = str(self._settings.get("kitchen_printer") or "").strip()
        hint_row = ttk.Frame(body, style="Form.TFrame")
        hint_row.pack(fill="x", pady=(0, 8))
        self._printer_label = ttk.Label(
            hint_row,
            text=f"Kitchen printer: {kitchen_printer or 'not set (preview only)'}",
            style="Hint.TLabel",
            wraplength=420,
            justify="left",
        )
        self._printer_label.pack(side="left")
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
        preview_head.pack(fill="x", pady=(2, 3))
        ttk.Label(preview_head, text="Preview", style="Field.TLabel").pack(side="left")
        ttk.Label(preview_head, text="Sends items only to the kitchen", style="Hint.TLabel").pack(
            side="right"
        )

        preview_box = tk.Frame(
            body,
            bg=COLORS["soft"],
            highlightbackground=COLORS["border_soft"],
            highlightthickness=1,
        )
        preview_box.pack(fill="both", expand=True)
        self._preview = tk.Text(
            preview_box,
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
            preview_box, orient="vertical", command=self._preview.yview
        )
        self._preview.configure(yscrollcommand=preview_scroll.set)
        self._preview.pack(side="left", fill="both", expand=True)
        preview_scroll.pack(side="right", fill="y")
        self._preview.bind("<Key>", self._block_typing)
        self._refresh()

        result_hint = (
            "Choose Print to send the slip to the kitchen printer configured in Settings > Printing. "
            "If no printer is set, the slip is kept as a preview in Print Jobs."
        )
        ttk.Label(
            body,
            text=result_hint,
            style="Hint.TLabel",
            wraplength=600,
            justify="left",
        ).pack(anchor="w", pady=(8, 0))

    # ----------------------------------------------------------------- actions
    def preview_text(self) -> str:
        """Return the slip text shown in the preview (public for smoke tests)."""
        symbol = self._settings.get("currency_symbol") or "Rs."
        return format_kitchen_slip(
            self._order, self._settings, symbol, is_reprint=self._is_reprint
        )

    def _refresh(self) -> None:
        if not hasattr(self, "_preview") or not self._preview.winfo_exists():
            return
        self._preview.configure(state="normal")
        self._preview.delete("1.0", "end")
        self._preview.insert("1.0", self.preview_text().rstrip("\n"))
        self._preview.configure(state="disabled")
        self.set_error("")

    def _block_typing(self, event: tk.Event) -> str | None:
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

    def _open_printer_settings(self) -> None:
        self.result = "settings"
        self.close()

    # -------------------------------------------------------------------- save
    def on_save(self) -> object:
        job = self._services.printing.print_kitchen_slip(
            self._user,
            self._order.id,
            is_reprint=self._is_reprint,
        )
        if job.status == "failed":
            raise ForgeError(
                f"Printing failed — {job.job_type_label}: {job.error or 'printer did not respond'}. "
                "Check the kitchen printer name in Settings > Printing."
            )
        return job


def kitchen_print_status(order, job: object) -> tuple[str, bool]:
    """Return ``(message, is_error)`` describing the result of printing a kitchen slip."""
    status = str(getattr(job, "status", ""))
    name = getattr(order, "order_no", None) or getattr(order, "display_ref", "order")
    if status == "printed":
        printer = str(getattr(job, "printer_name", "") or "kitchen printer")
        return f"Kitchen slip for {name} sent to {printer}.", False
    if status == "preview":
        return (
            f"Kitchen slip for {name} previewed — no kitchen printer set. "
            "Set printers in Settings > Printing.",
            False,
        )
    error = str(getattr(job, "error", "") or "printer did not respond")
    return f"Kitchen slip for {name} failed: {error}", True


__all__ = ["KitchenSlipDialog", "kitchen_print_status"]

"""Purchases page: suppliers, stock purchases, purchase vouchers and expenses."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from forgepos.core.errors import ForgeError
from forgepos.modules.purchases import (
    EXPENSE_CATEGORIES,
    EXPENSE_PAID_FROM_LABELS,
    PAID_FROM_LABELS,
    Expense,
    Purchase,
    PurchaseItemInput,
    Supplier,
)
from forgepos.ui.pages.base import BasePage
from forgepos.ui.pages.common import parse_money, short_datetime
from forgepos.ui.theme import COLORS, ui_font
from forgepos.ui.widgets import ModalDialog, ReasonDialog

STATUS_FILTERS: dict[str, str | None] = {
    "All statuses": None,
    "Posted": "posted",
    "Void": "void",
}
ALL_SUPPLIERS = "All suppliers"
NO_SUPPLIER = "(No saved supplier)"
CUSTOM_ITEM = "(Custom item — no stock change)"


# ---------------------------------------------------------------------------
# Dialogs
# ---------------------------------------------------------------------------
class SupplierDialog(ModalDialog):
    """Add or edit a supplier."""

    def __init__(self, parent: tk.Misc, *, services, user, supplier: Supplier | None = None) -> None:
        self._services = services
        self._user = user
        self._supplier = supplier
        self.name_var = tk.StringVar(value=supplier.name if supplier else "")
        self.contact_var = tk.StringVar(value=supplier.contact_person if supplier else "")
        self.phone_var = tk.StringVar(value=supplier.phone if supplier else "")
        self.address_var = tk.StringVar(value=supplier.address if supplier else "")
        self.notes_var = tk.StringVar(value=supplier.notes if supplier else "")
        self.active_var = tk.BooleanVar(value=supplier.is_active if supplier else True)
        super().__init__(
            parent,
            "Edit Supplier" if supplier else "Add Supplier",
            width=540,
            save_text="Save Supplier",
        )

    def build(self, body: ttk.Frame) -> None:
        body.columnconfigure(0, weight=1)
        fields: tuple[tuple[str, tk.StringVar, bool], ...] = (
            ("Supplier name", self.name_var, False),
            ("Contact person", self.contact_var, False),
            ("Phone", self.phone_var, False),
            ("Address", self.address_var, False),
            ("Notes", self.notes_var, False),
        )
        entries: list[ttk.Entry] = []
        for index, (label, variable, _required) in enumerate(fields):
            ttk.Label(body, text=label, style="Field.TLabel").grid(
                row=index * 2, column=0, sticky="w", pady=(0, 3)
            )
            entry = ttk.Entry(body, textvariable=variable, style="Form.TEntry", width=48)
            entry.grid(row=index * 2 + 1, column=0, sticky="ew", pady=(0, 8))
            entry.bind("<Return>", lambda _event: self.submit())
            entries.append(entry)
        if self._supplier is not None:
            ttk.Checkbutton(
                body,
                text="Supplier is active",
                variable=self.active_var,
                style="Form.TCheckbutton",
            ).grid(row=len(fields) * 2, column=0, sticky="w")
        self.focus_first(entries[0])

    def on_save(self) -> object:
        if self._supplier is None:
            return self._services.purchases.create_supplier(
                self._user,
                name=self.name_var.get(),
                contact_person=self.contact_var.get(),
                phone=self.phone_var.get(),
                address=self.address_var.get(),
                notes=self.notes_var.get(),
            )
        return self._services.purchases.update_supplier(
            self._user,
            self._supplier.id,
            name=self.name_var.get(),
            contact_person=self.contact_var.get(),
            phone=self.phone_var.get(),
            address=self.address_var.get(),
            notes=self.notes_var.get(),
            is_active=self.active_var.get(),
        )


class ExpenseDialog(ModalDialog):
    """Record a business expense (cash from the open drawer or bank)."""

    def __init__(self, parent: tk.Misc, *, services, user) -> None:
        self._services = services
        self._user = user
        self.category_var = tk.StringVar(value=EXPENSE_CATEGORIES[0])
        self.amount_var = tk.StringVar()
        self.description_var = tk.StringVar()
        self.paid_from_var = tk.StringVar(value="Cash")
        self.payee_var = tk.StringVar()
        self.notes_var = tk.StringVar()
        super().__init__(
            parent,
            "Record Expense",
            width=520,
            save_text="Record Expense",
            subtitle="Cash expenses are paid from the open register shift and reduce expected drawer cash.",
        )

    def build(self, body: ttk.Frame) -> None:
        body.columnconfigure(1, weight=1)
        rows = (
            ("Category", "combo"),
            ("Amount", "amount"),
            ("Description", "description"),
            ("Paid from", "paid"),
            ("Paid to (payee)", "payee"),
            ("Notes", "notes"),
        )
        entries: list[tk.Misc] = []
        for row, (label, key) in enumerate(rows):
            ttk.Label(body, text=label, style="Field.TLabel").grid(
                row=row, column=0, sticky="w", padx=(0, 12), pady=(0, 7)
            )
            if key == "combo":
                widget = ttk.Combobox(
                    body,
                    textvariable=self.category_var,
                    values=EXPENSE_CATEGORIES,
                    state="readonly",
                    style="Form.TCombobox",
                    width=22,
                )
            elif key == "paid":
                widget = ttk.Combobox(
                    body,
                    textvariable=self.paid_from_var,
                    values=tuple(EXPENSE_PAID_FROM_LABELS.values()),
                    state="readonly",
                    style="Form.TCombobox",
                    width=22,
                )
            else:
                variable = {
                    "amount": self.amount_var,
                    "description": self.description_var,
                    "payee": self.payee_var,
                    "notes": self.notes_var,
                }[key]
                widget = ttk.Entry(body, textvariable=variable, style="Form.TEntry")
                widget.bind("<Return>", lambda _event: self.submit())
                entries.append(widget)
            widget.grid(row=row, column=1, sticky="ew" if key != "paid" and key != "combo" else "w", pady=(0, 7))
        if entries:
            self.focus_first(entries[0])

    def on_save(self) -> object:
        amount = parse_money(self.amount_var.get(), "the expense amount")
        label_to_code = {label: code for code, label in EXPENSE_PAID_FROM_LABELS.items()}
        return self._services.purchases.record_expense(
            self._user,
            category=self.category_var.get(),
            description=self.description_var.get(),
            amount_paisa=amount,
            paid_from=label_to_code.get(self.paid_from_var.get(), "cash"),
            payee=self.payee_var.get(),
            notes=self.notes_var.get(),
        )


class PurchaseDetailDialog(ModalDialog):
    """Inspect a purchase, print its voucher and void it when needed."""

    def __init__(self, parent: tk.Misc, *, purchase: Purchase, services, user, symbol: str) -> None:
        self.purchase = purchase
        self._services = services
        self._user = user
        self._symbol = symbol
        self._printed_once = False
        super().__init__(
            parent,
            f"Purchase {purchase.purchase_no}",
            width=760,
            save_text="Close",
            cancel_text=None,
        )

    def money(self, paisa: int) -> str:
        from forgepos.core.money import format_money

        return format_money(paisa, self._symbol)

    def build(self, body: ttk.Frame) -> None:
        purchase = self.purchase
        summary = ttk.Frame(body, style="SoftCard.TFrame", padding=(12, 8))
        summary.pack(fill="x")
        fields: tuple[tuple[str, str], ...] = (
            ("Purchase", purchase.purchase_no),
            ("Date", short_datetime(purchase.created_at)),
            ("Supplier", purchase.supplier_name or "—"),
            ("Invoice Ref", purchase.invoice_ref or "—"),
            ("Paid From", purchase.paid_from_label),
            ("Status", purchase.status_label),
            ("Recorded By", purchase.created_by_name or "—"),
            ("Posted", short_datetime(purchase.posted_at or purchase.created_at)),
        )
        for index, (label, value) in enumerate(fields):
            row, column = divmod(index, 4)
            cell = tk.Frame(summary, bg=COLORS["soft"])
            cell.grid(row=row, column=column, sticky="w", padx=(0, 12), pady=2)
            tk.Label(
                cell, text=label.upper(), bg=COLORS["soft"], fg=COLORS["muted"], font=ui_font(8, "bold")
            ).pack(anchor="w")
            tk.Label(
                cell,
                text=value,
                bg=COLORS["soft"],
                fg=COLORS["error"] if label == "Status" and purchase.is_void else COLORS["text"],
                font=ui_font(10, "bold"),
            ).pack(anchor="w")
        for column in range(4):
            summary.columnconfigure(column, weight=1, uniform="pur")

        ttk.Label(body, text="Items", style="Field.TLabel").pack(anchor="w", pady=(10, 3))
        items_box = ttk.Frame(body, style="Form.TFrame")
        items_box.pack(fill="x")
        tree = ttk.Treeview(
            items_box,
            columns=("item", "qty", "unit", "cost", "total"),
            show="headings",
            height=min(max(len(purchase.items), 2), 7),
        )
        for name, text, width, anchor, stretch in (
            ("item", "Item", 300, "w", True),
            ("qty", "Qty", 50, "center", False),
            ("unit", "Unit", 60, "center", False),
            ("cost", "Unit Cost", 95, "e", False),
            ("total", "Total", 105, "e", False),
        ):
            tree.heading(name, text=text, anchor="e" if anchor == "e" else "w")
            tree.column(name, width=width, anchor=anchor, stretch=stretch)
        scroll = ttk.Scrollbar(items_box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side="left", fill="x", expand=True)
        scroll.pack(side="right", fill="y")
        for index, item in enumerate(purchase.items):
            tree.insert(
                "",
                "end",
                values=(
                    item.description,
                    item.quantity,
                    item.unit,
                    self.money(item.unit_cost_paisa),
                    self.money(item.line_total_paisa),
                ),
                tags=("odd",) if index % 2 else (),
            )
        tree.tag_configure("odd", background=COLORS["soft"])

        totals = ttk.Frame(body, style="Form.TFrame")
        totals.pack(fill="x", pady=(10, 0))
        grid = ttk.Frame(totals, style="Form.TFrame")
        grid.pack(side="right")
        lines: list[tuple[str, str, bool]] = [
            ("Total", self.money(purchase.total_paisa), True),
            ("Paid", self.money(purchase.paid_paisa), False),
            ("Balance Due", self.money(purchase.due_paisa), False),
        ]
        for row, (label, value, strong) in enumerate(lines):
            ttk.Label(
                grid,
                text=label,
                style="Field.TLabel" if strong else "FieldInline.TLabel",
            ).grid(row=row, column=0, sticky="w", padx=(0, 24), pady=1)
            color = COLORS["text"]
            if label == "Total":
                color = COLORS["success"]
            if label == "Balance Due" and purchase.due_paisa > 0:
                color = COLORS["occupied_text"]
            tk.Label(
                grid,
                text=value,
                bg=COLORS["workspace"],
                fg=color,
                font=ui_font(12 if strong else 10, "bold" if strong else "normal"),
                anchor="e",
            ).grid(row=row, column=1, sticky="e", pady=1)

        meta: list[str] = []
        if purchase.notes:
            meta.append(f"Notes: {purchase.notes}")
        if purchase.is_void:
            when = f" on {short_datetime(purchase.voided_at)}" if purchase.voided_at else ""
            meta.append(f"Voided{when}: {purchase.void_reason or 'no reason recorded'}")
        if meta:
            ttk.Label(
                body,
                text="\n".join(meta),
                style="CardText.TLabel",
                wraplength=700,
                justify="left",
            ).pack(anchor="w", pady=(8, 0))

        ttk.Separator(body, orient="horizontal").pack(fill="x", pady=(12, 8))
        actions = ttk.Frame(body, style="Form.TFrame")
        actions.pack(fill="x")
        self._print_button = ttk.Button(
            actions,
            text="Print Voucher",
            style="SmallPrimary.TButton",
            command=self._print,
            cursor="hand2",
        )
        self._print_button.pack(side="left")
        self._void_button: ttk.Button | None = None
        if not purchase.is_void:
            self._void_button = ttk.Button(
                actions,
                text="Void Purchase",
                style="SmallDanger.TButton",
                command=self._void,
                cursor="hand2",
            )
            self._void_button.pack(side="left", padx=(8, 0))
        hint = (
            "Voiding reverses stock, cash and supplier credit for this purchase and keeps the record as void."
            if not purchase.is_void
            else "This purchase is void. Its stock, cash and payable effects were already reversed."
        )
        ttk.Label(actions, text=hint, style="Hint.TLabel").pack(side="left", padx=(12, 0))
        self._note = ttk.Label(body, text="", style="Hint.TLabel", wraplength=700, justify="left")
        self._note.pack(anchor="w", pady=(8, 0))

    def _print(self) -> None:
        try:
            job = self._services.printing.print_purchase(
                self._user, self.purchase.id, is_reprint=self._printed_once
            )
        except (ForgeError, ValueError) as exc:
            self._note.configure(text=str(exc), style="SmallError.TLabel")
            return
        self._printed_once = True
        if job.status == "printed":
            self._note.configure(
                text=f"Voucher sent to {job.printer_name}.", style="Hint.TLabel"
            )
        elif job.status == "preview":
            self._note.configure(
                text="No receipt printer is set, so the voucher was saved as a preview in print history.",
                style="Hint.TLabel",
            )
        else:
            self._note.configure(
                text=f"Printing failed: {job.error or 'printer did not respond'}. Check the receipt printer in Settings > Printing.",
                style="SmallError.TLabel",
            )

    def _void(self) -> None:
        reason = ReasonDialog.show(
            self,
            title=f"Void Purchase {self.purchase.purchase_no}",
            subtitle=(
                "Stock added by this purchase is removed, a cash payment is refunded to the open "
                "drawer and supplier credit is reduced. The purchase stays in history as void."
            ),
            label="Reason for voiding",
            save_text="Void Purchase",
        )
        if not isinstance(reason, str) or not reason:
            return
        try:
            self._services.purchases.void_purchase(self._user, self.purchase.id, reason)
        except (ForgeError, ValueError) as exc:
            self._note.configure(text=str(exc), style="SmallError.TLabel")
            return
        self.result = "voided"
        self.close()

    def on_save(self) -> object:
        return None


class NewPurchaseDialog(ModalDialog):
    """Record a supplier purchase with multiple line items."""

    def __init__(self, parent: tk.Misc, *, services, user) -> None:
        self._services = services
        self._user = user
        self._suppliers: list[Supplier] = [
            supplier
            for supplier in services.purchases.list_suppliers(include_inactive=False)
            if supplier.is_active
        ]
        self._products = list(services.catalog.list_products(include_inactive=False))
        self._product_labels: dict[str, object] = {}
        self._lines: list[PurchaseItemInput] = []

        self.supplier_var = tk.StringVar(value=NO_SUPPLIER)
        self.supplier_name_var = tk.StringVar()
        self.invoice_ref_var = tk.StringVar()
        self.paid_from_var = tk.StringVar(value=PAID_FROM_LABELS["cash"])
        self.notes_var = tk.StringVar()
        self.product_var = tk.StringVar(value=CUSTOM_ITEM)
        self.description_var = tk.StringVar()
        self.quantity_var = tk.StringVar(value="1")
        self.unit_var = tk.StringVar(value="pcs")
        self.unit_cost_var = tk.StringVar()
        self.total_var = tk.StringVar(value="0.00")
        super().__init__(
            parent,
            "New Purchase",
            width=760,
            save_text="Post Purchase",
            subtitle=(
                "Product lines add stock immediately. Cash purchases are paid from the open "
                "register shift; supplier credit stays payable until settled."
            ),
        )

    def _supplier_choices(self) -> tuple[str, ...]:
        return (NO_SUPPLIER,) + tuple(supplier.name for supplier in self._suppliers)

    def build(self, body: ttk.Frame) -> None:
        body.columnconfigure(0, weight=1)

        # ---- header fields --------------------------------------------------
        top = ttk.Frame(body, style="Form.TFrame")
        top.pack(fill="x")
        top.columnconfigure(1, weight=1)
        top.columnconfigure(3, weight=1)

        ttk.Label(top, text="Supplier", style="Field.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self._supplier_box = ttk.Combobox(
            top,
            textvariable=self.supplier_var,
            values=self._supplier_choices(),
            state="readonly",
            style="Form.TCombobox",
            width=26,
        )
        self._supplier_box.grid(row=0, column=1, sticky="ew", padx=(0, 14), pady=(0, 7))
        ttk.Label(top, text="Invoice ref", style="Field.TLabel").grid(row=0, column=2, sticky="w", padx=(0, 8))
        ttk.Entry(top, textvariable=self.invoice_ref_var, style="Form.TEntry").grid(
            row=0, column=3, sticky="ew", pady=(0, 7)
        )

        ttk.Label(top, text="Or supplier name", style="Field.TLabel").grid(row=1, column=0, sticky="w", padx=(0, 8))
        ttk.Entry(top, textvariable=self.supplier_name_var, style="Form.TEntry").grid(
            row=1, column=1, sticky="ew", padx=(0, 14), pady=(0, 7)
        )
        ttk.Label(top, text="Paid from", style="Field.TLabel").grid(row=1, column=2, sticky="w", padx=(0, 8))
        paid_box = ttk.Combobox(
            top,
            textvariable=self.paid_from_var,
            values=tuple(PAID_FROM_LABELS.values()),
            state="readonly",
            style="Form.TCombobox",
            width=26,
        )
        paid_box.grid(row=1, column=3, sticky="ew", pady=(0, 7))

        ttk.Label(top, text="Notes", style="Field.TLabel").grid(row=2, column=0, sticky="w", padx=(0, 8))
        ttk.Entry(top, textvariable=self.notes_var, style="Form.TEntry").grid(
            row=2, column=1, columnspan=3, sticky="ew"
        )

        # ---- add line -------------------------------------------------------
        ttk.Label(body, text="Add item", style="Field.TLabel").pack(anchor="w", pady=(12, 3))
        add_card = ttk.Frame(body, style="SoftCard.TFrame", padding=(10, 8))
        add_card.pack(fill="x")
        add_card.columnconfigure(0, weight=2)
        add_card.columnconfigure(1, weight=2)

        ttk.Label(add_card, text="Product", style="SoftMuted.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 8))
        ttk.Label(add_card, text="Description", style="SoftMuted.TLabel").grid(row=0, column=1, sticky="w", padx=(0, 8))
        ttk.Label(add_card, text="Qty", style="SoftMuted.TLabel").grid(row=0, column=2, sticky="w", padx=(0, 8))
        ttk.Label(add_card, text="Unit", style="SoftMuted.TLabel").grid(row=0, column=3, sticky="w", padx=(0, 8))
        ttk.Label(add_card, text="Unit cost", style="SoftMuted.TLabel").grid(row=0, column=4, sticky="w")

        product_choices = [CUSTOM_ITEM] + [f"{p.sku} — {p.name}" for p in self._products]
        self._product_labels = {f"{p.sku} — {p.name}": p for p in self._products}
        product_box = ttk.Combobox(
            add_card,
            textvariable=self.product_var,
            values=product_choices,
            state="readonly",
            style="Form.TCombobox",
            width=24,
        )
        product_box.grid(row=1, column=0, sticky="ew", padx=(0, 8), pady=(2, 0))
        product_box.bind("<<ComboboxSelected>>", lambda _event: self._on_product_selected())
        desc_entry = ttk.Entry(add_card, textvariable=self.description_var, style="Form.TEntry")
        desc_entry.grid(row=1, column=1, sticky="ew", padx=(0, 8), pady=(2, 0))
        qty_entry = ttk.Entry(add_card, textvariable=self.quantity_var, style="Form.TEntry", width=5)
        qty_entry.grid(row=1, column=2, sticky="w", padx=(0, 8), pady=(2, 0))
        unit_entry = ttk.Entry(add_card, textvariable=self.unit_var, style="Form.TEntry", width=6)
        unit_entry.grid(row=1, column=3, sticky="w", padx=(0, 8), pady=(2, 0))
        cost_entry = ttk.Entry(add_card, textvariable=self.unit_cost_var, style="Form.TEntry", width=10)
        cost_entry.grid(row=1, column=4, sticky="w", pady=(2, 0))
        for entry in (desc_entry, qty_entry, unit_entry, cost_entry):
            entry.bind("<Return>", lambda _event: self._add_line())
        self.focus_first(cost_entry)

        button_row = ttk.Frame(body, style="Form.TFrame")
        button_row.pack(fill="x", pady=(8, 0))
        ttk.Button(
            button_row,
            text="Add Line",
            style="SmallPrimary.TButton",
            command=self._add_line,
            cursor="hand2",
        ).pack(side="left")
        ttk.Button(
            button_row,
            text="Remove Selected Line",
            style="SmallGhost.TButton",
            command=self._remove_line,
            cursor="hand2",
        ).pack(side="left", padx=(8, 0))
        tk.Label(
            button_row,
            textvariable=self.total_var,
            bg=COLORS["workspace"],
            fg=COLORS["text"],
            font=ui_font(11, "bold"),
        ).pack(side="right")

        # ---- lines ----------------------------------------------------------
        ttk.Label(body, text="Items on this purchase", style="Field.TLabel").pack(anchor="w", pady=(10, 3))
        lines_box = ttk.Frame(body, style="Form.TFrame")
        lines_box.pack(fill="both", expand=True)
        self._lines_tree = ttk.Treeview(
            lines_box,
            columns=("item", "qty", "unit", "cost", "total"),
            show="headings",
            height=6,
        )
        for name, text, width, anchor, stretch in (
            ("item", "Item", 300, "w", True),
            ("qty", "Qty", 55, "center", False),
            ("unit", "Unit", 60, "center", False),
            ("cost", "Unit Cost", 95, "e", False),
            ("total", "Total", 105, "e", False),
        ):
            self._lines_tree.heading(name, text=text, anchor="e" if anchor == "e" else "w")
            self._lines_tree.column(name, width=width, anchor=anchor, stretch=stretch)
        scroll = ttk.Scrollbar(lines_box, orient="vertical", command=self._lines_tree.yview)
        self._lines_tree.configure(yscrollcommand=scroll.set)
        self._lines_tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self._lines_tree.tag_configure("odd", background=COLORS["soft"])

    # ---------------------------------------------------------------- line ops
    def _on_product_selected(self) -> None:
        product = self._product_labels.get(self.product_var.get())
        if product is not None:
            self.description_var.set(product.name)

    def _parse_line(self) -> PurchaseItemInput:
        product = self._product_labels.get(self.product_var.get())
        description = self.description_var.get().strip()
        if product is None and not description:
            raise ForgeError("Choose a product or enter a description for the item.")
        if product is not None and not description:
            description = product.name
        try:
            quantity = int((self.quantity_var.get() or "").strip())
        except ValueError as exc:
            raise ForgeError("Quantity must be a whole number greater than zero.") from exc
        if quantity < 1:
            raise ForgeError("Quantity must be a whole number greater than zero.")
        cost = parse_money(self.unit_cost_var.get(), "the unit cost")
        unit = self.unit_var.get().strip() or "pcs"
        if len(unit) > 12:
            raise ForgeError("Keep the unit short (for example pcs, kg, litre).")
        return PurchaseItemInput(
            product_id=product.id if product is not None else None,
            quantity=quantity,
            unit_cost_paisa=cost,
            unit=unit,
            description=description,
        )

    def _add_line(self) -> None:
        self.set_error("")
        try:
            line = self._parse_line()
        except ForgeError as exc:
            self.set_error(str(exc))
            return
        self._lines.append(line)
        self._refresh_lines()
        self.description_var.set("")
        self.quantity_var.set("1")
        self.unit_var.set("pcs")
        self.unit_cost_var.set("")

    def _remove_line(self) -> None:
        selection = self._lines_tree.selection()
        if not selection:
            self.set_error("Select a line to remove.")
            return
        self.set_error("")
        index = int(selection[0])
        if 0 <= index < len(self._lines):
            del self._lines[index]
            self._refresh_lines()

    def _refresh_lines(self) -> None:
        self._lines_tree.delete(*self._lines_tree.get_children())
        total = 0
        for index, line in enumerate(self._lines):
            line_total = line.quantity * line.unit_cost_paisa
            total += line_total
            label = (line.description or "Item").strip()
            if line.product_id is None:
                label += "  (no stock)"
            self._lines_tree.insert(
                "",
                "end",
                iid=str(index),
                values=(
                    label,
                    line.quantity,
                    line.unit,
                    self._fmt(line.unit_cost_paisa),
                    self._fmt(line_total),
                ),
                tags=("odd",) if index % 2 else (),
            )
        self.total_var.set(f"Total  {self._fmt(total)}")

    def _fmt(self, paisa: int) -> str:
        symbol = self._services.settings.get("currency_symbol") or "Rs."
        from forgepos.core.money import format_money

        return format_money(paisa, symbol)

    # -------------------------------------------------------------------- save
    def on_save(self) -> object:
        if not self._lines:
            raise ForgeError("Add at least one item to the purchase.")
        supplier = next((s for s in self._suppliers if s.name == self.supplier_var.get()), None)
        label_to_code = {label: code for code, label in PAID_FROM_LABELS.items()}
        return self._services.purchases.create_purchase(
            self._user,
            items=list(self._lines),
            supplier_id=supplier.id if supplier is not None else None,
            supplier_name=self.supplier_name_var.get(),
            invoice_ref=self.invoice_ref_var.get(),
            paid_from=label_to_code.get(self.paid_from_var.get(), "cash"),
            notes=self.notes_var.get(),
        )


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------
class PurchasesPage(BasePage):
    def build(self, **_: object) -> None:
        self._tab_buttons: dict[str, ttk.Button] = {}
        self._section = "purchases"
        self._purchases: dict[int, Purchase] = {}
        self._suppliers: dict[int, Supplier] = {}
        self._expenses: dict[int, Expense] = {}

        head = ttk.Frame(self, style="App.TFrame")
        head.pack(fill="x", padx=16, pady=(12, 8))
        titles = ttk.Frame(head, style="App.TFrame")
        titles.pack(side="left")
        ttk.Label(titles, text="Purchases", style="PageTitle.TLabel").pack(anchor="w")
        ttk.Label(
            titles,
            text="Suppliers, stock purchases, purchase vouchers and business expenses.",
            style="PageSub.TLabel",
        ).pack(anchor="w", pady=(1, 0))

        tabs = ttk.Frame(head, style="App.TFrame")
        tabs.pack(side="right")
        for key, label in (
            ("purchases", "Purchases"),
            ("suppliers", "Suppliers"),
            ("expenses", "Expenses"),
        ):
            button = ttk.Button(
                tabs,
                text=label,
                style="SmallGhost.TButton",
                command=lambda target=key: self._show_section(target),
                cursor="hand2",
            )
            button.pack(side="left", padx=(0, 6))
            self._tab_buttons[key] = button

        self._holder = ttk.Frame(self, style="App.TFrame")
        self._holder.pack(fill="both", expand=True, padx=16, pady=(0, 12))
        self._show_section("purchases")

    # ---------------------------------------------------------------- sections
    def _show_section(self, name: str) -> None:
        self._section = name
        for key, button in self._tab_buttons.items():
            button.configure(style="SmallPrimary.TButton" if key == name else "SmallGhost.TButton")
        for child in self._holder.winfo_children():
            child.destroy()
        frame = ttk.Frame(self._holder, style="App.TFrame")
        frame.pack(fill="both", expand=True)
        if name == "purchases":
            self._build_purchases(frame)
        elif name == "suppliers":
            self._build_suppliers(frame)
        else:
            self._build_expenses(frame)

    # --------------------------------------------------------------- purchases
    def _build_purchases(self, parent: ttk.Frame) -> None:
        self._p_from_var = tk.StringVar()
        self._p_to_var = tk.StringVar()
        self._p_supplier_var = tk.StringVar(value=ALL_SUPPLIERS)
        self._p_status_var = tk.StringVar(value="All statuses")
        self._p_search_var = tk.StringVar()
        self._p_summary_var = tk.StringVar(value="")
        self._p_footer_var = tk.StringVar(
            value="Select a purchase and choose View / Print Voucher to inspect it, print it or void it."
        )
        self._supplier_filter_ids: dict[str, int | None] = {ALL_SUPPLIERS: None}
        try:
            suppliers = self.services.purchases.list_suppliers(include_inactive=True)
        except ForgeError:
            suppliers = []
        for supplier in suppliers:
            self._supplier_filter_ids[supplier.name] = supplier.id

        filter_card = self.card(parent, padding=(12, 9))
        filter_card.pack(fill="x")
        bar = ttk.Frame(filter_card, style="Card.TFrame")
        bar.pack(fill="x")
        bar.columnconfigure(9, weight=1)
        ttk.Label(bar, text="From", style="CardText.TLabel").grid(row=0, column=0, padx=(0, 5), sticky="w")
        from_entry = ttk.Entry(bar, textvariable=self._p_from_var, style="Form.TEntry", width=11)
        from_entry.grid(row=0, column=1, padx=(0, 10), sticky="w")
        ttk.Label(bar, text="To", style="CardText.TLabel").grid(row=0, column=2, padx=(0, 5), sticky="w")
        to_entry = ttk.Entry(bar, textvariable=self._p_to_var, style="Form.TEntry", width=11)
        to_entry.grid(row=0, column=3, padx=(0, 10), sticky="w")
        ttk.Label(bar, text="Supplier", style="CardText.TLabel").grid(row=0, column=4, padx=(0, 5), sticky="w")
        ttk.Combobox(
            bar,
            textvariable=self._p_supplier_var,
            values=tuple(self._supplier_filter_ids),
            state="readonly",
            style="Form.TCombobox",
            width=18,
        ).grid(row=0, column=5, padx=(0, 10), sticky="w")
        ttk.Label(bar, text="Status", style="CardText.TLabel").grid(row=0, column=6, padx=(0, 5), sticky="w")
        ttk.Combobox(
            bar,
            textvariable=self._p_status_var,
            values=tuple(STATUS_FILTERS),
            state="readonly",
            style="Form.TCombobox",
            width=11,
        ).grid(row=0, column=7, padx=(0, 10), sticky="w")
        ttk.Label(bar, text="Search", style="CardText.TLabel").grid(row=0, column=8, padx=(0, 5), sticky="w")
        search_entry = ttk.Entry(bar, textvariable=self._p_search_var, style="Form.TEntry")
        search_entry.grid(row=0, column=9, padx=(0, 10), sticky="ew")
        buttons = ttk.Frame(bar, style="Card.TFrame")
        buttons.grid(row=0, column=10, sticky="e")
        ttk.Button(
            buttons, text="Search", style="SmallPrimary.TButton", command=self._load_purchases, cursor="hand2"
        ).pack(side="left")
        ttk.Button(
            buttons, text="Reset", style="SmallGhost.TButton", command=self._reset_purchases, cursor="hand2"
        ).pack(side="left", padx=(6, 0))
        for widget in (from_entry, to_entry, search_entry):
            widget.bind("<Return>", lambda _event: self._load_purchases())
        tk.Label(
            filter_card,
            textvariable=self._p_summary_var,
            bg=COLORS["workspace"],
            fg=COLORS["text"],
            font=ui_font(9),
            anchor="w",
        ).pack(fill="x", pady=(7, 0))
        ttk.Label(
            filter_card,
            text="Dates use YYYY-MM-DD. Leave a date blank to ignore that limit. Void purchases are excluded from totals.",
            style="CardText.TLabel",
        ).pack(anchor="w", pady=(2, 0))

        table_card = self.card(parent, padding=(12, 9))
        table_card.pack(fill="both", expand=True, pady=(10, 0))
        wrap, self._p_tree = self.make_tree(
            table_card,
            ("no", "date", "supplier", "ref", "paid_from", "total", "paid", "due", "items", "status", "by"),
            {
                "no": "Purchase",
                "date": "Date",
                "supplier": "Supplier",
                "ref": "Invoice Ref",
                "paid_from": "Paid From",
                "total": "Total",
                "paid": "Paid",
                "due": "Due",
                "items": "Items",
                "status": "Status",
                "by": "Recorded By",
            },
            {
                "no": 92,
                "date": 148,
                "supplier": 160,
                "ref": 92,
                "paid_from": 182,
                "total": 98,
                "paid": 95,
                "due": 90,
                "items": 52,
                "status": 62,
                "by": 80,
            },
            anchors={"total": "e", "paid": "e", "due": "e", "items": "center"},
            stretch={"supplier": True},
            height=12,
        )
        wrap.pack(fill="both", expand=True, pady=(0, 6))
        self._p_tree.tag_configure("void", foreground=COLORS["muted"])
        self._p_tree.bind("<Double-1>", lambda _event: self._open_purchase())
        self._p_tree.bind("<Return>", lambda _event: self._open_purchase())

        footer = ttk.Frame(table_card, style="Card.TFrame")
        footer.pack(fill="x")
        ttk.Label(footer, textvariable=self._p_footer_var, style="CardText.TLabel").pack(side="left")
        ttk.Button(
            footer,
            text="View / Print Voucher",
            style="SmallPrimary.TButton",
            command=self._open_purchase,
            cursor="hand2",
        ).pack(side="right")
        ttk.Button(
            footer,
            text="New Purchase",
            style="SmallGhost.TButton",
            command=self._new_purchase,
            cursor="hand2",
        ).pack(side="right", padx=(0, 6))

        self._load_purchases()

    def _reset_purchases(self) -> None:
        self._p_from_var.set("")
        self._p_to_var.set("")
        self._p_supplier_var.set(ALL_SUPPLIERS)
        self._p_status_var.set("All statuses")
        self._p_search_var.set("")
        self._load_purchases()

    def _load_purchases(self) -> None:
        try:
            purchases = self.services.purchases.list_purchases(
                self.user,
                date_from=self._p_from_var.get().strip() or None,
                date_to=self._p_to_var.get().strip() or None,
                supplier_id=self._supplier_filter_ids.get(self._p_supplier_var.get()),
                status=STATUS_FILTERS.get(self._p_status_var.get()),
                search=self._p_search_var.get().strip() or None,
                limit=500,
            )
        except (ForgeError, ValueError) as exc:
            self._p_summary_var.set(str(exc))
            return
        self._purchases = {purchase.id: purchase for purchase in purchases}
        self._p_tree.delete(*self._p_tree.get_children())
        for index, purchase in enumerate(purchases):
            tags: tuple[str, ...] = ("odd",) if index % 2 else ()
            if purchase.is_void:
                tags += ("void",)
            self._p_tree.insert(
                "",
                "end",
                iid=str(purchase.id),
                values=(
                    purchase.purchase_no,
                    short_datetime(purchase.created_at),
                    purchase.supplier_name or "—",
                    purchase.invoice_ref or "—",
                    purchase.paid_from_label,
                    self.money(purchase.total_paisa),
                    self.money(purchase.paid_paisa),
                    self.money(purchase.due_paisa),
                    purchase.item_count,
                    purchase.status_label,
                    purchase.created_by_name or "—",
                ),
                tags=tags,
            )
        live = [purchase for purchase in purchases if not purchase.is_void]
        total = sum(purchase.total_paisa for purchase in live)
        paid = sum(purchase.paid_paisa for purchase in live)
        due = sum(purchase.due_paisa for purchase in live)
        self._p_summary_var.set(
            f"{len(purchases)} purchase(s)  ·  Posted total {self.money(total)}  ·  Paid {self.money(paid)}  ·  Payable {self.money(due)}"
        )

    def _new_purchase(self) -> None:
        created = NewPurchaseDialog.show(self, services=self.services, user=self.user)
        if created is not None:
            self._load_purchases()
            self._p_footer_var.set(
                f"Purchase {created.purchase_no} posted for {self.money(created.total_paisa)}. Product stock was updated."
            )

    def _open_purchase(self) -> None:
        selection = self._p_tree.selection()
        if not selection:
            self.show_error(ForgeError("Select a purchase first."))
            return
        purchase = self._purchases.get(int(selection[0]))
        if purchase is None:
            return
        result = PurchaseDetailDialog.show(
            self,
            purchase=purchase,
            services=self.services,
            user=self.user,
            symbol=self.symbol,
        )
        self._load_purchases()
        if result == "voided":
            self._p_footer_var.set(
                f"Purchase {purchase.purchase_no} voided. Stock, cash and payable effects were reversed."
            )
        elif self._p_tree.exists(str(purchase.id)):
            self._p_tree.selection_set(str(purchase.id))

    # --------------------------------------------------------------- suppliers
    def _build_suppliers(self, parent: ttk.Frame) -> None:
        self._s_search_var = tk.StringVar()
        self._s_inactive_var = tk.BooleanVar(value=False)
        self._s_summary_var = tk.StringVar(value="")

        filter_card = self.card(parent, padding=(12, 9))
        filter_card.pack(fill="x")
        bar = ttk.Frame(filter_card, style="Card.TFrame")
        bar.pack(fill="x")
        bar.columnconfigure(2, weight=1)
        ttk.Label(bar, text="Search", style="CardText.TLabel").grid(row=0, column=0, padx=(0, 5), sticky="w")
        search_entry = ttk.Entry(bar, textvariable=self._s_search_var, style="Form.TEntry")
        search_entry.grid(row=0, column=1, columnspan=2, padx=(0, 10), sticky="ew")
        search_entry.bind("<Return>", lambda _event: self._load_suppliers())
        ttk.Checkbutton(
            bar,
            text="Show inactive",
            variable=self._s_inactive_var,
            style="Card.TCheckbutton",
            command=self._load_suppliers,
        ).grid(row=0, column=3, padx=(0, 10), sticky="w")
        ttk.Button(
            bar, text="Search", style="SmallPrimary.TButton", command=self._load_suppliers, cursor="hand2"
        ).grid(row=0, column=4, sticky="e")
        tk.Label(
            filter_card,
            textvariable=self._s_summary_var,
            bg=COLORS["workspace"],
            fg=COLORS["text"],
            font=ui_font(9),
            anchor="w",
        ).pack(fill="x", pady=(7, 0))

        table_card = self.card(parent, padding=(12, 9))
        table_card.pack(fill="both", expand=True, pady=(10, 0))
        wrap, self._s_tree = self.make_tree(
            table_card,
            ("name", "contact", "phone", "address", "notes", "status"),
            {
                "name": "Supplier",
                "contact": "Contact Person",
                "phone": "Phone",
                "address": "Address",
                "notes": "Notes",
                "status": "Status",
            },
            {
                "name": 190,
                "contact": 140,
                "phone": 120,
                "address": 260,
                "notes": 220,
                "status": 80,
            },
            stretch={"address": True, "notes": True},
            height=13,
        )
        wrap.pack(fill="both", expand=True, pady=(0, 6))
        self._s_tree.tag_configure("inactive", foreground=COLORS["muted"])
        self._s_tree.bind("<Double-1>", lambda _event: self._edit_supplier())
        self._s_tree.bind("<Return>", lambda _event: self._edit_supplier())

        footer = ttk.Frame(table_card, style="Card.TFrame")
        footer.pack(fill="x")
        ttk.Label(
            footer,
            text="Select a supplier and choose Edit Supplier, or double-click a row.",
            style="CardText.TLabel",
        ).pack(side="left")
        ttk.Button(
            footer, text="Add Supplier", style="SmallPrimary.TButton", command=self._add_supplier, cursor="hand2"
        ).pack(side="right")
        ttk.Button(
            footer, text="Edit Supplier", style="SmallGhost.TButton", command=self._edit_supplier, cursor="hand2"
        ).pack(side="right", padx=(0, 6))

        self._load_suppliers()

    def _load_suppliers(self) -> None:
        try:
            suppliers = self.services.purchases.list_suppliers(
                include_inactive=self._s_inactive_var.get()
            )
        except (ForgeError, ValueError) as exc:
            self._s_summary_var.set(str(exc))
            return
        needle = self._s_search_var.get().strip().lower()
        if needle:
            suppliers = [
                supplier
                for supplier in suppliers
                if needle
                in " ".join(
                    (supplier.name, supplier.contact_person, supplier.phone, supplier.address)
                ).lower()
            ]
        self._suppliers = {supplier.id: supplier for supplier in suppliers}
        self._s_tree.delete(*self._s_tree.get_children())
        for index, supplier in enumerate(suppliers):
            tags: tuple[str, ...] = ("odd",) if index % 2 else ()
            if not supplier.is_active:
                tags += ("inactive",)
            self._s_tree.insert(
                "",
                "end",
                iid=str(supplier.id),
                values=(
                    supplier.name,
                    supplier.contact_person or "—",
                    supplier.phone or "—",
                    supplier.address or "—",
                    supplier.notes or "—",
                    "Active" if supplier.is_active else "Inactive",
                ),
                tags=tags,
            )
        active = sum(1 for supplier in suppliers if supplier.is_active)
        self._s_summary_var.set(
            f"{len(suppliers)} supplier(s) shown  ·  {active} active"
        )

    def _add_supplier(self) -> None:
        created = SupplierDialog.show(self, services=self.services, user=self.user)
        if created is not None:
            self._load_suppliers()

    def _edit_supplier(self) -> None:
        selection = self._s_tree.selection()
        if not selection:
            self.show_error(ForgeError("Select a supplier first."))
            return
        supplier = self._suppliers.get(int(selection[0]))
        if supplier is None:
            return
        updated = SupplierDialog.show(
            self, services=self.services, user=self.user, supplier=supplier
        )
        if updated is not None:
            self._load_suppliers()

    # ---------------------------------------------------------------- expenses
    def _build_expenses(self, parent: ttk.Frame) -> None:
        self._e_from_var = tk.StringVar()
        self._e_to_var = tk.StringVar()
        self._e_category_var = tk.StringVar(value="All categories")
        self._e_paid_var = tk.StringVar(value="All methods")
        self._e_search_var = tk.StringVar()
        self._e_summary_var = tk.StringVar(value="")

        filter_card = self.card(parent, padding=(12, 9))
        filter_card.pack(fill="x")
        bar = ttk.Frame(filter_card, style="Card.TFrame")
        bar.pack(fill="x")
        bar.columnconfigure(9, weight=1)
        ttk.Label(bar, text="From", style="CardText.TLabel").grid(row=0, column=0, padx=(0, 5), sticky="w")
        from_entry = ttk.Entry(bar, textvariable=self._e_from_var, style="Form.TEntry", width=11)
        from_entry.grid(row=0, column=1, padx=(0, 10), sticky="w")
        ttk.Label(bar, text="To", style="CardText.TLabel").grid(row=0, column=2, padx=(0, 5), sticky="w")
        to_entry = ttk.Entry(bar, textvariable=self._e_to_var, style="Form.TEntry", width=11)
        to_entry.grid(row=0, column=3, padx=(0, 10), sticky="w")
        ttk.Label(bar, text="Category", style="CardText.TLabel").grid(row=0, column=4, padx=(0, 5), sticky="w")
        ttk.Combobox(
            bar,
            textvariable=self._e_category_var,
            values=("All categories",) + EXPENSE_CATEGORIES,
            state="readonly",
            style="Form.TCombobox",
            width=13,
        ).grid(row=0, column=5, padx=(0, 10), sticky="w")
        ttk.Label(bar, text="Paid from", style="CardText.TLabel").grid(row=0, column=6, padx=(0, 5), sticky="w")
        ttk.Combobox(
            bar,
            textvariable=self._e_paid_var,
            values=("All methods", "Cash", "Bank"),
            state="readonly",
            style="Form.TCombobox",
            width=11,
        ).grid(row=0, column=7, padx=(0, 10), sticky="w")
        ttk.Label(bar, text="Search", style="CardText.TLabel").grid(row=0, column=8, padx=(0, 5), sticky="w")
        search_entry = ttk.Entry(bar, textvariable=self._e_search_var, style="Form.TEntry")
        search_entry.grid(row=0, column=9, padx=(0, 10), sticky="ew")
        buttons = ttk.Frame(bar, style="Card.TFrame")
        buttons.grid(row=0, column=10, sticky="e")
        ttk.Button(
            buttons, text="Search", style="SmallPrimary.TButton", command=self._load_expenses, cursor="hand2"
        ).pack(side="left")
        ttk.Button(
            buttons, text="Reset", style="SmallGhost.TButton", command=self._reset_expenses, cursor="hand2"
        ).pack(side="left", padx=(6, 0))
        for widget in (from_entry, to_entry, search_entry):
            widget.bind("<Return>", lambda _event: self._load_expenses())
        tk.Label(
            filter_card,
            textvariable=self._e_summary_var,
            bg=COLORS["workspace"],
            fg=COLORS["text"],
            font=ui_font(9),
            anchor="w",
        ).pack(fill="x", pady=(7, 0))
        ttk.Label(
            filter_card,
            text="Cash expenses are deducted from the open register shift. Dates use YYYY-MM-DD; leave blank to ignore.",
            style="CardText.TLabel",
        ).pack(anchor="w", pady=(2, 0))

        table_card = self.card(parent, padding=(12, 9))
        table_card.pack(fill="both", expand=True, pady=(10, 0))
        wrap, self._e_tree = self.make_tree(
            table_card,
            ("date", "category", "description", "payee", "paid_from", "amount", "notes", "by"),
            {
                "date": "Date",
                "category": "Category",
                "description": "Description",
                "payee": "Paid To",
                "paid_from": "Paid From",
                "amount": "Amount",
                "notes": "Notes",
                "by": "Recorded By",
            },
            {
                "date": 130,
                "category": 100,
                "description": 260,
                "payee": 140,
                "paid_from": 80,
                "amount": 105,
                "notes": 200,
                "by": 110,
            },
            anchors={"amount": "e"},
            stretch={"description": True, "notes": True},
            height=12,
        )
        wrap.pack(fill="both", expand=True, pady=(0, 6))

        footer = ttk.Frame(table_card, style="Card.TFrame")
        footer.pack(fill="x")
        ttk.Label(
            footer,
            text="Expenses are only recorded here — they cannot be edited or deleted; record adjustments separately.",
            style="CardText.TLabel",
        ).pack(side="left")
        ttk.Button(
            footer, text="Record Expense", style="SmallPrimary.TButton", command=self._record_expense, cursor="hand2"
        ).pack(side="right")

        self._load_expenses()

    def _reset_expenses(self) -> None:
        self._e_from_var.set("")
        self._e_to_var.set("")
        self._e_category_var.set("All categories")
        self._e_paid_var.set("All methods")
        self._e_search_var.set("")
        self._load_expenses()

    def _load_expenses(self) -> None:
        category = self._e_category_var.get()
        paid = self._e_paid_var.get()
        try:
            expenses = self.services.purchases.list_expenses(
                self.user,
                date_from=self._e_from_var.get().strip() or None,
                date_to=self._e_to_var.get().strip() or None,
                paid_from=None if paid == "All methods" else paid.lower(),
                category=None if category == "All categories" else category,
                search=self._e_search_var.get().strip() or None,
                limit=500,
            )
        except (ForgeError, ValueError) as exc:
            self._e_summary_var.set(str(exc))
            return
        self._expenses = {expense.id: expense for expense in expenses}
        self._e_tree.delete(*self._e_tree.get_children())
        for index, expense in enumerate(expenses):
            tags: tuple[str, ...] = ("odd",) if index % 2 else ()
            self._e_tree.insert(
                "",
                "end",
                iid=str(expense.id),
                values=(
                    short_datetime(expense.created_at),
                    expense.category,
                    expense.description,
                    expense.payee or "—",
                    expense.paid_from_label,
                    self.money(expense.amount_paisa),
                    expense.notes or "—",
                    expense.created_by_name or "—",
                ),
                tags=tags,
            )
        total = sum(expense.amount_paisa for expense in expenses)
        self._e_summary_var.set(
            f"{len(expenses)} expense(s)  ·  Total {self.money(total)}"
        )

    def _record_expense(self) -> None:
        created = ExpenseDialog.show(self, services=self.services, user=self.user)
        if created is not None:
            self._load_expenses()

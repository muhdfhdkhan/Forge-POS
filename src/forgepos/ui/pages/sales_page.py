"""Sales page: filter completed invoices and inspect items and payments."""

from __future__ import annotations

import tkinter as tk
from datetime import datetime
from tkinter import ttk

from forgepos.core.errors import ForgeError
from forgepos.core.money import format_money
from forgepos.modules.orders import ORDER_TYPE_LABELS, Order
from forgepos.ui.pages.base import BasePage
from forgepos.ui.pages.common import short_datetime
from forgepos.ui.pages.orders_page import order_party
from forgepos.ui.theme import COLORS, ui_font
from forgepos.ui.widgets import ModalDialog

TYPE_FILTERS: dict[str, str | None] = {
    "All types": None,
    "Takeaway": "takeaway",
    "Delivery": "delivery",
    "Dine-in": "dine_in",
}


class SalesDetailDialog(ModalDialog):
    """Read-only view of a completed sale: items, payments and totals."""

    def __init__(self, parent: tk.Misc, *, order: Order, symbol: str) -> None:
        self.order = order
        self._symbol = symbol
        super().__init__(
            parent,
            f"Sale Details — {order.display_ref}",
            width=660,
            save_text="Close",
            cancel_text=None,
        )

    def money(self, paisa: int) -> str:
        return format_money(paisa, self._symbol)

    def build(self, body: ttk.Frame) -> None:
        order = self.order

        # ---- summary strip -------------------------------------------------
        summary = ttk.Frame(body, style="SoftCard.TFrame", padding=(12, 8))
        summary.pack(fill="x")
        fields: tuple[tuple[str, str], ...] = (
            ("Invoice", order.invoice_no or "—"),
            ("Date & Time", short_datetime(order.completed_at)),
            ("Order Type", order.order_type_label),
            ("Status", order.payment_status),
            ("Customer", order.customer_display),
            ("Table", order.table_name or "—"),
            ("Cashier", order.cashier_name or "—"),
            ("Order Ref", order.order_no),
        )
        for index, (label, value) in enumerate(fields):
            row, column = divmod(index, 4)
            cell = tk.Frame(summary, bg=COLORS["soft"])
            cell.grid(row=row, column=column, sticky="w", padx=(0, 12), pady=2)
            tk.Label(
                cell, text=label.upper(), bg=COLORS["soft"], fg=COLORS["muted"], font=ui_font(8, "bold")
            ).pack(anchor="w")
            tk.Label(
                cell, text=value, bg=COLORS["soft"], fg=COLORS["text"], font=ui_font(10, "bold")
            ).pack(anchor="w")
        for column in range(4):
            summary.columnconfigure(column, weight=1, uniform="sum")

        # ---- items ---------------------------------------------------------
        ttk.Label(body, text="Items", style="Field.TLabel").pack(anchor="w", pady=(10, 3))
        items_box = ttk.Frame(body, style="Form.TFrame")
        items_box.pack(fill="x")
        items_tree = ttk.Treeview(
            items_box,
            columns=("item", "qty", "rate", "total"),
            show="headings",
            height=min(max(len(order.items), 2), 6),
        )
        for name, text, width, anchor, stretch in (
            ("item", "Item", 330, "w", True),
            ("qty", "Qty", 50, "center", False),
            ("rate", "Rate", 100, "e", False),
            ("total", "Total", 110, "e", False),
        ):
            items_tree.heading(name, text=text, anchor="e" if anchor == "e" else "w")
            items_tree.column(name, width=width, anchor=anchor, stretch=stretch)
        items_scroll = ttk.Scrollbar(items_box, orient="vertical", command=items_tree.yview)
        items_tree.configure(yscrollcommand=items_scroll.set)
        items_tree.pack(side="left", fill="x", expand=True)
        items_scroll.pack(side="right", fill="y")
        for index, item in enumerate(order.items):
            label = item.product_name + (f" ({item.notes})" if item.notes else "")
            items_tree.insert(
                "",
                "end",
                values=(label, item.quantity, self.money(item.unit_price_paisa), self.money(item.line_total_paisa)),
                tags=("odd",) if index % 2 else (),
            )
        items_tree.tag_configure("odd", background=COLORS["soft"])

        # ---- payments ------------------------------------------------------
        ttk.Label(body, text="Payments", style="Field.TLabel").pack(anchor="w", pady=(10, 3))
        if order.payments:
            pay_box = ttk.Frame(body, style="Form.TFrame")
            pay_box.pack(fill="x")
            pay_tree = ttk.Treeview(
                pay_box,
                columns=("method", "amount", "reference", "received", "change"),
                show="headings",
                height=min(len(order.payments), 4),
            )
            for name, text, width, anchor, stretch in (
                ("method", "Method", 150, "w", True),
                ("amount", "Amount", 100, "e", False),
                ("reference", "Reference", 130, "w", False),
                ("received", "Cash Received", 110, "e", False),
                ("change", "Change", 90, "e", False),
            ):
                pay_tree.heading(name, text=text, anchor="e" if anchor == "e" else "w")
                pay_tree.column(name, width=width, anchor=anchor, stretch=stretch)
            pay_scroll = ttk.Scrollbar(pay_box, orient="vertical", command=pay_tree.yview)
            pay_tree.configure(yscrollcommand=pay_scroll.set)
            pay_tree.pack(side="left", fill="x", expand=True)
            pay_scroll.pack(side="right", fill="y")
            for index, payment in enumerate(order.payments):
                pay_tree.insert(
                    "",
                    "end",
                    values=(
                        payment.method_label,
                        self.money(payment.amount_paisa),
                        payment.reference or "—",
                        self.money(payment.received_paisa) if payment.received_paisa is not None else "—",
                        self.money(payment.change_paisa),
                    ),
                    tags=("odd",) if index % 2 else (),
                )
            pay_tree.tag_configure("odd", background=COLORS["soft"])
        else:
            ttk.Label(
                body,
                text="No payment was due for this sale.",
                style="CardText.TLabel",
            ).pack(anchor="w", pady=(0, 2))

        # ---- totals --------------------------------------------------------
        totals = ttk.Frame(body, style="Form.TFrame")
        totals.pack(fill="x", pady=(10, 0))
        grid = ttk.Frame(totals, style="Form.TFrame")
        grid.pack(side="right")
        lines: list[tuple[str, str, bool]] = [
            ("Subtotal", self.money(order.subtotal_paisa), False),
            ("Discount", f"- {self.money(order.discount_paisa)}" if order.discount_paisa else self.money(0), False),
            ("Delivery Charge", self.money(order.delivery_charge_paisa), False),
            ("Tax", self.money(order.tax_paisa), False),
            ("Grand Total", self.money(order.total_paisa), True),
            ("Paid", self.money(order.paid_paisa), False),
            ("Credit Due", self.money(order.due_paisa), False),
        ]
        for row, (label, value, strong) in enumerate(lines):
            ttk.Label(
                grid,
                text=label,
                style="Field.TLabel" if strong else "FieldInline.TLabel",
            ).grid(row=row, column=0, sticky="w", padx=(0, 24), pady=(1, 1))
            color = COLORS["text"]
            if label in ("Paid", "Grand Total"):
                color = COLORS["success"]
            if label == "Credit Due" and order.due_paisa > 0:
                color = COLORS["occupied_text"]
            tk.Label(
                grid,
                text=value,
                bg=COLORS["workspace"],
                fg=color,
                font=ui_font(12 if strong else 10, "bold" if strong else "normal"),
                anchor="e",
            ).grid(row=row, column=1, sticky="e", pady=(1, 1))

    def on_save(self) -> object:
        return None


class SalesPage(BasePage):
    def build(self, **_: object) -> None:
        self._orders: dict[int, Order] = {}
        today = datetime.now().strftime("%Y-%m-%d")
        self._from_var = tk.StringVar(value=today)
        self._to_var = tk.StringVar(value=today)
        self._type_var = tk.StringVar(value="All types")
        self._search_var = tk.StringVar()
        self._summary_var = tk.StringVar(value="")

        head = ttk.Frame(self, style="App.TFrame")
        head.pack(fill="x", padx=16, pady=(12, 8))
        titles = ttk.Frame(head, style="App.TFrame")
        titles.pack(side="left")
        ttk.Label(titles, text="Sales", style="PageTitle.TLabel").pack(anchor="w")
        ttk.Label(
            titles,
            text="Completed invoices. Completed sales are never edited or deleted; corrections belong to a future reversal workflow.",
            style="PageSub.TLabel",
        ).pack(anchor="w", pady=(1, 0))

        # ---- filters -------------------------------------------------------
        filter_card = self.card(self, padding=(12, 9))
        filter_card.pack(fill="x", padx=16)
        bar = ttk.Frame(filter_card, style="Card.TFrame")
        bar.pack(fill="x")
        bar.columnconfigure(7, weight=1)

        ttk.Label(bar, text="From", style="CardText.TLabel").grid(row=0, column=0, padx=(0, 5), sticky="w")
        from_entry = ttk.Entry(bar, textvariable=self._from_var, style="Form.TEntry", width=11)
        from_entry.grid(row=0, column=1, padx=(0, 12), sticky="w")
        ttk.Label(bar, text="To", style="CardText.TLabel").grid(row=0, column=2, padx=(0, 5), sticky="w")
        to_entry = ttk.Entry(bar, textvariable=self._to_var, style="Form.TEntry", width=11)
        to_entry.grid(row=0, column=3, padx=(0, 12), sticky="w")
        ttk.Label(bar, text="Type", style="CardText.TLabel").grid(row=0, column=4, padx=(0, 5), sticky="w")
        type_box = ttk.Combobox(
            bar,
            textvariable=self._type_var,
            values=tuple(TYPE_FILTERS),
            state="readonly",
            style="Form.TCombobox",
            width=11,
        )
        type_box.grid(row=0, column=5, padx=(0, 12), sticky="w")
        ttk.Label(bar, text="Search", style="CardText.TLabel").grid(row=0, column=6, padx=(0, 5), sticky="w")
        search_entry = ttk.Entry(bar, textvariable=self._search_var, style="Form.TEntry")
        search_entry.grid(row=0, column=7, padx=(0, 12), sticky="ew")

        buttons = ttk.Frame(bar, style="Card.TFrame")
        buttons.grid(row=0, column=8, sticky="e")
        ttk.Button(
            buttons, text="Search", style="SmallPrimary.TButton", command=self._load, cursor="hand2"
        ).pack(side="left")
        ttk.Button(
            buttons, text="Today", style="SmallGhost.TButton", command=self._today, cursor="hand2"
        ).pack(side="left", padx=(6, 0))
        ttk.Button(
            buttons, text="Reset", style="SmallGhost.TButton", command=self._reset, cursor="hand2"
        ).pack(side="left", padx=(6, 0))

        self._summary_label = tk.Label(
            filter_card,
            textvariable=self._summary_var,
            bg=COLORS["workspace"],
            fg=COLORS["muted"],
            font=ui_font(9),
            anchor="w",
        )
        self._summary_label.pack(fill="x", pady=(7, 0))
        ttk.Label(
            filter_card,
            text="Dates use YYYY-MM-DD. Leave a date blank to ignore that limit.",
            style="CardText.TLabel",
        ).pack(anchor="w", pady=(2, 0))

        for widget in (from_entry, to_entry, search_entry):
            widget.bind("<Return>", lambda _event: self._load())
        type_box.bind("<<ComboboxSelected>>", lambda _event: self._load())

        # ---- results -------------------------------------------------------
        table_card = self.card(self, padding=(12, 9))
        table_card.pack(fill="both", expand=True, padx=16, pady=(10, 12))
        wrap, self._tree = self.make_tree(
            table_card,
            ("invoice", "time", "type", "party", "cashier", "total", "payment", "status"),
            {
                "invoice": "Invoice",
                "time": "Date & Time",
                "type": "Type",
                "party": "Customer / Table",
                "cashier": "Cashier",
                "total": "Total",
                "payment": "Payment",
                "status": "Status",
            },
            {
                "invoice": 95,
                "time": 140,
                "type": 75,
                "party": 210,
                "cashier": 120,
                "total": 100,
                "payment": 230,
                "status": 85,
            },
            anchors={"total": "e"},
            stretch={"party": True, "payment": True},
            height=12,
        )
        wrap.pack(fill="both", expand=True, pady=(0, 6))
        self._tree.tag_configure("credit", foreground=COLORS["occupied_text"])
        self._tree.bind("<Double-1>", lambda _event: self._view_selected())
        self._tree.bind("<Return>", lambda _event: self._view_selected())

        footer = ttk.Frame(table_card, style="Card.TFrame")
        footer.pack(fill="x")
        ttk.Label(
            footer,
            text="Select a sale and choose View Sale Details to inspect its items and payments.",
            style="CardText.TLabel",
        ).pack(side="left")
        ttk.Button(
            footer,
            text="View Sale Details",
            style="SmallPrimary.TButton",
            command=self._view_selected,
            cursor="hand2",
        ).pack(side="right")

        self._load()

    # ---------------------------------------------------------------- helpers
    def _type_code(self) -> str | None:
        return TYPE_FILTERS.get(self._type_var.get())

    def _load(self) -> None:
        try:
            orders = self.services.orders.list_sales(
                self.user,
                date_from=self._from_var.get().strip() or None,
                date_to=self._to_var.get().strip() or None,
                search=self._search_var.get().strip() or None,
                order_type=self._type_code(),
                limit=500,
            )
        except (ForgeError, ValueError) as exc:
            self._summary_label.configure(fg=COLORS["error"])
            self._summary_var.set(str(exc))
            return
        except Exception as exc:  # pragma: no cover - defensive UI guard
            self._summary_label.configure(fg=COLORS["error"])
            self._summary_var.set(str(exc))
            return

        self._orders = {order.id: order for order in orders}
        self._tree.delete(*self._tree.get_children())
        for index, order in enumerate(orders):
            tags: tuple[str, ...] = ()
            if index % 2:
                tags += ("odd",)
            if order.due_paisa > 0:
                tags += ("credit",)
            self._tree.insert(
                "",
                "end",
                iid=str(order.id),
                values=(
                    order.display_ref,
                    short_datetime(order.completed_at),
                    ORDER_TYPE_LABELS.get(order.order_type, order.order_type),
                    order_party(order),
                    order.cashier_name or "—",
                    self.money(order.total_paisa),
                    order.payment_summary,
                    order.payment_status,
                ),
                tags=tags,
            )
        total = sum(order.total_paisa for order in orders)
        paid = sum(order.paid_paisa for order in orders)
        due = sum(order.due_paisa for order in orders)
        self._summary_label.configure(fg=COLORS["text"])
        self._summary_var.set(
            f"{len(orders)} sale(s)  ·  Total {self.money(total)}  ·  Paid {self.money(paid)}  ·  Credit due {self.money(due)}"
        )

    def _today(self) -> None:
        today = datetime.now().strftime("%Y-%m-%d")
        self._from_var.set(today)
        self._to_var.set(today)
        self._load()

    def _reset(self) -> None:
        self._from_var.set("")
        self._to_var.set("")
        self._search_var.set("")
        self._type_var.set("All types")
        self._load()

    def _view_selected(self) -> None:
        selection = self._tree.selection()
        if not selection:
            self.show_error(ForgeError("Select a sale first."))
            return
        order = self._orders.get(int(selection[0]))
        if order is None:
            return
        SalesDetailDialog.show(self, order=order, symbol=self.symbol)

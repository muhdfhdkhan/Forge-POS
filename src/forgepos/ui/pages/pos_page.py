"""POS page: takeaway, delivery and dine-in order entry, cart and payment."""

from __future__ import annotations

import sqlite3
import tkinter as tk
from dataclasses import dataclass
from tkinter import messagebox, ttk

from forgepos.core.errors import ForgeError
from forgepos.core.money import format_amount, format_money
from forgepos.modules.customers import Customer
from forgepos.modules.orders import (
    ORDER_TYPE_LABELS,
    CartItemInput,
    Order,
    OrderService,
    PaymentInput,
    TableInfo,
)
from forgepos.modules.products import Product
from forgepos.ui.pages.base import BasePage
from forgepos.ui.pages.common import parse_money, parse_optional_money
from forgepos.ui.theme import COLORS, ui_font
from forgepos.ui.widgets import ExpenseDialog, ModalDialog, ReceiptDialog
from forgepos.ui.widgets.receipt_dialog import outcome_summary

SEARCH_PLACEHOLDER = "Search product name or code..."
ALL_CATEGORIES = "All categories"
ORDER_TYPE_BUTTONS: tuple[tuple[str, str], ...] = (
    ("takeaway", "TAKEAWAY"),
    ("delivery", "DELIVERY"),
    ("dine_in", "DINE-IN"),
)


@dataclass
class _CartLine:
    product_id: int
    name: str
    sku: str
    unit_price_paisa: int
    quantity: int
    notes: str = ""


# --------------------------------------------------------------------- dialogs
class QuickCustomerDialog(ModalDialog):
    """Add a registered customer without leaving the POS screen."""

    def __init__(self, parent: tk.Misc, *, services, user) -> None:
        self._services = services
        self._user = user
        self.name_var = tk.StringVar()
        self.phone_var = tk.StringVar()
        self.address_var = tk.StringVar()
        super().__init__(
            parent,
            "New Customer",
            width=480,
            save_text="Save Customer",
            subtitle="The new customer is saved, selected on this order and can use credit (udhaar) once the sale is completed.",
        )

    def build(self, body: ttk.Frame) -> None:
        body.columnconfigure(0, weight=1)
        entries: list[ttk.Entry] = []
        for index, (label, variable) in enumerate(
            (
                ("Full name", self.name_var),
                ("Phone number", self.phone_var),
                ("Delivery address", self.address_var),
            )
        ):
            ttk.Label(body, text=label, style="Field.TLabel").grid(
                row=index * 2, column=0, sticky="w", pady=(0, 3)
            )
            entry = ttk.Entry(body, textvariable=variable, style="Form.TEntry")
            entry.grid(row=index * 2 + 1, column=0, sticky="ew", pady=(0, 8))
            entry.bind("<Return>", lambda _event: self.submit())
            entries.append(entry)
        self.focus_first(entries[0])

    def on_save(self) -> object:
        return self._services.customers.create_customer(
            self._user,
            name=self.name_var.get(),
            phone=self.phone_var.get(),
            address=self.address_var.get(),
        )


class PaymentDialog(ModalDialog):
    """Take one or more tenders (split payments allowed) and complete the sale."""

    def __init__(self, parent: tk.Misc, *, services, user, order: Order) -> None:
        self._services = services
        self._user = user
        self.order = order
        self._symbol = services.settings.get("currency_symbol") or "Rs."
        self._total = order.total_paisa
        self._remaining = order.total_paisa
        self._payments: list[PaymentInput] = []

        self._method_map: dict[str, str] = {"Cash": "cash", "Card": "card", "Bank Transfer": "bank"}
        if self._credit_allowed():
            self._method_map["Credit (Udhaar)"] = "credit"
        self._methods = tuple(self._method_map)

        self.method_var = tk.StringVar(value="Cash")
        self.amount_var = tk.StringVar(value=format_amount(self._total))
        self.received_var = tk.StringVar()
        self.reference_var = tk.StringVar()
        super().__init__(
            parent,
            f"Take Payment — {order.order_no or order.display_ref}",
            width=680,
            save_text="Complete Payment",
            cancel_text="Back to Order",
            subtitle=(
                f"{order.order_type_label} · {order.customer_display} · "
                "The invoice number is assigned when payment completes."
            ),
        )

    # ---------------------------------------------------------------- helpers
    def _money(self, paisa: int) -> str:
        return format_money(paisa, self._symbol)

    def _credit_allowed(self) -> bool:
        customer_id = self.order.customer_id
        if customer_id is None:
            return False
        try:
            customer = self._services.customers.get_customer(customer_id)
        except ForgeError:
            return False
        return customer.is_active and not customer.is_default

    # ------------------------------------------------------------------ build
    def build(self, body: ttk.Frame) -> None:
        # ---- summary strip -------------------------------------------------
        summary = ttk.Frame(body, style="SoftCard.TFrame", padding=(12, 8))
        summary.pack(fill="x")
        for index in range(3):
            summary.columnconfigure(index, weight=1, uniform="pay-sum")
        cells = (
            ("ORDER", f"{self.order.order_no or '—'} · {self.order.order_type_label}", COLORS["text"], 10, "bold"),
            ("CUSTOMER", self.order.customer_display, COLORS["text"], 10, "bold"),
            ("TOTAL DUE", self._money(self._total), COLORS["primary"], 15, "bold"),
        )
        for index, (label, value, color, size, weight) in enumerate(cells):
            cell = tk.Frame(summary, bg=COLORS["soft"])
            cell.grid(row=0, column=index, sticky="w", padx=(0, 14))
            tk.Label(
                cell, text=label, bg=COLORS["soft"], fg=COLORS["muted"], font=ui_font(8, "bold")
            ).pack(anchor="w")
            tk.Label(
                cell, text=value, bg=COLORS["soft"], fg=color, font=ui_font(size, weight), anchor="w"
            ).pack(anchor="w")

        # ---- tender entry --------------------------------------------------
        form = ttk.Frame(body, style="Form.TFrame")
        form.pack(fill="x", pady=(10, 0))
        self._form = form

        def add_field(column: int, label: str, widget: tk.Misc, *, weight: int = 0) -> None:
            ttk.Label(form, text=label, style="Field.TLabel").grid(
                row=0, column=column, sticky="w", pady=(0, 3), padx=(0, 8)
            )
            widget.grid(row=1, column=column, sticky="ew", padx=(0, 8))
            if weight:
                form.columnconfigure(column, weight=weight)

        self.method_box = ttk.Combobox(
            form,
            textvariable=self.method_var,
            values=self._methods,
            state="readonly",
            style="Form.TCombobox",
            width=14,
        )
        self.method_box.bind("<<ComboboxSelected>>", self._on_method_changed)
        add_field(0, "Method", self.method_box)

        self.amount_entry = ttk.Entry(form, textvariable=self.amount_var, style="Form.TEntry", width=12)
        add_field(1, "Amount (Rs.)", self.amount_entry, weight=1)

        self.received_entry = ttk.Entry(form, textvariable=self.received_var, style="Form.TEntry", width=12)
        add_field(2, "Cash received (Rs.)", self.received_entry, weight=1)

        self.reference_entry = ttk.Entry(form, textvariable=self.reference_var, style="Form.TEntry", width=16)
        add_field(3, "Reference", self.reference_entry, weight=1)

        ttk.Button(
            form,
            text="Add Payment",
            style="SmallPrimary.TButton",
            command=self._add_payment,
            cursor="hand2",
        ).grid(row=1, column=4, sticky="ew", pady=(0, 0))
        for entry in (self.amount_entry, self.received_entry, self.reference_entry):
            entry.bind("<Return>", lambda _event: self._add_payment())

        ttk.Label(
            body,
            text="Cash received is optional — leave it blank for exact cash. Credit (Udhaar) is offered only for an active registered customer.",
            style="Hint.TLabel",
            wraplength=620,
            justify="left",
        ).pack(anchor="w", pady=(5, 0))

        # ---- added payments ------------------------------------------------
        ttk.Label(body, text="Payments Added", style="Field.TLabel").pack(anchor="w", pady=(10, 3))
        pay_box = ttk.Frame(body, style="Form.TFrame")
        pay_box.pack(fill="x")
        self.payments_tree = ttk.Treeview(
            pay_box,
            columns=("method", "amount", "reference", "received", "change"),
            show="headings",
            height=4,
            selectmode="browse",
        )
        for name, text, width, anchor, stretch in (
            ("method", "Method", 150, "w", True),
            ("amount", "Amount", 105, "e", False),
            ("reference", "Reference", 140, "w", True),
            ("received", "Cash Received", 115, "e", False),
            ("change", "Change", 95, "e", False),
        ):
            self.payments_tree.heading(name, text=text, anchor="w")
            self.payments_tree.column(name, width=width, anchor=anchor, stretch=stretch)
        pay_scroll = ttk.Scrollbar(pay_box, orient="vertical", command=self.payments_tree.yview)
        self.payments_tree.configure(yscrollcommand=pay_scroll.set)
        self.payments_tree.pack(side="left", fill="x", expand=True)
        pay_scroll.pack(side="right", fill="y")
        self.payments_tree.tag_configure("odd", background=COLORS["soft"])

        bottom = ttk.Frame(body, style="Form.TFrame")
        bottom.pack(fill="x", pady=(8, 0))
        self.remaining_label = tk.Label(
            bottom,
            text="",
            bg=COLORS["workspace"],
            font=ui_font(11, "bold"),
            anchor="w",
        )
        self.remaining_label.pack(side="left")
        ttk.Button(
            bottom,
            text="Remove Selected",
            style="SmallDanger.TButton",
            command=self._remove_selected,
            cursor="hand2",
        ).pack(side="right")
        self.focus_first(self.amount_entry)
        self._update_remaining()

    # ----------------------------------------------------------------- actions
    def _on_method_changed(self, _event: object = None) -> None:
        code = self._method_map.get(self.method_var.get())
        if code == "cash":
            self.received_entry.configure(state="normal")
        else:
            self.received_entry.configure(state="disabled")
            self.received_var.set("")

    def _update_remaining(self) -> None:
        if self._remaining > 0:
            self.remaining_label.configure(
                text=f"Remaining: {self._money(self._remaining)}", fg=COLORS["error"]
            )
        else:
            self.remaining_label.configure(
                text="Fully paid — ready to complete the sale.", fg=COLORS["success"]
            )

    def _refresh_tree(self) -> None:
        self.payments_tree.delete(*self.payments_tree.get_children())
        for index, payment in enumerate(self._payments):
            if payment.method == "cash":
                received = payment.received_paisa if payment.received_paisa is not None else payment.amount_paisa
                change = received - payment.amount_paisa
            else:
                received = None
                change = 0
            self.payments_tree.insert(
                "",
                "end",
                iid=str(index),
                values=(
                    {"cash": "Cash", "card": "Card", "bank": "Bank Transfer", "credit": "Credit (Udhaar)"}.get(
                        payment.method, payment.method.title()
                    ),
                    self._money(payment.amount_paisa),
                    payment.reference or "—",
                    self._money(received) if received is not None else "—",
                    self._money(change),
                ),
                tags=("odd",) if index % 2 else (),
            )
        self._update_remaining()

    def _add_payment(self) -> None:
        try:
            method_label = self.method_var.get()
            code = self._method_map.get(method_label)
            if code is None:
                raise ForgeError("Select a valid payment method.")
            amount = parse_money(self.amount_var.get(), "payment amount")
            if amount <= 0:
                raise ForgeError("Payment amount must be greater than zero.")
            if amount > self._remaining:
                raise ForgeError(
                    f"Amount cannot be more than the remaining balance of {self._money(self._remaining)}."
                )
            received: int | None = None
            if code == "cash":
                received_text = self.received_var.get().strip()
                if received_text:
                    received = parse_money(received_text, "cash received")
                    if received < amount:
                        raise ForgeError("Cash received cannot be less than the payment amount.")
        except ForgeError as exc:
            self.set_error(str(exc))
            return

        self._payments.append(
            PaymentInput(
                method=code,
                amount_paisa=amount,
                reference=self.reference_var.get().strip(),
                received_paisa=received,
            )
        )
        self._remaining -= amount
        self._refresh_tree()
        self.reference_var.set("")
        self.received_var.set("")
        self.amount_var.set(format_amount(self._remaining) if self._remaining > 0 else "")
        self.set_error("")

    def _remove_selected(self) -> None:
        selection = self.payments_tree.selection()
        if not selection:
            self.set_error("Select a payment to remove.")
            return
        index = int(selection[0])
        if 0 <= index < len(self._payments):
            self._payments.pop(index)
        self._remaining = self._total - sum(payment.amount_paisa for payment in self._payments)
        self.amount_var.set(format_amount(self._remaining) if self._remaining > 0 else "")
        self._refresh_tree()
        self.set_error("")

    def on_save(self) -> object:
        if self._remaining != 0:
            raise ForgeError(
                f"Remaining balance of {self._money(self._remaining)} must be paid before completing the sale."
            )
        if self._total > 0 and not self._payments:
            raise ForgeError("Add at least one payment before completing the sale.")
        return self._services.orders.checkout(self._user, self.order.id, list(self._payments))


# ------------------------------------------------------------------- POS page
class POSPage(BasePage):
    def build(self, edit_order_id: int | None = None, **_: object) -> None:
        self.order: Order | None = None
        self.order_type = "takeaway"
        self.table_id: int | None = None
        self.tables: list[TableInfo] = []
        self.customers: list[Customer] = []
        self.customer_id: int | None = None
        self._customer_by_label: dict[str, Customer] = {}
        self._table_by_name: dict[str, TableInfo] = {}
        self._all_products: list[Product] = []
        self._category_map: dict[str, int] = {}
        self.cart: list[_CartLine] = []
        self._quote: dict[str, int] | None = None
        self._calc_error: str | None = None
        self._parsed_discount = 0
        self._parsed_delivery = 0
        self._loading = False
        self._search_placeholder = True
        settings = self.services.settings.get_all()
        self._tax_enabled = settings.get("tax_enabled") == "1"

        # ---- variables -----------------------------------------------------
        self.search_var = tk.StringVar(value=SEARCH_PLACEHOLDER)
        self.category_var = tk.StringVar(value=ALL_CATEGORIES)
        self.ref_var = tk.StringVar(value="New Order")
        self.type_chip_var = tk.StringVar(value="Takeaway")
        self.table_var = tk.StringVar()
        self.customer_var = tk.StringVar(value="Walk-in Customer")
        self.name_var = tk.StringVar()
        self.phone_var = tk.StringVar()
        self.address_var = tk.StringVar()
        self.delivery_charge_var = tk.StringVar()
        self.discount_var = tk.StringVar()
        self.subtotal_var = tk.StringVar(value=self.money(0))
        self.discount_total_var = tk.StringVar(value=self.money(0))
        self.delivery_total_var = tk.StringVar(value=self.money(0))
        self.tax_total_var = tk.StringVar(value=self.money(0))
        self.total_var = tk.StringVar(value=self.money(0))
        self.catalog_status_var = tk.StringVar(value="")
        self.cart_status_var = tk.StringVar(value="")

        # ---- layout --------------------------------------------------------
        outer = ttk.Frame(self, style="App.TFrame")
        outer.pack(fill="both", expand=True, padx=10, pady=10)
        outer.rowconfigure(0, weight=1)
        outer.columnconfigure(0, minsize=152)
        outer.columnconfigure(1, weight=1)
        outer.columnconfigure(2, minsize=366)

        self._build_rail(outer)
        self._build_catalog(outer)
        self._build_cart(outer)

        # ---- initial data --------------------------------------------------
        self._load_customers()
        self._refresh_catalog()
        self._reset_new_order(reload_catalog=False)
        if edit_order_id is not None:
            self.after_idle(lambda: self._load_order(edit_order_id))

    # ------------------------------------------------------------------- rail
    def _build_rail(self, outer: ttk.Frame) -> None:
        rail = tk.Frame(
            outer, bg=COLORS["workspace"], highlightbackground=COLORS["border_soft"], highlightthickness=1
        )
        rail.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        inner = tk.Frame(rail, bg=COLORS["workspace"], padx=8, pady=10)
        inner.pack(fill="both", expand=True)
        tk.Label(
            inner, text="ORDER TYPE", bg=COLORS["workspace"], fg=COLORS["muted"], font=ui_font(8, "bold")
        ).pack(anchor="w", pady=(0, 6))
        self._type_buttons: dict[str, tk.Button] = {}
        for key, label in ORDER_TYPE_BUTTONS:
            button = tk.Button(
                inner,
                text=label,
                font=ui_font(10, "bold"),
                relief="flat",
                bd=0,
                pady=12,
                cursor="hand2",
                command=lambda kind=key: self._on_type_clicked(kind),
            )
            button.pack(fill="x", pady=(0, 6))
            self._type_buttons[key] = button

        tk.Label(
            inner, text="DINE-IN TABLE", bg=COLORS["workspace"], fg=COLORS["muted"], font=ui_font(8, "bold")
        ).pack(anchor="w", pady=(8, 3))
        self.table_box = ttk.Combobox(
            inner, textvariable=self.table_var, values=(), state="disabled", style="Form.TCombobox", width=13
        )
        self.table_box.pack(fill="x")
        self.table_box.bind("<<ComboboxSelected>>", self._on_table_selected)
        self.table_hint = ttk.Label(
            inner, text="Switch to Dine-in to assign a table.", style="Hint.TLabel", wraplength=124, justify="left"
        )
        self.table_hint.pack(anchor="w", pady=(4, 0))

        tk.Frame(inner, bg=COLORS["border_soft"], height=1).pack(fill="x", pady=(10, 8))
        quick: list[tuple[str, str, str]] = []
        if self.user.has("orders.manage"):
            quick.append(("Open Orders", "orders", "orders.manage"))
        if self.user.has("sales.view"):
            quick.append(("Sales Records", "sales", "sales.view"))
        if self.user.has("purchases.manage"):
            quick.append(("Add Expense", "expense", "purchases.manage"))
        for label, key, _permission in quick:
            ttk.Button(
                inner,
                text=label,
                style="SmallGhost.TButton",
                command=(
                    (lambda: self._add_expense())
                    if key == "expense"
                    else (lambda target=key: self.shell.open_page(target))
                ),
                cursor="hand2",
            ).pack(fill="x", pady=(0, 5))

        tk.Label(
            inner,
            text="Stock is checked when the order is held and deducted only when payment completes.",
            bg=COLORS["workspace"],
            fg=COLORS["muted"],
            font=ui_font(8),
            wraplength=124,
            justify="left",
        ).pack(side="bottom", anchor="w", pady=(10, 0))

    # ---------------------------------------------------------------- catalog
    def _build_catalog(self, outer: ttk.Frame) -> None:
        center = self.card(outer, padding=(10, 8))
        center.grid(row=0, column=1, sticky="nsew")
        center.rowconfigure(1, weight=1)
        center.columnconfigure(0, weight=1)

        top = ttk.Frame(center, style="Card.TFrame")
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(0, weight=1)
        self.search_entry = ttk.Entry(top, textvariable=self.search_var, style="Form.TEntry")
        self.search_entry.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.search_entry.bind("<FocusIn>", self._on_search_focus_in)
        self.search_entry.bind("<FocusOut>", self._on_search_focus_out)
        self.category_box = ttk.Combobox(
            top, textvariable=self.category_var, values=(ALL_CATEGORIES,), state="readonly",
            style="Form.TCombobox", width=16,
        )
        self.category_box.grid(row=0, column=1, sticky="e")
        self.category_box.bind("<<ComboboxSelected>>", lambda _event: self._render_products())
        self.search_var.trace_add("write", self._on_search_changed)

        canvas_wrap = ttk.Frame(center, style="Card.TFrame")
        canvas_wrap.grid(row=1, column=0, sticky="nsew", pady=(8, 4))
        canvas_wrap.rowconfigure(0, weight=1)
        canvas_wrap.columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(canvas_wrap, bg=COLORS["workspace"], highlightthickness=0, bd=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(canvas_wrap, orient="vertical", command=self.canvas.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=scroll.set)
        self.grid_frame = tk.Frame(self.canvas, bg=COLORS["workspace"])
        self._grid_window = self.canvas.create_window((0, 0), window=self.grid_frame, anchor="nw")
        for column in range(3):
            self.grid_frame.columnconfigure(column, weight=1, uniform="prod")
        self.grid_frame.bind("<Configure>", lambda _event: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda event: self.canvas.itemconfigure(self._grid_window, width=event.width))
        self.bind_all("<MouseWheel>", self._on_mousewheel, add="+")

        ttk.Label(center, textvariable=self.catalog_status_var, style="Hint.TLabel").grid(
            row=2, column=0, sticky="w"
        )

    # ------------------------------------------------------------------- cart
    def _build_cart(self, outer: ttk.Frame) -> None:
        right = self.card(outer, padding=(11, 9))
        right.grid(row=0, column=2, sticky="nsew", padx=(8, 0))
        right.columnconfigure(0, weight=1)

        header = ttk.Frame(right, style="Card.TFrame")
        header.pack(fill="x")
        tk.Label(
            header, textvariable=self.ref_var, bg=COLORS["workspace"], fg=COLORS["text"], font=ui_font(13, "bold")
        ).pack(side="left")
        self._type_chip = tk.Label(
            header,
            textvariable=self.type_chip_var,
            bg=COLORS["sidebar_selected"],
            fg=COLORS["sidebar_selected_text"],
            font=ui_font(8, "bold"),
            padx=8,
            pady=2,
        )
        self._type_chip.pack(side="right")

        tk.Label(
            right, text="CUSTOMER", bg=COLORS["workspace"], fg=COLORS["muted"], font=ui_font(8, "bold")
        ).pack(anchor="w", pady=(7, 2))
        cust_row = ttk.Frame(right, style="Card.TFrame")
        cust_row.pack(fill="x")
        self._cust_row = cust_row
        self.customer_box = ttk.Combobox(
            cust_row, textvariable=self.customer_var, state="readonly", style="Form.TCombobox"
        )
        self.customer_box.pack(side="left", fill="x", expand=True)
        self.customer_box.bind("<<ComboboxSelected>>", self._on_customer_selected)
        ttk.Button(
            cust_row, text="New Customer", style="SmallGhost.TButton", command=self._new_customer, cursor="hand2"
        ).pack(side="right", padx=(6, 0))

        # ---- delivery details (packed only for delivery orders) -------------
        self.delivery_frame = ttk.Frame(right, style="Card.TFrame")
        self.delivery_frame.columnconfigure(0, weight=3, uniform="del")
        self.delivery_frame.columnconfigure(1, weight=2, uniform="del")
        self._delivery_field(self.delivery_frame, 0, 0, "CUSTOMER NAME", self.name_var)
        self._delivery_field(self.delivery_frame, 0, 1, "PHONE", self.phone_var)
        self._delivery_field(self.delivery_frame, 1, 0, "DELIVERY ADDRESS", self.address_var)
        charge_entry = self._delivery_field(self.delivery_frame, 1, 1, "CHARGE (Rs.)", self.delivery_charge_var)
        charge_entry.bind("<FocusOut>", lambda _event: self._recalc())
        charge_entry.bind("<Return>", lambda _event: self._recalc())

        # ---- cart lines -----------------------------------------------------
        wrap, self.cart_tree = self.make_tree(
            right,
            ("item", "qty", "rate", "total"),
            {"item": "Item", "qty": "Qty", "rate": "Rate", "total": "Total"},
            {"item": 150, "qty": 38, "rate": 68, "total": 78},
            anchors={"qty": "center", "rate": "e", "total": "e"},
            stretch={"item": True},
            height=5,
        )
        self._cart_wrap = wrap
        wrap.pack(fill="both", expand=True, pady=(8, 4))

        qty_row = ttk.Frame(right, style="Card.TFrame")
        qty_row.pack(fill="x", pady=(0, 6))
        ttk.Button(
            qty_row, text="− Qty", style="SmallGhost.TButton", command=lambda: self._change_qty(-1), cursor="hand2"
        ).pack(side="left")
        ttk.Button(
            qty_row, text="+ Qty", style="SmallGhost.TButton", command=lambda: self._change_qty(1), cursor="hand2"
        ).pack(side="left", padx=(4, 0))
        ttk.Button(
            qty_row, text="Remove", style="SmallGhost.TButton", command=self._remove_selected, cursor="hand2"
        ).pack(side="left", padx=(4, 0))
        ttk.Button(
            qty_row, text="Clear", style="SmallDanger.TButton", command=self._clear_cart, cursor="hand2"
        ).pack(side="right")

        disc_row = ttk.Frame(right, style="Card.TFrame")
        disc_row.pack(fill="x", pady=(0, 4))
        ttk.Label(disc_row, text="Discount (Rs.)", style="CardText.TLabel").pack(side="left")
        discount_entry = ttk.Entry(
            disc_row, textvariable=self.discount_var, style="Form.TEntry", width=10, justify="right"
        )
        discount_entry.pack(side="right")
        discount_entry.bind("<FocusOut>", lambda _event: self._recalc())
        discount_entry.bind("<Return>", lambda _event: self._recalc())

        # ---- totals ---------------------------------------------------------
        totals = ttk.Frame(right, style="Card.TFrame")
        totals.pack(fill="x", pady=(2, 0))
        totals.columnconfigure(1, weight=1)
        self._total_widgets: dict[str, tuple[ttk.Label, tk.Label]] = {}
        self._add_total_row(totals, "subtotal", "Subtotal", 0, self.subtotal_var)
        self._add_total_row(totals, "discount", "Discount", 1, self.discount_total_var)
        self._add_total_row(totals, "delivery", "Delivery charge", 2, self.delivery_total_var)
        self._add_total_row(totals, "tax", "Tax", 3, self.tax_total_var)
        self._add_total_row(totals, "total", "TOTAL", 4, self.total_var, strong=True)

        # ---- actions --------------------------------------------------------
        actions = ttk.Frame(right, style="Card.TFrame")
        actions.pack(fill="x", pady=(8, 0))
        self.hold_button = ttk.Button(
            actions, text="Hold Order", style="Ghost.TButton", command=self._on_hold, cursor="hand2"
        )
        self.hold_button.pack(side="left")
        ttk.Button(
            actions, text="CHECKOUT", style="Primary.TButton", command=self._on_checkout, cursor="hand2"
        ).pack(side="right")

        self.cart_status_label = tk.Label(
            right,
            textvariable=self.cart_status_var,
            bg=COLORS["workspace"],
            fg=COLORS["muted"],
            font=ui_font(9),
            anchor="w",
            justify="left",
            wraplength=332,
        )
        self.cart_status_label.pack(fill="x", pady=(6, 0))

    def _delivery_field(
        self, parent: ttk.Frame, row: int, column: int, label: str, variable: tk.StringVar
    ) -> ttk.Entry:
        frame = ttk.Frame(parent, style="Card.TFrame")
        frame.grid(
            row=row, column=column, sticky="ew", padx=(0 if column == 0 else 6, 0), pady=(4 if row else 6, 0)
        )
        tk.Label(
            frame, text=label, bg=COLORS["workspace"], fg=COLORS["muted"], font=ui_font(8, "bold")
        ).pack(anchor="w", pady=(0, 2))
        entry = ttk.Entry(frame, textvariable=variable, style="Form.TEntry")
        entry.pack(fill="x")
        return entry

    def _add_total_row(
        self, parent: ttk.Frame, key: str, label: str, row: int, variable: tk.StringVar, *, strong: bool = False
    ) -> None:
        label_widget = ttk.Label(parent, text=label, style="Field.TLabel" if strong else "FieldInline.TLabel")
        label_widget.grid(row=row, column=0, sticky="w", pady=(2 if strong else 0, 0))
        value_widget = tk.Label(
            parent,
            textvariable=variable,
            bg=COLORS["workspace"],
            fg=COLORS["text"],
            font=ui_font(13 if strong else 10, "bold" if strong else "normal"),
            anchor="e",
        )
        value_widget.grid(row=row, column=1, sticky="e", pady=(2 if strong else 0, 0))
        self._total_widgets[key] = (label_widget, value_widget)

    def _add_expense(self) -> None:
        created = ExpenseDialog.show(self, services=self.services, user=self.user)
        if created is not None:
            self._set_cart_status(
                f"Expense recorded — {self.money(created.amount_paisa)} ({created.category}).",
                ok=True,
            )

    # ------------------------------------------------------------- catalog ops
    def _on_search_focus_in(self, _event: object = None) -> None:
        if self._search_placeholder:
            self._search_placeholder = False
            self.search_var.set("")

    def _on_search_focus_out(self, _event: object = None) -> None:
        if not self.search_var.get().strip():
            self._search_placeholder = True
            self.search_var.set(SEARCH_PLACEHOLDER)

    def _on_search_changed(self, *_args: object) -> None:
        if self._search_placeholder:
            return
        self._render_products()

    def _on_mousewheel(self, event: tk.Event) -> None:
        if not self.canvas.winfo_exists():
            return
        try:
            widget = self.winfo_containing(event.x_root, event.y_root)
        except (KeyError, tk.TclError):
            widget = None
        inside = False
        current = widget
        while current is not None:
            if current is self.canvas:
                inside = True
                break
            current = getattr(current, "master", None)
        if not inside:
            return
        steps = int(-event.delta / 120) if event.delta else 0
        if steps:
            self.canvas.yview_scroll(steps, "units")

    def destroy(self) -> None:
        try:
            self.unbind_all("<MouseWheel>")
        except tk.TclError:
            pass
        super().destroy()

    def _refresh_catalog(self) -> None:
        try:
            categories = self.services.catalog.list_categories()
            self._all_products = self.services.catalog.list_products()
        except ForgeError as exc:
            self._set_cart_status(str(exc), error=True)
            return
        self._category_map = {category.name: category.id for category in categories}
        values = (ALL_CATEGORIES, *self._category_map)
        self.category_box.configure(values=values)
        if self.category_var.get() not in values:
            self.category_var.set(ALL_CATEGORIES)
        self._render_products()

    def _filtered_products(self) -> list[Product]:
        needle = ""
        if not self._search_placeholder:
            needle = self.search_var.get().strip().lower()
        category_id = self._category_map.get(self.category_var.get())
        products: list[Product] = []
        for product in self._all_products:
            if category_id is not None and product.category_id != category_id:
                continue
            if needle and needle not in product.name.lower() and needle not in product.sku.lower() and needle not in product.description.lower():
                continue
            products.append(product)
        return products

    def _render_products(self) -> None:
        if not hasattr(self, "grid_frame"):
            return
        for child in self.grid_frame.winfo_children():
            child.destroy()
        products = self._filtered_products()
        for index, product in enumerate(products):
            row, column = divmod(index, 3)
            out_of_stock = product.stock_quantity <= 0
            stock_text = "Out of stock" if out_of_stock else f"Stock {product.stock_quantity}"
            text = f"{product.name}\n{self.money(product.price_paisa)}  ·  {stock_text}"
            button = tk.Button(
                self.grid_frame,
                text=text,
                font=ui_font(9),
                anchor="w",
                justify="left",
                padx=8,
                pady=7,
                wraplength=180,
                relief="solid",
                bd=1,
                cursor="arrow" if out_of_stock else "hand2",
                state="disabled" if out_of_stock else "normal",
                bg=COLORS["disabled_bg"] if out_of_stock else COLORS["soft"],
                fg=COLORS["muted"] if out_of_stock else COLORS["text"],
                disabledforeground=COLORS["muted"],
                activebackground=COLORS["sidebar_selected"],
                activeforeground=COLORS["sidebar_selected_text"],
                command=lambda pid=product.id: self._add_product(pid),
            )
            button.grid(row=row, column=column, sticky="nsew", padx=3, pady=3)
        self.grid_frame.update_idletasks()
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self.canvas.yview_moveto(0)
        if not products:
            self.catalog_status_var.set("No products match the search.")
        else:
            self.catalog_status_var.set(f"{len(products)} product(s) shown — click a product to add it to the order.")

    # ----------------------------------------------------------- customer ops
    @staticmethod
    def _customer_label(customer: Customer) -> str:
        if customer.is_default:
            return customer.name
        return f"{customer.name} — {customer.phone}" if customer.phone else customer.name

    def _load_customers(self, select_id: int | None = None) -> Customer | None:
        try:
            self.customers = self.services.customers.list_customers()
        except ForgeError as exc:
            self.customers = []
            self._set_cart_status(str(exc), error=True)
        labels = [self._customer_label(customer) for customer in self.customers]
        self._customer_by_label = {label: customer for customer, label in zip(self.customers, labels)}
        self.customer_box.configure(values=tuple(labels))
        selected: Customer | None = None
        if select_id is not None:
            selected = next((c for c in self.customers if c.id == select_id), None)
        if selected is None:
            selected = next((c for c in self.customers if c.is_default), self.customers[0] if self.customers else None)
        if selected is not None:
            self.customer_var.set(self._customer_label(selected))
            self.customer_id = None if selected.is_default else selected.id
            return selected
        self.customer_var.set("Walk-in Customer")
        self.customer_id = None
        return None

    def _clear_delivery_fields(self) -> None:
        self.name_var.set("")
        self.phone_var.set("")
        self.address_var.set("")
        self.delivery_charge_var.set("")

    def _select_walk_in(self) -> None:
        default = next((c for c in self.customers if c.is_default), None)
        self.customer_id = None
        self.customer_var.set(self._customer_label(default) if default is not None else "Walk-in Customer")
        self._clear_delivery_fields()

    def _apply_customer_fields(self, customer: Customer | None) -> None:
        if customer is None or customer.is_default:
            self._select_walk_in()
            return
        self.customer_id = customer.id
        self.name_var.set(customer.name)
        self.phone_var.set(customer.phone)
        self.address_var.set(customer.address)

    def _on_customer_selected(self, _event: object = None) -> None:
        customer = self._customer_by_label.get(self.customer_var.get())
        if customer is None:
            return
        self._apply_customer_fields(customer)

    def _new_customer(self) -> None:
        created = QuickCustomerDialog.show(self, services=self.services, user=self.user)
        if created is None:
            return
        customer = self._load_customers(select_id=getattr(created, "id", None))
        if customer is not None:
            self._apply_customer_fields(customer)
            self._set_cart_status(f"Customer {customer.name} added and selected.", ok=True)

    # --------------------------------------------------------------- type ops
    def _on_type_clicked(self, kind: str) -> None:
        if kind == self.order_type:
            return
        self._set_order_type(kind)

    def _set_order_type(self, kind: str) -> None:
        if kind not in ORDER_TYPE_LABELS:
            return
        self.order_type = kind
        for key, button in self._type_buttons.items():
            selected = key == kind
            button.configure(
                bg=COLORS["primary"] if selected else COLORS["soft"],
                fg="white" if selected else COLORS["text"],
                activebackground=COLORS["primary_hover"] if selected else COLORS["sidebar_selected"],
                activeforeground="white" if selected else COLORS["sidebar_selected_text"],
            )
        self.type_chip_var.set(ORDER_TYPE_LABELS[kind])

        # Switching types always clears the table and delivery fields.
        self.table_id = None
        self.table_var.set("")
        self._clear_delivery_fields()
        if kind == "dine_in":
            self.table_box.configure(state="readonly")
            self.table_hint.configure(text="Choose a table. Occupied tables open their running order.")
            self._load_tables()
        else:
            self.table_box.configure(state="disabled")
            self.table_hint.configure(text="Switch to Dine-in to assign a table.")

        if kind == "delivery":
            customer = next((c for c in self.customers if c.id == self.customer_id), None)
            if customer is not None and not customer.is_default:
                self.name_var.set(customer.name)
                self.phone_var.set(customer.phone)
                self.address_var.set(customer.address)
            if not self.delivery_frame.winfo_manager():
                self.delivery_frame.pack(fill="x", pady=(2, 0), before=self._cart_wrap)
        else:
            if self.delivery_frame.winfo_manager():
                self.delivery_frame.pack_forget()

        for key, visible in (("delivery", kind == "delivery"), ("tax", self._tax_enabled)):
            label_widget, value_widget = self._total_widgets[key]
            if visible:
                label_widget.grid()
                value_widget.grid()
            else:
                label_widget.grid_remove()
                value_widget.grid_remove()
        self._recalc()

    # -------------------------------------------------------------- table ops
    def _load_tables(self) -> None:
        try:
            self.tables = self.services.orders.list_tables()
        except ForgeError as exc:
            self.tables = []
            self._set_cart_status(str(exc), error=True)
        self._table_by_name = {table.name: table for table in self.tables}
        self.table_box.configure(values=tuple(self._table_by_name))
        if self.table_id is not None:
            match = next((table for table in self.tables if table.id == self.table_id), None)
            self.table_var.set(match.name if match is not None else "")
            if match is None:
                self.table_id = None
        else:
            self.table_var.set("")

    def _on_table_selected(self, _event: object = None) -> None:
        if self._loading:
            return
        table = self._table_by_name.get(self.table_var.get())
        if table is None:
            self.table_id = None
            return
        if table.is_occupied:
            if table.open_order_id is not None and messagebox.askyesno(
                "Open Existing Order",
                f"Table {table.name} already has an open order ({table.open_order_no}).\n\n"
                f"Open {table.open_order_no} instead?",
                parent=self,
            ):
                self._load_order(table.open_order_id)
            else:
                self.table_var.set("")
                self.table_id = None
            return
        self.table_id = table.id
        self._set_cart_status(f"Table {table.name} selected for this dine-in order.")

    # --------------------------------------------------------------- cart ops
    def _recalc(self) -> None:
        subtotal = sum(line.unit_price_paisa * line.quantity for line in self.cart)
        discount = 0
        delivery = 0
        error: str | None = None
        try:
            discount = parse_optional_money(self.discount_var.get(), "discount")
            if discount < 0:
                raise ForgeError("Discount must be zero or more.")
        except ForgeError as exc:
            error = str(exc)
            discount = 0
        if self.order_type == "delivery":
            try:
                delivery = parse_optional_money(self.delivery_charge_var.get(), "delivery charge")
                if delivery < 0:
                    raise ForgeError("Delivery charge must be zero or more.")
            except ForgeError as exc:
                error = error or str(exc)
                delivery = 0
        self._parsed_discount = discount
        self._parsed_delivery = delivery if self.order_type == "delivery" else 0

        quote: dict[str, int] | None = None
        if error is None:
            try:
                quote = self.services.orders.quote_totals(
                    subtotal_paisa=subtotal,
                    discount_paisa=discount,
                    delivery_charge_paisa=self._parsed_delivery,
                )
            except ForgeError as exc:
                error = str(exc)
        self._quote = quote

        self.subtotal_var.set(self.money(subtotal))
        self.discount_total_var.set(f"- {self.money(discount)}" if discount > 0 else self.money(0))
        self.delivery_total_var.set(self.money(self._parsed_delivery))
        if quote is not None:
            self.tax_total_var.set(self.money(quote["tax_paisa"]))
            self.total_var.set(self.money(quote["total_paisa"]))
        else:
            self.tax_total_var.set("—")
            self.total_var.set("—")

        if error is not None:
            self._calc_error = error
            self._set_cart_status(error, error=True)
        else:
            if self._calc_error is not None:
                self._calc_error = None
                self._set_cart_status("")

    def _set_cart_status(self, message: str, *, error: bool = False, ok: bool = False) -> None:
        self.cart_status_var.set(message)
        if hasattr(self, "cart_status_label"):
            color = COLORS["error"] if error else COLORS["success"] if ok else COLORS["muted"]
            self.cart_status_label.configure(fg=color)

    def _render_cart(self, select_index: int | None = None) -> None:
        self._loading = True
        try:
            self.cart_tree.delete(*self.cart_tree.get_children())
            for index, line in enumerate(self.cart):
                label = line.name + (f" ({line.notes})" if line.notes else "")
                self.cart_tree.insert(
                    "",
                    "end",
                    iid=f"line-{index}",
                    values=(
                        label,
                        line.quantity,
                        self.money(line.unit_price_paisa),
                        self.money(line.unit_price_paisa * line.quantity),
                    ),
                    tags=("odd",) if index % 2 else (),
                )
            if select_index is not None and 0 <= select_index < len(self.cart):
                iid = f"line-{select_index}"
                self.cart_tree.selection_set(iid)
                self.cart_tree.see(iid)
        finally:
            self._loading = False

    def _selected_cart_index(self) -> int | None:
        selection = self.cart_tree.selection()
        if not selection:
            self._set_cart_status("Select an item in the cart first.", error=True)
            return None
        try:
            return int(selection[0].split("-")[1])
        except (ValueError, IndexError):
            return None

    def _add_product(self, product_id: int) -> None:
        product = next((item for item in self._all_products if item.id == product_id), None)
        if product is None:
            return
        if product.stock_quantity <= 0:
            self._set_cart_status(f"{product.name} is out of stock.", error=True)
            return
        in_cart = sum(line.quantity for line in self.cart if line.product_id == product_id)
        if in_cart + 1 > product.stock_quantity:
            self._set_cart_status(
                f"Only {product.stock_quantity} in stock for {product.name}.", error=True
            )
            return
        existing = next(
            (line for line in self.cart if line.product_id == product_id and line.notes == ""), None
        )
        if existing is not None:
            existing.quantity += 1
        else:
            self.cart.append(
                _CartLine(
                    product_id=product.id,
                    name=product.name,
                    sku=product.sku,
                    unit_price_paisa=product.price_paisa,
                    quantity=1,
                    notes="",
                )
            )
        self._render_cart(select_index=len(self.cart) - 1)
        self._recalc()
        self.catalog_status_var.set(f"Added {product.name} — {self.money(product.price_paisa)}")
        if self._quote is not None:
            self._set_cart_status("")

    def _change_qty(self, delta: int) -> None:
        index = self._selected_cart_index()
        if index is None or index >= len(self.cart):
            return
        line = self.cart[index]
        if delta > 0:
            product = next((item for item in self._all_products if item.id == line.product_id), None)
            if product is None:
                self._set_cart_status(
                    f"{line.name} is no longer available on the menu. Remove it from the order.", error=True
                )
                return
            in_cart = sum(item.quantity for item in self.cart if item.product_id == line.product_id)
            if in_cart + 1 > product.stock_quantity:
                self._set_cart_status(
                    f"Only {product.stock_quantity} in stock for {line.name}.", error=True
                )
                return
            line.quantity += 1
            target: int | None = index
        else:
            line.quantity -= 1
            if line.quantity <= 0:
                self.cart.pop(index)
                target = index if index < len(self.cart) else (len(self.cart) - 1 if self.cart else None)
            else:
                target = index
        self._render_cart(select_index=target)
        self._recalc()
        if self._quote is not None:
            self._set_cart_status("")

    def _remove_selected(self) -> None:
        index = self._selected_cart_index()
        if index is None or index >= len(self.cart):
            return
        self.cart.pop(index)
        target = index if index < len(self.cart) else (len(self.cart) - 1 if self.cart else None)
        self._render_cart(select_index=target)
        self._recalc()
        self._set_cart_status(
            "Item removed." if self._quote is not None else (self._calc_error or ""),
            error=self._quote is None,
        )

    def _clear_cart(self) -> None:
        if not self.cart:
            self._set_cart_status("The cart is already empty.")
            return
        self.cart.clear()
        self.discount_var.set("")
        self._render_cart()
        self._recalc()
        self._set_cart_status("Cart cleared.")

    # ------------------------------------------------------------ order state
    def _reset_new_order(self, *, reload_catalog: bool = True) -> None:
        self.order = None
        self.cart = []
        self.discount_var.set("")
        self.ref_var.set("New Order")
        self.hold_button.configure(text="Hold Order")
        self._set_order_type("takeaway")
        self._select_walk_in()
        self._render_cart()
        if reload_catalog:
            self._refresh_catalog()
        self._recalc()
        self._calc_error = None
        self._set_cart_status("")

    def _load_order(self, order_id: int) -> None:
        try:
            order = self.services.orders.get_order(order_id)
        except ForgeError as exc:
            self.show_error(exc)
            return
        if order.status != "open":
            self.show_error(ForgeError("Only open orders can be edited. Completed sales are never changed."))
            return
        self.order = order
        self.cart = [
            _CartLine(
                product_id=item.product_id,
                name=item.product_name,
                sku=item.sku,
                unit_price_paisa=item.unit_price_paisa,
                quantity=item.quantity,
                notes=item.notes,
            )
            for item in order.items
            if item.product_id is not None
        ]
        self._set_order_type(order.order_type)
        if order.order_type == "dine_in" and order.table_id is not None:
            match = next((table for table in self.tables if table.id == order.table_id), None)
            if match is not None:
                self.table_id = match.id
                self.table_var.set(match.name)

        inactive_customer = False
        if order.customer_id is not None:
            customer = next((c for c in self.customers if c.id == order.customer_id), None)
            if customer is not None:
                self.customer_var.set(self._customer_label(customer))
                self.customer_id = None if customer.is_default else customer.id
            else:
                inactive_customer = True
                self._select_walk_in()
        else:
            self._select_walk_in()

        if order.order_type == "delivery":
            self.name_var.set(order.customer_name)
            self.phone_var.set(order.customer_phone)
            self.address_var.set(order.delivery_address)
            self.delivery_charge_var.set(format_amount(order.delivery_charge_paisa) if order.delivery_charge_paisa else "")
        self.discount_var.set(format_amount(order.discount_paisa) if order.discount_paisa else "")
        self.ref_var.set(order.order_no or order.display_ref)
        self.hold_button.configure(text="Update Order")
        self._render_cart()
        self._recalc()
        if inactive_customer:
            self._set_cart_status(
                "The customer on this order is inactive. Select another customer before saving.", error=True
            )
        elif self._quote is not None:
            self._set_cart_status(
                f"Editing order {order.order_no}. Hold to keep it open, or Checkout to take payment."
            )

    def _build_cart_items(self) -> list[CartItemInput]:
        return [CartItemInput(line.product_id, line.quantity, line.notes) for line in self.cart]

    def _save_current(self) -> Order:
        if not self.cart:
            raise ForgeError("Add at least one product to the order.")
        self._recalc()
        if self._quote is None or self._calc_error:
            raise ForgeError(self._calc_error or "Enter a valid order.")
        delivery = self.order_type == "delivery"
        table_id = self.table_id if self.order_type == "dine_in" else None
        try:
            return self.services.orders.save_order(
                self.user,
                order_type=self.order_type,
                items=self._build_cart_items(),
                order_id=self.order.id if self.order is not None else None,
                customer_id=self.customer_id,
                table_id=table_id,
                customer_name=self.name_var.get() if delivery else "",
                customer_phone=self.phone_var.get() if delivery else "",
                delivery_address=self.address_var.get() if delivery else "",
                delivery_charge_paisa=self._parsed_delivery if delivery else 0,
                discount_paisa=self._parsed_discount,
            )
        except sqlite3.Error as exc:
            raise ForgeError(f"Could not save the order: {exc}") from exc

    # ------------------------------------------------------------ order actions
    def _on_hold(self) -> None:
        was_editing = self.order is not None
        try:
            saved = self._save_current()
        except (ForgeError, ValueError) as exc:
            self._set_cart_status(str(exc), error=True)
            return
        self._reset_new_order()
        self.shell.refresh_shift_status()
        self._set_cart_status(
            f"Order {saved.order_no} {'updated' if was_editing else 'held'} — ready for a new order.", ok=True
        )

    def _on_checkout(self) -> None:
        if not self.cart:
            self._set_cart_status("Add at least one product to the order.", error=True)
            return
        try:
            saved = self._save_current()
        except (ForgeError, ValueError) as exc:
            self._set_cart_status(str(exc), error=True)
            return

        if saved.total_paisa == 0:
            try:
                paid = self.services.orders.checkout(self.user, saved.id, [])
            except (ForgeError, sqlite3.Error) as exc:
                self._set_cart_status(str(exc), error=True)
                return
        else:
            paid = PaymentDialog.show(self, services=self.services, user=self.user, order=saved)
            if paid is None:
                # Cancelled payment: keep the saved order open in edit mode.
                try:
                    self._load_order(saved.id)
                except ForgeError:
                    self._reset_new_order()
                self._set_cart_status(
                    f"Payment cancelled. Order {saved.order_no} is still open — update it or check out when ready."
                )
                self.shell.refresh_shift_status()
                return
        if not isinstance(paid, Order):  # pragma: no cover - defensive guard
            return
        self._reset_new_order()
        self.shell.refresh_shift_status()
        self._show_sale_complete(paid)

    def _show_sale_complete(self, paid: Order) -> None:
        change = sum(payment.change_paisa for payment in paid.payments if payment.method == "cash")
        lines = [
            f"Invoice {paid.invoice_no or paid.display_ref} — {paid.order_type_label}",
            f"Customer: {paid.customer_display}",
            f"Total: {self.money(paid.total_paisa)}",
            f"Payment: {paid.payment_summary}",
        ]
        if change:
            lines.append(f"Change given: {self.money(change)}")
        if paid.due_paisa:
            lines.append(f"Credit added to customer account: {self.money(paid.due_paisa)}")
        result = ReceiptDialog.show(
            self,
            order=paid,
            services=self.services,
            user=self.user,
            summary_lines=lines,
            is_reprint=False,
        )
        if result == "settings":
            self.shell.open_page("settings")
            return
        if result is not None:
            self._set_cart_status(outcome_summary(result), ok=not result.has_failures)

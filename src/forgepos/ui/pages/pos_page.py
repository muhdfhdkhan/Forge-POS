"""POS page: takeaway, delivery and dine-in order entry, cart and payment."""

from __future__ import annotations

import re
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
from forgepos.ui.widgets import (
    ExpenseDialog,
    KitchenSlipDialog,
    ModalDialog,
    ReceiptDialog,
    kitchen_print_status,
)
from forgepos.ui.widgets.receipt_dialog import outcome_summary

SEARCH_PLACEHOLDER = "Search product name or code..."
ALL_CATEGORIES = "All categories"
ORDER_TYPE_BUTTONS: tuple[tuple[str, str], ...] = (
    ("takeaway", "TAKEAWAY"),
    ("delivery", "DELIVERY"),
    ("dine_in", "DINE-IN"),
)
# (payment method code, label) shown as the three big checkout choices.
CHECKOUT_METHODS: tuple[tuple[str, str], ...] = (
    ("cash", "Cash"),
    ("bank", "Online"),
    ("credit", "Udhaar"),
)
_TABLE_NUMBER_PATTERN = re.compile(r"^(?:table\s*|t\s*-?\s*|#\s*)?0*(\d+)$", re.IGNORECASE)


def customer_label(customer: Customer) -> str:
    if customer.is_default:
        return customer.name
    return f"{customer.name} — {customer.phone}" if customer.phone else customer.name


def table_number_key(text: str) -> str | None:
    """Canonical key for a typed table number ('3', 'T-3', 'Table 03' -> 'T-03')."""
    raw = " ".join(str(text or "").split()).strip()
    if not raw:
        return None
    match = _TABLE_NUMBER_PATTERN.match(raw)
    if match is None:
        return None
    number = int(match.group(1))
    return f"T-{number:02d}" if number < 100 else f"T-{number}"


def find_table_by_number(tables: list[TableInfo] | tuple[TableInfo, ...], text: str) -> TableInfo | None:
    """Match a typed table number or name against the configured tables."""
    raw = " ".join(str(text or "").split()).strip()
    if not raw:
        return None
    lowered = raw.lower()
    for table in tables:
        if table.name.lower() == lowered:
            return table
    key = table_number_key(raw)
    if key is None:
        return None
    for table in tables:
        if table.name.lower() == key.lower():
            return table
    number = int(key.split("-")[1])
    for table in tables:
        table_key = table_number_key(table.name)
        if table_key is not None and int(table_key.split("-")[1]) == number:
            return table
    return None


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


class TablePickerDialog(ModalDialog):
    """Pick a dine-in table by typing its number or clicking a table tile."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        tables: list[TableInfo],
        current_table_id: int | None = None,
    ) -> None:
        self._tables = list(tables)
        self.number_var = tk.StringVar()
        current = next((t for t in self._tables if t.id == current_table_id), None)
        subtitle = (
            "Enter a table number (for example 3 or T-03) or pick a table below. "
            "Occupied tables open their running order."
        )
        if current is not None:
            subtitle += f" Current table: {current.name}."
        super().__init__(
            parent,
            "Dine-in Table",
            width=660,
            save_text="Select Table",
            subtitle=subtitle,
        )

    def build(self, body: ttk.Frame) -> None:
        body.columnconfigure(0, weight=1)
        ttk.Label(body, text="Table number", style="Field.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        entry_row = ttk.Frame(body, style="Form.TFrame")
        entry_row.grid(row=1, column=0, sticky="ew", pady=(3, 10))
        entry_row.columnconfigure(0, weight=1)
        self.number_entry = ttk.Entry(
            entry_row, textvariable=self.number_var, style="Form.TEntry"
        )
        self.number_entry.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.number_entry.bind("<Return>", lambda _event: self.submit())
        ttk.Button(
            entry_row,
            text="Select",
            style="SmallPrimary.TButton",
            command=self.submit,
            cursor="hand2",
        ).grid(row=0, column=1)

        if not self._tables:
            ttk.Label(
                body,
                text="No dining tables are configured. Ask an administrator to add tables.",
                style="CardText.TLabel",
                wraplength=600,
                justify="left",
            ).grid(row=2, column=0, sticky="w", pady=(4, 0))
        else:
            grid = ttk.Frame(body, style="Form.TFrame")
            grid.grid(row=2, column=0, sticky="ew")
            for index, table in enumerate(self._tables):
                row, column = divmod(index, 4)
                occupied = table.is_occupied
                bg = COLORS["occupied_bg"] if occupied else COLORS["available_bg"]
                fg = COLORS["occupied_text"] if occupied else COLORS["success"]
                if occupied:
                    status_text = f"Occupied · {table.open_order_no or 'open'}"
                else:
                    status_text = f"Free · {table.capacity} seats"
                text = f"{table.name}\n{status_text}"
                tile = tk.Button(
                    grid,
                    text=text,
                    font=ui_font(10, "bold"),
                    bg=bg,
                    fg=fg,
                    activebackground=COLORS["sidebar_selected"],
                    activeforeground=COLORS["sidebar_selected_text"],
                    relief="solid",
                    bd=1,
                    padx=8,
                    pady=10,
                    wraplength=132,
                    justify="center",
                    cursor="hand2",
                    command=lambda chosen=table: self._choose(chosen),
                )
                tile.grid(row=row, column=column, sticky="nsew", padx=3, pady=3)
                grid.columnconfigure(column, weight=1, uniform="tables")
        self.focus_first(self.number_entry)

    def _choose(self, table: TableInfo) -> None:
        self.result = table
        self.close()

    def on_save(self) -> object:
        text = self.number_var.get().strip()
        if not text:
            raise ForgeError("Enter a table number or pick a table below.")
        table = find_table_by_number(self._tables, text)
        if table is None:
            raise ForgeError(f"Table '{text}' was not found. Pick one of the tables below.")
        return table


def format_order_time(value: str | None) -> str:
    """Short time label for open order lists (``10:45 PM`` or the raw value)."""
    text = str(value or "").strip()
    if not text:
        return "—"
    from datetime import datetime

    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text, pattern).strftime("%I:%M %p").lstrip("0")
        except ValueError:
            continue
    return text


class DineInOrdersDialog(ModalDialog):
    """Popup listing only the currently open dine-in orders.

    Staff can pick a running table order here to load it back into the POS for
    editing or checkout. Takeaway, delivery and completed sales are never
    listed in this popup.
    """

    def __init__(
        self,
        parent: tk.Misc,
        *,
        orders: list[Order],
        symbol: str = "Rs.",
        current_order_id: int | None = None,
    ) -> None:
        self._orders = list(orders)
        self._symbol = symbol
        self._current_order_id = current_order_id
        self._by_iid: dict[str, Order] = {str(order.id): order for order in self._orders}
        count = len(self._orders)
        subtitle = (
            f"{count} open dine-in order{'s' if count != 1 else ''}. "
            "Only open dine-in orders are shown — select one to open it in the POS."
        )
        if count == 0:
            subtitle = "No open dine-in orders right now."
        super().__init__(
            parent,
            "Dine-in Orders",
            width=760,
            save_text="Open Order",
            cancel_text="Close",
            subtitle=subtitle,
            show_save=bool(self._orders),
        )

    def build(self, body: ttk.Frame) -> None:
        body.columnconfigure(0, weight=1)
        if not self._orders:
            empty = ttk.Frame(body, style="SoftCard.TFrame", padding=(14, 16))
            empty.grid(row=0, column=0, sticky="ew", pady=(4, 2))
            tk.Label(
                empty,
                text="No open dine-in orders",
                bg=COLORS["soft"],
                fg=COLORS["text"],
                font=ui_font(12, "bold"),
                anchor="w",
            ).pack(fill="x")
            tk.Label(
                empty,
                text=(
                    "Start a DINE-IN order from the POS rail, assign a table and save it. "
                    "Running dine-in orders will appear here until they are checked out."
                ),
                bg=COLORS["soft"],
                fg=COLORS["muted"],
                font=ui_font(10),
                anchor="w",
                justify="left",
                wraplength=680,
            ).pack(fill="x", pady=(4, 0))
            return

        wrap = ttk.Frame(body, style="White.TFrame")
        wrap.grid(row=0, column=0, sticky="nsew", pady=(2, 4))
        wrap.columnconfigure(0, weight=1)
        wrap.rowconfigure(0, weight=1)
        columns = ("order", "table", "items", "customer", "total", "time")
        headings = {
            "order": "Order",
            "table": "Table",
            "items": "Items",
            "customer": "Customer",
            "total": "Total",
            "time": "Saved",
        }
        widths = {"order": 120, "table": 85, "items": 65, "customer": 190, "total": 105, "time": 90}
        self.tree = ttk.Treeview(
            wrap, columns=columns, show="headings", height=9, selectmode="browse"
        )
        for name in columns:
            self.tree.heading(name, text=headings[name], anchor="w")
            self.tree.column(
                name,
                width=widths[name],
                minwidth=widths[name] // 2,
                anchor="e" if name == "total" else "w",
                stretch=name == "customer",
            )
        scroll = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.tag_configure("odd", background="#F7F9FB")
        selected_iid = ""
        for index, order in enumerate(self._orders):
            iid = str(order.id)
            self.tree.insert(
                "",
                "end",
                iid=iid,
                values=(
                    order.order_no or order.display_ref,
                    order.table_name or "—",
                    f"{order.total_quantity} item(s)",
                    order.customer_display,
                    format_money(order.total_paisa, self._symbol),
                    format_order_time(order.created_at),
                ),
                tags=("odd",) if index % 2 else (),
            )
            if self._current_order_id is not None and order.id == self._current_order_id:
                selected_iid = iid
        if selected_iid:
            self.tree.selection_set(selected_iid)
            self.tree.see(selected_iid)
        self.tree.bind("<Double-1>", lambda _event: self.submit())
        self.tree.bind("<Return>", lambda _event: self.submit())
        ttk.Label(
            body,
            text="Double-click an order or press Open Order to load it into the POS.",
            style="Hint.TLabel",
        ).grid(row=1, column=0, sticky="w", pady=(4, 0))
        self.focus_first(self.tree)

    def on_save(self) -> object:
        if not self._orders:
            raise ForgeError("There are no open dine-in orders to open.")
        try:
            selection = self.tree.selection()
        except AttributeError:
            selection = ()
        if not selection:
            raise ForgeError("Select a dine-in order to open.")
        order = self._by_iid.get(selection[0])
        if order is None:
            raise ForgeError("Select a dine-in order to open.")
        return order


class DineInSavedDialog(ModalDialog):
    """Shown after saving a dine-in order: print a kitchen slip or start a new order."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        order: Order,
        updated: bool = False,
        symbol: str = "Rs.",
    ) -> None:
        self._order = order
        self._symbol = symbol
        super().__init__(
            parent,
            "Dine-in Order Saved",
            width=560,
            save_text="Print Kitchen Slip",
            cancel_text="New Order",
            subtitle=(
                "The dine-in order was updated." if updated else "The dine-in order was saved."
            )
            + " Print a kitchen slip for the kitchen, or start a new order.",
        )

    def build(self, body: ttk.Frame) -> None:
        order = self._order
        summary = ttk.Frame(body, style="SoftCard.TFrame", padding=(12, 9))
        summary.pack(fill="x")
        heading = f"Order {order.order_no or order.display_ref}  ·  {order.order_type_label}"
        if order.table_name:
            heading += f"  ·  Table {order.table_name}"
        tk.Label(
            summary,
            text=heading,
            bg=COLORS["soft"],
            fg=COLORS["text"],
            font=ui_font(12, "bold"),
            anchor="w",
        ).pack(fill="x")
        items = list(order.items)
        if items:
            listed = ", ".join(f"{item.quantity} × {item.product_name}" for item in items[:6])
            if len(items) > 6:
                listed += f"  +{len(items) - 6} more"
            tk.Label(
                summary,
                text=listed,
                bg=COLORS["soft"],
                fg=COLORS["muted"],
                font=ui_font(10),
                anchor="w",
                justify="left",
                wraplength=480,
            ).pack(fill="x", pady=(4, 0))
        tk.Label(
            summary,
            text=f"{order.customer_display}  ·  {order.total_quantity} item(s)  ·  {format_money(order.total_paisa, self._symbol)}",
            bg=COLORS["soft"],
            fg=COLORS["text"],
            font=ui_font(10, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(4, 0))
        ttk.Label(
            body,
            text=(
                "Printing opens the kitchen slip preview first. The order stays open until "
                "payment is taken from Open Orders or by checking it out here."
            ),
            style="Hint.TLabel",
            wraplength=480,
            justify="left",
        ).pack(anchor="w", pady=(10, 0))

    def on_save(self) -> object:
        return "print"


class PaymentDialog(ModalDialog):
    """Simple checkout popup: Cash, Online or Udhaar for the full order total."""

    def __init__(self, parent: tk.Misc, *, services, user, order: Order) -> None:
        self._services = services
        self._user = user
        self.order = order
        self._symbol = services.settings.get("currency_symbol") or "Rs."
        self._total = order.total_paisa
        self._customers: list[Customer] = []
        self._customer_by_label: dict[str, Customer] = {}
        self.method_var = tk.StringVar(value="cash")
        self.received_var = tk.StringVar(value=format_amount(self._total))
        self.reference_var = tk.StringVar()
        self.customer_var = tk.StringVar()
        self.customer_note_var = tk.StringVar()
        self._method_buttons: dict[str, tk.Button] = {}
        self._detail_frames: dict[str, ttk.Frame] = {}
        super().__init__(
            parent,
            f"Checkout — {order.order_no or order.display_ref}",
            width=600,
            save_text="Complete Sale",
            cancel_text="Back to Order",
            subtitle="Choose how the customer is paying. The invoice number is assigned when the sale completes.",
        )

    # ---------------------------------------------------------------- helpers
    def _money(self, paisa: int) -> str:
        return format_money(paisa, self._symbol)

    @staticmethod
    def _customer_label(customer: Customer) -> str:
        return customer_label(customer)

    def _order_heading(self) -> str:
        order = self.order
        heading = f"{order.order_no or '—'} · {order.order_type_label}"
        if order.table_name:
            heading += f" · Table {order.table_name}"
        return heading

    # ------------------------------------------------------------------ build
    def build(self, body: ttk.Frame) -> None:
        # ---- summary strip -------------------------------------------------
        summary = ttk.Frame(body, style="SoftCard.TFrame", padding=(12, 9))
        summary.pack(fill="x")
        summary.columnconfigure(0, weight=1)
        left = tk.Frame(summary, bg=COLORS["soft"])
        left.grid(row=0, column=0, sticky="w")
        tk.Label(
            left, text="ORDER", bg=COLORS["soft"], fg=COLORS["muted"], font=ui_font(8, "bold")
        ).pack(anchor="w")
        tk.Label(
            left,
            text=self._order_heading(),
            bg=COLORS["soft"],
            fg=COLORS["text"],
            font=ui_font(12, "bold"),
            anchor="w",
        ).pack(anchor="w")
        right = tk.Frame(summary, bg=COLORS["soft"])
        right.grid(row=0, column=1, sticky="e")
        tk.Label(
            right, text="TOTAL DUE", bg=COLORS["soft"], fg=COLORS["muted"], font=ui_font(8, "bold")
        ).pack(anchor="e")
        tk.Label(
            right,
            text=self._money(self._total),
            bg=COLORS["soft"],
            fg=COLORS["primary"],
            font=ui_font(18, "bold"),
            anchor="e",
        ).pack(anchor="e")

        # ---- method buttons ------------------------------------------------
        methods = ttk.Frame(body, style="Form.TFrame")
        methods.pack(fill="x", pady=(12, 0))
        for index, (code, label) in enumerate(CHECKOUT_METHODS):
            methods.columnconfigure(index, weight=1, uniform="pay-method")
            button = tk.Button(
                methods,
                text=label,
                font=ui_font(12, "bold"),
                relief="solid",
                bd=1,
                pady=13,
                cursor="hand2",
                command=lambda target=code: self._select_method(target),
            )
            button.grid(
                row=0, column=index, sticky="ew", padx=(0 if index == 0 else 8, 0)
            )
            self._method_buttons[code] = button

        # ---- method detail -------------------------------------------------
        detail = ttk.Frame(body, style="Form.TFrame")
        detail.pack(fill="x", pady=(10, 0))

        # Cash: received auto-filled to the total with live change.
        cash_frame = ttk.Frame(detail, style="Form.TFrame")
        cash_frame.columnconfigure(1, weight=1)
        ttk.Label(cash_frame, text="Cash received (Rs.)", style="Field.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 12)
        )
        self.received_entry = ttk.Entry(
            cash_frame, textvariable=self.received_var, style="Form.TEntry", justify="right"
        )
        self.received_entry.grid(row=0, column=1, sticky="ew")
        self.received_entry.bind("<Return>", lambda _event: self.submit())
        self.received_var.trace_add("write", lambda *_args: self._update_cash_state())
        self.change_label = tk.Label(
            cash_frame,
            text="",
            bg=COLORS["workspace"],
            fg=COLORS["muted"],
            font=ui_font(10, "bold"),
            anchor="w",
        )
        self.change_label.grid(row=1, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self._detail_frames["cash"] = cash_frame

        # Online: recorded as a bank transfer with an optional reference.
        online_frame = ttk.Frame(detail, style="Form.TFrame")
        online_frame.columnconfigure(1, weight=1)
        ttk.Label(online_frame, text="Reference (optional)", style="Field.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 12)
        )
        self.reference_entry = ttk.Entry(
            online_frame, textvariable=self.reference_var, style="Form.TEntry"
        )
        self.reference_entry.grid(row=0, column=1, sticky="ew")
        self.reference_entry.bind("<Return>", lambda _event: self.submit())
        ttk.Label(
            online_frame,
            text="Record the bank / online transfer or card reference for the receipt.",
            style="Hint.TLabel",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self._detail_frames["bank"] = online_frame

        # Udhaar: pick an active registered customer (or add a new one).
        udhaar_frame = ttk.Frame(detail, style="Form.TFrame")
        udhaar_frame.columnconfigure(0, weight=1)
        ttk.Label(udhaar_frame, text="Customer (udhaar account)", style="Field.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 3)
        )
        customer_row = ttk.Frame(udhaar_frame, style="Form.TFrame")
        customer_row.grid(row=1, column=0, sticky="ew")
        customer_row.columnconfigure(0, weight=1)
        self.customer_box = ttk.Combobox(
            customer_row,
            textvariable=self.customer_var,
            state="readonly",
            style="Form.TCombobox",
        )
        self.customer_box.grid(row=0, column=0, sticky="ew")
        self.customer_box.bind("<<ComboboxSelected>>", lambda _event: self._update_customer_note())
        ttk.Button(
            customer_row,
            text="New Customer",
            style="SmallGhost.TButton",
            command=self._new_customer,
            cursor="hand2",
        ).grid(row=0, column=1, padx=(6, 0))
        tk.Label(
            udhaar_frame,
            textvariable=self.customer_note_var,
            bg=COLORS["workspace"],
            fg=COLORS["muted"],
            font=ui_font(9),
            anchor="w",
            justify="left",
            wraplength=520,
        ).grid(row=2, column=0, sticky="w", pady=(6, 0))
        self._detail_frames["credit"] = udhaar_frame

        self._load_customers()
        self._select_method("cash")
        self.focus_first(self.received_entry)

    # ----------------------------------------------------------------- actions
    def _select_method(self, code: str) -> None:
        self.method_var.set(code)
        for key, button in self._method_buttons.items():
            selected = key == code
            button.configure(
                bg=COLORS["primary"] if selected else COLORS["soft"],
                fg="white" if selected else COLORS["text"],
                activebackground=COLORS["primary_hover"] if selected else COLORS["sidebar_selected"],
                activeforeground="white" if selected else COLORS["sidebar_selected_text"],
            )
        for key, frame in self._detail_frames.items():
            if key == code:
                frame.pack(fill="x")
            else:
                frame.pack_forget()
        if code == "cash":
            self._update_cash_state()
        self.set_error("")

    def _update_cash_state(self) -> None:
        if not hasattr(self, "change_label") or not self.change_label.winfo_exists():
            return
        text = self.received_var.get().strip()
        if not text:
            self.change_label.configure(
                text="Enter the cash received from the customer.", fg=COLORS["muted"]
            )
            return
        try:
            received = parse_money(text, "cash received")
        except ForgeError as exc:
            self.change_label.configure(text=str(exc), fg=COLORS["error"])
            return
        if received < self._total:
            short = self._total - received
            self.change_label.configure(
                text=f"Short by {self._money(short)}", fg=COLORS["error"]
            )
        else:
            change = received - self._total
            self.change_label.configure(
                text=f"Change to give: {self._money(change)}", fg=COLORS["success"]
            )

    def _load_customers(self, select_id: int | None = None) -> Customer | None:
        try:
            customers = self._services.customers.list_customers()
        except ForgeError as exc:
            customers = []
            self.set_error(str(exc))
        eligible = [c for c in customers if c.is_active and not c.is_default]
        self._customers = eligible
        labels = [self._customer_label(c) for c in eligible]
        self._customer_by_label = dict(zip(labels, eligible))
        if hasattr(self, "customer_box"):
            self.customer_box.configure(values=tuple(labels))
        preferred = select_id if select_id is not None else self.order.customer_id
        selected = next((c for c in eligible if c.id == preferred), None)
        if selected is not None:
            self.customer_var.set(self._customer_label(selected))
        else:
            self.customer_var.set("")
        self._update_customer_note()
        return selected

    def _update_customer_note(self) -> None:
        selected = self._customer_by_label.get(self.customer_var.get())
        if selected is not None:
            self.customer_note_var.set(
                f"Current udhaar balance: {self._money(selected.balance_paisa)}. "
                "The full total will be added to this customer's ledger."
            )
        elif not self._customers:
            self.customer_note_var.set(
                "No registered customers yet — click New Customer to add one for this udhaar sale."
            )
        else:
            self.customer_note_var.set(
                "Choose the customer who will pay on udhaar (credit)."
            )

    def _new_customer(self) -> None:
        created = QuickCustomerDialog.show(self, services=self._services, user=self._user)
        if created is None:
            return
        customer = self._load_customers(select_id=getattr(created, "id", None))
        if customer is not None and hasattr(self, "customer_box"):
            self.customer_var.set(self._customer_label(customer))
            self._update_customer_note()

    # -------------------------------------------------------------------- save
    def on_save(self) -> object:
        method = self.method_var.get()
        payments: list[PaymentInput] = []
        customer_id: int | None = None
        if method == "cash":
            received = parse_money(self.received_var.get(), "cash received")
            if received < self._total:
                raise ForgeError(
                    f"Cash received cannot be less than the total due of {self._money(self._total)}."
                )
            payments.append(
                PaymentInput("cash", self._total, received_paisa=received)
            )
        elif method == "bank":
            payments.append(
                PaymentInput("bank", self._total, reference=self.reference_var.get().strip())
            )
        elif method == "credit":
            customer = self._customer_by_label.get(self.customer_var.get())
            if customer is None:
                raise ForgeError("Choose a customer for the Udhaar sale, or add a new one.")
            customer_id = customer.id
            payments.append(PaymentInput("credit", self._total))
        else:
            raise ForgeError("Choose Cash, Online or Udhaar.")
        return self._services.orders.checkout(
            self._user, self.order.id, payments, customer_id=customer_id
        )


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
        self._all_products: list[Product] = []
        self._category_map: dict[str, int] = {}
        self.cart: list[_CartLine] = []
        self._quote: dict[str, int] | None = None
        self._calc_error: str | None = None
        self._parsed_discount = 0
        self._parsed_delivery = 0
        self._loading = False
        self._search_placeholder = True
        self._fullscreen = True
        settings = self.services.settings.get_all()
        self._tax_enabled = settings.get("tax_enabled") == "1"
        self._symbol = settings.get("currency_symbol") or "Rs."

        # ---- variables -----------------------------------------------------
        self.search_var = tk.StringVar(value=SEARCH_PLACEHOLDER)
        self.category_var = tk.StringVar(value=ALL_CATEGORIES)
        self.ref_var = tk.StringVar(value="New Order")
        self.type_chip_var = tk.StringVar(value="Takeaway")
        self.table_var = tk.StringVar(value="—")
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
        outer.pack(fill="both", expand=True, padx=8, pady=8)
        outer.rowconfigure(0, weight=1)
        outer.columnconfigure(0, minsize=152)
        outer.columnconfigure(1, weight=1)
        outer.columnconfigure(2, minsize=372)

        self._build_rail(outer)
        self._build_catalog(outer)
        self._build_cart(outer)

        # ---- initial data --------------------------------------------------
        self._load_customers()
        self._refresh_catalog()
        self._reset_new_order(reload_catalog=False)
        # POS uses the whole window: hide the shell header and navigation bar.
        self.shell.set_chrome_visible(False)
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
        ).pack(anchor="w", pady=(8, 2))
        self.table_value_label = tk.Label(
            inner,
            textvariable=self.table_var,
            bg=COLORS["workspace"],
            fg=COLORS["text"],
            font=ui_font(13, "bold"),
            anchor="w",
        )
        self.table_value_label.pack(fill="x")
        self.change_table_button = ttk.Button(
            inner,
            text="Change Table",
            style="SmallGhost.TButton",
            command=self._choose_table,
            cursor="hand2",
            state="disabled",
        )
        self.change_table_button.pack(fill="x", pady=(4, 0))
        self.table_hint = ttk.Label(
            inner, text="Switch to Dine-in to assign a table.", style="Hint.TLabel", wraplength=124, justify="left"
        )
        self.table_hint.pack(anchor="w", pady=(4, 0))

        tk.Frame(inner, bg=COLORS["border_soft"], height=1).pack(fill="x", pady=(10, 8))
        quick: list[tuple[str, str, str]] = []
        if self.user.has("orders.manage"):
            quick.append(("Dine-in Orders", "dine_in_orders", "orders.manage"))
            quick.append(("Open Orders", "orders", "orders.manage"))
        if self.user.has("sales.view"):
            quick.append(("Sales Records", "sales", "sales.view"))
        if self.user.has("purchases.manage"):
            quick.append(("Add Expense", "expense", "purchases.manage"))
            quick.append(("Expenses", "expenses", "purchases.manage"))
        for label, key, _permission in quick:
            if key == "expense":
                command = self._add_expense
            elif key == "dine_in_orders":
                command = self._open_dine_in_orders
            else:
                command = lambda target=key: self.shell.open_page(target)
            ttk.Button(
                inner,
                text=label,
                style="SmallGhost.TButton",
                command=command,
                cursor="hand2",
            ).pack(fill="x", pady=(0, 5))

        self.fullscreen_button = ttk.Button(
            inner,
            text="Exit Full Screen",
            style="SmallGhost.TButton",
            command=self._toggle_fullscreen,
            cursor="hand2",
        )
        self.fullscreen_button.pack(fill="x", pady=(2, 5))

        tk.Label(
            inner,
            text="Stock is checked when the order is saved and deducted only when payment completes.",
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
        self.canvas.bind("<Configure>", self._on_canvas_resize)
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
            # Recorded through the dedicated expenses module; shown in Expenses.
            self._set_cart_status(
                f"Expense recorded in Expenses — {self.money(created.amount_paisa)} ({created.category}).",
                ok=True,
            )

    def _open_dine_in_orders(self) -> None:
        """Show the popup that lists only open dine-in orders and load the choice."""
        if self._loading:
            return
        try:
            open_orders = self.services.orders.list_open_orders("dine_in")
        except ForgeError as exc:
            self.show_error(exc)
            return
        chosen = DineInOrdersDialog.show(
            self,
            orders=open_orders,
            symbol=self._symbol,
            current_order_id=self.order.id if self.order is not None else None,
        )
        if not isinstance(chosen, Order):
            return
        if self.order is not None and self.order.id == chosen.id:
            self._set_cart_status(
                f"Dine-in order {chosen.order_no or chosen.display_ref} is already open on this screen.",
                ok=True,
            )
            return
        table_part = f" for Table {chosen.table_name}" if chosen.table_name else ""
        if self.cart and not messagebox.askyesno(
            "Open Dine-in Order",
            f"{chosen.order_no or chosen.display_ref}{table_part} is still open.\n\n"
            "Open it and replace the current cart?",
            parent=self,
        ):
            return
        self._load_order(chosen.id)
        self._set_cart_status(
            f"Opened dine-in order {chosen.order_no or chosen.display_ref}{table_part}.",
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

    def _on_canvas_resize(self, event: tk.Event) -> None:
        try:
            self.canvas.itemconfigure(self._grid_window, width=event.width)
        except tk.TclError:
            return
        wrap = max(120, event.width // 3 - 30)
        for child in self.grid_frame.winfo_children():
            if isinstance(child, tk.Button):
                try:
                    child.configure(wraplength=wrap)
                except tk.TclError:
                    pass

    def _render_products(self) -> None:
        if not hasattr(self, "grid_frame"):
            return
        for child in self.grid_frame.winfo_children():
            child.destroy()
        products = self._filtered_products()
        try:
            canvas_width = self.canvas.winfo_width()
        except tk.TclError:
            canvas_width = 0
        if canvas_width <= 1:
            canvas_width = 900
        wrap = max(120, canvas_width // 3 - 30)
        for index, product in enumerate(products):
            row, column = divmod(index, 3)
            out_of_stock = not product.in_stock
            stock_text = product.stock_label
            text = f"{product.name}\n{self.money(product.price_paisa)}  ·  {stock_text}"
            button = tk.Button(
                self.grid_frame,
                text=text,
                font=ui_font(11, "bold"),
                anchor="w",
                justify="left",
                padx=11,
                pady=16,
                wraplength=wrap,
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
            button.grid(row=row, column=column, sticky="nsew", padx=4, pady=4)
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
        if kind == "dine_in":
            self._choose_table()
            return
        if kind == self.order_type:
            return
        self._set_order_type(kind)

    def _toggle_fullscreen(self) -> None:
        self._fullscreen = not self._fullscreen
        self.shell.set_chrome_visible(not self._fullscreen)
        self.fullscreen_button.configure(
            text="Exit Full Screen" if self._fullscreen else "Full Screen"
        )

    def _apply_selected_table(self, table: TableInfo | None) -> None:
        self.table_id = table.id if table is not None else None
        self.table_var.set(table.name if table is not None else "—")

    def _update_hold_button(self) -> None:
        dine_in = self.order_type == "dine_in"
        if self.order is not None:
            text = "Update Order"
        elif dine_in:
            text = "Save Order"
        else:
            text = "Hold Order"
        self.hold_button.configure(
            text=text, style="DineIn.TButton" if dine_in else "Ghost.TButton"
        )

    def _set_order_type(self, kind: str, *, table: TableInfo | None = None) -> None:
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

        # Switching types clears the table and delivery fields; a table chosen
        # in the picker is applied right after.
        self._apply_selected_table(None)
        self._clear_delivery_fields()
        if kind == "dine_in":
            self._load_tables()
            self.change_table_button.configure(state="normal")
            if table is not None:
                self._apply_selected_table(table)
                self.table_hint.configure(text="Change the table with the button above.")
            else:
                self.table_hint.configure(
                    text="Choose a table. Occupied tables open their running order."
                )
        else:
            self.change_table_button.configure(state="disabled")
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
        self._update_hold_button()
        self._recalc()

    # -------------------------------------------------------------- table ops
    def _load_tables(self) -> None:
        try:
            self.tables = self.services.orders.list_tables()
        except ForgeError as exc:
            self.tables = []
            self._set_cart_status(str(exc), error=True)

    def _choose_table(self) -> None:
        if self._loading:
            return
        self._load_tables()
        choice = TablePickerDialog.show(
            self, tables=self.tables, current_table_id=self.table_id
        )
        if not isinstance(choice, TableInfo):
            return  # Cancelled: keep the current order type and table.
        if choice.is_occupied and choice.open_order_id is not None:
            if self.cart and not messagebox.askyesno(
                "Open Running Order",
                f"Table {choice.name} already has an open order ({choice.open_order_no}).\n\n"
                f"Open {choice.open_order_no} and replace the current cart?",
                parent=self,
            ):
                return
            self._load_order(choice.open_order_id)
            self._set_cart_status(
                f"Opened the running order for Table {choice.name}.", ok=True
            )
            return
        self._set_order_type("dine_in", table=choice)
        self._set_cart_status(f"Table {choice.name} selected for this dine-in order.", ok=True)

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
        if not product.made_to_order:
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
            if not product.made_to_order:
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
                self._apply_selected_table(match)
                self.table_hint.configure(text="Change the table with the button above.")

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
        self._render_cart()
        self._recalc()
        if inactive_customer:
            self._set_cart_status(
                "The customer on this order is inactive. Select another customer before saving.", error=True
            )
        elif self._quote is not None:
            self._set_cart_status(
                f"Editing order {order.order_no}. Update it to keep it open, or Checkout to take payment."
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
        if saved.order_type == "dine_in":
            self._set_cart_status(
                f"Order {saved.order_no} {'updated' if was_editing else 'saved'}"
                f" for Table {saved.table_name or '—'}.",
                ok=True,
            )
            choice = DineInSavedDialog.show(
                self,
                order=saved,
                updated=was_editing,
                symbol=self._symbol,
            )
            if choice == "print":
                result = KitchenSlipDialog.show(
                    self,
                    order=saved,
                    services=self.services,
                    user=self.user,
                    is_reprint=False,
                )
                self._handle_kitchen_print_result(saved, result)
            return
        self._set_cart_status(
            f"Order {saved.order_no} {'updated' if was_editing else 'held'} — ready for a new order.", ok=True
        )

    def _handle_kitchen_print_result(self, order: Order, result: object) -> None:
        if result == "settings":
            self.shell.open_page("settings")
            return
        if result is None:
            return
        message, is_error = kitchen_print_status(order, result)
        self._set_cart_status(message, error=is_error, ok=not is_error)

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

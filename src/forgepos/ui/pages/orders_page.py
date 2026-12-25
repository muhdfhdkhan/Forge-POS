"""Orders page: open orders waiting to be settled and recent completed sales."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from forgepos.core.errors import ForgeError
from forgepos.modules.orders import Order
from forgepos.ui.pages.base import BasePage
from forgepos.ui.pages.common import short_datetime, short_time
from forgepos.ui.theme import COLORS
from forgepos.ui.widgets import ModalDialog

TYPE_FILTERS: dict[str, str | None] = {
    "All types": None,
    "Takeaway": "takeaway",
    "Delivery": "delivery",
    "Dine-in": "dine_in",
}


def order_party(order: Order) -> str:
    """Customer / table summary used by order and sales tables."""
    if order.order_type == "dine_in":
        table = order.table_name or "No table"
        return f"{table} · {order.customer_display}"
    if order.order_type == "delivery" and order.customer_phone:
        return f"{order.customer_display} · {order.customer_phone}"
    return order.customer_display


class CancelOrderDialog(ModalDialog):
    """Ask for a reason, then cancel an open order through the service."""

    def __init__(self, parent: tk.Misc, *, services, user, order: Order) -> None:
        self._services = services
        self._user = user
        self.order = order
        self.reason_var = tk.StringVar()
        super().__init__(
            parent,
            f"Cancel {order.order_no or order.display_ref}",
            width=480,
            save_text="Cancel Order",
            cancel_text="Keep Order",
            subtitle=(
                "The order stays in history as cancelled, frees any dining table "
                "and cannot be reopened. Completed sales are never cancelled here."
            ),
        )

    def build(self, body: ttk.Frame) -> None:
        body.columnconfigure(0, weight=1)
        ttk.Label(body, text="Reason for cancelling", style="Field.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 3)
        )
        entry = ttk.Entry(body, textvariable=self.reason_var, style="Form.TEntry")
        entry.grid(row=1, column=0, sticky="ew")
        entry.bind("<Return>", lambda _event: self.submit())
        self.focus_first(entry)

    def on_save(self) -> object:
        return self._services.orders.cancel_order(
            self._user, self.order.id, self.reason_var.get()
        )


class OrdersPage(BasePage):
    def build(self, **_: object) -> None:
        self._open_orders: dict[int, Order] = {}
        self._type_var = tk.StringVar(value="All types")
        self._open_count_var = tk.StringVar(value="")

        head = ttk.Frame(self, style="App.TFrame")
        head.pack(fill="x", padx=16, pady=(12, 8))
        titles = ttk.Frame(head, style="App.TFrame")
        titles.pack(side="left")
        ttk.Label(titles, text="Orders", style="PageTitle.TLabel").pack(anchor="w")
        ttk.Label(
            titles,
            text="Open orders waiting to be settled. Completed sales are viewed on the Sales page.",
            style="PageSub.TLabel",
        ).pack(anchor="w", pady=(1, 0))
        ttk.Button(
            head, text="Refresh", style="SmallGhost.TButton", command=self._load, cursor="hand2"
        ).pack(side="right")

        # ---- open orders ---------------------------------------------------
        open_card = self.card(self, padding=(12, 9))
        open_card.pack(fill="both", expand=True, padx=16, pady=(0, 10))
        toolbar = ttk.Frame(open_card, style="Card.TFrame")
        toolbar.pack(fill="x")
        ttk.Label(toolbar, text="Open Orders", style="CardTitle.TLabel").pack(side="left")
        ttk.Label(toolbar, textvariable=self._open_count_var, style="CardText.TLabel").pack(
            side="left", padx=(8, 0), pady=(2, 0)
        )
        type_box = ttk.Combobox(
            toolbar,
            textvariable=self._type_var,
            values=tuple(TYPE_FILTERS),
            state="readonly",
            style="Form.TCombobox",
            width=12,
        )
        type_box.pack(side="right", padx=(0, 6))
        ttk.Label(toolbar, text="Order type:", style="CardText.TLabel").pack(side="right", padx=(0, 6))
        type_box.bind("<<ComboboxSelected>>", lambda _event: self._load())

        wrap, self._open_tree = self.make_tree(
            open_card,
            ("order_no", "time", "type", "party", "items", "total", "status"),
            {
                "order_no": "Order No.",
                "time": "Time",
                "type": "Type",
                "party": "Table / Customer",
                "items": "Items",
                "total": "Total",
                "status": "Status",
            },
            {"order_no": 105, "time": 130, "type": 80, "party": 250, "items": 130, "total": 110, "status": 90},
            anchors={"total": "e"},
            stretch={"party": True, "items": True},
            height=6,
        )
        wrap.pack(fill="both", expand=True, pady=(6, 6))
        self._open_tree.bind("<Double-1>", lambda _event: self._open_selected())

        footer = ttk.Frame(open_card, style="Card.TFrame")
        footer.pack(fill="x")
        ttk.Label(
            footer,
            text="Open in POS to add items or take payment. Cancelling requires a reason.",
            style="CardText.TLabel",
        ).pack(side="left")
        ttk.Button(
            footer, text="Cancel Order", style="SmallDanger.TButton", command=self._cancel_selected, cursor="hand2"
        ).pack(side="right")
        ttk.Button(
            footer,
            text="Open in POS",
            style="SmallPrimary.TButton",
            command=self._open_selected,
            cursor="hand2",
        ).pack(side="right", padx=(0, 6))

        # ---- recent completed ---------------------------------------------
        recent_card = self.card(self, padding=(12, 9))
        recent_card.pack(fill="x", padx=16, pady=(0, 12))
        ttk.Label(recent_card, text="Recent Completed Sales", style="CardTitle.TLabel").pack(anchor="w")
        recent_wrap, self._recent_tree = self.make_tree(
            recent_card,
            ("invoice", "time", "type", "party", "total", "payment"),
            {
                "invoice": "Invoice",
                "time": "Date & Time",
                "type": "Type",
                "party": "Customer / Table",
                "total": "Total",
                "payment": "Payment",
            },
            {"invoice": 105, "time": 150, "type": 80, "party": 250, "total": 110, "payment": 280},
            anchors={"total": "e"},
            stretch={"party": True, "payment": True},
            height=5,
        )
        recent_wrap.pack(fill="x", pady=(6, 0))
        self._load()

    # ------------------------------------------------------------------ data
    def _selected_order(self) -> Order | None:
        selection = self._open_tree.selection()
        if not selection:
            return None
        return self._open_orders.get(int(selection[0]))

    def _load(self) -> None:
        try:
            order_type = TYPE_FILTERS.get(self._type_var.get())
            opened = self.services.orders.list_open_orders(order_type)
            recent = self.services.orders.list_recent_completed(limit=10, order_type=order_type)
        except (ForgeError, ValueError) as exc:
            self.show_error(exc)
            return

        self._open_orders = {order.id: order for order in opened}
        self._open_tree.delete(*self._open_tree.get_children())
        for index, order in enumerate(opened):
            self._open_tree.insert(
                "",
                "end",
                iid=str(order.id),
                values=(
                    order.order_no,
                    short_time(order.created_at),
                    order.order_type_label,
                    order_party(order),
                    f"{order.total_quantity} item(s)",
                    self.money(order.total_paisa),
                    order.status_label,
                ),
                tags=("odd",) if index % 2 else (),
            )
        self._open_count_var.set(f"{len(opened)} waiting")

        self._recent_tree.delete(*self._recent_tree.get_children())
        for index, order in enumerate(recent):
            self._recent_tree.insert(
                "",
                "end",
                values=(
                    order.display_ref,
                    short_datetime(order.completed_at),
                    order.order_type_label,
                    order_party(order),
                    self.money(order.total_paisa),
                    order.payment_summary,
                ),
                tags=("odd",) if index % 2 else (),
            )

    # --------------------------------------------------------------- actions
    def _open_selected(self) -> None:
        order = self._selected_order()
        if order is None:
            self.show_error(ForgeError("Select an open order first."))
            return
        self.shell.open_page("pos", edit_order_id=order.id)

    def _cancel_selected(self) -> None:
        order = self._selected_order()
        if order is None:
            self.show_error(ForgeError("Select an open order first."))
            return
        cancelled = CancelOrderDialog.show(
            self, services=self.services, user=self.user, order=order
        )
        if cancelled is None:
            return
        assert isinstance(cancelled, Order)
        self._load()
        messagebox.showinfo(
            "ForgePOS",
            f"Order {cancelled.order_no} was cancelled. Any dining table it held is now free.",
            parent=self,
        )

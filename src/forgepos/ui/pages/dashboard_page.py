"""Dashboard page: today's sales, register, open orders and stock at a glance."""

from __future__ import annotations

import tkinter as tk
from datetime import datetime
from tkinter import ttk

from forgepos.core.errors import ForgeError
from forgepos.ui.pages.base import BasePage
from forgepos.ui.pages.common import short_datetime
from forgepos.ui.theme import COLORS, ui_font
from forgepos.ui.widgets import ExpenseDialog

PAYMENT_TILES: tuple[tuple[str, str], ...] = (
    ("cash", "Cash"),
    ("card", "Card"),
    ("bank", "Bank Transfer"),
    ("credit", "Credit (Udhaar)"),
)


class DashboardPage(BasePage):
    def build(self, **_: object) -> None:
        self.reload()

    def reload(self) -> None:
        for child in self.winfo_children():
            child.destroy()
        try:
            self._render()
        except ForgeError as exc:
            self.show_error(exc)

    # --------------------------------------------------------------- actions
    def _quick_action(self, key: str) -> None:
        if key == "expense":
            self._record_expense()
            return
        self.shell.open_page(key)

    def _record_expense(self) -> None:
        created = ExpenseDialog.show(self, services=self.services, user=self.user)
        if created is not None:
            self.reload()

    # ------------------------------------------------------------------ layout
    def _render(self) -> None:
        services = self.services
        stats = services.orders.dashboard_stats()
        shift = services.register.get_open_shift()
        tables = services.orders.list_tables()
        recent = services.orders.list_recent_completed(limit=10)
        restaurant = services.settings.get("restaurant_name")

        head = ttk.Frame(self, style="App.TFrame")
        head.pack(fill="x", padx=16, pady=(12, 8))
        titles = ttk.Frame(head, style="App.TFrame")
        titles.pack(side="left")
        ttk.Label(titles, text="Dashboard", style="PageTitle.TLabel").pack(anchor="w")
        today_text = datetime.now().strftime("%A, %d %B %Y")
        ttk.Label(
            titles,
            text=f"{restaurant} — trading summary for {today_text}",
            style="PageSub.TLabel",
        ).pack(anchor="w", pady=(1, 0))
        ttk.Button(
            head, text="Refresh", style="SmallGhost.TButton", command=self.reload, cursor="hand2"
        ).pack(side="right")

        today_total = int(stats["today_total_paisa"])  # type: ignore[arg-type]
        order_count = int(stats["today_order_count"])  # type: ignore[arg-type]
        open_count = int(stats["open_orders"])  # type: ignore[arg-type]
        out_of_stock = int(stats["out_of_stock"])  # type: ignore[arg-type]
        active_products = int(stats["active_products"])  # type: ignore[arg-type]
        occupied = sum(1 for table in tables if table.is_occupied)

        if shift is not None:
            register_value = "Open"
            register_sub = f"Since {shift.opened_at[11:16]} · expected {self.money(services.register.expected_cash(shift.id))}"
            register_color = COLORS["success"]
        else:
            register_value = "Closed"
            register_sub = "Open a shift in Register to start selling"
            register_color = COLORS["occupied_text"]

        cards: tuple[tuple[str, str, str, str], ...] = (
            ("TODAY'S SALES", self.money(today_total), f"{order_count} completed sale(s)", COLORS["text"]),
            ("REGISTER", register_value, register_sub, register_color),
            (
                "OPEN ORDERS",
                str(open_count),
                f"Takeaway {stats['open_takeaway']} · Delivery {stats['open_delivery']} · Dine-in {stats['open_dine_in']}",
                COLORS["text"],
            ),
            (
                "TABLES OCCUPIED",
                f"{occupied} / {len(tables)}",
                "Active dining tables with an open order",
                COLORS["text"],
            ),
            (
                "STOCK ALERTS",
                str(out_of_stock),
                f"of {active_products} active product(s) out of stock",
                COLORS["error"] if out_of_stock else COLORS["text"],
            ),
        )
        stat_row = ttk.Frame(self, style="App.TFrame")
        stat_row.pack(fill="x", padx=16)
        for index in range(len(cards)):
            stat_row.columnconfigure(index, weight=1, uniform="stat")
        for index, (title, value, sub, color) in enumerate(cards):
            card = self.card(stat_row, padding=(12, 9))
            card.grid(row=0, column=index, sticky="nsew", padx=(0 if index == 0 else 5, 0 if index == len(cards) - 1 else 5))
            ttk.Label(card, text=title, style="StatMuted.TLabel").pack(anchor="w")
            tk.Label(
                card, text=value, bg=COLORS["workspace"], fg=color, font=ui_font(18, "bold")
            ).pack(anchor="w", pady=(2, 0))
            ttk.Label(card, text=sub, style="StatSmall.TLabel", wraplength=250, justify="left").pack(
                anchor="w", pady=(1, 0)
            )

        # ---- payments + quick actions -------------------------------------
        middle = ttk.Frame(self, style="App.TFrame")
        middle.pack(fill="x", padx=16, pady=(10, 0))
        middle.columnconfigure(0, weight=3, uniform="middle")
        middle.columnconfigure(1, weight=2, uniform="middle")

        pay_card = self.card(middle, padding=(12, 9))
        pay_card.grid(row=0, column=0, sticky="nsew")
        ttk.Label(pay_card, text="Today's Payments", style="CardTitle.TLabel").pack(anchor="w")
        tiles = ttk.Frame(pay_card, style="Card.TFrame")
        tiles.pack(fill="x", pady=(7, 0))
        by_method: dict[str, int] = stats["today_payments"]  # type: ignore[assignment]
        for index, (method, label) in enumerate(PAYMENT_TILES):
            tiles.columnconfigure(index, weight=1, uniform="pay")
            tile = ttk.Frame(tiles, style="SoftCard.TFrame", padding=(10, 6))
            tile.grid(row=0, column=index, sticky="nsew", padx=(0 if index == 0 else 4, 0 if index == 3 else 4))
            ttk.Label(tile, text=label, style="SoftMuted.TLabel").pack(anchor="w")
            tk.Label(
                tile,
                text=self.money(int(by_method.get(method, 0))),
                bg=COLORS["soft"],
                fg=COLORS["text"],
                font=ui_font(12, "bold"),
            ).pack(anchor="w", pady=(1, 0))
        outstanding_row = ttk.Frame(pay_card, style="Card.TFrame")
        outstanding_row.pack(fill="x", pady=(7, 0))
        ttk.Label(
            outstanding_row,
            text="Credit outstanding (all customers, udhaar):",
            style="CardText.TLabel",
        ).pack(side="left")
        tk.Label(
            outstanding_row,
            text=self.money(int(stats["credit_outstanding_paisa"])),  # type: ignore[arg-type]
            bg=COLORS["workspace"],
            fg=COLORS["occupied_text"],
            font=ui_font(10, "bold"),
        ).pack(side="right")

        quick_card = self.card(middle, padding=(12, 9))
        quick_card.grid(row=0, column=1, sticky="nsew", padx=(10, 0))
        ttk.Label(quick_card, text="Quick Actions", style="CardTitle.TLabel").pack(anchor="w")
        actions: list[tuple[str, str, str]] = []
        if self.user.has("pos.use"):
            actions.append(("New Order", "pos", "SmallPrimary.TButton"))
            actions.append(("Open Orders", "orders", "SmallGhost.TButton"))
        if self.user.has("shifts.manage"):
            actions.append(("Register", "register", "SmallGhost.TButton"))
        if self.user.has("sales.view"):
            actions.append(("Sales Records", "sales", "SmallGhost.TButton"))
        if self.user.has("purchases.manage"):
            actions.append(("Add Expense", "expense", "SmallGhost.TButton"))
        action_row = ttk.Frame(quick_card, style="Card.TFrame")
        action_row.pack(fill="x", pady=(8, 0))
        if actions:
            for index, (label, key, style_name) in enumerate(actions):
                button = ttk.Button(
                    action_row,
                    text=label,
                    style=style_name,
                    command=lambda target=key: self._quick_action(target),
                    cursor="hand2",
                )
                button.grid(row=index // 2, column=index % 2, sticky="ew", padx=(0, 6), pady=(0, 6))
            for column in range(2):
                action_row.columnconfigure(column, weight=1, uniform="qa")
        else:
            ttk.Label(
                quick_card,
                text="Use the navigation bar above to open your permitted sections.",
                style="CardText.TLabel",
                wraplength=330,
                justify="left",
            ).pack(anchor="w", pady=(8, 0))

        # ---- recent sales --------------------------------------------------
        recent_card = self.card(self, padding=(12, 9))
        recent_card.pack(fill="both", expand=True, padx=16, pady=(10, 12))
        title_row = ttk.Frame(recent_card, style="Card.TFrame")
        title_row.pack(fill="x")
        ttk.Label(title_row, text="Recent Completed Sales", style="CardTitle.TLabel").pack(side="left")
        ttk.Label(
            title_row,
            text=f"{len(recent)} most recent invoice(s)",
            style="CardText.TLabel",
        ).pack(side="right")
        wrap, tree = self.make_tree(
            recent_card,
            ("invoice", "time", "type", "customer", "total", "payment"),
            {
                "invoice": "Invoice",
                "time": "Date & Time",
                "type": "Type",
                "customer": "Customer / Table",
                "total": "Total",
                "payment": "Payment",
            },
            {"invoice": 100, "time": 150, "type": 80, "customer": 210, "total": 110, "payment": 260},
            anchors={"total": "e"},
            stretch={"customer": True, "payment": True},
            height=5,
        )
        wrap.pack(fill="both", expand=True, pady=(6, 0))
        for index, order in enumerate(recent):
            customer = order.customer_display
            if order.table_name:
                customer = f"{customer} · {order.table_name}"
            tree.insert(
                "",
                "end",
                values=(
                    order.display_ref,
                    short_datetime(order.completed_at),
                    order.order_type_label,
                    customer,
                    self.money(order.total_paisa),
                    order.payment_summary,
                ),
                tags=("odd",) if index % 2 else (),
            )

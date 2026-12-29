"""Expenses page: record, filter, edit and void business expenses.

POS, Dashboard and the Purchases entry point all record through the same
ExpenseDialog and ExpenseService, so every expense lands in this register.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from forgepos.core.errors import ForgeError
from forgepos.modules.expenses import (
    EXPENSE_CATEGORIES,
    EXPENSE_STATUS_LABELS,
    Expense,
)
from forgepos.ui.pages.base import BasePage
from forgepos.ui.pages.common import short_datetime
from forgepos.ui.theme import COLORS, ui_font
from forgepos.ui.widgets import ExpenseDialog, ReasonDialog

STATUS_FILTERS: dict[str, str | None] = {
    "Posted": "posted",
    "Void": "void",
    "All statuses": "all",
}


class ExpensesPage(BasePage):
    def build(self, **_: object) -> None:
        self._expenses: dict[int, Expense] = {}
        self._from_var = tk.StringVar()
        self._to_var = tk.StringVar()
        self._category_var = tk.StringVar(value="All categories")
        self._paid_var = tk.StringVar(value="All methods")
        self._status_filter_var = tk.StringVar(value="Posted")
        self._search_var = tk.StringVar()
        self._summary_var = tk.StringVar(value="")
        self._status_message_var = tk.StringVar(value="")

        head = ttk.Frame(self, style="App.TFrame")
        head.pack(fill="x", padx=16, pady=(12, 8))
        titles = ttk.Frame(head, style="App.TFrame")
        titles.pack(side="left")
        ttk.Label(titles, text="Expenses", style="PageTitle.TLabel").pack(anchor="w")
        ttk.Label(
            titles,
            text="Rent, bills, repairs and other business expenses. Cash expenses pay from the open register shift; posted expenses feed reports and Profit & Loss.",
            style="PageSub.TLabel",
        ).pack(anchor="w", pady=(1, 0))
        ttk.Button(
            head,
            text="Record Expense",
            style="Primary.TButton",
            command=self._record_expense,
            cursor="hand2",
        ).pack(side="right")

        filter_card = self.card(self, padding=(12, 9))
        filter_card.pack(fill="x", padx=16)
        bar = ttk.Frame(filter_card, style="Card.TFrame")
        bar.pack(fill="x")
        bar.columnconfigure(11, weight=1)
        ttk.Label(bar, text="From", style="CardText.TLabel").grid(row=0, column=0, padx=(0, 5), sticky="w")
        from_entry = ttk.Entry(bar, textvariable=self._from_var, style="Form.TEntry", width=11)
        from_entry.grid(row=0, column=1, padx=(0, 10), sticky="w")
        ttk.Label(bar, text="To", style="CardText.TLabel").grid(row=0, column=2, padx=(0, 5), sticky="w")
        to_entry = ttk.Entry(bar, textvariable=self._to_var, style="Form.TEntry", width=11)
        to_entry.grid(row=0, column=3, padx=(0, 10), sticky="w")
        ttk.Label(bar, text="Category", style="CardText.TLabel").grid(row=0, column=4, padx=(0, 5), sticky="w")
        ttk.Combobox(
            bar,
            textvariable=self._category_var,
            values=("All categories",) + EXPENSE_CATEGORIES,
            state="readonly",
            style="Form.TCombobox",
            width=13,
        ).grid(row=0, column=5, padx=(0, 10), sticky="w")
        ttk.Label(bar, text="Paid from", style="CardText.TLabel").grid(row=0, column=6, padx=(0, 5), sticky="w")
        ttk.Combobox(
            bar,
            textvariable=self._paid_var,
            values=("All methods", "Cash", "Bank"),
            state="readonly",
            style="Form.TCombobox",
            width=11,
        ).grid(row=0, column=7, padx=(0, 10), sticky="w")
        ttk.Label(bar, text="Status", style="CardText.TLabel").grid(row=0, column=8, padx=(0, 5), sticky="w")
        ttk.Combobox(
            bar,
            textvariable=self._status_filter_var,
            values=tuple(STATUS_FILTERS),
            state="readonly",
            style="Form.TCombobox",
            width=11,
        ).grid(row=0, column=9, padx=(0, 10), sticky="w")
        ttk.Label(bar, text="Search", style="CardText.TLabel").grid(row=0, column=10, padx=(0, 5), sticky="w")
        search_entry = ttk.Entry(bar, textvariable=self._search_var, style="Form.TEntry")
        search_entry.grid(row=0, column=11, padx=(0, 10), sticky="ew")
        buttons = ttk.Frame(bar, style="Card.TFrame")
        buttons.grid(row=0, column=12, sticky="e")
        ttk.Button(
            buttons, text="Search", style="SmallPrimary.TButton", command=self._load_expenses, cursor="hand2"
        ).pack(side="left")
        ttk.Button(
            buttons, text="Reset", style="SmallGhost.TButton", command=self._reset_expenses, cursor="hand2"
        ).pack(side="left", padx=(6, 0))
        for widget in (from_entry, to_entry, search_entry):
            widget.bind("<Return>", lambda _event: self._load_expenses())

        self._summary_label = tk.Label(
            filter_card,
            textvariable=self._summary_var,
            bg=COLORS["workspace"],
            fg=COLORS["text"],
            font=ui_font(9),
            anchor="w",
        )
        self._summary_label.pack(fill="x", pady=(7, 0))
        self._message_label = tk.Label(
            filter_card,
            textvariable=self._status_message_var,
            bg=COLORS["workspace"],
            fg=COLORS["error"],
            font=ui_font(9, "bold"),
            anchor="w",
        )
        self._message_label.pack(fill="x", pady=(2, 0))
        ttk.Label(
            filter_card,
            text="Dates use YYYY-MM-DD; leave blank to ignore. Void expenses stay in history but are excluded from posted totals and reports.",
            style="CardText.TLabel",
        ).pack(anchor="w", pady=(2, 0))

        table_card = self.card(self, padding=(12, 9))
        table_card.pack(fill="both", expand=True, padx=16, pady=(10, 12))
        wrap, self._tree = self.make_tree(
            table_card,
            ("date", "category", "description", "payee", "paid_from", "amount", "status", "notes", "by"),
            {
                "date": "Date",
                "category": "Category",
                "description": "Description",
                "payee": "Paid To",
                "paid_from": "Paid From",
                "amount": "Amount",
                "status": "Status",
                "notes": "Notes",
                "by": "Recorded By",
            },
            {
                "date": 130,
                "category": 95,
                "description": 240,
                "payee": 130,
                "paid_from": 75,
                "amount": 100,
                "status": 65,
                "notes": 170,
                "by": 100,
            },
            anchors={"amount": "e"},
            stretch={"description": True, "notes": True},
            height=13,
        )
        wrap.pack(fill="both", expand=True, pady=(0, 6))
        self._tree.bind("<Double-1>", lambda _event: self._edit_selected())

        footer = ttk.Frame(table_card, style="Card.TFrame")
        footer.pack(fill="x")
        ttk.Label(
            footer,
            text="Select a posted expense to edit or void it. Voided expenses cannot be edited.",
            style="CardText.TLabel",
        ).pack(side="left")
        ttk.Button(
            footer, text="Void Selected", style="SmallGhost.TButton", command=self._void_selected, cursor="hand2"
        ).pack(side="right")
        ttk.Button(
            footer, text="Edit Selected", style="SmallGhost.TButton", command=self._edit_selected, cursor="hand2"
        ).pack(side="right", padx=(0, 6))
        self._load_expenses()

    # ---------------------------------------------------------------- filters
    def _reset_expenses(self) -> None:
        self._from_var.set("")
        self._to_var.set("")
        self._category_var.set("All categories")
        self._paid_var.set("All methods")
        self._status_filter_var.set("Posted")
        self._search_var.set("")
        self._load_expenses()

    def _load_expenses(self) -> None:
        category = self._category_var.get()
        paid = self._paid_var.get()
        status = STATUS_FILTERS.get(self._status_filter_var.get(), "posted")
        try:
            expenses = self.services.expenses.list_expenses(
                self.user,
                date_from=self._from_var.get().strip() or None,
                date_to=self._to_var.get().strip() or None,
                paid_from=None if paid == "All methods" else paid.lower(),
                category=None if category == "All categories" else category,
                status=status,
                search=self._search_var.get().strip() or None,
                limit=500,
            )
        except (ForgeError, ValueError) as exc:
            self._set_message(str(exc), error=True)
            return
        self._set_message("", error=False)
        self._expenses = {expense.id: expense for expense in expenses}
        self._tree.delete(*self._tree.get_children())
        for index, expense in enumerate(expenses):
            tags: tuple[str, ...] = ("odd",) if index % 2 else ()
            self._tree.insert(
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
                    expense.status_label,
                    expense.void_reason or expense.notes or "—",
                    expense.created_by_name or "—",
                ),
                tags=tags,
            )
        posted = [expense for expense in expenses if not expense.is_void]
        total = sum(expense.amount_paisa for expense in posted)
        void_count = len(expenses) - len(posted)
        summary = f"{len(expenses)} expense(s)  ·  Posted total {self.money(total)}"
        if void_count:
            summary += f"  ·  {void_count} void"
        self._summary_var.set(summary)

    def _set_message(self, message: str, *, error: bool) -> None:
        self._message_label.configure(fg=COLORS["error"] if error else COLORS["success"])
        self._status_message_var.set(message)

    def _selected_expense(self) -> Expense | None:
        selection = self._tree.selection()
        if not selection:
            self._set_message("Select an expense first.", error=True)
            return None
        expense = self._expenses.get(int(selection[0]))
        if expense is None:
            return None
        return expense

    # ---------------------------------------------------------------- actions
    def _record_expense(self) -> None:
        created = ExpenseDialog.show(self, services=self.services, user=self.user)
        if created is not None:
            self._load_expenses()
            self._set_message(
                f"Expense recorded — {self.money(created.amount_paisa)} ({created.category}).",
                error=False,
            )

    def _edit_selected(self) -> None:
        expense = self._selected_expense()
        if expense is None:
            return
        if expense.is_void:
            self._set_message("Voided expenses cannot be edited.", error=True)
            return
        updated = ExpenseDialog.show(
            self, services=self.services, user=self.user, expense=expense
        )
        if updated is not None:
            self._load_expenses()
            self._set_message(
                f"Expense updated — {self.money(updated.amount_paisa)} ({updated.category}).",
                error=False,
            )

    def _void_selected(self) -> None:
        expense = self._selected_expense()
        if expense is None:
            return
        if expense.is_void:
            self._set_message("That expense is already void.", error=True)
            return
        reason = ReasonDialog.show(
            self,
            title=f"Void Expense #{expense.id}",
            subtitle=(
                "The expense stays in history as void and is excluded from reports. "
                "A cash expense is refunded into the open register shift."
            ),
            label="Reason for voiding",
            save_text="Void Expense",
        )
        if not isinstance(reason, str) or not reason:
            return
        try:
            self.services.expenses.void_expense(self.user, expense.id, reason)
        except (ForgeError, ValueError) as exc:
            self._set_message(str(exc), error=True)
            return
        self._load_expenses()
        self._set_message(
            f"Expense #{expense.id} voided — {self.money(expense.amount_paisa)} ({expense.category}).",
            error=False,
        )

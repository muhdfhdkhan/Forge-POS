"""Expense entry dialog shared by Expenses, Purchases, Dashboard and POS.

Every entry point records or edits through ``services.expenses`` so POS and
other screens write into the dedicated expenses module.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from forgepos.core.money import format_amount
from forgepos.modules.expenses import EXPENSE_CATEGORIES, EXPENSE_PAID_FROM_LABELS, Expense
from forgepos.ui.widgets.dialogs import ModalDialog, parse_money


class ExpenseDialog(ModalDialog):
    """Record a new business expense or edit a posted one."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        services,
        user,
        expense: Expense | None = None,
    ) -> None:
        self._services = services
        self._user = user
        self._expense = expense
        self.category_var = tk.StringVar(
            value=expense.category if expense else EXPENSE_CATEGORIES[0]
        )
        self.amount_var = tk.StringVar(
            value=format_amount(expense.amount_paisa) if expense else ""
        )
        self.description_var = tk.StringVar(value=expense.description if expense else "")
        self.paid_from_var = tk.StringVar(
            value=expense.paid_from_label if expense else EXPENSE_PAID_FROM_LABELS["cash"]
        )
        self.payee_var = tk.StringVar(value=expense.payee if expense else "")
        self.notes_var = tk.StringVar(value=expense.notes if expense else "")
        super().__init__(
            parent,
            "Edit Expense" if expense else "Record Expense",
            width=520,
            save_text="Save Changes" if expense else "Record Expense",
            subtitle=(
                "Changes to a cash expense are only allowed while its register shift is open."
                if expense
                else "Cash expenses are paid from the open register shift and reduce expected drawer cash."
            ),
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
            widget.grid(
                row=row,
                column=1,
                sticky="ew" if key not in ("paid", "combo") else "w",
                pady=(0, 7),
            )
        if entries:
            self.focus_first(entries[0])

    def on_save(self) -> object:
        amount = parse_money(self.amount_var.get(), "the expense amount")
        label_to_code = {label: code for code, label in EXPENSE_PAID_FROM_LABELS.items()}
        fields = {
            "category": self.category_var.get(),
            "description": self.description_var.get(),
            "amount_paisa": amount,
            "paid_from": label_to_code.get(self.paid_from_var.get(), "cash"),
            "payee": self.payee_var.get(),
            "notes": self.notes_var.get(),
        }
        if self._expense is not None:
            return self._services.expenses.update_expense(
                self._user, self._expense.id, **fields
            )
        return self._services.expenses.record_expense(self._user, **fields)

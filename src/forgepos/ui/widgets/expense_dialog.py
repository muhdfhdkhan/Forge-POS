"""Quick expense entry dialog shared by Purchases, Dashboard and POS."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from forgepos.modules.purchases import EXPENSE_CATEGORIES, EXPENSE_PAID_FROM_LABELS
from forgepos.ui.pages.common import parse_money
from forgepos.ui.widgets.dialogs import ModalDialog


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
        return self._services.purchases.record_expense(
            self._user,
            category=self.category_var.get(),
            description=self.description_var.get(),
            amount_paisa=amount,
            paid_from=label_to_code.get(self.paid_from_var.get(), "cash"),
            payee=self.payee_var.get(),
            notes=self.notes_var.get(),
        )

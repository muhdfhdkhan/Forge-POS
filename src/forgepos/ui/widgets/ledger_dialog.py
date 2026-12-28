"""Read-only ledger dialogs for any customer or employee.

Every customer (including the Walk-in Customer) and every staff account has a
ledger view. Customers can be inspected from the Customers page and staff from
Users & Roles; both reuse the same ``UdhaarService`` ledger data shown on the
Udhaar page.
"""

from __future__ import annotations

from datetime import datetime

import tkinter as tk
from tkinter import ttk

from forgepos.core.errors import ForgeError
from forgepos.core.money import format_money
from forgepos.modules.udhaar import CUSTOMER_ENTRY_LABELS, EMPLOYEE_ENTRY_LABELS
from forgepos.ui.theme import COLORS, ui_font
from forgepos.ui.widgets.dialogs import ModalDialog


def _short_datetime(value: str | None) -> str:
    if not value:
        return "—"
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(value, pattern).strftime("%d %b %Y, %I:%M %p")
        except ValueError:
            continue
    return value


def _ledger_tree(
    parent: tk.Misc,
    *,
    columns: tuple[tuple[str, str, int, str], ...],
    height: int = 14,
) -> ttk.Treeview:
    wrap = ttk.Frame(parent, style="Form.TFrame")
    wrap.pack(fill="both", expand=True)
    wrap.columnconfigure(0, weight=1)
    wrap.rowconfigure(0, weight=1)
    names = tuple(name for name, _label, _width, _anchor in columns)
    tree = ttk.Treeview(wrap, columns=names, show="headings", height=height, selectmode="browse")
    for name, label, width, anchor in columns:
        tree.heading(name, text=label, anchor="w")
        tree.column(
            name,
            width=width,
            minwidth=max(50, width // 2),
            anchor=anchor,
            stretch=(name == "note"),
        )
    scroll = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=scroll.set)
    tree.grid(row=0, column=0, sticky="nsew")
    scroll.grid(row=0, column=1, sticky="ns")
    tree.tag_configure("odd", background=COLORS["stripe"])
    tree.tag_configure("owes", foreground=COLORS["occupied_text"])
    return tree


class CustomerLedgerDialog(ModalDialog):
    """Show every ledger entry for one customer."""

    def __init__(self, parent: tk.Misc, *, services, user, customer) -> None:
        self._services = services
        self._user = user
        self._customer = customer
        settings = services.settings.get_all()
        self._symbol = settings.get("currency_symbol") or "Rs."
        self._entries: list[object] = []
        self._load_error = ""
        try:
            self._entries = list(
                services.udhaar.get_customer_ledger(user, int(customer.id))
            )
        except (ForgeError, ValueError) as exc:
            self._load_error = str(exc)
        super().__init__(
            parent,
            f"Customer Ledger — {customer.name}",
            width=920,
            cancel_text="Close",
            show_save=False,
            subtitle=(
                "Every credit (udhaar) sale, payment and adjustment for this customer "
                "in date order, with the running balance."
            ),
        )

    def _money(self, paisa: int) -> str:
        return format_money(int(paisa), self._symbol)

    def build(self, body: ttk.Frame) -> None:
        customer = self._customer
        body.columnconfigure(0, weight=1)

        top = ttk.Frame(body, style="Form.TFrame")
        top.pack(fill="x", pady=(0, 8))
        left = ttk.Frame(top, style="Form.TFrame")
        left.pack(side="left")
        tk.Label(
            left,
            text=customer.name,
            bg=COLORS["workspace"],
            fg=COLORS["text"],
            font=ui_font(13, "bold"),
            anchor="w",
        ).pack(anchor="w")
        details = [customer.phone or "No phone number"]
        if customer.is_default:
            details.append("Walk-in Customer (built-in)")
        elif not customer.is_active:
            details.append("Inactive")
        if customer.address:
            details.append(customer.address)
        tk.Label(
            left,
            text="  ·  ".join(details),
            bg=COLORS["workspace"],
            fg=COLORS["muted"],
            font=ui_font(9),
            anchor="w",
        ).pack(anchor="w")

        balance = int(customer.balance_paisa)
        right = ttk.Frame(top, style="Form.TFrame")
        right.pack(side="right")
        tk.Label(
            right,
            text="Current credit balance",
            bg=COLORS["workspace"],
            fg=COLORS["muted"],
            font=ui_font(9),
            anchor="e",
        ).pack(anchor="e")
        tk.Label(
            right,
            text=self._money(balance),
            bg=COLORS["workspace"],
            fg=COLORS["occupied_text"] if balance > 0 else COLORS["text"],
            font=ui_font(14, "bold"),
            anchor="e",
        ).pack(anchor="e")

        if self._load_error:
            tk.Label(
                body,
                text=self._load_error,
                bg=COLORS["workspace"],
                fg=COLORS["error"],
                font=ui_font(10, "bold"),
                anchor="w",
                justify="left",
            ).pack(fill="x", pady=(4, 0))
            return

        tree = _ledger_tree(
            body,
            columns=(
                ("date", "Date & Time", 145, "w"),
                ("type", "Entry", 125, "w"),
                ("debit", "Added (+)", 100, "e"),
                ("credit", "Paid (-)", 100, "e"),
                ("balance", "Balance", 110, "e"),
                ("note", "Note", 230, "w"),
                ("by", "By", 90, "w"),
            ),
        )
        total_added = 0
        total_paid = 0
        for index, entry in enumerate(self._entries):
            debit = int(getattr(entry, "debit_paisa", 0))
            credit = int(getattr(entry, "credit_paisa", 0))
            total_added += debit
            total_paid += credit
            tags: tuple[str, ...] = ("odd",) if index % 2 else ()
            if debit:
                tags += ("owes",)
            tree.insert(
                "",
                "end",
                values=(
                    _short_datetime(getattr(entry, "created_at", "")),
                    CUSTOMER_ENTRY_LABELS.get(
                        str(getattr(entry, "entry_type", "")),
                        str(getattr(entry, "entry_type", "")).replace("_", " ").title(),
                    ),
                    self._money(debit) if debit else "—",
                    self._money(credit) if credit else "—",
                    self._money(int(getattr(entry, "balance_after_paisa", 0))),
                    getattr(entry, "note", "") or "—",
                    getattr(entry, "created_by_name", "") or "—",
                ),
                tags=tags,
            )

        footer = ttk.Frame(body, style="Form.TFrame")
        footer.pack(fill="x", pady=(8, 0))
        if self._entries:
            ttk.Label(
                footer,
                text=(
                    f"{len(self._entries)} entr{'y' if len(self._entries) == 1 else 'ies'}"
                    f"  ·  Added {self._money(total_added)}"
                    f"  ·  Paid {self._money(total_paid)}"
                ),
                style="Hint.TLabel",
            ).pack(side="left")
        else:
            if customer.is_default:
                text = (
                    "The Walk-in Customer is the built-in default account and does not "
                    "carry credit (udhaar). It has no ledger entries."
                )
            else:
                text = (
                    "No ledger entries yet. Credit (udhaar) sales, payments and "
                    "adjustments will appear here."
                )
            ttk.Label(
                footer,
                text=text,
                style="Hint.TLabel",
                wraplength=820,
                justify="left",
            ).pack(side="left")


class EmployeeLedgerDialog(ModalDialog):
    """Show the advance ledger for one employee."""

    def __init__(self, parent: tk.Misc, *, services, user, employee) -> None:
        self._services = services
        self._user = user
        self._employee = employee
        settings = services.settings.get_all()
        self._symbol = settings.get("currency_symbol") or "Rs."
        self._account = None
        self._entries: list[object] = []
        self._load_error = ""
        try:
            self._account = services.udhaar.get_employee_account(user, int(employee.id))
            self._entries = list(
                services.udhaar.get_employee_ledger(user, int(employee.id))
            )
        except (ForgeError, ValueError) as exc:
            self._load_error = str(exc)
        super().__init__(
            parent,
            f"Employee Ledger — {employee.full_name}",
            width=900,
            cancel_text="Close",
            show_save=False,
            subtitle=(
                "Every staff advance, repayment and adjustment for this employee in "
                "date order, with the running advance balance."
            ),
        )

    def _money(self, paisa: int) -> str:
        return format_money(int(paisa), self._symbol)

    def build(self, body: ttk.Frame) -> None:
        employee = self._employee
        account = self._account
        body.columnconfigure(0, weight=1)

        top = ttk.Frame(body, style="Form.TFrame")
        top.pack(fill="x", pady=(0, 8))
        left = ttk.Frame(top, style="Form.TFrame")
        left.pack(side="left")
        tk.Label(
            left,
            text=employee.full_name,
            bg=COLORS["workspace"],
            fg=COLORS["text"],
            font=ui_font(13, "bold"),
            anchor="w",
        ).pack(anchor="w")
        role_label = getattr(employee, "role_label", None) or str(getattr(employee, "role", "Staff"))
        state = "Active" if getattr(employee, "is_active", True) else "Inactive"
        tk.Label(
            left,
            text=f"{role_label}  ·  @{employee.username}  ·  {state}",
            bg=COLORS["workspace"],
            fg=COLORS["muted"],
            font=ui_font(9),
            anchor="w",
        ).pack(anchor="w")

        balance = int(getattr(account, "advance_balance_paisa", 0))
        right = ttk.Frame(top, style="Form.TFrame")
        right.pack(side="right")
        tk.Label(
            right,
            text="Current advance balance",
            bg=COLORS["workspace"],
            fg=COLORS["muted"],
            font=ui_font(9),
            anchor="e",
        ).pack(anchor="e")
        tk.Label(
            right,
            text=self._money(balance),
            bg=COLORS["workspace"],
            fg=COLORS["occupied_text"] if balance > 0 else COLORS["text"],
            font=ui_font(14, "bold"),
            anchor="e",
        ).pack(anchor="e")

        if self._load_error:
            tk.Label(
                body,
                text=self._load_error,
                bg=COLORS["workspace"],
                fg=COLORS["error"],
                font=ui_font(10, "bold"),
                anchor="w",
                justify="left",
            ).pack(fill="x", pady=(4, 0))
            return

        tree = _ledger_tree(
            body,
            columns=(
                ("date", "Date & Time", 145, "w"),
                ("type", "Entry", 125, "w"),
                ("debit", "Advance (+)", 110, "e"),
                ("credit", "Repaid (-)", 110, "e"),
                ("balance", "Balance", 110, "e"),
                ("note", "Note", 220, "w"),
                ("by", "By", 80, "w"),
            ),
        )
        total_advance = 0
        total_repaid = 0
        for index, entry in enumerate(self._entries):
            debit = int(getattr(entry, "debit_paisa", 0))
            credit = int(getattr(entry, "credit_paisa", 0))
            total_advance += debit
            total_repaid += credit
            tags: tuple[str, ...] = ("odd",) if index % 2 else ()
            if debit:
                tags += ("owes",)
            tree.insert(
                "",
                "end",
                values=(
                    _short_datetime(getattr(entry, "created_at", "")),
                    EMPLOYEE_ENTRY_LABELS.get(
                        str(getattr(entry, "entry_type", "")),
                        str(getattr(entry, "entry_type", "")).replace("_", " ").title(),
                    ),
                    self._money(debit) if debit else "—",
                    self._money(credit) if credit else "—",
                    self._money(int(getattr(entry, "balance_after_paisa", 0))),
                    getattr(entry, "note", "") or "—",
                    getattr(entry, "created_by_name", "") or "—",
                ),
                tags=tags,
            )

        footer = ttk.Frame(body, style="Form.TFrame")
        footer.pack(fill="x", pady=(8, 0))
        if self._entries:
            ttk.Label(
                footer,
                text=(
                    f"{len(self._entries)} entr{'y' if len(self._entries) == 1 else 'ies'}"
                    f"  ·  Advances {self._money(total_advance)}"
                    f"  ·  Repaid {self._money(total_repaid)}"
                ),
                style="Hint.TLabel",
            ).pack(side="left")
        else:
            ttk.Label(
                footer,
                text=(
                    "No ledger entries yet. Advances, repayments and adjustments will "
                    "appear here."
                ),
                style="Hint.TLabel",
            ).pack(side="left")

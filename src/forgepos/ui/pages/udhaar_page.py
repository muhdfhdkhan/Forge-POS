"""Udhaar page: customer credit accounts and employee advance ledgers."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from forgepos.core.errors import ForgeError
from forgepos.core.money import format_amount
from forgepos.modules.udhaar import (
    CUSTOMER_ENTRY_LABELS,
    EMPLOYEE_ENTRY_LABELS,
    PAYMENT_METHOD_LABELS,
    CustomerAccount,
    EmployeeAccount,
)
from forgepos.ui.pages.base import BasePage
from forgepos.ui.pages.common import parse_money, short_datetime
from forgepos.ui.theme import COLORS, ui_font
from forgepos.ui.widgets import ModalDialog

# label -> code
CUSTOMER_METHODS: dict[str, str] = {label: code for code, label in PAYMENT_METHOD_LABELS.items()}
ADVANCE_SOURCES: dict[str, str] = {"Cash": "cash", "Bank": "bank"}


# ---------------------------------------------------------------------------
# Customer dialogs
# ---------------------------------------------------------------------------
class CustomerPaymentDialog(ModalDialog):
    """Receive money from a customer against their udhaar balance."""

    def __init__(self, parent: tk.Misc, *, services, user, account: CustomerAccount, symbol: str) -> None:
        self._services = services
        self._user = user
        self._account = account
        self._symbol = symbol
        self.amount_var = tk.StringVar(value=format_amount(account.balance_paisa))
        self.method_var = tk.StringVar(value="Cash")
        self.reference_var = tk.StringVar()
        self.note_var = tk.StringVar()
        super().__init__(
            parent,
            f"Receive Payment — {account.name}",
            width=520,
            save_text="Receive Payment",
            subtitle=(
                "Cash payments increase the open register drawer. The payment reduces this "
                "customer's udhaar balance and is recorded in the ledger."
            ),
        )

    def build(self, body: ttk.Frame) -> None:
        from forgepos.core.money import format_money

        body.columnconfigure(1, weight=1)
        summary = ttk.Frame(body, style="SoftCard.TFrame", padding=(12, 8))
        summary.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        tk.Label(
            summary,
            text=f"{self._account.name}  ·  Outstanding udhaar {format_money(self._account.balance_paisa, self._symbol)}",
            bg=COLORS["soft"],
            fg=COLORS["text"],
            font=ui_font(10, "bold"),
            anchor="w",
        ).pack(fill="x")
        rows = (
            ("Amount received", "amount"),
            ("Method", "method"),
            ("Reference", "reference"),
            ("Note", "note"),
        )
        entries: list[ttk.Entry] = []
        for index, (label, key) in enumerate(rows, start=1):
            ttk.Label(body, text=label, style="Field.TLabel").grid(
                row=index, column=0, sticky="w", padx=(0, 12), pady=(0, 7)
            )
            if key == "method":
                widget: tk.Misc = ttk.Combobox(
                    body,
                    textvariable=self.method_var,
                    values=tuple(CUSTOMER_METHODS),
                    state="readonly",
                    style="Form.TCombobox",
                    width=18,
                )
                widget.grid(row=index, column=1, sticky="w", pady=(0, 7))
                continue
            variable = {
                "amount": self.amount_var,
                "reference": self.reference_var,
                "note": self.note_var,
            }[key]
            widget = ttk.Entry(body, textvariable=variable, style="Form.TEntry")
            widget.grid(row=index, column=1, sticky="ew", pady=(0, 7))
            widget.bind("<Return>", lambda _event: self.submit())
            entries.append(widget)
        if entries:
            self.focus_first(entries[0])

    def on_save(self) -> object:
        amount = parse_money(self.amount_var.get(), "the payment amount")
        return self._services.udhaar.receive_customer_payment(
            self._user,
            self._account.id,
            amount,
            method=CUSTOMER_METHODS.get(self.method_var.get(), "cash"),
            reference=self.reference_var.get(),
            note=self.note_var.get(),
        )


class CustomerAdjustDialog(ModalDialog):
    """Apply a signed correction to a customer's udhaar balance."""

    def __init__(self, parent: tk.Misc, *, services, user, account: CustomerAccount, symbol: str) -> None:
        self._services = services
        self._user = user
        self._account = account
        self._symbol = symbol
        self.direction_var = tk.StringVar(value="add")
        self.amount_var = tk.StringVar()
        self.reason_var = tk.StringVar()
        super().__init__(
            parent,
            f"Adjust Udhaar — {account.name}",
            width=540,
            save_text="Apply Adjustment",
            subtitle=(
                "Adjustments correct the ledger without cash movement — for example a written-off "
                "balance or a correction after a counting mistake. A reason is required."
            ),
        )

    def build(self, body: ttk.Frame) -> None:
        from forgepos.core.money import format_money

        body.columnconfigure(0, weight=1)
        tk.Label(
            body,
            text=f"Current outstanding udhaar: {format_money(self._account.balance_paisa, self._symbol)}",
            bg=COLORS["workspace"],
            fg=COLORS["text"],
            font=ui_font(10, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        choice = ttk.Frame(body, style="Form.TFrame")
        choice.pack(fill="x", pady=(0, 8))
        for value, label in (("add", "Add to udhaar (+)"), ("reduce", "Reduce udhaar (-)")):
            tk.Radiobutton(
                choice,
                text=label,
                value=value,
                variable=self.direction_var,
                bg=COLORS["workspace"],
                activebackground=COLORS["workspace"],
                selectcolor=COLORS["workspace"],
                fg=COLORS["text"],
                activeforeground=COLORS["text"],
                font=ui_font(10),
                highlightthickness=0,
                bd=0,
                cursor="hand2",
            ).pack(side="left", padx=(0, 18))

        ttk.Label(body, text="Amount", style="Field.TLabel").pack(anchor="w")
        amount_entry = ttk.Entry(body, textvariable=self.amount_var, style="Form.TEntry")
        amount_entry.pack(fill="x", pady=(3, 8))
        ttk.Label(body, text="Reason", style="Field.TLabel").pack(anchor="w")
        reason_entry = ttk.Entry(body, textvariable=self.reason_var, style="Form.TEntry")
        reason_entry.pack(fill="x", pady=(3, 4))
        for entry in (amount_entry, reason_entry):
            entry.bind("<Return>", lambda _event: self.submit())
        self.focus_first(amount_entry)

    def on_save(self) -> object:
        amount = parse_money(self.amount_var.get(), "the adjustment amount")
        signed = amount if self.direction_var.get() == "add" else -amount
        return self._services.udhaar.adjust_customer_balance(
            self._user, self._account.id, signed, self.reason_var.get()
        )


# ---------------------------------------------------------------------------
# Employee dialogs
# ---------------------------------------------------------------------------
class EmployeeAdvanceDialog(ModalDialog):
    """Give a staff member an advance (increases what they owe the business)."""

    def __init__(self, parent: tk.Misc, *, services, user, account: EmployeeAccount, symbol: str) -> None:
        self._services = services
        self._user = user
        self._account = account
        self._symbol = symbol
        self.amount_var = tk.StringVar()
        self.paid_from_var = tk.StringVar(value="Cash")
        self.reason_var = tk.StringVar()
        self.reference_var = tk.StringVar()
        super().__init__(
            parent,
            f"Record Advance — {account.full_name}",
            width=520,
            save_text="Record Advance",
            subtitle=(
                "Cash advances are paid from the open register shift and reduce expected drawer "
                "cash. The amount is added to the employee's outstanding advance."
            ),
        )

    def build(self, body: ttk.Frame) -> None:
        from forgepos.core.money import format_money

        body.columnconfigure(1, weight=1)
        tk.Label(
            body,
            text=f"{self._account.full_name}  ·  Outstanding advance {format_money(self._account.advance_balance_paisa, self._symbol)}",
            bg=COLORS["workspace"],
            fg=COLORS["text"],
            font=ui_font(10, "bold"),
            anchor="w",
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        rows = (
            ("Advance amount", "amount"),
            ("Paid from", "paid"),
            ("Reason", "reason"),
            ("Reference", "reference"),
        )
        entries: list[ttk.Entry] = []
        for index, (label, key) in enumerate(rows, start=1):
            ttk.Label(body, text=label, style="Field.TLabel").grid(
                row=index, column=0, sticky="w", padx=(0, 12), pady=(0, 7)
            )
            if key == "paid":
                ttk.Combobox(
                    body,
                    textvariable=self.paid_from_var,
                    values=tuple(ADVANCE_SOURCES),
                    state="readonly",
                    style="Form.TCombobox",
                    width=16,
                ).grid(row=index, column=1, sticky="w", pady=(0, 7))
                continue
            variable = {
                "amount": self.amount_var,
                "reason": self.reason_var,
                "reference": self.reference_var,
            }[key]
            entry = ttk.Entry(body, textvariable=variable, style="Form.TEntry")
            entry.grid(row=index, column=1, sticky="ew", pady=(0, 7))
            entry.bind("<Return>", lambda _event: self.submit())
            entries.append(entry)
        if entries:
            self.focus_first(entries[0])

    def on_save(self) -> object:
        amount = parse_money(self.amount_var.get(), "the advance amount")
        return self._services.udhaar.record_employee_advance(
            self._user,
            self._account.id,
            amount,
            reason=self.reason_var.get(),
            paid_from=ADVANCE_SOURCES.get(self.paid_from_var.get(), "cash"),
            reference=self.reference_var.get(),
        )


class EmployeeRepaymentDialog(ModalDialog):
    """Record a staff member repaying part or all of their advance."""

    def __init__(self, parent: tk.Misc, *, services, user, account: EmployeeAccount, symbol: str) -> None:
        self._services = services
        self._user = user
        self._account = account
        self._symbol = symbol
        self.amount_var = tk.StringVar(value=format_amount(account.advance_balance_paisa))
        self.method_var = tk.StringVar(value="Cash")
        self.reason_var = tk.StringVar()
        self.reference_var = tk.StringVar()
        super().__init__(
            parent,
            f"Record Repayment — {account.full_name}",
            width=520,
            save_text="Record Repayment",
            subtitle=(
                "Cash repayments increase the open register drawer. The repayment reduces the "
                "outstanding advance and is recorded in the ledger."
            ),
        )

    def build(self, body: ttk.Frame) -> None:
        from forgepos.core.money import format_money

        body.columnconfigure(1, weight=1)
        tk.Label(
            body,
            text=f"{self._account.full_name}  ·  Outstanding advance {format_money(self._account.advance_balance_paisa, self._symbol)}",
            bg=COLORS["workspace"],
            fg=COLORS["text"],
            font=ui_font(10, "bold"),
            anchor="w",
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        rows = (
            ("Amount received", "amount"),
            ("Method", "method"),
            ("Note (optional)", "reason"),
            ("Reference", "reference"),
        )
        entries: list[ttk.Entry] = []
        for index, (label, key) in enumerate(rows, start=1):
            ttk.Label(body, text=label, style="Field.TLabel").grid(
                row=index, column=0, sticky="w", padx=(0, 12), pady=(0, 7)
            )
            if key == "method":
                ttk.Combobox(
                    body,
                    textvariable=self.method_var,
                    values=tuple(CUSTOMER_METHODS),
                    state="readonly",
                    style="Form.TCombobox",
                    width=16,
                ).grid(row=index, column=1, sticky="w", pady=(0, 7))
                continue
            variable = {
                "amount": self.amount_var,
                "reason": self.reason_var,
                "reference": self.reference_var,
            }[key]
            entry = ttk.Entry(body, textvariable=variable, style="Form.TEntry")
            entry.grid(row=index, column=1, sticky="ew", pady=(0, 7))
            entry.bind("<Return>", lambda _event: self.submit())
            entries.append(entry)
        if entries:
            self.focus_first(entries[0])

    def on_save(self) -> object:
        amount = parse_money(self.amount_var.get(), "the repayment amount")
        return self._services.udhaar.record_employee_repayment(
            self._user,
            self._account.id,
            amount,
            method=CUSTOMER_METHODS.get(self.method_var.get(), "cash"),
            reason=self.reason_var.get(),
            reference=self.reference_var.get(),
        )


class EmployeeAdjustDialog(ModalDialog):
    """Apply a signed correction to an employee's advance balance."""

    def __init__(self, parent: tk.Misc, *, services, user, account: EmployeeAccount, symbol: str) -> None:
        self._services = services
        self._user = user
        self._account = account
        self._symbol = symbol
        self.direction_var = tk.StringVar(value="add")
        self.amount_var = tk.StringVar()
        self.reason_var = tk.StringVar()
        super().__init__(
            parent,
            f"Adjust Advance — {account.full_name}",
            width=540,
            save_text="Apply Adjustment",
            subtitle=(
                "Adjustments correct the advance ledger without cash movement. A reason is "
                "required and the balance can never go below zero."
            ),
        )

    def build(self, body: ttk.Frame) -> None:
        from forgepos.core.money import format_money

        body.columnconfigure(0, weight=1)
        tk.Label(
            body,
            text=f"Current outstanding advance: {format_money(self._account.advance_balance_paisa, self._symbol)}",
            bg=COLORS["workspace"],
            fg=COLORS["text"],
            font=ui_font(10, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 8))
        choice = ttk.Frame(body, style="Form.TFrame")
        choice.pack(fill="x", pady=(0, 8))
        for value, label in (("add", "Increase advance (+)"), ("reduce", "Reduce advance (-)")):
            tk.Radiobutton(
                choice,
                text=label,
                value=value,
                variable=self.direction_var,
                bg=COLORS["workspace"],
                activebackground=COLORS["workspace"],
                selectcolor=COLORS["workspace"],
                fg=COLORS["text"],
                activeforeground=COLORS["text"],
                font=ui_font(10),
                highlightthickness=0,
                bd=0,
                cursor="hand2",
            ).pack(side="left", padx=(0, 18))
        ttk.Label(body, text="Amount", style="Field.TLabel").pack(anchor="w")
        amount_entry = ttk.Entry(body, textvariable=self.amount_var, style="Form.TEntry")
        amount_entry.pack(fill="x", pady=(3, 8))
        ttk.Label(body, text="Reason", style="Field.TLabel").pack(anchor="w")
        reason_entry = ttk.Entry(body, textvariable=self.reason_var, style="Form.TEntry")
        reason_entry.pack(fill="x", pady=(3, 4))
        for entry in (amount_entry, reason_entry):
            entry.bind("<Return>", lambda _event: self.submit())
        self.focus_first(amount_entry)

    def on_save(self) -> object:
        amount = parse_money(self.amount_var.get(), "the adjustment amount")
        signed = amount if self.direction_var.get() == "add" else -amount
        return self._services.udhaar.adjust_employee_advance(
            self._user, self._account.id, signed, self.reason_var.get()
        )


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------
class UdhaarPage(BasePage):
    def build(self, **_: object) -> None:
        self._tab_buttons: dict[str, ttk.Button] = {}
        self._customers: dict[int, CustomerAccount] = {}
        self._employees: dict[int, EmployeeAccount] = {}
        self._selected_customer_id: int | None = None
        self._selected_employee_id: int | None = None

        head = ttk.Frame(self, style="App.TFrame")
        head.pack(fill="x", padx=16, pady=(12, 8))
        titles = ttk.Frame(head, style="App.TFrame")
        titles.pack(side="left")
        ttk.Label(titles, text="Udhaar", style="PageTitle.TLabel").pack(anchor="w")
        ttk.Label(
            titles,
            text="Customer credit accounts and staff advance ledgers, with payments, repayments and adjustments.",
            style="PageSub.TLabel",
        ).pack(anchor="w", pady=(1, 0))
        tabs = ttk.Frame(head, style="App.TFrame")
        tabs.pack(side="right")
        for key, label in (("customers", "Customer Udhaar"), ("employees", "Employee Advances")):
            button = ttk.Button(
                tabs,
                text=label,
                style="SmallGhost.TButton",
                command=lambda target=key: self._show_tab(target),
                cursor="hand2",
            )
            button.pack(side="left", padx=(0, 6))
            self._tab_buttons[key] = button
        self._holder = ttk.Frame(self, style="App.TFrame")
        self._holder.pack(fill="both", expand=True, padx=16, pady=(0, 12))
        self._show_tab("customers")

    # -------------------------------------------------------------------- tabs
    def _show_tab(self, name: str) -> None:
        for key, button in self._tab_buttons.items():
            button.configure(style="SmallPrimary.TButton" if key == name else "SmallGhost.TButton")
        for child in self._holder.winfo_children():
            child.destroy()
        if name == "customers":
            self._build_customers()
        else:
            self._build_employees()

    def _two_panel(self, parent: ttk.Frame) -> tuple[ttk.Frame, ttk.Frame]:
        parent.columnconfigure(0, weight=5, uniform="udhaar")
        parent.columnconfigure(1, weight=7, uniform="udhaar")
        parent.rowconfigure(0, weight=1)
        left = self.card(parent, padding=(12, 9))
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        right = self.card(parent, padding=(12, 9))
        right.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        return left, right

    @staticmethod
    def _panel_heading(card: ttk.Frame, title_var: tk.StringVar, sub_var: tk.StringVar) -> None:
        tk.Label(
            card,
            textvariable=title_var,
            bg=COLORS["workspace"],
            fg=COLORS["text"],
            font=ui_font(13, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            card,
            textvariable=sub_var,
            bg=COLORS["workspace"],
            fg=COLORS["muted"],
            font=ui_font(9),
            anchor="w",
        ).pack(fill="x", pady=(1, 8))

    # -------------------------------------------------------- customers tab
    def _build_customers(self) -> None:
        self._c_search_var = tk.StringVar()
        self._c_balance_only_var = tk.BooleanVar(value=False)
        self._c_include_inactive_var = tk.BooleanVar(value=True)
        self._c_summary_var = tk.StringVar(value="")
        self._c_title_var = tk.StringVar(value="Select a customer")
        self._c_sub_var = tk.StringVar(
            value="Choose a customer on the left to view their credit ledger."
        )

        left, right = self._two_panel(self._holder)

        # ---- left: accounts list -------------------------------------------
        toolbar = ttk.Frame(left, style="Card.TFrame")
        toolbar.pack(fill="x")
        toolbar.columnconfigure(0, weight=1)
        search = ttk.Entry(toolbar, textvariable=self._c_search_var, style="Form.TEntry")
        search.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        search.bind("<Return>", lambda _event: self._load_customers())
        ttk.Button(
            toolbar, text="Search", style="SmallPrimary.TButton", command=self._load_customers, cursor="hand2"
        ).grid(row=0, column=1)
        opts = ttk.Frame(left, style="Card.TFrame")
        opts.pack(fill="x", pady=(6, 6))
        ttk.Checkbutton(
            opts,
            text="Only with outstanding udhaar",
            variable=self._c_balance_only_var,
            style="Form.TCheckbutton",
            command=self._load_customers,
        ).pack(side="left")
        ttk.Checkbutton(
            opts,
            text="Include inactive",
            variable=self._c_include_inactive_var,
            style="Form.TCheckbutton",
            command=self._load_customers,
        ).pack(side="left", padx=(12, 0))
        tk.Label(
            left,
            textvariable=self._c_summary_var,
            bg=COLORS["workspace"],
            fg=COLORS["muted"],
            font=ui_font(9),
            anchor="w",
        ).pack(fill="x", pady=(0, 5))

        wrap, self._c_tree = self.make_tree(
            left,
            ("name", "phone", "balance"),
            {"name": "Customer", "phone": "Phone", "balance": "Udhaar Balance"},
            {"name": 170, "phone": 115, "balance": 115},
            anchors={"balance": "e"},
            stretch={"name": True},
            height=14,
        )
        wrap.pack(fill="both", expand=True)
        self._c_tree.tag_configure("owes", foreground=COLORS["occupied_text"])
        self._c_tree.tag_configure("inactive", foreground=COLORS["muted"])
        self._c_tree.bind("<<TreeviewSelect>>", lambda _event: self._on_customer_selected())

        actions = ttk.Frame(left, style="Card.TFrame")
        actions.pack(fill="x", pady=(8, 0))
        ttk.Button(
            actions,
            text="Receive Payment",
            style="SmallPrimary.TButton",
            command=self._receive_payment,
            cursor="hand2",
        ).pack(side="left")
        ttk.Button(
            actions,
            text="Adjust Balance",
            style="SmallGhost.TButton",
            command=self._adjust_customer,
            cursor="hand2",
        ).pack(side="left", padx=(6, 0))

        # ---- right: ledger -------------------------------------------------
        self._panel_heading(right, self._c_title_var, self._c_sub_var)
        ledger_wrap, self._c_ledger = self.make_tree(
            right,
            ("date", "type", "debit", "credit", "balance", "note", "by"),
            {
                "date": "Date",
                "type": "Entry",
                "debit": "Added (+)",
                "credit": "Paid (-)",
                "balance": "Balance",
                "note": "Note",
                "by": "By",
            },
            {
                "date": 110,
                "type": 115,
                "debit": 85,
                "credit": 85,
                "balance": 90,
                "note": 180,
                "by": 80,
            },
            anchors={"debit": "e", "credit": "e", "balance": "e"},
            stretch={"note": True},
            height=16,
        )
        ledger_wrap.pack(fill="both", expand=True)
        ttk.Label(
            right,
            text="Credit sales and positive adjustments add to udhaar; payments and reopened sales reduce it.",
            style="Hint.TLabel",
            wraplength=560,
            justify="left",
        ).pack(anchor="w", pady=(8, 0))

        self._load_customers()

    def _load_customers(self) -> None:
        try:
            accounts = self.services.udhaar.list_customer_accounts(
                self.user,
                search=self._c_search_var.get().strip() or None,
                include_inactive=self._c_include_inactive_var.get(),
                only_with_balance=self._c_balance_only_var.get(),
            )
        except (ForgeError, ValueError) as exc:
            self._c_summary_var.set(str(exc))
            return
        self._customers = {account.id: account for account in accounts}
        self._c_tree.delete(*self._c_tree.get_children())
        for index, account in enumerate(accounts):
            tags: tuple[str, ...] = ("odd",) if index % 2 else ()
            if account.balance_paisa > 0:
                tags += ("owes",)
            if not account.is_active:
                tags += ("inactive",)
            self._c_tree.insert(
                "",
                "end",
                iid=str(account.id),
                values=(account.name, account.phone or "—", self.money(account.balance_paisa)),
                tags=tags,
            )
        total = sum(account.balance_paisa for account in accounts)
        owing = sum(1 for account in accounts if account.balance_paisa > 0)
        self._c_summary_var.set(
            f"{len(accounts)} account(s)  ·  {owing} with balance  ·  Total outstanding {self.money(total)}"
        )
        # Restore the previous selection when possible; otherwise select the first row.
        keep = self._selected_customer_id
        if keep is not None and self._c_tree.exists(str(keep)):
            self._c_tree.selection_set(str(keep))
            self._on_customer_selected()
        elif accounts:
            first = str(accounts[0].id)
            self._c_tree.selection_set(first)
            self._on_customer_selected()
        else:
            self._selected_customer_id = None
            self._c_title_var.set("No customer accounts")
            self._c_sub_var.set("Add customers or clear the search to see udhaar accounts.")
            self._c_ledger.delete(*self._c_ledger.get_children())

    def _on_customer_selected(self) -> None:
        selection = self._c_tree.selection()
        if not selection:
            return
        account = self._customers.get(int(selection[0]))
        if account is None:
            return
        self._selected_customer_id = account.id
        self._c_title_var.set(account.name)
        phone = account.phone or "No phone number"
        state = "" if account.is_active else "  ·  Inactive"
        self._c_sub_var.set(
            f"{phone}{state}  ·  Outstanding udhaar {self.money(account.balance_paisa)}"
        )
        try:
            entries = self.services.udhaar.get_customer_ledger(self.user, account.id)
        except (ForgeError, ValueError) as exc:
            self.show_error(exc)
            return
        self._c_ledger.delete(*self._c_ledger.get_children())
        for index, entry in enumerate(entries):
            tags: tuple[str, ...] = ("odd",) if index % 2 else ()
            self._c_ledger.insert(
                "",
                "end",
                values=(
                    short_datetime(entry.created_at),
                    CUSTOMER_ENTRY_LABELS.get(entry.entry_type, entry.entry_type),
                    self.money(entry.debit_paisa) if entry.debit_paisa else "—",
                    self.money(entry.credit_paisa) if entry.credit_paisa else "—",
                    self.money(entry.balance_after_paisa),
                    entry.note or "—",
                    entry.created_by_name or "—",
                ),
                tags=tags,
            )

    def _selected_customer(self) -> CustomerAccount | None:
        account = (
            self._customers.get(self._selected_customer_id)
            if self._selected_customer_id is not None
            else None
        )
        if account is None:
            self.show_error(ForgeError("Select a customer account first."))
        return account

    def _receive_payment(self) -> None:
        account = self._selected_customer()
        if account is None:
            return
        entry = CustomerPaymentDialog.show(
            self,
            services=self.services,
            user=self.user,
            account=account,
            symbol=self.symbol,
        )
        if entry is not None:
            self._load_customers()

    def _adjust_customer(self) -> None:
        account = self._selected_customer()
        if account is None:
            return
        entry = CustomerAdjustDialog.show(
            self,
            services=self.services,
            user=self.user,
            account=account,
            symbol=self.symbol,
        )
        if entry is not None:
            self._load_customers()

    # -------------------------------------------------------- employees tab
    def _build_employees(self) -> None:
        self._e_search_var = tk.StringVar()
        self._e_balance_only_var = tk.BooleanVar(value=False)
        self._e_include_inactive_var = tk.BooleanVar(value=True)
        self._e_summary_var = tk.StringVar(value="")
        self._e_title_var = tk.StringVar(value="Select an employee")
        self._e_sub_var = tk.StringVar(
            value="Choose a staff account on the left to view their advance ledger."
        )

        left, right = self._two_panel(self._holder)

        toolbar = ttk.Frame(left, style="Card.TFrame")
        toolbar.pack(fill="x")
        toolbar.columnconfigure(0, weight=1)
        search = ttk.Entry(toolbar, textvariable=self._e_search_var, style="Form.TEntry")
        search.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        search.bind("<Return>", lambda _event: self._load_employees())
        ttk.Button(
            toolbar, text="Search", style="SmallPrimary.TButton", command=self._load_employees, cursor="hand2"
        ).grid(row=0, column=1)
        opts = ttk.Frame(left, style="Card.TFrame")
        opts.pack(fill="x", pady=(6, 6))
        ttk.Checkbutton(
            opts,
            text="Only with outstanding advance",
            variable=self._e_balance_only_var,
            style="Form.TCheckbutton",
            command=self._load_employees,
        ).pack(side="left")
        ttk.Checkbutton(
            opts,
            text="Include inactive",
            variable=self._e_include_inactive_var,
            style="Form.TCheckbutton",
            command=self._load_employees,
        ).pack(side="left", padx=(12, 0))
        tk.Label(
            left,
            textvariable=self._e_summary_var,
            bg=COLORS["workspace"],
            fg=COLORS["muted"],
            font=ui_font(9),
            anchor="w",
        ).pack(fill="x", pady=(0, 5))

        wrap, self._e_tree = self.make_tree(
            left,
            ("name", "username", "role", "balance"),
            {"name": "Employee", "username": "Username", "role": "Role", "balance": "Advance"},
            {"name": 140, "username": 85, "role": 85, "balance": 100},
            anchors={"balance": "e"},
            stretch={"name": True},
            height=14,
        )
        wrap.pack(fill="both", expand=True)
        self._e_tree.tag_configure("owes", foreground=COLORS["occupied_text"])
        self._e_tree.tag_configure("inactive", foreground=COLORS["muted"])
        self._e_tree.bind("<<TreeviewSelect>>", lambda _event: self._on_employee_selected())

        actions = ttk.Frame(left, style="Card.TFrame")
        actions.pack(fill="x", pady=(8, 0))
        ttk.Button(
            actions,
            text="Record Advance",
            style="SmallPrimary.TButton",
            command=self._record_advance,
            cursor="hand2",
        ).pack(side="left")
        ttk.Button(
            actions,
            text="Record Repayment",
            style="SmallGhost.TButton",
            command=self._record_repayment,
            cursor="hand2",
        ).pack(side="left", padx=(6, 0))
        ttk.Button(
            actions,
            text="Adjust",
            style="SmallGhost.TButton",
            command=self._adjust_employee,
            cursor="hand2",
        ).pack(side="left", padx=(6, 0))

        self._panel_heading(right, self._e_title_var, self._e_sub_var)
        ledger_wrap, self._e_ledger = self.make_tree(
            right,
            ("date", "type", "debit", "credit", "balance", "note", "by"),
            {
                "date": "Date",
                "type": "Entry",
                "debit": "Advance (+)",
                "credit": "Repaid (-)",
                "balance": "Balance",
                "note": "Note",
                "by": "By",
            },
            {
                "date": 110,
                "type": 120,
                "debit": 90,
                "credit": 85,
                "balance": 90,
                "note": 170,
                "by": 80,
            },
            anchors={"debit": "e", "credit": "e", "balance": "e"},
            stretch={"note": True},
            height=16,
        )
        ledger_wrap.pack(fill="both", expand=True)
        ttk.Label(
            right,
            text="Advances increase what the employee owes the business; repayments and reductions lower it.",
            style="Hint.TLabel",
            wraplength=560,
            justify="left",
        ).pack(anchor="w", pady=(8, 0))

        self._load_employees()

    def _load_employees(self) -> None:
        try:
            accounts = self.services.udhaar.list_employee_accounts(
                self.user,
                search=self._e_search_var.get().strip() or None,
                include_inactive=self._e_include_inactive_var.get(),
                only_with_balance=self._e_balance_only_var.get(),
            )
        except (ForgeError, ValueError) as exc:
            self._e_summary_var.set(str(exc))
            return
        self._employees = {account.id: account for account in accounts}
        self._e_tree.delete(*self._e_tree.get_children())
        for index, account in enumerate(accounts):
            tags: tuple[str, ...] = ("odd",) if index % 2 else ()
            if account.advance_balance_paisa > 0:
                tags += ("owes",)
            if not account.is_active:
                tags += ("inactive",)
            self._e_tree.insert(
                "",
                "end",
                iid=str(account.id),
                values=(
                    account.full_name,
                    account.username,
                    account.role_label,
                    self.money(account.advance_balance_paisa),
                ),
                tags=tags,
            )
        total = sum(account.advance_balance_paisa for account in accounts)
        owing = sum(1 for account in accounts if account.advance_balance_paisa > 0)
        self._e_summary_var.set(
            f"{len(accounts)} staff account(s)  ·  {owing} with advance  ·  Total outstanding {self.money(total)}"
        )
        keep = self._selected_employee_id
        if keep is not None and self._e_tree.exists(str(keep)):
            self._e_tree.selection_set(str(keep))
            self._on_employee_selected()
        elif accounts:
            first = str(accounts[0].id)
            self._e_tree.selection_set(first)
            self._on_employee_selected()
        else:
            self._selected_employee_id = None
            self._e_title_var.set("No staff accounts")
            self._e_sub_var.set("Adjust the search or add staff accounts from Users & Roles.")
            self._e_ledger.delete(*self._e_ledger.get_children())

    def _on_employee_selected(self) -> None:
        selection = self._e_tree.selection()
        if not selection:
            return
        account = self._employees.get(int(selection[0]))
        if account is None:
            return
        self._selected_employee_id = account.id
        self._e_title_var.set(account.full_name)
        state = "" if account.is_active else "  ·  Inactive"
        self._e_sub_var.set(
            f"{account.role_label}  ·  @{account.username}{state}  ·  Outstanding advance {self.money(account.advance_balance_paisa)}"
        )
        try:
            entries = self.services.udhaar.get_employee_ledger(self.user, account.id)
        except (ForgeError, ValueError) as exc:
            self.show_error(exc)
            return
        self._e_ledger.delete(*self._e_ledger.get_children())
        for index, entry in enumerate(entries):
            tags: tuple[str, ...] = ("odd",) if index % 2 else ()
            self._e_ledger.insert(
                "",
                "end",
                values=(
                    short_datetime(entry.created_at),
                    EMPLOYEE_ENTRY_LABELS.get(entry.entry_type, entry.entry_type),
                    self.money(entry.debit_paisa) if entry.debit_paisa else "—",
                    self.money(entry.credit_paisa) if entry.credit_paisa else "—",
                    self.money(entry.balance_after_paisa),
                    entry.note or "—",
                    entry.created_by_name or "—",
                ),
                tags=tags,
            )

    def _selected_employee(self) -> EmployeeAccount | None:
        account = (
            self._employees.get(self._selected_employee_id)
            if self._selected_employee_id is not None
            else None
        )
        if account is None:
            self.show_error(ForgeError("Select a staff account first."))
        return account

    def _record_advance(self) -> None:
        account = self._selected_employee()
        if account is None:
            return
        entry = EmployeeAdvanceDialog.show(
            self, services=self.services, user=self.user, account=account, symbol=self.symbol
        )
        if entry is not None:
            self._load_employees()

    def _record_repayment(self) -> None:
        account = self._selected_employee()
        if account is None:
            return
        entry = EmployeeRepaymentDialog.show(
            self, services=self.services, user=self.user, account=account, symbol=self.symbol
        )
        if entry is not None:
            self._load_employees()

    def _adjust_employee(self) -> None:
        account = self._selected_employee()
        if account is None:
            return
        entry = EmployeeAdjustDialog.show(
            self, services=self.services, user=self.user, account=account, symbol=self.symbol
        )
        if entry is not None:
            self._load_employees()

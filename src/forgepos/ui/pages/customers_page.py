"""Customers page: registered customers, contact details and credit balances."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from forgepos.core.errors import ForgeError
from forgepos.modules.customers import Customer
from forgepos.ui.pages.base import BasePage
from forgepos.ui.theme import COLORS
from forgepos.ui.widgets import CustomerLedgerDialog, ModalDialog


class CustomerDialog(ModalDialog):
    def __init__(self, parent: tk.Misc, *, services, user, customer: Customer | None = None) -> None:
        self._services = services
        self._user = user
        self._customer = customer
        self.name_var = tk.StringVar(value=customer.name if customer else "")
        self.phone_var = tk.StringVar(value=customer.phone if customer else "")
        self.address_var = tk.StringVar(value=customer.address if customer else "")
        self.notes_var = tk.StringVar(value=customer.notes if customer else "")
        super().__init__(
            parent,
            "Edit Customer" if customer else "Add Customer",
            width=520,
            save_text="Save Customer",
            subtitle=(
                "Registered customers can use credit (udhaar) and receive delivery orders. "
                "Phone and address are filled in automatically on the POS screen."
            ),
        )

    def build(self, body: ttk.Frame) -> None:
        body.columnconfigure(0, weight=1)
        entries: list[ttk.Entry] = []
        for index, (label, variable) in enumerate(
            (
                ("Customer name", self.name_var),
                ("Phone number", self.phone_var),
                ("Delivery address", self.address_var),
                ("Notes (optional)", self.notes_var),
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
        values = {
            "name": self.name_var.get(),
            "phone": self.phone_var.get(),
            "address": self.address_var.get(),
            "notes": self.notes_var.get(),
        }
        if self._customer is None:
            return self._services.customers.create_customer(self._user, **values)
        return self._services.customers.update_customer(self._user, self._customer.id, **values)


class CustomersPage(BasePage):
    def build(self, **_: object) -> None:
        self._customers: dict[int, Customer] = {}
        self.search_var = tk.StringVar()
        self.include_inactive_var = tk.BooleanVar(value=False)

        head = ttk.Frame(self, style="App.TFrame")
        head.pack(fill="x", padx=16, pady=(12, 8))
        titles = ttk.Frame(head, style="App.TFrame")
        titles.pack(side="left")
        ttk.Label(titles, text="Customers", style="PageTitle.TLabel").pack(anchor="w")
        ttk.Label(
            titles,
            text="Registered customers and their credit (udhaar) balances. The Walk-in Customer is built in.",
            style="PageSub.TLabel",
        ).pack(anchor="w", pady=(1, 0))

        toolbar_card = self.card(self, padding=(12, 8))
        toolbar_card.pack(fill="x", padx=16)
        toolbar = ttk.Frame(toolbar_card, style="Card.TFrame")
        toolbar.pack(fill="x")
        ttk.Label(toolbar, text="Search", style="CardText.TLabel").pack(side="left", padx=(0, 5))
        ttk.Entry(toolbar, textvariable=self.search_var, style="Form.TEntry", width=28).pack(side="left")
        ttk.Checkbutton(
            toolbar,
            text="Show inactive",
            variable=self.include_inactive_var,
            style="Form.TCheckbutton",
            command=self._load,
        ).pack(side="left", padx=(12, 0))
        ttk.Button(
            toolbar, text="Delete", style="SmallDanger.TButton", command=self._delete_customer, cursor="hand2"
        ).pack(side="right")
        ttk.Button(
            toolbar, text="Edit", style="SmallGhost.TButton", command=self._edit_customer, cursor="hand2"
        ).pack(side="right", padx=(0, 6))
        ttk.Button(
            toolbar, text="Add Customer", style="SmallPrimary.TButton", command=self._add_customer, cursor="hand2"
        ).pack(side="right", padx=(0, 6))
        ttk.Button(
            toolbar, text="View Ledger", style="SmallGhost.TButton", command=self._view_ledger, cursor="hand2"
        ).pack(side="right", padx=(0, 6))

        table_card = self.card(self, padding=(12, 9))
        table_card.pack(fill="both", expand=True, padx=16, pady=(10, 12))
        wrap, self._tree = self.make_tree(
            table_card,
            ("name", "phone", "address", "balance", "status"),
            {
                "name": "Customer",
                "phone": "Phone",
                "address": "Address",
                "balance": "Credit Balance",
                "status": "Status",
            },
            {"name": 190, "phone": 125, "address": 300, "balance": 120, "status": 90},
            anchors={"balance": "e"},
            stretch={"name": True, "address": True},
            height=16,
        )
        wrap.pack(fill="both", expand=True, pady=(0, 6))
        self._tree.tag_configure("muted", foreground=COLORS["muted"])
        self._tree.bind("<Double-1>", lambda _event: self._edit_customer())
        self._tree.bind("<Return>", lambda _event: self._edit_customer())

        ttk.Label(
            table_card,
            text="Credit balances grow when a sale is settled partly or fully on udhaar. Accounts with sales history are deactivated, not deleted.",
            style="CardText.TLabel",
        ).pack(anchor="w")

        self.search_var.trace_add("write", lambda *_: self._load())
        self._load()

    # ------------------------------------------------------------------ data
    def _load(self, select_id: int | None = None) -> None:
        try:
            customers = self.services.customers.list_customers(
                search=self.search_var.get().strip() or None,
                include_inactive=self.include_inactive_var.get(),
            )
        except ForgeError as exc:
            self.show_error(exc)
            return
        self._customers = {customer.id: customer for customer in customers}
        self._tree.delete(*self._tree.get_children())
        for index, customer in enumerate(customers):
            if customer.is_default:
                status = "Walk-in"
            elif customer.is_active:
                status = "Active"
            else:
                status = "Inactive"
            tags: tuple[str, ...] = ("odd",) if index % 2 else ()
            if not customer.is_active:
                tags += ("muted",)
            self._tree.insert(
                "",
                "end",
                iid=str(customer.id),
                values=(
                    customer.name + ("  (built-in)" if customer.is_default else ""),
                    customer.phone or "—",
                    customer.address or "—",
                    self.money(customer.balance_paisa),
                    status,
                ),
                tags=tags,
            )
        if select_id is not None and self._tree.exists(str(select_id)):
            self._tree.selection_set(str(select_id))
            self._tree.see(str(select_id))

    def _selected_customer(self) -> Customer | None:
        selection = self._tree.selection()
        if not selection:
            return None
        return self._customers.get(int(selection[0]))

    # --------------------------------------------------------------- actions
    def _add_customer(self) -> None:
        created = CustomerDialog.show(self, services=self.services, user=self.user)
        if created is not None:
            self._load(select_id=getattr(created, "id", None))

    def _view_ledger(self) -> None:
        customer = self._selected_customer()
        if customer is None:
            self.show_error(ForgeError("Select a customer to view their ledger."))
            return
        CustomerLedgerDialog.show(
            self, services=self.services, user=self.user, customer=customer
        )

    def _edit_customer(self) -> None:
        customer = self._selected_customer()
        if customer is None:
            self.show_error(ForgeError("Select a customer to edit."))
            return
        if customer.is_default:
            self.show_error(ForgeError("The Walk-in Customer record cannot be edited."))
            return
        updated = CustomerDialog.show(
            self, services=self.services, user=self.user, customer=customer
        )
        if updated is not None:
            self._load(select_id=getattr(updated, "id", None))

    def _delete_customer(self) -> None:
        customer = self._selected_customer()
        if customer is None:
            self.show_error(ForgeError("Select a customer to delete."))
            return
        if customer.is_default:
            self.show_error(ForgeError("The Walk-in Customer record cannot be deleted."))
            return
        confirmed = messagebox.askyesno(
            "Delete Customer",
            f"Delete “{customer.name}”?\n\n"
            "Customers with sales history are deactivated instead of removed. "
            "Accounts with an outstanding credit balance cannot be deleted.",
            parent=self,
        )
        if not confirmed:
            return
        try:
            message = self.services.customers.delete_customer(self.user, customer.id)
        except ForgeError as exc:
            self.show_error(exc)
            return
        self._load()
        messagebox.showinfo("ForgePOS", message, parent=self)

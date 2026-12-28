"""Users & Roles page: staff accounts and the permissions their role grants."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from forgepos.core.errors import ForgeError
from forgepos.modules.auth import User
from forgepos.ui.pages.base import BasePage
from forgepos.ui.pages.common import short_datetime
from forgepos.ui.theme import COLORS
from forgepos.ui.widgets import EmployeeLedgerDialog, ModalDialog


class UserDialog(ModalDialog):
    def __init__(self, parent: tk.Misc, *, services, user, roles, editing: User | None = None) -> None:
        self._services = services
        self._user = user
        self._roles = list(roles)
        self._editing = editing

        self.full_name_var = tk.StringVar(value=editing.full_name if editing else "")
        self.username_var = tk.StringVar(value=editing.username if editing else "")
        self.password_var = tk.StringVar()
        self.confirm_var = tk.StringVar()
        self.active_var = tk.BooleanVar(value=editing.is_active if editing else True)

        self._role_map: dict[str, str] = {}
        self._role_descriptions: dict[str, str] = {}
        for role in self._roles:
            self._role_map[role.name] = role.code
            self._role_descriptions[role.name] = role.description or ""
        default_label = "Cashier" if "Cashier" in self._role_map else (self._roles[0].name if self._roles else "")
        if editing is not None:
            for role in self._roles:
                if role.code == editing.role:
                    default_label = role.name
                    break
        self.role_var = tk.StringVar(value=default_label)
        self.role_desc_var = tk.StringVar(value=self._role_descriptions.get(default_label, ""))

        super().__init__(
            parent,
            f"Edit User — {editing.username}" if editing else "Add User",
            width=620,
            save_text="Save User",
            subtitle=(
                "Staff sign in with their username and password. Their role decides which pages and actions are available."
            ),
        )

    def build(self, body: ttk.Frame) -> None:
        body.columnconfigure(0, weight=1, uniform="uf")
        body.columnconfigure(1, weight=1, uniform="uf")

        def label(text: str, row: int, column: int) -> None:
            ttk.Label(body, text=text, style="Field.TLabel").grid(
                row=row, column=column, sticky="w", padx=(0, 12), pady=(0, 3)
            )

        def entry(variable: tk.StringVar, row: int, column: int, *, show: str | None = None) -> ttk.Entry:
            widget = ttk.Entry(body, textvariable=variable, style="Form.TEntry")
            if show:
                widget.configure(show=show)
            widget.grid(row=row, column=column, sticky="ew", padx=(0, 12), pady=(0, 8))
            widget.bind("<Return>", lambda _event: self.submit())
            return widget

        label("Full name", 0, 0)
        full_entry = entry(self.full_name_var, 1, 0)
        label("Username", 0, 1)
        username_entry = entry(self.username_var, 1, 1)
        if self._editing is not None:
            username_entry.configure(state="disabled")

        label("Role", 2, 0)
        role_box = ttk.Combobox(
            body,
            textvariable=self.role_var,
            values=tuple(self._role_map),
            state="readonly",
            style="Form.TCombobox",
        )
        role_box.grid(row=3, column=0, sticky="ew", padx=(0, 12), pady=(0, 8))
        role_box.bind("<<ComboboxSelected>>", self._on_role_changed)
        ttk.Label(
            body,
            textvariable=self.role_desc_var,
            style="Hint.TLabel",
            wraplength=270,
            justify="left",
        ).grid(row=4, column=0, sticky="nw", padx=(0, 12), pady=(0, 8))

        label("New password (leave blank to keep)" if self._editing else "Password", 2, 1)
        password_entry = entry(self.password_var, 3, 1, show="*")
        label("Confirm new password" if self._editing else "Confirm password", 4, 1)
        confirm_entry = entry(self.confirm_var, 5, 1, show="*")

        ttk.Label(
            body,
            text="Passwords need at least 8 characters and must include letters and a digit.",
            style="Hint.TLabel",
        ).grid(row=6, column=0, columnspan=2, sticky="w", pady=(0, 4))

        if self._editing is not None:
            ttk.Checkbutton(
                body,
                text="Account is active (inactive staff cannot sign in)",
                variable=self.active_var,
                style="Form.TCheckbutton",
            ).grid(row=7, column=0, columnspan=2, sticky="w", pady=(4, 0))

        self._password_entry = password_entry
        self.focus_first(full_entry)
        self._confirm_entry = confirm_entry

    def _on_role_changed(self, _event: object = None) -> None:
        self.role_desc_var.set(self._role_descriptions.get(self.role_var.get(), ""))

    def on_save(self) -> object:
        full_name = self.full_name_var.get()
        role_code = self._role_map.get(self.role_var.get())
        if role_code is None:
            raise ForgeError("Select a valid role.")
        password = self.password_var.get()
        if password != self.confirm_var.get():
            raise ForgeError("Passwords do not match.")
        if self._editing is None:
            return self._services.users.create_user(
                self._user,
                full_name=full_name,
                username=self.username_var.get(),
                password=password,
                role_code=role_code,
            )
        return self._services.users.update_user(
            self._user,
            self._editing.id,
            full_name=full_name,
            role_code=role_code,
            is_active=self.active_var.get(),
            new_password=password or None,
        )


class UsersPage(BasePage):
    def build(self, **_: object) -> None:
        self._users: dict[int, User] = {}
        self._roles = []

        head = ttk.Frame(self, style="App.TFrame")
        head.pack(fill="x", padx=16, pady=(12, 8))
        titles = ttk.Frame(head, style="App.TFrame")
        titles.pack(side="left")
        ttk.Label(titles, text="Users & Roles", style="PageTitle.TLabel").pack(anchor="w")
        ttk.Label(
            titles,
            text="Staff accounts and role-based permissions. Passwords are stored as salted PBKDF2 hashes and can never be viewed.",
            style="PageSub.TLabel",
        ).pack(anchor="w", pady=(1, 0))

        toolbar_card = self.card(self, padding=(12, 8))
        toolbar_card.pack(fill="x", padx=16)
        toolbar = ttk.Frame(toolbar_card, style="Card.TFrame")
        toolbar.pack(fill="x")
        ttk.Label(
            toolbar,
            text="Deactivate a staff member instead of deleting them so their sales and audit history stay intact.",
            style="CardText.TLabel",
        ).pack(side="left")
        ttk.Button(
            toolbar, text="Edit User", style="SmallGhost.TButton", command=self._edit_user, cursor="hand2"
        ).pack(side="right")
        ttk.Button(
            toolbar, text="Add User", style="SmallPrimary.TButton", command=self._add_user, cursor="hand2"
        ).pack(side="right", padx=(0, 6))
        ttk.Button(
            toolbar, text="View Ledger", style="SmallGhost.TButton", command=self._view_ledger, cursor="hand2"
        ).pack(side="right", padx=(0, 6))

        table_card = self.card(self, padding=(12, 9))
        table_card.pack(fill="both", expand=True, padx=16, pady=(10, 12))
        wrap, self._tree = self.make_tree(
            table_card,
            ("full_name", "username", "role", "status", "last_login"),
            {
                "full_name": "Full Name",
                "username": "Username",
                "role": "Role",
                "status": "Status",
                "last_login": "Last Sign-in",
            },
            {"full_name": 220, "username": 140, "role": 140, "status": 90, "last_login": 180},
            stretch={"full_name": True},
            height=16,
        )
        wrap.pack(fill="both", expand=True, pady=(0, 6))
        self._tree.tag_configure("muted", foreground=COLORS["muted"])
        self._tree.bind("<Double-1>", lambda _event: self._edit_user())
        self._tree.bind("<Return>", lambda _event: self._edit_user())

        ttk.Label(
            table_card,
            text="At least one active administrator is always required, so you cannot demote or deactivate your own last administrator account.",
            style="CardText.TLabel",
        ).pack(anchor="w")
        self._load()

    # ------------------------------------------------------------------ data
    def _load(self, select_id: int | None = None) -> None:
        try:
            users = self.services.users.list_users()
            self._roles = self.services.users.list_roles()
        except ForgeError as exc:
            self.show_error(exc)
            return
        self._users = {user.id: user for user in users}
        self._tree.delete(*self._tree.get_children())
        for index, user in enumerate(users):
            tags: tuple[str, ...] = ("odd",) if index % 2 else ()
            if not user.is_active:
                tags += ("muted",)
            self._tree.insert(
                "",
                "end",
                iid=str(user.id),
                values=(
                    user.full_name,
                    user.username,
                    user.role_label,
                    "Active" if user.is_active else "Inactive",
                    short_datetime(user.last_login_at) if user.last_login_at else "Never",
                ),
                tags=tags,
            )
        if select_id is not None and self._tree.exists(str(select_id)):
            self._tree.selection_set(str(select_id))
            self._tree.see(str(select_id))

    def _selected_user(self) -> User | None:
        selection = self._tree.selection()
        if not selection:
            return None
        return self._users.get(int(selection[0]))

    # --------------------------------------------------------------- actions
    def _add_user(self) -> None:
        created = UserDialog.show(
            self, services=self.services, user=self.user, roles=self._roles
        )
        if created is not None:
            self._load(select_id=getattr(created, "id", None))

    def _view_ledger(self) -> None:
        employee = self._selected_user()
        if employee is None:
            self.show_error(ForgeError("Select a user to view their ledger."))
            return
        EmployeeLedgerDialog.show(
            self, services=self.services, user=self.user, employee=employee
        )

    def _edit_user(self) -> None:
        editing = self._selected_user()
        if editing is None:
            self.show_error(ForgeError("Select a user to edit."))
            return
        updated = UserDialog.show(
            self, services=self.services, user=self.user, roles=self._roles, editing=editing
        )
        if updated is not None:
            self._load(select_id=getattr(updated, "id", None))

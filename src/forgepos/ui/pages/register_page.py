"""Register page: open/close shifts, count cash and review shift history."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from forgepos.core.errors import ForgeError
from forgepos.ui.pages.base import BasePage
from forgepos.ui.pages.common import autowrap, compact_datetime, parse_money, short_time
from forgepos.ui.theme import COLORS, ui_font


class RegisterPage(BasePage):
    def build(self, **_: object) -> None:
        self.reload()

    def reload(self) -> None:
        for child in self.winfo_children():
            child.destroy()
        try:
            self._render()
        except ForgeError as exc:
            self.show_error(exc)

    # ------------------------------------------------------------------ layout
    def _render(self) -> None:
        services = self.services
        shift = services.register.get_open_shift()
        history = services.register.list_shifts(limit=50)
        settings = services.settings.get_all()

        head = ttk.Frame(self, style="App.TFrame")
        head.pack(fill="x", padx=16, pady=(12, 8))
        titles = ttk.Frame(head, style="App.TFrame")
        titles.pack(side="left")
        ttk.Label(titles, text="Register", style="PageTitle.TLabel").pack(anchor="w")
        ttk.Label(
            titles,
            text="Open and close register shifts and reconcile the cash drawer against recorded sales.",
            style="PageSub.TLabel",
        ).pack(anchor="w", pady=(1, 0))
        ttk.Button(
            head, text="Refresh", style="SmallGhost.TButton", command=self.reload, cursor="hand2"
        ).pack(side="right")

        body = ttk.Frame(self, style="App.TFrame")
        body.pack(fill="both", expand=True, padx=16, pady=(0, 12))
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1, uniform="register")
        body.columnconfigure(1, weight=1, uniform="register")

        left = ttk.Frame(body, style="App.TFrame")
        left.grid(row=0, column=0, sticky="nsew")
        current_card = self.card(left, padding=(12, 10))
        current_card.pack(fill="both", expand=True)

        title_row = ttk.Frame(current_card, style="Card.TFrame")
        title_row.pack(fill="x")
        ttk.Label(title_row, text="Current Shift", style="CardTitle.TLabel").pack(side="left")
        if shift is not None:
            tk.Label(
                title_row,
                text="OPEN",
                bg=COLORS["available_bg"],
                fg=COLORS["success"],
                font=ui_font(8, "bold"),
                padx=8,
                pady=2,
            ).pack(side="right")
        else:
            tk.Label(
                title_row,
                text="CLOSED",
                bg=COLORS["occupied_bg"],
                fg=COLORS["occupied_text"],
                font=ui_font(8, "bold"),
                padx=8,
                pady=2,
            ).pack(side="right")

        if shift is not None:
            self._render_open_shift(current_card, shift)
        else:
            self._render_open_form(current_card)
        self._render_rule(settings, left)

        history_card = self.card(body, padding=(12, 10))
        history_card.grid(row=0, column=1, sticky="nsew", padx=(10, 0))
        history_card.rowconfigure(1, weight=1)
        history_card.columnconfigure(0, weight=1)
        history_head = ttk.Frame(history_card, style="Card.TFrame")
        history_head.grid(row=0, column=0, sticky="ew")
        ttk.Label(history_head, text="Shift History", style="CardTitle.TLabel").pack(side="left")
        ttk.Label(history_head, text="Last 50 shifts", style="CardText.TLabel").pack(side="right")
        wrap, tree = self.make_tree(
            history_card,
            ("shift", "opened", "closed", "status", "expected", "counted", "diff"),
            {
                "shift": "Shift",
                "opened": "Opened",
                "closed": "Closed",
                "status": "Status",
                "expected": "Expected",
                "counted": "Counted",
                "diff": "Diff",
            },
            {"shift": 42, "opened": 98, "closed": 98, "status": 74, "expected": 82, "counted": 82, "diff": 72},
            anchors={"shift": "center", "expected": "e", "counted": "e", "diff": "e"},
            stretch={"status": True},
            height=16,
        )
        wrap.grid(row=1, column=0, sticky="nsew", pady=(7, 6))
        tree.tag_configure("open", foreground=COLORS["success"])
        tree.tag_configure("auto", foreground=COLORS["occupied_text"])
        for index, item in enumerate(history):
            tags: list[str] = ["odd"] if index % 2 else []
            if item.status == "open":
                tags.append("open")
            elif item.status == "auto_closed":
                tags.append("auto")
            tree.insert(
                "",
                "end",
                values=(
                    f"#{item.id}",
                    compact_datetime(item.opened_at),
                    compact_datetime(item.closed_at) if item.closed_at else "—",
                    item.status_label,
                    self.money(item.expected_cash_paisa) if item.expected_cash_paisa is not None else "—",
                    self.money(item.counted_cash_paisa) if item.counted_cash_paisa is not None else "—",
                    self.money(item.difference_paisa) if item.difference_paisa is not None else "—",
                ),
                tags=tuple(tags),
            )
        history_footer = ttk.Label(
            history_card,
            text="Auto-closed shifts record expected cash only; counted cash and the difference stay blank.",
            style="CardText.TLabel",
            wraplength=420,
            justify="left",
        )
        history_footer.grid(row=2, column=0, sticky="ew")
        autowrap(history_footer)

    # ------------------------------------------------------------ open shift
    def _render_open_shift(self, card: ttk.Frame, shift) -> None:
        register = self.services.register
        expected = register.expected_cash(shift.id)
        cash_sales = register.cash_sales_total(shift.id)
        movements = register.list_cash_movements(shift.id)
        opened_by = shift.opened_by_name or "—"

        details = ttk.Frame(card, style="SoftCard.TFrame", padding=(10, 7))
        details.pack(fill="x", pady=(8, 8))
        cells: tuple[tuple[str, str, str], ...] = (
            ("OPENED BY", opened_by, COLORS["text"]),
            ("OPENED AT", short_time(shift.opened_at), COLORS["text"]),
            ("OPENING CASH", self.money(shift.opening_cash_paisa), COLORS["text"]),
            ("CASH SALES", self.money(cash_sales), COLORS["success"]),
            ("EXPECTED CASH IN DRAWER", self.money(expected), COLORS["success"]),
            ("CASH MOVEMENTS", str(len(movements)), COLORS["text"]),
        )
        for index, (label, value, color) in enumerate(cells):
            cell = tk.Frame(details, bg=COLORS["soft"])
            cell.grid(row=index // 3, column=index % 3, sticky="w", padx=(0, 26), pady=(2, 2))
            tk.Label(
                cell, text=label, bg=COLORS["soft"], fg=COLORS["muted"], font=ui_font(8, "bold")
            ).pack(anchor="w")
            tk.Label(
                cell, text=value, bg=COLORS["soft"], fg=color, font=ui_font(12 if index == 4 else 10, "bold")
            ).pack(anchor="w")

        ttk.Label(card, text="Cash movements in this shift", style="Field.TLabel").pack(anchor="w", pady=(0, 3))
        wrap, tree = self.make_tree(
            card,
            ("time", "type", "amount", "by", "note"),
            {"time": "Time", "type": "Type", "amount": "Amount", "by": "Recorded By", "note": "Note"},
            {"time": 96, "type": 72, "amount": 90, "by": 98, "note": 200},
            anchors={"amount": "e"},
            stretch={"note": True},
            height=4,
        )
        wrap.pack(fill="both", expand=True)
        for index, movement in enumerate(movements):
            tree.insert(
                "",
                "end",
                values=(
                    compact_datetime(movement.created_at),
                    movement.type_label,
                    self.money(movement.amount_paisa),
                    movement.created_by_name or "—",
                    movement.note or "—",
                ),
                tags=("odd",) if index % 2 else (),
            )

        # ---- close form ----------------------------------------------------
        form = ttk.Frame(card, style="Card.TFrame")
        form.pack(fill="x", pady=(9, 0))
        form.columnconfigure(2, weight=1)
        self._expected_paisa = expected
        self._count_var = tk.StringVar()
        self._note_var = tk.StringVar()

        ttk.Label(form, text="Counted cash (Rs.)", style="Field.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 3)
        )
        count_entry = ttk.Entry(form, textvariable=self._count_var, style="Form.TEntry", width=14)
        count_entry.grid(row=1, column=0, sticky="w")
        count_entry.bind("<Return>", lambda _event: self._close_shift())

        ttk.Label(form, text="Difference", style="Field.TLabel").grid(
            row=0, column=1, sticky="w", padx=(14, 0), pady=(0, 3)
        )
        self._diff_label = tk.Label(
            form,
            text="Enter counted cash",
            bg=COLORS["workspace"],
            fg=COLORS["muted"],
            font=ui_font(10, "bold"),
            anchor="w",
        )
        self._diff_label.grid(row=1, column=1, sticky="w", padx=(14, 14))

        ttk.Label(form, text="Note (if cash differs)", style="Field.TLabel").grid(
            row=0, column=2, sticky="w", pady=(0, 3)
        )
        note_entry = ttk.Entry(form, textvariable=self._note_var, style="Form.TEntry")
        note_entry.grid(row=1, column=2, sticky="ew")
        note_entry.bind("<Return>", lambda _event: self._close_shift())

        ttk.Button(
            form,
            text="Close Shift",
            style="Primary.TButton",
            command=self._close_shift,
            cursor="hand2",
        ).grid(row=1, column=3, sticky="e", padx=(12, 0))

        self._count_var.trace_add("write", self._on_count_changed)
        self.after_idle(count_entry.focus_set)

    def _on_count_changed(self, *_args: object) -> None:
        if not hasattr(self, "_diff_label") or not self._diff_label.winfo_exists():
            return
        text = self._count_var.get().strip()
        if not text:
            self._diff_label.configure(text="Enter counted cash", fg=COLORS["muted"])
            return
        try:
            counted = parse_money(text, "counted cash")
        except ForgeError:
            self._diff_label.configure(text="Enter a valid amount", fg=COLORS["error"])
            return
        difference = counted - self._expected_paisa
        if difference == 0:
            self._diff_label.configure(text="Balanced — no difference", fg=COLORS["success"])
        elif difference > 0:
            self._diff_label.configure(
                text=f"Over by {self.money(difference)}", fg=COLORS["occupied_text"]
            )
        else:
            self._diff_label.configure(
                text=f"Short by {self.money(-difference)}", fg=COLORS["error"]
            )

    def _close_shift(self) -> None:
        try:
            counted = parse_money(self._count_var.get(), "counted cash")
            closed = self.services.register.close_shift(
                self.user, counted, self._note_var.get()
            )
        except (ForgeError, ValueError) as exc:
            self.show_error(exc)
            return
        self.shell.refresh_shift_status()
        self.reload()
        difference = closed.difference_paisa or 0
        detail = (
            f"Shift #{closed.id} closed.\n\n"
            f"Expected: {self.money(closed.expected_cash_paisa or 0)}\n"
            f"Counted: {self.money(closed.counted_cash_paisa or 0)}\n"
            f"Difference: {self.money(difference)}"
        )
        messagebox.showinfo("ForgePOS — Register", detail, parent=self)

    # ------------------------------------------------------------- open form
    def _render_open_form(self, card: ttk.Frame) -> None:
        notice = ttk.Frame(card, style="SoftCard.TFrame", padding=(10, 8))
        notice.pack(fill="x", pady=(8, 8))
        notice_label = ttk.Label(
            notice,
            text="No register shift is open. Count the cash already in the drawer, enter it as the opening cash and open a shift before taking orders or payments.",
            style="SoftMuted.TLabel",
            wraplength=600,
            justify="left",
        )
        notice_label.pack(fill="x", anchor="w")
        autowrap(notice_label)
        self._open_var = tk.StringVar()
        form = ttk.Frame(card, style="Card.TFrame")
        form.pack(fill="x", pady=(2, 0))
        ttk.Label(form, text="Opening cash (Rs.)", style="Field.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 3)
        )
        entry = ttk.Entry(form, textvariable=self._open_var, style="Form.TEntry", width=16)
        entry.grid(row=1, column=0, sticky="w")
        entry.bind("<Return>", lambda _event: self._open_shift())
        ttk.Button(
            form,
            text="Open Shift",
            style="Primary.TButton",
            command=self._open_shift,
            cursor="hand2",
        ).grid(row=1, column=1, sticky="w", padx=(10, 0))
        ttk.Label(
            card,
            text="Opening cash is the float already in the drawer; it is added to cash sales when calculating expected cash.",
            style="Hint.TLabel",
        ).pack(anchor="w", pady=(8, 0))
        self.after_idle(entry.focus_set)

    def _open_shift(self) -> None:
        try:
            opening = parse_money(self._open_var.get(), "opening cash")
            opened = self.services.register.open_shift(self.user, opening)
        except (ForgeError, ValueError) as exc:
            self.show_error(exc)
            return
        self.shell.refresh_shift_status()
        self.reload()
        messagebox.showinfo(
            "ForgePOS — Register",
            f"Shift #{opened.id} opened with {self.money(opened.opening_cash_paisa)} opening cash.\n\n"
            "You can now take orders and payments on the POS screen.",
            parent=self,
        )

    # -------------------------------------------------------------- rule card
    def _render_rule(self, settings: dict[str, str], parent: ttk.Frame) -> None:
        card = self.card(parent, padding=(12, 9), soft=True)
        card.pack(fill="x", pady=(10, 0))
        enabled = settings.get("auto_close_enabled") == "1"
        closing_time = settings.get("closing_time", "23:59")
        grace = settings.get("auto_close_grace_minutes", "0")
        ttk.Label(card, text="Automatic Closing Rule", style="SoftTitle.TLabel").pack(anchor="w")
        if enabled:
            text = (
                f"Auto-close is ON. Open shifts close automatically at {closing_time} plus "
                f"{grace} minute(s) of grace. Expected cash is recorded, counted cash stays blank, "
                "and the closure is written to the audit log as system. "
                "A shift opened after the cutoff keeps running until the next cutoff."
            )
        else:
            text = (
                "Auto-close is OFF. Count the drawer and close each shift manually. "
                "Expected cash is the opening cash plus cash sales and any other recorded cash movements. "
                "You can enable automatic closing in Settings → Register Closing."
            )
        rule_label = ttk.Label(
            card, text=text, style="SoftMuted.TLabel", wraplength=620, justify="left"
        )
        rule_label.pack(fill="x", anchor="w", pady=(3, 0))
        autowrap(rule_label)

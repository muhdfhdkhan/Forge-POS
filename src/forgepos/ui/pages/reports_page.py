"""Reports page: run any ForgePOS report, preview it, print or export it."""

from __future__ import annotations

import tkinter as tk
from datetime import date, datetime
from tkinter import filedialog, ttk

from forgepos.core.errors import ForgeError
from forgepos.modules.printing import columns_for
from forgepos.modules.expenses import EXPENSE_CATEGORIES
from forgepos.modules.reports import REPORT_DEFINITIONS, ReportDefinition, ReportResult
from forgepos.ui.pages.base import BasePage
from forgepos.ui.pages.common import autowrap
from forgepos.ui.theme import COLORS, ui_font
from forgepos.ui.widgets import ChartCanvas, chart_spec_for

FILTER_LABELS: dict[str, str] = {
    "order_type": "Order type",
    "user_id": "Cashier / Staff",
    "customer_id": "Customer",
    "payment_method": "Payment method",
    "category_id": "Product category",
    "product_id": "Product",
    "supplier_id": "Supplier",
    "include_void": "Include void",
    "threshold": "Low-stock threshold",
    "only_with_balance": "Only with balance",
    "expense_category": "Expense category",
    "expense_paid_from": "Paid from",
}


class ReportsPage(BasePage):
    def build(self, **_: object) -> None:
        self._report: ReportResult | None = None
        self._getters: dict[str, object] = {}
        self._current: ReportDefinition = REPORT_DEFINITIONS[0]
        self._label_to_definition: dict[str, ReportDefinition] = {
            definition.label: definition for definition in REPORT_DEFINITIONS
        }

        today = date.today()
        month_start = today.replace(day=1)
        self._report_var = tk.StringVar(value=self._current.label)
        self._description_var = tk.StringVar(value=self._current.description)
        self._from_var = tk.StringVar(value=month_start.strftime("%Y-%m-%d"))
        self._to_var = tk.StringVar(value=today.strftime("%Y-%m-%d"))
        self._status_var = tk.StringVar(value="")
        self._result_title_var = tk.StringVar(value="Report preview")
        self._result_meta_var = tk.StringVar(value="Choose a report and press Generate.")
        self._summary_var = tk.StringVar(value="")

        # ---- heading with actions -------------------------------------------
        head = ttk.Frame(self, style="App.TFrame")
        head.pack(fill="x", padx=16, pady=(12, 8))
        titles = ttk.Frame(head, style="App.TFrame")
        titles.pack(side="left")
        ttk.Label(titles, text="Reports", style="PageTitle.TLabel").pack(anchor="w")
        ttk.Label(
            titles,
            text="Sales, Profit & Loss, purchases, stock, udhaar, expenses and register reports with print and CSV/PDF/Excel export.",
            style="PageSub.TLabel",
        ).pack(anchor="w", pady=(1, 0))

        actions = ttk.Frame(head, style="App.TFrame")
        actions.pack(side="right")
        ttk.Button(
            actions,
            text="Export…",
            style="SmallGhost.TButton",
            command=self._export,
            cursor="hand2",
        ).pack(side="right")
        ttk.Button(
            actions,
            text="Print",
            style="SmallGhost.TButton",
            command=self._print,
            cursor="hand2",
        ).pack(side="right", padx=(0, 6))
        ttk.Button(
            actions,
            text="Generate Report",
            style="Primary.TButton",
            command=self._generate,
            cursor="hand2",
        ).pack(side="right", padx=(0, 6))

        # ---- report chooser and filters ------------------------------------
        filter_card = self.card(self, padding=(12, 10))
        filter_card.pack(fill="x", padx=16)
        chooser = ttk.Frame(filter_card, style="Card.TFrame")
        chooser.pack(fill="x")
        ttk.Label(chooser, text="Report", style="CardText.TLabel").pack(side="left", padx=(0, 8))
        self._report_box = ttk.Combobox(
            chooser,
            textvariable=self._report_var,
            values=[definition.label for definition in REPORT_DEFINITIONS],
            state="readonly",
            style="Form.TCombobox",
            width=38,
        )
        self._report_box.pack(side="left")
        self._report_box.bind("<<ComboboxSelected>>", lambda _event: self._on_report_changed())
        ttk.Label(chooser, textvariable=self._description_var, style="CardText.TLabel").pack(
            side="left", padx=(12, 0)
        )

        self._filter_grid = ttk.Frame(
            filter_card, style="White.TFrame", padding=(10, 8)
        )
        self._filter_grid.pack(fill="x", pady=(9, 0))

        self._status_label = tk.Label(
            filter_card,
            textvariable=self._status_var,
            bg=COLORS["workspace"],
            fg=COLORS["error"],
            font=ui_font(9, "bold"),
            anchor="w",
        )
        self._status_label.pack(fill="x", pady=(4, 0))

        # ---- preview --------------------------------------------------------
        result_card = self.card(self, padding=(12, 9))
        result_card.pack(fill="both", expand=True, padx=16, pady=(10, 12))
        result_head = ttk.Frame(result_card, style="Card.TFrame")
        result_head.pack(fill="x")
        ttk.Label(result_head, textvariable=self._result_title_var, style="CardTitle.TLabel").pack(
            side="left"
        )
        ttk.Label(result_head, textvariable=self._result_meta_var, style="CardText.TLabel").pack(
            side="right"
        )
        self._summary_label = tk.Label(
            result_card,
            textvariable=self._summary_var,
            bg=COLORS["workspace"],
            fg=COLORS["text"],
            font=ui_font(9, "bold"),
            anchor="w",
            justify="left",
        )
        self._summary_label.pack(fill="x", pady=(4, 6))
        autowrap(self._summary_label, 300)

        # ---- chart (hidden for reports without a chartable series) ---------
        self._chart_frame = tk.Frame(
            result_card,
            bg=COLORS["workspace"],
            highlightbackground=COLORS["border_soft"],
            highlightthickness=1,
        )
        chart_head = tk.Frame(self._chart_frame, bg=COLORS["workspace"])
        chart_head.pack(fill="x", padx=8, pady=(5, 0))
        self._chart_caption = tk.Label(
            chart_head,
            text="",
            bg=COLORS["workspace"],
            fg=COLORS["text"],
            font=ui_font(9, "bold"),
            anchor="w",
        )
        self._chart_caption.pack(side="left")
        self._chart_hint = tk.Label(
            chart_head,
            text="",
            bg=COLORS["workspace"],
            fg=COLORS["muted"],
            font=ui_font(8),
            anchor="e",
        )
        self._chart_hint.pack(side="right")
        self._chart = ChartCanvas(self._chart_frame, height=150)
        self._chart.pack(fill="x", padx=4, pady=(0, 4))
        self._chart_frame.pack_forget()

        preview_box = tk.Frame(
            result_card,
            bg=COLORS["soft"],
            highlightbackground=COLORS["border_soft"],
            highlightthickness=1,
        )
        preview_box.pack(fill="both", expand=True)
        preview_box.columnconfigure(0, weight=1)
        preview_box.rowconfigure(0, weight=1)
        self._preview = tk.Text(
            preview_box,
            height=18,
            width=100,
            wrap="none",
            bg=COLORS["soft"],
            fg=COLORS["text"],
            font=("Consolas", 9),
            relief="flat",
            bd=0,
            padx=10,
            pady=8,
            highlightthickness=0,
        )
        vscroll = ttk.Scrollbar(preview_box, orient="vertical", command=self._preview.yview)
        hscroll = ttk.Scrollbar(preview_box, orient="horizontal", command=self._preview.xview)
        self._preview.configure(yscrollcommand=vscroll.set, xscrollcommand=hscroll.set)
        self._preview.grid(row=0, column=0, sticky="nsew")
        vscroll.grid(row=0, column=1, sticky="ns")
        hscroll.grid(row=1, column=0, sticky="ew")
        self._preview.bind("<Key>", self._block_typing)
        self._show_placeholder(
            "Choose a report and filters above, then press Generate Report.\n"
            "Print sends the report to the receipt printer (or preview when no printer is set).\n"
            "Export saves it as CSV, PDF or Excel."
        )

        self._on_report_changed()

    # --------------------------------------------------------------- filters
    def _on_report_changed(self) -> None:
        definition = self._label_to_definition.get(self._report_var.get(), REPORT_DEFINITIONS[0])
        self._current = definition
        self._description_var.set(definition.description)
        self._report = None
        self._result_title_var.set("Report preview")
        self._result_meta_var.set("Choose filters and press Generate.")
        self._summary_var.set("")
        self._hide_chart()
        self._set_status("", error=False)
        self._build_filters(definition)
        self._show_placeholder(
            f"{definition.label}\n\n{definition.description}\n\nPress Generate Report to run it."
        )

    def _build_filters(self, definition: ReportDefinition) -> None:
        for child in self._filter_grid.winfo_children():
            child.destroy()
        self._getters = {}
        self._filter_vars: dict[str, tk.Variable] = {}
        self._cell_count = 0
        for index in range(4):
            self._filter_grid.columnconfigure(index, weight=1, uniform="repf")

        if definition.date_mode == "range":
            self._add_entry_filter("From (YYYY-MM-DD)", self._from_var, width=12)
            self._add_entry_filter("To (YYYY-MM-DD)", self._to_var, width=12)

        filter_names: list[str] = list(definition.filters)
        if definition.requires == "customer" and "customer_id" not in filter_names:
            filter_names.insert(0, "customer_id")
        if definition.requires == "employee" and "user_id" not in filter_names:
            filter_names.insert(0, "user_id")

        for name in filter_names:
            required = (definition.requires == "customer" and name == "customer_id") or (
                definition.requires == "employee" and name == "user_id"
            )
            self._add_filter(name, required=required)

    def _new_filter_cell(self) -> ttk.Frame:
        index = self._cell_count
        self._cell_count += 1
        cell = ttk.Frame(self._filter_grid, style="White.TFrame")
        cell.grid(
            row=index // 4,
            column=index % 4,
            sticky="new",
            padx=(0, 12) if index % 4 < 3 else (0, 0),
            pady=(0, 7),
        )
        return cell

    def _add_entry_filter(
        self, label: str, variable: tk.StringVar, *, width: int = 10
    ) -> ttk.Entry:
        cell = self._new_filter_cell()
        ttk.Label(cell, text=label, style="Field.TLabel").pack(anchor="w", pady=(0, 2))
        entry = ttk.Entry(cell, textvariable=variable, style="Form.TEntry", width=width)
        entry.pack(anchor="w", fill="x")
        return entry

    def _add_filter(self, name: str, *, required: bool) -> None:
        label = FILTER_LABELS.get(name, name.replace("_", " ").title())

        if name in ("include_void", "only_with_balance"):
            default = True if name == "only_with_balance" else False
            variable = tk.BooleanVar(value=default)
            self._filter_vars[name] = variable
            cell = self._new_filter_cell()
            ttk.Label(cell, text=" ", style="Field.TLabel").pack(anchor="w", pady=(0, 2))
            ttk.Checkbutton(
                cell,
                text=label,
                variable=variable,
                style="Form.TCheckbutton",
            ).pack(anchor="w")
            self._getters[name] = lambda var=variable: bool(var.get())
            return

        if name == "threshold":
            variable = tk.StringVar()
            self._filter_vars[name] = variable
            self._add_entry_filter(label, variable, width=10)
            self._getters[name] = lambda var=variable: var.get().strip()
            return

        options = self._options_for(name, required=required)
        variable = tk.StringVar(value=options[0][0] if options else "")
        self._filter_vars[name] = variable
        cell = self._new_filter_cell()
        ttk.Label(cell, text=label, style="Field.TLabel").pack(anchor="w", pady=(0, 2))
        ttk.Combobox(
            cell,
            textvariable=variable,
            values=[text for text, _value in options],
            state="readonly",
            style="Form.TCombobox",
            width=24,
        ).pack(anchor="w", fill="x")
        mapping = {text: value for text, value in options}
        self._getters[name] = lambda var=variable, table=mapping: table.get(var.get())

    def _options_for(self, name: str, *, required: bool = False) -> list[tuple[str, object]]:
        try:
            if name == "order_type":
                return [
                    ("All types", None),
                    ("Takeaway", "takeaway"),
                    ("Delivery", "delivery"),
                    ("Dine-in", "dine_in"),
                ]
            if name == "payment_method":
                return [
                    ("All methods", None),
                    ("Cash", "cash"),
                    ("Card", "card"),
                    ("Bank", "bank"),
                    ("Credit", "credit"),
                ]
            if name == "expense_paid_from":
                return [("All methods", None), ("Cash", "cash"), ("Bank", "bank")]
            if name == "expense_category":
                return [("All categories", None)] + [
                    (category, category) for category in EXPENSE_CATEGORIES
                ]
            if name == "user_id":
                people = list(self.services.users.list_users())
                options: list[tuple[str, object]] = [] if required else [("All staff", None)]
                options += [
                    (f"{person.full_name} ({person.username})", person.id) for person in people
                ]
                return options
            if name == "customer_id":
                customers = [
                    customer
                    for customer in self.services.customers.list_customers(include_inactive=True)
                    if not getattr(customer, "is_default", False)
                ]
                options: list[tuple[str, object]] = (
                    [] if required else [("All customers", None)]
                )
                options += [
                    (
                        f"{customer.name}" + ("" if customer.is_active else " (inactive)"),
                        customer.id,
                    )
                    for customer in customers
                ]
                return options
            if name == "category_id":
                categories = self.services.catalog.list_categories(include_inactive=True)
                return [("All categories", None)] + [
                    (category.name, category.id) for category in categories
                ]
            if name == "product_id":
                products = self.services.catalog.list_products(include_inactive=True)
                return [("All products", None)] + [
                    (f"{product.sku} — {product.name}", product.id) for product in products
                ]
            if name == "supplier_id":
                suppliers = self.services.purchases.list_suppliers(include_inactive=True)
                return [("All suppliers", None)] + [
                    (supplier.name, supplier.id) for supplier in suppliers
                ]
        except ForgeError:
            return [("—", None)]
        return [("—", None)]

    # ------------------------------------------------------------------ chart
    def _hide_chart(self) -> None:
        self._chart.set_spec(None)
        self._chart_frame.pack_forget()

    def _show_chart(self, report: ReportResult) -> None:
        spec = chart_spec_for(report)
        if spec is None:
            self._hide_chart()
            return
        labels = {
            "bar": "Bar chart — value by row",
            "line": "Line chart — balance trend",
            "donut": "Donut chart — share of total",
            "hbar": "Horizontal bars — ranked by value",
        }
        note = labels.get(spec.kind, "Chart")
        if spec.kind == "hbar" and len(spec.labels) <= 10:
            note += " (top 10)"
        elif spec.kind == "donut" and "Other" in spec.labels:
            note += " (top 5 + other)"
        self._chart_caption.configure(text=f"Chart — {report.title}")
        self._chart_hint.configure(text=note)
        if not self._chart_frame.winfo_manager():
            self._chart_frame.pack(
                fill="x", pady=(0, 8), after=self._summary_label
            )
        self._chart.set_spec(spec)

    # ---------------------------------------------------------------- preview
    def _show_placeholder(self, message: str) -> None:
        self._preview.configure(state="normal")
        self._preview.delete("1.0", "end")
        self._preview.insert("1.0", message)
        self._preview.configure(state="disabled")
        self._preview.yview_moveto(0)
        self._preview.xview_moveto(0)

    def _show_text(self, text: str) -> None:
        self._preview.configure(state="normal")
        self._preview.delete("1.0", "end")
        self._preview.insert("1.0", text.rstrip("\n"))
        self._preview.configure(state="disabled")
        self._preview.yview_moveto(0)
        self._preview.xview_moveto(0)

    def _block_typing(self, event: tk.Event) -> str | None:
        if event.keysym in (
            "Up",
            "Down",
            "Left",
            "Right",
            "Prior",
            "Next",
            "Home",
            "End",
            "Tab",
        ) or (event.state & 0x4):
            return None
        return "break"

    def _set_status(self, message: str, *, error: bool) -> None:
        self._status_label.configure(fg=COLORS["error"] if error else COLORS["success"])
        self._status_var.set(message)

    # ---------------------------------------------------------------- actions
    def _generate(self) -> ReportResult | None:
        definition = self._current
        filters: dict[str, object] = {}
        if definition.date_mode == "range":
            filters["date_from"] = self._from_var.get().strip() or None
            filters["date_to"] = self._to_var.get().strip() or None
        for name, getter in self._getters.items():
            value = getter()  # type: ignore[operator]
            if value is not None and value != "":
                filters[name] = value
        try:
            report = self.services.reports.run(self.user, definition.key, **filters)
        except (ForgeError, ValueError) as exc:
            self._report = None
            self._set_status(str(exc), error=True)
            return None
        self._report = report
        self._set_status("", error=False)
        self._result_title_var.set(report.title)
        stamp = report.generated_at
        self._result_meta_var.set(f"{len(report.rows)} row(s)  ·  generated {stamp}")
        summary_bits = [f"{label}: {value}" for label, value in report.summary]
        if report.notes:
            summary_bits.append("  ".join(report.notes))
        self._summary_var.set("   ·   ".join(summary_bits))
        self._show_chart(report)
        self._show_text(report.to_text(width=104))
        return report

    def _print(self) -> None:
        report = self._report
        if report is None:
            self._set_status("Generate a report before printing it.", error=True)
            return
        settings = self.services.settings.get_all()
        width = columns_for(settings)
        try:
            job = self.services.printing.print_report(
                self.user, report.title, report.to_text(width=width)
            )
        except (ForgeError, ValueError) as exc:
            self._set_status(str(exc), error=True)
            return
        if job.status == "printed":
            self._set_status(f"Report sent to {job.printer_name}.", error=False)
        elif job.status == "preview":
            self._set_status(
                "No receipt printer is set — the report was saved as a preview in print history. "
                "Choose printers in Settings > Printing.",
                error=False,
            )
        else:
            detail = (job.error or "printer did not respond").rstrip(".")
            self._set_status(
                f"Printing failed: {detail}. Check the receipt printer in Settings > Printing.",
                error=True,
            )

    def _export(self) -> None:
        report = self._report
        if report is None:
            self._set_status("Generate a report before exporting it.", error=True)
            return
        default_name = f"{report.key}-{datetime.now().strftime('%Y%m%d-%H%M')}.pdf"
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Export report",
            initialfile=default_name,
            defaultextension=".pdf",
            filetypes=[
                ("PDF document", "*.pdf"),
                ("Excel workbook", "*.xlsx"),
                ("CSV (comma separated)", "*.csv"),
            ],
        )
        if not path:
            return
        try:
            written = self.services.reports.export_report(self.user, report, path)
        except (ForgeError, ValueError, OSError) as exc:
            self._set_status(f"Could not export the report: {exc}", error=True)
            return
        self._set_status(f"Report exported to {written}.", error=False)

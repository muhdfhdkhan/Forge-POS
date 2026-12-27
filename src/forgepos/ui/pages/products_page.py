"""Products page: categories on the left, menu products with prices and stock on the right."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from forgepos.core.errors import ForgeError
from forgepos.core.money import format_amount
from forgepos.modules.products import Category, Product
from forgepos.ui.pages.base import BasePage
from forgepos.ui.pages.common import parse_money
from forgepos.ui.theme import COLORS, ui_font
from forgepos.ui.widgets import ModalDialog

NO_CATEGORY_LABEL = "— No category —"


class CategoryDialog(ModalDialog):
    def __init__(self, parent: tk.Misc, *, services, user, category: Category | None = None) -> None:
        self._services = services
        self._user = user
        self._category = category
        self.name_var = tk.StringVar(value=category.name if category else "")
        self.sort_var = tk.StringVar(value=str(category.sort_order) if category else "0")
        self.active_var = tk.BooleanVar(value=category.is_active if category else True)
        super().__init__(
            parent,
            "Edit Category" if category else "Add Category",
            width=440,
            save_text="Save Category",
            subtitle="Categories group products on the POS screen. Lower sort numbers appear first.",
        )

    def build(self, body: ttk.Frame) -> None:
        body.columnconfigure(0, weight=1)
        ttk.Label(body, text="Category name", style="Field.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 3))
        name_entry = ttk.Entry(body, textvariable=self.name_var, style="Form.TEntry")
        name_entry.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        ttk.Label(body, text="Sort order", style="Field.TLabel").grid(row=2, column=0, sticky="w", pady=(0, 3))
        sort_entry = ttk.Entry(body, textvariable=self.sort_var, style="Form.TEntry", width=10)
        sort_entry.grid(row=3, column=0, sticky="w", pady=(0, 8))
        ttk.Label(body, text="Whole number; 0 appears before 1, 2, 3…", style="Hint.TLabel").grid(
            row=4, column=0, sticky="w"
        )
        if self._category is not None:
            ttk.Checkbutton(
                body,
                text="Category is active (shown in POS filters)",
                variable=self.active_var,
                style="Form.TCheckbutton",
            ).grid(row=5, column=0, sticky="w", pady=(10, 0))
        for entry in (name_entry, sort_entry):
            entry.bind("<Return>", lambda _event: self.submit())
        self.focus_first(name_entry)

    def on_save(self) -> object:
        sort_text = self.sort_var.get().strip() or "0"
        try:
            sort_order = int(sort_text)
        except ValueError as exc:
            raise ForgeError("Sort order must be a whole number.") from exc
        if self._category is None:
            return self._services.catalog.create_category(
                self._user, name=self.name_var.get(), sort_order=sort_order
            )
        return self._services.catalog.update_category(
            self._user,
            self._category.id,
            name=self.name_var.get(),
            sort_order=sort_order,
            is_active=self.active_var.get(),
        )


class ProductDialog(ModalDialog):
    def __init__(
        self,
        parent: tk.Misc,
        *,
        services,
        user,
        categories: list[Category],
        product: Product | None = None,
    ) -> None:
        self._services = services
        self._user = user
        self._product = product
        self.sku_var = tk.StringVar(value=product.sku if product else "")
        self.name_var = tk.StringVar(value=product.name if product else "")
        self.price_var = tk.StringVar(value=format_amount(product.price_paisa) if product else "")
        self.stock_var = tk.StringVar(value=str(product.stock_quantity) if product else "0")
        self.desc_var = tk.StringVar(value=product.description if product else "")
        self.active_var = tk.BooleanVar(value=product.is_active if product else True)
        self.made_to_order_var = tk.BooleanVar(value=product.made_to_order if product else False)

        self._category_map: dict[str, int | None] = {NO_CATEGORY_LABEL: None}
        selected_label = NO_CATEGORY_LABEL
        for category in categories:
            label = category.name if category.is_active else f"{category.name} (inactive)"
            self._category_map[label] = category.id
            if product is not None and product.category_id == category.id:
                selected_label = label
        self.category_var = tk.StringVar(value=selected_label)
        self._category_labels = tuple(self._category_map)

        super().__init__(
            parent,
            "Edit Product" if product else "Add Product",
            width=580,
            save_text="Save Product",
            subtitle=(
                "Enter the selling price in rupees (for example 550 or 550.50). "
                "Stock changes are recorded in the inventory ledger; made-to-order "
                "products (for example pizzas) do not track stock."
            ),
        )

    def build(self, body: ttk.Frame) -> None:
        body.columnconfigure(0, weight=1, uniform="pf")
        body.columnconfigure(1, weight=1, uniform="pf")

        def label(text: str, row: int, column: int) -> None:
            ttk.Label(body, text=text, style="Field.TLabel").grid(
                row=row, column=column, sticky="w", padx=(0, 12), pady=(0, 3)
            )

        def entry(variable: tk.StringVar, row: int, column: int) -> ttk.Entry:
            widget = ttk.Entry(body, textvariable=variable, style="Form.TEntry")
            widget.grid(row=row, column=column, sticky="ew", padx=(0, 12), pady=(0, 8))
            return widget

        label("SKU / code", 0, 0)
        sku_entry = entry(self.sku_var, 1, 0)
        label("Product name", 0, 1)
        name_entry = entry(self.name_var, 1, 1)

        label("Category", 2, 0)
        category_box = ttk.Combobox(
            body,
            textvariable=self.category_var,
            values=self._category_labels,
            state="readonly",
            style="Form.TCombobox",
        )
        category_box.grid(row=3, column=0, sticky="ew", padx=(0, 12), pady=(0, 8))
        label("Price (Rs.)", 2, 1)
        price_entry = entry(self.price_var, 3, 1)

        label("Stock quantity", 4, 0)
        stock_entry = entry(self.stock_var, 5, 0)
        self._stock_entry = stock_entry
        label("Description (optional)", 4, 1)
        desc_entry = entry(self.desc_var, 5, 1)

        ttk.Checkbutton(
            body,
            text="Product is active (available on the POS screen)",
            variable=self.active_var,
            style="Form.TCheckbutton",
        ).grid(row=6, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Checkbutton(
            body,
            text="Made to order (no stock tracking — for example pizzas)",
            variable=self.made_to_order_var,
            style="Form.TCheckbutton",
            command=self._sync_stock_state,
        ).grid(row=7, column=0, columnspan=2, sticky="w", pady=(2, 0))
        self._sync_stock_state()

        for widget in (sku_entry, name_entry, price_entry, stock_entry, desc_entry):
            widget.bind("<Return>", lambda _event: self.submit())
        self.focus_first(sku_entry)

    def _sync_stock_state(self) -> None:
        made_to_order = self.made_to_order_var.get()
        if made_to_order:
            self.stock_var.set("0")
            self._stock_entry.configure(state="disabled")
        else:
            self._stock_entry.configure(state="normal")

    def on_save(self) -> object:
        price = parse_money(self.price_var.get(), "price")
        made_to_order = self.made_to_order_var.get()
        if made_to_order:
            stock = 0
        else:
            stock_text = self.stock_var.get().strip() or "0"
            try:
                stock = int(stock_text)
            except ValueError as exc:
                raise ForgeError("Stock quantity must be a whole number of 0 or more.") from exc
            if stock < 0:
                raise ForgeError("Stock quantity must be a whole number of 0 or more.")
        category_id = self._category_map.get(self.category_var.get())
        values = {
            "sku": self.sku_var.get(),
            "name": self.name_var.get(),
            "price_paisa": price,
            "category_id": category_id,
            "stock_quantity": stock,
            "description": self.desc_var.get(),
            "is_active": self.active_var.get(),
            "made_to_order": made_to_order,
        }
        if self._product is None:
            return self._services.catalog.create_product(self._user, **values)
        return self._services.catalog.update_product(self._user, self._product.id, **values)


class ProductsPage(BasePage):
    def build(self, **_: object) -> None:
        self._categories: list[Category] = []
        self._products: dict[int, Product] = {}
        self._category_id: int | None = None
        self._loading_categories = False
        self.search_var = tk.StringVar()
        self.include_inactive_var = tk.BooleanVar(value=False)

        head = ttk.Frame(self, style="App.TFrame")
        head.pack(fill="x", padx=16, pady=(12, 8))
        titles = ttk.Frame(head, style="App.TFrame")
        titles.pack(side="left")
        ttk.Label(titles, text="Products & Categories", style="PageTitle.TLabel").pack(anchor="w")
        ttk.Label(
            titles,
            text="Menu items, prices and stock levels. Selling on the POS screen deducts stock automatically; made-to-order products skip stock tracking.",
            style="PageSub.TLabel",
        ).pack(anchor="w", pady=(1, 0))

        body = ttk.Frame(self, style="App.TFrame")
        body.pack(fill="both", expand=True, padx=16, pady=(0, 12))
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=0, minsize=290)
        body.columnconfigure(1, weight=1)

        # ---- categories pane ----------------------------------------------
        left = self.card(body, padding=(10, 9))
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        left.rowconfigure(1, weight=1)
        left.columnconfigure(0, weight=1)
        ttk.Label(left, text="Categories", style="CardTitle.TLabel").grid(row=0, column=0, sticky="w")
        wrap, self._cat_tree = self.make_tree(
            left,
            ("name", "items"),
            {"name": "Category", "items": "Items"},
            {"name": 180, "items": 55},
            anchors={"items": "center"},
            stretch={"name": True},
            height=14,
        )
        wrap.grid(row=1, column=0, sticky="nsew", pady=(6, 6))
        self._cat_tree.bind("<<TreeviewSelect>>", self._on_category_select)
        self._cat_tree.bind("<Double-1>", lambda _event: self._edit_category())

        cat_buttons = ttk.Frame(left, style="Card.TFrame")
        cat_buttons.grid(row=2, column=0, sticky="ew")
        ttk.Button(
            cat_buttons, text="Add", style="SmallGhost.TButton", command=self._add_category, cursor="hand2"
        ).pack(side="left")
        ttk.Button(
            cat_buttons, text="Edit", style="SmallGhost.TButton", command=self._edit_category, cursor="hand2"
        ).pack(side="left", padx=(6, 0))
        ttk.Button(
            cat_buttons, text="Delete", style="SmallDanger.TButton", command=self._delete_category, cursor="hand2"
        ).pack(side="right")

        # ---- products pane ------------------------------------------------
        right = self.card(body, padding=(10, 9))
        right.grid(row=0, column=1, sticky="nsew")
        right.rowconfigure(1, weight=1)
        right.columnconfigure(0, weight=1)

        toolbar = ttk.Frame(right, style="Card.TFrame")
        toolbar.grid(row=0, column=0, sticky="ew")
        ttk.Label(toolbar, text="Search", style="CardText.TLabel").pack(side="left", padx=(0, 5))
        search_entry = ttk.Entry(toolbar, textvariable=self.search_var, style="Form.TEntry", width=24)
        search_entry.pack(side="left")
        ttk.Checkbutton(
            toolbar,
            text="Show inactive",
            variable=self.include_inactive_var,
            style="Form.TCheckbutton",
            command=self._load_products,
        ).pack(side="left", padx=(12, 0))
        ttk.Button(
            toolbar, text="Delete", style="SmallDanger.TButton", command=self._delete_product, cursor="hand2"
        ).pack(side="right")
        ttk.Button(
            toolbar, text="Edit", style="SmallGhost.TButton", command=self._edit_product, cursor="hand2"
        ).pack(side="right", padx=(0, 6))
        ttk.Button(
            toolbar, text="Add Product", style="SmallPrimary.TButton", command=self._add_product, cursor="hand2"
        ).pack(side="right", padx=(0, 6))

        wrap, self._product_tree = self.make_tree(
            right,
            ("sku", "name", "category", "price", "stock", "status"),
            {
                "sku": "SKU",
                "name": "Product",
                "category": "Category",
                "price": "Price",
                "stock": "Stock",
                "status": "Status",
            },
            {"sku": 95, "name": 220, "category": 125, "price": 95, "stock": 90, "status": 105},
            anchors={"price": "e", "stock": "e"},
            stretch={"name": True},
            height=14,
        )
        wrap.grid(row=1, column=0, sticky="nsew", pady=(8, 6))
        self._product_tree.tag_configure("muted", foreground=COLORS["muted"])
        self._product_tree.tag_configure("out", foreground=COLORS["error"])
        self._product_tree.bind("<Double-1>", lambda _event: self._edit_product())
        self._product_tree.bind("<Return>", lambda _event: self._edit_product())

        ttk.Label(
            right,
            text="Deleting a product that has sales or stock history hides it from the menu instead of removing the record.",
            style="CardText.TLabel",
        ).grid(row=2, column=0, sticky="w")

        self.search_var.trace_add("write", lambda *_: self._load_products())
        self._reload_categories()

    # ------------------------------------------------------------- category
    def _reload_categories(self, select_product_id: int | None = None) -> None:
        try:
            self._categories = self.services.catalog.list_categories(include_inactive=True)
        except ForgeError as exc:
            self.show_error(exc)
            return
        if self._category_id is not None and all(c.id != self._category_id for c in self._categories):
            self._category_id = None

        self._loading_categories = True
        try:
            self._cat_tree.delete(*self._cat_tree.get_children())
            active_products = sum(c.product_count for c in self._categories)
            self._cat_tree.insert(
                "", "end", iid="all", values=("All products", active_products), tags=("odd",)
            )
            for index, category in enumerate(self._categories):
                label = category.name if category.is_active else f"{category.name} (inactive)"
                self._cat_tree.insert(
                    "",
                    "end",
                    iid=str(category.id),
                    values=(label, category.product_count),
                    tags=("odd",) if index % 2 == 0 else (),
                )
            target = "all" if self._category_id is None else str(self._category_id)
            if self._cat_tree.exists(target):
                self._cat_tree.selection_set(target)
                self._cat_tree.see(target)
        finally:
            self._loading_categories = False
        self._load_products(select_product_id)

    def _on_category_select(self, _event: object = None) -> None:
        if self._loading_categories:
            return
        selection = self._cat_tree.selection()
        if not selection:
            return
        value = selection[0]
        new_id = None if value == "all" else int(value)
        if new_id == self._category_id:
            return
        self._category_id = new_id
        self._load_products()

    def _selected_category(self) -> Category | None:
        selection = self._cat_tree.selection()
        if not selection or selection[0] == "all":
            return None
        wanted = int(selection[0])
        for category in self._categories:
            if category.id == wanted:
                return category
        return None

    def _add_category(self) -> None:
        created = CategoryDialog.show(self, services=self.services, user=self.user)
        if created is not None:
            self._reload_categories()

    def _edit_category(self) -> None:
        category = self._selected_category()
        if category is None:
            self.show_error(ForgeError("Select a category to edit (All products cannot be edited)."))
            return
        updated = CategoryDialog.show(
            self, services=self.services, user=self.user, category=category
        )
        if updated is not None:
            self._reload_categories()

    def _delete_category(self) -> None:
        category = self._selected_category()
        if category is None:
            self.show_error(ForgeError("Select a category to delete (All products cannot be deleted)."))
            return
        confirmed = messagebox.askyesno(
            "Delete Category",
            f"Delete the category “{category.name}”?\n\n"
            "A category that still has products cannot be deleted.",
            parent=self,
        )
        if not confirmed:
            return
        try:
            self.services.catalog.delete_category(self.user, category.id)
        except ForgeError as exc:
            self.show_error(exc)
            return
        if self._category_id == category.id:
            self._category_id = None
        self._reload_categories()

    # -------------------------------------------------------------- products
    def _selected_product(self) -> Product | None:
        selection = self._product_tree.selection()
        if not selection:
            return None
        return self._products.get(int(selection[0]))

    def _load_products(self, select_id: int | None = None) -> None:
        if not hasattr(self, "_product_tree"):
            return
        search = self.search_var.get().strip() or None
        try:
            products = self.services.catalog.list_products(
                search=search,
                category_id=self._category_id,
                include_inactive=self.include_inactive_var.get(),
            )
        except ForgeError as exc:
            self.show_error(exc)
            return
        self._products = {product.id: product for product in products}
        self._product_tree.delete(*self._product_tree.get_children())
        for index, product in enumerate(products):
            if not product.is_active:
                status, extra = "Inactive", ("muted",)
            elif product.made_to_order:
                status, extra = "Made to order", ()
            elif product.stock_quantity <= 0:
                status, extra = "Out of stock", ("out",)
            else:
                status, extra = "Active", ()
            tags: tuple[str, ...] = (("odd",) if index % 2 else ()) + extra
            self._product_tree.insert(
                "",
                "end",
                iid=str(product.id),
                values=(
                    product.sku,
                    product.name,
                    product.category_name or "—",
                    self.money(product.price_paisa),
                    "—" if product.made_to_order else product.stock_quantity,
                    status,
                ),
                tags=tags,
            )
        if select_id is not None and self._product_tree.exists(str(select_id)):
            self._product_tree.selection_set(str(select_id))
            self._product_tree.see(str(select_id))

    def _add_product(self) -> None:
        created = ProductDialog.show(
            self, services=self.services, user=self.user, categories=self._categories
        )
        if created is not None:
            self._reload_categories(select_product_id=getattr(created, "id", None))

    def _edit_product(self) -> None:
        product = self._selected_product()
        if product is None:
            self.show_error(ForgeError("Select a product to edit."))
            return
        updated = ProductDialog.show(
            self,
            services=self.services,
            user=self.user,
            categories=self._categories,
            product=product,
        )
        if updated is not None:
            self._reload_categories(select_product_id=getattr(updated, "id", None))

    def _delete_product(self) -> None:
        product = self._selected_product()
        if product is None:
            self.show_error(ForgeError("Select a product to delete."))
            return
        confirmed = messagebox.askyesno(
            "Delete Product",
            f"Delete “{product.name}” ({product.sku})?\n\n"
            "If sales or stock history refer to it, the product is hidden from the menu instead of being removed.",
            parent=self,
        )
        if not confirmed:
            return
        try:
            message = self.services.catalog.delete_product(self.user, product.id)
        except ForgeError as exc:
            self.show_error(exc)
            return
        self._reload_categories()
        messagebox.showinfo("ForgePOS", message, parent=self)

"""Workspace pages shown inside the ForgePOS main shell."""

from forgepos.ui.pages.base import BasePage
from forgepos.ui.pages.customers_page import CustomersPage
from forgepos.ui.pages.dashboard_page import DashboardPage
from forgepos.ui.pages.orders_page import OrdersPage
from forgepos.ui.pages.pos_page import POSPage
from forgepos.ui.pages.products_page import ProductsPage
from forgepos.ui.pages.register_page import RegisterPage
from forgepos.ui.pages.sales_page import SalesPage
from forgepos.ui.pages.settings_page import SettingsPage
from forgepos.ui.pages.users_page import UsersPage

PAGE_CLASSES: dict[str, type[BasePage]] = {
    "dashboard": DashboardPage,
    "pos": POSPage,
    "orders": OrdersPage,
    "sales": SalesPage,
    "products": ProductsPage,
    "customers": CustomersPage,
    "register": RegisterPage,
    "users": UsersPage,
    "settings": SettingsPage,
}

__all__ = [
    "BasePage",
    "CustomersPage",
    "DashboardPage",
    "OrdersPage",
    "PAGE_CLASSES",
    "POSPage",
    "ProductsPage",
    "RegisterPage",
    "SalesPage",
    "SettingsPage",
    "UsersPage",
]

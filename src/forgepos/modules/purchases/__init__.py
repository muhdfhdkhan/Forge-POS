"""Purchases module: suppliers, stock purchases and purchase voids.

Expense records live in :mod:`forgepos.modules.expenses`; the legacy expense
names are re-exported here so older imports continue to work.
"""

from forgepos.modules.expenses import (
    EXPENSE_CATEGORIES,
    EXPENSE_PAID_FROM_LABELS,
    Expense,
)
from forgepos.modules.purchases.service import (
    PAID_FROM_LABELS,
    PURCHASE_STATUS_LABELS,
    Purchase,
    PurchaseItem,
    PurchaseItemInput,
    PurchaseService,
    Supplier,
)

__all__ = [
    "EXPENSE_CATEGORIES",
    "EXPENSE_PAID_FROM_LABELS",
    "PAID_FROM_LABELS",
    "PURCHASE_STATUS_LABELS",
    "Expense",
    "Purchase",
    "PurchaseItem",
    "PurchaseItemInput",
    "PurchaseService",
    "Supplier",
]

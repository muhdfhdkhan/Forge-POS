"""Money helpers. All amounts are stored and calculated as integer paisa.

1 rupee = 100 paisa. Binary floating point is never used for totals.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def rupees_to_paisa(value: str | int | float | Decimal) -> int:
    """Convert a rupee amount (for example ``"1250.50"``) to integer paisa.

    Raises ``ValueError`` with a user-friendly message when the input is not a
    valid finite number.
    """
    text = str(value).strip().replace(",", "")
    if not text:
        raise ValueError("Enter an amount.")
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError("Enter a valid amount.") from exc
    if not amount.is_finite():
        raise ValueError("Enter a valid amount.")
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def format_amount(paisa: int) -> str:
    """Format integer paisa as ``1,250.50`` (no currency symbol)."""
    value = int(paisa)
    sign = "-" if value < 0 else ""
    rupees, fraction = divmod(abs(value), 100)
    return f"{sign}{rupees:,}.{fraction:02d}"


def format_money(paisa: int, symbol: str = "Rs.") -> str:
    """Format integer paisa as ``Rs. 1,250.50``."""
    value = int(paisa)
    if value < 0:
        return f"-{symbol} {format_amount(-value)}"
    return f"{symbol} {format_amount(value)}"

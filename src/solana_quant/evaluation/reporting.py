"""Stable decimal formatting for evaluation reports."""

from decimal import ROUND_HALF_EVEN, Context, Decimal


def report_decimal(value: Decimal) -> str:
    """Round a finite decimal to eight fractional digits for display."""
    context = Context(prec=max(9, value.adjusted() + 10), rounding=ROUND_HALF_EVEN)
    rounded = context.quantize(value, Decimal("1E-8"))
    return format(rounded if rounded else rounded.copy_abs(), "f")

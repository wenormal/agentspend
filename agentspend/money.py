"""The limits on amounts and token counts, and the context for money arithmetic.

With these limits every sum and product of money is exact in 60 digits.
"""

from __future__ import annotations

import functools
from decimal import (
    MAX_EMAX, MIN_EMIN, ROUND_CEILING, Context, Decimal, localcontext,
)

MAX_WHOLE_DIGITS = 12
MAX_DECIMALS = 12
MAX_TOKENS = 1_000_000_000_000_000
_CONTEXT = Context(prec=60, Emax=MAX_EMAX, Emin=MIN_EMIN)
_SMALLEST = Decimal(1).scaleb(-MAX_DECIMALS)


def exact(func):
    """Run func under the money context. Not for generators."""

    @functools.wraps(func)
    def inner(*args, **kwargs):
        with localcontext(_CONTEXT):
            return func(*args, **kwargs)

    return inner


def check_amount(
    value: Decimal, name: str, decimals: int | None = MAX_DECIMALS
) -> Decimal:
    """value, or ValueError naming the field and the limit it is over.

    decimals None sets no limit on the decimals.
    """
    if value.is_nan():
        raise ValueError(f"{name} must be a number")
    if value.is_infinite() or (value and value.adjusted() >= MAX_WHOLE_DIGITS):
        raise ValueError(
            f"{name} is over the limit of {MAX_WHOLE_DIGITS} digits before the point"
        )
    if decimals is not None and -value.as_tuple().exponent > decimals:
        raise ValueError(f"{name} is over the limit of {decimals} decimals")
    return value


def check_count(value: int, name: str) -> int:
    """value, or ValueError when a token count is over the limit."""
    if value > MAX_TOKENS:
        raise ValueError(f"{name} is over the limit of {MAX_TOKENS:,}")
    return value


@exact
def round_up(value: Decimal) -> Decimal:
    """value with at most MAX_DECIMALS decimals, rounded up.

    value must be within the limit on digits before the point.
    """
    if -value.as_tuple().exponent <= MAX_DECIMALS:
        return value
    return value.quantize(_SMALLEST, rounding=ROUND_CEILING)

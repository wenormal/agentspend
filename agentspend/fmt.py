"""One place for how amounts, counts, percents and tables are written.

Amounts: two decimals from 1, four under 1, thousands commas, the currency
code after the figure. A known cost too small for four decimals is written
``<0.0001``, never ``0.00``. An unknown cost is ``n/a``.

In a table all amounts have the decimals of the total, and the printed rows
add up to the printed total and their shares to 100.0%.
"""

from __future__ import annotations

import textwrap
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal
from typing import Sequence

from agentspend.money import exact

WIDTH = 72
NA = "n/a"
_TWO = Decimal("0.01")
_FOUR = Decimal("0.0001")
_ONE_DP = Decimal("0.1")
# Remainders closer than this are a tie: a share is a division, so not exact.
_TIE = Decimal("1E-18")


def one_line(text: str) -> str:
    """text with every control or line break character made a space."""
    return "".join(c if c.isprintable() else " " for c in text)


@exact
def format_number(value: Decimal | None) -> str:
    """The figure of an amount with no currency code."""
    if value is None:
        return NA
    small = value.quantize(_FOUR, rounding=ROUND_HALF_UP)
    if abs(small) >= 1:
        return f"{value.quantize(_TWO, rounding=ROUND_HALF_UP):,}"
    if small == 0 and value != 0:
        return "<0.0001"
    return f"{small:,}"


def format_amount(value: Decimal | None, currency: str = "USD") -> str:
    """An amount such as ``1,234.56 USD``, or ``n/a`` when unknown."""
    if value is None:
        return NA
    return f"{format_number(value)} {one_line(currency)}"


def format_count(n: int) -> str:
    return f"{n:,}"


def plural(n: int, one: str, many: str) -> str:
    """``1 record`` or ``2 records``, with a thousands comma."""
    return f"{n:,} {one if n == 1 else many}"


@exact
def apportion(
    values: Sequence[Decimal], unit: Decimal, total: Decimal
) -> list[Decimal]:
    """values as multiples of unit that add up to total, rounded half up.

    Each value is rounded down to the unit. The units still missing go one
    each to the values with the largest remainders, and on a tie to the
    earlier one. A row may differ from its own rounding by one unit, because
    the rows add up. Raises ValueError when values do not add up to total.
    """
    rounded = [v.quantize(unit, rounding=ROUND_FLOOR) for v in values]
    target = total.quantize(unit, rounding=ROUND_HALF_UP)
    missing = int((target - sum(rounded, Decimal(0))) / unit)
    if not 0 <= missing <= len(rounded):
        raise ValueError("the values do not add up to the total")
    order = sorted(
        range(len(rounded)),
        key=lambda i: (-(values[i] - rounded[i]).quantize(_TIE), i),
    )
    for i in order[:missing]:
        rounded[i] += unit
    return rounded


def _column(
    values: Sequence[Decimal | None], unit: Decimal, total: Decimal
) -> list[str]:
    """Figures of one table column. None is n/a and takes no part in the sum."""
    rounded = iter(apportion([v for v in values if v is not None], unit, total))
    cells = []
    for value in values:
        if value is None:
            cells.append(NA)
            continue
        shown = next(rounded)
        cells.append(f"<{unit}" if shown == 0 and value > 0 else f"{shown:,}")
    return cells


@exact
def amount_column(
    values: Sequence[Decimal | None], total: Decimal | None
) -> list[str]:
    """Row amounts: two decimals when the total prints with two, else four."""
    if total is None:
        return [NA] * len(values)
    two = abs(total.quantize(_FOUR, rounding=ROUND_HALF_UP)) >= 1
    return _column(values, _TWO if two else _FOUR, total)


@exact
def share_column(
    values: Sequence[Decimal | None], total: Decimal | None
) -> list[str]:
    """Each value as a percent of total with one decimal, adding to 100.0."""
    if not total:
        return [NA] * len(values)
    shares = [None if v is None else v * 100 / total for v in values]
    cells = _column(shares, _ONE_DP, Decimal(100))
    return [c if c == NA else f"{c}%" for c in cells]


@exact
def format_rate(value: Decimal) -> str:
    """A ratio from 0 to 1 as a percent with one decimal."""
    return f"{(value * 100).quantize(_ONE_DP, rounding=ROUND_HALF_UP)}%"


def align_decimal(cells: Sequence[str]) -> list[str]:
    """Pad figures to one width so the decimal points line up.

    The whole part is right-aligned and the fraction left-aligned, padded
    with spaces to the longest fraction. Text such as ``n/a`` is right-aligned.
    """
    split = []
    for cell in cells:
        whole, dot, frac = cell.partition(".")
        numeric = bool(dot) and frac.isdigit() and whole.lstrip("<").replace(",", "").isdigit()
        split.append((cell, whole, frac, numeric))
    whole_w = max((len(w) for _, w, _, num in split if num), default=0)
    frac_w = max((len(f) for _, _, f, num in split if num), default=0)
    aligned = []
    for cell, whole, frac, numeric in split:
        aligned.append(
            whole.rjust(whole_w) + "." + frac.ljust(frac_w) if numeric else cell
        )
    width = max((len(a) for a in aligned), default=0)
    return [a.rjust(width) for a in aligned]


def render_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    decimal_cols: Sequence[int] = (),
    indent: int = 2,
) -> list[str]:
    """Lay out a table. Column 0 is left-aligned text, the rest right-aligned.

    A column in decimal_cols is aligned on its decimal point. The table
    widens to fit its longest cell; no cell is ever cut.
    """
    headers = [one_line(h) for h in headers]
    rows = [[one_line(cell) for cell in row] for row in rows]
    columns = [list(col) for col in zip(*rows)] if rows else [[] for _ in headers]
    for i in decimal_cols:
        columns[i] = align_decimal(columns[i])
    widths = [
        max([len(headers[i])] + [len(c) for c in columns[i]])
        for i in range(len(headers))
    ]
    pad = " " * indent

    def line(cells: Sequence[str]) -> str:
        parts = [cells[0].ljust(widths[0])]
        parts += [cells[i].rjust(widths[i]) for i in range(1, len(cells))]
        return (pad + "  ".join(parts)).rstrip()

    out = [line(headers)]
    for r in range(len(rows)):
        out.append(line([columns[i][r] for i in range(len(headers))]))
    return out


def wrap_field(head: str, paren: str, cont_indent: int) -> list[str]:
    """``head paren`` on one line if it fits in 72 columns, else wrapped.

    First try the parenthetical whole on its own line; only if that is still
    too wide, wrap word by word. Names are never cut.
    """
    one = f"{head} {paren}" if paren else head
    if len(one) <= WIDTH:
        return [one]
    pad = " " * cont_indent
    if len(pad) + len(paren) <= WIDTH:
        return [head, pad + paren]
    return textwrap.wrap(
        one, width=WIDTH, subsequent_indent=pad,
        break_long_words=False, break_on_hyphens=False,
    )

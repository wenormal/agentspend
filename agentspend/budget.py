"""Monthly spend caps: may an agent or a project spend a little more.

The answer is yes, no, or cannot decide. It is never yes while the spend
against a cap is unknown, or when it depends on which cache write price
applies. Caps are per UTC calendar month. See docs/budgets.md.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from agentspend.fmt import one_line
from agentspend.money import check_amount, exact, round_up
from agentspend.price import PriceTable
from agentspend.types import PriceError, Record
from agentspend.yamlread import RepeatedKey, YamlError, read_yaml

_KINDS = ("agent", "project")
_CAP = re.compile(r"[0-9]+(\.[0-9]+)?")
_MONTH = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")
_CENT = Decimal("0.01")
_FINE = Decimal("0.0001")
# The share of a cap from which the cap is near.
_NEAR = Decimal("0.8")
# Decimals a yes may use to show that something is left.
_PLACES = (2, 4, 6, 8, 10, 12)


class BudgetFileError(ValueError):
    """A budgets file is not usable."""

    def __init__(self, path: str, reason: str) -> None:
        super().__init__(f"{path}: {reason}")
        self.path = path
        self.reason = reason


class CurrencyError(ValueError):
    """The budgets and the prices are in different currencies."""


@dataclass(frozen=True)
class Budgets:
    """caps maps ("agent" or "project", name) to a monthly cap."""

    currency: str
    caps: Mapping[tuple[str, str], Decimal]


@dataclass(frozen=True)
class Unpriced:
    count: int = 0
    models: tuple[str, ...] = ()


@exact
def at_warning_mark(spent: Decimal, cap: Decimal) -> bool:
    """True when spent is at 80 percent of the cap or more."""
    return spent >= cap * _NEAR


@dataclass(frozen=True)
class Verdict:
    """allowed is True, False, or None when it cannot be decided.

    cap, spent and spent_high are None when no cap is set: the records are not
    read then. spent is the priced spend only, with cache writes that have no
    split at the lower price; spent_high has them at the higher price. reason
    is one line of plain words. others holds (name, records) for records of
    the month under a name that differs from the asked one only by case or by
    blanks at its ends. They are not counted.
    """

    allowed: bool | None
    name: str
    month: str
    spent: Decimal | None
    spent_high: Decimal | None
    cap: Decimal | None
    estimate: Decimal
    unpriced: Unpriced
    reason: str
    others: tuple[tuple[str, int], ...] = ()

    @property
    def near_cap(self) -> bool:
        """Allowed, and the higher spend is at the warning mark or over it."""
        return (
            self.allowed is True
            and self.cap is not None
            and at_warning_mark(self.spent_high, self.cap)
        )


def blank_name(label: str, name: str) -> str:
    """The reason a name with a blank at an end is refused."""
    return f'{label} has a blank at its start or end: "{one_line(name)}"'


def _read_budgets_yaml(path: str) -> Any:
    try:
        return read_yaml(path)
    except RepeatedKey as exc:
        where = ""
        if exc.where[:1] == ("budgets",) and len(exc.where) > 1:
            where = f"entry {exc.where[1] + 1}: "
        raise BudgetFileError(path, f"{where}{exc}") from None
    except YamlError as exc:
        raise BudgetFileError(path, str(exc)) from None


def _known_keys(path: str, data: dict, allowed: tuple[str, ...], where: str) -> None:
    for key in data:
        if key not in allowed:
            raise BudgetFileError(path, f"{where}unknown key: {one_line(str(key))}")


def load_budgets(path: str | Path) -> Budgets:
    """Read a budgets file. A missing or bad file raises BudgetFileError."""
    path = str(path)
    data = _read_budgets_yaml(path)
    if not isinstance(data, dict):
        raise BudgetFileError(path, "top level must hold currency and budgets")
    _known_keys(path, data, ("currency", "budgets"), "")
    currency = data.get("currency")
    if not isinstance(currency, str) or not currency:
        raise BudgetFileError(path, "currency is missing")
    entries = data.get("budgets")
    if not isinstance(entries, list):
        raise BudgetFileError(path, "budgets must be a list")
    caps: dict[tuple[str, str], Decimal] = {}
    for number, entry in enumerate(entries, start=1):
        where = f"entry {number}: "
        if not isinstance(entry, dict):
            raise BudgetFileError(path, where + "must be a mapping")
        _known_keys(path, entry, (*_KINDS, "monthly_cap"), where)
        kinds = [k for k in _KINDS if k in entry]
        if len(kinds) != 1:
            raise BudgetFileError(path, where + "name exactly one of agent or project")
        kind = kinds[0]
        name = entry[kind]
        if not isinstance(name, str) or not name:
            raise BudgetFileError(path, where + f"{kind} must be a name")
        if name != name.strip():
            raise BudgetFileError(path, where + blank_name(kind, name))
        cap = entry.get("monthly_cap")
        if not isinstance(cap, str) or not _CAP.fullmatch(cap) or Decimal(cap) <= 0:
            raise BudgetFileError(
                path,
                where + 'monthly_cap must be a decimal string above zero such as "50.00"',
            )
        try:
            check_amount(Decimal(cap), "monthly_cap")
        except ValueError as exc:
            raise BudgetFileError(path, where + str(exc)) from None
        if (kind, name) in caps:
            raise BudgetFileError(path, f"two caps for {kind} {one_line(name)}")
        caps[(kind, name)] = Decimal(cap)
    return Budgets(currency, caps)


def parse_estimate(value: Any) -> Decimal:
    """The estimated cost of the next call. Zero or more, never a float.

    At most 12 digits before the point. More than 12 decimals are rounded up
    to 12.
    """
    if isinstance(value, (bool, float)):
        raise ValueError("estimate must be a Decimal, a whole number or a string")
    try:
        estimate = Decimal(value)
    except (InvalidOperation, TypeError):
        raise ValueError("estimate must be zero or more") from None
    if not estimate.is_finite() or estimate < 0:
        raise ValueError("estimate must be zero or more")
    if not estimate:
        return Decimal(0)
    check_amount(estimate, "estimate", decimals=None)
    # Rounding up may add a digit, so the limit is checked again.
    return check_amount(round_up(estimate), "estimate")


def parse_month(value: str | None) -> str:
    """value as YYYY-MM, or the current UTC month when it is None."""
    if value is None:
        return month_of(datetime.now(timezone.utc))
    if not _MONTH.fullmatch(value):
        raise ValueError(f'bad month "{one_line(value)}". Use YYYY-MM.')
    return value


def month_of(ts: datetime) -> str:
    utc = ts.astimezone(timezone.utc)
    return f"{utc.year:04d}-{utc.month:02d}"


def _rounded(
    spent: Decimal, cap: Decimal, estimate: Decimal, unit: Decimal
) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """spent, cap, estimate and what is left, as printed.

    Spend and the call are rounded up and the cap down, so rounding never
    shows more room than there is. Left is worked out from the printed
    figures, so they add up.
    """
    s = spent.quantize(unit, rounding=ROUND_CEILING)
    c = cap.quantize(unit, rounding=ROUND_FLOOR)
    e = estimate.quantize(unit, rounding=ROUND_CEILING)
    return s, c, e, c - s - e


def _needs_fine(*values: Decimal) -> bool:
    return any(0 < v < _CENT for v in values)


def _refusal_figures(
    spent: Decimal, cap: Decimal, estimate: Decimal
) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    unit = _FINE if _needs_fine(spent, cap, estimate) else _CENT
    return _rounded(spent, cap, estimate, unit)


def _refusal(spent: Decimal, cap: Decimal, estimate: Decimal, currency: str) -> str:
    """The line for a refusal. A zero estimate is not mentioned."""
    s, c, e, _ = _refusal_figures(spent, cap, estimate)
    head = f"spent {s:,f} of {c:,f} {currency}"
    if spent >= cap:
        return f"{head}. The cap is reached."
    call = f", this call {e:,f}" if estimate else ""
    return f"{head}{call}. It would reach the cap."


def _room_figures(
    spent: Decimal, cap: Decimal, estimate: Decimal
) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """spent, cap, estimate and left for a yes, with something left to show."""
    fine = _needs_fine(spent, cap, estimate, cap - spent - estimate)
    for places in _PLACES[1 if fine else 0:]:
        figures = _rounded(spent, cap, estimate, Decimal(1).scaleb(-places))
        if figures[3] > 0:
            return figures
    return spent, cap, estimate, cap - spent - estimate


def _room(spent: Decimal, cap: Decimal, estimate: Decimal, currency: str) -> str:
    """The line for a yes: what is spent and what is left."""
    s, c, e, left = _room_figures(spent, cap, estimate)
    head = f"spent {s:,f} of {c:,f} {currency}"
    if estimate:
        return f"{head}, this call {e:,f}, left after it {left:,f}"
    return f"{head}, left {left:,f}"


def _between_figures(
    low: Decimal, high: Decimal, cap: Decimal, estimate: Decimal
) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """low, high, cap and estimate as printed."""
    fine = _needs_fine(low, high, cap, estimate) or (
        low.quantize(_CENT, rounding=ROUND_CEILING)
        == high.quantize(_CENT, rounding=ROUND_CEILING)
    )
    unit = _FINE if fine else _CENT
    lo = low.quantize(unit, rounding=ROUND_CEILING)
    hi, c, e, _ = _rounded(high, cap, estimate, unit)
    return lo, hi, c, e


def _between(
    low: Decimal, high: Decimal, cap: Decimal, estimate: Decimal, currency: str
) -> str:
    """The spend at the two cache write prices, against the cap.

    A zero estimate is not mentioned.
    """
    lo, hi, c, e = _between_figures(low, high, cap, estimate)
    call = f", this call {e:,f}" if estimate else ""
    return f"Spend is between {lo:,f} and {hi:,f} of {c:,f} {currency}{call}."


@exact
def percent_used(spent: Decimal, cap: Decimal) -> Decimal:
    """spent as a percent of cap with one decimal, rounded down."""
    return (spent * 100 / cap).quantize(Decimal("0.1"), rounding=ROUND_FLOOR)


@exact
def shown_figures(answer: Verdict) -> tuple[str, str, Decimal]:
    """The spend and cap that budget check prints for a capped name, and percent.

    A yes shows the higher spend. A no and a cannot decide show the lower one.
    """
    cap, estimate = answer.cap, answer.estimate
    spent = answer.spent_high if answer.allowed else answer.spent
    if answer.allowed:
        s, c = _room_figures(spent, cap, estimate)[:2]
    elif answer.allowed is None and not answer.unpriced.count:
        s, _, c, _ = _between_figures(spent, answer.spent_high, cap, estimate)
    else:
        s, c = _refusal_figures(spent, cap, estimate)[:2]
    return f"{s:,f}", f"{c:,f}", percent_used(spent, cap)


def others_note(answer: Verdict, form: Callable[[str], str]) -> str:
    """The records under names close to the capped one. form writes a name."""
    n = sum(count for _, count in answer.others)
    under = ", ".join(form(other) for other, _ in answer.others)
    what = "record" if n == 1 else "records"
    return (
        f"{n:,} {what} of {answer.month} under {under} "
        f"{'is' if n == 1 else 'are'} not counted for {form(answer.name)}"
    )


def reason_parts(answer: Verdict) -> list[tuple[str, bool]]:
    """The reason of a cannot decide, cut so that each name stands alone.

    Each part is (text, True when it is a name).
    """
    head, tail = answer.reason.split(" of ", 1)
    name = one_line(answer.name)
    tail = tail[len(name):]
    parts = [(f"{head} of ", False), (name, True)]
    if not answer.unpriced.count:
        return parts + [(tail, False)]
    parts.append((tail[: tail.index("(") + 1], False))
    for i, model in enumerate(answer.unpriced.models):
        if i:
            parts.append((", ", False))
        parts.append((one_line(model), True))
    return parts + [("). Add a price row.", False)]


class Sums:
    """The running spend of one name in one month.

    others counts the records under names that differ from it only by case or
    by blanks at their ends. Add to it under the money context.
    """

    def __init__(self) -> None:
        self.spent = self.spent_high = Decimal(0)
        self.count = self.unsplit = 0
        self.models: set[str] = set()
        self.others: dict[str, int] = {}

    def add(self, low: Decimal, high: Decimal) -> None:
        self.spent += low
        self.spent_high += high
        self.unsplit += low != high

    def add_unpriced(self, model: str) -> None:
        self.count += 1
        self.models.add(model)

    def add_other(self, name: str) -> None:
        self.others[name] = self.others.get(name, 0) + 1

    def verdict(
        self, name: str, month: str, cap: Decimal, estimate: Decimal, currency: str
    ) -> Verdict:
        return decide(
            name, month, cap, self.spent, self.spent_high,
            Unpriced(self.count, tuple(sorted(self.models))), self.unsplit,
            estimate, currency, tuple(sorted(self.others.items())),
        )


@exact
def decide(
    name: str,
    month: str,
    cap: Decimal,
    spent: Decimal,
    spent_high: Decimal,
    unpriced: Unpriced,
    unsplit: int,
    estimate: Decimal,
    currency: str,
    others: tuple[tuple[str, int], ...] = (),
) -> Verdict:
    """The answer for a name with a cap, from the sums of its month.

    In order: low spend at or over the cap is a no; any record with no price
    means it cannot be decided; low spend plus estimate at or over the cap is a
    no; high spend plus estimate at or over the cap cannot be decided; else
    yes. unsplit is the number of records whose two costs differ.
    """
    count = unpriced.count
    if spent >= cap:
        allowed, reason = False, _refusal(spent, cap, estimate, currency)
    elif count:
        what = "record" if count == 1 else "records"
        have = "has" if count == 1 else "have"
        allowed = None
        reason = (
            f"{count:,} {what} of {name} in {month} {have} no price "
            f"({', '.join(unpriced.models)}). Add a price row."
        )
    elif spent + estimate >= cap:
        allowed, reason = False, _refusal(spent, cap, estimate, currency)
    elif spent_high + estimate >= cap:
        what = "record" if unsplit == 1 else "records"
        does = "does" if unsplit == 1 else "do"
        allowed = None
        reason = (
            f"{unsplit:,} {what} of {name} in {month} {does} not say which cache "
            f"write price applies. {_between(spent, spent_high, cap, estimate, currency)}"
        )
    else:
        allowed, reason = True, _room(spent_high, cap, estimate, currency)
    return Verdict(
        allowed, name, month, spent, spent_high, cap, estimate, unpriced,
        one_line(reason), others,
    )


def same_currency(budgets: Budgets, prices: PriceTable) -> None:
    """CurrencyError when the budgets and the prices differ in currency."""
    if budgets.currency != prices.currency:
        raise CurrencyError(
            f"budgets are in {one_line(budgets.currency)} and prices in "
            f"{one_line(prices.currency)}. Use one currency."
        )


@exact
def check(
    records: Iterable[Record],
    prices: PriceTable,
    budgets: Budgets,
    *,
    agent: str | None = None,
    project: str | None = None,
    estimate: Decimal = Decimal(0),
    month: str | None = None,
) -> Verdict:
    """Decide whether one agent or one project may spend estimate more.

    A record with cache writes and no split has a low and a high cost. In
    order: no cap for the name, but one that differs only by case, cannot be
    decided; no cap for the name is a yes; low spend at or over the cap is a no;
    any record of the name in the month with no price means it cannot be
    decided; low spend plus estimate at or over the cap is a no; high spend
    plus estimate at or over the cap cannot be decided; else yes. records is
    read once, one at a time.
    """
    if (agent is None) == (project is None):
        raise ValueError("give exactly one of agent or project")
    kind, name = ("agent", agent) if agent is not None else ("project", project)
    if not name:
        raise ValueError(f"{kind} must be a name")
    if name != name.strip():
        raise ValueError(blank_name(kind, name))
    estimate = parse_estimate(estimate)
    month = parse_month(month)
    same_currency(budgets, prices)
    cap = budgets.caps.get((kind, name))
    if cap is None:
        close = sorted(
            other for k, other in budgets.caps
            if k == kind and other.casefold() == name.casefold()
        )
        if close:
            return Verdict(
                None, name, month, None, None, None, estimate, Unpriced(),
                f'no cap for "{one_line(name)}", but there is one for '
                f'"{one_line(close[0])}". Use the exact name.',
            )
        return Verdict(True, name, month, None, None, None, estimate, Unpriced(),
                       f"no cap is set for {one_line(name)}")

    sums = Sums()
    for rec in records:
        own = getattr(rec, kind)
        if own != name:
            if own.strip().casefold() == name.casefold() and month_of(rec.ts) == month:
                sums.add_other(own)
            continue
        if month_of(rec.ts) != month:
            continue
        try:
            low, high = prices.cost_range(rec)
        except PriceError:
            sums.add_unpriced(rec.model)
        else:
            sums.add(low, high)
    return sums.verdict(name, month, cap, estimate, prices.currency)

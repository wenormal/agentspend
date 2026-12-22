"""Summarize priced records and render the terminal report.

``collect`` goes over the records once and does the arithmetic for every
breakdown; ``summarize`` asks it for one and returns a ``Summary``; ``render``
turns a Summary into the lines printed by ``agentspend report``. A record whose model
has no price at its time is counted but never costed: its cost is unknown, and
every total that leaves it out says so. Nothing is ever priced at zero.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Iterable, Mapping, NamedTuple

from agentspend import budget, fmt
from agentspend.money import exact
from agentspend.price import PriceRow, PriceTable
from agentspend.types import PriceError, Record

BY_KEYS = ("agent", "project", "model", "day", "task")
DEFAULT_LIMIT = 20
SYNTHETIC_NOTE = "Every record in this report is synthetic demo data."


def _hit_rate(cache_read: int | None, cache_input: int | None) -> Decimal | None:
    return Decimal(cache_read) / Decimal(cache_input) if cache_input else None


@dataclass
class Group:
    """One row of a by-table. spend is None when no record in it has a price.

    cache_read and cache_input are the cache read tokens and the input, cache
    read and cache write tokens of the records that report a cache field. They
    are None when no record of the group reports one.
    """

    key: str
    spend: Decimal | None
    records: int
    unpriced_records: int = 0
    cache_read: int | None = None
    cache_input: int | None = None

    @property
    @exact
    def cache_hit_rate(self) -> Decimal | None:
        """cache_read / cache_input, or None with no tokens to divide by."""
        return _hit_rate(self.cache_read, self.cache_input)


class PriceUse(NamedTuple):
    """A row of the price table and the number of records it priced."""

    row: PriceRow
    records: int


@dataclass
class Summary:
    by: str
    currency: str
    prices_checked: date | None
    since: date | None
    until: date | None
    records: int
    ledger_records: int
    ledger_first: datetime | None
    ledger_last: datetime | None
    first_ts: datetime | None
    last_ts: datetime | None
    total: Decimal | None
    unpriced: dict[str, int]
    priced_records: int
    missing_call_id: int
    cache_hit_rate: Decimal | None
    cost_per_task: Decimal | None
    tasks_total: int
    tasks_priced: int
    no_task_records: int
    all_synthetic: bool
    cache_writes_unsplit: int
    groups: list[Group] = field(default_factory=list)
    days_with_records: int = 0
    price_rows: list[PriceUse] = field(default_factory=list)


def _group_key(rec: Record, by: str) -> str:
    if by == "day":
        return rec.ts.astimezone(timezone.utc).date().isoformat()
    if by == "task":
        return rec.task_id or ""
    return getattr(rec, by)


def _ordered(by: str, groups: Iterable[Group]) -> list[Group]:
    if by == "day":
        return sorted(groups, key=lambda g: g.key)
    if by == "model":
        return sorted(
            groups,
            key=lambda g: (g.spend is not None, -(g.spend or 0), -g.records, g.key),
        )
    return sorted(groups, key=lambda g: (g.spend is None, -(g.spend or 0), g.key))


def _use_order(use: PriceUse) -> tuple[str, datetime, int]:
    over = use.row.prompt_over
    return use.row.model, use.row.effective_from, -1 if over is None else over


class Collected:
    """What one pass over the records found. It holds no record.

    last_month is the UTC month, as YYYY-MM, of the last day of the period:
    until, else the newest record. It is None when there is neither.
    """

    def __init__(
        self,
        totals: Summary,
        groups: Mapping[str, list[Group]],
        no_task_records: int,
        budgets: budget.Budgets | None,
        sums: Mapping[tuple[str, str, str], budget.Sums],
        last_month: str | None,
    ) -> None:
        self._totals = totals
        self._groups = groups
        self._no_task_records = no_task_records
        self._budgets = budgets
        self._sums = sums
        self.last_month = last_month

    def summary(self, by: str) -> Summary:
        """The Summary by one of the breakdowns that were asked for."""
        if by not in self._groups:
            raise ValueError(f"the records were not collected by {by}")
        return replace(
            self._totals,
            by=by,
            groups=list(self._groups[by]),
            unpriced=dict(self._totals.unpriced),
            price_rows=list(self._totals.price_rows),
            # Only the task table leaves records out.
            no_task_records=self._no_task_records if by == "task" else 0,
        )

    def cap_kinds(self) -> list[str]:
        """agent or project for each Verdict of caps, in the same order."""
        return [] if self._budgets is None else [kind for kind, _ in self._budgets.caps]

    def caps(self, month: str) -> list[budget.Verdict]:
        """One Verdict per cap for the whole month and an estimate of zero.

        They are in the order of the budgets file and are those budget.check
        gives. With no budgets the list is empty.
        """
        if self._budgets is None:
            return []
        month = budget.parse_month(month)
        return [
            self._sums.get((kind, name, month), budget.Sums()).verdict(
                name, month, cap, Decimal(0), self._budgets.currency
            )
            for (kind, name), cap in self._budgets.caps.items()
        ]


def _capped_names(budgets: budget.Budgets) -> dict[str, dict[str, list[str]]]:
    """kind -> name in one case -> the names with a cap that read so."""
    names: dict[str, dict[str, list[str]]] = {"agent": {}, "project": {}}
    for kind, name in budgets.caps:
        if not name:
            raise ValueError(f"{kind} must be a name")
        if name != name.strip():
            raise ValueError(budget.blank_name(kind, name))
        names[kind].setdefault(name.casefold(), []).append(name)
    return names


@exact
def collect(
    records: Iterable[Record],
    prices: PriceTable | None,
    since: date | None = None,
    until: date | None = None,
    by: Iterable[str] = BY_KEYS,
    budgets: budget.Budgets | None = None,
) -> Collected:
    """Price records and add them up, going over them once.

    by names the breakdowns, each one of agent, project, model, day, task.
    since and until are inclusive UTC dates; days are UTC days. Cache hit rate
    is cache read / (input + cache read + cache write) over the records that
    report a cache field. Cost per task is the mean over tasks in which every
    record is priced. With budgets, the spend against each cap is that of the
    whole month, also where since or until cuts into it.

    What is kept grows with the tasks, days, names, price rows and capped
    months, not with the number of records.
    """
    tables: dict[str, dict[str, Group]] = {}
    for key in by:
        if key not in BY_KEYS:
            raise ValueError(f"by must be one of {', '.join(BY_KEYS)}")
        tables[key] = {}
    capped: dict[str, dict[str, list[str]]] = {}
    if budgets is not None:
        if prices is None:
            raise ValueError("budgets need prices")
        budget.same_currency(budgets, prices)
        capped = _capped_names(budgets)

    sums: dict[tuple[str, str, str], budget.Sums] = {}
    ledger_n = kept = priced_n = 0
    ledger_first = ledger_last = first_ts = last_ts = None
    total = Decimal(0)
    unpriced: dict[str, int] = {}
    used: dict[int, list] = {}  # id of a price row -> [row, records]
    tasks: dict[str, list] = {}  # task id -> [every record priced, cost]
    days: set[date] = set()
    cache_num = cache_den = 0
    missing = no_task = unsplit = 0
    synthetic = True
    for rec in records:
        ledger_n += 1
        if ledger_first is None or rec.ts < ledger_first:
            ledger_first = rec.ts
        if ledger_last is None or rec.ts > ledger_last:
            ledger_last = rec.ts
        day = rec.ts.astimezone(timezone.utc).date()
        inside = (since is None or day >= since) and (until is None or day <= until)
        # Nothing is built for a record when there are no caps.
        matches = () if not capped else [
            (kind, getattr(rec, kind), name)
            for kind, names in capped.items()
            for name in names.get(getattr(rec, kind).strip().casefold(), ())
        ]
        counted = bool(matches) and any(own == name for _, own, name in matches)
        quote = None
        if prices is not None and (inside or counted):
            try:
                quote = prices.quote(rec)
            except PriceError:
                pass
        for kind, own, name in matches:
            where = (kind, name, budget.month_of(rec.ts))
            month_sums = sums.get(where)
            if month_sums is None:
                month_sums = sums[where] = budget.Sums()
            if own != name:
                month_sums.add_other(own)
            elif quote is None:
                month_sums.add_unpriced(rec.model)
            else:
                month_sums.add(quote.low, quote.high)
        if not inside:
            continue

        kept += 1
        if first_ts is None or rec.ts < first_ts:
            first_ts = rec.ts
        if last_ts is None or rec.ts > last_ts:
            last_ts = rec.ts
        synthetic = synthetic and rec.synthetic
        days.add(day)
        if rec.call_id is None:
            missing += 1
        read = prompt = None
        if rec.cache_read_tokens is not None or rec.cache_write_tokens is not None:
            read = rec.cache_read_tokens or 0
            prompt = rec.input_tokens + read + (rec.cache_write_tokens or 0)
            cache_num += read
            cache_den += prompt
        cost: Decimal | None = None
        if quote is None:
            unpriced[rec.model] = unpriced.get(rec.model, 0) + 1
        else:
            cost = quote.cost
            priced_n += 1
            total += cost
            unsplit += quote.low != quote.high
            use = used.get(id(quote.row))
            if use is None:
                use = used[id(quote.row)] = [quote.row, 0]
            use[1] += 1
        if rec.task_id:
            task = tasks.get(rec.task_id)
            if task is None:
                task = tasks[rec.task_id] = [True, Decimal(0)]
            if cost is None:
                task[0] = False
            else:
                task[1] += cost
        for by_key, table in tables.items():
            key = _group_key(rec, by_key)
            if by_key == "task" and not key:
                no_task += 1
                continue
            group = table.get(key)
            if group is None:
                group = table[key] = Group(key, None, 0)
            group.records += 1
            if cost is None:
                group.unpriced_records += 1
            else:
                group.spend = (group.spend or Decimal(0)) + cost
            if prompt is not None:
                group.cache_read = (group.cache_read or 0) + read
                group.cache_input = (group.cache_input or 0) + prompt

    full = [spent for every_priced, spent in tasks.values() if every_priced]
    totals = Summary(
        by="",
        currency=prices.currency if prices is not None else "USD",
        prices_checked=prices.checked if prices is not None else None,
        since=since,
        until=until,
        records=kept,
        ledger_records=ledger_n,
        ledger_first=ledger_first,
        ledger_last=ledger_last,
        first_ts=first_ts,
        last_ts=last_ts,
        total=total if priced_n else None,
        unpriced=dict(sorted(unpriced.items(), key=lambda kv: (-kv[1], kv[0]))),
        priced_records=priced_n,
        missing_call_id=missing,
        cache_hit_rate=_hit_rate(cache_num, cache_den),
        cost_per_task=sum(full, Decimal(0)) / len(full) if full else None,
        tasks_total=len(tasks),
        tasks_priced=len(full),
        no_task_records=0,
        all_synthetic=bool(kept) and synthetic,
        cache_writes_unsplit=unsplit,
        days_with_records=len(days),
        price_rows=sorted((PriceUse(*u) for u in used.values()), key=_use_order),
    )
    last_month = None
    if until is not None:
        last_month = f"{until.year:04d}-{until.month:02d}"
    elif ledger_last is not None:
        last_month = budget.month_of(ledger_last)
    groups = {key: _ordered(key, table.values()) for key, table in tables.items()}
    return Collected(totals, groups, no_task, budgets, sums, last_month)


def summarize(
    records: Iterable[Record],
    by: str,
    since: date | None = None,
    until: date | None = None,
    prices: PriceTable | None = None,
) -> Summary:
    """The Summary of one breakdown. See collect."""
    return collect(records, prices, since, until, (by,)).summary(by)


# ---------------------------------------------------------------- rendering

_LABEL_WIDTH = 16


def _field(label: str, value: str, paren: str = "") -> list[str]:
    head = f"{label:<{_LABEL_WIDTH}}{value}"
    return fmt.wrap_field(head, paren, _LABEL_WIDTH)


def _utc_day(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).date().isoformat()


_COUNTS = (
    "lines_read", "records_written", "rejected", "duplicates_dropped",
    "missing_call_id",
)


def _is_count(value: object) -> bool:
    return type(value) is int and value >= 0


def readable(ingest: Mapping) -> bool:
    """True when the counts of an ingest summary can be used.

    rejected and duplicates_dropped must be there. Every count that is there
    is a whole number of zero or more, and unpriced is null or a list of
    models with their records.
    """
    if not all(key in ingest for key in ("rejected", "duplicates_dropped")):
        return False
    if not all(_is_count(ingest[key]) for key in _COUNTS if key in ingest):
        return False
    unpriced = ingest.get("unpriced")
    return unpriced is None or (
        isinstance(unpriced, list)
        and all(
            isinstance(u, dict) and isinstance(u.get("model"), str)
            and _is_count(u.get("records"))
            for u in unpriced
        )
    )


def rejected_lines(ingest: Mapping | None) -> int:
    """Lines the ingest summary says were rejected. 0 when that is unknown."""
    if ingest is None or not readable(ingest):
        return 0
    return ingest["rejected"]


def incomplete_reasons(s: Summary, rejected: int) -> list[str]:
    """Why the total leaves something out. Empty when it leaves out nothing."""
    why = []
    if s.total is None:
        why.append("no model has a price")
    elif s.unpriced:
        n = len(s.unpriced)
        why.append("1 model has no price" if n == 1 else f"{n:,} models have no price")
    if rejected:
        why.append(fmt.plural(rejected, "line was rejected", "lines were rejected"))
    return why


def _total_line(s: Summary, prices_name: str, rejected: int) -> list[str]:
    why = ", ".join(incomplete_reasons(s, rejected))
    if s.total is None:
        return _field(
            "Total spend:", fmt.NA,
            f"(incomplete: {why}. Add rows to {fmt.one_line(prices_name)}.)",
        )
    amount = fmt.format_amount(s.total, s.currency)
    if not why:
        return _field("Total spend:", amount)
    return _field("Total spend:", amount, f"(incomplete: {why})")


def cost_per_task_note(s: Summary) -> str:
    """What the cost per task is the mean of."""
    if s.cost_per_task is None:
        return "no task has every call priced"
    if s.tasks_priced == s.tasks_total:
        return f"mean over {fmt.plural(s.tasks_priced, 'task', 'tasks')}"
    priced = fmt.plural(s.tasks_priced, "fully priced task", "fully priced tasks")
    return f"mean over {priced}"


def _cost_per_task_line(s: Summary) -> list[str]:
    amount = fmt.format_amount(s.cost_per_task, s.currency)
    return _field("Cost per task:", amount, f"({cost_per_task_note(s)})")


def period(s: Summary) -> tuple[date, date]:
    """The first and last UTC day of the report. The ledger must have records.

    With no record in the period, a side that was not given is that of the ledger.
    """
    first = s.first_ts or s.ledger_first
    last = s.last_ts or s.ledger_last
    return (
        s.since or first.astimezone(timezone.utc).date(),
        s.until or last.astimezone(timezone.utc).date(),
    )


def ledger_holds(s: Summary) -> str:
    """The count and the days of the whole ledger."""
    return (
        f"{fmt.plural(s.ledger_records, 'record', 'records')} "
        f"from {_utc_day(s.ledger_first)} to {_utc_day(s.ledger_last)}"
    )


def no_records_in_period(s: Summary) -> tuple[str, str]:
    """The days and the sentence for a period that holds no record of a ledger.

    With one side given, the period is open on the other.
    """
    if s.since is not None and s.until is None:
        span = words = f"from {s.since.isoformat()} on"
    elif s.until is not None and s.since is None:
        span = words = f"up to {s.until.isoformat()}"
    else:
        lo, hi = period(s)
        span = f"{lo.isoformat()} to {hi.isoformat()}"
        words = f"from {span}"
    return span, f"No records {words}."


def _overview(s: Summary, prices_name: str, rejected: int) -> list[str]:
    start, end = period(s)
    lines = ["Agent spend report"]
    lines += _field("Period:", f"{start.isoformat()} to {end.isoformat()} (UTC)")
    lines += _field("Records:", fmt.format_count(s.records))
    lines += _total_line(s, prices_name, rejected)
    if s.cache_hit_rate is None:
        lines += _field("Cache hit rate:", "No cache data")
    else:
        lines += _field(
            "Cache hit rate:", fmt.format_rate(s.cache_hit_rate),
            "(cache read / (input + cache read + cache write))",
        )
    lines += _cost_per_task_line(s)
    lines += _field(
        "Newest record:", s.last_ts.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    )
    return lines


MISSING_CALL_ID_NOTE = "counted in totals, cannot be checked for duplicates"
UNSPLIT_NOTE = "priced at the 5-minute rate, so the total may be low"


def cost_left_out(unpriced: Mapping[str, int]) -> str:
    whose = "its" if sum(unpriced.values()) == 1 else "their"
    return f"{whose} cost is not in the total"


def summary_problem(ingest: Mapping | None) -> tuple[str, str] | None:
    """Why the ingest counts are unknown, in two parts, or None."""
    if ingest is None:
        return (
            "Ingest summary not found: rejected lines and dropped duplicates",
            "are unknown.",
        )
    if not readable(ingest):
        return (
            "Ingest summary cannot be read: rejected lines and dropped",
            "duplicates are unknown.",
        )
    return None


def _checks(s: Summary, ingest: Mapping | None) -> list[str]:
    lines = ["", "Data checks"]
    m = s.missing_call_id
    if m:
        lines += fmt.wrap_field(
            f"  missing_call_id: {m:,}", f"({MISSING_CALL_ID_NOTE})", 4
        )
    else:
        lines.append("  missing_call_id: 0")
    n = len(s.unpriced)
    if n == 0:
        lines.append("  unpriced_models: 0")
    else:
        parts = [
            f"{fmt.one_line(name)}, {fmt.plural(c, 'record', 'records')}"
            for name, c in s.unpriced.items()
        ]
        head = f"  unpriced_models: {n:,}"
        if n == 1:
            lines += fmt.wrap_field(
                head, f"({parts[0]}; {cost_left_out(s.unpriced)})", 4
            )
        else:
            lines.append(f"{head} ({cost_left_out(s.unpriced)})")
            lines += [f"    {p}" for p in parts]
    if s.cache_writes_unsplit:
        lines.append(f"  cache_writes_unsplit: {s.cache_writes_unsplit:,}")
        lines.append(f"    ({UNSPLIT_NOTE})")
    problem = summary_problem(ingest)
    if problem:
        lines += [f"  {problem[0]}", f"    {problem[1]}"]
    else:
        lines.append(f"  duplicates_dropped: {ingest['duplicates_dropped']:,}")
        lines.append(f"  rejected: {ingest['rejected']:,}")
    return lines


def _fold(s: Summary, limit: int | None) -> list[Group]:
    """Rows to print: the first `limit` groups, the rest folded into Other (N)."""
    groups = s.groups
    if limit is None or len(groups) <= limit:
        return list(groups)
    shown, rest = groups[:limit], groups[limit:]
    priced = [g.spend for g in rest if g.spend is not None]
    other = Group(
        f"Other ({len(rest):,})",
        sum(priced, Decimal(0)) if priced else None,
        sum(g.records for g in rest),
        sum(g.unpriced_records for g in rest),
    )
    return shown + [other]


_HEADERS = {
    "agent": "Agent", "project": "Project", "model": "Model",
    "day": "Day", "task": "Task",
}


@exact
def table_cells(
    s: Summary, limit: int | None
) -> tuple[list[Group], list[list[str]], list[str]]:
    """A by-table: its groups, their cells and the cells of the total row.

    Cells are name, spend, share and records. The groups after the first
    limit are one group, Other (N).
    """
    groups = _fold(s, limit)
    known = [g.spend for g in s.groups if g.spend is not None]
    base = sum(known, Decimal(0)) if known else None
    spends = [g.spend for g in groups]
    rows = [
        [g.key, amount, share, fmt.format_count(g.records)]
        for g, amount, share in zip(
            groups, fmt.amount_column(spends, base), fmt.share_column(spends, base)
        )
    ]
    total = [
        "Total", fmt.format_number(base), "100.0%" if base else fmt.NA,
        fmt.format_count(sum(g.records for g in s.groups)),
    ]
    return groups, rows, total


def no_task_line(n: int) -> str:
    if n == 1:
        return "1 record has no task id and is not listed."
    return f"{n:,} records have no task id and are not listed."


def _table(s: Summary, limit: int | None) -> list[str]:
    _, rows, total = table_cells(s, limit)
    title = f"Spend by {s.by} ({fmt.one_line(s.currency)})"
    body = fmt.render_table(
        [_HEADERS[s.by], "Spend", "Share", "Records"], rows + [total],
        decimal_cols=(1,),
    )
    lines = ["", title] + body
    if s.by == "day" and _has_gap_days(s):
        lines.append("Days with no records are not listed.")
    if s.by == "task" and s.no_task_records:
        lines.append(no_task_line(s.no_task_records))
    return lines


def _has_gap_days(s: Summary) -> bool:
    if not s.groups:
        return False
    first = s.since or date.fromisoformat(s.groups[0].key)
    last = s.until or date.fromisoformat(s.groups[-1].key)
    return (last - first).days + 1 > len(s.groups)


def footer_lines(prices_name: str, checked: date | None, synthetic: bool) -> list[str]:
    when = f"checked {checked.isoformat()}" if checked else "no price rows"
    first = f"Computed from recorded tokens and {fmt.one_line(prices_name)} ({when})."
    lines = [first + " Not a bill."]
    if len(lines[0]) > fmt.WIDTH:
        lines = [first, "Not a bill."]
    if synthetic:
        lines.append(SYNTHETIC_NOTE)
    return lines


def _no_records(s: Summary, ledger_name: str) -> list[str]:
    if s.ledger_records == 0:
        return [f"No records in {fmt.one_line(ledger_name)}. Totals are unknown, not zero."]
    return [
        no_records_in_period(s)[1],
        f"The ledger holds {ledger_holds(s)}.",
    ]


@exact
def render(
    s: Summary,
    *,
    ledger_name: str,
    prices_name: str,
    ingest: Mapping | None = None,
    limit: int | None = None,
    show_table: bool = True,
) -> list[str]:
    """The lines of the report: overview, data checks, the by table, footer.

    ingest is the parsed ingest summary, or None when it is not beside
    the records file. limit None means DEFAULT_LIMIT, except by day (all days).
    """
    if limit is None and s.by != "day":
        limit = DEFAULT_LIMIT
    if s.records == 0:
        lines = _no_records(s, ledger_name)
    else:
        lines = _overview(s, prices_name, rejected_lines(ingest)) + _checks(s, ingest)
        if show_table:
            lines += _table(s, limit)
    lines.append("")
    lines += footer_lines(prices_name, s.prices_checked, s.all_synthetic)
    return lines

"""Summarize priced records and render the terminal report.

``summarize`` does the arithmetic and returns a ``Summary``; ``render`` turns a
Summary into the lines printed by ``agentspend report``. A record whose model
has no price at its time is counted but never costed: its cost is unknown, and
every total that leaves it out says so. Nothing is ever priced at zero.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Iterable, Mapping

from agentspend import fmt
from agentspend.money import exact
from agentspend.price import PriceTable
from agentspend.types import PriceError, Record

BY_KEYS = ("agent", "project", "model", "day", "task")
DEFAULT_LIMIT = 20
SYNTHETIC_NOTE = "Every record in this report is synthetic demo data."


@dataclass
class Group:
    """One row of a by-table. spend is None when no record in it has a price."""

    key: str
    spend: Decimal | None
    records: int
    unpriced_records: int = 0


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


def _group_key(rec: Record, by: str) -> str:
    if by == "day":
        return rec.ts.astimezone(timezone.utc).date().isoformat()
    if by == "task":
        return rec.task_id or ""
    return getattr(rec, by)


@exact
def summarize(
    records: Iterable[Record],
    by: str,
    since: date | None = None,
    until: date | None = None,
    prices: PriceTable | None = None,
) -> Summary:
    """Price records and group them.

    by is one of agent, project, model, day, task. since and until are
    inclusive UTC dates; days are UTC days. Cache hit rate is cache read /
    (input + cache read + cache write) over the records that report a cache
    field. Cost per task is the mean over tasks in which every record is priced.
    """
    if by not in BY_KEYS:
        raise ValueError(f"by must be one of {', '.join(BY_KEYS)}")
    ledger_n = 0
    ledger_first = ledger_last = None
    kept: list[Record] = []
    for rec in records:
        ledger_n += 1
        if ledger_first is None or rec.ts < ledger_first:
            ledger_first = rec.ts
        if ledger_last is None or rec.ts > ledger_last:
            ledger_last = rec.ts
        day = rec.ts.astimezone(timezone.utc).date()
        if since is not None and day < since:
            continue
        if until is not None and day > until:
            continue
        kept.append(rec)

    total = Decimal(0)
    priced_n = 0
    unpriced: dict[str, int] = {}
    spend: dict[str, Decimal | None] = {}
    counts: dict[str, int] = {}
    unpriced_by_group: dict[str, int] = {}
    task_state: dict[str, bool] = {}  # task id -> every record so far priced
    task_cost: dict[str, Decimal] = {}
    cache_num = cache_den = 0
    missing = no_task = unsplit = 0
    for rec in kept:
        cost: Decimal | None = None
        if prices is not None:
            try:
                cost = prices.cost(rec)
            except PriceError:
                pass
        key = _group_key(rec, by)
        listed = not (by == "task" and not key)
        if listed:
            counts[key] = counts.get(key, 0) + 1
            spend.setdefault(key, None)
        else:
            no_task += 1
        if cost is None:
            unpriced[rec.model] = unpriced.get(rec.model, 0) + 1
            if listed:
                unpriced_by_group[key] = unpriced_by_group.get(key, 0) + 1
        else:
            priced_n += 1
            total += cost
            unsplit += prices.unsplit(rec)
            if listed:
                spend[key] = (spend[key] or Decimal(0)) + cost
        if rec.task_id:
            task_state[rec.task_id] = task_state.get(rec.task_id, True) and cost is not None
            if cost is not None:
                task_cost[rec.task_id] = task_cost.get(rec.task_id, Decimal(0)) + cost
        if rec.call_id is None:
            missing += 1
        if rec.cache_read_tokens is not None or rec.cache_write_tokens is not None:
            cr = rec.cache_read_tokens or 0
            cw = rec.cache_write_tokens or 0
            cache_num += cr
            cache_den += rec.input_tokens + cr + cw

    full_tasks = [t for t, ok in task_state.items() if ok]
    cost_per_task = None
    if full_tasks:
        cost_per_task = sum((task_cost[t] for t in full_tasks), Decimal(0)) / len(full_tasks)

    groups = [
        Group(k, spend[k], counts[k], unpriced_by_group.get(k, 0)) for k in counts
    ]
    if by == "day":
        groups.sort(key=lambda g: g.key)
    elif by == "model":
        groups.sort(key=lambda g: (g.spend is not None, -(g.spend or 0), -g.records, g.key))
    else:
        groups.sort(key=lambda g: (g.spend is None, -(g.spend or 0), g.key))

    return Summary(
        by=by,
        currency=prices.currency if prices is not None else "USD",
        prices_checked=prices.checked if prices is not None else None,
        since=since,
        until=until,
        records=len(kept),
        ledger_records=ledger_n,
        ledger_first=ledger_first,
        ledger_last=ledger_last,
        first_ts=min((r.ts for r in kept), default=None),
        last_ts=max((r.ts for r in kept), default=None),
        total=total if priced_n else None,
        unpriced=dict(sorted(unpriced.items(), key=lambda kv: (-kv[1], kv[0]))),
        priced_records=priced_n,
        missing_call_id=missing,
        cache_hit_rate=(Decimal(cache_num) / Decimal(cache_den)) if cache_den else None,
        cost_per_task=cost_per_task,
        tasks_total=len(task_state),
        tasks_priced=len(full_tasks),
        no_task_records=no_task,
        all_synthetic=bool(kept) and all(r.synthetic for r in kept),
        cache_writes_unsplit=unsplit,
        groups=groups,
    )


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


def _total_line(s: Summary, prices_name: str, rejected: int) -> list[str]:
    lost = []
    if rejected:
        lost.append(fmt.plural(rejected, "line was rejected", "lines were rejected"))
    if s.total is None:
        why = ", ".join(["no model has a price", *lost])
        return _field(
            "Total spend:", fmt.NA,
            f"(incomplete: {why}. Add rows to {fmt.one_line(prices_name)}.)",
        )
    amount = fmt.format_amount(s.total, s.currency)
    n = len(s.unpriced)
    if n:
        who = "1 model has no price" if n == 1 else f"{n:,} models have no price"
        lost.insert(0, who)
    if not lost:
        return _field("Total spend:", amount)
    return _field("Total spend:", amount, f"(incomplete: {', '.join(lost)})")


def _cost_per_task_line(s: Summary) -> list[str]:
    if s.cost_per_task is None:
        return _field("Cost per task:", fmt.NA, "(no task has every call priced)")
    amount = fmt.format_amount(s.cost_per_task, s.currency)
    if s.tasks_priced == s.tasks_total:
        note = f"(mean over {fmt.plural(s.tasks_priced, 'task', 'tasks')})"
    else:
        priced = fmt.plural(s.tasks_priced, "fully priced task", "fully priced tasks")
        note = f"(mean over {priced})"
    return _field("Cost per task:", amount, note)


def _overview(s: Summary, prices_name: str, rejected: int) -> list[str]:
    start = s.since or s.first_ts.astimezone(timezone.utc).date()
    end = s.until or s.last_ts.astimezone(timezone.utc).date()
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


def _checks(s: Summary, ingest: Mapping | None) -> list[str]:
    lines = ["", "Data checks"]
    m = s.missing_call_id
    if m:
        lines += fmt.wrap_field(
            f"  missing_call_id: {m:,}",
            "(counted in totals, cannot be checked for duplicates)", 4,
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
            whose = "its" if sum(s.unpriced.values()) == 1 else "their"
            lines += fmt.wrap_field(
                head, f"({parts[0]}; {whose} cost is not in the total)", 4
            )
        else:
            lines.append(f"{head} (their cost is not in the total)")
            lines += [f"    {p}" for p in parts]
    if s.cache_writes_unsplit:
        lines.append(f"  cache_writes_unsplit: {s.cache_writes_unsplit:,}")
        lines.append("    (priced at the 5-minute rate, so the total may be low)")
    if ingest is None:
        lines.append(
            "  Ingest summary not found: rejected lines and dropped duplicates"
        )
        lines.append("    are unknown.")
    elif not readable(ingest):
        lines.append(
            "  Ingest summary cannot be read: rejected lines and dropped"
        )
        lines.append("    duplicates are unknown.")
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
    )
    return shown + [other]


_HEADERS = {
    "agent": "Agent", "project": "Project", "model": "Model",
    "day": "Day", "task": "Task",
}


def _table(s: Summary, limit: int | None) -> list[str]:
    rows_in = _fold(s, limit)
    known = [g.spend for g in s.groups if g.spend is not None]
    base = sum(known, Decimal(0)) if known else None
    total_records = sum(g.records for g in s.groups)
    spends = [g.spend for g in rows_in]
    rows = [
        [g.key, amount, share, fmt.format_count(g.records)]
        for g, amount, share in zip(
            rows_in, fmt.amount_column(spends, base), fmt.share_column(spends, base)
        )
    ]
    rows.append([
        "Total", fmt.format_number(base),
        "100.0%" if base else fmt.NA, fmt.format_count(total_records),
    ])
    title = f"Spend by {s.by} ({fmt.one_line(s.currency)})"
    body = fmt.render_table(
        [_HEADERS[s.by], "Spend", "Share", "Records"], rows, decimal_cols=(1,)
    )
    lines = ["", title] + body
    if s.by == "day" and _has_gap_days(s):
        lines.append("Days with no records are not listed.")
    if s.by == "task" and s.no_task_records:
        n = s.no_task_records
        lines.append(
            "1 record has no task id and is not listed."
            if n == 1
            else f"{n:,} records have no task id and are not listed."
        )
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
    lo = s.since or s.ledger_first.astimezone(timezone.utc).date()
    hi = s.until or s.ledger_last.astimezone(timezone.utc).date()
    return [
        f"No records from {lo.isoformat()} to {hi.isoformat()}.",
        f"The ledger holds {fmt.plural(s.ledger_records, 'record', 'records')} "
        f"from {_utc_day(s.ledger_first)} to {_utc_day(s.ledger_last)}.",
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

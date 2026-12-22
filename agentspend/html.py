"""The report as one HTML page that opens offline and has no script.

Every figure comes from the functions the terminal report and budget check
use. Every name comes from a file that somebody else wrote, so it is made one
line, escaped and kept apart from the text around it.
"""

from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from html import escape
from typing import Mapping

from agentspend import __version__, budget, fmt, report
from agentspend.ingest import unknown_parts
from agentspend.money import exact

CHART_DAYS = 92
TOP_ROWS, ALL_ROWS, TASK_ROWS = 8, 200, 10
# No break before the dot, so that a new line never starts with it.
_DOT = "\u00a0· "

_ICON = (
    "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' "
    "viewBox='0 0 16 16'%3E%3Crect width='16' height='16' rx='4' "
    "fill='%232a5db0'/%3E%3C/svg%3E"
)

_LIGHT = (
    "--ground:#ffffff;--card:#f5f6f8;--text:#1a1d21;--muted:#566070;"
    "--bar:#2a5db0;--link:#2a5db0;--stop:#b3261e;--warn:#8a5200;"
    "--grey:#6b7480;--line:#d9dde3"
)
_DARK = (
    "--ground:#12151a;--card:#1b1f26;--text:#e8eaed;--muted:#a3abb7;"
    "--bar:#5b93e8;--link:#8fb2f0;--stop:#ff8f86;--warn:#f0b35a;"
    "--grey:#7d8795;--line:#323843"
)

_RULES = """
*{box-sizing:border-box}
body{margin:0;background:var(--ground);color:var(--text);
font:16px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
.page{max-width:1152px;margin:0 auto;padding:16px}
h1{font-size:28px;margin:0 0 8px}
h2{font-size:20px;margin:0 0 12px}
p{margin:0 0 8px}
section,footer{margin-top:32px;min-width:0}
a{color:var(--link)}
a:focus-visible,.x:focus-visible{outline:2px solid var(--link);outline-offset:2px}
bdi{overflow-wrap:anywhere}
.src{display:inline-block;min-width:16em}
code,pre,.src{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:14px}
pre{white-space:pre-wrap;overflow-wrap:anywhere}
.muted,.note,footer{color:var(--muted)}
.note{display:block;font-size:14px;font-weight:400;white-space:nowrap}
.nb{white-space:nowrap}
.tag{display:inline-block;border:1px solid var(--line);border-radius:8px;
padding:4px 8px;margin:0 8px 8px 0;font-size:14px}
.banner{border:1px solid var(--warn);color:var(--warn);border-radius:8px;
padding:12px;margin:16px 0}
.cards{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;
margin-top:16px}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;
padding:12px;min-width:0;overflow-wrap:anywhere}
.card p{margin:0;font-size:14px}
.card .fig{font-size:24px;font-weight:600;margin:4px 0}
.fig small{font-size:16px}
.caps{list-style:none;margin:0;padding:0}
.cap{border-top:1px solid var(--line);padding:12px 0}
.cap p{margin:0 0 4px}
.status{font-weight:600}
.at{color:var(--stop)}
.cannot,.near{color:var(--warn)}
.track{height:8px;background:var(--card);border:1px solid var(--line);
margin:4px 0;min-width:64px}
.fill{display:block;height:100%;background:var(--bar)}
.chart{display:grid;grid-template-columns:auto minmax(0,1fr);column-gap:8px;
margin:12px 0}
.y{display:flex;flex-direction:column;justify-content:space-between;
height:160px;text-align:right;font-size:14px;color:var(--muted)}
.y span{line-height:1}
.plot{display:flex;gap:1px;height:160px;max-width:var(--w);
border-bottom:1px solid var(--line);
background:linear-gradient(var(--line),var(--line)) top/100% 1px no-repeat,
linear-gradient(var(--line),var(--line)) center/100% 1px no-repeat}
.d{flex:1 1 0;min-width:0;max-width:24px;display:flex;flex-direction:column;
justify-content:flex-end;align-items:center}
.d i{display:block;width:100%;background:var(--bar);border-radius:4px 4px 0 0}
.d.none i{height:2px;background:var(--grey);border-radius:0}
.d.noprice i{height:12px;border-radius:0;
background:repeating-linear-gradient(45deg,var(--grey) 0 2px,var(--ground) 2px 4px)}
.xl{grid-column:2;display:flex;justify-content:space-between;flex-wrap:wrap;
gap:4px;max-width:max(var(--w),18em);font-size:14px;color:var(--muted)}
.x{overflow-x:auto;margin-bottom:12px}
.tall{max-height:24rem;overflow:auto}
.days{max-height:15rem}
table{border-collapse:collapse;width:100%}
th,td{border-bottom:1px solid var(--line);padding:4px 8px;text-align:left;
vertical-align:top;font-weight:400}
thead th{font-weight:600;font-size:14px}
tbody th{min-width:8em}
.r{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
.sum tbody tr:last-child>*{font-weight:600}
caption{text-align:left;font-size:14px;color:var(--muted);padding:4px 0}
.vh{position:absolute;width:1px;height:1px;overflow:hidden;
clip-path:inset(50%);white-space:nowrap}
.three{display:grid;grid-template-columns:minmax(0,1fr);column-gap:24px}
.checks{padding-left:16px}
.three th,.three td{padding:4px}
.three th:first-child,.three td:first-child{padding-left:0}
.three th:last-child,.three td:last-child{padding-right:0}
.three tbody th{min-width:6.5em}
@media (max-width:719.98px){
th,td{padding:4px}
th:first-child,td:first-child{padding-left:0}
th:last-child,td:last-child{padding-right:0}
tbody th{min-width:6.5em}
}
@media (min-width:720px){
.cards{grid-template-columns:repeat(4,minmax(0,1fr))}
.card .fig{font-size:32px}
.plot{gap:2px}
}
@media (min-width:1000px){
.cap{display:grid;column-gap:12px;align-items:baseline;
grid-template-columns:minmax(0,12em) minmax(64px,1fr) minmax(0,22em) minmax(0,15em)}
.cap p{margin:0}
.cap .track{align-self:center;margin:0}
.cap .used{text-align:right;font-variant-numeric:tabular-nums}
.cap .why,.cap .others{grid-column:1/-1;margin-top:4px}
}
@media (min-width:1112px){.three{grid-template-columns:repeat(3,minmax(0,1fr))}}
"""

_PRINT = (
    "@media print{:root{" + _LIGHT + "}\n"
    "*{-webkit-print-color-adjust:exact;print-color-adjust:exact}\n"
    ".x{max-height:none;overflow:visible}\n"
    ".card,.cap,tr{break-inside:avoid}\n"
    "thead{display:table-header-group}}\n"
)

_STYLE = (
    ":root{" + _LIGHT + "}\n@media (prefers-color-scheme: dark){:root{"
    + _DARK + "}}" + _RULES + _PRINT
)


def _text(value: str) -> str:
    return escape(fmt.one_line(value), quote=True)


def _name(value: str) -> str:
    return f"<bdi>{_text(value)}</bdi>"


def _reason(text: str, currency: str) -> str:
    """Words of a budget reason. The currency that ends them stands alone."""
    end = f" {fmt.one_line(currency)}."
    if not text.endswith(end):
        return _text(text)
    return f"{_text(text[:-len(end)])} {_name(currency)}."


def _utc(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _records(n: int) -> str:
    return fmt.plural(n, "record", "records")


def _parts(parts: list) -> str:
    """A header line that breaks only between its parts."""
    return _DOT.join(f'<span class="nb">{part}</span>' for part in parts)


def _track(percent: str) -> str:
    """A bar. percent is the figure shown beside it, such as 12.5%."""
    return (f'<div class="track" aria-hidden="true">'
            f'<i class="fill" style="width:{percent}"></i></div>')


def _section(ident: str, title: str, body: str) -> str:
    return (f'<section id="{ident}" aria-labelledby="{ident}-h">\n'
            f'<h2 id="{ident}-h">{title}</h2>\n{body}\n</section>\n')


def _table(
    caption: str, heads: list, rows: list, *, left: tuple = (0,),
    shown: bool = False, total: bool = False,
) -> str:
    """A table of cells that are HTML already. Column 0 heads its row."""
    def cls(i: int) -> str:
        return "" if i in left else ' class="r"'

    head = "".join(f'<th scope="col"{cls(i)}>{h}</th>' for i, h in enumerate(heads))
    body = "".join(
        f'<tr><th scope="row">{row[0]}</th>'
        + "".join(f"<td{cls(i)}>{c}</td>" for i, c in enumerate(row[1:], 1))
        + "</tr>\n"
        for row in rows
    )
    kind = ' class="sum"' if total else ""
    hide = "" if shown else ' class="vh"'
    return (f"<table{kind}><caption{hide}>{caption}</caption>\n"
            f"<thead><tr>{head}</tr></thead>\n<tbody>\n{body}</tbody></table>")


def _box(label: str, table: str, more: str = "") -> str:
    """A box in which a wide or long table scrolls by itself."""
    cls = f"x {more}" if more else "x"
    return (f'<div class="{cls}" tabindex="0" role="region" '
            f'aria-label="{label}, table">\n{table}\n</div>')


def _spend_table(
    s: report.Summary, caption: str, limit: int | None, *, bars: bool = False,
    tall: bool = False, shown: bool = False,
) -> str:
    groups, rows, total = report.table_cells(s, limit)
    body = []
    for group, (key, amount, share, count) in zip(groups, rows):
        amount, share = escape(amount), escape(share)
        first = _name(key)
        if bars and amount != fmt.NA and share != fmt.NA:
            first += _track(share.replace("&lt;", ""))
        if group.spend is not None and group.unpriced_records:
            first += (f'<span class="note">{group.unpriced_records:,} '
                      "unpriced</span>")
        body.append([first, amount, share, count])
    body.append([escape(cell) for cell in total])
    heads = [s.by.capitalize(), f"Spend ({_name(s.currency)})", "Share", "Records"]
    table = _table(caption, heads, body, shown=shown, total=True)
    return _box(caption, table, "tall" if tall else "")


def _day_table(s: report.Summary) -> str:
    """The days that have records, with a count of those with no price."""
    title = "Spend of each day"
    groups, rows, total = report.table_cells(s, None)
    body = [[_name(key), escape(amount), count] for key, amount, _, count in rows]
    body.append([escape(total[0]), escape(total[1]), total[3]])
    heads = ["Day", f"Spend ({_name(s.currency)})", "Records"]
    counts = [group.unpriced_records for group in groups]
    if any(counts):
        heads.append("No price")
        for row, n in zip(body, [*counts, sum(counts)]):
            row.append(f"{n:,}")
    return _box(title, _table(title, heads, body, total=True), "tall days")


# ---------------------------------------------------------------- the parts


def _money(value: Decimal | None, currency: str) -> str:
    if value is None:
        return fmt.NA
    return f"{escape(fmt.format_number(value))} <small>{_name(currency)}</small>"


def _card(label: str, figure: str, under: str) -> str:
    return (f'<div class="card"><p class="muted">{label}</p>'
            f'<p class="fig">{figure}</p><p class="muted">{under}</p></div>\n')


def _caps(collected: report.Collected) -> list:
    """(rank, percent, kind, verdict, spent, cap) for each cap, worst first."""
    month = collected.last_month
    if month is None:
        return []
    rows = []
    for kind, answer in zip(collected.cap_kinds(), collected.caps(month)):
        spent, cap, percent = budget.shown_figures(answer)
        if answer.allowed is False:
            rank = 0
        elif answer.allowed is None:
            rank = 1
        else:
            rank = 2 if answer.near_cap else 3
        rows.append((rank, percent, kind, answer, spent, cap))
    return sorted(rows, key=lambda r: (r[0], -r[1]))


def _cards(s: report.Summary, rejected: int, caps: list, month: str) -> str:
    why = report.incomplete_reasons(s, rejected)
    total = _card(
        "Total spend", _money(s.total, s.currency),
        f"Incomplete: {', '.join(why)}" if why else "every record has a price",
    )
    rate = "No cache data" if s.cache_hit_rate is None else fmt.format_rate(s.cache_hit_rate)
    cache = _card("Cache hit rate", rate, "cache reads of all input")
    if caps:
        figure = "All under cap"
        for rank, words in ((0, "at cap"), (1, "cannot decide"), (2, "near cap")):
            n = sum(1 for row in caps if row[0] == rank)
            if n:
                figure = f"{n:,} {words}"
                break
        under = f"of {fmt.plural(len(caps), 'cap', 'caps')}, {month}"
    else:
        figure, under = "Not set", "no caps to check"
    budgets = _card("Budgets", figure, under)
    task = _card(
        "Cost per task", _money(s.cost_per_task, s.currency),
        report.cost_per_task_note(s),
    )
    return f'<div class="cards">\n{total}{budgets}{task}{cache}</div>\n'


_STATUS = (
    ("at", "At cap: new calls are refused"),
    ("cannot", "Cannot decide"),
    ("near", "Near cap"),
    ("under", "Under cap"),
)


def _cap_row(row: tuple, currency: str, current: bool) -> str:
    """One cap. current is True when its month is that of the report time."""
    rank, percent, kind, answer, spent, cap = row
    cls, word = _STATUS[rank]
    if cls == "at" and not current:
        word = "At cap"  # what happens to a call now is not known from this month
    least = "at least " if answer.allowed is None else ""
    width = min(percent, Decimal(100))
    out = [
        f'<li class="cap"><p><b>{_name(answer.name)}</b> '
        f'<span class="muted">{kind}</span></p>',
        _track(f"{width}%"),
        f'<p class="used">{least}{spent} of {cap} {_name(currency)} ({percent}%)</p>',
        f'<p class="status {cls}">{word}</p>',
    ]
    if answer.allowed is None:
        reason = "".join(
            _name(text) if is_name else _reason(text, currency)
            for text, is_name in budget.reason_parts(answer)
        )
        out.append(f'<p class="why">{reason}</p>')
    # A yes shows the higher spend. The tables count the lower price.
    if answer.allowed and answer.spent_high != answer.spent:
        out.append('<p class="muted why">Counts cache writes with no split at the '
                   "one-hour price; the tables use the five-minute price.</p>")
    if answer.others:
        note = budget.others_note(answer, lambda t: f'"{_name(t)}"')
        out.append(f'<p class="muted others">{note}</p>')
    return "\n".join(out) + "</li>\n"


def _cuts_month(s: report.Summary, month: str) -> bool:
    """True when the period leaves out days of the month."""
    year, number = (int(part) for part in month.split("-"))
    first = date(year, number, 1)
    last = date(year, number, monthrange(year, number)[1])
    return ((s.since is not None and s.since > first)
            or (s.until is not None and s.until < last))


def _budgets(
    s: report.Summary, caps: list, month: str, budgets_given: bool, now: str
) -> str:
    """The section of the caps of month. now is the month of the report time."""
    if not budgets_given:
        body = ("<p>No budgets set. Pass <code>--budgets budgets.yaml</code> "
                "to show spend against caps.</p>")
    elif not caps:
        body = "<p>The budgets file sets no cap.</p>"
    else:
        body = ""
        if month != now:
            body = f"<p>These caps are for {month}. The report time is in {now}.</p>\n"
        if _cuts_month(s, month):
            body += '<p class="muted">Spend of the whole month.</p>\n'
        rows = "".join(_cap_row(row, s.currency, month == now) for row in caps)
        body += f'<ul class="caps">\n{rows}</ul>'
    return _section("budgets", f"Budgets, {month}", body)


@exact
def _top(highest: Decimal) -> Decimal:
    """The smallest of 1, 2, 2.5 or 5 times a power of ten that holds highest."""
    if highest <= 0:
        return Decimal(1)
    for step in ("1", "2", "2.5", "5", "10"):
        top = Decimal(step).scaleb(highest.adjusted())
        if top >= highest:
            break
    return top


@exact
def _axis(top: Decimal) -> tuple[str, str]:
    """The top and half labels, both with the decimals that the half needs."""
    half = top / 2
    places = max(0, -half.normalize().as_tuple().exponent)
    return f"{top:,.{places}f}", f"{half:,.{places}f}"


@exact
def _chart(s: report.Summary) -> str:
    if s.total is None:
        return "<p>No day has a price.</p>"
    start, end = report.period(s)
    cut = (end - start).days + 1 > CHART_DAYS
    if cut:
        start = end - timedelta(days=CHART_DAYS - 1)
    days = [(start + timedelta(days=i)).isoformat()
            for i in range((end - start).days + 1)]
    groups, rows, _ = report.table_cells(s, None)
    cells = {g.key: (g, escape(row[1])) for g, row in zip(groups, rows)}
    priced = [d for d in days if d in cells and cells[d][0].spend is not None]
    best = max(priced, key=lambda d: cells[d][0].spend, default=None)
    top = _top(cells[best][0].spend if best else Decimal(0))
    currency = _text(s.currency)

    bars, empty, unpriced = [], False, False
    for day in days:
        if day not in cells:
            empty = True
            bars.append(f'<div class="d none" title="{day}: no records"><i></i></div>')
            continue
        group, amount = cells[day]
        if group.spend is None:
            unpriced = True
            bars.append(
                f'<div class="d noprice" title="{day}: {fmt.NA}, '
                f'{_records(group.records)}"><i></i></div>'
            )
            continue
        height = (group.spend * 100 / top).quantize(Decimal("0.01"))
        held = _records(group.records)
        if group.unpriced_records:
            held += f", {group.unpriced_records:,} unpriced"
        bars.append(
            f'<div class="d" title="{day}: {amount} {currency}, {held}">'
            f'<i style="height:{height}%;min-height:1px"></i></div>'
        )

    label = f"Spend by day, {fmt.plural(len(days), 'day', 'days')}. "
    if best:
        label += f"Highest day {best}: {cells[best][1]} {currency}."
    else:
        label += "No day shown has a price."
    high, half = _axis(top)
    ticks = dict.fromkeys((days[0], days[(len(days) - 1) // 2], days[-1]))
    out = [
        f"<p>Amounts in {_name(s.currency)}.</p>",
        f'<div class="chart" role="img" aria-label="{label}" '
        f'style="--w:{len(days) * 26}px">',
        f'<div class="y"><span>{high}</span><span>{half}</span><span>0</span></div>',
        '<div class="plot">',
        *bars,
        "</div>",
        '<div class="xl">' + "".join(f"<span>{d}</span>" for d in ticks) + "</div>",
        "</div>",
    ]
    if empty:
        out.append('<p class="muted">A grey mark is a day with no records.</p>')
    if unpriced:
        out.append('<p class="muted">A striped mark is a day whose records '
                   "have no price.</p>")
    if cut:
        out.append(f'<p class="muted">The chart shows the last {CHART_DAYS} days.</p>')
    return "\n".join(out)


def _breakdown(s: report.Summary) -> str:
    title = f"Spend by {s.by}"
    body = _spend_table(s, title, TOP_ROWS, bars=True)
    if len(s.groups) > TOP_ROWS:
        every = f"All {len(s.groups):,} {s.by}s"
        body += "\n" + _spend_table(s, every, ALL_ROWS, tall=True, shown=True)
    return _section(f"by-{s.by}", title, body)


def _cache(s: report.Summary) -> str:
    rows = []
    for group in s.groups:
        if group.cache_hit_rate is None:
            rows.append([_name(group.key), "", "No cache data"])
        else:
            rate = fmt.format_rate(group.cache_hit_rate)
            rows.append([_name(group.key), _track(rate), rate])
    title = "Cache hit rate by model"
    table = _table(title, ["Model", "0 to 100%", "Cache hit rate"], rows, left=(0, 1))
    return _section("cache", title, _box(title, table))


def _tasks(s: report.Summary) -> str:
    title = "Most expensive tasks"
    body = _spend_table(s, title, TASK_ROWS)
    if s.no_task_records:
        body += f'\n<p class="muted">{report.no_task_line(s.no_task_records)}</p>'
    return _section("tasks", title, body)


def _unknown_fields(ingest: Mapping) -> tuple[int, str]:
    """How many unknown fields the summary lists, and the line for them."""
    unknown = ingest.get("unknown_fields")
    if unknown is None or unknown == []:
        return 0, ""
    if not isinstance(unknown, list) or not all(
        isinstance(u, dict) and isinstance(u.get("field"), str)
        and type(u.get("records")) is int and u["records"] >= 0
        for u in unknown
    ):
        return 1, "Unknown fields: cannot be read"
    parts = "; ".join(unknown_parts(unknown, _name))
    return len(unknown), f"Unknown fields: {len(unknown):,} ({parts})"


def _checks(
    s: report.Summary, ingest: Mapping | None, as_of: datetime, as_of_given: bool
) -> str:
    missing = s.missing_call_id
    line = f"Records with no call id: {missing:,}"
    lines = [line + (f" ({report.MISSING_CALL_ID_NOTE})" if missing else "")]
    line = f"Models with no price: {len(s.unpriced):,}"
    if s.unpriced:
        parts = "; ".join(
            f"{_name(model)}, {_records(n)}" for model, n in s.unpriced.items()
        )
        line += f" ({parts}; {report.cost_left_out(s.unpriced)})"
    lines.append(line)
    if s.cache_writes_unsplit:
        lines.append(f"Cache writes with no split: {s.cache_writes_unsplit:,} "
                     f"({report.UNSPLIT_NOTE})")
    problem = report.summary_problem(ingest)
    unknown = 0
    if problem:
        lines.append(" ".join(problem))
    else:
        lines.append(f"Duplicates dropped: {ingest['duplicates_dropped']:,}")
        lines.append(f"Lines rejected at ingest: {ingest['rejected']:,}")
        unknown, line = _unknown_fields(ingest)
        if unknown:
            lines.append(line)
    late = s.ledger_last > as_of
    if late and as_of_given:
        lines.append("The ledger has records from after the report time.")
    elif late:
        lines.append("The newest record is later than the report time. "
                     "Check the clock of its source.")
    clear = not (
        problem or late or unknown or missing or s.unpriced
        or s.cache_writes_unsplit or ingest["duplicates_dropped"]
        or ingest["rejected"]
    )
    if clear:
        lines.insert(0, "All checks clear.")
    items = "".join(f"<li>{each}</li>\n" for each in lines)
    return _section("data-checks", "Data checks", f'<ul class="checks">\n{items}</ul>')


def _prices(s: report.Summary, prices_name: str) -> str:
    title = "Prices used"
    if not s.price_rows:
        return _section("prices", title, "<p>No price row priced a record.</p>")
    tiers = any(use.row.prompt_over is not None for use in s.price_rows)
    rows = []
    for row, used in s.price_rows:
        start = row.effective_from.astimezone(timezone.utc)
        since = start.date().isoformat() if start.time() == time() else _utc(start)
        rates = [
            fmt.NA if rate is None else f"{rate:,f}"
            for rate in (
                row.input_per_m, row.output_per_m, row.cache_read_per_m,
                row.cache_write_per_m, row.cache_write_1h_per_m,
            )
        ]
        tier = []
        if tiers:
            tier = ["any" if row.prompt_over is None else f"{row.prompt_over:,}"]
        rows.append([
            _name(row.model), f'<span class="nb">{since}</span>', *tier, *rates, f"{used:,}",
            row.checked.isoformat(), f'<span class="src">{_name(row.source_url)}</span>',
        ])
    heads = [
        "Model", "Effective from", *(["Prompt over"] if tiers else []), "Input",
        "Output", "Cache read", "Cache write", "Cache write 1 hour",
        "Records priced", "Checked", "Source",
    ]
    caption = (f"From {_name(prices_name)}, {_name(s.currency)} "
               "per 1,000,000 tokens")
    table = _table(caption, heads, rows, left=(0, 1, len(heads) - 1), shown=True)
    return _section("prices", title, _box(title, table, "tall"))


def _footer(s: report.Summary, shows_caps: bool) -> str:
    lines = [f"Report by agentspend {__version__}.", "All times are UTC."]
    names = "This file holds the agent, project and task names from the ledger."
    if s.records:
        lines += [
            "Costs are worked out from recorded tokens and the prices above. "
            "They are not bills.",
            "Cache hit rate is cache read divided by input, cache read and cache "
            "write tokens.",
            *([report.SYNTHETIC_NOTE] if s.all_synthetic else []),
            names,
        ]
    elif shows_caps:
        lines.append(names)
    return "<footer>\n" + "".join(f"<p>{line}</p>\n" for line in lines) + "</footer>\n"


# ---------------------------------------------------------------- the page


def render_html(
    collected: report.Collected,
    *,
    prices_name: str,
    ingest: Mapping | None,
    as_of: datetime,
    as_of_given: bool,
    stale_after: int,
    budgets_given: bool,
) -> str:
    """The whole page. collected must hold every breakdown.

    ingest is the parsed ingest summary, or None when it is not beside the
    records file. as_of is the report time, with its time zone.
    """
    s = collected.summary("agent")
    rejected = report.rejected_lines(ingest)
    header = ["<header>", "<h1>Agent spend</h1>"]
    title = "Agent spend, no records"
    span = ["no records"]
    if s.ledger_records:
        start, end = report.period(s)
        count = _records(s.records) if s.records else "no records"
        days = f"{start} to {end}"
        if not s.records:
            days = report.no_records_in_period(s)[0]
        span = [f"{days} (UTC)", count]
        if s.records:
            title = f"Agent spend, {start} to {end}"
    header.append(f"<p>{_parts([*span, f'amounts in {_name(s.currency)}'])}</p>")
    when = [f"Report time {_utc(as_of)}"]
    if as_of_given:
        when.append("set with <code>--as-of</code>")
    if s.ledger_last is not None:
        where = "" if s.last_ts == s.ledger_last else " in the ledger"
        when.append(f"Newest record{where} {_utc(s.ledger_last)}")
    header.append(f'<p class="muted">{_parts(when)}</p>')
    if s.records:
        tags = []
        if s.all_synthetic:
            tags.append('<span class="tag">Synthetic demo data</span>')
        why = report.incomplete_reasons(s, rejected)
        if why:
            tags.append('<a class="tag" href="#data-checks">'
                        f"Incomplete: {', '.join(why)}</a>")
        if s.missing_call_id:
            tags.append('<a class="tag" href="#data-checks">'
                        f"{_records(s.missing_call_id)} with no call id</a>")
        if tags:
            header.append("<p>" + "\n".join(tags) + "</p>")
    header.append("</header>")

    body = ["\n".join(header) + "\n"]
    last = s.ledger_last
    if last is not None and (as_of - last).total_seconds() > stale_after * 86400:
        days = fmt.plural(stale_after, "day", "days")
        body.append(
            '<p class="banner">Data may be out of date. The newest record is '
            f"from {_utc(last)}, more than {days} before this report.</p>\n"
        )
    body.append("<main>\n")
    now = budget.month_of(as_of)
    shows_caps = False
    if not s.ledger_records:
        body.append(
            "<p>No records in this ledger yet. Totals are unknown, not zero.</p>\n"
            "<pre><code>agentspend demo\n"
            "agentspend ingest usage.jsonl --format jsonl -o records.jsonl"
            "</code></pre>\n"
        )
    elif not s.records:
        body.append(
            f"<p>{report.no_records_in_period(s)[1]} This ledger holds "
            f"{report.ledger_holds(s)}.</p>\n"
        )
        if budgets_given:
            caps = _caps(collected)
            shows_caps = bool(caps)
            body.append(_budgets(
                s, caps, collected.last_month, budgets_given, now
            ))
    else:
        month = collected.last_month
        caps = _caps(collected)
        days = collected.summary("day")
        body += [
            _cards(s, rejected, caps, month),
            _budgets(s, caps, month, budgets_given, now),
            _section("by-day", "Spend by day", f"{_chart(days)}\n{_day_table(days)}"),
            '<div class="three">\n',
            *(_breakdown(collected.summary(by)) for by in ("agent", "project", "model")),
            "</div>\n",
            _cache(collected.summary("model")),
            _tasks(collected.summary("task")),
            _checks(s, ingest, as_of, as_of_given),
            _prices(s, prices_name),
        ]
    body.append("</main>\n")
    body.append(_footer(s, shows_caps))
    return (
        "<!doctype html>\n"
        '<html lang="en">\n<head>\n'
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="color-scheme" content="light dark">\n'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        "style-src 'unsafe-inline'; img-src data:\">\n"
        f"<title>{title}</title>\n"
        f'<link rel="icon" href="{_ICON}">\n'
        f"<style>\n{_STYLE}</style>\n"
        '</head>\n<body>\n<div class="page">\n'
        + "".join(body)
        + "</div>\n</body>\n</html>\n"
    )

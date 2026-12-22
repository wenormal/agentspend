"""The HTML page: its figures are those of the terminal, and each state shows."""

import json
import os
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from html.parser import HTMLParser
from random import Random

import pytest

from agentspend import cli, fmt, ingest, report
from agentspend.html import _axis, render_html
from agentspend.price import load_prices
from agentspend.types import Record

ROW = """  - model: {model}
    maker: demo
    effective_from: "2026-01-01"
    input_per_m: "3"
    output_per_m: "15"
    cache_read_per_m: "0.3"
    cache_write_per_m: "3.75"
    source_url: {source}
    checked: "2026-12-01"
"""
PRICE_TEXT = (
    "currency: USD\nmodels:\n"
    + ROW.format(model="m-split", source="https://example.com/prices")
    + '    cache_write_1h_per_m: "6"\n'
    + ROW.format(model="m-flat", source="synthetic")
)
START = datetime(2026, 10, 1, tzinfo=timezone.utc)
AS_OF = "2026-12-31T00:00:00Z"
CODES = {
    "At cap: new calls are refused": 1, "At cap": 1, "Cannot decide": 2,
    "Near cap": 0, "Under cap": 0,
}


def record(n, when=START, **more):
    values = dict(
        call_id=f"c-{n}", ts=when, agent="planner", project="docs", task_id="t1",
        session_id=None, maker="demo", model="m-flat", input_tokens=1000,
        output_tokens=100, cache_read_tokens=None, cache_write_tokens=None,
        reported_cost=None,
    )
    values.update(more)
    return Record(**values)


def write(folder, records, caps=None):
    """records.jsonl, prices.yaml and, with caps, budgets.yaml in folder."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "records.jsonl").write_text(
        "".join(r.to_json_line() + "\n" for r in records), encoding="utf-8"
    )
    (folder / "prices.yaml").write_text(PRICE_TEXT, encoding="utf-8")
    if caps is not None:
        entries = "".join(
            f'  - {kind}: {json.dumps(name)}\n    monthly_cap: "{cap}"\n'
            for (kind, name), cap in caps.items()
        )
        (folder / "budgets.yaml").write_text(
            "currency: USD\nbudgets:\n" + entries, encoding="utf-8"
        )


def run(folder, *more, as_of=AS_OF, budgets=None):
    args = [
        "html", str(folder / "records.jsonl"), "--prices", str(folder / "prices.yaml"),
        "-o", str(folder / "page.html"), "--as-of", as_of,
    ]
    if budgets is None:
        budgets = (folder / "budgets.yaml").exists()
    if budgets:
        args += ["--budgets", str(folder / "budgets.yaml")]
    return cli.main(args + list(more))


def page(folder, *more, **kw):
    assert run(folder, *more, **kw) == 0
    return (folder / "page.html").read_text(encoding="utf-8")


class Tables(HTMLParser):
    """caption -> rows of cell texts, without the notes under a name."""

    def __init__(self, text):
        super().__init__()
        self.tables, self.caption, self.cell = {}, None, None
        self.in_caption, self.skip = False, []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        if self.skip or dict(attrs).get("class") in ("note", "track"):
            self.skip.append(tag)
        elif tag == "caption":
            self.caption, self.in_caption = "", True
        elif tag == "tr":
            self.row = []
        elif tag in ("td", "th"):
            self.cell = ""

    def handle_endtag(self, tag):
        if self.skip:
            self.skip.pop()
        elif tag == "caption":
            self.in_caption = False
            self.tables[self.caption] = []
        elif tag in ("td", "th"):
            self.row.append(self.cell.strip())
            self.cell = None
        elif tag == "tr":
            self.tables[self.caption].append(self.row)

    def handle_data(self, data):
        if self.skip:
            return
        if self.in_caption:
            self.caption += data
        elif self.cell is not None:
            self.cell += data


def terminal_rows(records, by, prices, limit):
    """The rows of the terminal table, total row included."""
    s = report.summarize(records, by, prices=prices)
    lines = report.render(
        s, ledger_name="records.jsonl", prices_name="prices.yaml", limit=limit
    )
    start = lines.index(f"Spend by {by} (USD)") + 2
    body = lines[start:lines.index("", start)]
    return [line.strip().rsplit(maxsplit=3) for line in body if not line.endswith(".")]


def make_set(rng, i):
    """One random set of records. The first six are the corner cases."""
    count = 800 if i == 0 else rng.randrange(5, 80)
    agents = 400 if i == 0 else rng.randrange(1, 12)
    days = {1: 1, 2: 93}.get(i, rng.randrange(1, 70))
    models = {3: ["m-new"]}.get(i, ["m-split", "m-flat", "m-flat", "m-new"])
    if i % 3 == 0 and i != 3:
        models = ["m-split", "m-flat"]
    records = []
    for n in range(count):
        day = n if n < days and i == 2 else rng.randrange(days)
        cached = i != 4 and rng.random() < 0.6
        small = i == 5
        records.append(record(
            n,
            START + timedelta(days=day, seconds=rng.randrange(86400)),
            agent=f"agent-{n % agents}",
            project=f"project-{rng.randrange(10)}",
            task_id=f"task-{rng.randrange(30)}",
            model=rng.choice(models),
            input_tokens=rng.randrange(1, 100 if small else 900_000),
            output_tokens=rng.randrange(1, 100 if small else 90_000),
            cache_read_tokens=rng.randrange(1000) if cached else None,
            cache_write_tokens=rng.randrange(1000 if small else 400_000) if cached else None,
        ))
    return records


def make_caps(rng, records, prices):
    """Caps near the spend of the last month, so that every status turns up."""
    month = max(r.ts for r in records).strftime("%Y-%m")
    spend = {}
    for r in records:
        if r.ts.strftime("%Y-%m") == month and r.model != "m-new":
            spend[r.agent] = spend.get(r.agent, 0) + prices.cost(r)
    names = sorted({r.agent for r in records})
    caps = {}
    for name in rng.sample(names, min(4, len(names))):
        factor = Decimal(rng.choice(("0.5", "1", "1.01", "1.2", "3")))
        cap = max(spend.get(name, Decimal(0)) * factor, Decimal("0.01"))
        caps[("agent", name)] = f"{cap:.6f}"
    return caps


def cap_rows(text):
    """name -> (status word, figures) for every cap row."""
    rows = {}
    for block in re.findall(r'<li class="cap">(.*?)</li>', text, re.S):
        name = re.search(r"<bdi>(.*?)</bdi>", block).group(1)
        word = re.search(r'class="status \w+">(.*?)</p>', block).group(1)
        used = re.search(r'class="used">(.*?)</p>', block).group(1)
        used = used.replace("<bdi>", "").replace("</bdi>", "")
        rows[name] = (word, used)
    return rows


def test_figures_and_statuses_match_the_terminal(tmp_path, capsys):
    rng = Random(20261221)
    seen = set()
    for i in range(60):
        folder = tmp_path / str(i)
        records = make_set(rng, i)
        write(folder, records)
        prices = load_prices(folder / "prices.yaml")
        caps = make_caps(rng, records, prices)
        write(folder, records, caps)
        text = page(folder)
        tables = Tables(text).tables

        wanted = [("Spend of each day", "day", None),
                  ("Most expensive tasks", "task", 10)]
        for by in ("agent", "project", "model"):
            wanted.append((f"Spend by {by}", by, 8))
            groups = len(report.summarize(records, by, prices=prices).groups)
            if groups > 8:
                wanted.append((f"All {groups:,} {by}s", by, 200))
            else:
                assert f"All {groups:,} {by}s" not in tables
        for caption, by, limit in wanted:
            want = terminal_rows(records, by, prices, limit)
            if by == "day":
                want = [[day, spend, n] for day, spend, _, n in want]
                days = report.summarize(records, "day", prices=prices).groups
                counts = [g.unpriced_records for g in days]
                if any(counts):
                    for row, n in zip(want, [*counts, sum(counts)]):
                        row.append(f"{n:,}")
            assert tables[caption][1:] == want, (i, caption)
        models = report.summarize(records, "model", prices=prices).groups
        assert [(row[0], row[2]) for row in tables["Cache hit rate by model"][1:]] == [
            (g.key, "No cache data" if g.cache_hit_rate is None
             else fmt.format_rate(g.cache_hit_rate))
            for g in models
        ]

        rows = cap_rows(text)
        assert len(rows) == len(caps)
        month = max(r.ts for r in records).strftime("%Y-%m")
        for (kind, name) in caps:
            capsys.readouterr()
            code = cli.main([
                "budget", "check", str(folder / "records.jsonl"), f"--{kind}", name,
                "--estimate", "0", "--month", month,
                "--budgets", str(folder / "budgets.yaml"),
                "--prices", str(folder / "prices.yaml"),
            ])
            said = capsys.readouterr()
            word, used = rows[name]
            assert CODES[word] == code, (i, name)
            seen.add(word)
            figures = re.match(r"(?:at least )?(\S+) of (\S+) USD", used)
            spent, cap = figures.groups()
            if code != 2:
                assert f"spent {spent} of {cap} USD" in said.out
            elif "between" in said.err:
                assert f"between {spent} and " in said.err
                assert f" of {cap} USD" in said.err
    assert seen == set(CODES)


def test_the_same_input_gives_the_same_bytes(tmp_path):
    rng = Random(3)
    write(tmp_path, make_set(rng, 7), {("agent", "agent-0"): "1"})
    assert page(tmp_path).encode() == page(tmp_path).encode()


@pytest.mark.parametrize("age, days, stale", [
    (timedelta(days=7), "7", False),
    (timedelta(days=7, seconds=1), "7", True),
    (timedelta(0), "0", False),
    (timedelta(seconds=1), "0", True),
])
def test_stale(tmp_path, age, days, stale):
    write(tmp_path, [record(1)])
    as_of = (START + age).strftime("%Y-%m-%dT%H:%M:%SZ")
    text = page(tmp_path, "--stale-after", days, as_of=as_of)
    assert ("Data may be out of date." in text) is stale
    if stale:
        assert (f"The newest record is from 2026-10-01 00:00 UTC, more than "
                f"{days} days before this report.") in text


def test_empty_ledger_and_empty_period(tmp_path, capsys):
    write(tmp_path, [])
    text = page(tmp_path)
    assert "No records in this ledger yet. Totals are unknown, not zero." in text
    assert "agentspend ingest usage.jsonl --format jsonl -o records.jsonl" in text
    assert 'class="card"' not in text and 'class="chart"' not in text
    assert "<title>Agent spend, no records</title>" in text
    assert capsys.readouterr().out.endswith("(0 records).\n")

    write(tmp_path, [record(1), record(2, START + timedelta(days=9))])
    text = page(tmp_path, "--since", "2026-12-01", "--until", "2026-12-05")
    assert ("No records from 2026-12-01 to 2026-12-05. This ledger holds 2 records "
            "from 2026-10-01 to 2026-10-10.") in text
    assert 'class="card"' not in text


def test_cards_budgets_and_labels(tmp_path):
    write(tmp_path, [record(1, synthetic=True), record(2, call_id=None, synthetic=True)])
    text = page(tmp_path)
    assert '<p class="fig">Not set</p>' in text
    assert ("No budgets set. Pass <code>--budgets budgets.yaml</code> to show "
            "spend against caps.") in text
    assert "Synthetic demo data" in text and report.SYNTHETIC_NOTE in text
    assert '<a class="tag" href="#data-checks">1 record with no call id</a>' in text
    assert "every record has a price" in text and "No cache data" in text

    write(tmp_path, [record(1), record(2, START + timedelta(days=9), agent="Planner")],
          {("agent", "planner"): "100"})
    text = page(tmp_path, "--since", "2026-10-05")
    assert "Spend of the whole month." in text
    assert '<p class="fig">All under cap</p>' in text
    assert "of 1 cap, 2026-10" in text
    assert ('1 record of 2026-10 under "<bdi>Planner</bdi>" is not counted for '
            '"<bdi>planner</bdi>"') in text
    assert "Spend of the whole month." not in page(tmp_path)


def test_unpriced_and_days(tmp_path):
    write(tmp_path, [
        record(1, model="m-new"),
        record(2, START + timedelta(days=2)),
    ])
    text = page(tmp_path)
    assert 'title="2026-10-01: n/a, 1 record"' in text
    assert 'title="2026-10-02: no records"' in text
    assert "A grey mark is a day with no records." in text
    assert "A striped mark is a day whose records have no price." in text
    assert "Models with no price: 1 (<bdi>m-new</bdi>, 1 record; its cost" in text
    assert "Incomplete: 1 model has no price" in text
    assert "Highest day 2026-10-03: 0.0045 USD." in text


def test_long_periods_and_share_notes(tmp_path):
    records = [record(n, START + timedelta(days=n)) for n in range(93)]
    records.append(record(99, model="m-new"))
    write(tmp_path, records)
    text = page(tmp_path)
    assert "The chart shows the last 92 days." in text
    assert text.count('<div class="d') == 92
    assert '<span class="note">1 unpriced</span>' in text
    write(tmp_path, records[:92])
    assert "last 92 days" not in page(tmp_path)


def test_a_total_under_one(tmp_path):
    write(tmp_path, [record(1, input_tokens=1, output_tokens=0)])
    text = page(tmp_path)
    assert '<p class="fig">&lt;0.0001 <small><bdi>USD</bdi></small></p>' in text
    assert "<0" not in text and ">&lt;0.0001</td>" in text


def test_records_with_no_task_id(tmp_path):
    write(tmp_path, [])
    prices = load_prices(tmp_path / "prices.yaml")
    collected = report.collect([record(1, task_id=""), record(2)], prices)
    text = render_html(
        collected, prices_name="prices.yaml",
        ingest=None, as_of=START, as_of_given=False, stale_after=7,
        budgets_given=False,
    )
    assert "1 record has no task id and is not listed." in text
    assert "set with" not in text


def summary(folder, **more):
    data = {"out_path": str(folder / "records.jsonl"), "rejected": 0,
            "duplicates_dropped": 0}
    data.update(more)
    (folder / "records.ingest-summary.json").write_text(json.dumps(data))


def test_data_checks(tmp_path):
    write(tmp_path, [record(1)])
    text = page(tmp_path)
    assert ("Ingest summary not found: rejected lines and dropped duplicates are "
            "unknown.") in text
    assert "All checks clear." not in text

    summary(tmp_path)
    text = page(tmp_path)
    assert "All checks clear." in text
    assert "Records with no call id: 0</li>" in text
    assert "Models with no price: 0</li>" in text
    assert "Duplicates dropped: 0</li>" in text
    assert "Cache writes" not in text and "Unknown fields" not in text

    summary(tmp_path, rejected=2, duplicates_dropped=1,
            unknown_fields=[{"field": "cache_write_tokns", "records": 1}])
    text = page(tmp_path)
    assert "Unknown fields: 1 (<bdi>cache_write_tokns</bdi>, 1 record)" in text
    assert "Lines rejected at ingest: 2" in text and "Duplicates dropped: 1" in text
    assert "Incomplete: 2 lines were rejected" in text
    assert "All checks clear." not in text

    summary(tmp_path, rejected="many")
    assert ("Ingest summary cannot be read: rejected lines and dropped duplicates "
            "are unknown.") in page(tmp_path)

    write(tmp_path, [record(1, model="m-split", cache_write_tokens=10)])
    assert ("Cache writes with no split: 1 (priced at the 5-minute rate, so the "
            "total may be low)") in page(tmp_path)
    late = page(tmp_path, as_of="2026-09-30T00:00:00Z")
    assert "The ledger has records from after the report time." in late


HOSTILE = (
    "</td><script>alert(1)</script>", '"><img src=x>', "abc‏def", "n" * 200,
)


def test_names_are_shown_as_text(tmp_path):
    records = [
        record(n, agent=name, project=name, task_id=name, model=name)
        for n, name in enumerate(HOSTILE)
    ]
    write(tmp_path, records, {("agent", name): "1" for name in HOSTILE})
    text = page(tmp_path)
    assert "<script" not in text and "<img" not in text
    assert "&lt;/td&gt;&lt;script&gt;alert(1)&lt;/script&gt;" in text
    assert "&quot;&gt;&lt;img src=x&gt;" in text
    assert "n" * 200 in text
    assert "‏" not in text  # not printable, so a space
    tables = Tables(text).tables
    names = {row[0] for row in tables["Spend by agent"][1:-1]}
    assert names == {fmt.one_line(name) for name in HOSTILE}


@pytest.mark.parametrize("name", [
    "records.jsonl", "prices.yaml", "budgets.yaml", "records.rejects.jsonl",
    "records.ingest-summary.json", "ingest-summary.json", "soft", "hard",
])
def test_refused_outputs(tmp_path, capsys, name):
    write(tmp_path, [record(1)], {("agent", "planner"): "1"})
    if name == "soft":
        os.symlink(tmp_path / "records.jsonl", tmp_path / name)
    if name == "hard":
        os.link(tmp_path / "budgets.yaml", tmp_path / name)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    assert run(tmp_path, "-o", str(tmp_path / name)) == 2
    assert capsys.readouterr().err.startswith("agentspend: error: -o names")
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before


@pytest.mark.parametrize("error, code", [(OSError(28, "No space"), 2), (RuntimeError(), 1)])
def test_a_crash_while_writing_leaves_nothing(tmp_path, monkeypatch, error, code):
    write(tmp_path, [record(1)])
    (tmp_path / "page.html").write_text("<!doctype html>\n<title>Agent spend</title> old")
    before = sorted(os.listdir(tmp_path))

    def fail(handle):
        raise error

    monkeypatch.setattr(ingest.os, "fsync", fail)
    assert run(tmp_path) == code
    assert sorted(os.listdir(tmp_path)) == before
    assert (tmp_path / "page.html").read_text() == "<!doctype html>\n<title>Agent spend</title> old"


@pytest.mark.parametrize("more, said", [
    (["--as-of", "2026-1-1T00:00:00Z"], "bad time"),
    (["--stale-after", "-1"], "--stale-after"),
    (["--stale-after", "1.5"], "--stale-after"),
    (["--since", "2026-13-01"], "bad date"),
    (["--since", "2026-10-02", "--until", "2026-10-01"], "--since is after --until"),
    (["--budgets", "absent.yaml"], "budgets file not found"),
    (["--prices", "absent.yaml"], "price file not found"),
    (["--nothing"], "unrecognized"),
])
def test_errors_write_no_page(tmp_path, capsys, more, said):
    write(tmp_path, [record(1)])
    assert run(tmp_path, *more) == 2
    err = capsys.readouterr().err
    assert said in err and err.count("\n") == 1
    assert not (tmp_path / "page.html").exists()


def test_unreadable_ledgers_write_no_page(tmp_path, capsys):
    assert cli.main(["html", str(tmp_path / "absent.jsonl")]) == 2
    assert "ledger not found" in capsys.readouterr().err
    write(tmp_path, [record(1)])
    with open(tmp_path / "records.jsonl", "a") as handle:
        handle.write("not json\n")
    assert run(tmp_path) == 2
    assert "is not a clean records file" in capsys.readouterr().err
    assert not (tmp_path / "page.html").exists()


def test_default_name_is_the_day_of_the_report(tmp_path, monkeypatch, capsys):
    write(tmp_path, [record(1)])
    monkeypatch.chdir(tmp_path)
    assert cli.main(["html", "records.jsonl", "--as-of", AS_OF]) == 0
    assert capsys.readouterr().out == (
        "Wrote agentspend-2026-12-31.html (1 record, 2026-10-01 to 2026-10-01 UTC).\n"
    )
    assert (tmp_path / "agentspend-2026-12-31.html").is_file()


def test_day_table_columns(tmp_path):
    write(tmp_path, [record(1, model="m-new"), record(2),
                     record(3, START + timedelta(days=1))])
    text = page(tmp_path)
    assert Tables(text).tables["Spend of each day"] == [
        ["Day", "Spend (USD)", "Records", "No price"],
        ["2026-10-01", "0.0045", "2", "1"],
        ["2026-10-02", "0.0045", "1", "0"],
        ["Total", "0.0090", "3", "1"],
    ]
    days = text.split('<div class="x tall days"')[1].split("</table>")[0]
    assert 'class="note"' not in days and "Share" not in days
    write(tmp_path, [record(1)])
    assert "No price" not in page(tmp_path)


@pytest.mark.parametrize("top, high, half", [
    ("2.5", "2.50", "1.25"), ("1E+4", "10,000", "5,000"),
    ("0.5", "0.50", "0.25"), ("1", "1.0", "0.5"), ("0.001", "0.0010", "0.0005"),
])
def test_axis_labels(top, high, half):
    assert _axis(Decimal(top)) == (high, half)


def test_a_chart_with_no_text_and_no_chart_at_all(tmp_path):
    write(tmp_path, [record(1, model="m-new"), record(2, START + timedelta(days=1))])
    chart = page(tmp_path).split('<div class="plot">')[1].split('<div class="xl">')[0]
    assert "<span" not in chart and 'class="d noprice" title=' in chart
    write(tmp_path, [record(1, model="m-new")])
    text = page(tmp_path)
    assert "<p>No day has a price.</p>" in text and 'class="chart"' not in text
    assert "Spend of each day" in Tables(text).tables


def test_header_parts_and_newest_record(tmp_path):
    write(tmp_path, [record(1), record(2, START + timedelta(days=40))])
    header = page(tmp_path, "--until", "2026-10-05").split("</header>")[0]
    parts = re.findall(r'<span class="nb">(.*?)</span>', header)
    assert parts == [
        "2026-10-01 to 2026-10-05 (UTC)", "1 record", "amounts in <bdi>USD</bdi>",
        "Report time 2026-12-31 00:00 UTC", "set with <code>--as-of</code>",
        "Newest record in the ledger 2026-11-10 00:00 UTC",
    ]


@pytest.mark.parametrize("more, said", [
    (["--until", "2026-10-30"], True), (["--until", "2026-10-31"], False),
    (["--since", "2026-10-01"], False), (["--since", "2026-10-02"], True),
])
def test_a_period_that_cuts_the_month(tmp_path, more, said):
    write(tmp_path, [record(1, START + timedelta(days=4))],
          {("agent", "planner"): "1"})
    assert ("Spend of the whole month." in page(tmp_path, *more)) is said


def test_card_order_footer_and_price_dates(tmp_path):
    write(tmp_path, [record(1)])
    text = page(tmp_path)
    assert re.findall(r'<div class="card"><p class="muted">(.*?)</p>', text) == [
        "Total spend", "Budgets", "Cost per task", "Cache hit rate"]
    assert '<td><span class="nb">2026-01-01</span></td>' in text
    for text in (page(tmp_path, "--since", "2026-12-01"),
                 (write(tmp_path, []), page(tmp_path))[1]):
        footer = text.split("<footer>")[1].split("</footer>")[0]
        assert footer.count("<p>") == 2 and "All times are UTC." in footer


def test_layout_rules(tmp_path):
    write(tmp_path, [])
    style = page(tmp_path).split("<style>")[1].split("</style>")[0]
    narrow = style.split("@media (max-width:719.98px){")[1].split("\n}")[0]
    for scope, rules in ((".three ", style), ("", narrow)):
        for rule in (
            f"{scope}th,{scope}td{{padding:4px}}",
            f"{scope}th:first-child,{scope}td:first-child{{padding-left:0}}",
            f"{scope}th:last-child,{scope}td:last-child{{padding-right:0}}",
            f"{scope}tbody th{{min-width:6.5em}}",
        ):
            assert rule in rules
    middle = style.split("@media (min-width:720px){")[1].split("\n}")[0]
    assert ".cards{" in middle and ".cap" not in middle
    wide = style.split("@media (min-width:1000px){")[1].split("\n}")[0]
    assert ".cap{display:grid" in wide and style.count(".cap{display:grid") == 1
    assert ("grid-template-columns:minmax(0,12em) minmax(64px,1fr) "
            "minmax(0,22em) minmax(0,15em)") in wide
    assert ("@media (min-width:1112px){.three{grid-template-columns:"
            "repeat(3,minmax(0,1fr))}}") in style
    assert style.count("repeat(3,") == 1
    assert ".cap .used{text-align:right;font-variant-numeric:tabular-nums}" in wide
    assert ".cap .why,.cap .others{grid-column:1/-1" in wide
    assert ".tall{max-height:24rem" in style and ".days{max-height:15rem}" in style
    assert "padding:12px;margin:16px 0}" in style


def four_caps(folder):
    """One cap of each status, with every record in 2026-10."""
    write(folder, [
        record(1, agent="a-at"), record(2, agent="a-cannot"),
        record(3, agent="a-cannot", model="m-new"),
        record(4, agent="a-near"), record(5, agent="a-under"),
    ], {("agent", "a-at"): "0.001", ("agent", "a-cannot"): "100",
        ("agent", "a-near"): "0.005", ("agent", "a-under"): "100"})


def test_budgets_stand_on_a_page_of_an_empty_period(tmp_path):
    four_caps(tmp_path)
    period = ("--since", "2026-12-01", "--until", "2026-12-05")
    text = page(tmp_path, *period)
    assert text.index("No records from 2026-12-01") < text.index('<section id="budgets"')
    assert "Budgets, 2026-12</h2>" in text and text.count('<li class="cap">') == 4
    assert 'id="budgets"' not in page(tmp_path, *period, budgets=False)
    names = "<p>This file holds the agent, project and task names from the ledger.</p>"
    assert names in text
    assert names not in page(tmp_path, *period, budgets=False)


@pytest.mark.parametrize("as_of,month", [
    ("2026-10-31T00:00:00Z", "2026-10"),
    ("2026-11-01T00:00:00Z", "2026-11"),
    ("2026-09-30T23:59:59Z", "2026-09"),
])
def test_status_words_and_the_month_of_the_report_time(tmp_path, as_of, month):
    four_caps(tmp_path)
    text = page(tmp_path, as_of=as_of)
    words = re.findall(r'class="status \w+">(.*?)</p>', text)
    same = month == "2026-10"
    at = "At cap: new calls are refused" if same else "At cap"
    assert words == [at, "Cannot decide", "Near cap", "Under cap"]
    line = f"<p>These caps are for 2026-10. The report time is in {month}.</p>"
    assert (line in text) is not same
    if not same:
        assert "Budgets, 2026-10</h2>\n" + line in text
        assert "new calls are refused" not in text


@pytest.mark.parametrize("given", [True, False])
def test_newest_record_of_period_and_ledger(tmp_path, given):
    write(tmp_path, [record(1), record(2, START + timedelta(days=9))])
    assert "Newest record 2026-10-10 00:00 UTC" in page(tmp_path)
    for period in (("--until", "2026-10-05"), ("--since", "2026-11-01")):
        assert "Newest record in the ledger 2026-10-10 00:00 UTC" in page(tmp_path, *period)
    prices = load_prices(tmp_path / "prices.yaml")
    text = render_html(
        report.collect([record(1)], prices), prices_name="prices.yaml", ingest=None,
        as_of=START - timedelta(days=1), as_of_given=given, stale_after=7,
        budgets_given=False,
    )
    after = "The ledger has records from after the report time."
    clock = "The newest record is later than the report time. Check the clock"
    assert (after in text) is given and (clock in text) is not given


def test_the_cap_row_says_when_it_counts_the_higher_price(tmp_path):
    line = ('<p class="muted why">Counts cache writes with no split at the one-hour '
            "price; the tables use the five-minute price.</p>")
    split = record(1, model="m-split", cache_write_tokens=1000)
    write(tmp_path, [split], {("agent", "planner"): "100"})
    assert page(tmp_path).count(line) == 1
    # At the cap the lower figure shows, and with no 1 hour price there is one.
    write(tmp_path, [split], {("agent", "planner"): "0.001"})
    assert line not in page(tmp_path)
    write(tmp_path, [record(1, cache_write_tokens=1000)], {("agent", "planner"): "100"})
    assert line not in page(tmp_path)


def test_chart_titles_and_zero_days(tmp_path):
    write(tmp_path, [
        record(1), record(2, model="m-new"),
        record(3, START + timedelta(days=1), input_tokens=0, output_tokens=0),
    ])
    text = page(tmp_path)
    assert 'title="2026-10-01: 0.0045 USD, 2 records, 1 unpriced"' in text
    assert 'title="2026-10-02: 0.0000 USD, 1 record"><i style="height:0.00%;min-height:1px">' in text


def test_the_currency_stands_alone_wherever_it_is_text(tmp_path):
    write(tmp_path, [record(1, model="m-split", cache_write_tokens=1000)],
          {("agent", "planner"): "0.009"})
    text = page(tmp_path)
    assert "Spend is between" in text
    body = text.split("</style>")[1].replace("<bdi>USD</bdi>", "")
    assert "USD" not in re.sub(r"<[^>]*>", "", body)


@pytest.mark.parametrize("flags,span,sentence", [
    (("--since", "2026-10-02"), "from 2026-10-02 on", "No records from 2026-10-02 on."),
    (("--until", "2026-09-20"), "up to 2026-09-20", "No records up to 2026-09-20."),
])
def test_an_open_period_with_no_records(tmp_path, capsys, flags, span, sentence):
    write(tmp_path, [record(1)])
    text = page(tmp_path, *flags)
    assert f'<span class="nb">{span} (UTC)</span>' in text
    assert f"<p>{sentence} This ledger holds 1 record" in text
    assert f"(0 records, {span} UTC)." in capsys.readouterr().out

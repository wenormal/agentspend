"""One pass over the records gives the same figures and keeps no record."""

import tracemalloc
from dataclasses import fields
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from random import Random

import pytest

from agentspend import cli, report
from agentspend.budget import Budgets, CurrencyError, check
from agentspend.money import exact
from agentspend.price import PriceTable
from agentspend.types import PriceError, Record


def _row(model, **more):
    row = {
        "model": model, "maker": "demo", "effective_from": "2026-01-01",
        "input_per_m": "3", "output_per_m": "15", "cache_read_per_m": "0.3",
        "cache_write_per_m": "3.75", "source_url": "synthetic",
        "checked": "2026-12-01",
    }
    row.update(more)
    return row


# m-new has no price. m-flat has no one-hour price.
PRICES = PriceTable.from_dict({"currency": "USD", "models": [
    _row("m-split", cache_write_1h_per_m="6"),
    _row("m-flat"),
    _row("m-tier"),
    _row("m-tier", prompt_over=500_000, input_per_m="6"),
    _row("m-tier", effective_from="2026-11-01", input_per_m="2"),
]})
MODELS = ("m-split", "m-flat", "m-tier", "m-new")


def former_summarize(records, by, since=None, until=None, prices=None):
    """summarize as it was when it kept the records in a list."""
    return _former(records, by, since, until, prices)


def _former_key(rec, by):
    if by == "day":
        return rec.ts.astimezone(timezone.utc).date().isoformat()
    if by == "task":
        return rec.task_id or ""
    return getattr(rec, by)


@exact
def _former(records, by, since, until, prices):
    ledger_n = 0
    ledger_first = ledger_last = None
    kept = []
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
    unpriced = {}
    spend = {}
    counts = {}
    unpriced_by_group = {}
    task_state = {}
    task_cost = {}
    cache_num = cache_den = 0
    missing = no_task = unsplit = 0
    for rec in kept:
        cost = None
        if prices is not None:
            try:
                cost = prices.cost(rec)
            except PriceError:
                pass
        key = _former_key(rec, by)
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
        report.Group(k, spend[k], counts[k], unpriced_by_group.get(k, 0)) for k in counts
    ]
    if by == "day":
        groups.sort(key=lambda g: g.key)
    elif by == "model":
        groups.sort(key=lambda g: (g.spend is not None, -(g.spend or 0), -g.records, g.key))
    else:
        groups.sort(key=lambda g: (g.spend is None, -(g.spend or 0), g.key))

    return report.Summary(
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


START = datetime(2026, 10, 1, tzinfo=timezone.utc)


def random_record(random, agents=("a1", "a2", "a3"), synthetic=False):
    writes = random.choice([None, None, 0, random.randrange(1, 300_000)])
    one_hour = None
    if writes is not None and random.random() < 0.3:
        one_hour = random.randrange(writes + 1)
    return Record(
        call_id=random.choice([None, "c"]),
        ts=START + timedelta(seconds=random.randrange(92 * 86_400)),
        agent=random.choice(agents),
        project=random.choice(["p1", "p2"]),
        task_id=random.choice(["", "t1", "t2", "t3", "t4"]),
        session_id=None,
        maker="demo",
        model=random.choice(MODELS),
        input_tokens=random.randrange(700_000),
        output_tokens=random.randrange(100_000),
        cache_read_tokens=random.choice([None, 0, random.randrange(300_000)]),
        cache_write_tokens=writes,
        reported_cost=None,
        synthetic=synthetic,
        cache_write_1h_tokens=one_hour,
    )


def random_day(random):
    if random.random() < 0.6:
        return None
    return date(2026, 9, 20) + timedelta(days=random.randrange(120))


NEW_FIELDS = ("groups", "days_with_records", "price_rows")
OLD_FIELDS = [f.name for f in fields(report.Summary) if f.name not in NEW_FIELDS]


def old_rows(summary):
    return [(g.key, g.spend, g.records, g.unpriced_records) for g in summary.groups]


def printed(summary):
    return report.render(summary, ledger_name="r.jsonl", prices_name="prices.yaml")


def test_one_pass_gives_what_the_list_gave():
    random = Random(20261221)
    for case in range(100):
        size = {0: 0, 1: 1}.get(case, random.randrange(2, 60))
        synthetic = case % 5 == 0
        records = [random_record(random, synthetic=synthetic) for _ in range(size)]
        since, until = random_day(random), random_day(random)
        prices = None if case % 17 == 16 else PRICES
        all_of_them = report.collect(iter(records), prices, since, until)
        for by in report.BY_KEYS:
            want = former_summarize(records, by, since, until, prices)
            alone = report.summarize(iter(records), by, since, until, prices)
            for got in (all_of_them.summary(by), alone):
                for name in OLD_FIELDS:
                    assert getattr(got, name) == getattr(want, name), (case, by, name)
                assert old_rows(got) == old_rows(want), (case, by)
                assert printed(got) == printed(want), (case, by)


@exact
def test_new_figures_agree_with_the_records():
    random = Random(7)
    for _ in range(30):
        records = [random_record(random) for _ in range(random.randrange(1, 60))]
        since, until = random_day(random), random_day(random)
        kept = [
            r for r in records
            if (since is None or r.ts.date() >= since)
            and (until is None or r.ts.date() <= until)
        ]
        got = report.collect(records, PRICES, since, until)
        used = {}
        for r in kept:
            try:
                row = PRICES.quote(r).row
            except PriceError:
                continue
            used[row] = used.get(row, 0) + 1
        summary = got.summary("agent")
        assert summary.days_with_records == len({r.ts.date() for r in kept})
        assert dict(summary.price_rows) == used
        order = [
            (u.row.model, u.row.effective_from, u.row.prompt_over or -1)
            for u in summary.price_rows
        ]
        assert order == sorted(order)
        for group in summary.groups:
            own = [
                r for r in kept if r.agent == group.key
                and (r.cache_read_tokens is not None or r.cache_write_tokens is not None)
            ]
            read = sum(r.cache_read_tokens or 0 for r in own)
            every = read + sum(r.input_tokens + (r.cache_write_tokens or 0) for r in own)
            assert (group.cache_read, group.cache_input) == (
                (read, every) if own else (None, None))


NEAR_NAMES = ("a1", "a1", "a2", "A1", "a2 ", "a3")


def test_caps_are_the_answers_of_a_check():
    random = Random(50)
    seen = set()
    for _ in range(200):
        records = [
            random_record(random, agents=NEAR_NAMES)
            for _ in range(random.randrange(0, 30))
        ]
        keys = [("agent", "a2"), ("project", "p1"), ("agent", "a1"),
                ("agent", "A1"), ("project", "nobody")]
        random.shuffle(keys)
        budgets = Budgets("USD", {
            key: Decimal(random.choice(["0.01", "1", "5", "10", "20", "1000"]))
            for key in keys
        })
        got = report.collect(
            iter(records), PRICES, random_day(random), random_day(random), budgets=budgets
        )
        for month in ("2026-09", "2026-10", "2026-11", "2026-12"):
            want = [
                check(records, PRICES, budgets, month=month, estimate=0, **{kind: name})
                for kind, name in budgets.caps
            ]
            assert got.caps(month) == want
            for v in want:
                seen.add(("allowed", v.allowed))
                seen.add(("unpriced", bool(v.unpriced.count)))
                seen.add(("unsplit", v.spent != v.spent_high))
                seen.add(("others", bool(v.others)))
    assert seen >= {("allowed", True), ("allowed", False), ("allowed", None),
                    ("unpriced", True), ("unsplit", True), ("others", True)}


def test_caps_need_budgets_in_the_currency_of_the_prices():
    assert report.collect([], PRICES).caps("2026-12") == []
    with pytest.raises(CurrencyError):
        report.collect([], PRICES, budgets=Budgets("EUR", {}))


def test_the_last_month_of_the_period():
    records = [random_record(Random(1))]
    newest = records[0].ts.strftime("%Y-%m")
    assert report.collect(records, PRICES).last_month == newest
    assert report.collect(records, PRICES, until=date(2027, 2, 3)).last_month == "2027-02"
    assert report.collect([], PRICES).last_month is None


def test_only_the_breakdowns_asked_for_are_given():
    got = report.collect([], PRICES, by=("day",))
    assert got.summary("day").groups == []
    with pytest.raises(ValueError):
        got.summary("agent")
    with pytest.raises(ValueError):
        report.collect([], PRICES, by=("colour",))


def _peak(count):
    def records():
        for i in range(count):
            yield Record(
                call_id=f"c{i}", ts=START + timedelta(seconds=(i % 200) * 3600),
                agent=f"a{i % 3}", project="p1", task_id=f"t{i % 200}",
                session_id=None, maker="demo", model=MODELS[i % 4],
                input_tokens=1000 + i, output_tokens=100, cache_read_tokens=10,
                cache_write_tokens=10, reported_cost=None,
            )

    budgets = Budgets("USD", {("agent", "a1"): Decimal("5")})
    tracemalloc.start()
    try:
        got = report.collect(records(), PRICES, budgets=budgets)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert got.summary("task").records == count
    return peak


def test_memory_does_not_grow_with_the_number_of_records():
    _peak(1000)  # what is set up once is not counted against either run
    assert _peak(40_000) < 1.3 * _peak(20_000)


def test_a_record_is_priced_once(monkeypatch):
    random = Random(3)
    records = [random_record(random, agents=NEAR_NAMES[:3]) for _ in range(200)]
    calls = {"quote": 0, "row_for": 0}
    for name in calls:
        def counted(self, *args, _name=name, _real=getattr(PriceTable, name)):
            calls[_name] += 1
            return _real(self, *args)

        monkeypatch.setattr(PriceTable, name, counted)
    budgets = Budgets("USD", {("agent", "a1"): Decimal("5"),
                              ("project", "p1"): Decimal("5")})
    report.collect(records, PRICES, budgets=budgets)
    assert calls == {"quote": 200, "row_for": 200}


def _one(**more):
    values = dict(
        call_id="c", ts="2026-12-01T00:00:00Z", agent="a1", project="p1",
        task_id="t1", session_id=None, maker="demo", model="m-flat",
        input_tokens=1000, output_tokens=0, cache_read_tokens=None,
        cache_write_tokens=None, reported_cost=None,
    )
    values.update(more)
    return Record(**values)


def test_a_group_with_no_cache_field_has_no_rate_and_zero_is_a_rate():
    def rate(**more):
        return report.summarize([_one(**more)], "agent").groups[0].cache_hit_rate

    assert rate() is None
    assert rate(cache_read_tokens=0, cache_write_tokens=0) == 0
    assert rate(cache_read_tokens=1000) == Decimal("0.5")


@pytest.mark.parametrize("tokens, near", [
    (7_999_999, False), (8_000_000, True), (9_999_999, True), (10_000_000, False),
])
def test_near_cap_starts_at_80_percent_and_ends_at_a_refusal(tokens, near):
    budgets = Budgets("USD", {("agent", "a1"): Decimal("30")})
    got = report.collect([_one(input_tokens=tokens)], PRICES, budgets=budgets)
    assert got.caps("2026-12")[0].near_cap is near


def test_a_bad_line_halfway_prints_no_part_of_a_report(tmp_path, capsys):
    path = tmp_path / "records.jsonl"
    line = _one().to_json_line() + "\n"
    path.write_text(line + "not json\n" + line)
    assert cli.main(["report", str(path)]) == 2
    out = capsys.readouterr()
    assert out.out == ""
    assert "is not a clean records file (line 2: " in out.err

import json
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from agentspend import cli, report
from agentspend.ingest import read_records
from agentspend.price import PriceTable, load_prices
from agentspend.types import Record

PRICES = PriceTable.from_dict({
    "currency": "USD",
    "models": [{
        "model": "m-priced", "maker": "demo",
        "effective_from": "2026-01-01T00:00:00Z",
        "input_per_m": "1.00", "output_per_m": "2.00",
        "cache_read_per_m": "0.10", "cache_write_per_m": "1.25",
        "source_url": "synthetic", "checked": "2026-12-01",
    }],
})
EMPTY = PriceTable("USD", [])


def rec(ts="2026-12-01T10:00:00Z", agent="a1", project="p1", model="m-priced",
        task="t1", inp=1_000_000, out=0, cr=None, cw=None, call_id="c", syn=False):
    return Record(
        call_id=call_id, ts=ts, agent=agent, project=project, task_id=task,
        session_id=None, maker="demo", model=model, input_tokens=inp,
        output_tokens=out, cache_read_tokens=cr, cache_write_tokens=cw,
        reported_cost=None, synthetic=syn,
    )


def rows(s):
    return {g.key: (g.spend, g.records) for g in s.groups}


def test_by_agent():
    s = report.summarize([rec(agent="a"), rec(agent="a"), rec(agent="b", inp=500_000)],
                         "agent", prices=PRICES)
    assert rows(s) == {"a": (Decimal("2"), 2), "b": (Decimal("0.5"), 1)}
    assert [g.key for g in s.groups] == ["a", "b"]
    assert s.total == Decimal("2.5")


def test_by_project_and_task():
    recs = [rec(project="x", task="t1"), rec(project="y", task="t2"),
            rec(project="y", task="t2")]
    assert rows(report.summarize(recs, "project", prices=PRICES)) == {
        "x": (Decimal("1"), 1), "y": (Decimal("2"), 2)}
    assert rows(report.summarize(recs, "task", prices=PRICES)) == {
        "t1": (Decimal("1"), 1), "t2": (Decimal("2"), 2)}


def test_by_model_lists_unpriced_first_with_no_spend():
    recs = [rec(), rec(model="m-new"), rec(model="m-new")]
    s = report.summarize(recs, "model", prices=PRICES)
    assert [g.key for g in s.groups] == ["m-new", "m-priced"]
    assert s.groups[0].spend is None and s.groups[0].records == 2
    assert s.unpriced == {"m-new": 2}


def test_by_day_sorted_by_date():
    recs = [rec(ts="2026-12-03T00:00:00Z"), rec(ts="2026-12-01T05:00:00Z")]
    s = report.summarize(recs, "day", prices=PRICES)
    assert [g.key for g in s.groups] == ["2026-12-01", "2026-12-03"]


def test_since_and_until_are_inclusive():
    recs = [rec(ts="2026-12-01T00:00:00Z"), rec(ts="2026-12-02T23:59:59Z"),
            rec(ts="2026-12-03T00:00:00Z"), rec(ts="2026-11-30T23:59:59Z")]
    s = report.summarize(recs, "day", since=date(2026, 12, 1),
                         until=date(2026, 12, 2), prices=PRICES)
    assert [g.key for g in s.groups] == ["2026-12-01", "2026-12-02"]
    assert s.records == 2 and s.ledger_records == 4


def test_month_boundary_utc():
    recs = [rec(ts="2026-11-30T23:59:59Z"), rec(ts="2026-12-01T00:00:00Z"),
            rec(ts="2026-12-01T01:00:00+02:00")]  # 2026-11-30 23:00 UTC
    s = report.summarize(recs, "day", prices=PRICES)
    assert rows(s) == {"2026-11-30": (Decimal("2"), 2), "2026-12-01": (Decimal("1"), 1)}
    only_dec = report.summarize(recs, "day", since=date(2026, 12, 1), prices=PRICES)
    assert only_dec.records == 1


def test_unpriced_listed_with_na_and_total_incomplete():
    s = report.summarize([rec(), rec(model="m-new")], "model", prices=PRICES)
    lines = report.render(s, ledger_name="records.jsonl", prices_name="prices.yaml")
    text = "\n".join(lines)
    assert "Total spend:    1.00 USD (incomplete: 1 model has no price)" in text
    assert "unpriced_models: 1" in text
    assert "(m-new, 1 record; its cost is not in the total)" in text
    row = next(l for l in lines if l.strip().startswith("m-new") and "n/a" in l)
    assert row.split()[-1] == "1"


def test_two_unpriced_models_use_plural_and_each_is_listed():
    s = report.summarize([rec(), rec(model="m-a"), rec(model="m-b")], "agent", prices=PRICES)
    text = "\n".join(report.render(s, ledger_name="r", prices_name="prices.yaml"))
    assert "(incomplete: 2 models have no price)" in text
    assert "    m-a, 1 record" in text and "    m-b, 1 record" in text


def test_all_unpriced_total_line():
    s = report.summarize([rec(), rec(model="m-new")], "agent", prices=EMPTY)
    assert s.total is None
    text = " ".join("\n".join(
        report.render(s, ledger_name="r", prices_name="prices.yaml")).split())
    assert ("Total spend: n/a (incomplete: no model has a price. "
            "Add rows to prices.yaml.)") in text
    assert "0.00" not in text
    assert "m-priced, 1 record" in text and "m-new, 1 record" in text


def test_mean_cost_per_task():
    recs = [rec(task="t1"), rec(task="t1"), rec(task="t2", inp=1_000_000, out=500_000)]
    s = report.summarize(recs, "agent", prices=PRICES)
    # t1 costs 2, t2 costs 1 + 1 = 2
    assert s.cost_per_task == Decimal("2") and s.tasks_total == 2
    text = "\n".join(report.render(s, ledger_name="r", prices_name="prices.yaml"))
    assert "Cost per task:  2.00 USD (mean over 2 tasks)" in text


def test_mean_cost_per_task_leaves_out_tasks_with_an_unpriced_call():
    recs = [rec(task="t1"), rec(task="t2"), rec(task="t2", model="m-new")]
    s = report.summarize(recs, "agent", prices=PRICES)
    assert s.cost_per_task == Decimal("1")
    assert (s.tasks_priced, s.tasks_total) == (1, 2)


def test_limit_adds_other_so_rows_sum_to_total():
    recs = [rec(agent=f"a{i}", inp=(i + 1) * 100_000) for i in range(5)]
    s = report.summarize(recs, "agent", prices=PRICES)
    lines = report.render(s, ledger_name="r", prices_name="prices.yaml", limit=2)
    table = [l.split() for l in lines if l.startswith("  ") and l.split()[0] in
             {"a0", "a1", "a2", "a3", "a4", "Other", "Total"}]
    assert [t[0] for t in table] == ["a4", "a3", "Other", "Total"]
    other = next(t for t in table if t[0] == "Other")
    assert other[1] == "(3)"
    amounts = [Decimal(t[-3] if t[0] != "Other" else t[2]) for t in table]
    assert amounts[0] + amounts[1] + amounts[2] == amounts[3] == Decimal("1.50")


def test_by_task_notes_records_without_task_id():
    recs = [rec(task="t1"), rec(task=""), rec(task="")]
    s = report.summarize(recs, "task", prices=PRICES)
    assert s.no_task_records == 2 and list(rows(s)) == ["t1"]
    text = "\n".join(report.render(s, ledger_name="r", prices_name="prices.yaml"))
    assert "2 records have no task id and are not listed." in text


def test_by_day_notes_days_with_no_records():
    s = report.summarize([rec(ts="2026-12-01T00:00:00Z"), rec(ts="2026-12-03T00:00:00Z")],
                         "day", prices=PRICES)
    text = "\n".join(report.render(s, ledger_name="r", prices_name="prices.yaml"))
    assert "Days with no records are not listed." in text
    full = report.summarize([rec(ts="2026-12-01T00:00:00Z"), rec(ts="2026-12-02T00:00:00Z")],
                            "day", prices=PRICES)
    assert "Days with no records" not in "\n".join(
        report.render(full, ledger_name="r", prices_name="prices.yaml"))


def test_cache_hit_rate_and_no_cache_data():
    s = report.summarize([rec(inp=600_000, cr=300_000, cw=100_000)], "agent", prices=PRICES)
    assert s.cache_hit_rate == Decimal("0.3")
    assert report.summarize([rec()], "agent", prices=PRICES).cache_hit_rate is None
    text = "\n".join(report.render(report.summarize([rec()], "agent", prices=PRICES),
                                   ledger_name="r", prices_name="prices.yaml"))
    assert "Cache hit rate: No cache data" in text


def test_a_cache_read_of_zero_is_data_not_missing():
    s = report.summarize([rec(cr=0, cw=0)], "agent", prices=PRICES)
    assert s.cache_hit_rate == Decimal("0")


def test_missing_call_id_counted():
    s = report.summarize([rec(call_id=None), rec(call_id="x")], "agent", prices=PRICES)
    assert s.missing_call_id == 1 and s.records == 2


def test_empty_ledger_and_empty_period():
    s = report.summarize([], "agent", prices=PRICES)
    text = "\n".join(report.render(s, ledger_name="records.jsonl", prices_name="prices.yaml"))
    assert "No records in records.jsonl. Totals are unknown, not zero." in text
    s = report.summarize([rec(ts="2026-12-20T00:00:00Z"), rec(ts="2026-11-20T00:00:00Z")],
                         "agent", since=date(2026, 12, 1), until=date(2026, 12, 5),
                         prices=PRICES)
    text = "\n".join(report.render(s, ledger_name="r", prices_name="prices.yaml"))
    assert "No records from 2026-12-01 to 2026-12-05." in text
    assert "The ledger holds 2 records from 2026-11-20 to 2026-12-20." in text


def test_bad_by_is_rejected():
    with pytest.raises(ValueError):
        report.summarize([], "colour")


def test_synthetic_footer_only_when_all_records_are_synthetic():
    def footer(recs):
        s = report.summarize(recs, "agent", prices=PRICES)
        return "\n".join(report.render(s, ledger_name="r", prices_name="prices.yaml"))
    assert report.SYNTHETIC_NOTE in footer([rec(syn=True)])
    assert report.SYNTHETIC_NOTE not in footer([rec(syn=True), rec()])


def test_unsplit_cache_writes_line_shows_a_count_and_is_absent_at_zero():
    prices = PriceTable.from_dict({"models": [{
        "model": "m-priced", "maker": "demo",
        "effective_from": "2026-01-01T00:00:00Z",
        "input_per_m": "1.00", "output_per_m": "2.00",
        "cache_read_per_m": "0.10", "cache_write_per_m": "1.25",
        "cache_write_1h_per_m": "2.00",
        "source_url": "synthetic", "checked": "2026-12-01",
    }]})

    def lines(recs):
        s = report.summarize(recs, "agent", prices=prices)
        return s, report.render(s, ledger_name="r", prices_name="prices.yaml")

    s, out = lines([rec(cw=10), rec(cw=10), rec(cw=0), rec(), rec(model="m-new", cw=10)])
    assert s.cache_writes_unsplit == 2
    at = out.index("  cache_writes_unsplit: 2")
    before = " ".join(" ".join(out[:at]).split())
    assert before.endswith("(m-new, 1 record; its cost is not in the total)")
    assert out[at + 1] == "    (priced at the 5-minute rate, so the total may be low)"
    s, out = lines([rec(cw=0), rec()])
    assert s.cache_writes_unsplit == 0
    assert "cache_writes_unsplit" not in "\n".join(out)


def test_one_priced_task_and_one_unpriced_record_use_the_singular():
    recs = [rec(task="t1"), rec(task="t2", model="m-new")]
    s = report.summarize(recs, "agent", prices=PRICES)
    text = "\n".join(report.render(s, ledger_name="r", prices_name="prices.yaml"))
    assert "(mean over 1 fully priced task)" in text
    two = report.summarize(recs + [rec(model="m-new")], "agent", prices=PRICES)
    text = "\n".join(report.render(two, ledger_name="r", prices_name="prices.yaml"))
    assert "(m-new, 2 records; their cost is not in the total)" in text


@pytest.fixture(scope="module")
def demo_data(tmp_path_factory):
    out = tmp_path_factory.mktemp("tables") / "agentspend-demo"
    assert cli.main(["demo", "--out", str(out)]) == 0
    return list(read_records(out / "records.jsonl")), load_prices(out / "prices.yaml")


def figure(cell):
    cell = cell.rstrip("%")
    return Decimal(0) if cell.startswith("<") else Decimal(cell.replace(",", ""))


@pytest.mark.parametrize("limit", [None, 1, 2, 5])
@pytest.mark.parametrize("by", report.BY_KEYS)
def test_printed_rows_add_up_to_the_total_and_to_100(demo_data, by, limit):
    records, prices = demo_data
    s = report.summarize(records, by, prices=prices)
    lines = report.render(s, ledger_name="r", prices_name="prices.yaml", limit=limit)
    first = lines.index(f"Spend by {by} (USD)") + 2
    last = next(i for i in range(first, len(lines))
                if lines[i].split()[:1] == ["Total"])
    rows = [l.split()[-3:-1] for l in lines[first:last]]
    total, share = lines[last].split()[1:3]
    priced = [r for r in rows if r[0] != "n/a"]
    assert sum(figure(a) for a, _ in priced) == figure(total)
    assert sum(figure(p) for _, p in priced) == Decimal("100.0") == figure(share)
    assert len({len(a.split(".")[1]) for a, _ in priced if a[0] != "<"}) == 1
    assert f"{total} USD" in next(l for l in lines if l.startswith("Total spend:"))


@pytest.mark.parametrize("key, value", [
    ("rejected", "many"), ("rejected", None), ("rejected", []),
    ("duplicates_dropped", True), ("duplicates_dropped", 1.5),
    ("lines_read", -3), ("unpriced", "m"), ("unpriced", [{"model": "m"}]),
])
def test_a_summary_that_cannot_be_used_is_said(tmp_path, capsys, key, value):
    records = tmp_path / "records.jsonl"
    records.write_text(rec(model="claude-x").to_json_line() + "\n")
    summary = {"out_path": str(records), "rejected": 0, "duplicates_dropped": 0,
               key: value}
    (tmp_path / "records.ingest-summary.json").write_text(json.dumps(summary))
    prices = tmp_path / "prices.yaml"
    prices.write_text(
        'models:\n  - {model: claude-x, maker: demo, effective_from: "2026-01-01",\n'
        '     input_per_m: "1", output_per_m: "1", cache_read_per_m: "1",\n'
        '     cache_write_per_m: "1", source_url: x, checked: "2026-12-01"}\n')
    budgets = tmp_path / "budgets.yaml"
    budgets.write_text(
        'currency: USD\nbudgets:\n  - {agent: a1, monthly_cap: "50"}\n')

    assert cli.main(["report", str(records), "--prices", str(prices)]) == 0
    out = capsys.readouterr()
    assert out.err == ""
    assert ("Ingest summary cannot be read: rejected lines and dropped duplicates "
            "are unknown.") in " ".join(out.out.split())
    assert "Total spend:    1.00 USD\n" in out.out

    assert cli.main(["budget", "check", str(records), "--agent", "a1", "--month",
                     "2026-12", "--budgets", str(budgets),
                     "--prices", str(prices)]) == 0
    assert capsys.readouterr().err == (
        "agentspend: warning: the ingest summary cannot be read: rejected lines "
        "and dropped duplicates are unknown\n")


@pytest.mark.parametrize("flags,sentence", [
    (("--since", "2026-02-20"), "No records from 2026-02-20 on."),
    (("--until", "2026-01-20"), "No records up to 2026-01-20."),
    (("--since", "2026-02-20", "--until", "2026-02-21"),
     "No records from 2026-02-20 to 2026-02-21."),
])
def test_report_of_an_open_period_with_no_records(tmp_path, capsys, flags, sentence):
    path = tmp_path / "records.jsonl"
    record = Record(
        call_id="c-1", ts=datetime(2026, 2, 1, tzinfo=timezone.utc), agent="a",
        project="p", task_id="t", session_id=None, maker="demo", model="m",
        input_tokens=1, output_tokens=1, cache_read_tokens=None,
        cache_write_tokens=None, reported_cost=None,
    )
    path.write_text(record.to_json_line() + "\n")
    assert cli.main(["report", str(path), *flags]) == 0
    assert capsys.readouterr().out.splitlines()[0] == sentence

from collections import Counter
from datetime import date, timedelta

import yaml

from agentspend import budget, report
from agentspend.ingest import ingest, read_records
from agentspend.price import load_prices
from agentspend.synth import DEMO_BUDGETS, DEMO_PRICES, generate


def test_synthetic_marker():
    recs = generate()
    assert len(recs) == 4000
    assert all(r.synthetic is True for r in recs)
    assert all(r.to_dict()["synthetic"] is True for r in recs)


def test_names():
    recs = generate()
    assert {r.agent for r in recs} == {"planner", "reviewer", "triage", "summariser"}
    assert {r.project for r in recs} == {"docs-site", "data-pipeline", "support-desk"}
    assert {r.model for r in recs} == {"demo-large", "demo-small", "demo-x"}
    assert {r.maker for r in recs} == {"demo"}
    tasks = {r.task_id for r in recs}
    assert "task-0001" in tasks and all(t.startswith("task-") for t in tasks)


def test_data_check_cases_are_present():
    recs = generate()
    ids = [r.call_id for r in recs if r.call_id is not None]
    assert sum(r.call_id is None for r in recs) == 2
    assert len(ids) - len(set(ids)) == 1
    assert sum(r.model == "demo-x" for r in recs) > 0


def test_spread_over_sixty_utc_days():
    recs = generate()
    days = {r.ts.date() for r in recs}
    assert len(days) == 59  # one Sunday has no records
    assert (min(days), max(days)) == (date(2026, 10, 1), date(2026, 11, 29))
    assert max(r.ts for r in recs) - min(r.ts for r in recs) < timedelta(days=60)
    assert all(r.ts.utcoffset() == timedelta(0) for r in recs)


def test_deterministic_for_a_seed():
    assert generate(300, seed=3) == generate(300, seed=3)
    assert generate(300, seed=3) != generate(300, seed=4)


def test_cache_fields_are_not_zero_filled():
    recs = generate()
    assert any(r.cache_read_tokens is None for r in recs)
    assert any(r.cache_read_tokens for r in recs)


def test_demo_prices_shape():
    assert DEMO_PRICES["currency"] == "USD"
    rows = DEMO_PRICES["models"]
    large = [r for r in rows if r["model"] == "demo-large"]
    assert len({r["effective_from"] for r in large}) == 2
    assert any(r["model"] == "demo-small" for r in rows)
    assert all(r["source_url"] == "synthetic" for r in rows)
    assert not any(r["model"] == "demo-x" for r in rows)


def test_demo_data_ingests_with_every_check_line(tmp_path):
    src = tmp_path / "demo.jsonl"
    src.write_text("".join(r.to_json_line() + "\n" for r in generate(500)))
    result = ingest(src, "jsonl", tmp_path / "records.jsonl")
    assert (result.rejected, result.duplicates_dropped, result.missing_call_id) == (0, 1, 2)


def test_who_calls_the_model_with_no_price():
    for seed in range(20):
        for n in (10, 4001):
            agents = {r.agent for r in generate(n, seed=seed) if r.model == "demo-x"}
            assert agents and agents <= {"reviewer", "summariser"}


def test_one_quiet_sunday_and_one_busy_thursday():
    days = Counter(r.ts.date() for r in generate(4001))
    quiet, busy = date(2026, 11, 8), date(2026, 11, 12)
    assert quiet.strftime("%A") == "Sunday" and busy.strftime("%A") == "Thursday"
    assert days[quiet] == 0
    others = [n for day, n in days.items() if day != busy]
    usual = sum(others) / len(others)
    assert 2.5 < days[busy] / usual < 3.5
    assert 0.6 * usual < min(others) and max(others) < 1.5 * usual


def test_demo_caps_show_the_four_states(tmp_path):
    src = tmp_path / "demo.jsonl"
    src.write_text("".join(r.to_json_line() + "\n" for r in generate(4001)))
    ingest(src, "jsonl", tmp_path / "records.jsonl")
    (tmp_path / "prices.yaml").write_text(yaml.safe_dump(DEMO_PRICES))
    (tmp_path / "budgets.yaml").write_text(yaml.safe_dump(DEMO_BUDGETS))
    caps = budget.load_budgets(tmp_path / "budgets.yaml")
    assert caps.currency == "USD" and len(caps.caps) == 4
    collected = report.collect(
        read_records(tmp_path / "records.jsonl"),
        load_prices(tmp_path / "prices.yaml"), budgets=caps,
    )
    assert collected.last_month == "2026-11"
    got = {
        a.name: (a.allowed, a.near_cap, budget.shown_figures(a)[2])
        for a in collected.caps("2026-11")
    }
    assert got["reviewer"][:2] == (False, False) and got["reviewer"][2] >= 100
    assert got["docs-site"][:2] == (None, False) and 40 <= got["docs-site"][2] <= 70
    assert got["planner"][:2] == (True, True) and 82 <= got["planner"][2] <= 95
    assert got["triage"][:2] == (True, False) and 30 <= got["triage"][2] <= 60

from datetime import timedelta

from agentspend.ingest import ingest
from agentspend.synth import DEMO_PRICES, generate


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
    assert len(days) == 60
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

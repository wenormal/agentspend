import json
from datetime import datetime, timezone
from pathlib import Path

from agentspend.adapters import OPENAI_MAKER, parse_jsonl, parse_openai
from agentspend.ingest import ingest, read_records

FIXTURES = Path(__file__).parent / "fixtures"


def body(name):
    return json.loads((FIXTURES / name).read_text())


def test_generic_maps_to_common_record():
    first = json.loads((FIXTURES / "generic.jsonl").read_text().splitlines()[0])
    rec = parse_jsonl(first)
    assert rec.call_id == "c-001"
    assert rec.ts == datetime(2026, 3, 4, 9, 15, tzinfo=timezone.utc)
    assert (rec.agent, rec.project, rec.task_id) == ("planner", "docs-site", "task-0001")
    assert (rec.input_tokens, rec.output_tokens) == (1200, 300)
    assert (rec.cache_read_tokens, rec.cache_write_tokens) == (500, 0)
    assert str(rec.reported_cost) == "0.0123"
    assert rec.synthetic is True


def test_openai_compatible_maps_to_common_record():
    data = body("openai_no_detail.json")
    rec = parse_openai(data)
    assert rec.call_id == data["id"]
    assert rec.maker == OPENAI_MAKER
    assert rec.model == data["model"]
    assert rec.ts == datetime.fromtimestamp(data["created"], timezone.utc)
    assert rec.output_tokens == data["usage"]["completion_tokens"] == 120
    assert rec.cache_write_tokens is None
    assert rec.reported_cost is None
    assert rec.synthetic is False


def test_openai_cached_tokens_are_subtracted():
    rec = parse_openai(body("openai_cached.json"))
    assert rec.input_tokens == 1200 - 1000
    assert rec.cache_read_tokens == 1000


def test_openai_absent_detail_gives_none_not_zero():
    rec = parse_openai(body("openai_no_detail.json"))
    assert rec.input_tokens == 800
    assert rec.cache_read_tokens is None


def test_openai_reported_zero_stays_zero():
    rec = parse_openai(body("openai_zero_cached.json"))
    assert rec.input_tokens == 450
    assert rec.cache_read_tokens == 0


def test_openai_detail_without_cached_tokens_is_none():
    data = body("openai_cached.json")
    del data["usage"]["prompt_tokens_details"]["cached_tokens"]
    assert parse_openai(data).cache_read_tokens is None


def test_openai_metadata_and_context_name_the_task():
    data = body("openai_cached.json")
    assert parse_openai(data).agent == "unknown"
    ctx = {"agent": "planner", "project": "docs-site", "task_id": "task-0001"}
    rec = parse_openai(data, ctx)
    assert (rec.agent, rec.project, rec.task_id) == ("planner", "docs-site", "task-0001")
    data["metadata"] = {"agent": "reviewer"}
    assert parse_openai(data, ctx).agent == "reviewer"


def test_openai_folder_ingest(tmp_path):
    folder = tmp_path / "in"
    folder.mkdir()
    for name in ("openai_cached.json", "openai_no_detail.json", "openai_zero_cached.json"):
        (folder / name).write_text((FIXTURES / name).read_text())
    out = tmp_path / "records.jsonl"
    result = ingest(folder, "openai", out)
    assert result.records_written == 3 and result.rejected == 0
    recs = list(read_records(out))
    assert sorted(r.cache_read_tokens is None for r in recs) == [False, False, True]


def test_openai_missing_usage_is_rejected(tmp_path):
    data = body("openai_cached.json")
    del data["usage"]
    src = tmp_path / "in.jsonl"
    src.write_text(json.dumps(data) + "\n")
    out = tmp_path / "records.jsonl"
    result = ingest(src, "openai", out)
    assert result.rejected == 1
    line = json.loads((tmp_path / "records.rejects.jsonl").read_text())
    assert line["reason"] == "missing field: usage"

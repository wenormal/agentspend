import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from agentspend import cli
from agentspend.adapters import (
    OPENAI_MAKER, BadRecord, parse_claude, parse_jsonl, parse_openai,
)
from agentspend.ingest import IngestError, ingest, read_records, summary_path
from agentspend.price import default_prices_path, load_prices
from agentspend.types import PriceError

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
    with pytest.raises(IngestError, match="1 line read, 1 rejected"):
        ingest(src, "openai", out)
    line = json.loads((tmp_path / "records.rejects.jsonl").read_text())
    assert line["reason"] == "missing field: usage"


def message(**usage):
    """The full fixture body, with these usage fields changed."""
    data = body("claude_message.json")
    data["usage"].update(usage)
    return data


def reason(data):
    with pytest.raises(BadRecord) as exc:
        parse_claude(data)
    return str(exc.value)


def test_claude_maps_to_common_record():
    rec = parse_claude(body("claude_message.json"))
    assert rec.call_id == "msg_example_01"
    assert rec.ts == datetime(2026, 12, 21, 9, 15, tzinfo=timezone.utc)
    assert (rec.maker, rec.model) == ("claude", "claude-sonnet-5-6")
    # input_tokens is already uncached only, so nothing is subtracted.
    assert (rec.input_tokens, rec.output_tokens) == (12, 640)
    assert (rec.cache_read_tokens, rec.cache_write_tokens) == (40000, 3000)
    assert rec.cache_write_1h_tokens == 2000
    assert rec.reported_cost is None


def test_claude_missing_or_null_cache_fields_stay_none():
    for name in ("claude_no_cache.json", "claude_no_split.json"):
        rec = parse_claude(body(name))
        assert rec.cache_read_tokens is None
        assert rec.cache_write_1h_tokens is None
    assert parse_claude(body("claude_no_cache.json")).cache_write_tokens is None


def test_claude_missing_cache_creation_leaves_the_split_none():
    rec = parse_claude(body("claude_no_split.json"))
    assert rec.cache_write_tokens == 4000
    assert rec.cache_write_1h_tokens is None


@pytest.mark.parametrize("change", [
    {"cache_creation_input_tokens": 3001},
    {"cache_creation_input_tokens": 1500,
     "cache_creation": {"ephemeral_1h_input_tokens": 2000}},
    {"cache_creation_input_tokens": None},
])
def test_claude_split_that_does_not_add_up_is_rejected(change):
    assert reason(message(**change)) == "bad value: usage.cache_creation does not add up"


def test_claude_other_type_is_rejected():
    data = body("claude_message.json")
    data["type"] = "error"
    assert reason(data) == "not a message response"
    del data["type"]
    assert parse_claude(data).call_id == "msg_example_01"


@pytest.mark.parametrize("field", ["ts", "model", "usage"])
def test_claude_missing_field_is_rejected(field):
    data = body("claude_message.json")
    del data[field]
    assert reason(data) == f"missing field: {field}"


@pytest.mark.parametrize("field", ["input_tokens", "output_tokens"])
def test_claude_missing_token_count_is_rejected(field):
    assert reason(message(**{field: None})) == f"missing field: usage.{field}"


@pytest.mark.parametrize("field", [
    "input_tokens", "output_tokens",
    "cache_read_input_tokens", "cache_creation_input_tokens",
])
def test_claude_negative_count_is_rejected(field):
    assert reason(message(**{field: -1})) == "negative token count"


@pytest.mark.parametrize("change, what", [
    ({"service_tier": "batch"}, "batch"),
    ({"speed": "fast"}, "fast"),
    ({"inference_geo": "us"}, "us"),
    ({"speed": "fast", "inference_geo": "us"}, "fast, us"),
])
def test_claude_call_not_at_list_price_is_unpriced(change, what):
    rec = parse_claude(message(**change))
    assert rec.model == f"claude-sonnet-5-6 ({what})"
    with pytest.raises(PriceError):
        load_prices(default_prices_path()).cost(rec)


def test_claude_metadata_context_and_unknown_name_the_task():
    data = body("claude_message.json")
    data["metadata"]["session_id"] = "session-01"
    rec = parse_claude(data)
    assert (rec.agent, rec.project, rec.task_id) == ("planner", "docs-site", "task-0001")
    assert rec.session_id == "session-01"
    bare = body("claude_no_cache.json")
    assert parse_claude(bare).agent == "unknown"
    assert parse_claude(bare, {"agent": "triage"}).agent == "triage"


def test_claude_ingest_and_cost(tmp_path, capsys):
    names = ("message", "no_split", "no_cache", "batch", "message")
    src = tmp_path / "responses.jsonl"
    src.write_text("".join(
        json.dumps(body(f"claude_{n}.json")) + "\n" for n in names))
    out = tmp_path / "records.jsonl"
    assert cli.main(["ingest", str(src), "--format", "claude", "-o", str(out)]) == 0
    assert "unpriced_models: 1 (claude-opus-5-6 (batch), 1 record)" in capsys.readouterr().out
    summary = json.loads(summary_path(tmp_path / "records.jsonl").read_text())
    # The last line repeats the first id: the first is kept, one is counted.
    assert (summary["records_written"], summary["rejected"]) == (4, 0)
    assert summary["duplicates_dropped"] == 1

    table = load_prices(default_prices_path())
    full, no_split, no_cache, batch = read_records(out)
    # Per million: in 2, out 10, read 0.10, write 2.50, one-hour write 4.
    # 12*2 + 640*10 + 40000*0.10 + 1000*2.50 + 2000*4 = 20924
    assert table.cost(full) == Decimal("0.020924")
    # Per million: in 0.10, out 0.50, write 0.125; all writes at one price.
    # 1000*0.10 + 100*0.50 + 4000*0.125 = 650
    assert table.cost(no_split) == Decimal("0.00065")
    # Per million: in 4, out 20. 100*4 + 200*20 = 4400
    assert table.cost(no_cache) == Decimal("0.0044")
    with pytest.raises(PriceError):
        table.cost(batch)


def claude_line(**over):
    return {"ts": "2026-12-21T09:15:00Z", "model": "m1",
            "usage": {"input_tokens": 1, "output_tokens": 1}, **over}


@pytest.mark.parametrize("key", ["agent", "project"])
@pytest.mark.parametrize("value", [7, ["a"], {"name": "a"}, False])
def test_spender_name_that_is_not_text_is_rejected(key, value):
    with pytest.raises(BadRecord, match=f"metadata.{key} must be text"):
        parse_claude(claude_line(metadata={key: value}))


@pytest.mark.parametrize("key", ["service_tier", "speed", "inference_geo"])
def test_empty_price_note_is_rejected(key):
    usage = {"input_tokens": 1, "output_tokens": 1, key: ""}
    with pytest.raises(BadRecord, match=f"usage.{key} is empty"):
        parse_claude(claude_line(usage=usage))


def test_generic_example_in_the_setup_page_prices_itself():
    page = (Path(__file__).parent.parent / "docs" / "setup-formats.md").read_text()
    line = next(x for x in page.splitlines() if x.startswith('{"call_id"'))
    rec = parse_jsonl(json.loads(line))
    assert load_prices(default_prices_path()).cost(rec)


@pytest.mark.parametrize("value", [7, "planner", ["a"], False])
def test_metadata_that_is_not_an_object_is_rejected(value):
    with pytest.raises(BadRecord, match="metadata must be an object"):
        parse_claude(claude_line(metadata=value))


@pytest.mark.parametrize("key", ["task_id", "session_id"])
def test_an_id_that_is_not_text_is_rejected(key):
    with pytest.raises(BadRecord, match=f"metadata.{key} must be text"):
        parse_claude(claude_line(metadata={key: 7}))


def jsonl_line(**kw):
    line = {"ts": "2026-12-01T00:00:00Z", "agent": "a", "project": "p",
            "task_id": "t", "maker": "demo", "model": "m",
            "input_tokens": 1, "output_tokens": 1}
    return {**line, **kw}


@pytest.mark.parametrize("key, value, limit", [
    ("input_tokens", 10**15 + 1, "1,000,000,000,000,000"),
    ("cache_read_tokens", "9" * 40, "1,000,000,000,000,000"),
    ("reported_cost", "1000000000000", "12 digits before the point"),
    ("reported_cost", "1e999999", "12 digits before the point"),
])
def test_a_usage_line_over_a_limit_is_rejected(key, value, limit):
    with pytest.raises(BadRecord) as exc:
        parse_jsonl(jsonl_line(**{key: value}))
    assert str(exc.value) == f"bad value: {key} is over the limit of {limit}"


def test_the_largest_count_and_long_decimals_are_kept():
    rec = parse_jsonl(jsonl_line(input_tokens=10**15,
                                 reported_cost="0." + "1" * 40))
    assert rec.input_tokens == 10**15
    assert str(rec.reported_cost) == "0." + "1" * 40


def test_counts_of_other_formats_have_the_limit():
    openai = {"model": "m", "created": 0, "usage": {
        "prompt_tokens": 10**16, "completion_tokens": 1}}
    with pytest.raises(BadRecord, match="usage.prompt_tokens is over the limit"):
        parse_openai(openai)
    claude = {"ts": "2026-12-01T00:00:00Z", "model": "m", "usage": {
        "input_tokens": 1, "output_tokens": 10**16}}
    with pytest.raises(BadRecord, match="usage.output_tokens is over the limit"):
        parse_claude(claude)


@pytest.mark.parametrize("usage, model", [
    ({"inference_geo": "US"}, "m (us)"),
    ({"inference_geo": " us "}, "m (us)"),
    ({"service_tier": "Standard", "speed": " STANDARD "}, "m"),
    ({"service_tier": "Batch "}, "m (batch)"),
])
def test_case_and_end_blanks_do_not_change_a_price(usage, model):
    line = {"ts": "2026-12-01T00:00:00Z", "model": "m",
            "usage": {"input_tokens": 1, "output_tokens": 1, **usage}}
    assert parse_claude(line).model == model

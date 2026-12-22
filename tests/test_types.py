import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from agentspend.types import Record


def make(**over):
    base = dict(
        call_id="c-1",
        ts=datetime(2026, 3, 4, 9, 15, 0, tzinfo=timezone.utc),
        agent="coder",
        project="demo",
        task_id="t-1",
        session_id="s-1",
        maker="acme",
        model="acme-1",
        input_tokens=1200,
        output_tokens=300,
        cache_read_tokens=500,
        cache_write_tokens=0,
        reported_cost=Decimal("0.01230"),
        synthetic=True,
    )
    base.update(over)
    return Record(**base)


def test_round_trip_through_json_line():
    rec = make()
    line = rec.to_json_line()
    assert "\n" not in line
    assert Record.from_dict(json.loads(line)) == rec
    assert Record.from_json_line(line) == rec


def test_none_cache_fields_stay_none():
    rec = make(cache_read_tokens=None, cache_write_tokens=None, reported_cost=None)
    data = json.loads(rec.to_json_line())
    assert data["cache_read_tokens"] is None
    assert data["cache_write_tokens"] is None
    back = Record.from_dict(data)
    assert back.cache_read_tokens is None
    assert back.cache_write_tokens is None
    assert back.reported_cost is None


def test_absent_cache_keys_are_none_not_zero():
    data = json.loads(make().to_json_line())
    del data["cache_read_tokens"]
    del data["cache_write_tokens"]
    back = Record.from_dict(data)
    assert back.cache_read_tokens is None
    assert back.cache_write_tokens is None


def test_zero_cache_stays_zero():
    back = Record.from_json_line(make(cache_read_tokens=0).to_json_line())
    assert back.cache_read_tokens == 0


def test_ts_written_with_z_and_keeps_utc():
    rec = make()
    assert json.loads(rec.to_json_line())["ts"] == "2026-03-04T09:15:00Z"
    back = Record.from_json_line(rec.to_json_line())
    assert back.ts.utcoffset() == timedelta(0)


def test_offset_ts_is_converted_to_utc():
    data = json.loads(make().to_json_line())
    data["ts"] = "2026-03-04T11:15:00+02:00"
    back = Record.from_dict(data)
    assert back.ts == datetime(2026, 3, 4, 9, 15, tzinfo=timezone.utc)
    assert json.loads(back.to_json_line())["ts"] == "2026-03-04T09:15:00Z"


def test_naive_ts_is_rejected():
    data = json.loads(make().to_json_line())
    data["ts"] = "2026-03-04T09:15:00"
    with pytest.raises(ValueError):
        Record.from_dict(data)


def test_reported_cost_is_exact_decimal():
    back = Record.from_json_line(make(reported_cost=Decimal("0.1")).to_json_line())
    assert back.reported_cost == Decimal("0.1")
    assert isinstance(back.reported_cost, Decimal)


def test_missing_required_field_is_rejected():
    data = json.loads(make().to_json_line())
    del data["model"]
    with pytest.raises(ValueError):
        Record.from_dict(data)


def test_one_hour_count_round_trips_after_cache_write():
    rec = make(cache_write_tokens=900, cache_write_1h_tokens=400)
    keys = list(rec.to_dict())
    assert keys[keys.index("cache_write_tokens") + 1] == "cache_write_1h_tokens"
    back = Record.from_json_line(rec.to_json_line())
    assert back == rec and back.cache_write_1h_tokens == 400
    for edge in (0, 900):
        rec = make(cache_write_tokens=900, cache_write_1h_tokens=edge)
        assert Record.from_json_line(rec.to_json_line()).cache_write_1h_tokens == edge


def test_one_hour_count_stays_null():
    data = json.loads(make(cache_write_tokens=900).to_json_line())
    assert data["cache_write_1h_tokens"] is None
    assert Record.from_dict(data).cache_write_1h_tokens is None
    del data["cache_write_1h_tokens"]
    assert Record.from_dict(data).cache_write_1h_tokens is None


@pytest.mark.parametrize("write, part", [
    (900, -1),      # below zero
    (900, 901),     # above cache_write_tokens
    (None, 0),      # present while cache_write_tokens is null
    (None, 5),
    (900, 1.5),     # not a whole number
    (900, True),
])
def test_bad_one_hour_count_is_refused(write, part):
    data = json.loads(make(cache_write_tokens=write).to_json_line())
    data["cache_write_1h_tokens"] = part
    with pytest.raises(ValueError, match="cache_write_1h_tokens"):
        Record.from_dict(data)


@pytest.mark.parametrize("write, part", [(900, -1), (900, 901), (None, 5)])
def test_bad_split_is_refused_when_built_in_code(write, part):
    with pytest.raises(ValueError):
        make(cache_write_tokens=write, cache_write_1h_tokens=part)


@pytest.mark.parametrize("text", ["1_000", " 5", "+5", "-5", "1.0", "٥", ""])
def test_token_count_as_text_must_be_plain_digits(text):
    data = make().to_dict()
    data["input_tokens"] = text
    with pytest.raises(ValueError, match="input_tokens must be plain digits"):
        Record.from_dict(data)
    data["input_tokens"] = "1000"
    assert Record.from_dict(data).input_tokens == 1000

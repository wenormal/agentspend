from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from agentspend.price import PriceFileError, PriceTable, default_prices_path, load_prices
from agentspend.synth import DEMO_PRICES
from agentspend.types import PriceError, Record

DATA = Path(__file__).parent / "data"
CHANGE = datetime(2026, 11, 1, tzinfo=timezone.utc)


def rec(ts, model="test-model", inp=1_000_000, out=1_000_000, cr=None, cw=None):
    return Record(
        call_id="c1", ts=ts, agent="a", project="p", task_id="t", session_id=None,
        maker="demo", model=model, input_tokens=inp, output_tokens=out,
        cache_read_tokens=cr, cache_write_tokens=cw, reported_cost=None,
    )


def test_rate_change_date():
    table = load_prices(DATA / "prices_change.yaml")
    before = table.cost(rec(CHANGE - timedelta(seconds=1)))
    at = table.cost(rec(CHANGE))
    assert before == Decimal("3.00")
    assert at == Decimal("1.50")


def test_unknown_model_is_error():
    table = load_prices(DATA / "prices_change.yaml")
    with pytest.raises(PriceError) as info:
        table.cost(rec(CHANGE, model="other-model"))
    assert info.value.model == "other-model"


def test_before_first_row_is_error():
    table = load_prices(DATA / "prices_change.yaml")
    with pytest.raises(PriceError):
        table.cost(rec(datetime(2025, 12, 31, tzinfo=timezone.utc)))


def test_currency_default_usd():
    assert load_prices(DATA / "prices_no_currency.yaml").currency == "USD"


def test_bundled_table_prices_nothing():
    table = load_prices(default_prices_path())
    assert table.rows == []
    for model in ("model-x", "demo-large", "other-model"):
        with pytest.raises(PriceError):
            table.cost(rec(CHANGE, model=model))


def test_demo_prices_load():
    table = PriceTable.from_dict(DEMO_PRICES)
    assert table.currency == "USD"
    assert table.cost(rec(CHANGE, model="demo-small")) == Decimal("3.00")
    with pytest.raises(PriceError):
        table.cost(rec(CHANGE, model="demo-x"))


def test_none_cache_costs_nothing_but_zero_is_reported_zero():
    table = load_prices(DATA / "prices_change.yaml")
    ts = CHANGE - timedelta(days=1)
    base = table.cost(rec(ts, inp=0, out=0))
    assert base == 0
    assert table.cost(rec(ts, inp=0, out=0, cr=None, cw=None)) == 0
    assert table.cost(rec(ts, inp=0, out=0, cr=1_000_000, cw=1_000_000)) == Decimal("1.35")


def test_cost_is_decimal():
    table = load_prices(DATA / "prices_change.yaml")
    assert isinstance(table.cost(rec(CHANGE, inp=3, out=7)), Decimal)


def test_checked_is_latest_date():
    assert load_prices(DATA / "prices_change.yaml").checked == date(2026, 12, 5)
    assert load_prices(default_prices_path()).checked is None


def test_bad_file_names_the_file():
    with pytest.raises(PriceFileError) as info:
        load_prices(DATA / "prices_bad.yaml")
    assert "prices_bad.yaml" in str(info.value)


def test_missing_file_names_the_file(tmp_path):
    with pytest.raises(PriceFileError) as info:
        load_prices(tmp_path / "nope.yaml")
    assert "nope.yaml" in str(info.value)


def test_float_rate_is_rejected():
    bad = {"models": [dict(DEMO_PRICES["models"][0], input_per_m=5.0)]}
    with pytest.raises(PriceFileError):
        PriceTable.from_dict(bad)

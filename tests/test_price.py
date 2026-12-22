from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from agentspend.price import PriceFileError, PriceTable, default_prices_path, load_prices
from agentspend.synth import DEMO_PRICES
from agentspend.types import PriceError, Record

DATA = Path(__file__).parent / "data"
CHANGE = datetime(2026, 11, 1, tzinfo=timezone.utc)


def rec(ts, model="test-model", inp=1_000_000, out=1_000_000, cr=None, cw=None,
        cw1=None):
    return Record(
        call_id="c1", ts=ts, agent="a", project="p", task_id="t", session_id=None,
        maker="demo", model=model, input_tokens=inp, output_tokens=out,
        cache_read_tokens=cr, cache_write_tokens=cw, reported_cost=None,
        cache_write_1h_tokens=cw1,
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


def test_model_not_in_the_packaged_file_is_error():
    table = load_prices(default_prices_path())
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
    assert load_prices(default_prices_path()).checked == date(2026, 12, 21)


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


# ---------------------------------------------------------- the packaged file

PACKAGED = load_prices(default_prices_path())


def utc(month, day, *clock):
    return datetime(2026, month, day, *clock, tzinfo=timezone.utc)


# Every packaged row: model, date, prompt_over of the row, record, cost.
# SHORT: input 10,000, output 20,000, cache read 30,000, cache write 40,000 of
# which 10,000 one-hour (so 30,000 five-minute). Prompt 80,000.
# LONG: the same with input 100,000. Prompt 170,000.
SHORT = dict(inp=10_000, out=20_000, cr=30_000, cw=40_000, cw1=10_000)
LONG = dict(SHORT, inp=100_000)
CASES = [
    # 10000*4 + 20000*20 + 30000*0.20 + 30000*5 + 10000*8
    # = 40000 + 400000 + 6000 + 150000 + 80000 = 676000 per million
    ("claude-opus-5-5", utc(9, 22), None, SHORT, "0.676"),
    # 10000*2 + 20000*10 + 30000*0.20 + 30000*2.50 + 10000*4
    # = 20000 + 200000 + 6000 + 75000 + 40000 = 341000
    ("claude-sonnet-5-5", utc(9, 28), None, SHORT, "0.341"),
    # 10000*2 + 20000*10 + 30000*0.10 + 30000*2.50 + 10000*4
    # = 20000 + 200000 + 3000 + 75000 + 40000 = 338000
    ("claude-sonnet-5-5", utc(10, 7), None, SHORT, "0.338"),
    # 10000*0.10 + 20000*0.50 + 30000*0.01 + 30000*0.125 + 10000*0.20
    # = 1000 + 10000 + 300 + 3750 + 2000 = 17050
    ("claude-haiku-5-5", utc(10, 7), None, SHORT, "0.01705"),
    # 100000*0.50 + 20000*2.50 + 30000*0.05 + 30000*0.625 + 10000*1
    # = 50000 + 50000 + 1500 + 18750 + 10000 = 130250
    ("claude-haiku-5-5", utc(10, 7), 100_000, LONG, "0.13025"),
    # 10000*4 + 20000*20 + 30000*0.20 + 30000*5 + 10000*8 = 676000
    ("claude-opus-5-6", utc(12, 21), None, SHORT, "0.676"),
    # 10000*2 + 20000*10 + 30000*0.10 + 30000*2.50 + 10000*4 = 338000
    ("claude-sonnet-5-6", utc(12, 21), None, SHORT, "0.338"),
]


@pytest.mark.parametrize("model, ts, over, tokens, cost", CASES)
def test_each_packaged_row_costs_what_the_hand_sum_says(model, ts, over, tokens, cost):
    record = rec(ts, model=model, **tokens)
    assert PACKAGED.cost(record) == Decimal(cost)
    prompt = tokens["inp"] + tokens["cr"] + tokens["cw"]
    row = PACKAGED.row_for(model, ts, prompt)
    assert (row.effective_from, row.prompt_over) == (ts, over)


def test_the_hand_sums_cover_every_packaged_row():
    in_file = sorted((r.model, r.effective_from, r.prompt_over or 0) for r in PACKAGED.rows)
    assert sorted((m, ts, over or 0) for m, ts, over, _, _ in CASES) == in_file
    assert all(r.maker == "claude" and r.checked == date(2026, 12, 21)
               for r in PACKAGED.rows)


def test_day_before_and_day_of_the_cache_read_change():
    def cost(model, ts):
        return PACKAGED.cost(rec(ts, model=model, inp=0, out=0, cr=1_000_000))

    # 1000000 * 0.20 the day before, 1000000 * 0.10 on the day
    assert cost("claude-sonnet-5-5", utc(10, 6, 23, 59, 59)) == Decimal("0.20")
    assert cost("claude-sonnet-5-5", utc(10, 7)) == Decimal("0.10")
    with pytest.raises(PriceError):  # no row before the model came out
        cost("claude-haiku-5-5", utc(10, 6, 23, 59, 59))


@pytest.mark.parametrize("inp, cost", [
    # prompt 20000 + 50000 + 30000 = 100000, not above: plain row
    # 20000*0.10 + 1000*0.50 + 50000*0.01 + 30000*0.125
    # = 2000 + 500 + 500 + 3750 = 6750
    (20_000, "0.00675"),
    # prompt 100001: the long prompt row prices the whole record
    # 20001*0.50 + 1000*2.50 + 50000*0.05 + 30000*0.625
    # = 10000.5 + 2500 + 2500 + 18750 = 33750.5
    (20_001, "0.0337505"),
])
def test_prompt_length_picks_the_row(inp, cost):
    record = rec(utc(10, 7), model="claude-haiku-5-5", inp=inp, out=1_000,
                 cr=50_000, cw=30_000)
    assert PACKAGED.cost(record) == Decimal(cost)


@pytest.mark.parametrize("part, cost", [
    (1_000_000, "8"),    # all one-hour: 1000000*8
    (0, "5"),            # all five-minute: 1000000*5
    (250_000, "5.75"),   # mixed: 750000*5 + 250000*8 = 5750000
    (None, "5"),         # not said: all at the five-minute price
])
def test_cache_write_split(part, cost):
    record = rec(utc(12, 20), model="claude-opus-5-5", inp=0, out=0,
                 cw=1_000_000, cw1=part)
    assert PACKAGED.cost(record) == Decimal(cost)


def test_unsplit_is_only_cache_writes_of_unknown_kind():
    def unsplit(**kw):
        return PACKAGED.unsplit(rec(utc(12, 20), model="claude-opus-5-5", **kw))

    assert unsplit(cw=1)
    assert not unsplit(cw=1, cw1=0)
    assert not unsplit(cw=0)
    assert not unsplit(cw=None)
    assert not PACKAGED.unsplit(rec(utc(12, 20), model="model-x", cw=1))
    # no one-hour price, or the same price for both: the split changes nothing
    assert not PriceTable.from_dict(DEMO_PRICES).unsplit(
        rec(CHANGE, model="demo-small", cw=1))
    same = PriceTable.from_dict({"models": [example(cache_write_1h_per_m="3.75")]})
    assert not same.unsplit(rec(CHANGE, model="example-model", cw=1))


# ------------------------------------------------------- tiers and file errors


def example(**over):
    row = dict(
        model="example-model", maker="example-maker",
        effective_from="2026-01-01T00:00:00Z", input_per_m="3.00",
        output_per_m="15.00", cache_read_per_m="0.30", cache_write_per_m="3.75",
        source_url="https://example.com/pricing", checked="2026-12-01",
    )
    row.update(over)
    return row


def test_one_hour_tokens_with_no_one_hour_price_are_unpriced():
    table = PriceTable.from_dict({"models": [example()]})
    with pytest.raises(PriceError) as info:
        table.cost(rec(CHANGE, model="example-model", cw=10, cw1=1))
    assert info.value.model == "example-model"
    # no one-hour tokens: priced as usual, 10*3.75
    record = rec(CHANGE, model="example-model", inp=0, out=0, cw=10, cw1=0)
    assert table.cost(record) == Decimal("0.0000375")


def test_the_highest_tier_below_the_prompt_wins_and_a_later_date_replaces_it():
    table = PriceTable.from_dict({"models": [
        example(prompt_over=200, input_per_m="9"),
        example(),
        example(prompt_over=100, input_per_m="6"),
        example(effective_from="2026-12-01T00:00:00Z", input_per_m="1"),
    ]})

    def rate(prompt, ts=CHANGE):
        return table.row_for("example-model", ts, prompt).input_per_m

    assert [rate(p) for p in (100, 101, 200, 201)] == [3, 6, 6, 9]
    assert rate(201, utc(12, 1)) == 1


@pytest.mark.parametrize("rows", [
    [example(prompt_over=100)],                      # no plain row for the date
    [example(), example(prompt_over=100, effective_from="2026-02-01T00:00:00Z")],
    [example(), example()],                          # two plain rows
    [example(), example(prompt_over=100), example(prompt_over=100)],
])
def test_tier_file_errors_name_the_model(rows):
    with pytest.raises(PriceFileError) as info:
        PriceTable.from_dict({"models": rows})
    assert "example-model" in str(info.value)


@pytest.mark.parametrize("over", [1.5, "100", True, -1])
def test_prompt_over_must_be_a_whole_number(over):
    with pytest.raises(PriceFileError, match="prompt_over"):
        PriceTable.from_dict({"models": [example(), example(prompt_over=over)]})


def split_table(**extra):
    row = {
        "model": "example-model", "maker": "demo", "effective_from": "2026-01-01",
        "input_per_m": "4", "output_per_m": "20", "cache_read_per_m": "1",
        "cache_write_per_m": "5", "source_url": "synthetic",
        "checked": "2026-12-01", **extra,
    }
    return PriceTable.from_dict({"models": [row]})


def writes(cw=100_000, cw1=None):
    return rec(CHANGE, model="example-model", inp=1_000, out=1_000, cw=cw, cw1=cw1)


@pytest.mark.parametrize("one_hour, low, high", [
    ("8", "0.524", "0.824"),
    ("2", "0.224", "0.524"),  # the lower figure comes first
])
def test_cost_range_of_an_unsplit_record(one_hour, low, high):
    table = split_table(cache_write_1h_per_m=one_hour)
    assert table.cost_range(writes()) == (Decimal(low), Decimal(high))
    assert table.cost(writes()) == Decimal("0.524")


@pytest.mark.parametrize("record, cost", [
    (writes(cw1=40_000), "0.644"),
    (writes(cw=None), "0.024"),
    (writes(cw=0), "0.024"),
])
def test_cost_range_is_one_figure_when_nothing_is_uncertain(record, cost):
    table = split_table(cache_write_1h_per_m="8")
    assert table.cost_range(record) == (Decimal(cost), Decimal(cost))


def test_cost_range_of_a_row_with_no_one_hour_price():
    assert split_table().cost_range(writes()) == (Decimal("0.524"), Decimal("0.524"))


def test_cost_range_raises_where_cost_does():
    with pytest.raises(PriceError):
        split_table().cost_range(writes(cw1=1))
    with pytest.raises(PriceError):
        split_table().cost_range(rec(CHANGE, model="other-model"))


GOOD_ROW = (
    "  - model: demo-large\n    maker: demo\n    effective_from: \"2026-01-01\"\n"
    "    input_per_m: \"1\"\n    output_per_m: \"1\"\n    cache_read_per_m: \"1\"\n"
    "    cache_write_per_m: \"1\"\n    source_url: https://example.com/prices\n"
    "    checked: \"2026-12-01\"\n"
)


@pytest.mark.parametrize("text, reason", [
    ("models:\n" + GOOD_ROW + "    cache_write_1hr_per_m: \"2\"\n",
     "models row 1: unknown key: cache_write_1hr_per_m"),
    ("models:\n" + GOOD_ROW + "    cache_write_per_m: \"2\"\n",
     "models row 1: key given twice: cache_write_per_m"),
    ("models:\n" + GOOD_ROW + "curency: EUR\n", "unknown key: curency"),
    ("models:\n" + GOOD_ROW + "models: []\n", "key given twice: models"),
])
def test_unknown_and_repeated_keys_make_the_file_unusable(tmp_path, text, reason):
    path = tmp_path / "prices.yaml"
    path.write_text(text)
    with pytest.raises(ValueError) as caught:
        load_prices(path)
    assert str(caught.value) == f"{path}: {reason}"


@pytest.mark.parametrize("key, value, limit", [
    ("input_per_m", "1000000000000", "12 digits before the point"),
    ("output_per_m", "0.0000000000001", "12 decimals"),
    ("prompt_over", 10**15 + 1, "1,000,000,000,000,000"),
])
def test_a_price_over_a_limit_is_refused(key, value, limit):
    row = {"model": "m", "maker": "demo", "effective_from": "2026-01-01",
           "input_per_m": "1", "output_per_m": "1", "cache_read_per_m": "1",
           "cache_write_per_m": "1", "source_url": "https://example.com/p",
           "checked": "2026-12-01", key: value}
    with pytest.raises(PriceFileError) as exc:
        PriceTable.from_dict({"models": [row]}, source="p.yaml")
    assert str(exc.value) == f"p.yaml: models row 1: {key} is over the limit of {limit}"

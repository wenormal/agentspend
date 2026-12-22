"""The rows of a table add up to its total and to 100.0 percent."""

import random
from decimal import ROUND_HALF_UP, Decimal

import pytest

from agentspend import fmt

CENT = Decimal("0.01")


def d(*texts):
    return [Decimal(t) for t in texts]


def test_thirds_of_one():
    third = Decimal(1) / 3
    assert fmt.apportion([third] * 3, CENT, Decimal("1.00")) == d("0.34", "0.33", "0.33")
    assert fmt.share_column([third] * 3, third * 3) == ["33.4%", "33.3%", "33.3%"]


def test_the_largest_remainder_gets_the_unit():
    assert fmt.apportion(d("0.333", "0.337", "0.330"), CENT, Decimal("1")) == d(
        "0.33", "0.34", "0.33")


def test_a_row_that_rounds_to_nothing():
    values = d("5", "0.001")
    assert fmt.amount_column(values, sum(values)) == ["5.00", "<0.01"]
    assert fmt.share_column(values, sum(values)) == ["100.0%", "<0.1%"]
    values = d("0.5", "0.00001")
    assert fmt.amount_column(values, sum(values)) == ["0.5000", "<0.0001"]


def test_a_row_with_no_price_takes_no_part():
    values = [Decimal("2"), None, Decimal("0")]
    assert fmt.amount_column(values, Decimal("2")) == ["2.00", "n/a", "0.00"]
    assert fmt.share_column(values, Decimal("2")) == ["100.0%", "n/a", "0.0%"]
    assert fmt.amount_column([None], None) == ["n/a"]
    assert fmt.share_column([None], None) == ["n/a"]


def test_one_row():
    assert fmt.apportion(d("2.345"), CENT, Decimal("2.345")) == d("2.35")
    assert fmt.amount_column(d("1234.5"), Decimal("1234.5")) == ["1,234.50"]


def test_all_rows_equal_ties_go_to_the_first():
    assert fmt.apportion(d("0.125") * 4, CENT, Decimal("0.5")) == d(
        "0.13", "0.13", "0.12", "0.12")


def test_equal_remainders_of_inexact_shares_are_a_tie():
    # 1/15, 1/6 and 23/30 all leave the same remainder at one decimal.
    assert fmt.share_column(d("2", "5", "23"), Decimal("30")) == [
        "6.7%", "16.7%", "76.6%"]


def test_a_total_under_one_has_four_decimals():
    third = Decimal("0.5") / 3
    assert fmt.amount_column([third] * 3, Decimal("0.5")) == [
        "0.1667", "0.1667", "0.1666"]


def test_values_that_do_not_add_up_are_refused():
    with pytest.raises(ValueError):
        fmt.apportion(d("1", "1"), CENT, Decimal("3"))


@pytest.mark.parametrize("unit", [CENT, Decimal("0.0001")])
def test_200_random_lists_add_up_exactly(unit):
    rng = random.Random(20261221)
    for _ in range(200):
        values = [Decimal(rng.randrange(0, 10**7)) / 10**6
                  for _ in range(rng.randint(1, 30))]
        total = sum(values)
        rounded = fmt.apportion(values, unit, total)
        assert sum(rounded) == total.quantize(unit, rounding=ROUND_HALF_UP)
        assert all(abs(r - v) < unit for r, v in zip(rounded, values))


def test_names_in_a_table_stay_on_one_line():
    lines = fmt.render_table(["Agent", "Spend"], [["a\nb\x1b[1m", "1.00"]])
    assert len(lines) == 2 and lines[1].split() == ["a", "b", "[1m", "1.00"]

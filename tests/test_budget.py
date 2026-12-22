from decimal import Decimal
from fractions import Fraction
from random import Random

import pytest

from agentspend import report
from agentspend.budget import (
    BudgetFileError, Budgets, CurrencyError, check, load_budgets, parse_estimate,
)
from agentspend.price import PriceTable
from agentspend.types import Record

# One input token of demo-large costs 0.000001.
PRICES = PriceTable.from_dict({"currency": "USD", "models": [{
    "model": "demo-large", "maker": "demo", "effective_from": "2026-01-01",
    "input_per_m": "1", "output_per_m": "1", "cache_read_per_m": "1",
    "cache_write_per_m": "1", "source_url": "https://example.com/prices",
    "checked": "2026-12-01",
}]})
CAPS = Budgets("USD", {("agent", "planner"): Decimal("50.00"),
                       ("project", "docs-site"): Decimal("200.00")})


def rec(amount="1.00", ts="2026-12-05T12:00:00Z", agent="planner",
        project="docs-site", model="demo-large"):
    return Record(
        call_id=None, ts=ts, agent=agent, project=project, task_id="t1",
        session_id=None, maker="demo", model=model,
        input_tokens=int(Decimal(amount) * 1_000_000), output_tokens=0,
        cache_read_tokens=None, cache_write_tokens=None, reported_cost=None,
    )


def ask(records, **kw):
    if "project" not in kw:
        kw.setdefault("agent", "planner")
    kw.setdefault("month", "2026-12")
    return check(iter(records), PRICES, CAPS, **kw)


@pytest.mark.parametrize("estimate, allowed", [
    ("0.04", True), ("0.05", False), ("0.06", False),
])
def test_under_at_and_above_the_cap(estimate, allowed):
    v = ask([rec("49.95")], estimate=Decimal(estimate))
    assert v.allowed is allowed
    assert v.spent == Decimal("49.95") and v.cap == Decimal("50.00")
    if not allowed:
        assert v.reason == (f"spent 49.95 of 50.00 USD, this call {estimate}. "
                            "It would reach the cap.")


@pytest.mark.parametrize("spent", ["50.00", "50.01"])
def test_spend_at_or_over_the_cap_is_refused_with_no_estimate(spent):
    v = ask([rec(spent)])
    assert v.allowed is False
    assert v.reason == f"spent {spent} of 50.00 USD. The cap is reached."


def test_unpriced_below_the_cap_cannot_be_decided():
    v = ask([rec("1.00"), rec(model="demo-x"), rec(model="demo-x")])
    assert v.allowed is None
    assert v.unpriced.count == 2 and v.unpriced.models == ("demo-x",)
    assert v.reason == ("2 records of planner in 2026-12 have no price (demo-x). "
                        "Add a price row.")


def test_unpriced_at_the_cap_is_refused():
    v = ask([rec("50.00"), rec(model="demo-x")])
    assert v.allowed is False and v.unpriced.count == 1


def test_unpriced_beats_an_estimate_over_the_cap():
    v = ask([rec("49.99"), rec(model="demo-x")], estimate=Decimal("5"))
    assert v.allowed is None


def test_other_names_and_months_do_not_count():
    v = ask([rec("10"), rec(agent="reviewer", model="demo-x"),
             rec(ts="2026-11-05T00:00:00Z", model="demo-x")])
    assert v.allowed is True and v.spent == Decimal("10")


def test_no_cap_is_allowed_and_reads_nothing():
    def boom():
        raise AssertionError("read")
        yield

    v = check(boom(), PRICES, CAPS, agent="triage", month="2026-12")
    assert v.allowed is True and v.cap is None and v.spent is None
    assert v.reason == "no cap is set for triage"


def test_per_project():
    records = [rec("150", agent="a"), rec("50", agent="b"),
               rec("9", project="other")]
    v = ask(records, project="docs-site")
    assert v.allowed is False and v.spent == Decimal("200")


def test_month_edges():
    records = [
        rec("1", ts="2026-11-30T23:59:59Z"),
        rec("2", ts="2026-12-01T00:00:00Z"),
        rec("4", ts="2026-12-31T23:59:59Z"),
        rec("8", ts="2027-01-01T00:00:00Z"),
        rec("16", ts="2027-01-01T00:30:00+01:00"),  # 23:30 on 2026-12-31 UTC
    ]
    assert ask(records).spent == Decimal("22")
    assert ask(records, month="2026-11").spent == Decimal("1")
    assert ask(records, month="2027-01").spent == Decimal("8")


def test_small_figures_show_four_decimals_and_add_up():
    v = ask([rec("49.995")])
    assert v.reason == "spent 49.9950 of 50.00".replace("50.00", "50.0000") + " USD, left 0.0050"
    v = ask([rec("1.001")], estimate=Decimal("0.001"))
    assert v.reason == ("spent 1.0010 of 50.0000 USD, this call 0.0010, "
                        "left after it 48.9980")


def test_rounding_never_shows_more_room():
    v = ask([rec("10.123")])
    assert v.reason == "spent 10.13 of 50.00 USD, left 39.87"


def test_bad_arguments():
    for kw in ({"agent": "a", "project": "p"}, {"agent": ""},
               {"estimate": Decimal("-1")}, {"estimate": 0.5},
               {"estimate": Decimal("NaN")}, {"month": "2026-13"}):
        with pytest.raises(ValueError):
            ask([], **kw)
    with pytest.raises(ValueError):
        check([], PRICES, CAPS)


def test_currencies_that_differ():
    with pytest.raises(CurrencyError, match="budgets are in EUR and prices in USD"):
        check([], PRICES, Budgets("EUR", {}), agent="planner")


def test_load(tmp_path):
    path = tmp_path / "budgets.yaml"
    path.write_text('currency: USD\nbudgets:\n  - agent: planner\n'
                    '    monthly_cap: "50.00"\n  - project: planner\n'
                    '    monthly_cap: "200"\n')
    budgets = load_budgets(path)
    assert budgets.currency == "USD"
    assert budgets.caps == {("agent", "planner"): Decimal("50.00"),
                            ("project", "planner"): Decimal("200")}


ENTRY = "currency: USD\nbudgets:\n  - "


@pytest.mark.parametrize("text, reason", [
    ("", "top level must hold"),
    ("[", "not valid YAML"),
    ("budgets: []\n", "currency is missing"),
    ("currency: USD\n", "budgets must be a list"),
    ("currency: USD\nbudgets: []\nlimit: 1\n", "unknown key: limit"),
    (ENTRY + 'agent: a\n    monthly_cap: "1"\n    daily_cap: "1"\n', "unknown key: daily_cap"),
    (ENTRY + 'monthly_cap: "1"\n', "exactly one of agent or project"),
    (ENTRY + 'agent: a\n    project: p\n    monthly_cap: "1"\n', "exactly one of"),
    (ENTRY + 'agent: ""\n    monthly_cap: "1"\n', "agent must be a name"),
    (ENTRY + "agent: a\n", "monthly_cap must be"),
    (ENTRY + "agent: a\n    monthly_cap: 50.0\n", "monthly_cap must be"),
    (ENTRY + 'agent: a\n    monthly_cap: "0.00"\n', "monthly_cap must be"),
    (ENTRY + 'agent: a\n    monthly_cap: "-1"\n', "monthly_cap must be"),
    (ENTRY + 'agent: a\n    monthly_cap: "NaN"\n', "monthly_cap must be"),
    (ENTRY + 'agent: a\n    monthly_cap: "1"\n  - agent: a\n    monthly_cap: "2"\n',
     "two caps for agent a"),
    (ENTRY + 'agent: a\n    monthly_cap: "1"\nbudgets: []\n', "key given twice: budgets"),
])
def test_file_errors(tmp_path, text, reason):
    path = tmp_path / "budgets.yaml"
    path.write_text(text)
    with pytest.raises(BudgetFileError) as err:
        load_budgets(path)
    assert reason in err.value.reason
    assert str(path) in str(err.value) and "\n" not in err.value.reason


def test_missing_file(tmp_path):
    with pytest.raises(BudgetFileError, match="cannot read file"):
        load_budgets(tmp_path / "none.yaml")


SPLIT_PRICES = PriceTable.from_dict({"currency": "USD", "models": [{
    "model": "demo-large", "maker": "demo", "effective_from": "2026-01-01",
    "input_per_m": "4", "output_per_m": "20", "cache_read_per_m": "1",
    "cache_write_per_m": "5", "cache_write_1h_per_m": "8",
    "source_url": "https://example.com/prices", "checked": "2026-12-01",
}]})


def unsplit_rec(model="demo-large"):
    return Record(
        call_id=None, ts="2026-12-05T12:00:00Z", agent="writer",
        project="docs-site", task_id="t1", session_id=None, maker="demo",
        model=model, input_tokens=1_000, output_tokens=1_000,
        cache_read_tokens=None, cache_write_tokens=100_000, reported_cost=None,
    )


def ask_split(cap, records=None, estimate="0"):
    caps = Budgets("USD", {("agent", "writer"): Decimal(cap)})
    return check(records or [unsplit_rec()], SPLIT_PRICES, caps, agent="writer",
                 estimate=estimate, month="2026-12")


def test_an_unsplit_write_that_decides_the_answer_cannot_be_decided():
    v = ask_split("0.60")
    assert v.allowed is None
    assert (v.spent, v.spent_high) == (Decimal("0.524"), Decimal("0.824"))
    assert v.reason == (
        "1 record of writer in 2026-12 does not say which cache write price "
        "applies. Spend is between 0.53 and 0.83 of 0.60 USD.")


def test_the_undecided_line_names_the_estimate():
    v = ask_split("0.60", estimate="0.05")
    assert v.allowed is None
    assert v.reason.endswith(
        "Spend is between 0.53 and 0.83 of 0.60 USD, this call 0.05.")


def test_allowed_shows_the_high_figure():
    v = ask_split("0.90")
    assert v.allowed is True and v.spent == Decimal("0.524")
    assert v.reason == "spent 0.83 of 0.90 USD, left 0.07"


def test_refused_at_the_lower_price():
    v = ask_split("0.50")
    assert v.allowed is False
    assert v.reason == "spent 0.53 of 0.50 USD. The cap is reached."


def test_the_estimate_counts_at_both_prices():
    assert ask_split("0.90", estimate="0.07").allowed is True
    assert ask_split("0.90", estimate="0.08").allowed is None
    assert ask_split("0.90", estimate="0.38").allowed is False


def test_more_than_one_unsplit_record_and_an_unpriced_one_first():
    v = ask_split("2.00", [unsplit_rec()] * 3)
    assert v.reason.startswith(
        "3 records of writer in 2026-12 do not say which cache write price applies.")
    v = ask_split("0.60", [unsplit_rec(), unsplit_rec("demo-x")])
    assert v.allowed is None and "has no price" in v.reason


def test_figures_that_would_look_the_same_show_four_decimals():
    one_hour = PriceTable.from_dict({"models": [{
        "model": "demo-large", "maker": "demo", "effective_from": "2026-01-01",
        "input_per_m": "4", "output_per_m": "20", "cache_read_per_m": "1",
        "cache_write_per_m": "5", "cache_write_1h_per_m": "5.01",
        "source_url": "synthetic", "checked": "2026-12-01",
    }]})
    caps = Budgets("USD", {("agent", "writer"): Decimal("0.5245")})
    v = check([unsplit_rec()], one_hour, caps, agent="writer", month="2026-12")
    assert v.reason.endswith("Spend is between 0.5240 and 0.5250 of 0.5245 USD.")


@pytest.mark.parametrize("name", ["planner ", " planner"])
def test_a_name_with_a_blank_at_an_end_is_refused(tmp_path, name):
    path = tmp_path / "budgets.yaml"
    path.write_text(
        f'currency: USD\nbudgets:\n  - agent: "{name}"\n    monthly_cap: "1"\n')
    with pytest.raises(BudgetFileError) as caught:
        load_budgets(path)
    assert caught.value.reason == (
        f'entry 1: agent has a blank at its start or end: "{name}"')
    with pytest.raises(ValueError, match="blank at its start or end"):
        ask([], agent=name)


def test_a_name_that_differs_only_by_case_from_a_cap_cannot_be_decided():
    v = ask([rec()], agent="Planner")
    assert v.allowed is None
    assert v.reason == (
        'no cap for "Planner", but there is one for "planner". Use the exact name.')


def test_records_under_a_near_name_are_reported_and_not_counted():
    records = [rec(), rec(agent="Planner"), rec(agent="planner "),
               rec(agent="Planner", ts="2026-11-05T12:00:00Z"), rec(agent="writer")]
    v = ask(records)
    assert v.allowed is True and v.spent == Decimal("1.00")
    assert v.others == (("Planner", 1), ("planner ", 1))


@pytest.mark.parametrize("spent, cap", [("0.999999", "1.00"), ("49.999999", "50.00")])
def test_a_yes_never_shows_nothing_left(spent, cap):
    budgets = Budgets("USD", {("agent", "planner"): Decimal(cap)})
    v = check(iter([rec(spent)]), PRICES, budgets, agent="planner", month="2026-12")
    assert v.allowed is True
    assert v.reason.startswith(f"spent {spent} of")
    assert v.reason.endswith("left 0.000001")


@pytest.mark.parametrize("estimate", ["0.000000000001", "0.0000000000001", "1e-999999"])
def test_the_cap_holds_at_the_twelfth_decimal(estimate):
    caps = Budgets("USD", {("agent", "planner"): Decimal("50.000000000001")})
    v = check(iter([rec("50.00")]), PRICES, caps, agent="planner",
              estimate=estimate, month="2026-12")
    assert v.allowed is False
    assert v.estimate == Decimal("0.000000000001")


def test_an_estimate_is_rounded_up_to_twelve_decimals():
    assert parse_estimate("0.30000000000000004") == Decimal("0.300000000001")


@pytest.mark.parametrize("estimate", ["1e999999", "1000000000000",
                                      "999999999999.9999999999999"])
def test_an_estimate_over_twelve_digits_is_refused(estimate):
    with pytest.raises(ValueError, match="limit of 12 digits before the point"):
        parse_estimate(estimate)


@pytest.mark.parametrize("cap, limit", [
    ("50." + "0" * 26 + "1", "12 decimals"),
    ("1" + "0" * 12, "12 digits before the point"),
])
def test_a_cap_over_a_limit_makes_the_file_unusable(tmp_path, cap, limit):
    path = tmp_path / "budgets.yaml"
    path.write_text(f'currency: USD\nbudgets:\n  - agent: a\n    monthly_cap: "{cap}"\n')
    with pytest.raises(BudgetFileError) as exc:
        load_budgets(path)
    assert exc.value.reason == f"entry 1: monthly_cap is over the limit of {limit}"


BIG = "999999999999.999999999999"


def table(rates):
    row = {"model": "demo-large", "maker": "demo", "effective_from": "2026-01-01",
           "source_url": "https://example.com/prices", "checked": "2026-12-01"}
    keys = ("input_per_m", "output_per_m", "cache_read_per_m", "cache_write_per_m")
    return PriceTable.from_dict({"models": [{**row, **dict(zip(keys, rates))}]})


def counted(counts):
    r = rec()
    (r.input_tokens, r.output_tokens,
     r.cache_read_tokens, r.cache_write_tokens) = counts
    return r


def test_the_largest_figures_are_exact_in_a_report_and_a_check():
    prices = table([BIG] * 4)
    records = [counted([10**15] * 4) for _ in range(1000)]
    want = 1000 * 4 * 10**15 * Fraction(BIG) / 10**6
    summary = report.summarize(records, "agent", prices=prices)
    assert Fraction(summary.total) == want
    text = "\n".join(report.render(summary, ledger_name="r", prices_name="p"))
    assert "3,999,999,999,999,999,999,999,996.00 USD" in text
    caps = Budgets("USD", {("agent", "planner"): Decimal(BIG)})
    v = check(iter(records), prices, caps, agent="planner", month="2026-12")
    assert v.allowed is False and Fraction(v.spent) == want


def test_random_cases_agree_with_fractions():
    random = Random(20261221)

    def amount():
        return f"{random.randrange(10**random.randrange(13))}.{random.randrange(10**12):012d}"

    step = Fraction(1, 10**12)
    for _ in range(1000):
        rates = [amount() for _ in range(4)]
        counts = [random.randrange(10**random.randrange(16) + 1) for _ in range(4)]
        prices, record = table(rates), counted(counts)
        spent = sum(c * Fraction(r) for c, r in zip(counts, rates)) / 10**6
        assert Fraction(prices.cost(record)) == spent
        estimate = random.choice([0, 1, 10**9]) * step
        # A cap one step under, at or over the sum, cut to twelve decimals.
        units = int((spent + estimate) / step) + random.choice([-1, 0, 1, 2])
        caps = Budgets("USD", {("agent", "planner"): Decimal(f"{max(units, 1)}e-12")})
        v = check(iter([record]), prices, caps, agent="planner", month="2026-12",
                  estimate=Decimal(f"{int(estimate / step)}e-12"))
        cap = max(units, 1) * step
        assert v.allowed is (spent < cap and spent + estimate < cap)

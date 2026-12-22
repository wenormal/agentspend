from decimal import Decimal

import pytest

from agentspend.budget import (
    BudgetFileError, Budgets, CurrencyError, check, load_budgets,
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

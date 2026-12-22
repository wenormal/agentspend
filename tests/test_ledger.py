import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from agentspend.budget import Budgets
from agentspend.ingest import read_records
from agentspend.ledger import Ledger
from agentspend.price import PriceTable
from agentspend.types import LedgerError, Record

ROOT = Path(__file__).resolve().parent.parent
PRICES = PriceTable.from_dict({"currency": "USD", "models": [{
    "model": "demo-large", "maker": "demo", "effective_from": "2026-01-01",
    "input_per_m": "1", "output_per_m": "1", "cache_read_per_m": "1",
    "cache_write_per_m": "1", "source_url": "https://example.com/prices",
    "checked": "2026-12-01",
}]})
CAPS = Budgets("USD", {("agent", "planner"): Decimal("50.00")})


def rec(model="demo-large", agent="planner"):
    return Record(
        call_id=None, ts="2026-12-05T12:00:00Z", agent=agent, project="docs-site",
        task_id="t1", session_id=None, maker="demo", model=model,
        input_tokens=1_000_000, output_tokens=0, cache_read_tokens=None,
        cache_write_tokens=None, reported_cost=None,
    )


def ledger(path, budgets=CAPS):
    return Ledger(path, PRICES, budgets)


def test_append_then_read_back(tmp_path):
    book = ledger(tmp_path / "records.jsonl")
    book.record(rec())
    book.record(rec())
    assert list(read_records(book.path)) == [rec(), rec()]
    assert book.check_budget(agent="planner", month="2026-12") == (
        True, "spent 2.00 of 50.00 USD, left 48.00")
    assert book.check_budget(agent="planner", estimate=48, month="2026-12")[0] is False
    assert book.summary().total == Decimal("2")


def test_a_record_that_cannot_be_read_back_is_not_written(tmp_path):
    book = ledger(tmp_path / "records.jsonl")
    with pytest.raises(LedgerError, match="record not written"):
        book.record(rec(agent=""))
    assert not book.path.exists()


@pytest.mark.parametrize("name", ["planner", "nobody"])
def test_a_missing_ledger_raises_on_a_check(tmp_path, name):
    with pytest.raises(LedgerError, match="ledger not found"):
        ledger(tmp_path / "none.jsonl").check_budget(agent=name)
    with pytest.raises(LedgerError, match="ledger not found"):
        ledger(tmp_path / "none.jsonl").summary()


def test_an_empty_ledger_allows(tmp_path):
    path = tmp_path / "records.jsonl"
    path.write_text("")
    assert ledger(path).check_budget(agent="planner", month="2026-12") == (
        True, "spent 0.00 of 50.00 USD, left 50.00")


def test_cannot_decide_raises(tmp_path):
    book = ledger(tmp_path / "records.jsonl")
    book.record(rec(model="demo-x"))
    with pytest.raises(LedgerError, match="has no price"):
        book.check_budget(agent="planner", month="2026-12")


def test_a_bad_line_raises(tmp_path):
    path = tmp_path / "records.jsonl"
    path.write_text("not json\n")
    with pytest.raises(LedgerError, match="line 1 cannot be read"):
        ledger(path).check_budget(agent="planner")


def test_no_budgets_or_another_currency_raises(tmp_path):
    path = tmp_path / "records.jsonl"
    path.write_text("")
    with pytest.raises(LedgerError, match="no budgets"):
        ledger(path, None).check_budget(agent="planner")
    with pytest.raises(LedgerError, match="one currency"):
        ledger(path, Budgets("EUR", {})).check_budget(agent="planner")


APPEND = """
import sys, time
from pathlib import Path
from agentspend.ledger import Ledger
from agentspend.types import Record

path, go, agent = sys.argv[1:]
book = Ledger(path)
while not Path(go).exists():
    time.sleep(0.001)
for n in range(200):
    book.record(Record(
        call_id=f"{agent}-{n}", ts="2026-12-05T12:00:00Z", agent=agent,
        project="docs-site", task_id="x" * 2000, session_id=None, maker="demo",
        model="demo-large", input_tokens=1, output_tokens=1,
        cache_read_tokens=None, cache_write_tokens=None, reported_cost=None))
"""


def test_two_processes_leave_400_whole_lines(tmp_path):
    path, go = tmp_path / "records.jsonl", tmp_path / "go"
    procs = [
        subprocess.Popen([sys.executable, "-c", APPEND, str(path), str(go), who], cwd=ROOT)
        for who in ("planner", "reviewer")
    ]
    go.write_text("")
    assert [p.wait(timeout=60) for p in procs] == [0, 0]
    records = list(read_records(path))
    assert len(records) == 400
    assert len({r.call_id for r in records}) == 400
    assert path.read_bytes().count(b"\n") == 400


def test_an_uncertain_cache_write_price_raises(tmp_path):
    prices = PriceTable.from_dict({"models": [{
        "model": "demo-large", "maker": "demo", "effective_from": "2026-01-01",
        "input_per_m": "4", "output_per_m": "20", "cache_read_per_m": "1",
        "cache_write_per_m": "5", "cache_write_1h_per_m": "8",
        "source_url": "synthetic", "checked": "2026-12-01",
    }]})
    caps = Budgets("USD", {("agent", "writer"): Decimal("0.60")})
    book = Ledger(tmp_path / "records.jsonl", prices, caps)
    book.record(Record(
        call_id=None, ts="2026-12-05T12:00:00Z", agent="writer", project="docs-site",
        task_id="t1", session_id=None, maker="demo", model="demo-large",
        input_tokens=1_000, output_tokens=1_000, cache_read_tokens=None,
        cache_write_tokens=100_000, reported_cost=None))
    with pytest.raises(LedgerError, match="which cache write price applies"):
        book.check_budget(agent="writer", month="2026-12")


def test_record_after_a_line_with_no_end_starts_a_new_line(tmp_path):
    path = tmp_path / "records.jsonl"
    path.write_text(rec().to_json_line())
    ledger(path).record(rec())
    ledger(path).record(rec())
    assert len(path.read_text().splitlines()) == 3
    assert len(list(read_records(path))) == 3


def test_a_name_that_differs_only_by_case_raises(tmp_path):
    book = Ledger(tmp_path / "records.jsonl", PRICES, CAPS)
    book.record(rec())
    with pytest.raises(LedgerError, match='but there is one for "planner"'):
        book.check_budget(agent="Planner")

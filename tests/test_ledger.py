import os
import subprocess
import sys
import threading
from decimal import Decimal
from pathlib import Path

import pytest

from agentspend import filelock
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
DEFAULT_WAIT = filelock.WAIT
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
from agentspend import filelock
from agentspend.ledger import Ledger
from agentspend.types import Record

filelock.WAIT = 60  # this is about the lock, not about giving up on it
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


needs_lock = pytest.mark.skipif(filelock.fcntl is None, reason="needs the file lock")


def while_half_a_line_is_written(path, action):
    """Run action in a thread while another writer is in the middle of a line.

    Returns (action was waiting, its result).
    """
    line = (rec().to_json_line() + "\n").encode()
    got = []
    with open(path, "ab", buffering=0) as other, filelock.held(other.fileno(), alone=True):
        other.write(line[:100])
        thread = threading.Thread(target=lambda: got.append(action()), daemon=True)
        thread.start()
        thread.join(0.3)
        waited = thread.is_alive()
        other.write(line[100:])
    thread.join(30)
    return waited, got[0] if got else None


@needs_lock
def test_a_record_waits_for_the_line_another_writer_is_in(tmp_path, monkeypatch):
    monkeypatch.setattr(filelock, "WAIT", 30)
    book = ledger(tmp_path / "records.jsonl")
    book.record(rec())
    assert while_half_a_line_is_written(book.path, lambda: book.record(rec())) == (True, None)
    assert book.path.read_text() == (rec().to_json_line() + "\n") * 3


@needs_lock
def test_a_check_waits_for_the_line_another_writer_is_in(tmp_path, monkeypatch):
    monkeypatch.setattr(filelock, "WAIT", 30)
    book = ledger(tmp_path / "records.jsonl")
    book.record(rec())
    waited, answer = while_half_a_line_is_written(
        book.path, lambda: book.check_budget(agent="planner", month="2026-12"))
    assert waited and answer == (True, "spent 2.00 of 50.00 USD, left 48.00")


@needs_lock
def test_a_record_also_waits_for_a_reader(tmp_path, monkeypatch):
    # Were the writer's lock the same as a reader's, two writers would share it.
    monkeypatch.setattr(filelock, "WAIT", 30)
    book = ledger(tmp_path / "records.jsonl")
    book.record(rec())
    writer = threading.Thread(target=book.record, args=(rec(),), daemon=True)
    with open(book.path, "rb") as reader, filelock.held(reader.fileno(), alone=False):
        writer.start()
        writer.join(0.3)
        assert writer.is_alive() and list(read_records(book.path)) == [rec()]
    writer.join(30)
    assert list(read_records(book.path)) == [rec(), rec()]


@needs_lock
def test_a_ledger_that_somebody_else_holds_stops_nobody_for_long(tmp_path, monkeypatch):
    monkeypatch.setattr(filelock, "WAIT", 0.05)
    book = ledger(tmp_path / "records.jsonl")
    book.record(rec())
    with open(book.path, "rb") as other:
        filelock.fcntl.flock(other, filelock.fcntl.LOCK_EX)
        book.record(rec())
        assert book.check_budget(agent="planner", month="2026-12") == (
            True, "spent 2.00 of 50.00 USD, left 48.00")
    assert filelock.WAIT < 1 and 0 < DEFAULT_WAIT <= 1


@needs_lock
def test_an_error_inside_gives_the_lock_back(tmp_path, monkeypatch):
    monkeypatch.setattr(filelock, "WAIT", 0)
    path = tmp_path / "records.jsonl"
    path.write_text("")
    with open(path, "rb") as ours, open(path, "rb") as other:
        with pytest.raises(KeyboardInterrupt), filelock.held(ours.fileno(), alone=True):
            raise KeyboardInterrupt
        assert filelock._take(other.fileno(), filelock.fcntl.LOCK_EX)


@needs_lock
@pytest.mark.skipif(not hasattr(os, "fork"), reason="needs fork")
@pytest.mark.parametrize("alone", [True, False])
def test_a_worker_started_in_between_does_not_keep_the_lock(tmp_path, monkeypatch, alone):
    monkeypatch.setattr(filelock, "WAIT", 0)
    path = tmp_path / "records.jsonl"
    path.write_text("")
    end, go = os.pipe()
    with open(path, "rb") as ours, open(path, "rb") as other:
        with filelock.held(ours.fileno(), alone):
            child = os.fork()
            if child == 0:
                os.close(go)
                os.read(end, 1)  # lives until the parent closes its side
                os._exit(0)
            assert not filelock._take(other.fileno(), filelock.fcntl.LOCK_EX)
        free = filelock._take(other.fileno(), filelock.fcntl.LOCK_EX)
    os.close(go)
    os.waitpid(child, 0)
    os.close(end)
    assert free


def test_a_disk_that_says_every_size_is_0_hides_no_record(tmp_path, monkeypatch):
    book = ledger(tmp_path / "records.jsonl")
    book.record(rec())
    real = os.fstat
    monkeypatch.setattr(
        os, "fstat", lambda fd: os.stat_result([*real(fd)[:6], 0, *real(fd)[7:10]]))
    assert list(read_records(book.path)) == [rec()]


def test_a_file_that_was_empty_at_the_start_stays_empty_for_that_read(tmp_path, monkeypatch):
    path = tmp_path / "records.jsonl"
    path.write_text("")

    def then_somebody_writes(fd):
        end = filelock.end_of_file(fd)
        path.write_text(rec().to_json_line() + "\n" + "half a line")
        return end

    monkeypatch.setattr("agentspend.ingest.end_of_file", then_somebody_writes)
    assert list(read_records(path)) == []


@needs_lock
@pytest.mark.parametrize("new_file", [True, False])
def test_a_record_follows_a_ledger_that_was_replaced_meanwhile(tmp_path, monkeypatch, new_file):
    monkeypatch.setattr(filelock, "WAIT", 30)
    book = ledger(tmp_path / "records.jsonl")
    book.record(rec())
    writer = threading.Thread(target=book.record, args=(rec(agent="late"),), daemon=True)
    with open(book.path, "rb") as script, filelock.held(script.fileno(), alone=True):
        writer.start()
        writer.join(0.3)
        assert writer.is_alive()
        if new_file:
            (tmp_path / "new").write_bytes(script.read())
            os.replace(tmp_path / "new", book.path)
        else:
            os.replace(book.path, tmp_path / "old")
    writer.join(30)
    before = [rec()] if new_file else []
    assert list(read_records(book.path)) == [*before, rec(agent="late")]


def test_a_disk_that_tells_no_two_files_apart_still_gets_the_record(tmp_path, monkeypatch):
    looks = []
    monkeypatch.setattr(Ledger, "_is_ledger", lambda self, fd: looks.append(fd))
    book = ledger(tmp_path / "records.jsonl")
    book.record(rec())
    assert list(read_records(book.path)) == [rec()]
    assert len(looks) == 9  # ten tries, the last one writes without a look


def test_a_file_that_grows_is_read_up_to_where_it_ended(tmp_path, monkeypatch):
    monkeypatch.setattr(filelock, "WAIT", 60)
    book = ledger(tmp_path / "records.jsonl")
    for _ in range(3):
        book.record(rec())
    reading = read_records(book.path)
    assert next(reading) == rec()
    # A long read holds nobody up.
    writer = threading.Thread(target=book.record, args=(rec(),), daemon=True)
    writer.start()
    writer.join(20)
    assert not writer.is_alive()
    with open(book.path, "a") as other:
        other.write(rec().to_json_line() * 200 + "\n" + "half a line")
    assert list(reading) == [rec(), rec()]


@pytest.mark.parametrize("missing", ["module", "on this disk"])
def test_without_a_file_lock_everything_still_works(tmp_path, monkeypatch, missing):
    class NoLock:
        LOCK_EX = LOCK_SH = LOCK_UN = LOCK_NB = 0

        @staticmethod
        def flock(fd, kind):
            raise OSError("no locks available")

    monkeypatch.setattr(filelock, "fcntl", None if missing == "module" else NoLock)
    test_append_then_read_back(tmp_path)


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

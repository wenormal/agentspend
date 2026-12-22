import json
import shutil
from pathlib import Path

import pytest

from agentspend.ingest import SUMMARY_NAME, ingest, read_records, summary_lines
from agentspend.price import PriceTable
from agentspend.types import LedgerError, Record, RejectedLine

FIXTURES = Path(__file__).parent / "fixtures"
GENERIC = FIXTURES / "generic.jsonl"


def run(tmp_path, **kw):
    out = tmp_path / "out" / "records.jsonl"
    result = ingest(GENERIC, "jsonl", out, **kw)
    return result, out


def rejects(out):
    path = out.parent / "records.rejects.jsonl"
    return [json.loads(x) for x in path.read_text().splitlines()]


def test_bad_line_rejected(tmp_path):
    result, out = run(tmp_path)
    bad = [r for r in rejects(out) if r["line"] == 3]
    assert len(bad) == 1
    assert bad[0]["source"] == "generic.jsonl"
    assert bad[0]["reason"].startswith("not valid JSON: ")
    assert bad[0]["raw"] == "this line is not json"
    assert result.reject_path.endswith("records.rejects.jsonl")
    # The run went on past the bad line.
    assert result.records_written == 4


def test_no_timezone_rejected(tmp_path):
    _, out = run(tmp_path)
    bad = [r for r in rejects(out) if r["line"] == 6]
    assert [r["reason"] for r in bad] == ["timestamp has no timezone"]
    assert "2026-03-04T09:18:00" in bad[0]["raw"]


def test_duplicate_records(tmp_path):
    result, out = run(tmp_path)
    assert result.duplicates_dropped == 1
    ids = [json.loads(x)["call_id"] for x in out.read_text().splitlines()]
    assert ids.count("c-001") == 1


def test_missing_call_id_flagged(tmp_path):
    result, out = run(tmp_path)
    assert result.missing_call_id == 1
    recs = list(read_records(out))
    assert sum(r.call_id is None for r in recs) == 1  # kept, not dropped
    assert len(recs) == result.records_written


def test_missing_call_ids_are_never_deduped(tmp_path):
    line = GENERIC.read_text().splitlines()[4]
    src = tmp_path / "in.jsonl"
    src.write_text(line + "\n" + line + "\n")
    result = ingest(src, "jsonl", tmp_path / "records.jsonl")
    assert (result.records_written, result.missing_call_id) == (2, 2)
    assert result.duplicates_dropped == 0


def test_summary_file_and_counts(tmp_path):
    result, out = run(tmp_path)
    summary = json.loads((out.parent / SUMMARY_NAME).read_text())
    assert summary["lines_read"] == 7
    assert summary["format"] == "jsonl"
    assert summary["unpriced"] is None
    assert summary["lines_read"] == (
        result.records_written + result.rejected + result.duplicates_dropped
    )
    for key, value in result.to_dict().items():
        assert summary[key] == value


def test_summary_lines_match_the_sheet(tmp_path):
    _, out = run(tmp_path, priced_models={"demo-large", "demo-small"})
    assert summary_lines(out) == [
        "agentspend ingest: " + str(GENERIC) + " (format: jsonl)",
        "lines_read: 7",
        "records_written: 4",
        "rejected: 2 (see records.rejects.jsonl)",
        "duplicates_dropped: 1 (same call_id)",
        "missing_call_id: 1 (counted in totals, flagged)",
        "unpriced_models: 1 (demo-x, 1 record)",
    ]


def test_summary_lines_without_price_file(tmp_path):
    _, out = run(tmp_path)
    assert summary_lines(out)[-1] == "unpriced_models: not checked (no price file)"


def test_summary_lines_zero_counts_and_commas():
    lines = summary_lines({
        "source": "usage.jsonl", "format": "openai", "files": None,
        "lines_read": 1204, "records_written": 1204, "rejected": 0,
        "duplicates_dropped": 0, "missing_call_id": 0, "reject_path": None,
        "unpriced": [],
    })
    assert lines == [
        "agentspend ingest: usage.jsonl (format: openai)",
        "lines_read: 1,204",
        "records_written: 1,204",
        "rejected: 0",
        "duplicates_dropped: 0",
        "missing_call_id: 0",
        "unpriced_models: 0",
    ]


def test_empty_input(tmp_path):
    src = tmp_path / "usage.jsonl"
    src.write_text("\n  \n")
    out = tmp_path / "o" / "records.jsonl"
    result = ingest(src, "jsonl", out)
    assert result.records_written == 0 and result.reject_path is None
    assert not out.exists()
    assert summary_lines(out) == [
        f"agentspend ingest: {src} is empty. No records written."
    ]


def test_folder_input_reads_every_file_and_dedupes_across_files(tmp_path):
    folder = tmp_path / "in"
    folder.mkdir()
    shutil.copy(GENERIC, folder / "a.jsonl")
    shutil.copy(GENERIC, folder / "b.jsonl")
    result = ingest(folder, "jsonl", tmp_path / "records.jsonl")
    assert result.records_written == 5  # 3 distinct ids + 2 with no id
    assert result.duplicates_dropped == 1 + 4  # in-file dup, plus b.jsonl repeats
    assert result.missing_call_id == 2  # no call_id: kept in both files
    sources = {r["source"] for r in rejects(tmp_path / "records.jsonl")}
    assert sources == {"a.jsonl", "b.jsonl"}
    assert summary_lines(tmp_path / "records.jsonl")[0].endswith(
        "(2 files, format: jsonl)"
    )


def test_read_records_raises_on_bad_line_unless_hooked():
    with pytest.raises(RejectedLine) as exc:
        list(read_records(GENERIC))
    assert exc.value.line_no == 3
    seen = []
    recs = list(read_records(GENERIC, on_reject=lambda *a: seen.append(a)))
    assert [s[1] for s in seen] == [3, 6]
    assert all(isinstance(r, Record) for r in recs)


@pytest.mark.parametrize("line, reason", [
    ('{"call_id":"x","ts":"2026-03-04T09:15:00Z","agent":"a","project":"p","task_id":"t","maker":"m","input_tokens":1,"output_tokens":1}', "missing field: model"),
    ('{"call_id":"x","ts":"yesterday","agent":"a","project":"p","task_id":"t","maker":"m","model":"m1","input_tokens":1,"output_tokens":1}', "bad timestamp: yesterday"),
    ('{"call_id":"x","ts":"2026-03-04T09:15:00Z","agent":"a","project":"p","task_id":"t","maker":"m","model":"m1","input_tokens":-1,"output_tokens":1}', "negative token count"),
    ('{"call_id":"x","ts":"2026-03-04T09:15:00Z","agent":"a","project":"p","task_id":"t","maker":"m","model":"m1","input_tokens":1,"output_tokens":1,"cache_read_tokens":-5}', "negative token count"),
])
def test_reject_reasons(tmp_path, line, reason):
    src = tmp_path / "in.jsonl"
    src.write_text(line + "\n")
    out = tmp_path / "records.jsonl"
    result = ingest(src, "jsonl", out)
    assert result.rejected == 1 and result.records_written == 0
    assert rejects(out)[0]["reason"] == reason


def test_missing_input_is_a_ledger_error(tmp_path):
    with pytest.raises(LedgerError):
        ingest(tmp_path / "nope.jsonl", "jsonl", tmp_path / "records.jsonl")
    with pytest.raises(LedgerError):
        ingest(GENERIC, "nosuch", tmp_path / "records.jsonl")


def test_bad_cache_write_split_is_rejected_with_its_line_number(tmp_path):
    def line(call_id, write, part):
        return json.dumps({
            "call_id": call_id, "ts": "2026-03-04T09:15:00Z", "agent": "a",
            "project": "p", "task_id": "t", "maker": "m", "model": "m1",
            "input_tokens": 1, "output_tokens": 1,
            "cache_write_tokens": write, "cache_write_1h_tokens": part,
        })

    src = tmp_path / "in.jsonl"
    src.write_text("\n".join([
        line("ok", 10, 4), line("above", 10, 11), line("below", 10, -1),
        line("alone", None, 1),
    ]) + "\n")
    out = tmp_path / "records.jsonl"
    result = ingest(src, "jsonl", out)
    assert (result.records_written, result.rejected) == (1, 3)
    assert [r["line"] for r in rejects(out)] == [2, 3, 4]
    assert all(r["reason"].startswith("bad value: cache_write_1h_tokens")
               for r in rejects(out))
    assert json.loads(out.read_text())["cache_write_1h_tokens"] == 4


def test_price_table_counts_a_record_before_the_first_price_as_unpriced(tmp_path):
    table = PriceTable.from_dict({"models": [{
        "model": "demo-large", "maker": "example-maker",
        "effective_from": "2026-03-05T00:00:00Z",
        "input_per_m": "3", "output_per_m": "15",
        "cache_read_per_m": "0.30", "cache_write_per_m": "3.75",
        "source_url": "https://example.com/pricing", "checked": "2026-12-01",
    }]})
    line = {"agent": "planner", "project": "docs-site", "task_id": "task-0001",
            "maker": "example-maker", "model": "demo-large",
            "input_tokens": 10, "output_tokens": 5}
    src = tmp_path / "usage.jsonl"
    src.write_text("".join(
        json.dumps({**line, "call_id": day, "ts": f"{day}T00:00:00Z"}) + "\n"
        for day in ("2026-03-04", "2026-03-05")))
    out = tmp_path / "records.jsonl"
    ingest(src, "jsonl", out, prices=table)
    summary = json.loads((tmp_path / SUMMARY_NAME).read_text())
    assert summary["unpriced"] == [{"model": "demo-large", "records": 1}]

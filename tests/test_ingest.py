import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from agentspend import ingest as ingest_module
from agentspend.ingest import (
    IngestError, ingest, read_records, read_summary, summary_lines, summary_path,
)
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
    summary = json.loads(summary_path(out).read_text())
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
    with pytest.raises(IngestError) as exc:
        ingest(src, "jsonl", out)
    assert "0 lines read, 0 rejected. The records file" in str(exc.value)
    assert str(exc.value).endswith("was not made.")
    assert list(out.parent.iterdir()) == []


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
    src.write_text(line + "\n" + good("ok") + "\n")
    out = tmp_path / "records.jsonl"
    result = ingest(src, "jsonl", out)
    assert result.rejected == 1 and result.records_written == 1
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
    summary = json.loads(summary_path(out).read_text())
    assert summary["unpriced"] == [{"model": "demo-large", "records": 1}]


def good(call_id, **over):
    return json.dumps({
        "call_id": call_id, "ts": "2026-03-04T09:15:00Z", "agent": "a",
        "project": "p", "task_id": "t", "maker": "m", "model": "m1",
        "input_tokens": 1, "output_tokens": 1, **over,
    })


def write_lines(path, lines):
    path.write_text("".join(line + "\n" for line in lines))
    return path


def names(folder):
    return sorted(p.name for p in folder.iterdir())


ODD_LINES = [
    (good("n").replace('"input_tokens": 1,', '"input_tokens": ' + "1" * 5000 + ","),
     "a number is too long to read"),
    ("[" * 100_000 + "]" * 100_000, "nesting is too deep"),
    (good("e", ts="0001-01-01T00:00:00+05:00"), "time is outside the calendar"),
    (good("l", ts="9999-12-31T23:59:59-05:00"), "time is outside the calendar"),
    (good("s", agent="a\ud800"), "text holds half of a surrogate pair"),
]


def test_odd_lines_are_rejected_and_the_run_goes_on(tmp_path):
    lines = [line for line, _ in ODD_LINES]
    src = write_lines(tmp_path / "in.jsonl", [good("first"), *lines, good("last")])
    out = tmp_path / "records.jsonl"
    result = ingest(src, "jsonl", out)
    assert (result.records_written, result.rejected) == (2, len(ODD_LINES))
    assert [(r["line"], r["reason"]) for r in rejects(out)] == [
        (n, reason) for n, (_, reason) in enumerate(ODD_LINES, start=2)]
    seen = []
    assert len(list(read_records(src, on_reject=lambda *a: seen.append(a)))) == 2
    assert [s[2] for s in seen] == [reason for _, reason in ODD_LINES]


def test_any_other_error_of_one_line_names_its_type(tmp_path, monkeypatch):
    def broken(obj, context=None):
        if obj["call_id"] == "bad":
            raise KeyError("x")
        return ingest_module.ADAPTERS["claude-real"](obj, context)

    monkeypatch.setitem(ingest_module.ADAPTERS, "claude-real",
                        ingest_module.ADAPTERS["jsonl"])
    monkeypatch.setitem(ingest_module.ADAPTERS, "jsonl", broken)
    src = write_lines(tmp_path / "in.jsonl", [good("bad"), good("ok")])
    out = tmp_path / "records.jsonl"
    assert ingest(src, "jsonl", out).records_written == 1
    assert rejects(out)[0]["reason"] == "cannot be read (KeyError)"


def test_a_run_broken_in_the_middle_leaves_the_old_files(tmp_path, monkeypatch):
    out = tmp_path / "out" / "records.jsonl"
    ingest(GENERIC, "jsonl", out)
    before = {p.name: p.read_bytes() for p in out.parent.iterdir()}
    real = ingest_module._Staged.write
    calls = []

    def fail_after_three(self, text):
        calls.append(text)
        if len(calls) > 3:
            raise OSError(28, "No space left on device")
        real(self, text)

    monkeypatch.setattr(ingest_module._Staged, "write", fail_after_three)
    src = write_lines(tmp_path / "in.jsonl", [good(str(i)) for i in range(10)])
    with pytest.raises(OSError):
        ingest(src, "jsonl", out)
    assert {p.name: p.read_bytes() for p in out.parent.iterdir()} == before


def test_onto_its_own_input_is_refused(tmp_path):
    src = write_lines(tmp_path / "records.jsonl",
                      [good(str(i)) for i in range(5000)] + ["not json"])
    data = src.read_bytes()
    link = tmp_path / "link.jsonl"
    link.symlink_to(src)
    (tmp_path / "sub").mkdir()
    hard = tmp_path / "hard.jsonl"
    os.link(src, hard)
    for out in (src, link, hard, tmp_path / "sub" / ".." / "records.jsonl"):
        with pytest.raises(IngestError) as exc:
            ingest(src, "jsonl", out)
        assert "the output is the input file. Choose another place." in str(exc.value)
    assert src.read_bytes() == data
    assert names(tmp_path) == ["hard.jsonl", "link.jsonl", "records.jsonl", "sub"]


def test_a_side_file_that_is_the_input_is_refused(tmp_path):
    src = write_lines(tmp_path / "records.rejects.jsonl", [good("a")])
    data = src.read_bytes()
    with pytest.raises(IngestError, match="write over its own input"):
        ingest(src, "jsonl", tmp_path / "records.jsonl")
    assert src.read_bytes() == data


def test_output_inside_the_input_folder_is_refused(tmp_path):
    folder = tmp_path / "in"
    folder.mkdir()
    write_lines(folder / "a.jsonl", [good("a")])
    (folder / "link.jsonl").symlink_to(tmp_path / "outside.jsonl")
    for out in (folder / "records.jsonl", folder / "new" / "records.jsonl",
                folder / "link.jsonl"):
        with pytest.raises(IngestError, match="inside the input folder"):
            ingest(folder, "jsonl", out)
    assert names(folder) == ["a.jsonl", "link.jsonl"]


def snapshot(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir()}


def test_no_record_kept_changes_nothing_beside_a_records_file(tmp_path):
    folder = tmp_path / "out"
    out = folder / "records.jsonl"
    ingest(GENERIC, "jsonl", out)
    before = snapshot(folder)
    src = write_lines(tmp_path / "bad.jsonl", ["nope"] * 5)
    with pytest.raises(IngestError) as exc:
        ingest(src, "jsonl", out)
    text = str(exc.value)
    assert "5 lines read, 5 rejected. First rejected: line 1: not valid JSON" in text
    assert "line 3: " in text and "line 4: " not in text
    assert text.endswith("Give another -o to get the full list.")
    assert snapshot(folder) == before
    with pytest.raises(IngestError, match="was left as it was"):
        ingest(write_lines(tmp_path / "empty.jsonl", []), "jsonl", out)
    assert snapshot(folder) == before


def test_no_record_kept_and_no_records_file_writes_the_rejects(tmp_path):
    out = tmp_path / "records.jsonl"
    src = write_lines(tmp_path / "bad.jsonl", ["nope"])
    with pytest.raises(IngestError, match="was not made"):
        ingest(src, "jsonl", out)
    assert [r["source"] for r in rejects(out)] == ["bad.jsonl"]


def test_a_clean_run_takes_the_old_rejects_file_away(tmp_path):
    out = tmp_path / "records.jsonl"
    ingest(GENERIC, "jsonl", out)
    assert (tmp_path / "records.rejects.jsonl").exists()
    ingest(write_lines(tmp_path / "in.jsonl", [good("a")]), "jsonl", out)
    assert names(tmp_path) == [
        "in.jsonl", "records.ingest-summary.json", "records.jsonl"]


def test_each_records_file_has_its_own_summary(tmp_path):
    one = write_lines(tmp_path / "1.in", [good("a")])
    two = write_lines(tmp_path / "2.in", [good("a"), good("b")])
    ingest(one, "jsonl", tmp_path / "one.jsonl")
    ingest(two, "jsonl", tmp_path / "two.jsonl")
    assert read_summary(tmp_path / "one.jsonl")["records_written"] == 1
    assert read_summary(tmp_path / "two.jsonl")["records_written"] == 2
    assert read_summary(tmp_path / "one.json") is None  # same stem, other file


def test_old_summary_name_only_for_the_file_it_names(tmp_path):
    (tmp_path / "ingest-summary.json").write_text(
        json.dumps({"out_path": "somewhere/records.jsonl", "lines_read": 3}))
    assert read_summary(tmp_path / "records.jsonl")["lines_read"] == 3
    assert read_summary(tmp_path / "other.jsonl") is None


def test_folder_input_skips_the_files_of_ingest(tmp_path):
    folder = tmp_path / "in"
    folder.mkdir()
    write_lines(folder / "a.jsonl", [good("a")])
    for name in ("x.rejects.jsonl", "x.ingest-summary.json", "ingest-summary.json"):
        write_lines(folder / name, ["not a record"])
    result = ingest(folder, "jsonl", tmp_path / "records.jsonl")
    assert (result.records_written, result.rejected) == (1, 0)


def old_run(tmp_path):
    """A records file with rejects, a summary and a summary of the old name."""
    folder = tmp_path / "out"
    out = folder / "records.jsonl"
    ingest(GENERIC, "jsonl", out)
    (folder / "ingest-summary.json").write_text(
        json.dumps({"out_path": str(out), "rejected": 9}))
    return folder, out


def fail_on(monkeypatch, name, error):
    real = ingest_module._Staged.commit

    def commit(self):
        if self.dest.name == name:
            raise error
        real(self)

    monkeypatch.setattr(ingest_module._Staged, "commit", commit)


@pytest.mark.parametrize("bad, name", [
    ([], "records.jsonl"),
    (["nope"], "records.jsonl"),
    (["nope"], "records.rejects.jsonl"),
])
def test_a_failure_before_the_records_file_puts_all_back(
        tmp_path, monkeypatch, bad, name):
    folder, out = old_run(tmp_path)
    before = snapshot(folder)
    src = write_lines(tmp_path / "in.jsonl", [good("a"), *bad])
    fail_on(monkeypatch, name, OSError(28, "No space left on device"))
    with pytest.raises(OSError) as exc:
        ingest(src, "jsonl", out)
    assert exc.value.strerror == "No space left on device. Nothing has changed."
    assert Path(exc.value.filename).name == name
    assert snapshot(folder) == before


def test_a_stop_before_the_records_file_puts_all_back(tmp_path, monkeypatch):
    folder, out = old_run(tmp_path)
    before = snapshot(folder)
    fail_on(monkeypatch, "records.jsonl", KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        ingest(write_lines(tmp_path / "in.jsonl", [good("a"), "no"]), "jsonl", out)
    assert snapshot(folder) == before


def test_after_the_records_file_no_old_summary_is_left(tmp_path, monkeypatch):
    folder, out = old_run(tmp_path)
    fail_on(monkeypatch, "records.ingest-summary.json",
            OSError(28, "No space left on device"))
    with pytest.raises(OSError) as exc:
        ingest(write_lines(tmp_path / "in.jsonl", [good("new")]), "jsonl", out)
    assert Path(exc.value.filename).name == "records.ingest-summary.json"
    assert "records file was replaced and its counts are not known" in exc.value.strerror
    assert names(folder) == ["records.jsonl"]
    assert '"new"' in out.read_text()
    assert read_summary(out) is None


def test_side_files_of_another_records_file_are_not_taken(tmp_path):
    src = write_lines(tmp_path / "in.jsonl", [good("a")])
    ingest(src, "jsonl", tmp_path / "records.json")
    before = snapshot(tmp_path)
    with pytest.raises(IngestError, match=r"counts of .*records\.json,"):
        ingest(tmp_path / "in.jsonl", "jsonl", tmp_path / "records.jsonl")
    assert snapshot(tmp_path) == before
    (tmp_path / "records.json").unlink()
    assert ingest(src, "jsonl", tmp_path / "records.jsonl").records_written == 1


@pytest.mark.parametrize("name", [
    "ingest-summary.json", "x.ingest-summary.json", "x.rejects.jsonl",
    "X.REJECTS.JSONL",
])
def test_the_names_of_side_files_are_refused_as_output(tmp_path, name):
    src = write_lines(tmp_path / "in.jsonl", [good("a")])
    with pytest.raises(IngestError, match="kept for the side files"):
        ingest(src, "jsonl", tmp_path / name)
    assert names(tmp_path) == ["in.jsonl"]


@pytest.mark.skipif(sys.platform == "win32", reason="needs ulimit")
def test_a_full_disk_leaves_no_temporary_file(tmp_path):
    lines = [good(str(i)) for i in range(200)] + ["not json " * 20] * 200
    src = write_lines(tmp_path / "in.jsonl", lines)
    done = subprocess.run(
        ["sh", "-c", 'ulimit -f 8; exec "$@"', "sh", sys.executable, "-m",
         "agentspend", "ingest", str(src), "--format", "jsonl",
         "-o", str(tmp_path / "out" / "records.jsonl")],
        capture_output=True, text=True, stdin=subprocess.DEVNULL,
        cwd=Path(__file__).parent.parent,
    )
    assert done.returncode == 2
    assert len(done.stderr.splitlines()) == 1
    assert done.stderr.rstrip().endswith("Nothing has changed.")
    assert names(tmp_path / "out") == []


def test_repeated_keys_and_unknown_fields(tmp_path):
    twice = good("t").replace('"input_tokens": 1,', '"input_tokens": 1, "input_tokens": 2,')
    deep = good("d")[:-1] + ', "extra": [{"a": 1, "a": 2}]}'
    odd = [good(str(i))[:-1] + ', "cache_write_tokns": 5}' for i in range(2)]
    many = good("m")[:-1] + ', "b": 1, "c": 1, "d": 1}'
    src = write_lines(tmp_path / "in.jsonl", [twice, deep, odd[0], many, odd[1]])
    out = tmp_path / "records.jsonl"
    assert ingest(src, "jsonl", out).records_written == 3
    assert [r["reason"] for r in rejects(out)] == [
        "key given twice: input_tokens", "key given twice: a"]
    assert summary_lines(out)[-1] == (
        "unknown_fields: 4 (cache_write_tokns, 2 records; b, 1 record; "
        "c, 1 record; and 1 more)")
    assert len(json.loads(summary_path(out).read_text())["unknown_fields"]) == 4
    ingest(out, "jsonl", tmp_path / "again.jsonl")
    assert "unknown_fields" not in "\n".join(summary_lines(tmp_path / "again.jsonl"))


@pytest.mark.parametrize("fmt", ["openai", "claude"])
def test_a_repeated_key_is_rejected_in_every_format(tmp_path, fmt):
    src = write_lines(tmp_path / "in.jsonl", ['{"usage": {"a": 1, "a": 2}}'])
    with pytest.raises(RejectedLine, match="key given twice: a"):
        list(read_records(src, fmt))


def test_a_folder_run_takes_capital_endings(tmp_path):
    folder = tmp_path / "in"
    folder.mkdir()
    write_lines(folder / "a.JSONL", [good("a")])
    write_lines(folder / "b.JSON", [good("b")])
    assert ingest(folder, "jsonl", tmp_path / "records.jsonl").records_written == 2


def odd(**changes):
    """One good line, with some values changed. None takes a key away."""
    data = dict(
        call_id="c1", ts="2026-11-01T00:00:00Z", agent="a", project="p",
        task_id="t", maker="m", model="x", input_tokens=1, output_tokens=1,
    )
    data.update(changes)
    return json.dumps({k: v for k, v in data.items() if v is not None})


def raw_value(key, text):
    """A good line with the JSON text of one value put in as written."""
    return odd(**{key: "@@"}).replace('"@@"', text)


BOM = "not valid JSON: Unexpected UTF-8 BOM (decode using utf-8-sig)"
HALF = "text holds half of a surrogate pair"
NOT_OBJECT = "not valid JSON: expected a JSON object"
NO_VALUE = "not valid JSON: Expecting value"
EXTRA = "not valid JSON: Extra data"
NO_NAME = "not valid JSON: Expecting property name enclosed in double quotes"
TOO_LONG = "a number is too long to read"
DEEP = "nesting is too deep"
# (line, reason today). None means the line becomes a record.
REASON_LINES = [
    ("this line is not json", NO_VALUE),
    ('{"a":}', NO_VALUE),
    ("﻿" + odd(), BOM),
    ("﻿", BOM),
    (" ﻿" + odd(), NO_VALUE),
    ("\x0c" + odd(), NO_VALUE),
    (odd() + " x", EXTRA),
    (odd() + odd(), EXTRA),
    (odd() + "﻿", EXTRA),
    ("{", NO_NAME),
    ("{'a': 1}", NO_NAME),
    ('"abc', "not valid JSON: Unterminated string starting at"),
    ('{"a": "\t"}', "not valid JSON: Invalid control character at"),
    ('{"a": "\\x"}', "not valid JSON: Invalid \\escape"),
    ('{"a": "\\uZZZZ"}', "not valid JSON: Invalid \\uXXXX escape"),
    ('{"a" 1}', "not valid JSON: Expecting ':' delimiter"),
    ('{"a": 1 "b": 2}', "not valid JSON: Expecting ',' delimiter"),
    ("[1, 2]", NOT_OBJECT),
    ("1", NOT_OBJECT),
    ("null", NOT_OBJECT),
    ('"text"', NOT_OBJECT),
    ("9" * 5000, TOO_LONG),
    (raw_value("input_tokens", "9" * 5000), TOO_LONG),
    ("[" * 100_000, DEEP),
    ('{"a":' * 100_000, DEEP),
    ('{"a": 1, "a": 2}', "key given twice: a"),
    ('{"\\ud800": 1, "\\ud800": 2}', "key given twice:  "),
    ("{}", "missing field: ts"),
    (odd(agent=None), "missing field: agent"),
    (odd(ts="soon"), "bad timestamp: soon"),
    (odd(ts="2026-11-01T00:00:00"), "timestamp has no timezone"),
    (odd(input_tokens=-1), "negative token count"),
    (odd(input_tokens=1.5), "bad value: input_tokens must be an integer"),
    (odd(output_tokens=True), "bad value: output_tokens must be an integer"),
    (raw_value("input_tokens", "NaN"), "bad value: input_tokens must be an integer"),
    (odd(synthetic="yes"), "bad value: synthetic must be true or false"),
    (odd(agent=""), "bad value: agent must be a non-empty string"),
    (odd(call_id=5), "bad value: call_id must be a string"),
    (odd(reported_cost="abc"), "bad value: reported_cost must be a number"),
    (odd(cache_write_1h_tokens=1),
     "bad value: cache_write_1h_tokens needs cache_write_tokens"),
    (raw_value("agent", '"\\ud800"'), HALF),
    (raw_value("agent", '"\\uDFFF"'), HALF),
    (raw_value("call_id", '"a\\udc00b"'), HALF),
    (raw_value("session_id", '"\\ude00\\ud83d"'), HALF),
    (raw_value("agent", '"\\ud83d\\ude00"'), None),
    (raw_value("agent", '"\\\\ud800"'), None),
    (raw_value("agent", '"\\u0041"'), None),
    (odd(note="\ud800"), None),
    ("  " + odd() + "  ", None),
    (odd(call_id=""), None),
]


def test_each_odd_line_keeps_its_reason(tmp_path):
    src = tmp_path / "odd.jsonl"
    # A good line first, so that a byte order mark is never at the file start.
    lines = [odd()] + [line for line, _ in REASON_LINES]
    src.write_bytes("".join(line + "\n" for line in lines).encode("utf-8")
                    + b'{"a": "\xff"}\n')
    got = {}
    records = list(read_records(
        src, on_reject=lambda source, n, reason, raw: got.update({n: reason})
    ))
    want = {n: why for n, (_, why) in enumerate(REASON_LINES, 2) if why is not None}
    want[len(lines) + 1] = "not valid JSON: invalid UTF-8"
    assert len(REASON_LINES) >= 30 and got == want
    assert len(records) == len(lines) + 1 - len(want)
    agents = [r.agent for r in records]
    assert "\U0001F600" in agents and "\\ud800" in agents and "A" in agents


def test_rejects_and_records_come_in_file_order(tmp_path):
    src = tmp_path / "u.jsonl"
    src.write_text("".join(
        ("bad" if n % 50 == 3 else odd(call_id=str(n))) + "\n" for n in range(1, 201)
    ))
    seen = []
    records = read_records(src, on_reject=lambda s, n, reason, raw: seen.append(n))
    next(records)
    assert seen == []  # one record at a time: line 3 is not read yet
    seen.append(1)
    for record in records:
        seen.append(int(record.call_id))
    assert seen == list(range(1, 201))


def test_groups_keep_order_and_raise_after_the_records_before(tmp_path):
    src = tmp_path / "u.jsonl"
    src.write_text("".join(odd(call_id=str(n)) + "\n" for n in range(200)) + "bad\n")
    got = []
    with pytest.raises(RejectedLine) as caught:
        for record in ingest_module.in_groups(read_records(src)):
            got.append(int(record.call_id))
    assert got == list(range(200)) and caught.value.line_no == 201
    for n in (0, 1, 63, 64, 65, 128):
        assert list(ingest_module.in_groups(iter(range(n)))) == list(range(n))

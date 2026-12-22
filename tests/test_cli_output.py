import json
import re

import pytest

from agentspend import cli


@pytest.fixture(scope="module")
def demo(tmp_path_factory, request):
    import contextlib
    import io

    out = tmp_path_factory.mktemp("demo") / "agentspend-demo"
    buf, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        code = cli.main(["demo", "--out", str(out)])
    assert code == 0 and err.getvalue() == ""
    return out, buf.getvalue()


def flat(text):
    return " ".join(text.split())


def test_demo_writes_three_files(demo):
    out, _ = demo
    assert {p.name for p in out.iterdir()} == {
        "records.jsonl", "prices.yaml", "ingest-summary.json"}
    summary = json.loads((out / "ingest-summary.json").read_text())
    assert summary["records_written"] == 4000
    assert summary["duplicates_dropped"] == 1 and summary["missing_call_id"] == 2


def test_demo_lines_fit_72_columns(demo):
    for line in demo[1].splitlines():
        if line.startswith(("Wrote ", "Next: ")):
            continue  # these hold the path the user chose
        assert len(line) <= 72, line


def test_demo_is_ascii_without_dashes(demo):
    text = demo[1]
    assert text.isascii()
    assert "\u2013" not in text and "\u2014" not in text


def test_demo_overview_lines(demo):
    text = demo[1]
    lines = text.splitlines()
    assert lines[0] == "Agent spend report"
    for label in ("Period:         ", "Records:        ", "Total spend:    ",
                  "Cache hit rate: ", "Cost per task:  ", "Newest record:  "):
        assert any(l.startswith(label) for l in lines), label
    assert re.search(r"^Period:         \d{4}-\d\d-\d\d to \d{4}-\d\d-\d\d \(UTC\)$",
                     text, re.M)
    assert re.search(r"^Total spend:    [\d,]+\.\d\d USD \(incomplete: 1 model has no price\)$",
                     text, re.M)
    assert re.search(r"^Cache hit rate: \d+\.\d% \(cache read / \(input \+ cache read "
                     r"\+ cache write\)\)$", text, re.M)
    assert re.search(r"^Cost per task:  \d+\.\d{4} USD \(mean over [\d,]+ fully priced "
                     r"tasks\)$", text, re.M)
    assert re.search(r"^Newest record:  \d{4}-\d\d-\d\d \d\d:\d\d UTC$", text, re.M)


def test_demo_data_checks(demo):
    text = demo[1]
    assert "Data checks" in text.splitlines()
    assert "  missing_call_id: 2" in text
    assert "(counted in totals, cannot be checked for duplicates)" in text
    assert re.search(r"\(demo-x, [\d,]+ records; their cost is not in the total\)", text)
    assert "  duplicates_dropped: 1" in text.splitlines()
    assert "  rejected: 0" in text.splitlines()


def test_demo_by_agent_table(demo):
    lines = demo[1].splitlines()
    assert "Spend by agent (USD)" in lines
    header = next(l for l in lines if l.startswith("  Agent"))
    assert header.split() == ["Agent", "Spend", "Share", "Records"]
    total = next(l for l in lines if l.startswith("  Total "))
    assert total.split()[2:] == ["100.0%", "4,000"]
    rows = [l for l in lines if l.split()[:1] and l.split()[0] in
            {"planner", "reviewer", "triage", "summariser"}]
    assert len(rows) == 4
    spends = [r.split()[1] for r in rows]
    # decimal points line up: every figure has two decimals and the same width
    assert len({len(s.split(".")[1]) for s in spends}) == 1
    assert len({r.index(".") for r in rows}) == 1
    assert all(r.split()[2].endswith("%") for r in rows)


def test_demo_ends_with_synthetic_footer_and_closing_lines(demo):
    out, text = demo
    lines = text.rstrip("\n").splitlines()
    assert lines[-2].startswith("Wrote ") and lines[-1].startswith("Next: ")
    assert lines[-2] == f"Wrote {out / 'records.jsonl'} (4,000 synthetic records)."
    assert lines[-1] == f"Next: agentspend report {out / 'records.jsonl'} --by model"
    footer = flat("\n".join(lines[:-3]))
    assert footer.endswith(
        "Computed from recorded tokens and prices.yaml (checked 2026-12-01). "
        "Not a bill. Every record in this report is synthetic demo data.")


def test_report_by_model_lists_unpriced_first_with_na(demo, capsys):
    out, _ = demo
    assert cli.main(["report", str(out / "records.jsonl"), "--by", "model",
                     "--prices", str(out / "prices.yaml")]) == 0
    lines = capsys.readouterr().out.splitlines()
    rows = lines[lines.index("Spend by model (USD)") + 2:]
    assert rows[0].split()[0] == "demo-x" and rows[0].split()[1] == "n/a"


def test_report_by_day_and_task(demo, capsys):
    out, _ = demo
    ledger, prices = str(out / "records.jsonl"), str(out / "prices.yaml")
    assert cli.main(["report", ledger, "--by", "task", "--limit", "3",
                     "--prices", prices]) == 0
    text = capsys.readouterr().out
    assert re.search(r"^  Other \([\d,]+\) ", text, re.M)
    assert "Cost per task:" in text
    assert cli.main(["report", ledger, "--by", "day", "--since", "2026-10-05",
                     "--until", "2026-10-07", "--prices", prices]) == 0
    text = capsys.readouterr().out
    assert "Period:         2026-10-05 to 2026-10-07 (UTC)" in text
    assert "2026-10-04" not in text and "2026-10-08" not in text


def test_report_without_ingest_summary_says_so(demo, capsys, tmp_path):
    out, _ = demo
    copy = tmp_path / "records.jsonl"
    copy.write_text((out / "records.jsonl").read_text())
    assert cli.main(["report", str(copy), "--prices", str(out / "prices.yaml")]) == 0
    text = flat(capsys.readouterr().out)
    assert ("Ingest summary not found: rejected lines and dropped duplicates "
            "are unknown.") in text
    assert "duplicates_dropped" not in text


def test_known_tiny_cost_is_never_written_as_zero(tmp_path, capsys):
    from agentspend.types import Record
    from agentspend.synth import DEMO_PRICES
    import yaml

    prices = tmp_path / "prices.yaml"
    prices.write_text(yaml.safe_dump(DEMO_PRICES, sort_keys=False))
    tiny = Record(call_id="t", ts="2026-11-05T00:00:00Z", agent="a", project="p",
                  task_id="t1", session_id=None, maker="demo", model="demo-small",
                  input_tokens=1, output_tokens=0, cache_read_tokens=None,
                  cache_write_tokens=None, reported_cost=None)
    ledger = tmp_path / "records.jsonl"
    ledger.write_text(tiny.to_json_line() + "\n")
    assert cli.main(["report", str(ledger), "--by", "agent", "--prices", str(prices)]) == 0
    text = capsys.readouterr().out
    assert "<0.0001" in text
    assert not re.search(r"(?<![\d.])0\.0+(?![\d])", text.replace("<0.0001", ""))


def test_all_unpriced_report_never_shows_zero(demo, capsys):
    out, _ = demo
    assert cli.main(["report", str(out / "records.jsonl"), "--by", "model"]) == 0
    text = capsys.readouterr().out
    assert "0.00" not in text
    assert all(len(l) <= 72 for l in text.splitlines())
    assert "Total spend:    n/a (incomplete: no model has a price." in text
    for model in ("demo-large", "demo-small", "demo-x"):
        assert re.search(rf"^    {model}, [\d,]+ records$", text, re.M)


def test_unknown_format_error_line(capsys, tmp_path):
    code = cli.main(["ingest", str(tmp_path / "u.jsonl"), "--format", "xml",
                     "-o", str(tmp_path / "r.jsonl")])
    assert code == 2
    assert capsys.readouterr().err == (
        'agentspend: error: unknown format "xml". Choose jsonl, openai or claude.\n')

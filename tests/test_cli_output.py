import json
import os
import re

import pytest

from agentspend import cli
from agentspend.synth import generate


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


def test_demo_writes_five_files(demo):
    out, _ = demo
    assert {p.name for p in out.iterdir()} == {
        "records.jsonl", "prices.yaml", "records.ingest-summary.json",
        "budgets.yaml", "dashboard.html"}
    assert (out / "budgets.yaml").read_text().startswith(
        "# Synthetic caps for the demo.\n")
    summary = json.loads((out / "records.ingest-summary.json").read_text())
    assert summary["records_written"] == 4000
    assert summary["duplicates_dropped"] == 1 and summary["missing_call_id"] == 2


def test_demo_lines_fit_72_columns(demo):
    for line in demo[1].splitlines():
        if line.startswith(("Wrote ", "Next: ", "  /", "  --prices /")):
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
    at = next(i for i, line in enumerate(lines) if line.startswith("Next: "))
    lines, command = lines[:at + 1], lines[at:]
    assert lines[-3] == f"Wrote {out / 'records.jsonl'} (4,000 synthetic records)."
    assert lines[-2] == f"Wrote {out / 'dashboard.html'} (open it in a browser)."
    assert " ".join(part.rstrip(" \\").strip() for part in command) == (
        f"Next: agentspend report {out / 'records.jsonl'} "
        f"--prices {out / 'prices.yaml'} --by model")
    footer = flat("\n".join(lines[:-4]))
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


# ---------------------------------------------------------------- budget check

BUDGETS = 'currency: USD\nbudgets:\n  - agent: planner\n    monthly_cap: "50.00"\n'
# One input token of demo-large costs 0.000001.
UNIT_PRICES = (
    "currency: USD\nmodels:\n  - model: demo-large\n    maker: demo\n"
    '    effective_from: "2026-01-01"\n    input_per_m: "1"\n'
    '    output_per_m: "1"\n    cache_read_per_m: "1"\n'
    '    cache_write_per_m: "1"\n    source_url: https://example.com/prices\n'
    '    checked: "2026-12-01"\n'
)


def budget_line(tokens, model="demo-large"):
    from agentspend.types import Record

    return Record(
        call_id=None, ts="2026-12-05T12:00:00Z", agent="planner",
        project="docs-site", task_id="t1", session_id=None, maker="demo",
        model=model, input_tokens=tokens, output_tokens=0, cache_read_tokens=None,
        cache_write_tokens=None, reported_cost=None).to_json_line() + "\n"


@pytest.fixture
def spend(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "budgets.yaml").write_text(BUDGETS)
    (tmp_path / "prices.yaml").write_text(UNIT_PRICES)

    def ask(lines, *extra, who=("--agent", "planner")):
        (tmp_path / "records.jsonl").write_text("".join(lines))
        code = cli.main(["budget", "check", "records.jsonl", *who,
                         "--prices", "prices.yaml", "--month", "2026-12", *extra])
        out = capsys.readouterr()
        return code, out.out, out.err

    return ask


def warning(used):
    return f"agentspend: warning: planner has used {used}% of its cap for 2026-12\n"


def test_budget_allowed_with_an_estimate(spend):
    assert spend([budget_line(41_200_000)], "--estimate", "0.05") == (
        0, "allowed: planner, 2026-12\n"
           "spent 41.20 of 50.00 USD, this call 0.05, left after it 8.75\n",
        warning("82.4"))


def test_budget_allowed_with_no_estimate(spend):
    assert spend([budget_line(41_200_000)]) == (
        0, "allowed: planner, 2026-12\nspent 41.20 of 50.00 USD, left 8.80\n",
        warning("82.4"))


def test_budget_warning_starts_at_80_percent(spend):
    assert spend([budget_line(39_999_999)])[2] == ""
    assert spend([budget_line(40_000_000)])[2] == warning("80.0")


def test_budget_cap_reached(spend):
    assert spend([budget_line(50_000_000)]) == (
        1, "refused: planner, 2026-12\nspent 50.00 of 50.00 USD. The cap is reached.\n",
        warning("100.0"))


def test_budget_would_reach_the_cap(spend):
    assert spend([budget_line(49_980_000)], "--estimate", "0.05") == (
        1, "refused: planner, 2026-12\n"
           "spent 49.98 of 50.00 USD, this call 0.05. It would reach the cap.\n",
        warning("99.9"))


def test_budget_no_cap(spend):
    assert spend([], who=("--project", "other")) == (
        0, "allowed: other, 2026-12\nno cap is set for other\n", "")


def error(message):
    return 2, "", f"agentspend: error: {message}\n"


def test_budget_cannot_decide(spend):
    assert spend([budget_line(1, "demo-x")] * 3) == error(
        "cannot decide: 3 records of planner in 2026-12 have no price (demo-x). "
        "Add a price row.")


def test_budget_bad_line_cannot_decide(spend):
    code, out, err = spend(["nope\n"])
    assert code == 2 and out == "" and err.count("\n") == 1
    assert err.startswith("agentspend: error: cannot decide: records.jsonl: line 1 ")


def test_budget_file_errors(spend, tmp_path):
    assert spend([], "--budgets", "none.yaml") == error(
        "budgets file not found: none.yaml")
    (tmp_path / "budgets.yaml").unlink()
    assert spend([]) == error("budgets file not found: budgets.yaml")
    (tmp_path / "budgets.yaml").write_text("currency: USD\nbudgets: []\nextra: 1\n")
    assert spend([]) == error("budgets file is not usable: unknown key: extra")
    (tmp_path / "budgets.yaml").write_text("currency: EUR\nbudgets: []\n")
    assert spend([]) == error(
        "budgets are in EUR and prices in USD. Use one currency.")


def test_budget_ledger_not_found(spend, capsys):
    assert cli.main(["budget", "check", "gone.jsonl", "--agent", "planner"]) == 2
    out = capsys.readouterr()
    assert (out.out, out.err) == ("", "agentspend: error: ledger not found: gone.jsonl\n")


@pytest.mark.parametrize("bad", ["-1", "abc", "NaN", ""])
def test_budget_bad_estimate(spend, bad):
    assert spend([], "--estimate", bad) == error("--estimate must be zero or more")


@pytest.mark.parametrize("who", [
    (), ("--agent", "a", "--project", "p"), ("--agent", ""),
])
def test_budget_usage_errors(spend, who):
    code, out, err = spend([], who=who)
    assert code == 2 and out == "" and err.startswith("agentspend: error: ")


@pytest.mark.parametrize("failure", [RuntimeError("boom"), BrokenPipeError()])
def test_budget_internal_error_exits_2(spend, monkeypatch, failure):
    def fail(*args, **kwargs):
        raise failure

    monkeypatch.setattr(cli.budget, "load_budgets", fail)
    code, out, _ = spend([])
    assert code == 2 and out == ""


def test_budget_uncertain_cache_write_price(spend, tmp_path):
    from agentspend.types import Record

    (tmp_path / "budgets.yaml").write_text(
        'currency: USD\nbudgets:\n  - agent: writer\n    monthly_cap: "0.60"\n')
    (tmp_path / "prices.yaml").write_text(
        UNIT_PRICES.replace('input_per_m: "1"', 'input_per_m: "4"')
        .replace('output_per_m: "1"', 'output_per_m: "20"')
        .replace('cache_write_per_m: "1"',
                 'cache_write_per_m: "5"\n    cache_write_1h_per_m: "8"'))
    line = Record(
        call_id=None, ts="2026-12-05T12:00:00Z", agent="writer",
        project="docs-site", task_id="t1", session_id=None, maker="demo",
        model="demo-large", input_tokens=1_000, output_tokens=1_000,
        cache_read_tokens=None, cache_write_tokens=100_000,
        reported_cost=None).to_json_line() + "\n"
    assert spend([line], who=("--agent", "writer")) == error(
        "cannot decide: 1 record of writer in 2026-12 does not say which cache "
        "write price applies. Spend is between 0.53 and 0.83 of 0.60 USD.")


def test_report_shows_the_counts_of_its_own_file(capsys, tmp_path):
    line = generate(10)[0].to_json_line() + "\n"
    (tmp_path / "a.in").write_text(line + "not json\n")
    (tmp_path / "b.in").write_text(line)
    for name in ("a", "b"):
        assert cli.main(["ingest", str(tmp_path / f"{name}.in"), "--format", "jsonl",
                         "-o", str(tmp_path / f"{name}.jsonl")]) == 0
    capsys.readouterr()
    assert cli.main(["report", str(tmp_path / "a.jsonl")]) == 0
    assert "  rejected: 1" in capsys.readouterr().out


@pytest.mark.parametrize("flag", ["--agent", "--project"])
def test_budget_name_with_a_blank_is_refused(spend, flag):
    assert spend([], who=(flag, "planner ")) == error(
        f'{flag} has a blank at its start or end: "planner "')


def test_budget_name_in_another_case_cannot_decide(spend):
    assert spend([], who=("--agent", "Planner")) == error(
        'cannot decide: no cap for "Planner", but there is one for "planner". '
        "Use the exact name.")


def test_budget_warns_of_records_under_a_near_name(spend):
    other = budget_line(5).replace('"planner"', '"Planner"')
    code, out, err = spend([budget_line(1_000_000), other])
    assert code == 0 and out.startswith("allowed: planner")
    assert err == ('agentspend: warning: 1 record of 2026-12 under "Planner" is '
                   'not counted for "planner"\n')


TWO_WRITE_PRICES = UNIT_PRICES.replace(
    'cache_write_per_m: "1"',
    'cache_write_per_m: "1"\n    cache_write_1h_per_m: "2"')


def unsplit_line(tokens):
    data = json.loads(budget_line(tokens))
    data["cache_write_tokens"] = 1_000_000
    return json.dumps(data) + "\n"


def test_budget_refusal_warns_with_the_figure_of_its_line(spend, tmp_path):
    (tmp_path / "prices.yaml").write_text(TWO_WRITE_PRICES)
    code, out, err = spend([unsplit_line(50_000_000)])
    assert code == 1 and "spent 51.00 of 50.00 USD" in out
    assert err == warning("102.0")


def test_budget_higher_spend_plus_estimate_at_the_cap_cannot_decide(spend, tmp_path):
    (tmp_path / "prices.yaml").write_text(TWO_WRITE_PRICES)
    code, out, err = spend([unsplit_line(46_000_000)], "--estimate", "2")
    assert (code, out) == (2, "")
    assert "Spend is between 47.00 and 48.00 of 50.00 USD, this call 2.00." in err


def test_rejected_lines_show_in_the_total_and_in_a_check(spend, capsys, tmp_path):
    (tmp_path / "in.jsonl").write_text(budget_line(1_000_000) + "not json\n")
    assert cli.main(["ingest", "in.jsonl", "--format", "jsonl", "-o", "out.jsonl",
                     "--prices", "prices.yaml"]) == 0
    capsys.readouterr()
    assert cli.main(["report", "out.jsonl", "--prices", "prices.yaml"]) == 0
    assert ("Total spend:    1.00 USD (incomplete: 1 line was rejected)\n"
            in capsys.readouterr().out)
    assert cli.main(["budget", "check", "out.jsonl", "--agent", "planner",
                     "--prices", "prices.yaml", "--month", "2026-12"]) == 0
    got = capsys.readouterr()
    assert got.out.startswith("allowed: planner")
    assert got.err == ("agentspend: warning: 1 line was rejected at ingest and is "
                       "not counted. See out.rejects.jsonl\n")


def files(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir()}


def test_demo_page_is_that_of_the_html_command(demo, tmp_path, capsys):
    out, _ = demo
    page = tmp_path / "page.html"
    assert cli.main([
        "html", str(out / "records.jsonl"), "--prices", str(out / "prices.yaml"),
        "--budgets", str(out / "budgets.yaml"), "--as-of", "2026-11-30T09:00:00Z",
        "-o", str(page),
    ]) == 0
    assert page.read_bytes() == (out / "dashboard.html").read_bytes()


def test_demo_runs_again_over_its_own_folder(tmp_path, capsys):
    out = tmp_path / "d"
    assert cli.main(["demo", "--out", str(out)]) == 0
    first, said = files(out), capsys.readouterr().out
    assert cli.main(["demo", "--out", str(out)]) == 0
    assert files(out) == first and capsys.readouterr().out == said
    # A folder of the last version has no caps and no page.
    (out / "budgets.yaml").unlink()
    (out / "dashboard.html").unlink()
    assert cli.main(["demo", "--out", str(out)]) == 0
    assert files(out) == first




DEMO_NAMES = (
    "records.jsonl", "records.ingest-summary.json", "prices.yaml", "budgets.yaml",
    "dashboard.html",
)


@pytest.fixture
def small_demo(monkeypatch):
    monkeypatch.setattr(cli, "DEMO_CALLS", 200)


def snapshot(folder):
    """Every name under folder with its kind and bytes."""
    found = {}
    for path in sorted(folder.rglob("*")):
        key = path.relative_to(folder).as_posix()
        if path.is_symlink():
            found[key] = ("link", os.readlink(path))
        elif path.is_dir():
            found[key] = ("folder", None)
        else:
            found[key] = ("file", path.read_bytes())
    return found


def refusal(path):
    return (f"agentspend: error: {path} is not the file this demo writes. "
            "Give --out another folder.\n")


@pytest.mark.parametrize("kind", ["file", "link", "folder"])
@pytest.mark.parametrize("name", [*DEMO_NAMES, "records.rejects.jsonl"])
def test_demo_writes_over_nobody(tmp_path, capsys, small_demo, name, kind):
    good, out = tmp_path / "good", tmp_path / "out"
    assert cli.main(["demo", "--out", str(good)]) == 0
    out.mkdir()
    (out / "notes.txt").write_text("other\n")
    if kind == "file":
        (out / name).write_text("mine\n")
    elif kind == "folder":
        (out / name).mkdir()
    else:
        # A link to the very bytes the demo writes stops it too.
        source = good / name if name in DEMO_NAMES else good / "records.jsonl"
        (out / name).symlink_to(source)
    before, kept = snapshot(out), snapshot(good)
    capsys.readouterr()
    assert cli.main(["demo", "--out", str(out)]) == 2
    said = capsys.readouterr()
    assert said.out == "" and said.err == refusal(out / name)
    assert snapshot(out) == before and snapshot(good) == kept


def test_demo_into_a_missing_empty_used_or_own_folder(tmp_path, capsys, small_demo):
    missing, empty, used = tmp_path / "a" / "b", tmp_path / "empty", tmp_path / "used"
    empty.mkdir()
    used.mkdir()
    (used / "notes.txt").write_text("other\n")
    for out in (missing, empty, used):
        assert cli.main(["demo", "--out", str(out)]) == 0
        first, said = snapshot(out), capsys.readouterr().out
        assert set(DEMO_NAMES) <= set(first) and "demo-source.jsonl" not in first
        summary = json.loads((out / "records.ingest-summary.json").read_text())
        assert summary["out_path"] == str(out / "records.jsonl")
        assert summary["source"] == str(out / "demo-source.jsonl")
        assert cli.main(["demo", "--out", str(out)]) == 0
        assert snapshot(out) == first and capsys.readouterr().out == said
    assert (used / "notes.txt").read_text() == "other\n"


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0,
                    reason="needs a folder that cannot be written")
def test_demo_names_the_file_it_cannot_write(tmp_path, capsys, small_demo, monkeypatch):
    monkeypatch.chdir(tmp_path)
    out = tmp_path / "ro"
    out.mkdir(mode=0o500)
    assert cli.main(["demo", "--out", "ro"]) == 2
    said = capsys.readouterr()
    assert said.out == "" and said.err == (
        "agentspend: error: cannot write ro/records.jsonl: Permission denied\n")
    assert not list(out.iterdir())


def test_demo_summary_may_differ_in_its_paths_only(tmp_path, capsys, small_demo):
    assert cli.main(["demo", "--out", str(tmp_path)]) == 0
    said = capsys.readouterr().out
    file = tmp_path / "records.ingest-summary.json"
    data = json.loads(file.read_text())
    moved = dict(data, source="/old/demo-source.jsonl", out_path="/old/records.jsonl")
    file.write_bytes(cli._summary_bytes(moved))
    before = snapshot(tmp_path)
    assert cli.main(["demo", "--out", str(tmp_path)]) == 0
    assert snapshot(tmp_path) == before and capsys.readouterr().out == said
    for other in (cli._summary_bytes(dict(data, rejected=1)),
                  json.dumps(data).encode()):
        file.write_bytes(other)
        before = snapshot(tmp_path)
        assert cli.main(["demo", "--out", str(tmp_path)]) == 2
        assert capsys.readouterr().err == refusal(file)
        assert snapshot(tmp_path) == before


@pytest.mark.parametrize("step", ["ingest", "_write_page"])
def test_demo_stopped_while_making_leaves_the_folder(
        tmp_path, capsys, small_demo, monkeypatch, step):
    def stop(*args, **kwargs):
        raise cli._Stopped(2)

    monkeypatch.setattr(cli, step, stop)
    used = tmp_path / "used"
    used.mkdir()
    (used / "notes.txt").write_text("other\n")
    for out in (used, tmp_path / "missing"):
        assert cli.main(["demo", "--out", str(out)]) == 130
    assert snapshot(tmp_path) == {
        "used": ("folder", None), "used/notes.txt": ("file", b"other\n"),
    }


@pytest.mark.parametrize("given", [True, False])
def test_html_writes_over_no_file_of_somebody(
        tmp_path, capsys, small_demo, monkeypatch, given):
    out = tmp_path / "d"
    assert cli.main(["demo", "--out", str(out)]) == 0
    monkeypatch.chdir(tmp_path)
    name = "mine.html" if given else "agentspend-2026-11-30.html"
    argv = ["html", str(out / "records.jsonl"), "--as-of", "2026-11-30T09:00:00Z"]
    argv += ["-o", name] if given else []
    page = tmp_path / name
    for own in (b"mine\n", b"<!doctype html>\n<title>My page</title>\n",
                b" " * 2000 + b"<title>Agent spend"):
        page.write_bytes(own)
        capsys.readouterr()
        assert cli.main(argv) == 2
        assert capsys.readouterr().err == (
            f"agentspend: error: {name} exists and is not a page of agentspend. "
            "Choose another name.\n")
        assert page.read_bytes() == own
    page.write_bytes(b"")
    assert cli.main(argv) == 0
    assert cli.main(argv) == 0
    assert page.read_bytes().startswith(b"<!doctype html>")

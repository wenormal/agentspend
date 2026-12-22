import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from agentspend import bench, cli
from agentspend import ingest as ingest_module
from agentspend.synth import generate

ROOT = Path(__file__).resolve().parent.parent


def run(capsys, *argv):
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_missing_ledger_exits_2(capsys, tmp_path):
    code, out, err = run(capsys, "report", str(tmp_path / "nope.jsonl"))
    assert code == 2 and out == ""
    assert err.startswith("agentspend: error: ledger not found: ")
    assert err.count("\n") == 1


def test_empty_ledger_exits_0(capsys, tmp_path):
    ledger = tmp_path / "records.jsonl"
    ledger.write_text("")
    code, out, err = run(capsys, "report", str(ledger))
    assert code == 0 and err == ""
    assert "No records in records.jsonl. Totals are unknown, not zero." in out
    assert "Not a bill." in out


def test_bad_flag_exits_2(capsys):
    code, out, err = run(capsys, "report", "x.jsonl", "--colour")
    assert code == 2 and out == ""
    assert err.startswith("agentspend: error: ")
    assert "Traceback" not in err


def test_no_command_exits_2(capsys):
    code, _, err = run(capsys)
    assert code == 2 and err.startswith("agentspend: error: ")


@pytest.mark.parametrize("flag", ["--since", "--until"])
@pytest.mark.parametrize("bad", ["2026-13-01", "yesterday", "2026-1-5"])
def test_bad_date_exits_2(capsys, tmp_path, flag, bad):
    ledger = tmp_path / "records.jsonl"
    ledger.write_text("")
    code, _, err = run(capsys, "report", str(ledger), flag, bad)
    assert code == 2
    assert err == f'agentspend: error: bad date "{bad}". Use YYYY-MM-DD.\n'


def test_bad_by_exits_2(capsys, tmp_path):
    ledger = tmp_path / "records.jsonl"
    ledger.write_text("")
    code, _, err = run(capsys, "report", str(ledger), "--by", "colour")
    assert code == 2
    assert err == ("agentspend: error: --by must be one of "
                   "agent, project, model, day, task\n")


def test_since_after_until_exits_2(capsys, tmp_path):
    ledger = tmp_path / "records.jsonl"
    ledger.write_text("")
    code, _, err = run(capsys, "report", str(ledger),
                       "--since", "2026-12-05", "--until", "2026-12-01")
    assert code == 2 and err.startswith("agentspend: error: --since is after --until")


def test_missing_price_file_exits_2(capsys, tmp_path):
    ledger = tmp_path / "records.jsonl"
    ledger.write_text("")
    missing = tmp_path / "no-prices.yaml"
    code, _, err = run(capsys, "report", str(ledger), "--prices", str(missing))
    assert code == 2
    assert err == f"agentspend: error: price file not found: {missing}\n"


def test_ingest_errors(capsys, tmp_path):
    code, _, err = run(capsys, "ingest", str(tmp_path / "gone"), "--format", "jsonl",
                       "-o", str(tmp_path / "r.jsonl"))
    assert code == 2 and err.startswith("agentspend: error: input not found: ")
    src = tmp_path / "u.jsonl"
    src.write_text("")
    code, _, err = run(capsys, "ingest", str(src), "--format", "xml",
                       "-o", str(tmp_path / "r.jsonl"))
    assert code == 2
    assert err == 'agentspend: error: unknown format "xml". Choose jsonl, openai or claude.\n'


def test_ingest_cannot_write(capsys, tmp_path):
    src = tmp_path / "u.jsonl"
    src.write_text(generate(10)[0].to_json_line() + "\n")
    blocker = tmp_path / "file"
    blocker.write_text("x")
    code, _, err = run(capsys, "ingest", str(src), "--format", "jsonl",
                       "-o", str(blocker / "r.jsonl"))
    assert code == 2 and err.startswith("agentspend: error: cannot write ")


def test_ingest_then_report_end_to_end(capsys, tmp_path):
    src = tmp_path / "u.jsonl"
    recs = generate(40)
    src.write_text("".join(r.to_json_line() + "\n" for r in recs) + "not json\n")
    out = tmp_path / "records.jsonl"
    code, text, err = run(capsys, "ingest", str(src), "--format", "jsonl", "-o", str(out))
    assert code == 0 and err == ""
    assert text.startswith("agentspend ingest: ")
    assert "rejected: 1 (see records.rejects.jsonl)" in text
    assert "unpriced_models: " in text
    code, text, _ = run(capsys, "report", str(out), "--by", "model")
    assert code == 0
    # the packaged price file has no row for these demo models, nothing is zero
    assert "no model has a price" in " ".join(text.split())
    assert "Spend by model (USD)" in text
    summary = json.loads((tmp_path / "records.ingest-summary.json").read_text())
    assert summary["rejected"] == 1


def test_version_and_help(capsys):
    assert cli.main(["--version"]) == 0
    assert capsys.readouterr().out == "agentspend 0.3.0\n"
    assert cli.main(["--help"]) == 0
    help_text = capsys.readouterr().out
    assert "ingest" in help_text and "report" in help_text and "demo" in help_text


def test_module_entry_point(tmp_path):
    proc = subprocess.run(
        [sys.executable, "-m", "agentspend", "--version"],
        cwd=ROOT, capture_output=True, text=True,
        env={"PYTHONPATH": str(ROOT), "PATH": ""},
    )
    assert proc.returncode == 0 and proc.stdout == "agentspend 0.3.0\n"


def one_record(path):
    path.write_text(generate(10)[0].to_json_line() + "\n")
    return path


def test_unclean_records_file_gives_a_command_for_another_name(capsys, tmp_path):
    path = one_record(tmp_path / "my records.jsonl")
    path.write_text(path.read_text() + "not json\n")
    code, _, err = run(capsys, "report", str(path))
    assert code == 2 and err.count("\n") == 1
    out = tmp_path / "my records-clean.jsonl"
    assert f"agentspend ingest '{path}' --format jsonl -o '{out}'\n" in err
    code, _, _ = run(capsys, "ingest", str(path), "--format", "jsonl", "-o", str(out))
    assert code == 0 and run(capsys, "report", str(out))[0] == 0


@pytest.mark.parametrize("onto_itself", [True, False])
def test_ingest_errors_exit_2_with_one_line(capsys, tmp_path, onto_itself):
    src = tmp_path / "in.jsonl"
    src.write_text("")
    out = src if onto_itself else tmp_path / "records.jsonl"
    code, text, err = run(capsys, "ingest", str(src), "--format", "jsonl",
                          "-o", str(out))
    assert code == 2 and text == ""
    assert err.startswith("agentspend: error: ") and err.count("\n") == 1
    assert ("Choose another place." if onto_itself else "was not made.") in err


def test_unexpected_ingest_error_exits_2(capsys, tmp_path, monkeypatch):
    def boom(*a, **kw):
        raise RuntimeError("boom")

    monkeypatch.setattr(cli, "ingest", boom)
    src = one_record(tmp_path / "in.jsonl")
    code, _, err = run(capsys, "ingest", str(src), "--format", "jsonl",
                       "-o", str(tmp_path / "records.jsonl"))
    assert code == 2 and "internal error: RuntimeError: boom" in err


@pytest.mark.skipif(sys.platform == "win32", reason="needs SIGHUP")
@pytest.mark.parametrize("name", ["SIGINT", "SIGTERM", "SIGHUP"])
def test_stopped_ingest_takes_its_temporary_files_away(
        capsys, tmp_path, monkeypatch, name):
    number = getattr(signal, name)
    src = one_record(tmp_path / "in.jsonl")
    out = tmp_path / "records.jsonl"
    out.write_text("old\n")
    real = ingest_module._Staged.write

    def stop_after_write(self, text):
        real(self, text)
        os.kill(os.getpid(), number)

    monkeypatch.setattr(ingest_module._Staged, "write", stop_after_write)
    code, _, err = run(capsys, "ingest", str(src), "--format", "jsonl", "-o", str(out))
    assert code == 128 + number
    assert err == "agentspend: stopped\n"
    assert out.read_text() == "old\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["in.jsonl", "records.jsonl"]


def test_demo_leaves_a_source_file_that_is_not_its_own(capsys, tmp_path):
    (tmp_path / "demo-source.jsonl").write_text("mine\n")
    code, _, err = run(capsys, "demo", "--out", str(tmp_path))
    assert code == 0 and err == ""
    assert (tmp_path / "demo-source.jsonl").read_text() == "mine\n"


def test_bench_help_says_lines(capsys):
    assert bench.main(["--help"]) == 0
    said = " ".join(capsys.readouterr().out.split())
    assert "lines, 1000 to 10000000 (default: 100000)" in said


def test_help_of_demo_and_stale_after(capsys):
    assert cli.main(["--help"]) == 0
    assert ("write synthetic data, print its report and write its page"
            in " ".join(capsys.readouterr().out.split()))
    assert cli.main(["html", "--help"]) == 0
    assert ("warn when the newest record is more than this many days old (default: 7)"
            in " ".join(capsys.readouterr().out.split()))

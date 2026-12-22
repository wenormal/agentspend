import getpass
import json
import os
import platform
import re
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from agentspend import bench, cli

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(not hasattr(os, "wait4"), reason="needs os.wait4")
LAST = "Totals equal; 1,000 lines = 999 records + 1 duplicate"


def command(temp, *args):
    env = {**os.environ, "TMPDIR": str(temp)}
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT), env.get("PYTHONPATH", "")])
    return subprocess.run(
        [sys.executable, "-m", "agentspend.bench", *args], cwd=ROOT, env=env,
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120,
    )


@pytest.fixture
def temp(tmp_path, monkeypatch):
    """The folder that temporary folders are made in."""
    folder = tmp_path / "temp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    monkeypatch.chdir(ROOT)
    return folder


def test_a_run_of_1000(temp):
    done = command(temp, "1000")
    assert done.returncode == 0 and done.stderr == ""
    lines = done.stdout.splitlines()
    assert max(map(len, lines)) <= 72
    assert lines[0] == (f"N = 1,000, Python {platform.python_version()}, "
                        f"{platform.system()} {platform.machine()}")
    assert lines[1].split() == ["step", "wall", "s", "CPU", "s", "peak", "MB"]
    for line, step in zip(lines[2:5], ("ingest", "report", "html")):
        name, wall, cpu, peak = line.split()
        assert name == step and float(wall) > 0 and float(cpu) > 0
        assert 5 < float(peak) < 2000
    for line, label in zip(lines[5:8], ("usage file", "records file", "page")):
        assert re.fullmatch(label + r" +[0-9]+[.][0-9]{2} MB", line)
    assert lines[8:] == [LAST]
    assert list(temp.iterdir()) == []
    assert "/" not in done.stdout and str(ROOT) not in done.stdout
    assert getpass.getuser() not in done.stdout
    assert not platform.node() or platform.node() not in done.stdout


def test_folder_keeps_the_files(temp, tmp_path):
    folder = tmp_path / "kept"
    folder.mkdir()
    done = command(temp, "1000", "--folder", str(folder))
    assert done.returncode == 0 and done.stdout.splitlines()[-1] == LAST
    assert str(tmp_path) not in done.stdout
    assert sorted(p.name for p in folder.iterdir()) == sorted([
        "usage.jsonl", "prices.yaml", "budgets.yaml", "records.jsonl",
        "records.ingest-summary.json", "page.html", "ingest.txt", "report.txt",
        "html.txt",
    ])
    assert list(temp.iterdir()) == []


def test_blocks_have_their_own_ids(tmp_path, capsys):
    bench._make(tmp_path, bench.BLOCK + 5)
    with open(tmp_path / "usage.jsonl", encoding="utf-8") as handle:
        records = [json.loads(line) for line in handle]
    assert len(records) == bench.BLOCK + 5
    ids = [r["call_id"] for r in records if r["call_id"] is not None]
    assert len(ids) - len(set(ids)) == int(capsys.readouterr().out)
    first, last = records[:bench.BLOCK], records[bench.BLOCK:]
    assert not {r["task_id"] for r in first} & {r["task_id"] for r in last}
    assert not ({r["call_id"] for r in first} - {None}) & {r["call_id"] for r in last}


@pytest.mark.parametrize("n", ["999", "10000001", "1e6", "-5", "many", "9" * 5000])
def test_bad_n(temp, capsys, n):
    assert bench.main([n]) == 2
    out = capsys.readouterr()
    assert out.out == "" and out.err == (
        "agentspend.bench: N must be a whole number from 1000 to 10000000.\n")
    assert list(temp.iterdir()) == []


def test_refused_folders(tmp_path, capsys):
    assert bench.main(["1000", "--folder", str(tmp_path / "none")]) == 2
    assert not (tmp_path / "none").exists()
    (tmp_path / "mine.txt").write_text("mine")
    for folder in (tmp_path, tmp_path / "mine.txt"):
        assert bench.main(["1000", "--folder", str(folder)]) == 2
    assert os.listdir(tmp_path) == ["mine.txt"]
    out = capsys.readouterr()
    assert out.out == "" and str(tmp_path) not in out.err


def test_no_wait4(monkeypatch, capsys):
    monkeypatch.delattr(os, "wait4")
    assert bench.main(["1000"]) == 2
    assert capsys.readouterr().err.count("\n") == 1


def test_a_failed_step(temp, monkeypatch, capsys):
    monkeypatch.setattr(bench, "AS_OF", "never")
    assert bench.main(["1000"]) == 1
    assert capsys.readouterr().err == (
        "agentspend.bench: html failed (exit 2). Try --folder.\n")
    assert list(temp.iterdir()) == []


def test_totals_that_differ(temp, monkeypatch, capsys):
    monkeypatch.setattr(bench, "_PAGE_TOTAL", re.compile("(no) (match)"))
    assert bench.main(["1000"]) == 1
    out = capsys.readouterr()
    assert "Totals equal" not in out.out
    assert out.err == (
        "agentspend.bench: the totals of the report and the page differ.\n")
    assert list(temp.iterdir()) == []


def test_stopped(temp, monkeypatch, capsys):
    def stop(*args):
        raise cli._Stopped(signal.SIGINT)

    monkeypatch.setattr(os, "wait4", stop)
    assert bench.main(["1000"]) == 128 + signal.SIGINT
    assert capsys.readouterr().err == "agentspend.bench: stopped\n"
    assert list(temp.iterdir()) == []

"""Time and memory of a large run on synthetic data.

    python -m agentspend.bench [N] [--folder DIR]

N synthetic usage lines are written, then ingest, report and html each run in
a process of their own. The time and peak memory of each come from os.wait4,
so Windows cannot run this.
"""

from __future__ import annotations

import argparse
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Sequence

from agentspend import cli, synth
from agentspend.fmt import plural
from agentspend.ingest import read_summary

DEFAULT_N, MIN_N, MAX_N = 100_000, 1_000, 10_000_000
BLOCK = 10_000
AS_OF = "2026-11-30T09:00:00Z"
_MB = 1_000_000
_PROG = "agentspend.bench"
# The Total row of the breakdown by agent, in the report and on the page.
_REPORT_TOTAL = re.compile(r"^  Total +(\S+) +\S+% +([0-9,]+)$", re.MULTILINE)
_PAGE_TOTAL = re.compile(
    r'<th scope="row">Total</th><td class="r">([^<]*)</td>'
    r'<td class="r">[^<]*%</td><td class="r">([^<]*)</td>'
)


class _Failed(Exception):
    """A step failed or a figure is wrong. The message is the error line."""


def _make(folder: Path, n: int) -> None:
    """Write the usage file, prices and caps. Print the duplicates made.

    Lines are made and written one block at a time, so memory does not grow
    with n. Each block has its own seed, call ids and task ids.
    """
    import yaml

    duplicates = 0
    with open(folder / "usage.jsonl", "w", encoding="utf-8") as out:
        for block, start in enumerate(range(0, n, BLOCK), start=1):
            size = min(BLOCK, n - start)
            # The generator needs 10 or more, so a tiny last block is cut.
            records = synth.generate(max(size, 10), seed=block)[:size]
            seen: set[str] = set()
            for record in records:
                if record.call_id is not None:
                    record.call_id = f"b{block}-{record.call_id}"
                    duplicates += record.call_id in seen
                    seen.add(record.call_id)
                record.task_id = f"b{block}-{record.task_id}"
                out.write(record.to_json_line() + "\n")
    for name, head, data in (
        ("prices.yaml", cli._DEMO_PRICES_HEAD, synth.DEMO_PRICES),
        ("budgets.yaml", cli._DEMO_BUDGETS_HEAD, synth.DEMO_BUDGETS),
    ):
        text = head + "\n" + yaml.safe_dump(data, sort_keys=False)
        (folder / name).write_text(text, encoding="utf-8")
    print(duplicates)


def _step(folder: Path, name: str, command: list, kept: bool) -> tuple:
    """Run one command in its own process. Its output goes to <name>.txt.

    Return wall seconds, CPU seconds and peak memory in bytes.
    """
    errors = folder / "errors.txt"
    with open(folder / f"{name}.txt", "wb") as out, open(errors, "wb") as err:
        start = time.perf_counter()
        child = subprocess.Popen(
            [sys.executable, "-m", *command],
            stdin=subprocess.DEVNULL, stdout=out, stderr=err,
        )
        try:
            _, status, used = os.wait4(child.pid, 0)
        except BaseException:
            child.kill()
            child.wait()
            raise
        wall = time.perf_counter() - start
    child.returncode = os.waitstatus_to_exitcode(status)
    if child.returncode:
        hint = " See errors.txt." if kept else " Try --folder."
        raise _Failed(f"{name} failed (exit {child.returncode}).{hint}")
    if not errors.stat().st_size:
        errors.unlink()
    # ru_maxrss is in bytes on macOS and in KB on Linux.
    unit = 1 if sys.platform == "darwin" else 1024
    return wall, used.ru_utime + used.ru_stime, used.ru_maxrss * unit


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _bench(folder: Path, n: int, kept: bool) -> None:
    usage, records = folder / "usage.jsonl", folder / "records.jsonl"
    prices, page = folder / "prices.yaml", folder / "page.html"
    print(f"N = {n:,}, Python {platform.python_version()}, "
          f"{platform.system()} {platform.machine()}", flush=True)
    # Made in a process of its own too: on Linux a child's peak memory is
    # never below the peak of the process that started it.
    _step(folder, "make",
          [_PROG, str(n), "--make-into", str(folder)], kept)
    made = int(_read(folder / "make.txt"))
    (folder / "make.txt").unlink()

    steps = (
        ("ingest", ["ingest", str(usage), "--format", "jsonl",
                    "-o", str(records), "--prices", str(prices)]),
        ("report", ["report", str(records), "--by", "agent",
                    "--prices", str(prices)]),
        ("html", ["html", str(records), "-o", str(page),
                  "--prices", str(prices),
                  "--budgets", str(folder / "budgets.yaml"), "--as-of", AS_OF]),
    )
    print(f"{'step':<8}{'wall s':>10}{'CPU s':>10}{'peak MB':>10}", flush=True)
    for name, command in steps:
        wall, cpu, peak = _step(folder, name, ["agentspend", *command], kept)
        print(f"{name:<8}{wall:>10.2f}{cpu:>10.2f}{peak / _MB:>10.1f}", flush=True)
    for label, path in (
        ("usage file", usage), ("records file", records), ("page", page),
    ):
        print(f"{label:<14}{path.stat().st_size / _MB:>10,.2f} MB")

    counts = read_summary(records) or {}
    lines = counts.get("lines_read")
    written = counts.get("records_written")
    dups = counts.get("duplicates_dropped")
    if (lines != n or counts.get("rejected") != 0 or dups != made
            or written != n - made):
        raise _Failed("the counts do not add up.")
    in_report = _REPORT_TOTAL.search(_read(folder / "report.txt"))
    on_page = _PAGE_TOTAL.search(_read(page))
    if (in_report is None or on_page is None
            or in_report.groups() != on_page.groups()
            or in_report[2] != f"{written:,}"):
        raise _Failed("the totals of the report and the page differ.")
    print(f"Totals equal; {plural(lines, 'line', 'lines')} = "
          f"{plural(written, 'record', 'records')} + "
          f"{plural(dups, 'duplicate', 'duplicates')}")


def _error(message: str, code: int) -> int:
    print(f"{_PROG}: {message}", file=sys.stderr)
    return code


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"python -m {_PROG}",
        description="Time and memory of a large run on synthetic data.",
    )
    parser.add_argument("n", nargs="?", default=str(DEFAULT_N), metavar="N",
                        help="records, 1000 to 10000000 (default: 100000)")
    parser.add_argument("--folder", metavar="DIR",
                        help="keep the files in this empty folder")
    parser.add_argument("--make-into", help=argparse.SUPPRESS)
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    if args.make_into is not None:
        _make(Path(args.make_into), int(args.n))
        return 0
    if not hasattr(os, "wait4"):
        return _error("this system has no os.wait4, so it cannot measure.", 2)
    if not re.fullmatch(r"[0-9]{1,8}", args.n) or not MIN_N <= int(args.n) <= MAX_N:
        return _error("N must be a whole number from 1000 to 10000000.", 2)
    n = int(args.n)
    try:
        if args.folder is not None:
            if not os.path.isdir(args.folder):
                return _error("--folder must be a folder that exists.", 2)
            if os.listdir(args.folder):
                return _error("--folder is not empty. Give an empty one.", 2)
        with cli._stop_cleanly():
            if args.folder is not None:
                _bench(Path(args.folder).absolute(), n, kept=True)
            else:
                with tempfile.TemporaryDirectory(prefix="agentspend-bench-") as temp:
                    _bench(Path(temp), n, kept=False)
    except cli._Stopped as exc:
        return _error("stopped", 128 + exc.signum)
    except _Failed as exc:
        return _error(str(exc), 1)
    except OSError as exc:
        return _error(f"cannot run: {exc.strerror or exc}", 1)
    return 0


if __name__ == "__main__":
    sys.exit(main())

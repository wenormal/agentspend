"""Command line: ingest, report, html, demo, budget check.

Results go to stdout. Errors and warnings go to stderr, each line starting
``agentspend:``. Exit codes: 0 ok, 1 a check failed or an internal error,
2 usage or configuration error. A stop signal ends a command with 128 plus its
number.

``ingest`` exits 2 for every error, also when it keeps no record.

``budget check`` differs: 0 allowed, 1 refused, 2 cannot decide, a usage
error or an internal error. See docs/budgets.md.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.resources
import json
import os
import re
import shlex
import signal
import stat
import sys
import tempfile
import threading
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Sequence

from agentspend import __version__, budget, fmt, report
from agentspend.adapters import ADAPTERS
from agentspend.fmt import one_line
from agentspend.money import exact
from agentspend.ingest import (
    OLD_SUMMARY_NAME, IngestError, IngestResult, _own_file, _same, _Staged,
    _temp_beside, in_groups, ingest, read_records, read_summary, summary_lines,
    summary_path,
)
from agentspend.html import render_html
from agentspend.ledger import Ledger
from agentspend.price import (
    PriceFileError, PriceTable, default_prices_path, load_prices,
)
from agentspend.synth import DEMO_BUDGETS, DEMO_PRICES, generate
from agentspend.types import LedgerError, RejectedLine

EXIT_OK, EXIT_CHECK, EXIT_USAGE = 0, 1, 2
EXIT_REFUSED = 1
DEMO_CALLS = 4000
_DEFAULT_BUDGETS_NAME = "budgets.yaml"
_DEFAULT_PRICES_NAME = "prices.yaml"
_NEXT_WIDTH = 60


class CliError(Exception):
    """A failure to report as one error line and an exit code."""

    def __init__(self, message: str, code: int = EXIT_USAGE) -> None:
        super().__init__(message)
        self.code = code


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # type: ignore[override]
        text = message if message.endswith(".") else message + "."
        print(f"agentspend: error: {one_line(text)} Run agentspend --help.", file=sys.stderr)
        raise SystemExit(EXIT_USAGE)


_STALE_AFTER = "7"


def _build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="agentspend",
        description="Read agent usage records, price them, report spend.",
    )
    p.add_argument("--version", action="version", version=f"agentspend {__version__}")
    sub = p.add_subparsers(dest="command", metavar="command", required=True)

    i = sub.add_parser("ingest", help="read usage files into a records file")
    i.add_argument("input", help="a file or a folder of usage files")
    i.add_argument("--format", required=True, help="jsonl, openai or claude")
    i.add_argument("-o", "--out", required=True, metavar="records.jsonl",
                   help="records file to write")
    i.add_argument("--prices", metavar="PATH", help="price file (default: packaged)")

    r = sub.add_parser("report", help="print the spend report")
    r.add_argument("records", help="a records file written by ingest")
    r.add_argument("--by", help="agent, project, model, day or task")
    r.add_argument("--since", metavar="YYYY-MM-DD", help="first day, inclusive, UTC")
    r.add_argument("--until", metavar="YYYY-MM-DD", help="last day, inclusive, UTC")
    r.add_argument("--limit", type=int, metavar="N",
                   help="rows to show; the rest become Other (N). Default 20")
    r.add_argument("--prices", metavar="PATH", help="price file (default: packaged)")

    h = sub.add_parser("html", help="write the report as one HTML page")
    h.add_argument("records", help="a records file written by ingest")
    h.add_argument("-o", "--out", metavar="FILE",
                   help="page to write (default: agentspend-YYYY-MM-DD.html)")
    h.add_argument("--prices", metavar="PATH", help="price file (default: packaged)")
    h.add_argument("--budgets", metavar="PATH", help="budgets file (default: none)")
    h.add_argument("--since", metavar="YYYY-MM-DD", help="first day, inclusive, UTC")
    h.add_argument("--until", metavar="YYYY-MM-DD", help="last day, inclusive, UTC")
    h.add_argument("--as-of", metavar="TIME",
                   help="report time as YYYY-MM-DDTHH:MM:SSZ (default: now)")
    h.add_argument("--stale-after", default=_STALE_AFTER, metavar="DAYS",
                   help="warn when the newest record is more than this many days old "
                        "(default: 7)")

    d = sub.add_parser("demo", help="write synthetic data, print its report and write its page")
    d.add_argument("--out", default="agentspend-demo", metavar="DIR",
                   help="folder to write (default: agentspend-demo)")

    b = sub.add_parser("budget", help="check a monthly spend cap")
    bsub = b.add_subparsers(dest="budget_command", metavar="command", required=True)
    c = bsub.add_parser("check", help="may an agent or project spend a little more")
    c.add_argument("records", help="a records file")
    who = c.add_mutually_exclusive_group(required=True)
    who.add_argument("--agent", metavar="NAME")
    who.add_argument("--project", metavar="NAME")
    c.add_argument("--estimate", default="0", metavar="N",
                   help="expected cost of the next call (default: 0)")
    c.add_argument("--budgets", default=_DEFAULT_BUDGETS_NAME, metavar="PATH",
                   help="budgets file (default: budgets.yaml)")
    c.add_argument("--prices", metavar="PATH", help="price file (default: packaged)")
    c.add_argument("--month", metavar="YYYY-MM", help="UTC month (default: this one)")
    return p


def _load_prices(path: str | None) -> tuple[PriceTable, str]:
    """Load the price file; return it with the name shown in the footer."""
    try:
        if path is None:
            res = importlib.resources.files("agentspend").joinpath(_DEFAULT_PRICES_NAME)
            with importlib.resources.as_file(res) as real:
                return load_prices(real), _DEFAULT_PRICES_NAME
        if not Path(path).is_file():
            raise CliError(f"price file not found: {path}")
        return load_prices(path), Path(path).name
    except PriceFileError as exc:
        raise CliError(f"price file is not usable: {exc}. Fix the file or pass --prices.")


def _parse_date(text: str | None) -> date | None:
    if text is None:
        return None
    try:
        if len(text) != 10:
            raise ValueError
        return date.fromisoformat(text)
    except ValueError:
        raise CliError(f'bad date "{text}". Use YYYY-MM-DD.') from None


def _period(args: argparse.Namespace) -> tuple[date | None, date | None]:
    since, until = _parse_date(args.since), _parse_date(args.until)
    if since and until and since > until:
        raise CliError("--since is after --until. Swap the two dates.")
    return since, until


class _Stopped(BaseException):
    """A stop signal. Not an Exception, so no handler of errors takes it."""

    def __init__(self, signum: int) -> None:
        super().__init__(signum)
        self.signum = signum


@contextlib.contextmanager
def _stop_cleanly():
    """Make stop signals an exception, so ingest can put its files in order.

    A signal that the caller set to be ignored, as nohup does, stays ignored.
    After the first one the rest are ignored until the clean-up is over.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    names = ("SIGINT", "SIGTERM", "SIGHUP")
    caught = [
        getattr(signal, name) for name in names
        if hasattr(signal, name)
        and signal.getsignal(getattr(signal, name)) != signal.SIG_IGN
    ]

    def stop(signum, frame):
        for each in caught:
            signal.signal(each, signal.SIG_IGN)
        raise _Stopped(signum)

    old = {each: signal.signal(each, stop) for each in caught}
    try:
        yield
    finally:
        for each, handler in old.items():
            signal.signal(each, signal.SIG_DFL if handler is None else handler)


def _clean_command(records_path: Path) -> str:
    """The ingest command that writes a clean copy under an unused name."""
    out = records_path.with_name(f"{records_path.stem}-clean.jsonl")
    n = 2
    while out.exists():
        out = records_path.with_name(f"{records_path.stem}-clean-{n}.jsonl")
        n += 1
    return (f"agentspend ingest {shlex.quote(str(records_path))} --format jsonl "
            f"-o {shlex.quote(str(out))}")


def _cmd_ingest(args: argparse.Namespace) -> int:
    if args.format not in ADAPTERS:
        raise CliError(f'unknown format "{args.format}". Choose jsonl, openai or claude.')
    if not Path(args.input).exists():
        raise CliError(f"input not found: {args.input}")
    table, _ = _load_prices(args.prices)
    try:
        ingest(args.input, args.format, args.out, prices=table)
    except IngestError as exc:
        raise CliError(one_line(str(exc))) from None
    except LedgerError as exc:
        raise CliError(f"cannot read input: {exc}. Check the file.", EXIT_USAGE)
    except OSError as exc:
        raise CliError(f"cannot write {exc.filename or args.out}: {exc.strerror or exc}")
    print("\n".join(summary_lines(args.out)))
    return EXIT_OK


def _print_report(
    records_path: Path, by: str, since, until, limit, table: PriceTable, prices_name: str,
    show_table: bool = True,
) -> None:
    with _reading(records_path):
        summary = report.summarize(
            in_groups(read_records(records_path)), by, since, until, table
        )
    lines = report.render(
        summary,
        ledger_name=records_path.name,
        prices_name=prices_name,
        ingest=read_summary(records_path),
        limit=limit,
        show_table=show_table,
    )
    print("\n".join(lines))


@contextlib.contextmanager
def _reading(records_path: Path):
    """Turn what reading a records file can raise into one error line."""
    try:
        yield
    except RejectedLine as exc:
        raise CliError(
            f"{records_path.name} is not a clean records file "
            f"({one_line(str(exc))}). Run ingest with another output name: "
            f"{_clean_command(records_path)}"
        )
    except LedgerError as exc:
        raise CliError(f"cannot read ledger: {exc}. Check the file.")


def _cmd_report(args: argparse.Namespace) -> int:
    path = Path(args.records)
    if not path.is_file():
        raise CliError(f"ledger not found: {args.records}")
    if args.by is not None and args.by not in report.BY_KEYS:
        raise CliError(f"--by must be one of {', '.join(report.BY_KEYS)}")
    since, until = _period(args)
    if args.limit is not None and args.limit < 1:
        raise CliError("--limit must be 1 or more. Pass a whole number such as 10.")
    table, name = _load_prices(args.prices)
    _print_report(path, args.by or "agent", since, until, args.limit, table, name,
                  show_table=args.by is not None)
    return EXIT_OK


def _next_command(records: Path, prices: Path) -> list[str]:
    """The report to run next, in lines a shell takes as one command.

    A line is at most 60 columns unless one path alone is longer.
    """
    words = [shlex.quote(str(records))]
    for flag, value in (("--prices", shlex.quote(str(prices))), ("--by", "model")):
        pair = f"{flag} {value}"
        words += [pair] if len(pair) <= _NEXT_WIDTH - 4 else [flag, value]
    lines = ["Next: agentspend report"]
    for word in words:
        # Two columns are kept for the backslash.
        if len(lines[-1]) + 1 + len(word) <= _NEXT_WIDTH - 2:
            lines[-1] += f" {word}"
        else:
            lines[-1] += " \\"
            lines.append(f"  {word}")
    return lines


_DEMO_AS_OF = "2026-11-30T09:00:00Z"
_DEMO_PRICES_HEAD = "# Synthetic prices for the demo. Not real list prices."
_DEMO_BUDGETS_HEAD = "# Synthetic caps for the demo."
_DEMO_BUDGETS_NAME = "budgets.yaml"
_DEMO_PAGE_NAME = "dashboard.html"
_DEMO_RECORDS_NAME = "records.jsonl"
_DEMO_SUMMARY_NAME = "records.ingest-summary.json"
_DEMO_REJECTS_NAME = "records.rejects.jsonl"
_DEMO_SOURCE_NAME = "demo-source.jsonl"
# Every name the demo writes in its folder, and the path fields of its summary.
_DEMO_NAMES = (
    _DEMO_RECORDS_NAME, _DEMO_SUMMARY_NAME, _DEFAULT_PRICES_NAME,
    _DEMO_BUDGETS_NAME, _DEMO_PAGE_NAME,
)
_SUMMARY_PATHS = ("source", "out_path")


def _make_demo(folder: Path) -> tuple[IngestResult, PriceTable, str]:
    """Write every file of the demo into folder, which is empty."""
    import yaml

    records_path = folder / _DEMO_RECORDS_NAME
    raw = folder / _DEMO_SOURCE_NAME
    prices_path = folder / _DEFAULT_PRICES_NAME
    caps_path = folder / _DEMO_BUDGETS_NAME
    prices_path.write_text(
        _DEMO_PRICES_HEAD + "\n" + yaml.safe_dump(DEMO_PRICES, sort_keys=False),
        encoding="utf-8",
    )
    # One more call than DEMO_CALLS: the generator repeats one call_id,
    # and ingest drops that duplicate, leaving DEMO_CALLS records.
    recs = generate(DEMO_CALLS + 1)
    raw.write_text("".join(r.to_json_line() + "\n" for r in recs), encoding="utf-8")
    table, name = _load_prices(str(prices_path))
    result = ingest(raw, "jsonl", records_path, prices=table)
    caps_path.write_text(
        _DEMO_BUDGETS_HEAD + "\n" + yaml.safe_dump(DEMO_BUDGETS, sort_keys=False),
        encoding="utf-8",
    )
    _write_page(
        records_path, folder / _DEMO_PAGE_NAME, table, name,
        _load_budgets(str(caps_path)), as_of=_as_of(_DEMO_AS_OF), as_of_given=True,
        stale_after=_days(_STALE_AFTER),
    )
    return result, table, name


def _summary_bytes(data: dict) -> bytes:
    """A summary as ingest writes it."""
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    return text.encode("utf-8", "backslashreplace")


def _same_but_paths(old: bytes, new: bytes) -> bool:
    """True when two summaries differ in nothing but their two path fields."""
    try:
        was, now = json.loads(old), json.loads(new)
        if _summary_bytes(was) != old:
            return False
        if not all(isinstance(was[key], str) for key in _SUMMARY_PATHS):
            return False
        was.update((key, now[key]) for key in _SUMMARY_PATHS)
        return _summary_bytes(was) == new
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return False


def _demo_files(made: Path, out: Path) -> list[tuple[Path, bytes]]:
    """The files of the demo that out does not have, each with its bytes.

    CliError when something under one of these names is not what the demo
    writes. A rejects file is never the demo's: its run rejects no line.
    """
    missing = []
    for name in (*_DEMO_NAMES, _DEMO_REJECTS_NAME):
        target = out / name
        data = None if name == _DEMO_REJECTS_NAME else (made / name).read_bytes()
        try:
            mode = os.lstat(target).st_mode
        except FileNotFoundError:
            if data is not None:
                missing.append((target, data))
            continue
        if data is not None and stat.S_ISREG(mode):
            with open(target, "rb") as handle:
                old = handle.read(len(data) + 100_000)
            if old == data or (name == _DEMO_SUMMARY_NAME and _same_but_paths(old, data)):
                continue
        raise CliError(
            f"{target} is not the file this demo writes. Give --out another folder."
        )
    return missing


def _put_files(files: Sequence[tuple[Path, bytes]]) -> None:
    """Write each file beside its place, then rename them all."""
    staged: list[tuple[Path, Path]] = []
    try:
        for target, data in files:
            temp = _temp_beside(target)
            staged.append((temp, target))
            with open(temp, "xb") as handle:
                handle.write(data)
        for temp, target in staged:
            os.replace(temp, target)
    except OSError as exc:
        # The error of the system names the temporary file, not this one.
        raise CliError(f"cannot write {target}: {exc.strerror or exc}") from None
    finally:
        for temp, _ in staged:
            with contextlib.suppress(OSError):
                temp.unlink(missing_ok=True)


def _cmd_demo(args: argparse.Namespace) -> int:
    out = Path(args.out)
    records_path = out / _DEMO_RECORDS_NAME
    with tempfile.TemporaryDirectory(prefix="agentspend-demo-") as temp:
        made = Path(temp)
        try:
            result, table, name = _make_demo(made)
            summary_file = made / _DEMO_SUMMARY_NAME
            summary = json.loads(summary_file.read_text(encoding="utf-8"))
            summary.update(
                source=str(out / _DEMO_SOURCE_NAME), out_path=str(records_path)
            )
            summary_file.write_bytes(_summary_bytes(summary))
            files = _demo_files(made, out)
            out.mkdir(parents=True, exist_ok=True)
            _put_files(files)
        except OSError as exc:
            raise CliError(f"cannot write {exc.filename or out}: {exc.strerror or exc}")
        # From the files just made: those in out read the same.
        _print_report(made / _DEMO_RECORDS_NAME, "agent", None, None, None, table, name)
    print()
    print(f"Wrote {records_path} ({result.records_written:,} synthetic records).")
    print(f"Wrote {out / _DEMO_PAGE_NAME} (open it in a browser).")
    print("\n".join(_next_command(records_path, out / _DEFAULT_PRICES_NAME)))
    return EXIT_OK


def _load_budgets(path: str) -> budget.Budgets:
    if not Path(path).is_file():
        raise CliError(f"budgets file not found: {path}")
    try:
        return budget.load_budgets(path)
    except budget.BudgetFileError as exc:
        raise CliError(f"budgets file is not usable: {exc.reason}") from None


def _as_of(text: str) -> datetime:
    try:
        if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", text, re.ASCII):
            raise ValueError
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        raise CliError(f'bad time "{text}". Use YYYY-MM-DDTHH:MM:SSZ.') from None


def _days(text: str) -> int:
    try:
        if not re.fullmatch(r"[0-9]+", text):
            raise ValueError
        return int(text)
    except ValueError:
        raise CliError("--stale-after must be a whole number of days, 0 or more.") from None


def _check_out(out: Path, records: Path, inputs: Sequence[Path]) -> None:
    """Refuse to write the page over what it is made from or what ingest keeps."""
    real = os.path.realpath(out)
    kept = (
        records, *inputs, summary_path(records),
        records.parent / f"{records.stem}.rejects.jsonl",
        records.parent / OLD_SUMMARY_NAME,
    )
    if (_own_file(out.name) or _own_file(Path(real).name)
            or any(real == os.path.realpath(k) or _same(out, k) for k in kept)):
        raise CliError(f"-o names an input or a file of ingest: {out}. Choose another name.")
    if os.path.exists(out) and not os.path.isfile(out):
        raise CliError(f"cannot write {out}: not a plain file")
    if os.path.exists(out) and not _is_page(out):
        raise CliError(
            f"{out} exists and is not a page of agentspend. Choose another name."
        )


def _is_page(path: Path) -> bool:
    """True for an empty file or a page that this tool wrote."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(2000)
    except OSError as exc:
        raise CliError(f"cannot write {path}: {exc.strerror or exc}") from None
    return not head or (
        head.startswith(b"<!doctype html>") and b"<title>Agent spend" in head
    )


def _write_page(
    records_path: Path, out: Path, table: PriceTable, prices_name: str,
    budgets: budget.Budgets | None, *, as_of: datetime, as_of_given: bool,
    stale_after: int, since: date | None = None, until: date | None = None,
) -> report.Collected:
    """Write the page of a records file to out. Return what was read for it."""
    try:
        with _reading(records_path):
            collected = report.collect(
                in_groups(read_records(records_path)), table, since, until,
                budgets=budgets,
            )
    except budget.CurrencyError as exc:
        raise CliError(str(exc)) from None
    text = render_html(
        collected, prices_name=prices_name,
        ingest=read_summary(records_path), as_of=as_of, as_of_given=as_of_given,
        stale_after=stale_after, budgets_given=budgets is not None,
    )
    page = _Staged(out)
    try:
        page.write(text)
        page.close()
        page.commit()
    except OSError as exc:
        raise CliError(f"cannot write {out}: {exc.strerror or exc}") from None
    finally:
        page.discard()
    return collected


def _cmd_html(args: argparse.Namespace) -> int:
    path = Path(args.records)
    if not path.is_file():
        raise CliError(f"ledger not found: {args.records}")
    since, until = _period(args)
    stale_after = _days(args.stale_after)
    if args.as_of is None:
        as_of = datetime.now(timezone.utc).replace(microsecond=0)
    else:
        as_of = _as_of(args.as_of)
    budgets = None if args.budgets is None else _load_budgets(args.budgets)
    table, prices_name = _load_prices(args.prices)
    out = Path(args.out if args.out is not None
               else f"agentspend-{as_of.date().isoformat()}.html")
    inputs = [Path(args.prices) if args.prices else default_prices_path()]
    if args.budgets is not None:
        inputs.append(Path(args.budgets))
    _check_out(out, path, inputs)
    collected = _write_page(
        path, out, table, prices_name, budgets, as_of=as_of,
        as_of_given=args.as_of is not None, stale_after=stale_after,
        since=since, until=until,
    )
    s = collected.summary("agent")
    held = fmt.plural(s.records, "record", "records")
    if s.ledger_records:
        lo, hi = report.period(s)
        span = f"{lo.isoformat()} to {hi.isoformat()}"
        if not s.records:
            span = report.no_records_in_period(s)[0]
        held += f", {span} UTC"
    print(f"Wrote {one_line(str(out))} ({held}).")
    return EXIT_OK


def _warn(notes: Sequence[str]) -> None:
    for note in notes:
        print(f"agentspend: warning: {note}", file=sys.stderr)


def _check_notes(records_path: Path, answer: budget.Verdict) -> list[str]:
    """What a budget check did not count, one line each."""
    notes = []
    if answer.others:
        notes.append(budget.others_note(answer, lambda t: f'"{one_line(t)}"'))
    summary = read_summary(records_path)
    if summary is not None and not report.readable(summary):
        notes.append(
            "the ingest summary cannot be read: rejected lines and dropped "
            "duplicates are unknown"
        )
    n = report.rejected_lines(summary)
    if n:
        name = summary.get("reject_path") or f"{records_path.stem}.rejects.jsonl"
        notes.append(
            f"{fmt.plural(n, 'line was', 'lines were')} rejected at ingest and "
            f"{'is' if n == 1 else 'are'} not counted. "
            f"See {one_line(Path(str(name)).name)}"
        )
    return notes


@exact
def _percent_used(spent: Decimal, cap: Decimal) -> Decimal | None:
    """The percent of the cap that is used, from the warning mark on."""
    if not budget.at_warning_mark(spent, cap):
        return None
    return budget.percent_used(spent, cap)


def _cmd_budget(args: argparse.Namespace) -> int:
    for flag in ("agent", "project"):
        if getattr(args, flag) == "":
            raise CliError(f"--{flag} needs a name")
        value = getattr(args, flag)
        if value is not None and value != value.strip():
            raise CliError(budget.blank_name(f"--{flag}", value))
    try:
        estimate = budget.parse_estimate(args.estimate)
    except ValueError as exc:
        advice = "" if "zero or more" in str(exc) else ". Give a smaller amount."
        raise CliError(f"--{exc}{advice}") from None
    try:
        month = budget.parse_month(args.month)
    except ValueError as exc:
        raise CliError(str(exc)) from None
    budgets = _load_budgets(args.budgets)
    path = Path(args.records)
    if not path.is_file():
        raise CliError(f"ledger not found: {args.records}")
    table, _ = _load_prices(args.prices)
    try:
        answer = Ledger(path, table, budgets).verdict(
            agent=args.agent, project=args.project, estimate=estimate, month=month
        )
    except budget.CurrencyError as exc:
        raise CliError(str(exc)) from None
    except LedgerError as exc:
        raise CliError(
            one_line(f"cannot decide: {path.name}: {exc.reason}")
        ) from None
    notes = _check_notes(path, answer)
    if answer.allowed is None:
        _warn(notes)
        raise CliError(f"cannot decide: {answer.reason}")
    word = "allowed" if answer.allowed else "refused"
    name = one_line(answer.name)
    print(f"{word}: {name}, {answer.month}\n{answer.reason}")
    if answer.cap is not None:
        # The same figure as the line above: a refusal shows the lower one.
        spent = answer.spent_high if answer.allowed else answer.spent
        used = _percent_used(spent, answer.cap)
        if used is not None:
            _warn([f"{name} has used {used}% of its cap for {answer.month}"])
    _warn(notes)
    return EXIT_OK if answer.allowed else EXIT_REFUSED


def main(argv: Sequence[str] | None = None) -> int:
    try:
        with _stop_cleanly():
            return _run(argv)
    except _Stopped as exc:
        # After a hangup the terminal may be gone.
        with contextlib.suppress(OSError):
            print("agentspend: stopped", file=sys.stderr)
        return 128 + exc.signum


def _run(argv: Sequence[str] | None) -> int:
    args = None
    try:
        args = _build_parser().parse_args(argv)
        handler = {"ingest": _cmd_ingest, "report": _cmd_report, "demo": _cmd_demo,
                   "budget": _cmd_budget, "html": _cmd_html}
        return handler[args.command](args)
    except SystemExit as exc:  # argparse: --help, --version, usage errors
        return exc.code if isinstance(exc.code, int) else EXIT_USAGE
    except CliError as exc:
        print(f"agentspend: error: {one_line(str(exc))}", file=sys.stderr)
        return exc.code
    except BrokenPipeError:
        # A lost answer to a budget check must not read as allowed.
        return EXIT_USAGE if getattr(args, "command", None) == "budget" else EXIT_OK
    except Exception as exc:  # last resort: one line, never a stack trace
        print(one_line(f"agentspend: error: internal error: {type(exc).__name__}: {exc}"),
              file=sys.stderr)
        # For a budget check 1 means refused, and a crash is not a decision.
        failed = getattr(args, "command", None) in ("budget", "ingest")
        return EXIT_USAGE if failed else EXIT_CHECK

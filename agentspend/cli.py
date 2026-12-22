"""Command line: ingest, report, demo.

Results go to stdout. Errors and warnings go to stderr, each line starting
``agentspend:``. Exit codes: 0 ok, 1 a check failed or an internal error,
2 usage or configuration error.
"""

from __future__ import annotations

import argparse
import importlib.resources
import json
import sys
from datetime import date
from pathlib import Path
from typing import Sequence

from agentspend import __version__, report
from agentspend.adapters import ADAPTERS
from agentspend.ingest import SUMMARY_NAME, ingest, read_records, summary_lines
from agentspend.price import PriceFileError, PriceTable, load_prices
from agentspend.synth import DEMO_PRICES, generate
from agentspend.types import LedgerError, RejectedLine

EXIT_OK, EXIT_CHECK, EXIT_USAGE = 0, 1, 2
DEMO_CALLS = 4000
_DEFAULT_PRICES_NAME = "prices.yaml"


class CliError(Exception):
    """A failure to report as one error line and an exit code."""

    def __init__(self, message: str, code: int = EXIT_USAGE) -> None:
        super().__init__(message)
        self.code = code


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # type: ignore[override]
        text = message if message.endswith(".") else message + "."
        print(f"agentspend: error: {text} Run agentspend --help.", file=sys.stderr)
        raise SystemExit(EXIT_USAGE)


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

    d = sub.add_parser("demo", help="write synthetic data and print its report")
    d.add_argument("--out", default="agentspend-demo", metavar="DIR",
                   help="folder to write (default: agentspend-demo)")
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


def _read_ingest_summary(records_path: Path) -> dict | None:
    try:
        data = json.loads((records_path.parent / SUMMARY_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _cmd_ingest(args: argparse.Namespace) -> int:
    if args.format not in ADAPTERS:
        raise CliError(f'unknown format "{args.format}". Choose jsonl, openai or claude.')
    if not Path(args.input).exists():
        raise CliError(f"input not found: {args.input}")
    table, _ = _load_prices(args.prices)
    try:
        ingest(args.input, args.format, args.out,
               priced_models={row.model for row in table.rows})
    except LedgerError as exc:
        raise CliError(f"cannot read input: {exc}. Check the file.", EXIT_USAGE)
    except OSError as exc:
        raise CliError(f"cannot write {args.out}: {exc.strerror or exc}")
    print("\n".join(summary_lines(args.out)))
    return EXIT_OK


def _print_report(
    records_path: Path, by: str, since, until, limit, table: PriceTable, prices_name: str,
    show_table: bool = True,
) -> None:
    try:
        records = list(read_records(records_path))
    except RejectedLine as exc:
        raise CliError(
            f"{records_path.name} is not a clean records file ({exc}). "
            "Run agentspend ingest to make one."
        )
    except LedgerError as exc:
        raise CliError(f"cannot read ledger: {exc}. Check the file.")
    summary = report.summarize(records, by, since, until, table)
    lines = report.render(
        summary,
        ledger_name=records_path.name,
        prices_name=prices_name,
        ingest=_read_ingest_summary(records_path),
        limit=limit,
        show_table=show_table,
    )
    print("\n".join(lines))


def _cmd_report(args: argparse.Namespace) -> int:
    path = Path(args.records)
    if not path.is_file():
        raise CliError(f"ledger not found: {args.records}")
    if args.by is not None and args.by not in report.BY_KEYS:
        raise CliError(f"--by must be one of {', '.join(report.BY_KEYS)}")
    since, until = _parse_date(args.since), _parse_date(args.until)
    if since and until and since > until:
        raise CliError("--since is after --until. Swap the two dates.")
    if args.limit is not None and args.limit < 1:
        raise CliError("--limit must be 1 or more. Pass a whole number such as 10.")
    table, name = _load_prices(args.prices)
    _print_report(path, args.by or "agent", since, until, args.limit, table, name,
                  show_table=args.by is not None)
    return EXIT_OK


def _cmd_demo(args: argparse.Namespace) -> int:
    import yaml

    out = Path(args.out)
    records_path = out / "records.jsonl"
    raw = out / "demo-source.jsonl"
    try:
        out.mkdir(parents=True, exist_ok=True)
        (out / _DEFAULT_PRICES_NAME).write_text(
            "# Synthetic prices for the demo. Not real list prices.\n"
            + yaml.safe_dump(DEMO_PRICES, sort_keys=False),
            encoding="utf-8",
        )
        # One more call than DEMO_CALLS: the generator repeats one call_id,
        # and ingest drops that duplicate, leaving DEMO_CALLS records.
        recs = generate(DEMO_CALLS + 1)
        raw.write_text("".join(r.to_json_line() + "\n" for r in recs), encoding="utf-8")
        table, name = _load_prices(str(out / _DEFAULT_PRICES_NAME))
        result = ingest(raw, "jsonl", records_path,
                        priced_models={row.model for row in table.rows})
    except OSError as exc:
        raise CliError(f"cannot write {out}: {exc.strerror or exc}")
    finally:
        raw.unlink(missing_ok=True)
    _print_report(records_path, "agent", None, None, None, table, name)
    print()
    print(f"Wrote {records_path} ({result.records_written:,} synthetic records).")
    print(f"Next: agentspend report {records_path} --by model")
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = _build_parser().parse_args(argv)
        handler = {"ingest": _cmd_ingest, "report": _cmd_report, "demo": _cmd_demo}
        return handler[args.command](args)
    except SystemExit as exc:  # argparse: --help, --version, usage errors
        return exc.code if isinstance(exc.code, int) else EXIT_USAGE
    except CliError as exc:
        print(f"agentspend: error: {exc}", file=sys.stderr)
        return exc.code
    except BrokenPipeError:
        return EXIT_OK
    except Exception as exc:  # last resort: one line, never a stack trace
        print(f"agentspend: error: internal error: {type(exc).__name__}: {exc}",
              file=sys.stderr)
        return EXIT_CHECK

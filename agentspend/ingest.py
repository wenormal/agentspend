"""Read usage input into a clean ledger of Records.

Input is one file or a folder of files, read one line at a time. A line that
cannot become a Record goes to the rejects file with its line number and a
reason; it never stops the run and is never dropped silently. Duplicates are
dropped on call_id only. A record with no call_id is kept, counted, and never
deduplicated.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable, Iterable, Iterator, Mapping

from agentspend.adapters import ADAPTERS, BadRecord
from agentspend.price import PriceTable
from agentspend.types import (
    IngestResult, LedgerError, PriceError, Record, RejectedLine,
)

SUMMARY_NAME = "ingest-summary.json"
_SUFFIXES = (".jsonl", ".json")
_BOM = b"\xef\xbb\xbf"

RejectHook = Callable[[str, int, str, str], None]


def _list_files(path: Path) -> tuple[list[tuple[Path, str]], bool]:
    """Return ([(file, source name)], is_dir)."""
    if path.is_dir():
        found = sorted(
            p for p in path.rglob("*")
            if p.is_file()
            and p.suffix in _SUFFIXES
            and not p.name.startswith(".")
            and not p.name.endswith(".rejects.jsonl")
        )
        return [(p, p.relative_to(path).as_posix()) for p in found], True
    if path.is_file():
        return [(path, path.name)], False
    raise LedgerError(str(path), "no such file or folder")


def _scan(
    files: Iterable[tuple[Path, str]],
    fmt: str,
    context: Mapping[str, str] | None,
) -> Iterator[tuple[str, int, str, Record | str]]:
    """Yield (source, line_no, raw, Record or reject reason) per non-blank line."""
    adapter = ADAPTERS[fmt]
    for file, source in files:
        try:
            handle = open(file, "rb")
        except OSError as exc:
            raise LedgerError(source, f"cannot read file ({exc.strerror})") from None
        with handle:
            for line_no, chunk in enumerate(handle, start=1):
                if line_no == 1 and chunk.startswith(_BOM):
                    chunk = chunk[len(_BOM):]
                if not chunk.strip():
                    continue
                try:
                    raw = chunk.decode("utf-8").rstrip("\r\n")
                except UnicodeDecodeError:
                    raw = chunk.decode("utf-8", errors="replace").rstrip("\r\n")
                    yield source, line_no, raw, "not valid JSON: invalid UTF-8"
                    continue
                try:
                    obj = json.loads(raw)
                except json.JSONDecodeError as exc:
                    yield source, line_no, raw, f"not valid JSON: {exc.msg}"
                    continue
                try:
                    yield source, line_no, raw, adapter(obj, context)
                except BadRecord as exc:
                    yield source, line_no, raw, str(exc)


def _check_format(path: Path, fmt: str) -> None:
    if fmt not in ADAPTERS:
        known = ", ".join(sorted(ADAPTERS))
        raise LedgerError(str(path), f"unknown format {fmt!r} (known: {known})")


def read_records(
    path: str | Path,
    fmt: str = "jsonl",
    on_reject: RejectHook | None = None,
    context: Mapping[str, str] | None = None,
) -> Iterator[Record]:
    """Stream Records from a file or folder.

    A bad line raises RejectedLine unless on_reject is given; then it is
    passed to on_reject(source, line_no, reason, raw) and reading continues.
    Duplicates are not dropped here; ingest does that.
    """
    path = Path(path)
    _check_format(path, fmt)
    files, _ = _list_files(path)
    for source, line_no, raw, result in _scan(files, fmt, context):
        if isinstance(result, Record):
            yield result
        elif on_reject is None:
            raise RejectedLine(line_no, result)
        else:
            on_reject(source, line_no, result, raw)


def ingest(
    path: str | Path,
    fmt: str,
    out: str | Path,
    priced_models: Iterable[str] | None = None,
    context: Mapping[str, str] | None = None,
    prices: PriceTable | None = None,
) -> IngestResult:
    """Read path, write clean records to out, return the counts.

    Beside out it writes ``<out stem>.rejects.jsonl`` (only when a line was
    rejected) and ``ingest-summary.json``. prices, when given, is the price
    table: a record it cannot price at the record's own time is listed as
    unpriced, as the report does. Without it, priced_models, when given, is
    the set of model names that have a price; records of any other model are
    listed as unpriced. With neither the check is skipped.
    """
    path, out = Path(path), Path(out)
    _check_format(path, fmt)
    files, is_dir = _list_files(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    reject_file = out.parent / f"{out.stem}.rejects.jsonl"

    lines_read = written = rejected = dups = missing = 0
    seen: set[str] = set()
    unpriced_counts: dict[str, int] = {}
    known = None if priced_models is None else set(priced_models)
    out_handle = reject_handle = None
    try:
        for source, line_no, raw, result in _scan(files, fmt, context):
            lines_read += 1
            if not isinstance(result, Record):
                rejected += 1
                if reject_handle is None:
                    reject_handle = open(reject_file, "w", encoding="utf-8")
                reject_handle.write(json.dumps(
                    {"source": source, "line": line_no, "reason": result, "raw": raw},
                    ensure_ascii=False,
                ) + "\n")
                continue
            if result.call_id is None:
                missing += 1
            elif result.call_id in seen:
                dups += 1
                continue
            else:
                seen.add(result.call_id)
            if out_handle is None:
                out_handle = open(out, "w", encoding="utf-8")
            out_handle.write(result.to_json_line() + "\n")
            written += 1
            priced = True
            if prices is not None:
                try:
                    prices.cost(result)
                except PriceError:
                    priced = False
            elif known is not None:
                priced = result.model in known
            if not priced:
                unpriced_counts[result.model] = unpriced_counts.get(result.model, 0) + 1
    finally:
        for handle in (out_handle, reject_handle):
            if handle is not None:
                handle.close()

    result = IngestResult(
        records_written=written,
        rejected=rejected,
        duplicates_dropped=dups,
        missing_call_id=missing,
        out_path=str(out),
        reject_path=str(reject_file) if rejected else None,
    )
    unpriced = None
    if prices is not None or known is not None:
        unpriced = [
            {"model": m, "records": n}
            for m, n in sorted(unpriced_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
    summary = {
        "source": str(path),
        "format": fmt,
        "files": len(files) if is_dir else None,
        "lines_read": lines_read,
        **result.to_dict(),
        "unpriced": unpriced,
    }
    (out.parent / SUMMARY_NAME).write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return result


def _plural(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


def summary_lines(summary: Mapping | str | Path) -> list[str]:
    """The stdout lines of the ingest summary.

    summary is the dict from ingest-summary.json, or the path of that file, or
    of the records file written beside it.
    """
    if not isinstance(summary, Mapping):
        p = Path(summary)
        if p.name != SUMMARY_NAME:
            p = p.parent / SUMMARY_NAME
        try:
            summary = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise LedgerError(str(p), f"cannot read ingest summary ({exc})") from None

    source = summary["source"]
    files = summary.get("files")
    if summary["lines_read"] == 0:
        return [f"agentspend ingest: {source} is empty. No records written."]
    where = f"{files} files, " if files is not None else ""
    if files == 1:
        where = "1 file, "
    lines = [f"agentspend ingest: {source} ({where}format: {summary['format']})"]
    lines.append(f"lines_read: {summary['lines_read']:,}")
    lines.append(f"records_written: {summary['records_written']:,}")
    rejected = summary["rejected"]
    if rejected and summary.get("reject_path"):
        lines.append(
            f"rejected: {rejected:,} (see {Path(summary['reject_path']).name})"
        )
    else:
        lines.append(f"rejected: {rejected:,}")
    dups = summary["duplicates_dropped"]
    lines.append(
        f"duplicates_dropped: {dups:,} (same call_id)" if dups
        else "duplicates_dropped: 0"
    )
    missing = summary["missing_call_id"]
    lines.append(
        f"missing_call_id: {missing:,} (counted in totals, flagged)" if missing
        else "missing_call_id: 0"
    )
    unpriced = summary.get("unpriced")
    if unpriced is None:
        lines.append("unpriced_models: not checked (no price file)")
    elif not unpriced:
        lines.append("unpriced_models: 0")
    else:
        parts = "; ".join(
            f"{u['model']}, {_plural(u['records'], 'record', 'records')}"
            for u in unpriced
        )
        lines.append(f"unpriced_models: {len(unpriced):,} ({parts})")
    return lines

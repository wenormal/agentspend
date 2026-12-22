"""Read usage input into a clean ledger of Records.

Input is one file or a folder of files, read one line at a time. A line that
cannot become a Record goes to the rejects file with its line number and a
reason; it never stops the run and is never dropped silently. Duplicates are
dropped on call_id only. A record with no call_id is kept, counted, and never
deduplicated.

The files ingest writes are whole or not there: each is written under a
temporary name in the output folder and renamed at the end, the summary last.
"""

from __future__ import annotations

import json
import os
import secrets
import stat
from pathlib import Path
from typing import Callable, Iterable, Iterator, Mapping

from agentspend.fmt import one_line
from agentspend.adapters import ADAPTERS, BadRecord
from agentspend.price import PriceTable
from agentspend.types import (
    IngestResult, LedgerError, PriceError, Record, RejectedLine,
)

SUMMARY_SUFFIX = ".ingest-summary.json"
OLD_SUMMARY_NAME = "ingest-summary.json"
_REJECTS_SUFFIX = ".rejects.jsonl"
_SUFFIXES = (".jsonl", ".json")
_BOM = b"\xef\xbb\xbf"

RejectHook = Callable[[str, int, str, str], None]


class IngestError(LedgerError):
    """Ingest will not write, or kept no record. The records file is as it was."""


def summary_path(records: str | Path) -> Path:
    """The summary file that belongs to one records file."""
    records = Path(records)
    return records.parent / f"{records.stem}{SUMMARY_SUFFIX}"


def read_summary(records: str | Path) -> dict | None:
    """The ingest summary of this records file, or None.

    A summary that names another records file is not used. The old name,
    ingest-summary.json, is read under the same rule.
    """
    records = Path(records)
    for candidate in (summary_path(records), records.parent / OLD_SUMMARY_NAME):
        try:
            data = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (isinstance(data, dict) and isinstance(data.get("out_path"), str)
                and Path(data["out_path"]).name == records.name):
            return data
    return None


def _own_file(name: str) -> bool:
    """True for a rejects file or a summary that ingest writes."""
    return name.endswith((_REJECTS_SUFFIX, SUMMARY_SUFFIX)) or name == OLD_SUMMARY_NAME


def _list_files(path: Path) -> tuple[list[tuple[Path, str]], bool]:
    """Return ([(file, source name)], is_dir)."""
    if path.is_dir():
        def unreadable(exc: OSError) -> None:
            raise LedgerError(str(exc.filename), f"cannot read folder ({exc.strerror})")

        found = []
        for root, _, names in os.walk(path, onerror=unreadable):
            for name in names:
                p = Path(root) / name
                if (p.suffix in _SUFFIXES
                        and not name.startswith(".")
                        and not _own_file(name)
                        # A broken link is kept, so that opening it fails aloud.
                        and (p.is_file() or not p.exists())):
                    found.append(p)
        return [(p, p.relative_to(path).as_posix()) for p in sorted(found)], True
    if path.is_file():
        return [(path, path.name)], False
    raise LedgerError(str(path), "no such file or folder")


def _read_line(
    raw: str,
    adapter: Callable[..., Record],
    context: Mapping[str, str] | None,
) -> Record | str:
    """A Record, or the reason this line cannot become one. Never raises."""
    try:
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError as exc:
            return f"not valid JSON: {exc.msg}"
        except ValueError as exc:
            if "integer string conversion" not in str(exc):
                raise
            return "a number is too long to read"
        record = adapter(obj, context)
        # Text with half of a surrogate pair cannot be written as UTF-8.
        record.to_json_line().encode("utf-8")
        return record
    except BadRecord as exc:
        return str(exc).encode("utf-8", "backslashreplace").decode("utf-8")
    except UnicodeEncodeError:
        return "text holds half of a surrogate pair"
    except RecursionError:
        return "nesting is too deep"
    except Exception as exc:  # last net: one odd line never stops the run
        return f"cannot be read ({type(exc).__name__})"


def _scan(
    files: Iterable[tuple[Path, str]],
    fmt: str,
    context: Mapping[str, str] | None,
) -> Iterator[tuple[str, int, str, Record | str]]:
    """Yield (source, line_no, raw, Record or reject reason) per non-blank line."""
    adapter = ADAPTERS[fmt]
    for file, source in files:
        try:
            with open(file, "rb") as handle:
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
                    yield source, line_no, raw, _read_line(raw, adapter, context)
        except OSError as exc:
            raise LedgerError(source, f"cannot read file ({exc.strerror})") from None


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


def _same(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _check_places(
    path: Path,
    is_dir: bool,
    files: list[tuple[Path, str]],
    targets: tuple[Path, ...],
) -> None:
    """Refuse an output that would write over, or into, the input."""
    out = targets[0]
    if is_dir:
        # Where the name stands, and where it leads if it is a link.
        places = (
            Path(os.path.realpath(out.parent)) / out.name,
            Path(os.path.realpath(out)),
        )
        if any(_same(parent, path) for place in places for parent in place.parents):
            raise IngestError(
                str(out),
                f"the output lies inside the input folder {path}. Choose another place.",
            )
    for target in targets:
        if any(_same(target, file) for file, _ in files):
            what = (
                "the output is the input file" if target == out
                else "this run would write over its own input"
            )
            raise IngestError(str(target), f"{what}. Choose another place.")
        if target.exists() and not target.is_file():
            raise IngestError(str(target), "not a plain file. Choose another place.")


class _Staged:
    """A file written under a temporary name and renamed onto its target."""

    def __init__(self, target: Path) -> None:
        self._dest = Path(os.path.realpath(target))  # a link stays a link
        self._temp: Path | None = None
        self._handle = None

    def write(self, text: str) -> None:
        if self._handle is None:
            name = f".{self._dest.name[:80]}.{secrets.token_hex(8)}.tmp"
            temp = self._dest.parent / name
            self._handle = open(temp, "x", encoding="utf-8", errors="backslashreplace")
            self._temp = temp
        self._handle.write(text)

    def close(self) -> None:
        """Put every byte on disk. Call before the first commit."""
        if self._handle is not None and not self._handle.closed:
            self._handle.flush()
            os.fsync(self._handle.fileno())
            self._handle.close()

    def commit(self) -> None:
        if self._temp is None:
            return
        try:
            os.chmod(self._temp, stat.S_IMODE(os.stat(self._dest).st_mode))
        except FileNotFoundError:
            pass
        os.replace(self._temp, self._dest)
        self._temp = None

    def discard(self) -> None:
        """Take the temporary file away, if it was not renamed."""
        try:
            if self._handle is not None:
                self._handle.close()
        finally:
            if self._temp is not None:
                self._temp.unlink(missing_ok=True)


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
    rejected; one left by an earlier run is otherwise removed) and
    ``<out stem>.ingest-summary.json``. If the run ends early, what stood
    there before is untouched.

    Raises IngestError when the output would write over or into the input,
    before anything is read, and when no record was kept; then the rejects
    file is written but the records file and the summary are not.

    prices, when given, is the price table: a record it cannot price at the
    record's own time is listed as unpriced, as the report does. Without it,
    priced_models, when given, is the set of model names that have a price;
    records of any other model are listed as unpriced. With neither the check
    is skipped.
    """
    path, out = Path(path), Path(out)
    _check_format(path, fmt)
    files, is_dir = _list_files(path)
    reject_file = out.parent / f"{out.stem}{_REJECTS_SUFFIX}"
    summary_file = summary_path(out)
    _check_places(path, is_dir, files, (out, reject_file, summary_file))
    out.parent.mkdir(parents=True, exist_ok=True)

    lines_read = written = rejected = dups = missing = 0
    seen: set[str] = set()
    unpriced_counts: dict[str, int] = {}
    known = None if priced_models is None else set(priced_models)
    staged = [_Staged(p) for p in (out, reject_file, summary_file)]
    records_out, rejects_out, summary_out = staged
    try:
        for source, line_no, raw, result in _scan(files, fmt, context):
            lines_read += 1
            if not isinstance(result, Record):
                rejected += 1
                rejects_out.write(json.dumps(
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
            records_out.write(result.to_json_line() + "\n")
            written += 1
            priced = True
            if prices is not None:
                try:
                    prices.cost(result)
                except Exception:  # no price, or one that cannot be worked out
                    priced = False
            elif known is not None:
                priced = result.model in known
            if not priced:
                unpriced_counts[result.model] = unpriced_counts.get(result.model, 0) + 1
        records_out.close()
        rejects_out.close()

        if not written:
            if rejected:
                rejects_out.commit()
            else:
                reject_file.unlink(missing_ok=True)
            see = f" (see {reject_file})" if rejected else ""
            state = "was left as it was" if out.exists() else "was not made"
            raise IngestError(str(path), (
                f"no record was kept: {_plural(lines_read, 'line', 'lines')} read, "
                f"{rejected:,} rejected{see}. The records file {out} {state}."
            ))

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
                for m, n in sorted(
                    unpriced_counts.items(), key=lambda kv: (-kv[1], kv[0])
                )
            ]
        summary = {
            "source": str(path),
            "format": fmt,
            "files": len(files) if is_dir else None,
            "lines_read": lines_read,
            **result.to_dict(),
            "unpriced": unpriced,
        }
        summary_out.write(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
        summary_out.close()

        records_out.commit()
        try:
            if rejected:
                rejects_out.commit()
            else:
                reject_file.unlink(missing_ok=True)
            summary_out.commit()
        except BaseException:
            # The old summary would now speak for another records file.
            summary_file.unlink(missing_ok=True)
            raise
    finally:
        for item in staged:
            item.discard()
    return result


def _plural(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


def summary_lines(summary: Mapping | str | Path) -> list[str]:
    """The stdout lines of the ingest summary.

    summary is the dict from a summary file, or the path of that file, or of
    the records file it belongs to.
    """
    if not isinstance(summary, Mapping):
        p = Path(summary)
        if p.name == OLD_SUMMARY_NAME or p.name.endswith(SUMMARY_SUFFIX):
            try:
                summary = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise LedgerError(str(p), f"cannot read ingest summary ({exc})") from None
        else:
            summary = read_summary(p)
            if summary is None:
                raise LedgerError(str(summary_path(p)), "cannot read ingest summary")

    source = summary["source"]
    files = summary.get("files")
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
    return [one_line(line) for line in lines]

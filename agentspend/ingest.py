"""Read usage input into a clean ledger of Records.

Input is one file or a folder of files, read one line at a time. A line that
cannot become a Record goes to the rejects file with its line number and a
reason; it never stops the run and is never dropped silently. Duplicates are
dropped on call_id only. A record with no call_id is kept, counted, and never
deduplicated.

Each file ingest writes is whole or not there: it is written under a
temporary name in the output folder and renamed at the end. The old rejects
file and summary are moved aside first, so counts never stand beside a records
file of another run. The order is: rejects file, records file, summary.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import stat
from dataclasses import fields
from pathlib import Path
from typing import Callable, Iterable, Iterator, Mapping

from agentspend.adapters import ADAPTERS, BadRecord
from agentspend.filelock import end_of_file
from agentspend.fmt import one_line
from agentspend.price import PriceTable
from agentspend.types import (
    IngestResult, LedgerError, PriceError, Record, RejectedLine,
)

SUMMARY_SUFFIX = ".ingest-summary.json"
OLD_SUMMARY_NAME = "ingest-summary.json"
_REJECTS_SUFFIX = ".rejects.jsonl"
_SUFFIXES = (".jsonl", ".json")
_BOM = b"\xef\xbb\xbf"
_RECORD_KEYS = frozenset(f.name for f in fields(Record))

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
        data = _summary_in(candidate)
        if data is not None and Path(data["out_path"]).name == records.name:
            return data
    return None


def _summary_in(file: Path) -> dict | None:
    """The data in a summary file when it names a records file, else None."""
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    if isinstance(data, dict) and isinstance(data.get("out_path"), str):
        return data
    return None


def _own_file(name: str) -> bool:
    """True for the name of a rejects file or a summary that ingest writes."""
    name = name.lower()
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
                if (p.suffix.lower() in _SUFFIXES
                        and not name.startswith(".")
                        and not _own_file(name)
                        # A broken link is kept, so that opening it fails aloud.
                        and (p.is_file() or not p.exists())):
                    found.append(p)
        return [(p, p.relative_to(path).as_posix()) for p in sorted(found)], True
    if path.is_file():
        return [(path, path.name)], False
    raise LedgerError(str(path), "no such file or folder")


def _no_repeats(pairs: list[tuple[str, object]]) -> dict:
    """One JSON object. A repeated key would silently replace a value."""
    obj: dict = {}
    for key, value in pairs:
        if key in obj:
            raise BadRecord(f"key given twice: {one_line(key)}")
        obj[key] = value
    return obj


# One decoder for every line: json.loads would make a new one each time.
_DECODER = json.JSONDecoder(object_pairs_hook=_no_repeats)
_BOM_REASON = "not valid JSON: Unexpected UTF-8 BOM (decode using utf-8-sig)"


def _read_line(
    raw: str,
    adapter: Callable[..., Record],
    context: Mapping[str, str] | None,
    jsonl: bool,
) -> tuple[Record | str, dict]:
    """A Record, or the reason this line cannot become one. Never raises.

    The second part is the parsed object of a Record.
    """
    try:
        try:
            # json.loads says this about a byte order mark; decode does not.
            if raw.startswith("\ufeff"):
                return _BOM_REASON, {}
            obj = _DECODER.decode(raw)
        except json.JSONDecodeError as exc:
            return f"not valid JSON: {exc.msg}", {}
        except ValueError as exc:
            if "integer string conversion" not in str(exc):
                raise
            return "a number is too long to read", {}
        record = adapter(obj, context)
        # Text with half of a surrogate pair cannot be written as UTF-8.
        # In jsonl it can only come from an escape, so most lines skip this.
        if not jsonl or "\\u" in raw:
            record.to_json_line().encode("utf-8")
        return record, obj
    except BadRecord as exc:
        return str(exc).encode("utf-8", "backslashreplace").decode("utf-8"), {}
    except UnicodeEncodeError:
        return "text holds half of a surrogate pair", {}
    except RecursionError:
        return "nesting is too deep", {}
    except Exception as exc:  # last net: one odd line never stops the run
        return f"cannot be read ({type(exc).__name__})", {}


def _scan(
    files: Iterable[tuple[Path, str]],
    fmt: str,
    context: Mapping[str, str] | None,
) -> Iterator[tuple[str, int, str, Record | str, tuple[str, ...]]]:
    """Yield (source, line_no, raw, Record or reason, unknown keys) per line.

    Blank lines are skipped. Unknown keys are counted for jsonl only. A file
    that grows while it is read is read up to where it ended at the start.
    """
    adapter = ADAPTERS[fmt]
    for file, source in files:
        try:
            with open(file, "rb") as handle:
                end, at = end_of_file(handle.fileno()), 0
                for line_no, chunk in enumerate(handle, start=1):
                    # A disk that gives every file the size 0 sets no end.
                    if end and at >= end:
                        break
                    at += len(chunk)
                    if line_no == 1 and chunk.startswith(_BOM):
                        chunk = chunk[len(_BOM):]
                    if not chunk.strip():
                        continue
                    try:
                        raw = chunk.decode("utf-8").rstrip("\r\n")
                    except UnicodeDecodeError:
                        raw = chunk.decode("utf-8", errors="replace").rstrip("\r\n")
                        yield source, line_no, raw, "not valid JSON: invalid UTF-8", ()
                        continue
                    result, obj = _read_line(raw, adapter, context, fmt == "jsonl")
                    unknown = () if fmt != "jsonl" else tuple(
                        key for key in obj if key not in _RECORD_KEYS
                    )
                    yield source, line_no, raw, result, unknown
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
    for source, line_no, raw, result, _ in _scan(files, fmt, context):
        if isinstance(result, Record):
            yield result
        elif on_reject is None:
            raise RejectedLine(line_no, result)
        else:
            on_reject(source, line_no, result, raw)


def in_groups(records: Iterable[Record]) -> Iterator[Record]:
    """Yield the same records, read 64 at a time, which makes adding up faster.

    An error from the source is raised after the records read before it.
    """
    group: list[Record] = []
    try:
        for record in records:
            group.append(record)
            if len(group) == 64:
                yield from group
                group.clear()
    except Exception:
        yield from group
        raise
    yield from group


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


def _check_owner(out: Path, summary_file: Path) -> None:
    """Refuse to share side files with another records file that exists."""
    data = _summary_in(summary_file)
    if data is None:
        return
    other = out.parent / Path(data["out_path"]).name
    if other.name != out.name and other.is_file() and not _same(other, out):
        raise IngestError(str(summary_file), (
            f"these are the counts of {other}, and {out.name} would share its "
            "side files. Give another -o name."
        ))


def _temp_beside(path: Path) -> Path:
    return path.parent / f".{path.name[:80]}.{secrets.token_hex(8)}.tmp"


class _Staged:
    """A file written under a temporary name and renamed onto its target."""

    def __init__(self, target: Path) -> None:
        self.dest = Path(os.path.realpath(target))  # a link stays a link
        self._temp: Path | None = None
        self._handle = None

    def write(self, text: str) -> None:
        if self._handle is None:
            self._temp = _temp_beside(self.dest)
            self._handle = open(
                self._temp, "x", encoding="utf-8", errors="backslashreplace"
            )
        self._handle.write(text)

    def close(self) -> None:
        """Put every byte on disk. Call before the first commit."""
        if self._handle is None or self._handle.closed:
            return
        self._handle.flush()
        os.fsync(self._handle.fileno())
        self._handle.close()
        # Taken now: the old file may be moved aside before the rename.
        with contextlib.suppress(FileNotFoundError):
            os.chmod(self._temp, stat.S_IMODE(os.stat(self.dest).st_mode))

    def commit(self) -> None:
        if self._temp is not None:
            os.replace(self._temp, self.dest)

    @property
    def committed(self) -> bool:
        """True when the file was renamed. Ask before discard."""
        return self._handle is not None and not os.path.lexists(self._temp)

    def discard(self) -> None:
        """Take the temporary file away, if it was not renamed. Never raises."""
        if self._handle is not None:
            # A full disk makes close fail again. The file must still go.
            with contextlib.suppress(OSError):
                self._handle.close()
        if self._temp is not None:
            with contextlib.suppress(OSError):
                self._temp.unlink(missing_ok=True)


class _Aside:
    """An old side file, out of the way until the records file is replaced."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.temp = _temp_beside(path)

    def move(self) -> None:
        with contextlib.suppress(FileNotFoundError):
            os.replace(self.path, self.temp)

    def restore(self) -> None:
        if os.path.lexists(self.temp):
            os.replace(self.temp, self.path)

    def drop(self) -> None:
        with contextlib.suppress(OSError):
            self.temp.unlink(missing_ok=True)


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
    ``<out stem>.ingest-summary.json``. If the run fails or is stopped before
    the records file is replaced, what stood there before is put back. After
    that, no old summary is left.

    Raises IngestError before anything is read when out has the name of a side
    file, would write over or into the input, or would share its side files
    with another records file. Raises it too when no record was kept: then
    nothing changes if the records file exists; if not, the rejects file is
    written. A file that cannot be written raises OSError with its name.

    prices, when given, is the price table: a record it cannot price at the
    record's own time is listed as unpriced, as the report does. Without it,
    priced_models, when given, is the set of model names that have a price;
    records of any other model are listed as unpriced. With neither the check
    is skipped.
    """
    path, out = Path(path), Path(out)
    _check_format(path, fmt)
    if _own_file(out.name):
        raise IngestError(str(out), (
            "this name is kept for the side files of ingest. Give another -o name."
        ))
    files, is_dir = _list_files(path)
    reject_file = out.parent / f"{out.stem}{_REJECTS_SUFFIX}"
    summary_file = summary_path(out)
    _check_places(path, is_dir, files, (out, reject_file, summary_file))
    _check_owner(out, summary_file)
    out.parent.mkdir(parents=True, exist_ok=True)

    lines_read = written = rejected = dups = missing = 0
    seen: set[str] = set()
    unpriced_counts: dict[str, int] = {}
    unknown_counts: dict[str, int] = {}
    first_rejected: list[str] = []
    known = None if priced_models is None else set(priced_models)
    staged = [_Staged(p) for p in (out, reject_file, summary_file)]
    records_out, rejects_out, summary_out = staged
    moved: list[_Aside] = []
    target = out  # the file being worked on, for the error message
    try:
        for source, line_no, raw, result, unknown in _scan(files, fmt, context):
            lines_read += 1
            if not isinstance(result, Record):
                rejected += 1
                if len(first_rejected) < 3:
                    where = f"{source} " if is_dir else ""
                    first_rejected.append(f"{where}line {line_no}: {result}")
                target = reject_file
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
            target = out
            records_out.write(result.to_json_line() + "\n")
            written += 1
            for key in unknown:
                unknown_counts[key] = unknown_counts.get(key, 0) + 1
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
        target = out
        records_out.close()
        target = reject_file
        rejects_out.close()

        if not written:
            count = (
                f"no record was kept: {_plural(lines_read, 'line', 'lines')} read, "
                f"{rejected:,} rejected"
            )
            if out.exists():
                first = (
                    f" First rejected: {'; '.join(first_rejected)}."
                    if rejected else ""
                )
                more = " Give another -o to get the full list." if rejected else ""
                raise IngestError(str(path), (
                    f"{count}.{first} The records file {out} was left as it was.{more}"
                ))
            if rejected:
                rejects_out.commit()
            else:
                reject_file.unlink(missing_ok=True)
            see = f" (see {reject_file})" if rejected else ""
            raise IngestError(
                str(path), f"{count}{see}. The records file {out} was not made."
            )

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
                for m, n in _most_first(unpriced_counts)
            ]
        summary = {
            "source": str(path),
            "format": fmt,
            "files": len(files) if is_dir else None,
            "lines_read": lines_read,
            **result.to_dict(),
            "unpriced": unpriced,
        }
        if unknown_counts:
            summary["unknown_fields"] = [
                {"field": k, "records": n} for k, n in _most_first(unknown_counts)
            ]
        target = summary_file
        summary_out.write(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
        summary_out.close()

        # A link stays when a new file is written through it.
        old_rejects = Path(os.path.realpath(reject_file)) if rejected else reject_file
        moved = [_Aside(old_rejects), _Aside(summary_out.dest)]
        old_name = out.parent / OLD_SUMMARY_NAME
        data = _summary_in(old_name)
        if data is not None and Path(data["out_path"]).name == out.name:
            moved.append(_Aside(old_name))
        for item in moved:
            target = item.path
            item.move()
        if rejected:
            target = reject_file
            rejects_out.commit()
        target = out
        records_out.commit()
        target = summary_file
        summary_out.commit()
        for item in moved:
            item.drop()
    except BaseException as exc:
        replaced = records_out.committed
        stuck = []
        if replaced:
            for item in moved:
                item.drop()
        elif moved:
            if rejects_out.committed:
                with contextlib.suppress(OSError):
                    rejects_out.dest.unlink(missing_ok=True)
            for item in moved:
                try:
                    item.restore()
                except OSError:
                    stuck.append(f"{item.path} is at {item.temp}")
        if not isinstance(exc, OSError):
            raise
        if replaced:
            state = (
                "The records file was replaced and its counts are not known. "
                "Fix this and run ingest again"
            )
        elif stuck:
            state = f"The records file is as it was. Put back by hand: {'; '.join(stuck)}"
        else:
            state = "Nothing has changed"
        raise OSError(
            exc.errno, f"{exc.strerror or exc}. {state}.", str(target)
        ) from None
    finally:
        for item in staged:
            item.discard()
    return result


def _most_first(counts: Mapping[str, int]) -> list[tuple[str, int]]:
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))


def _plural(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


def unknown_parts(unknown: list, form: Callable[[str], str] = str) -> list[str]:
    """The first three unknown fields with their records, and how many more."""
    parts = [
        f"{form(u['field'])}, {_plural(u['records'], 'record', 'records')}"
        for u in unknown[:3]
    ]
    if len(unknown) > 3:
        parts.append(f"and {len(unknown) - 3:,} more")
    return parts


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
    unknown = summary.get("unknown_fields")
    if unknown:
        parts = "; ".join(unknown_parts(unknown))
        lines.append(f"unknown_fields: {len(unknown):,} ({parts})")
    return [one_line(line) for line in lines]

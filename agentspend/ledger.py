"""An append-only records file with a budget check over it.

A ledger is a records file in the format of docs/record-format.md, one JSON
object per line. A ledger that does not exist is an error, never zero spend.
"""

from __future__ import annotations

import json
import os
from decimal import Decimal
from pathlib import Path
from typing import Iterator

from agentspend import budget, report
from agentspend.adapters import parse_jsonl
from agentspend.filelock import held
from agentspend.ingest import in_groups, read_records
from agentspend.price import PriceTable, default_prices_path, load_prices
from agentspend.types import LedgerError, Record, RejectedLine


class Ledger:
    """prices defaults to the packaged price file. budgets has no default."""

    def __init__(
        self,
        path: str | Path,
        prices: PriceTable | None = None,
        budgets: budget.Budgets | None = None,
    ) -> None:
        self.path = Path(path)
        self.prices = prices if prices is not None else load_prices(default_prices_path())
        self.budgets = budgets

    def _error(self, reason: str) -> LedgerError:
        return LedgerError(str(self.path), reason)

    def record(self, rec: Record) -> None:
        """Append one record as one line, in a single write.

        A last line with no line end is closed first, so records never join.
        Writers at once: each holds the file while it looks at the last line
        and adds its own, and a reader waits for that before it looks where
        the file ends. docs/record-format.md says where that does not hold.
        A ledger that was replaced by a new file during the wait gets the
        record in the new file. ingest replaces its output file without the
        lock, so a record appended to that file while ingest runs is lost.
        """
        try:
            line = rec.to_json_line()
            # A line that cannot be read back would block every later check.
            parse_jsonl(json.loads(line))
            data = (line + "\n").encode("utf-8")
        except (ValueError, TypeError) as exc:
            raise self._error(f"record not written: {exc}") from None
        try:
            whole = self._append(data)
        except OSError as exc:
            raise self._error(f"cannot write ledger ({exc.strerror})") from None
        if not whole:
            raise self._error("only part of the line was written")

    def _append(self, data: bytes) -> bool:
        """Add data as a line of its own. False: only part of it was written."""
        for last_try in (False,) * 9 + (True,):
            fd = os.open(self.path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o644)
            try:
                with held(fd, alone=True):
                    if not last_try and not self._is_ledger(fd):
                        continue
                    if os.fstat(fd).st_size:
                        os.lseek(fd, -1, os.SEEK_END)
                        if os.read(fd, 1) != b"\n":
                            data = b"\n" + data
                    return os.write(fd, data) == len(data)
            finally:
                os.close(fd)
        return False  # not reached, the last try writes

    def _is_ledger(self, fd: int) -> bool:
        """False when the ledger is another file by now, or gone."""
        try:
            return os.path.samestat(os.fstat(fd), os.stat(self.path))
        except FileNotFoundError:
            return False

    def _require_readable(self) -> None:
        try:
            if not self.path.is_file():
                raise self._error("ledger not found")
            with open(self.path, "rb"):
                pass
        except OSError as exc:
            raise self._error(f"cannot read ledger ({exc.strerror})") from None

    def _records(self) -> Iterator[Record]:
        try:
            yield from in_groups(read_records(self.path))
        except RejectedLine as exc:
            raise self._error(
                f"line {exc.line_no} cannot be read ({exc.reason})"
            ) from None
        except OSError as exc:
            raise self._error(f"cannot read ledger ({exc.strerror})") from None

    def verdict(
        self,
        *,
        agent: str | None = None,
        project: str | None = None,
        estimate: Decimal | int | str = 0,
        month: str | None = None,
    ) -> budget.Verdict:
        """The full answer of budget.check over this ledger."""
        if self.budgets is None:
            raise self._error("no budgets were given")
        self._require_readable()
        return budget.check(
            self._records(), self.prices, self.budgets,
            agent=agent, project=project, estimate=estimate, month=month,
        )

    def check_budget(
        self,
        agent: str | None = None,
        project: str | None = None,
        estimate: Decimal | int | str = 0,
        month: str | None = None,
    ) -> tuple[bool, str]:
        """(allowed, reason). Raises LedgerError when it cannot decide."""
        try:
            answer = self.verdict(
                agent=agent, project=project, estimate=estimate, month=month
            )
        except budget.CurrencyError as exc:
            raise self._error(str(exc)) from None
        if answer.allowed is None:
            raise self._error(answer.reason)
        return answer.allowed, answer.reason

    def summary(self, by: str = "agent") -> report.Summary:
        """Spend grouped by agent, project, model, day or task."""
        self._require_readable()
        return report.summarize(self._records(), by, prices=self.prices)

"""Frozen record and result types shared by every agentspend module."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, fields
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from agentspend.money import check_amount, check_count


_DIGITS = re.compile(r"[0-9]+")


def _parse_ts(value: Any) -> datetime:
    """Parse an ISO 8601 timestamp into an aware UTC datetime."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
    else:
        raise ValueError(f"ts must be an ISO 8601 string, got {type(value).__name__}")
    if dt.tzinfo is None:
        raise ValueError("ts has no timezone; UTC is required")
    try:
        return dt.astimezone(timezone.utc)
    except OverflowError:
        raise ValueError("ts is outside the calendar") from None


def _format_ts(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(tzinfo=None).isoformat() + "Z"


def _opt_int(value: Any, name: str) -> int | None:
    if value is None:
        return None
    return _req_int(value, name)


def _req_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError(f"{name} must be an integer")
    if isinstance(value, str) and not _DIGITS.fullmatch(value):
        raise ValueError(f"{name} must be plain digits")
    try:
        number = int(value)
    except ValueError:
        raise ValueError(f"{name} is a number too long to read") from None
    return check_count(number, name)


def _opt_decimal(value: Any, name: str) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a number")
    if isinstance(value, float):
        value = repr(value)
    try:
        number = Decimal(value if isinstance(value, Decimal) else str(value))
    except ArithmeticError:
        raise ValueError(f"{name} must be a number") from None
    return check_amount(number, name, decimals=None)


def _opt_str(value: Any, name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    return value


def _req_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be a non-empty string")
    return value


@dataclass
class Record:
    """One model call. See docs/record-format.md."""

    call_id: str | None
    ts: datetime
    agent: str
    project: str
    task_id: str
    session_id: str | None
    maker: str
    model: str
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int | None
    cache_write_tokens: int | None
    reported_cost: Decimal | None
    synthetic: bool = False
    cache_write_1h_tokens: int | None = None

    def __post_init__(self) -> None:
        self.ts = _parse_ts(self.ts)
        part = self.cache_write_1h_tokens
        if part is None:
            return
        if self.cache_write_tokens is None:
            raise ValueError("cache_write_1h_tokens needs cache_write_tokens")
        if part < 0:
            raise ValueError("cache_write_1h_tokens must be zero or more")
        if part > self.cache_write_tokens:
            raise ValueError("cache_write_1h_tokens is above cache_write_tokens")

    def to_dict(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "ts": _format_ts(self.ts),
            "agent": self.agent,
            "project": self.project,
            "task_id": self.task_id,
            "session_id": self.session_id,
            "maker": self.maker,
            "model": self.model,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "cache_write_1h_tokens": self.cache_write_1h_tokens,
            "reported_cost": (
                None if self.reported_cost is None else str(self.reported_cost)
            ),
            "synthetic": self.synthetic,
        }

    def to_json_line(self) -> str:
        """Serialize to one JSON line (no trailing newline)."""
        return json.dumps(self.to_dict(), ensure_ascii=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Record":
        """Build a Record from a parsed JSONL object.

        Raises ValueError on a missing required key or a bad value.
        Optional keys that are absent become None (synthetic: False).
        """
        if not isinstance(data, dict):
            raise ValueError("record must be a JSON object")
        required = (
            "ts", "agent", "project", "task_id", "maker", "model",
            "input_tokens", "output_tokens",
        )
        for key in required:
            if key not in data or data[key] is None:
                raise ValueError(f"missing required field: {key}")
        synthetic = data.get("synthetic", False)
        if not isinstance(synthetic, bool):
            raise ValueError("synthetic must be true or false")
        return cls(
            call_id=_opt_str(data.get("call_id"), "call_id"),
            ts=_parse_ts(data["ts"]),
            agent=_req_str(data["agent"], "agent"),
            project=_req_str(data["project"], "project"),
            task_id=_req_str(data["task_id"], "task_id"),
            session_id=_opt_str(data.get("session_id"), "session_id"),
            maker=_req_str(data["maker"], "maker"),
            model=_req_str(data["model"], "model"),
            input_tokens=_req_int(data["input_tokens"], "input_tokens"),
            output_tokens=_req_int(data["output_tokens"], "output_tokens"),
            cache_read_tokens=_opt_int(data.get("cache_read_tokens"), "cache_read_tokens"),
            cache_write_tokens=_opt_int(data.get("cache_write_tokens"), "cache_write_tokens"),
            reported_cost=_opt_decimal(data.get("reported_cost"), "reported_cost"),
            synthetic=synthetic,
            cache_write_1h_tokens=_opt_int(
                data.get("cache_write_1h_tokens"), "cache_write_1h_tokens"
            ),
        )

    @classmethod
    def from_json_line(cls, line: str) -> "Record":
        return cls.from_dict(json.loads(line))


class RejectedLine(Exception):
    """An input line that could not become a Record."""

    def __init__(self, line_no: int, reason: str) -> None:
        super().__init__(f"line {line_no}: {reason}")
        self.line_no = line_no
        self.reason = reason


class PriceError(Exception):
    """No price is known for this model at this time."""

    def __init__(self, model: str, ts: datetime) -> None:
        super().__init__(f"no price for model {model!r} at {_format_ts(ts)}")
        self.model = model
        self.ts = ts


class LedgerError(Exception):
    """A ledger file could not be read or is not usable."""

    def __init__(self, path: str, reason: str) -> None:
        super().__init__(f"{path}: {reason}")
        self.path = path
        self.reason = reason


@dataclass
class IngestResult:
    """Outcome of one ingest run; written into the ingest summary file."""

    records_written: int
    rejected: int
    duplicates_dropped: int
    missing_call_id: int
    out_path: str
    reject_path: str | None

    def to_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

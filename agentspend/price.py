"""Dated price table. A record is priced at the rate in force at its own time."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from agentspend.types import PriceError, Record, _parse_ts

_MILLION = Decimal(1_000_000)
_RATE_FIELDS = ("input_per_m", "output_per_m", "cache_read_per_m", "cache_write_per_m")


class PriceFileError(ValueError):
    """A price file or table is not usable. The message names the source."""


@dataclass(frozen=True)
class PriceRow:
    model: str
    maker: str
    effective_from: datetime
    input_per_m: Decimal
    output_per_m: Decimal
    cache_read_per_m: Decimal
    cache_write_per_m: Decimal
    source_url: str
    checked: date


def _rate(value: Any, name: str) -> Decimal:
    if isinstance(value, float) or isinstance(value, bool) or value is None:
        raise ValueError(f"{name} must be a decimal string such as \"3.00\"")
    try:
        rate = Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f"{name} is not a number: {value!r}") from None
    if not rate.is_finite() or rate < 0:
        raise ValueError(f"{name} must be zero or more: {value!r}")
    return rate


def _effective_from(value: Any) -> datetime:
    if isinstance(value, date) and not isinstance(value, datetime):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    if isinstance(value, str) and "T" not in value and " " not in value.strip():
        return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)
    return _parse_ts(value)


def _checked(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        return date.fromisoformat(value)
    raise ValueError("checked must be an ISO date")


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _row(raw: Any) -> PriceRow:
    if not isinstance(raw, dict):
        raise ValueError("each row must be a mapping")
    for key in ("model", "maker", "effective_from", "source_url", "checked", *_RATE_FIELDS):
        if key not in raw or raw[key] is None:
            raise ValueError(f"missing field: {key}")
    return PriceRow(
        model=_text(raw["model"], "model"),
        maker=_text(raw["maker"], "maker"),
        effective_from=_effective_from(raw["effective_from"]),
        input_per_m=_rate(raw["input_per_m"], "input_per_m"),
        output_per_m=_rate(raw["output_per_m"], "output_per_m"),
        cache_read_per_m=_rate(raw["cache_read_per_m"], "cache_read_per_m"),
        cache_write_per_m=_rate(raw["cache_write_per_m"], "cache_write_per_m"),
        source_url=_text(raw["source_url"], "source_url"),
        checked=_checked(raw["checked"]),
    )


class PriceTable:
    """Rows of per-million-token rates, each valid from its effective_from."""

    def __init__(self, currency: str, rows: list[PriceRow]) -> None:
        self.currency = currency
        self._by_model: dict[str, list[PriceRow]] = {}
        for row in sorted(rows, key=lambda r: r.effective_from):
            self._by_model.setdefault(row.model, []).append(row)
        self.rows = [r for rs in self._by_model.values() for r in rs]

    @classmethod
    def from_dict(cls, d: Any, source: str = "price table") -> "PriceTable":
        try:
            return cls._build(d)
        except (ValueError, TypeError, KeyError) as exc:
            raise PriceFileError(f"{source}: {exc}") from None

    @classmethod
    def _build(cls, d: Any) -> "PriceTable":
        if not isinstance(d, dict):
            raise ValueError("top level must be a mapping with a models list")
        currency = d.get("currency", "USD")
        if not isinstance(currency, str) or not currency:
            raise ValueError("currency must be a non-empty string")
        models = d.get("models")
        if models is None:
            models = []
        if not isinstance(models, list):
            raise ValueError("models must be a list")
        rows = []
        for i, raw in enumerate(models, start=1):
            try:
                rows.append(_row(raw))
            except (ValueError, TypeError) as exc:
                raise ValueError(f"models row {i}: {exc}") from None
        seen = set()
        for row in rows:
            key = (row.model, row.effective_from)
            if key in seen:
                raise ValueError(
                    f"two rows for {row.model} with effective_from "
                    f"{row.effective_from.isoformat()}"
                )
            seen.add(key)
        return cls(currency, rows)

    @property
    def checked(self) -> date | None:
        """Latest checked date over all rows, or None for an empty table."""
        return max((r.checked for r in self.rows), default=None)

    def row_for(self, model: str, ts: datetime) -> PriceRow | None:
        """The row in force at ts: latest effective_from on or before ts."""
        ts = _parse_ts(ts)
        found = None
        for row in self._by_model.get(model, ()):
            if row.effective_from <= ts:
                found = row
            else:
                break
        return found

    def cost(self, record: Record) -> Decimal:
        """Cost of one record. Raises PriceError when no row applies.

        A cache field that is None was not reported and costs nothing.
        """
        row = self.row_for(record.model, record.ts)
        if row is None:
            raise PriceError(record.model, record.ts)
        total = record.input_tokens * row.input_per_m
        total += record.output_tokens * row.output_per_m
        if record.cache_read_tokens is not None:
            total += record.cache_read_tokens * row.cache_read_per_m
        if record.cache_write_tokens is not None:
            total += record.cache_write_tokens * row.cache_write_per_m
        return total / _MILLION


def default_prices_path() -> Path:
    """Path of the price file shipped inside the package."""
    return Path(__file__).with_name("prices.yaml")


def load_prices(path: str | Path) -> PriceTable:
    """Read a price file. A missing or bad file raises PriceFileError naming it."""
    import yaml

    name = str(path)
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise PriceFileError(f"{name}: cannot read price file ({exc.strerror})") from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        raise PriceFileError(f"{name}: not valid YAML") from None
    if data is None:
        data = {}
    return PriceTable.from_dict(data, source=name)

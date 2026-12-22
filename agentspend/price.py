"""Dated price table. A record is priced at the rate in force at its own time.

The date picks the rows first: the latest effective_from on or before the
record. Among the rows of that date, a row with prompt_over applies when the
prompt (input + cache read + cache write) is above it.
"""

from __future__ import annotations

from dataclasses import dataclass, fields, replace
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, NamedTuple

from agentspend.fmt import one_line
from agentspend.money import check_amount, check_count, exact
from agentspend.types import PriceError, Record, _parse_ts
from agentspend.yamlread import RepeatedKey, YamlError, read_yaml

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
    cache_write_1h_per_m: Decimal | None = None
    prompt_over: int | None = None


class Quote(NamedTuple):
    """What one record costs, and the row that priced it."""

    cost: Decimal
    low: Decimal
    high: Decimal
    row: PriceRow


def _known_keys(data: dict, allowed: tuple[str, ...]) -> None:
    for key in data:
        if key not in allowed:
            raise ValueError(f"unknown key: {one_line(str(key))}")


def _rate(value: Any, name: str) -> Decimal:
    if isinstance(value, float) or isinstance(value, bool) or value is None:
        raise ValueError(f"{name} must be a decimal string such as \"3.00\"")
    try:
        rate = Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f"{name} is not a number: {value!r}") from None
    if not rate.is_finite() or rate < 0:
        raise ValueError(f"{name} must be zero or more: {value!r}")
    return check_amount(rate, name)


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


def _prompt_over(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"prompt_over must be a whole number: {value!r}")
    return check_count(value, "prompt_over")


def _prompt(record: Record) -> int:
    """Prompt length: input, cache read and cache write tokens together."""
    return (
        record.input_tokens
        + (record.cache_read_tokens or 0)
        + (record.cache_write_tokens or 0)
    )


def _row(raw: Any) -> PriceRow:
    if not isinstance(raw, dict):
        raise ValueError("each row must be a mapping")
    # A misspelled key would leave its price out without a word.
    _known_keys(raw, _ROW_KEYS)
    for key in ("model", "maker", "effective_from", "source_url", "checked", *_RATE_FIELDS):
        if key not in raw or raw[key] is None:
            raise ValueError(f"missing field: {key}")
    one_hour = raw.get("cache_write_1h_per_m")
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
        cache_write_1h_per_m=(
            None if one_hour is None else _rate(one_hour, "cache_write_1h_per_m")
        ),
        prompt_over=_prompt_over(raw.get("prompt_over")),
    )


_ROW_KEYS = tuple(f.name for f in fields(PriceRow))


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
        _known_keys(d, ("currency", "models"))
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
            key = (row.model, row.effective_from, row.prompt_over)
            if key in seen:
                tier = (
                    "no prompt_over" if row.prompt_over is None
                    else f"prompt_over {row.prompt_over}"
                )
                raise ValueError(
                    f"two rows for {row.model} with effective_from "
                    f"{row.effective_from.isoformat()} and {tier}"
                )
            seen.add(key)
        for row in rows:
            if (row.model, row.effective_from, None) not in seen:
                raise ValueError(
                    f"{row.model} has a prompt_over row but no plain row with "
                    f"effective_from {row.effective_from.isoformat()}"
                )
        return cls(currency, rows)

    @property
    def checked(self) -> date | None:
        """Latest checked date over all rows, or None for an empty table."""
        return max((r.checked for r in self.rows), default=None)

    def row_for(self, model: str, ts: datetime, prompt: int = 0) -> PriceRow | None:
        """The row for a prompt of this length at ts, or None.

        The date is picked first: the latest effective_from on or before ts.
        Among that date's rows, the highest prompt_over below prompt wins,
        else the plain row.
        """
        ts = _parse_ts(ts)
        rows = [r for r in self._by_model.get(model, ()) if r.effective_from <= ts]
        if not rows:
            return None
        newest = max(r.effective_from for r in rows)
        fits = [
            r for r in rows
            if r.effective_from == newest
            and (r.prompt_over is None or prompt > r.prompt_over)
        ]
        return max(
            fits,
            key=lambda r: -1 if r.prompt_over is None else r.prompt_over,
            default=None,
        )

    @exact
    def quote(self, record: Record) -> Quote:
        """Cost, low and high cost, and price row of one record.

        Raises PriceError when the record cannot be priced: no row applies, or
        it has one-hour cache writes and the row has no one-hour price. A cache
        field that is None was not reported and costs nothing. When the split
        of the cache writes is None, cost has all of them at cache_write_per_m,
        and low and high have them all at each of the two cache write prices.
        """
        row = self.row_for(record.model, record.ts, _prompt(record))
        if row is None:
            raise PriceError(record.model, record.ts)
        base = record.input_tokens * row.input_per_m
        base += record.output_tokens * row.output_per_m
        if record.cache_read_tokens is not None:
            base += record.cache_read_tokens * row.cache_read_per_m
        total = base
        writes = record.cache_write_tokens
        if writes is not None:
            one_hour = record.cache_write_1h_tokens or 0
            total += (writes - one_hour) * row.cache_write_per_m
            if one_hour:
                if row.cache_write_1h_per_m is None:
                    raise PriceError(record.model, record.ts)
                total += one_hour * row.cache_write_1h_per_m
        cost = low = high = total / _MILLION
        if (
            writes
            and record.cache_write_1h_tokens is None
            and row.cache_write_1h_per_m is not None
            and row.cache_write_1h_per_m != row.cache_write_per_m
        ):
            other = (base + writes * row.cache_write_1h_per_m) / _MILLION
            low, high = min(cost, other), max(cost, other)
        return Quote(cost, low, high, row)

    def cost(self, record: Record) -> Decimal:
        """Cost of one record. Raises PriceError where quote does."""
        return self.quote(record).cost

    def cost_range(self, record: Record) -> tuple[Decimal, Decimal]:
        """(low, high) cost of one record. Raises PriceError where cost does.

        The two are equal unless unsplit(record) is true. Then they are the
        cost with all cache writes at each of the two cache write prices.
        """
        quote = self.quote(record)
        return quote.low, quote.high

    def unsplit(self, record: Record) -> bool:
        """True when the missing cache write split could change the cost.

        The record has cache writes, does not say how many were one-hour
        writes, and its row has a one-hour price that differs.
        """
        try:
            quote = self.quote(record)
        except PriceError:
            return False
        return quote.low != quote.high


def default_prices_path() -> Path:
    """Path of the price file shipped inside the package."""
    return Path(__file__).with_name("prices.yaml")


def load_prices(path: str | Path) -> PriceTable:
    """Read a price file. A missing or bad file raises PriceFileError naming it."""
    name = str(path)
    try:
        data = read_yaml(path)
    except RepeatedKey as exc:
        row = ""
        if exc.where[:1] == ("models",) and len(exc.where) > 1:
            row = f"models row {exc.where[1] + 1}: "
        raise PriceFileError(f"{name}: {row}{exc}") from None
    except YamlError as exc:
        raise PriceFileError(f"{name}: {exc}") from None
    if data is None:
        data = {}
    return PriceTable.from_dict(data, source=name)

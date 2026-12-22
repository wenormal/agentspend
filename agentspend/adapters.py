"""Adapters: turn one parsed input object into a common Record.

Each adapter takes a parsed JSON object and an optional context mapping and
returns a Record, or raises BadRecord whose message is the reject reason
written to the rejects file. Adapters never touch files.

Formats:

- ``jsonl``: the agentspend record format (docs/record-format.md).
- ``openai``: a response body from an OpenAI-compatible chat API, one JSON
  object per line. Token counts come from ``usage``; ``input_tokens`` is
  ``prompt_tokens`` minus ``prompt_tokens_details.cached_tokens``. A body does
  not say which agent, project or task made the call, so those come from an
  optional ``metadata`` object on the line, then from the context mapping,
  then fall back to ``unknown``.
- ``claude``: a response body of the Messages API, one JSON object per line,
  with a ``ts`` added by the caller because the body carries no time.
  ``usage.input_tokens`` is already uncached input only. Agent, project and
  task come from ``metadata`` as for ``openai``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from agentspend.money import check_count
from agentspend.types import Record

OPENAI_MAKER = "openai"
CLAUDE_MAKER = "claude"

_TOKEN_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
)
_REQUIRED = (
    "ts", "agent", "project", "task_id", "maker", "model",
    "input_tokens", "output_tokens",
)


class BadRecord(ValueError):
    """The input object cannot become a Record. The message is the reject reason."""


def parse_ts(value: Any) -> datetime:
    """Parse ISO 8601 text into an aware UTC datetime."""
    if not isinstance(value, str):
        raise BadRecord(f"bad timestamp: {value}")
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        raise BadRecord(f"bad timestamp: {value}") from None
    if dt.tzinfo is None:
        raise BadRecord("timestamp has no timezone")
    try:
        return dt.astimezone(timezone.utc)
    except OverflowError:
        raise BadRecord("time is outside the calendar") from None


def _require_object(obj: Any) -> dict:
    if not isinstance(obj, dict):
        raise BadRecord("not valid JSON: expected a JSON object")
    return obj


def _int_field(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BadRecord(f"bad value: {name} must be an integer")
    try:
        return check_count(value, name)
    except ValueError as exc:
        raise BadRecord(f"bad value: {exc}") from None


def parse_jsonl(obj: Any, context: Mapping[str, str] | None = None) -> Record:
    """The agentspend record format."""
    obj = _require_object(obj)
    for key in _REQUIRED:
        if obj.get(key) is None:
            raise BadRecord(f"missing field: {key}")
    data = dict(obj)
    data["ts"] = parse_ts(obj["ts"])
    if data.get("call_id") == "":
        data["call_id"] = None
    try:
        rec = Record.from_dict(data)
    except ValueError as exc:
        raise BadRecord(f"bad value: {exc}") from None
    for name in _TOKEN_FIELDS:
        value = getattr(rec, name)
        if value is not None and value < 0:
            raise BadRecord("negative token count")
    return rec


def _meta(obj: dict, context: Mapping[str, str], key: str) -> str | None:
    meta = obj.get("metadata")
    if meta is None:
        return context.get(key)
    if not isinstance(meta, dict):
        raise BadRecord("bad value: metadata must be an object")
    value = meta.get(key)
    if isinstance(value, str) and value:
        return value
    # A name or an id is never swapped for another without saying so.
    if not isinstance(value, (str, type(None))):
        raise BadRecord(f"bad value: metadata.{key} must be text")
    return context.get(key)


def parse_openai(obj: Any, context: Mapping[str, str] | None = None) -> Record:
    """A response body from an OpenAI-compatible API."""
    obj = _require_object(obj)
    context = context or {}

    model = obj.get("model")
    if not isinstance(model, str) or not model:
        raise BadRecord("missing field: model")
    created = obj.get("created")
    if created is None:
        raise BadRecord("missing field: created")
    if isinstance(created, (int, float)) and not isinstance(created, bool):
        try:
            ts = datetime.fromtimestamp(created, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            if created != created:  # not a number
                raise BadRecord(f"bad timestamp: {created}") from None
            raise BadRecord("time is outside the calendar") from None
    else:
        ts = parse_ts(created)

    usage = obj.get("usage")
    if not isinstance(usage, dict):
        raise BadRecord("missing field: usage")
    for key in ("prompt_tokens", "completion_tokens"):
        if usage.get(key) is None:
            raise BadRecord(f"missing field: usage.{key}")
    prompt = _int_field(usage["prompt_tokens"], "usage.prompt_tokens")
    completion = _int_field(usage["completion_tokens"], "usage.completion_tokens")

    cached = None
    details = usage.get("prompt_tokens_details")
    if isinstance(details, dict) and details.get("cached_tokens") is not None:
        cached = _int_field(
            details["cached_tokens"], "usage.prompt_tokens_details.cached_tokens"
        )

    input_tokens = prompt - (cached or 0)
    if min(prompt, completion, input_tokens) < 0 or (cached is not None and cached < 0):
        raise BadRecord("negative token count")

    call_id = obj.get("id")
    if not isinstance(call_id, str) or not call_id:
        call_id = None
    return Record(
        call_id=call_id,
        ts=ts,
        agent=_meta(obj, context, "agent") or "unknown",
        project=_meta(obj, context, "project") or "unknown",
        task_id=_meta(obj, context, "task_id") or "unknown",
        session_id=_meta(obj, context, "session_id"),
        maker=OPENAI_MAKER,
        model=model,
        input_tokens=input_tokens,
        output_tokens=completion,
        cache_read_tokens=cached,
        cache_write_tokens=None,
        reported_cost=None,
    )


def _count(data: dict, key: str, name: str) -> int | None:
    """A token count, or None when the field is missing or null."""
    if data.get(key) is None:
        return None
    value = _int_field(data[key], name)
    if value < 0:
        raise BadRecord("negative token count")
    return value


def _not_list_price(usage: dict) -> list[str]:
    """What the usage block says about a price other than the list price."""
    for key in ("service_tier", "speed", "inference_geo"):
        value = usage.get(key)
        if isinstance(value, str) and not value.strip():
            raise BadRecord(f"bad value: usage.{key} is empty")
    # Case and blanks at the ends do not change what the value says.
    said = {
        key: str(usage[key]).strip().lower()
        for key in ("service_tier", "speed", "inference_geo")
        if usage.get(key) is not None
    }
    what = [
        said[key] for key in ("service_tier", "speed")
        if said.get(key, "standard") != "standard"
    ]
    if said.get("inference_geo") == "us":
        what.append("us")
    return what


def parse_claude(obj: Any, context: Mapping[str, str] | None = None) -> Record:
    """A response body of the Messages API, with a ts added by the caller."""
    obj = _require_object(obj)
    context = context or {}

    if obj.get("type") not in (None, "message"):
        raise BadRecord("not a message response")
    if obj.get("ts") is None:
        raise BadRecord("missing field: ts")
    ts = parse_ts(obj["ts"])
    model = obj.get("model")
    if not isinstance(model, str) or not model:
        raise BadRecord("missing field: model")
    usage = obj.get("usage")
    if not isinstance(usage, dict):
        raise BadRecord("missing field: usage")
    for key in ("input_tokens", "output_tokens"):
        if usage.get(key) is None:
            raise BadRecord(f"missing field: usage.{key}")

    cache_write = _count(
        usage, "cache_creation_input_tokens", "usage.cache_creation_input_tokens"
    )
    split = usage.get("cache_creation")
    if split is None:
        split = {}
    elif not isinstance(split, dict):
        raise BadRecord("bad value: usage.cache_creation must be an object")
    five_minute, one_hour = (
        _count(split, key, f"usage.cache_creation.{key}")
        for key in ("ephemeral_5m_input_tokens", "ephemeral_1h_input_tokens")
    )
    parts = (five_minute or 0) + (one_hour or 0)
    both = five_minute is not None and one_hour is not None
    if cache_write is None:
        # Writes in the parts with no total would otherwise cost nothing.
        wrong = parts > 0
        one_hour = None
    else:
        wrong = parts > cache_write or (both and parts != cache_write)
    if wrong:
        raise BadRecord("bad value: usage.cache_creation does not add up")

    what = _not_list_price(usage)
    if what:
        # The price table holds list prices only, so this name stays unpriced.
        model = f"{model} ({', '.join(what)})"

    call_id = obj.get("id")
    if not isinstance(call_id, str) or not call_id:
        call_id = None
    return Record(
        call_id=call_id,
        ts=ts,
        agent=_meta(obj, context, "agent") or "unknown",
        project=_meta(obj, context, "project") or "unknown",
        task_id=_meta(obj, context, "task_id") or "unknown",
        session_id=_meta(obj, context, "session_id"),
        maker=CLAUDE_MAKER,
        model=model,
        input_tokens=_count(usage, "input_tokens", "usage.input_tokens"),
        output_tokens=_count(usage, "output_tokens", "usage.output_tokens"),
        cache_read_tokens=_count(
            usage, "cache_read_input_tokens", "usage.cache_read_input_tokens"
        ),
        cache_write_tokens=cache_write,
        cache_write_1h_tokens=one_hour,
        reported_cost=None,
    )


Adapter = Callable[[Any, Mapping[str, str] | None], Record]

ADAPTERS: dict[str, Adapter] = {
    "jsonl": parse_jsonl,
    "openai": parse_openai,
    "claude": parse_claude,
}

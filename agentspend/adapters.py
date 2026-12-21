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
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from agentspend.types import Record

OPENAI_MAKER = "openai"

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
    return dt.astimezone(timezone.utc)


def _require_object(obj: Any) -> dict:
    if not isinstance(obj, dict):
        raise BadRecord("not valid JSON: expected a JSON object")
    return obj


def _int_field(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BadRecord(f"bad value: {name} must be an integer")
    return value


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
    if isinstance(meta, dict) and isinstance(meta.get(key), str) and meta[key]:
        return meta[key]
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
            raise BadRecord(f"bad timestamp: {created}") from None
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


Adapter = Callable[[Any, Mapping[str, str] | None], Record]

ADAPTERS: dict[str, Adapter] = {
    "jsonl": parse_jsonl,
    "openai": parse_openai,
}

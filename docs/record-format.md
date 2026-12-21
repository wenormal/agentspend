# Record format

A ledger is a JSONL file: one JSON object per line, UTF-8, `\n` line ends.
Every adapter writes this format and every report reads it. The Python type
is `agentspend.types.Record`.

| Field | Type | Required | Notes |
|---|---|---|---|
| `call_id` | string or null | optional | Id of the model call, used to drop duplicates. Null when the source has none; such lines are counted as `missing_call_id` and are not deduplicated. |
| `ts` | string | required | ISO 8601 in UTC with a trailing `Z`, for example `2026-03-04T09:15:00Z`. |
| `agent` | string | required | Which agent made the call. |
| `project` | string | required | Project the spend belongs to. |
| `task_id` | string | required | Task the call served. |
| `session_id` | string or null | optional | Session the call belonged to. |
| `maker` | string | required | Maker of the model. |
| `model` | string | required | Model name as used in the price table. |
| `input_tokens` | integer | required | Uncached input tokens only. Cache reads and writes are not included. |
| `output_tokens` | integer | required | Output tokens. |
| `cache_read_tokens` | integer or null | optional | Tokens read from cache. |
| `cache_write_tokens` | integer or null | optional | Tokens written to cache. |
| `reported_cost` | decimal string or null | optional | Cost the source itself reported. Kept as a string so no precision is lost; read as `Decimal`. |
| `synthetic` | boolean | optional | True for demo data. Defaults to false. |

## The None rule for cache fields

`null` (or an absent key) in `cache_read_tokens` or `cache_write_tokens`
means "the source did not report this". It is never turned into `0`. A zero
means the source reported zero. Reports must keep the two apart.

## The UTC rule

All timestamps are UTC. Readers reject a `ts` with no timezone. A timestamp
with another offset is converted to UTC when read, and always written back
with `Z`.

## Money

Money is `Decimal`, never float. In JSON it is a string.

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
| `cache_write_1h_tokens` | integer or null | optional | The part of `cache_write_tokens` written to a cache kept for one hour. Zero or more, never above `cache_write_tokens`, and null when `cache_write_tokens` is null. |
| `reported_cost` | decimal string or null | optional | Cost the source itself reported. Kept as a string so no precision is lost; read as `Decimal`. |
| `synthetic` | boolean | optional | True for demo data. Defaults to false. |

## The None rule for cache fields

`null` (or an absent key) in `cache_read_tokens`, `cache_write_tokens` or
`cache_write_1h_tokens` means "the source did not report this". It is never
turned into `0`. A zero means the source reported zero. Reports must keep the
two apart.

## Why there are two cache write counts

A cache can be kept for five minutes or for one hour, and a one-hour write
can cost more. `cache_write_tokens` counts every token written.
`cache_write_1h_tokens` says how many of those went to the one-hour cache, so
the rest were five-minute writes. When a source does not say, the field stays
null and is not guessed.

## The UTC rule

All timestamps are UTC. Readers reject a `ts` with no timezone. A timestamp
with another offset is converted to UTC when read, and always written back
with `Z`.

## Money

Money is `Decimal`, never float. In JSON it is a string.

The rows of a table are rounded so that they add up to the total, so a row can
differ by one last digit from its own rounding, and two equal costs can print
one digit apart.

## Limits

- An amount (a price, a cap, `reported_cost`) has at most 12 digits before the
  point.
- A price and a cap have at most 12 decimals. `reported_cost` keeps its
  decimals.
- A token count is at most 1,000,000,000,000,000.

A usage line over a limit is rejected with the field and the limit. A price
file or a budgets file over a limit is refused with exit code 2.

## Repeated keys and unknown fields

A line with a key that stands twice in one object, at any depth, is rejected,
for example `key given twice: input_tokens`. This holds for every input format.

In a `jsonl` line, a top-level key that is not in the table above is counted
and the record is kept. Ingest then prints one more line, such as
`unknown_fields: 1 (cache_write_tokns, 1 record)`, with at most three names,
and writes the counts to the summary file.

## Several programs, one ledger

On Linux and macOS several programs on one machine can add records to the same
ledger with `Ledger.record`, if all of them have agentspend 0.3.0 or later, and
check a budget while others write. Each record lands whole on its own line. A
check reads the records that were there when it began.

This rests on the file lock of the operating system (`flock`), held for a
moment only. When another program holds the ledger, for example a script of
yours, each record and each check waits up to a second and then goes on without
the lock. On Windows and on some network disks, which have no such lock, they
go on at once. Then a blank line can be left between two records, which readers
skip, and a check made during a write can stop with an error. So can a check
while a program that does not use `Ledger.record` writes.

A script that replaces the ledger with a new file must hold that lock from
before it reads the old file until the new one is in place, and for less than a
second. Only one such script may run at a time, with a pause between two runs.
A record that waits meanwhile goes into the new file. Without the lock, a record
added in between is lost.

## Price file

`agentspend/prices.yaml` is the default price table. Rates are per million
tokens and written as strings so they stay exact. Each row is valid from its
`effective_from` (ISO date-time, UTC) until rows with a later date for the
same model take over. A model with no row at a record's time is reported as
unpriced.

```yaml
currency: USD
models:
  - model: example-model
    maker: example-maker
    effective_from: "2026-01-01T00:00:00Z"
    input_per_m: "3.00"
    output_per_m: "15.00"
    cache_read_per_m: "0.30"
    cache_write_per_m: "3.75"
    cache_write_1h_per_m: "6.00"
    source_url: https://example.com/pricing
    checked: "2026-12-01"
  - model: example-model
    maker: example-maker
    effective_from: "2026-01-01T00:00:00Z"
    prompt_over: 100000
    input_per_m: "6.00"
    output_per_m: "22.50"
    cache_read_per_m: "0.60"
    cache_write_per_m: "7.50"
    cache_write_1h_per_m: "12.00"
    source_url: https://example.com/pricing
    checked: "2026-12-01"
```

A repeated key anywhere in the file, an unknown key at the top and an unknown
key in a row are refused: the file is not used.

Two keys are optional.

- `cache_write_1h_per_m` is the price of a one-hour cache write.
  `cache_write_per_m` then prices the other cache writes. A record with
  one-hour tokens and a row without this key is reported as unpriced. A record
  with cache writes and a null `cache_write_1h_tokens` is priced at
  `cache_write_per_m`. When the two prices differ, the report counts such
  records as `cache_writes_unsplit`.
- `prompt_over` is a whole number. The row applies when input + cache read +
  cache write tokens of one record are above it. A count that is null adds
  nothing to this sum.

The date is picked first: the latest `effective_from` on or before the record.
Among the rows of that date, the one with the highest `prompt_over` that the
prompt is above is used, else the row with no `prompt_over`. A date with a
`prompt_over` row must also have a plain row. Two rows of one model, date and
`prompt_over` are an error.

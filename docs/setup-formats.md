# Input formats

`agentspend ingest` reads three formats. Pick one with `--format`. Each file
holds one JSON object per line, UTF-8. A folder of `.jsonl` or `.json` files,
in small or capital letters, works too, one object per line in each; the
rejects files and summaries of ingest in it are skipped. A line that cannot be
read goes to a
rejects file with its line number and reason. A line with the same id as an
earlier one is counted as a duplicate and dropped.

```bash
agentspend ingest responses.jsonl --format claude -o records.jsonl
agentspend report records.jsonl --by model
```

## The three formats

`jsonl` is the record format of agentspend. All fields are listed in
[record-format.md](record-format.md).

```json
{"call_id": "call-0001", "ts": "2026-12-21T09:15:00Z", "agent": "planner", "project": "docs-site", "task_id": "task-0001", "maker": "claude", "model": "claude-sonnet-5-6", "input_tokens": 1200, "output_tokens": 300, "cache_read_tokens": 500, "cache_write_tokens": 0}
```

`openai` is a response body from an OpenAI-compatible chat API.

```json
{"id": "resp-example-01", "created": 1797844500, "model": "demo-large", "usage": {"prompt_tokens": 1200, "completion_tokens": 300, "prompt_tokens_details": {"cached_tokens": 1000}}, "metadata": {"agent": "planner", "project": "docs-site", "task_id": "task-0001"}}
```

`claude` is a response body of the Messages API. The body carries no time, so
add `ts` (ISO 8601 with a timezone) when you save it. The price in force at
`ts` is the one used.

```json
{"ts": "2026-12-21T09:15:00Z", "type": "message", "id": "msg_example_01", "model": "claude-sonnet-5-6", "usage": {"input_tokens": 12, "output_tokens": 640, "cache_read_input_tokens": 40000, "cache_creation_input_tokens": 3000, "cache_creation": {"ephemeral_5m_input_tokens": 1000, "ephemeral_1h_input_tokens": 2000}, "service_tier": "standard", "speed": "standard", "inference_geo": "global"}, "metadata": {"agent": "planner", "project": "docs-site", "task_id": "task-0001"}}
```

## Agent, project and task

A `jsonl` line carries `agent`, `project` and `task_id` itself, and all three
are required.

For `openai` and `claude`, add a `metadata` object to the line with `agent`,
`project`, `task_id` and, if you like, `session_id`. A name that is not given
becomes `unknown`. A line is rejected when `metadata` is no object or when
`agent`, `project`, `task_id` or `session_id` in it is not text.

## Fields that may be missing

| Format | A line is rejected without | May be missing |
|---|---|---|
| `jsonl` | `ts`, `agent`, `project`, `task_id`, `maker`, `model`, `input_tokens`, `output_tokens` | `call_id`, `session_id`, cache counts, `reported_cost`, `synthetic` |
| `openai` | `created`, `model`, `usage.prompt_tokens`, `usage.completion_tokens` | `id`, `cached_tokens`, `metadata` |
| `claude` | `ts`, `model`, `usage.input_tokens`, `usage.output_tokens` | `type`, `id`, cache counts, `cache_creation`, `service_tier`, `speed`, `inference_geo`, `metadata` |

- No id: the record is kept and counted as `missing_call_id`. It cannot be
  checked for duplicates.
- No cache count: it means "not reported", not zero, and costs nothing.
- No `cache_creation`: the split between five-minute and one-hour cache writes
  is unknown. The report prices all writes at the five-minute price and counts
  them when the two prices differ. A budget check also tries the one-hour
  price, see [budgets.md](budgets.md).

A `claude` line is also rejected when the two parts of `cache_creation` do not
add up to `cache_creation_input_tokens`, when a part is above that total or
has no total, when `type` is there and is not `message`, or when
`service_tier`, `speed` or `inference_geo` is empty text.

A token count in a `jsonl` line that is given as text must be plain digits.

## Calls at another price

The packaged price table holds list prices only. A `claude` call is not billed
at list price when `service_tier` or `speed` is there and is not `standard`,
or when `inference_geo` is `us`. Case and blanks at the ends do not matter. The
reader then adds the reason to the model
name, for example `claude-opus-5-6 (batch)` or `claude-opus-5-6 (fast, us)`.
The table has no such row, so the report lists the call as unpriced and leaves
it out of the total. It does not guess a price.

To price these calls, copy `agentspend/prices.yaml` from the repository and add
a row whose `model` is the name exactly as the report shows it. The numbers
below are placeholders. Use the prices you pay and say where they came from.

```yaml
  - model: "claude-opus-5-6 (batch)"
    maker: claude
    effective_from: "2026-12-21T00:00:00Z"
    input_per_m: "1.00"
    output_per_m: "5.00"
    cache_read_per_m: "0.10"
    cache_write_per_m: "1.25"
    cache_write_1h_per_m: "2.00"
    source_url: https://example.com/your-price
    checked: "2026-12-21"
```

A file given with `--prices` replaces the packaged table, so keep the rows you
still need. Pass it to both commands:

```bash
agentspend ingest responses.jsonl --format claude -o records.jsonl --prices prices.yaml
agentspend report records.jsonl --by model --prices prices.yaml
```

## What ingest writes

With `-o records.jsonl`, in the folder of that file:

- `records.jsonl`: the records that were kept.
- `records.rejects.jsonl`: the rejected lines. It is there only when a line
  was rejected; one left by an earlier run is removed.
- `records.ingest-summary.json`: the counts of this run. The report reads it.

Each file is written under a temporary name and renamed at the end: rejects,
records, summary. The old rejects file and summary are moved aside first. If the
run fails, or gets Ctrl-C, SIGTERM or SIGHUP, before the records file is renamed
they are put back. After that the records file is new and no old summary is
left. A run that keeps no record is an error: beside a records file it changes
nothing, else it writes the rejects file. Ingest will not write over its input,
into the input folder, to the name of a side file, or where the side files
belong to another records file, such as `records.json`.

Each run replaces the records file, so give a folder to read several files at
once. Two runs to the same output at the same time can mix, so run one after
the other.

## Not read

- Streaming event logs.
- Agent session files in which one message sits on several lines.
- Per-search fees. They are not in the token counts.

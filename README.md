# agentspend

Prices AI agent usage records and reports spend by agent, project, model, day and task.

[![ci](https://github.com/wenormal/agentspend/actions/workflows/ci.yml/badge.svg)](https://github.com/wenormal/agentspend/actions/workflows/ci.yml) MIT licence. Requires Python 3.10 or newer.

Phase 1 of 3. Version v0.1.1. Early release: the parts listed under Works now are tested; the rest is on the roadmap.

## Works now

- Ingest generic JSONL and OpenAI-compatible usage records.
- Bad lines are rejected with line numbers, duplicates dropped, missing ids flagged.
- Price with a dated table. No real prices ship; you add rows.
- `agentspend report` by agent, project, model, day or task.
- `agentspend demo` runs on 4,000 synthetic records.

## Results

| Measured | Result | Set |
|---|---|---|
| Arithmetic check | Not yet measured, planned for v0.2.0 | None yet |
| 1,000,000-record ingest and report time | Not yet measured, planned for v0.3.0 | None yet |

## What you see

```text
Agent spend report
Period:         2026-10-01 to 2026-11-29 (UTC)
Records:        4,000
Total spend:    82.00 USD (incomplete: 1 model has no price)
Cache hit rate: 22.1% (cache read / (input + cache read + cache write))
Cost per task:  0.1317 USD (mean over 456 fully priced tasks)
Newest record:  2026-11-29 23:43 UTC

Data checks
  missing_call_id: 2
    (counted in totals, cannot be checked for duplicates)
  unpriced_models: 1
    (demo-x, 243 records; their cost is not in the total)
  duplicates_dropped: 1
  rejected: 0

Spend by agent (USD)
  Agent       Spend   Share  Records
  reviewer    37.54   45.8%    1,193
  planner     35.26   43.0%      772
  triage       5.24    6.4%    1,208
  summariser   3.95    4.8%      827
  Total       82.00  100.0%    4,000

Computed from recorded tokens and prices.yaml (checked 2026-12-01).
Not a bill.
Every record in this report is synthetic demo data.

Wrote agentspend-demo/records.jsonl (4,000 synthetic records).
Next: agentspend report agentspend-demo/records.jsonl --by model
```

## Try it

```bash
pip install "git+https://github.com/wenormal/agentspend@v0.1.1"
agentspend demo
```

From a clone: `pip install .`

The demo writes synthetic records to a folder, then prints the report
for them: data checks first, spend by agent below.

To use your own data, add price rows to a price file (the format is in
[docs/record-format.md](docs/record-format.md)), then:

```bash
agentspend ingest usage.jsonl --format jsonl -o records.jsonl \
  --prices prices.yaml
agentspend report records.jsonl --by model --prices prices.yaml
```

Use `--format openai` for OpenAI-compatible response bodies.
The input formats, with an example line each: [docs/setup-formats.md](docs/setup-formats.md).

## Coming next

Next release (v0.2.0):

- Budgets and `budget check`.
- A second maker adapter, tested on recorded fixtures.
- A log tailer.
- The arithmetic-check number.

The HTML dashboard and the scale number arrive in v0.3.0.

Later phases: [ROADMAP.md](ROADMAP.md).

## How it works

```text
usage records  one JSON line per model call, any adapter
     |
     v
price table    dated rows; an unknown model is an error
     |
     v
report         totals by agent, project, model, day, task
```

## Design choices

- Dated price table, because prices change and each record keeps the price in force on its day.
- An unknown model is an error, not 0, because a silent 0 hides spend; the report marks the total incomplete.
- None is not 0 for cache fields, because "not reported" and "reported zero" are different facts.
- Money is Decimal, never float, because totals must add up to the cent.
- Bad lines are rejected with line numbers, because a quiet skip hides lost spend.

One-page summary: [docs/QUICKTEACH.md](docs/QUICKTEACH.md).

## Maker support

| Maker | Status | Tested on |
|---|---|---|
| Claude | Tested | Generic JSONL format, 12 recorded calls, claude-opus-5-5, 2026-12-20 |
| OpenAI-compatible responses | Untested | Contributions welcome. |

## Limits

Not in this release:

- Budgets.
- A second maker adapter.
- Log tailing.
- The HTML dashboard.
- Real list prices.

## Tests and proof

Run the tests with `make test`. The same command runs in CI on Linux and
macOS (Python 3.10 and 3.12); the badge at the top shows its state.
[CLAIMS.md](CLAIMS.md) lists each tested claim with its record id.

## Releases

[CHANGELOG.md](CHANGELOG.md), [ROADMAP.md](ROADMAP.md). Latest: v0.1.1.

## Contributing

Issues welcome.

## Licence

MIT. See LICENSE.

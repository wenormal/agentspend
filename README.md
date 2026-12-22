# agentspend

Prices AI agent usage records, checks monthly budgets and reports spend.

[![ci](https://github.com/wenormal/agentspend/actions/workflows/ci.yml/badge.svg)](https://github.com/wenormal/agentspend/actions/workflows/ci.yml) MIT licence. Requires Python 3.10 or newer.

Phase 2 of 4. Version v0.2.0. Early release: the parts listed under Works now are tested; the rest is on the roadmap.

## Works now

- Ingest generic JSONL, OpenAI-compatible responses and one more maker's responses, named in the maker table.
- Ingest writes a records file whole or not at all, drops duplicates and flags missing ids.
- A line that cannot be read is set aside with its number and a reason.
- Price with a dated table. List prices for one maker ship with their source and date.
- `agentspend budget check` answers yes, no or cannot decide before a call is made.
- `agentspend report` by agent, project, model, day or task, and the rows add up to the total.

## Results

Measured 2026-12-22 UTC on commit 1b86600.

| Measured | Result | Set |
|---|---|---|
| Job totals | 1,942 of 2,041 costs equal (95.1%) | recorded agent jobs, private log |
| Message by message | 53 of 54 costs equal (98.1%) | 863 recorded messages, private |
| 1,000,000-record ingest and report time | Not yet measured, planned for v0.3.0 | None yet |

Job totals: the token totals of 2,041 finished jobs were priced with this
code and compared with the cost the agent runner reported, to 0.000001 USD.
Of the 99 that differ, 98 were reported higher and 1 lower, and the cause
is not known. The log holds 7,396 finished jobs from 2026-10-11 to
2026-12-22 (UTC), and 5,355 were left out:

- 2,807 name several models or none.
- 1,721 used a model with no price row.
- 682 used a model whose price depends on the length of each prompt, while the log has one total per job.
- 115 were resumed sessions, none of which matched.
- 30 are not marked as fresh or resumed.

With the 115 resumed sessions counted as misses it is 1,942 of 2,156
(90.1%). The log does not split cache writes, so this check took every one
as a one-hour write. The report prices a write with no split at the
five-minute price and says how many there are, so its total for the same
log would be lower.

Message by message: recorded response messages were read with
`agentspend ingest` and the response reader. The priced messages of each job
were added up and compared with the cost reported for that job, to 0.000001
USD. In one week, 482 of 534 jobs had messages that add up to the job's own
token totals. From those, 54 jobs were drawn, across five models with at
most 12 per model: 863 messages, and no line was rejected. Jobs whose
messages did not add up were left out of the draw, so this does not show
that a log holds every message. The one miss was reported at 9.5 times the
price computed here, and the cause is not known. All cache writes were
one-hour writes, so this does not check the five-minute price.

Both checks compare two calculations. Neither is a check against a bill.
The rows are private, so these numbers cannot be repeated from here. You can
run the costs worked out by hand in [tests/test_price.py](tests/test_price.py).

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
  triage       5.25    6.4%    1,208
  summariser   3.95    4.8%      827
  Total       82.00  100.0%    4,000

Computed from recorded tokens and prices.yaml (checked 2026-12-01).
Not a bill.
Every record in this report is synthetic demo data.

Wrote agentspend-demo/records.jsonl (4,000 synthetic records).
Next: agentspend report agentspend-demo/records.jsonl \
  --prices agentspend-demo/prices.yaml --by model
```

## Try it

```bash
pip install "git+https://github.com/wenormal/agentspend@v0.2.0"
agentspend demo
```

From a clone: `pip install .`

The demo writes synthetic records to a folder, then prints the report
for them: data checks first, spend by agent below.

To use your own data, ingest it and report with the packaged prices:

```bash
agentspend ingest usage.jsonl --format jsonl -o records.jsonl
agentspend report records.jsonl --by model
```

Other models need a price row: [docs/record-format.md](docs/record-format.md).

The input formats, with an example line each: [docs/setup-formats.md](docs/setup-formats.md).

A budget check needs a `budgets.yaml` with one cap:

```yaml
currency: USD
budgets:
  - agent: planner
    monthly_cap: "50.00"
```

Ask before a call:

```bash
agentspend budget check records.jsonl --agent planner --estimate 0.05
```

Exit code 0 is allowed, 1 is refused, 2 is cannot decide or an error
([docs/budgets.md](docs/budgets.md)).

## Coming next

Next release (v0.3.0):

- The HTML dashboard.
- The scale number: ingest and report time for 1,000,000 records.

Later phases: [ROADMAP.md](ROADMAP.md).

## How it works

```text
usage records  one JSON line per model call, any adapter
     |
     v
price table    dated rows; an unknown model is an error
     |
     +--> report        totals by agent, project and more
     |
     +--> budget check  monthly cap: yes, no, cannot decide
```

## Design choices

- Dated price table, because prices change and each record keeps the price in force on its day.
- An unknown model is an error, not 0, because a silent 0 hides spend; the report marks the total incomplete.
- None is not 0 for cache fields, because "not reported" and "reported zero" are different facts.
- Money is Decimal, never float, because totals must add up to the cent.
- A budget check says cannot decide when a price is missing or uncertain, because a guess can let a run go over its cap.

One-page summary: [docs/QUICKTEACH.md](docs/QUICKTEACH.md).

## Maker support

| Maker | Status | Tested on |
|---|---|---|
| Claude | Tested | Generic JSONL format, 12 recorded calls, claude-opus-5-5, 2026-12-20. The response reader also read the 863 recorded messages of the message by message check, whose rows are private. |
| OpenAI-compatible responses | Untested | Contributions welcome. |

## Limits

- Prices are list prices, so discounts, batch, fast mode, regional prices and per-search fees are not in the total.
- The reader for one more maker's responses, named in the maker table, shows a call marked as batch, another service tier, fast mode or US region as unpriced.
- A budget check holds nothing back, so two agents that ask at once can both hear yes.
- Caps are per month, not per session.
- No log tailing, streaming logs or agent session files.
- No HTML dashboard yet.
- List prices for one maker only.
- A rejected line is not counted. The report and the budget check say so when the ingest summary is beside the records file.
- Names must match exactly. A budget check allows a name with no cap, unless it differs from a capped name only by case.
- The rows of a table are rounded so that they add up, so a row can differ by one last digit.

## Tests and proof

Run the tests with `make test`. The same command runs in CI on Linux and macOS (Python 3.10 and 3.12); the badge at the top shows its state.
[CLAIMS.md](CLAIMS.md) lists each claim that has a public record, with its record id. The two checks under Results have none.

## Releases

[CHANGELOG.md](CHANGELOG.md), [ROADMAP.md](ROADMAP.md). Latest: v0.2.0.

## Contributing

Issues welcome.

## Licence

MIT. See LICENSE.

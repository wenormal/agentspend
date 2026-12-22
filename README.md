# agentspend

Prices AI agent usage records, checks monthly budgets and reports spend, in the terminal and on one HTML page.

[![ci](https://github.com/wenormal/agentspend/actions/workflows/ci.yml/badge.svg)](https://github.com/wenormal/agentspend/actions/workflows/ci.yml) MIT licence. Requires Python 3.10 or newer.

Phase 3 of 4. Version v0.3.0. Early release: the parts listed under Works now are tested; the rest is on the roadmap.

![Agent spend page of the demo, 2026-10-01 to 2026-11-29. Total spend 81.48 USD, incomplete because 1 model has no price. 1 of 4 caps is at cap. Cost per task 0.1253 USD. Cache hit rate 22.4%. Budgets: reviewer 15.91 of 15.00 USD, at cap; docs-site at least 10.24 of 20.00 USD, cannot decide; planner 14.75 of 17.00 USD, near cap; triage 2.12 of 5.00 USD, under cap. Below them, one bar per day.](docs/dashboard.png)

The first part of the page that `agentspend demo` writes, with synthetic data.

## Works now

- Ingest generic JSONL, OpenAI-compatible responses and one more maker's responses, named in the maker table.
- Ingest writes a whole records file or none, drops duplicates and sets unreadable lines aside with a reason.
- Price with a dated table. List prices for one maker ship with their source and date.
- `agentspend budget check` answers yes, no or cannot decide before a call is made.
- `agentspend report` by agent, project, model, day or task, and the rows add up to the total.
- `agentspend html` writes the report as one page that opens offline and has no script.

## Results

| Measured | Result | Set |
|---|---|---|
| Job totals | 1,942 of 2,041 costs equal (95.1%) | recorded agent jobs, private log |
| Message by message | 53 of 54 costs equal (98.1%) | 863 recorded messages, private |
| 1,000,000-record run | ingest 56 s, report 30 s, page 41 s, at most 175 MB of memory | synthetic records, can be repeated |

Measured 2026-12-22 UTC on commit 42b117e.

- Equal means equal to 0.000001 USD, against the cost that the agent runner reported for the job. The cause of the misses is not known.
- Job totals leaves out 5,355 of 7,396 jobs. With its 115 resumed sessions counted as misses it is 1,942 of 2,156 (90.1%).
- Message by message covers only jobs whose messages add up to the job's own token totals.
- Job totals and Message by message are not checks against a bill, and their rows are private. The costs worked out by hand in [tests/test_price.py](tests/test_price.py) can be run from here.
- Each 1,000,000-record figure is the slower or larger of two runs on a busy Intel Mac with Python 3.12. Repeat it with `python -m agentspend.bench 1000000`. The bench runs on macOS and Linux.
- How each result was measured and what it does not show: [docs/checks.md](docs/checks.md).

## What you see

```text
Agent spend report
Period:         2026-10-01 to 2026-11-29 (UTC)
Records:        4,000
Total spend:    81.48 USD (incomplete: 1 model has no price)
Cache hit rate: 22.4% (cache read / (input + cache read + cache write))
Cost per task:  0.1253 USD (mean over 520 fully priced tasks)
Newest record:  2026-11-29 23:54 UTC

Data checks
  missing_call_id: 2
    (counted in totals, cannot be checked for duplicates)
  unpriced_models: 1
    (demo-x, 161 records; their cost is not in the total)
  duplicates_dropped: 1
  rejected: 0

Spend by agent (USD)
  Agent       Spend   Share  Records
  reviewer    36.67   45.0%    1,179
  planner     35.83   44.0%      786
  triage       5.21    6.4%    1,239
  summariser   3.77    4.6%      796
  Total       81.48  100.0%    4,000

Computed from recorded tokens and prices.yaml (checked 2026-12-01).
Not a bill.
Every record in this report is synthetic demo data.

Wrote agentspend-demo/records.jsonl (4,000 synthetic records).
Wrote agentspend-demo/dashboard.html (open it in a browser).
Next: agentspend report agentspend-demo/records.jsonl \
  --prices agentspend-demo/prices.yaml --by model
```

The demo also writes the report as a page, `agentspend-demo/dashboard.html`. The picture at the top shows its first part.

## Try it

```bash
pip install "git+https://github.com/wenormal/agentspend@v0.3.0"
agentspend demo
```

From a clone: `pip install .`

The demo writes synthetic records, prices, caps and a page to
`agentspend-demo`, then prints the report: data checks first, spend by
agent below. Open `agentspend-demo/dashboard.html` in a browser.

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

Write the report as one page, with the caps:

```bash
agentspend html records.jsonl --budgets budgets.yaml
```

What the page shows: [docs/dashboard.md](docs/dashboard.md).

## Coming next

Next release (v1.0.0):

- The record format is frozen.

The roadmap: [ROADMAP.md](ROADMAP.md).

## How it works

```text
usage records  one JSON line per model call, any adapter
     |
     v
price table    dated rows; an unknown model is an error
     |
     +--> report        totals by agent, project and more
     |
     +--> html          the report as one page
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
| Claude | Tested | Generic JSONL format, 12 recorded calls, claude-opus-5-5, 2026-12-20. The response reader also read the 863 recorded messages of the message by message check, whose rows are private; [docs/checks.md](docs/checks.md) says how and on which commit. |
| OpenAI-compatible responses | Untested | Contributions welcome. |

## Limits

- Prices are list prices, so discounts, batch, fast mode, regional prices and per-search fees are not in the total.
- The reader for one more maker's responses, named in the maker table, shows a call marked as batch, another service tier, fast mode or US region as unpriced.
- Caps are per month, not per session. A budget check holds nothing back, so two agents that ask at once can both hear yes.
- No log tailing, streaming logs or agent session files.
- The page shows agent, project and task names as they are in the records, so read it before you share it.
- The page shows one moment and does not refresh.
- Memory grows with the number of call ids and tasks.
- List prices for one maker only.
- A rejected line is not counted. The report and the budget check say so when the ingest summary is beside the records file. Without it, a budget check cannot tell whether lines were rejected, and does not say so.
- Names must match exactly. A budget check allows a name with no cap, unless it differs from a capped name only by case.
- The rows of a table are rounded so that they add up, so a row can differ by one last digit.

## Tests and proof

Run the tests with `make test`. The same command runs on GitHub on Linux with Python 3.10 and 3.12; the badge at the top shows its state. On a Mac the tests run before each release, with Python 3.12 only.
[CLAIMS.md](CLAIMS.md) lists each claim that has a public record, with its record id. Job totals and Message by message, under Results, have none.

## Releases

[CHANGELOG.md](CHANGELOG.md), [ROADMAP.md](ROADMAP.md). Latest: v0.3.0.

## Contributing

Issues welcome.

## Licence

MIT. See LICENSE.

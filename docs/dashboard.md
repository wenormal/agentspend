# The HTML page

`agentspend html` writes the report as one HTML file that opens offline.

```sh
agentspend html records.jsonl --budgets budgets.yaml
```

| Flag | Meaning |
|---|---|
| `-o FILE`, `--out FILE` | page to write; default `agentspend-YYYY-MM-DD.html` |
| `--prices PATH` | price file; default is the packaged one |
| `--budgets PATH` | budgets file; without it no cap is shown |
| `--since YYYY-MM-DD`, `--until YYYY-MM-DD` | first and last day, inclusive, UTC |
| `--as-of TIME` | report time as `YYYY-MM-DDTHH:MM:SSZ`; default is now |
| `--stale-after DAYS` | age at which the banner shows; default 7 |
| `-h`, `--help` | show the help |

It writes onto a file that exists only when that file is empty or is a page of
agentspend. This holds for the default name too. It never writes over an input
or a file of ingest.

## What each part answers, top to bottom

1. Header: which days, how many records, which currency, and how new the data
   is. It reads `Newest record in the ledger` when the newest record of the
   period is not the newest of the ledger. Tags say when the data is synthetic
   or the total is incomplete.
2. Four cards: total spend, budgets, cost per task and cache hit rate.
3. Budgets: how much of each monthly cap is used, the worst first. It counts
   the whole month of `--until`, else of the newest record. With `--budgets`, it
   also shows when the period holds no record.
4. Spend by day: when the money went, as a chart and a table.
5. Spend by agent, project and model: who and what spent it.
6. Cache hit rate by model: how much input was read from cache.
7. Most expensive tasks.
8. Data checks: what may be wrong or missing in the figures.
9. Prices used: each price row, its date and its source.
10. Footer: how costs are worked out. They are not bills.

## Status words

Each cap has one status. It matches the exit code of `agentspend budget check`
for the same month with an estimate of 0. The page holds nothing back.

| Status | When | Exit code |
|---|---|---|
| At cap: new calls are refused | priced spend is at or over the cap | 1 |
| Cannot decide | a missing price or cache write split could change the answer | 2 |
| Near cap | 80 percent of the cap or more is used | 0 |
| Under cap | less than that | 0 |

When the month of the caps is not the UTC month of the report time, a line under
the heading names both months, and `At cap` stands without the words on new
calls.

A row that counts cache writes with no split at the one-hour price says so,
since that is higher than the price in the tables.

## Banner and marks

The banner `Data may be out of date` shows when the newest record is more than
`--stale-after` days older than the report time. Data checks says when the
ledger has records from after the report time.

- `n/a`: there is no figure, for example because no price applies.
- A grey mark in the chart: a day with no records.
- A striped mark in the chart: a day whose records have no price.

## What is cut

- The chart shows the last 92 days. The table under it lists each day that has
  records.
- The tables by agent, project and model show 8 rows, then one row, Other.
  With more names, a long table follows. It holds 200 rows, then Other.
- The task table shows 10 tasks, then Other.

The Other rows keep the rest, so the totals still add up.

## Offline and repeatable

The page holds no script and asks nothing from the network. This tag in it
enforces that:

```html
<meta http-equiv="Content-Security-Policy"
  content="default-src 'none'; style-src 'unsafe-inline'; img-src data:">
```

The source addresses of prices are text, not links. The same input files, flags and
`--as-of` give the same file, with the same version of agentspend.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | the page was written, also when a cap is reached |
| 1 | internal error |
| 2 | usage error, or an input that cannot be used |
| 128 plus the signal number | a stop signal ended the command |

## What it does not do

- It does not refresh and has no filter. Pick days with `--since`, `--until`.
- This repository has no test that opens the page in a browser.
- It does not hide names. Agent, project and task names show as they are in
  the records, so read it before you share it.

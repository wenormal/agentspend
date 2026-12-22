# How the costs were checked

Measured 2026-12-22 UTC on commit 42b117e.

Two checks compare the costs worked out by this code with the costs that the
agent runner reported. Equal means equal to 0.000001 USD. Both were run again
on commit 42b117e on 2026-12-22 UTC with the same counts. A third section, the
large run, measures time and memory, not costs.

## Job totals

**Compared.** The token totals of each finished job were priced with this code
and compared with the cost reported for that job.

**How many.** 1,942 of 2,041 costs equal (95.1%). The job totals cover four
models. The log holds 7,396 finished jobs from 2026-10-11 to 2026-12-22 (UTC).

**Left out.** 5,355 jobs:

- 2,807 name several models or none.
- 1,721 used a model with no price row.
- 682 used a model whose price depends on the length of each prompt, while the
  log has one total per job.
- 115 were resumed sessions, none of which matched.
- 30 are not marked as fresh or resumed.

**Misses.** Of the 99 that differ, 98 were reported higher and 1 lower. The
cause is not known. With the 115 resumed sessions counted as misses it is
1,942 of 2,156 (90.1%).

**Does not show.** It does not cover the jobs left out. The log does not
split cache writes, so this check took every one as a one-hour write. The
report does not do that. It prices a write with no split at the five-minute
price and says how many there are, so its total for the same log would be
lower.

## Message by message

**Compared.** Recorded response messages were read with `agentspend ingest`
and the response reader. The priced messages of each job were added up and
compared with the cost reported for that job.

**How many.** 53 of 54 costs equal (98.1%). The 54 jobs hold 863 messages
across five models, at most 12 jobs per model. No line was rejected. Four
models had 12 of 12, 12 of 12, 12 of 12 and 6 of 6 equal. The fifth had 11 of
12.

**Left out.** In one week, 482 of 534 jobs had messages that add up to the
job's own token totals. The 54 jobs were drawn from those 482. The other 52
were not drawn, because their messages did not add up.

**Misses.** The one miss was reported at 9.5 times the price worked out here.
The cause is not known.

**Does not show.** Jobs whose messages did not add up were not drawn, so this
does not show that a log holds every message. All cache writes were one-hour
writes, so the five-minute price is not checked.

## The large run

**Measured.** Wall time, CPU time and peak memory of `ingest`, `report` and
`html`, each in a process of its own, on 2026-12-22 UTC on commit 42b117e.

```sh
python -m agentspend.bench 1000000
```

The bench runs on macOS and Linux.

**How many.** Two runs, one after the other. Each run had 1,000,000 lines:
999,900 records and 100 duplicates. In both, the totals of the report and the
page were equal. The usage file was 373.49 MB and the page 0.03 MB.

| step | run 1: wall s, CPU s, peak MB | run 2: wall s, CPU s, peak MB |
|---|---|---|
| ingest | 55.79, 53.90, 156.5 | 52.67, 51.30, 156.5 |
| report | 29.09, 28.91, 79.8 | 29.54, 29.37, 77.6 |
| html | 40.23, 40.06, 168.9 | 39.30, 39.04, 174.9 |

The machine was a Mac with an Intel Xeon W (10 cores, 3.0 GHz) and Python
3.12.16. It had other work, with a load average of 10 to 16, and the runs had
the lowest priority. The README shows the larger wall time and peak memory of
the two runs, rounded up to whole seconds and MB.

**Does not show.** The records are synthetic, with 3 models, 4 agents and 60
days. It is one machine. Other input formats were not measured.

## What neither cost check is

Neither cost check is a check against a bill. Their rows are private, so these
counts cannot be repeated from here. What you can run instead are the costs worked
out by hand in [tests/test_price.py](../tests/test_price.py).

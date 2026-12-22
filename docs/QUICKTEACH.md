# agentspend in one page

## 1. The problem

Agent spend hides in many logs and price sheets. Each agent writes its
own usage log, each maker prices tokens differently, and prices change.
Adding it up by hand gives a number nobody can check.

## 2. Three boxes

- Ingest: read usage files, reject bad lines, drop duplicates.
- Price: apply the price in force on the day of each record.
- Show: report spend by agent, project, model, day or task, in the
  terminal or on one HTML page, and check a monthly budget.

## 3. The numbers

Same as the README Results table.

Measured 2026-12-22 UTC on commit 42b117e.

- Job totals: 1,942 of 2,041 costs equal (95.1%)
- Message by message: 53 of 54 costs equal (98.1%)
- 1,000,000-record run: ingest 56 s, report 30 s, page 41 s, at most 175 MB of memory

5,355 of the 7,396 jobs in the log were left out. With the resumed
sessions counted as misses, job totals is 1,942 of 2,156 (90.1%).
The 1,000,000-record run uses synthetic records and can be repeated.
[checks.md](checks.md) says how each result was measured.

## 4. Choices and why

- Dated price table, because prices change and each record keeps the price in force on its day.
- An unknown model is an error, not 0, because a silent 0 hides spend; the report marks the total incomplete.
- None is not 0 for cache fields, because "not reported" and "reported zero" are different facts.
- Money is Decimal, never float, because totals must add up to the cent.
- A budget check says cannot decide when a price is missing or uncertain, because a guess can let a run go over its cap.

## 5. Questions this design has to answer

How do you set an agent budget? Put a monthly cap for an agent or a
project in `budgets.yaml`, then run `agentspend budget check` before a
call. Go on only when it exits 0. A check holds nothing back, so two
agents that ask at once can both hear yes. See [budgets.md](budgets.md).

How do you cut cost without cutting quality? The report shows where
spend goes (by agent, model and task) and the cache hit rate. It does
not measure quality, so it can point at a change but cannot prove the
change is safe.

How do you trust the numbers? Each total is computed from recorded tokens
and a dated price file. The report says when a price is missing and, if it
finds the ingest summary, when a line was rejected. Two checks, set out in
[checks.md](checks.md), found 1,942 of 2,041 job totals and 53 of 54 jobs
added up message by message equal to the reported cost. Neither of these two
is a check against a bill, their rows are private, and the cause of the misses is not
known.

## 6. Next

v1.0.0 freezes the record format. See [../ROADMAP.md](../ROADMAP.md).

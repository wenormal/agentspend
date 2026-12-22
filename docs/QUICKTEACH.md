# agentspend in one page

## 1. The problem

Agent spend hides in many logs and price sheets. Each agent writes its
own usage log, each maker prices tokens differently, and prices change.
Adding it up by hand gives a number nobody can check.

## 2. Three boxes

- Ingest: read usage files, reject bad lines, drop duplicates.
- Price: apply the price in force on the day of each record.
- Show: report spend by agent, project, model, day or task, and check
  a monthly budget.

## 3. The numbers

Same as the README Results table.

Measured 2026-12-21 on commit 22bd939.

- Arithmetic check: 1,942 of 2,041 costs equal (95.1%)
- 1,000,000-record ingest and report time: Not yet measured, planned for v0.3.0

5,355 of the 7,396 jobs in the log were left out; the README
[Results](../README.md#results) says why and what the number does not prove.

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
and a dated price file, and the report says when it is incomplete. In the
arithmetic check, 1,942 of 2,041 recorded jobs got the same cost as the
agent runner reported. The cause of the other 99 is not known. It is not
a check against a bill.

## 6. Next

The HTML dashboard and the scale number in v0.3.0. v1.0.0 freezes the
record format. See [../ROADMAP.md](../ROADMAP.md).

# agentspend in one page

## 1. The problem

Agent spend hides in many logs and price sheets. Each agent writes its
own usage log, each maker prices tokens differently, and prices change.
Adding it up by hand gives a number nobody can check.

## 2. Three boxes

- Ingest: read usage files, reject bad lines, drop duplicates.
- Price: apply the price in force on the day of each record.
- Show: report spend by agent, project, model, day or task.

## 3. The numbers

Same as the README Results table.

- Arithmetic check: Not yet measured, planned for v0.2.0
- 1,000,000-record ingest and report time: Not yet measured, planned for v0.3.0

## 4. Choices and why

- Dated price table, because prices change and each record keeps the price in force on its day.
- An unknown model is an error, not 0, because a silent 0 hides spend; the report marks the total incomplete.
- None is not 0 for cache fields, because "not reported" and "reported zero" are different facts.
- Money is Decimal, never float, because totals must add up to the cent.
- Bad lines are rejected with line numbers, because a quiet skip hides lost spend.

## 5. Questions this design has to answer

How do you set an agent budget? Not in v0.1.0. v0.2.0 adds budgets and
`budget check`, built on the same priced records the report reads.

How do you cut cost without cutting quality? The report shows where
spend goes (by agent, model and task) and the cache hit rate. It does
not measure quality, so it can point at a change but cannot prove the
change is safe.

How do you trust the numbers? Each total is computed from recorded tokens
and a dated price file, and the report says when it is incomplete. The
arithmetic-check number that tests this is not measured yet, planned for
v0.2.0.

## 6. Next

Budgets, a second maker adapter, a log tailer and the arithmetic check in
v0.2.0. The HTML dashboard and the scale number in v0.3.0. See
[../ROADMAP.md](../ROADMAP.md).

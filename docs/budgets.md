# Budgets

`agentspend budget check` answers one question before a call is made: may
this agent, or this project, spend a little more this month?

## The file

`budgets.yaml` holds one currency and a list of monthly caps.

```yaml
currency: USD
budgets:
  - agent: planner
    monthly_cap: "50.00"
  - project: docs-site
    monthly_cap: "200.00"
```

Each entry names exactly one of `agent` or `project`. A cap is a decimal
string above zero. An unknown key, a repeated key or two caps for one name
make the whole file unusable. The currency must be the one in the price file.
A name with a blank at its start or end is refused with exit code 2, in this
file and in `--agent` or `--project`.

A cap has at most 12 digits before the point and at most 12 decimals. A file
over a limit is refused with exit code 2.

## The command

```sh
agentspend budget check records.jsonl --agent planner --estimate 0.05
```

```text
allowed: planner, 2026-12
spent 41.20 of 50.00 USD, this call 0.05, left after it 8.75
agentspend: warning: planner has used 82.4% of its cap for 2026-12
```

The last line is a warning on stderr: 41.20 is 82.4 percent of 50.00.

Give `--agent` or `--project`, never both. `--estimate` is what you expect the
next call to cost. `--budgets` and `--prices` name other files, and
`--month YYYY-MM` another month.

The page of `agentspend html` shows the same answers for each cap, with an
estimate of 0 ([dashboard.md](dashboard.md)).

An estimate has at most 12 digits before the point, else the exit code is 2.
One with more than 12 decimals is rounded up to 12, so a sum such as
`0.30000000000000004` printed by a program still works.

The answer is decided in this order:

1. No cap for the name, but a cap whose name differs only by upper and lower
   case: cannot decide.
2. No cap for the name: allowed.
3. Priced spend at or over the cap: refused.
4. A record of that name in that month has no price: cannot decide.
5. Spend plus the estimate at or over the cap: refused.
6. Spend at the higher cache write price plus the estimate at or over the
   cap: cannot decide.
7. Otherwise: allowed.

```text
agentspend: error: cannot decide: no cap for "Planner", but there is one for "planner". Use the exact name.
```

A cache write with no split is counted at the higher price, so a figure here
can be above the one in the report. When the two prices give two different
answers, the check says it cannot decide. A refusal holds at the lower price
too, and its line shows the lower figure.

```text
agentspend: error: cannot decide: 1 record of writer in 2026-12 does not say which cache write price applies. Spend is between 0.53 and 0.83 of 0.60 USD, this call 0.05.
```

Spend and the estimate are rounded up and the cap down, so a figure here can
also be a little above the one in the report for that reason. A yes uses as
many decimals as it takes to show that something is left.

## Warnings

A warning goes to stderr and changes neither the answer nor the exit code.

- From 80 percent of the cap on. It uses the spend figure that the answer
  shows: the higher one for a yes, the lower one for a refusal.
- Records of that month under a name that differs from the asked one only by
  case, or by blanks at its ends. They are not counted.
- Lines that ingest rejected, by the summary beside the records file.

```text
agentspend: warning: 1 record of 2026-12 under "Planner" is not counted for "planner"
agentspend: warning: 1 line was rejected at ingest and is not counted. See records.rejects.jsonl
```

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | allowed |
| 1 | refused |
| 2 | cannot decide, a usage error or an internal error |

## Stop a run

Stop on any exit that is not 0, so that "cannot decide" stops the run too.

```sh
if ! agentspend budget check records.jsonl --agent planner --estimate 0.05; then
  echo "the budget check did not say yes, stopping" >&2
  exit 1
fi
echo "go ahead with the call"
```

## Limits

- A check answers for that moment and holds nothing back. Two agents that ask
  at once can both hear yes.
- Caps are per UTC month.
- Caps per session are not in this release.
- A check sees only what is in the records file. A call that is not written
  there is not counted, and one written twice is counted twice.
- A record counts under the name it carries. One with no agent counts under
  `unknown`, so no other cap sees it.
- A name with no cap is allowed, so a typing error in `--agent` passes unless
  it differs from a capped name only by case; the output says "no cap is set
  for <name>".
- A line that ingest rejected is not counted. The check warns and does not
  stop for it.

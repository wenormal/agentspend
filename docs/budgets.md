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

## The command

```sh
agentspend budget check records.jsonl --agent planner --estimate 0.05
```

```text
allowed: planner, 2026-12
spent 41.20 of 50.00 USD, this call 0.05, left after it 8.75
```

Give `--agent` or `--project`, never both. `--estimate` is what you expect the
next call to cost. `--budgets` and `--prices` name other files, and
`--month YYYY-MM` another month.

The answer is decided in this order:

1. No cap for the name: allowed.
2. Priced spend at or over the cap: refused.
3. A record of that name in that month has no price: cannot decide.
4. Spend plus the estimate at or over the cap: refused.
5. Otherwise: allowed.

From 80 percent of the cap on, a warning goes to stderr. Spend and the
estimate are rounded up and the cap down, so a figure here can be a little
above the one in the report.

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
- A cache write with no 5-minute or 1-hour split is priced at the 5-minute
  rate, so the spend may be low.

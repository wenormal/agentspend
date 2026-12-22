"""Synthetic demo data. Every record is marked synthetic; nothing here is real usage.

The data is built to show every data-quality line: one model with no price
(demo-x), two records with no call_id and one duplicate call_id.
"""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from typing import Any

from agentspend.types import Record

AGENTS = ("planner", "reviewer", "triage", "summariser")
PROJECTS = ("docs-site", "data-pipeline", "support-desk")
UNPRICED_MODEL = "demo-x"
MAKER = "demo"
DAYS = 60
START = datetime(2026, 10, 1, tzinfo=timezone.utc)
CALLS_PER_TASK = 6
# Every day is as likely as any other, except a Sunday with no calls and a
# Thursday with about three times as many.
QUIET_DAY = date(2026, 11, 8)
BUSY_DAY = date(2026, 11, 12)
_DAY_WEIGHTS = tuple(
    {QUIET_DAY: 0, BUSY_DAY: 3}.get(START.date() + timedelta(days=i), 1)
    for i in range(DAYS)
)

# Price file shape: per-million-token prices as strings, dated rows. demo-large
# changes price on 2026-11-01, inside the demo period. demo-x has no row.
DEMO_PRICES: dict[str, Any] = {
    "currency": "USD",
    "models": [
        {
            "model": "demo-large",
            "maker": MAKER,
            "effective_from": "2026-01-01T00:00:00Z",
            "input_per_m": "5.00",
            "output_per_m": "25.00",
            "cache_read_per_m": "0.50",
            "cache_write_per_m": "6.25",
            "source_url": "synthetic",
            "checked": "2026-12-01",
        },
        {
            "model": "demo-large",
            "maker": MAKER,
            "effective_from": "2026-11-01T00:00:00Z",
            "input_per_m": "4.00",
            "output_per_m": "20.00",
            "cache_read_per_m": "0.40",
            "cache_write_per_m": "5.00",
            "source_url": "synthetic",
            "checked": "2026-12-01",
        },
        {
            "model": "demo-small",
            "maker": MAKER,
            "effective_from": "2026-01-01T00:00:00Z",
            "input_per_m": "0.50",
            "output_per_m": "2.50",
            "cache_read_per_m": "0.05",
            "cache_write_per_m": "0.625",
            "source_url": "synthetic",
            "checked": "2026-12-01",
        },
    ],
}

# Monthly caps, chosen from the spend of 2026-11 so that each state of a cap
# shows once: at cap, cannot decide, near cap and under cap.
DEMO_BUDGETS: dict[str, Any] = {
    "currency": "USD",
    "budgets": [
        {"agent": "reviewer", "monthly_cap": "15.00"},
        {"project": "docs-site", "monthly_cap": "20.00"},
        {"agent": "planner", "monthly_cap": "17.00"},
        {"agent": "triage", "monthly_cap": "5.00"},
    ],
}

# Which model each agent tends to call: (model, weight).
_MODEL_MIX = {
    "planner": (("demo-large", 82), ("demo-small", 18)),
    "reviewer": (("demo-large", 55), ("demo-small", 40), (UNPRICED_MODEL, 5)),
    "triage": (("demo-small", 96), ("demo-large", 4)),
    "summariser": (("demo-small", 85), ("demo-large", 5), (UNPRICED_MODEL, 10)),
}
_AGENT_WEIGHTS = (20, 30, 30, 20)
# (input low, input high, output low, output high) per model.
_TOKENS = {
    "demo-large": (800, 9000, 150, 2500),
    "demo-small": (300, 4000, 60, 900),
    UNPRICED_MODEL: (400, 5000, 80, 1200),
}


def generate(n: int = 4000, seed: int = 7) -> list[Record]:
    """Return n synthetic Records, deterministic for a seed.

    Two records have no call_id and one repeats the call_id of an earlier
    record, so the list holds n - 1 distinct calls.
    """
    if n < 10:
        raise ValueError("n must be at least 10")
    rng = random.Random(seed)
    days = rng.choices(range(DAYS), weights=_DAY_WEIGHTS, k=n)
    offsets = sorted(day * 86400 + rng.randrange(86400) for day in days)

    task_project: dict[int, str] = {}
    records = []
    for i, offset in enumerate(offsets):
        task_no = i // CALLS_PER_TASK + 1
        project = task_project.setdefault(task_no, rng.choice(PROJECTS))
        agent = rng.choices(AGENTS, weights=_AGENT_WEIGHTS)[0]
        models, weights = zip(*_MODEL_MIX[agent])
        model = rng.choices(models, weights=weights)[0]
        records.append(_record(rng, i, offset, task_no, project, agent, model))

    if not any(r.model == UNPRICED_MODEL for r in records):
        j = rng.randrange(n)
        agent = records[j].agent
        if all(model != UNPRICED_MODEL for model, _ in _MODEL_MIX[agent]):
            agent = "reviewer"
        records[j] = _record(
            rng, j, offsets[j], j // CALLS_PER_TASK + 1,
            records[j].project, agent, UNPRICED_MODEL,
        )

    picks = rng.sample(range(n), 4)
    dup_to, dup_from = max(picks[:2]), min(picks[:2])
    for k in picks[2:]:
        records[k] = replace(records[k], call_id=None)
    records[dup_to] = replace(records[dup_from])
    return records


def _record(rng, i, offset, task_no, project, agent, model):
    in_lo, in_hi, out_lo, out_hi = _TOKENS[model]
    if model == "demo-large":
        cache_read = rng.choice((0, rng.randrange(0, 6000)))
        cache_write = rng.choice((0, rng.randrange(0, 1500)))
    else:
        cache_read = cache_write = None  # this source does not report cache
    return Record(
        call_id=f"demo-{i + 1:06d}",
        ts=START + timedelta(seconds=offset),
        agent=agent,
        project=project,
        task_id=f"task-{task_no:04d}",
        session_id=f"sess-{task_no:04d}",
        maker=MAKER,
        model=model,
        input_tokens=rng.randint(in_lo, in_hi),
        output_tokens=rng.randint(out_lo, out_hi),
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
        reported_cost=None,
        synthetic=True,
    )

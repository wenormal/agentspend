"""The budget example in the README gives the exit codes it names."""

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
TRY_IT = re.search(r"^## Try it\n(.*?)(?=^## )", README, re.M | re.S).group(1)


def agentspend(cwd, *args):
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(ROOT)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    return subprocess.run(
        [sys.executable, "-m", "agentspend", *args],
        cwd=cwd, env=env, capture_output=True, text=True,
    )


def test_the_budget_example_on_demo_records(tmp_path):
    budgets = re.search(r"```yaml\n(.*?)```", TRY_IT, re.S).group(1)
    command = re.search(r"^agentspend (budget check .*)$", TRY_IT, re.M).group(1)
    words = " ".join(TRY_IT.split())
    named = re.search(
        r"Exit code (\d) is allowed, (\d) is refused, (\d) is cannot decide", words)
    allowed, refused, undecided = (int(n) for n in named.groups())

    assert agentspend(tmp_path, "demo", "--out", "demo").returncode == 0
    args = shlex.split(command)
    args[args.index("records.jsonl")] = "demo/records.jsonl"
    args += ["--prices", "demo/prices.yaml"]

    def ask(month, text=budgets):
        (tmp_path / "budgets.yaml").write_text(text, encoding="utf-8")
        return agentspend(tmp_path, *args, "--month", month)

    # A month before the demo records: nothing is spent.
    run = ask("2026-09")
    assert run.returncode == allowed and run.stdout.startswith("allowed: planner")
    # A cap below what the demo planner spends in November.
    run = ask("2026-11", budgets.replace('"50.00"', '"0.01"'))
    assert run.returncode == refused and run.stdout.startswith("refused: planner")
    # The demo planner calls only priced models, so November can be decided.
    run = ask("2026-11")
    assert run.returncode == allowed and run.stdout.startswith("allowed: planner")
    # The demo reviewer calls a model with no price, so it cannot be.
    args[args.index("planner")] = "reviewer"
    run = ask("2026-11", budgets.replace("planner", "reviewer"))
    assert run.returncode == undecided and "cannot decide" in run.stderr

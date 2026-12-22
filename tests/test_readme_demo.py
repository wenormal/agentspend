"""The README shows the real demo output, in the planned section order."""

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
SECTIONS = [
    "Works now", "Results", "What you see", "Try it", "Coming next",
    "How it works", "Design choices", "Maker support", "Limits",
    "Tests and proof", "Releases", "Contributing", "Licence",
]


def block_after(title):
    body = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", README, re.M | re.S).group(1)
    return re.search(r"```text\n(.*?)\n```", body, re.S).group(1)


def test_what_you_see_is_the_real_demo_output(tmp_path):
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(ROOT)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    run = subprocess.run(
        [sys.executable, "-m", "agentspend", "demo", "--out", "agentspend-demo"],
        cwd=tmp_path, env=env, capture_output=True, text=True,
    )
    assert run.returncode == 0, run.stderr
    assert block_after("What you see") == run.stdout.rstrip("\n")


def test_h2_sections_follow_the_layout():
    assert re.findall(r"^## (.+)$", README, re.M) == SECTIONS


def test_one_h1_and_no_placeholders():
    assert len(re.findall(r"^# ", README, re.M)) == 1
    assert README.startswith("# agentspend\n")
    assert "{{" not in README and "}}" not in README


def test_code_lines_fit_a_phone():
    in_code = False
    for line in README.splitlines():
        if line.startswith("```"):
            in_code = not in_code
        elif in_code:
            assert len(line) <= 72, line


def test_how_it_works_diagram_is_60_columns_at_most():
    for line in block_after("How it works").splitlines():
        assert len(line) <= 60, line


def test_works_now_bullets():
    body = re.search(r"^## Works now\n(.*?)(?=^## )", README, re.M | re.S).group(1)
    bullets = [l[2:] for l in body.splitlines() if l.startswith("- ")]
    assert 3 <= len(bullets) <= 6
    assert all(len(b.split()) <= 20 for b in bullets)


def test_tables_have_at_most_three_columns():
    for line in README.splitlines():
        if line.startswith("|"):
            assert len(line.strip("|").split("|")) <= 3, line


def test_the_printed_next_command_shows_the_same_total(tmp_path):
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(ROOT)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))

    def total(text):
        return re.search(r"^Total spend: +([\d,.]+ USD)", text, re.M).group(1)

    demo = subprocess.run(
        [sys.executable, "-m", "agentspend", "demo"],
        cwd=tmp_path, env=env, capture_output=True, text=True, check=True,
    ).stdout
    command = demo[demo.index("\nNext: ") + len("\nNext: "):].rstrip("\n")
    assert all(len(line) <= 60 for line in command.split("\n"))
    assert command.startswith("agentspend report ")
    python = f"{shlex.quote(sys.executable)} -m agentspend"
    run = subprocess.run(
        ["sh", "-c", command.replace("agentspend", python, 1)],
        cwd=tmp_path, env=env, capture_output=True, text=True,
    )
    assert run.returncode == 0, run.stderr
    assert total(run.stdout) == total(demo) == "82.00 USD"

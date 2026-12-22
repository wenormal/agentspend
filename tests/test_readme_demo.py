"""The README shows the real demo output and page, in the planned section order."""

import os
import re
import shlex
import struct
import subprocess
import sys
from pathlib import Path

import pytest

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
    assert total(run.stdout) == total(demo) == "81.48 USD"


def test_the_picture_is_a_bare_png():
    data = (ROOT / "docs" / "dashboard.png").read_bytes()
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(data) < 400_000
    assert struct.unpack(">II", data[16:24]) == (2048, 1820)
    kinds, at = [], 8
    while at < len(data) and kinds[-1:] != [b"IEND"]:
        length = struct.unpack(">I", data[at:at + 4])[0]
        kinds.append(data[at + 4:at + 8])
        at += 12 + length
    assert at == len(data)
    assert kinds[0] == b"IHDR" and kinds[-1] == b"IEND"
    assert len(kinds) > 2 and set(kinds[1:-1]) == {b"IDAT"}


def picture_alt():
    return re.search(r"^!\[([^\]]+)\]\(docs/dashboard\.png\)$", README, re.M).group(1)


def alt_from_page(page):
    """The alt text that the figures of a page call for."""
    text = re.sub(r"<[^>]+>", "", page)

    def found(pattern):
        return re.search(pattern, text, re.M).groups()

    first, last = found(r"^([\d-]{10}) to ([\d-]{10}) \(UTC\)")
    total, why = found(r"^Total spend([\d.,]+ USD)Incomplete: (.+)$")
    at_cap, caps = found(r"^Budgets(\d+) at capof (\d+) caps")
    per_task, = found(r"^Cost per task([\d.]+ USD)")
    hit_rate, = found(r"^Cache hit rate([\d.]+%)")
    rows = re.findall(
        r'<li class="cap"><p><b><bdi>([^<]+)</bdi>.*?<p class="used">(.*?) \([\d.]+%\)</p>'
        r'\s*<p class="status [a-z]+">([^<:]+)', page, re.S)
    budgets = "; ".join(
        f"{name} {re.sub(r'<[^>]+>', '', used)}, {status.lower()}"
        for name, used, status in rows)
    return (
        f"Agent spend page of the demo, {first} to {last}. "
        f"Total spend {total}, incomplete because {why}. "
        f"{at_cap} of {caps} caps is at cap. Cost per task {per_task}. "
        f"Cache hit rate {hit_rate}. Budgets: {budgets}. "
        "Below them, one bar per day."
    )


@pytest.fixture(scope="module")
def demo_page(tmp_path_factory):
    out = tmp_path_factory.mktemp("page") / "agentspend-demo"
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(ROOT)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    run = subprocess.run(
        [sys.executable, "-m", "agentspend", "demo", "--out", str(out)],
        env=env, capture_output=True, text=True,
    )
    assert run.returncode == 0, run.stderr
    return (out / "dashboard.html").read_text(encoding="utf-8")


def test_the_picture_text_gives_the_figures_of_the_page(demo_page):
    assert picture_alt() == alt_from_page(demo_page)


@pytest.mark.parametrize("right, wrong", [
    ("81.48 <small>", "81.49 <small>"), ("1 at cap<", "2 at cap<"),
    ("of 4 caps", "of 5 caps"), ("0.1253", "0.1254"), ("22.4%", "22.5%"),
    ("15.91 of", "15.92 of"), ("of 20.00", "of 25.00"),
    ("<bdi>triage</bdi>", "<bdi>other</bdi>"), (">Near cap<", ">Under cap<"),
])
def test_a_wrong_figure_in_the_picture_text_fires(demo_page, right, wrong):
    assert right in demo_page
    assert picture_alt() != alt_from_page(demo_page.replace(right, wrong))

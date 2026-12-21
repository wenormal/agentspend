"""The numbers in the README match the one-page summary."""

import re
from pathlib import Path

from test_readme_table import section, table_rows

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
QUICK = (ROOT / "docs" / "QUICKTEACH.md").read_text(encoding="utf-8")
NUMBER = re.compile(r"\d[\d,.]*\d|\d")


def readme_results():
    return {cells[0]: cells[1] for cells in table_rows(section(README, "Results"))}


def quick_results():
    block = re.search(r"^## 3\. The numbers\n(.*?)(?=^## )", QUICK, re.M | re.S).group(1)
    out = {}
    for line in block.splitlines():
        if line.startswith("- "):
            label, _, result = line[2:].partition(": ")
            out[label] = result
    return out


def bullets(text, title):
    block = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", text, re.M | re.S).group(1)
    return [l for l in block.splitlines() if l.startswith("- ")]


def test_results_rows_are_equal():
    assert readme_results() == quick_results()
    assert len(readme_results()) == 2


def test_every_number_matches():
    a = NUMBER.findall(" ".join(f"{k} {v}" for k, v in readme_results().items()))
    b = NUMBER.findall(" ".join(f"{k} {v}" for k, v in quick_results().items()))
    assert a == b and a


def test_pending_rows_say_when():
    for result in readme_results().values():
        assert re.fullmatch(r"Not yet measured, planned for v\d+\.\d+\.\d+", result)


def test_design_choices_are_the_same_bullets():
    readme = bullets(README, "Design choices")
    assert 4 <= len(readme) <= 5
    assert readme == bullets(QUICK.replace("## 4. Choices and why", "## Choices"), "Choices")


def test_no_reproduce_block_while_nothing_is_measured():
    assert "Reproduce" not in README

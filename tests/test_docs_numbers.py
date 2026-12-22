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


def test_a_row_that_is_not_measured_says_when():
    pending = [r for r in readme_results().values() if r.startswith("Not ")]
    assert pending
    for result in pending:
        assert re.fullmatch(r"Not yet measured, planned for v\d+\.\d+\.\d+", result)


def test_both_pages_say_when_and_on_what_it_was_measured():
    line = re.compile(r"^Measured \d{4}-\d{2}-\d{2} on commit [0-9a-f]{7}\.$", re.M)
    assert line.findall(README) and line.findall(README) == line.findall(QUICK)


def flat_results():
    return " ".join(section(README, "Results").split())


def number(pattern):
    found = re.search(pattern, flat_results())
    assert found, pattern
    return int(found.group(1).replace(",", ""))


def test_the_arithmetic_check_adds_up():
    equal = number(r"([\d,]+) of [\d,]+ costs equal")
    compared = number(r"of ([\d,]+) costs equal")
    share = re.search(r"costs equal \(([\d.]+)%\)", flat_results()).group(1)
    assert f"{100 * equal / compared:.1f}" == share == "95.1"
    assert (equal, compared) == (1942, 2041)

    groups = [int(n.replace(",", "")) for n in re.findall(
        r"^- ([\d,]+) ", section(README, "Results"), re.M)]
    left_out = number(r"([\d,]+) were left out")
    assert len(groups) == 5 and sum(groups) == left_out == 5355
    assert left_out + compared == number(r"holds ([\d,]+) finished jobs") == 7396

    differ = number(r"Of the ([\d,]+) that differ")
    higher = number(r"([\d,]+) were reported higher")
    lower = number(r"higher and ([\d,]+) lower")
    assert higher + lower == differ == compared - equal


def test_the_summary_quotes_the_same_left_out_counts():
    quick = " ".join(QUICK.split())
    assert "5,355 of the 7,396 jobs in the log were left out" in quick
    assert "(../README.md#results)" in quick


def test_design_choices_are_the_same_bullets():
    readme = bullets(README, "Design choices")
    assert 4 <= len(readme) <= 5
    assert readme == bullets(QUICK.replace("## 4. Choices and why", "## Choices"), "Choices")


def test_no_reproduce_block_because_the_rows_are_private():
    assert "Reproduce" not in README
    assert "cannot be repeated from here" in flat_results()

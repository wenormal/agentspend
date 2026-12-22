"""The numbers in the README, the one-page summary and checks.md match."""

import re
from pathlib import Path

from test_readme_table import section, table_rows

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
QUICK = (ROOT / "docs" / "QUICKTEACH.md").read_text(encoding="utf-8")
CHECKS = (ROOT / "docs" / "checks.md").read_text(encoding="utf-8")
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
    assert len(readme_results()) == 3


def test_every_number_matches():
    a = NUMBER.findall(" ".join(f"{k} {v}" for k, v in readme_results().items()))
    b = NUMBER.findall(" ".join(f"{k} {v}" for k, v in quick_results().items()))
    assert a == b and a


def test_a_row_that_is_not_measured_says_when():
    pending = [r for r in readme_results().values() if r.startswith("Not ")]
    assert pending
    for result in pending:
        assert re.fullmatch(r"Not yet measured, planned for v\d+\.\d+\.\d+", result)


def test_all_pages_say_when_and_on_what_it_was_measured():
    line = re.compile(r"^Measured \d{4}-\d{2}-\d{2} UTC on commit [0-9a-f]{7}\.$", re.M)
    found = line.findall(README)
    assert len(found) == 1
    assert found == line.findall(QUICK) == line.findall(CHECKS)


def flat(text):
    return " ".join(text.split())


def flat_results():
    return flat(section(README, "Results"))


def number(pattern, text=None):
    text = flat(CHECKS) if text is None else text
    found = re.search(pattern, text)
    assert found, pattern
    return int(found.group(1).replace(",", ""))


def job_totals():
    return section(CHECKS, "Job totals")


def messages():
    return flat(section(CHECKS, "Message by message"))


def test_the_arithmetic_check_adds_up():
    text = flat(job_totals())
    equal = number(r"([\d,]+) of [\d,]+ costs equal", text)
    compared = number(r"of ([\d,]+) costs equal", text)
    share = re.search(r"costs equal \(([\d.]+)%\)", text).group(1)
    assert f"{100 * equal / compared:.1f}" == share == "95.1"
    assert (equal, compared) == (1942, 2041)

    groups = [int(n.replace(",", "")) for n in re.findall(
        r"^- ([\d,]+) ", job_totals(), re.M)]
    left_out = number(r"\*\*Left out\.\*\* ([\d,]+) jobs", text)
    assert len(groups) == 5 and sum(groups) == left_out == 5355
    total = number(r"holds ([\d,]+) finished jobs", text)
    assert left_out + compared == total == 7396
    assert f"leaves out {left_out:,} of {total:,} jobs" in flat_results()

    differ = number(r"Of the ([\d,]+) that differ", text)
    higher = number(r"([\d,]+) were reported higher", text)
    lower = number(r"higher and ([\d,]+) lower", text)
    assert higher + lower == differ == compared - equal


def test_each_check_row_has_the_right_share():
    rows = {}
    for label, result in readme_results().items():
        found = re.fullmatch(r"([\d,]+) of ([\d,]+) costs equal \(([\d.]+)%\)", result)
        if found:
            equal, compared = (int(n.replace(",", "")) for n in found.groups()[:2])
            assert f"{100 * equal / compared:.1f}" == found.group(3)
            assert result in flat(section(CHECKS, label))
            rows[label] = (equal, compared)
    assert rows == {"Job totals": (1942, 2041), "Message by message": (53, 54)}


def test_resumed_sessions_counted_as_misses():
    pattern = (r"([\d,]+) resumed sessions counted as misses it is "
               r"([\d,]+) of ([\d,]+) \(([\d.]+)%\)")
    found = [re.search(pattern, text) for text in (flat_results(), flat(job_totals()))]
    assert all(found) and found[0].groups() == found[1].groups()
    resumed, equal, compared = (int(n.replace(",", "")) for n in found[0].groups()[:3])
    assert resumed == number(r"- ([\d,]+) were resumed sessions") == 115
    assert (equal, compared) == (1942, 2041 + resumed)
    assert f"{100 * equal / compared:.1f}" == found[0].group(4) == "90.1"


def test_the_message_check_counts_agree():
    drawn = number(r"The ([\d,]+) jobs hold", messages())
    assert drawn == number(r"of ([\d,]+) costs equal", messages()) == 54
    assert drawn <= number(r"([\d,]+) of [\d,]+ jobs had messages", messages()) == 482
    by_model = re.findall(r"(\d+) of (\d+)", messages().split("Four models had")[1]
                          .split("**Left out.**")[0])
    assert len(by_model) == 5
    assert sum(int(a) for a, _ in by_model) == 53
    assert sum(int(b) for _, b in by_model) == drawn
    assert "863 messages" in messages()
    assert "863 recorded messages" in section(README, "Results")
    assert "863 recorded messages" in section(README, "Maker support")


def test_the_summary_quotes_the_same_counts():
    quick = flat(QUICK)
    assert "5,355 of the 7,396 jobs in the log were left out" in quick
    assert "(checks.md)" in quick and "(docs/checks.md)" in flat_results()
    assert "1,942 of 2,156 (90.1%)" in quick
    for figure in ("1,942 of 2,041", "53 of 54"):
        assert figure in quick and figure in flat_results() and figure in flat(CHECKS)


def test_results_stays_short_under_the_table():
    lines = section(README, "Results").splitlines()
    under = [l for l in lines if not l.startswith("|")]
    assert len([w for w in " ".join(under).split() if w != "-"]) <= 130
    assert len([l for l in under if l.startswith("- ")]) == 5


def test_design_choices_are_the_same_bullets():
    readme = bullets(README, "Design choices")
    assert 4 <= len(readme) <= 5
    assert readme == bullets(QUICK.replace("## 4. Choices and why", "## Choices"), "Choices")


def test_no_reproduce_block_because_the_rows_are_private():
    assert "Reproduce" not in README
    assert "the rows are private" in flat_results()
    assert "cannot be repeated from here" in flat(CHECKS)

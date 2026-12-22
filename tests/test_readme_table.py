"""The README maker table must not claim more than CLAIMS.md records."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = ROOT / "README.md"
CLAIMS = ROOT / "CLAIMS.md"
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


def section(text, title):
    m = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert m, f"no section {title}"
    return m.group(1)


def table_rows(block):
    rows = []
    for line in block.splitlines():
        if line.startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            rows.append(cells)
    return rows[2:]  # drop the header and the separator


def claim_ids(claims_text):
    ids = set()
    for cells in table_rows(claims_text):
        if len(cells) >= 2 and cells[1]:
            ids.add(cells[1])
    return ids


def problems(readme_text, claims_text):
    out = []
    rows = table_rows(section(readme_text, "Maker support"))
    known = claim_ids(claims_text)
    for cells in rows:
        assert len(cells) == 3, cells
        maker, status, tested_on = cells
        if status != "Tested":
            continue
        listed = {t for t in ID.findall(tested_on) if t in known}
        # A record id may also be named by its recording date: the id
        # examples/recorded-usage-<date>.jsonl matches a row that shows <date>.
        listed |= {d for d in DATE.findall(tested_on)
                   if any(k.startswith("examples/") and d in k for k in known)}
        if not listed:
            out.append(f"{maker}: Tested without a record id listed in CLAIMS.md")
    if "several model makers" in readme_text:
        out.append("the phrase several model makers is not allowed")
    return out


def test_shipped_readme_is_quiet():
    assert problems(README.read_text(encoding="utf-8"),
                    CLAIMS.read_text(encoding="utf-8")) == []


def test_shipped_table_has_the_tested_row_first_then_the_untested_row():
    rows = table_rows(section(README.read_text(encoding="utf-8"), "Maker support"))
    assert len(rows) == 2 and rows[0][0] and rows[1][0]
    assert rows[0][1] == "Tested"
    assert rows[0][2].startswith("Generic JSONL format, 12 recorded calls, ")
    assert rows[0][2].endswith(
        ", 2026-12-20. The response reader also read the 863 recorded messages"
        " of the message by message check, whose rows are private;"
        " [docs/checks.md](docs/checks.md) says how and on which commit.")
    assert rows[1][1:] == ["Untested", "Contributions welcome."]


def test_header_is_maker_status_tested_on():
    block = section(README.read_text(encoding="utf-8"), "Maker support")
    assert block.strip().splitlines()[0] == "| Maker | Status | Tested on |"


FIRE_README = """## Maker support

| Maker | Status | Tested on |
|---|---|---|
| Demo maker | Tested | rec-1 |
"""
CLAIMS_EMPTY = "| Claim | Record id |\n|---|---|\n\nNo tested claims yet.\n"
CLAIMS_ONE = "| Claim | Record id |\n|---|---|\n| Demo maker works | rec-1 |\n"


def test_fires_on_tested_without_a_record():
    assert problems(FIRE_README, CLAIMS_EMPTY)


def test_quiet_on_tested_with_a_listed_record():
    assert problems(FIRE_README, CLAIMS_ONE) == []


CLAIMS_SAMPLE = ("| Claim | Record id |\n|---|---|\n"
                 "| Sample reads | examples/recorded-usage-2026-12-20.jsonl |\n")


def test_quiet_on_tested_row_whose_record_is_named_by_its_date():
    readme = FIRE_README.replace("rec-1", "12 recorded calls, 2026-12-20")
    assert problems(readme, CLAIMS_SAMPLE) == []
    assert problems(readme.replace("2026-12-20", "2026-12-19"), CLAIMS_SAMPLE)
    assert problems(readme, CLAIMS_EMPTY)


def test_fires_on_the_banned_phrase():
    text = "## Maker support\n\n| A | B | C |\n|---|---|---|\n\nWe cover several model makers.\n"
    assert any("several model makers" in p for p in problems(text, CLAIMS_EMPTY))

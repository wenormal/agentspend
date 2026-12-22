"""Public text rules over every file in the repository.

6a: nothing about how the code was written.
6b: no AI assistant product names; maker names only where allowed.
6c: no home paths, host names, private addresses, emails or keys.
6d: no em or en dashes, no emoji.
Word lists are built from parts so this file does not trip its own rules.
"""

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _join(*parts):
    return "".join(parts)


PHRASES_6A = [
    _join("gener", "ated"), _join("built", " with"), _join("made", " with"),
    _join("written", " with"), _join("assis", "ted"), _join("co-", "authored"),
    _join("AI-", "gener", "ated"),
]
ASSISTANTS = [
    _join("cla", "ude"), _join("chat", "gpt"), _join("co", "pilot"),
    _join("co", "dex"),
]
MAKERS = [
    _join("open", "ai"), _join("anthr", "opic"), _join("goo", "gle"),
    _join("gem", "ini"), _join("mis", "tral"), _join("co", "here"),
    _join("deep", "seek"), _join("ll", "ama"), _join("g", "pt-"),
]
# Where any maker name may appear: adapter code, the price file and adapter
# fixtures. Everywhere else only two exact forms are accepted: the input
# format value and the phrase for compatible APIs.
MAKER_OK = (
    "agentspend/adapters.py", "agentspend/prices.yaml",
    "tests/test_adapters.py", "tests/fixtures/", "examples/",
)
MAKER_FORMS = re.compile(
    _join("Open", "AI-compatible") + r"|(?<![\w-])" + _join("open", "ai")
    + r"(?![\w-])"
)
DASHES = [chr(0x2013), chr(0x2014)]
HOME = [_join("/Us", "ers/"), _join("~", "/")]
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[A-Za-z]{2,})+\b")
PRIVATE_NET = re.compile(
    r"\b(10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}"
    r"|172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|127\.0\.0\.1)\b"
)
HOSTS = re.compile(r"\b[\w-]+\.(local|lan|internal|home|corp)\b", re.I)
SECRETS = re.compile(
    r"(sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|github_pat_\w{20,}"
    r"|AKIA[0-9A-Z]{16}|xox[bp]-[\w-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY)"
)


def _files():
    try:
        out = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
            cwd=ROOT, capture_output=True, text=True, check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return sorted(p for p in out.splitlines() if (ROOT / p).is_file())


def _texts():
    for rel in _files():
        try:
            yield rel, (ROOT / rel).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue


def _is_emoji(ch):
    o = ord(ch)
    return (o >= 0x1F000 or 0x2600 <= o <= 0x27BF or 0x2B00 <= o <= 0x2BFF
            or o in (0xFE0F, 0x200D))


def _word(w):
    return re.compile(r"\b" + re.escape(w) + r"\b", re.I)


def test_there_are_files_to_scan():
    assert len(_files()) > 20


def test_6a_nothing_about_how_the_code_was_written():
    hits = [(rel, p) for rel, t in _texts() for p in PHRASES_6A
            if re.search(re.escape(p), t, re.I)]
    assert hits == []


def _model_names_ok(rel):
    """Files that may name the priced maker's product and model ids."""
    return (rel.endswith(".py") or rel == "agentspend/prices.yaml"
            or rel.startswith("tests/fixtures/")
            or bool(re.fullmatch(r"docs/setup[^/]*\.md", rel)))


def _assistant_hits(rel, text):
    """Line numbers and words of assistant product names that are not allowed."""
    if rel.startswith("examples/"):
        return []  # recorded samples name the maker that produced them
    words = ASSISTANTS[1:] if _model_names_ok(rel) else ASSISTANTS
    hits = []
    for n, line in enumerate(text.splitlines(), 1):
        if rel == "README.md" and line.startswith("|"):
            continue  # the maker table
        hits += [(rel, n, w) for w in words if _word(w).search(line)]
    return hits


def test_6b_no_assistant_product_names():
    hits = [h for rel, t in _texts() for h in _assistant_hits(rel, t)]
    assert hits == []


def _maker_hits(rel, text):
    """Line numbers and words of maker mentions that are not allowed."""
    if rel.startswith(MAKER_OK):
        return []
    hits = []
    for n, line in enumerate(text.splitlines(), 1):
        if rel == "README.md" and line.startswith("|"):
            continue  # the maker table
        rest = MAKER_FORMS.sub("", line)
        hits += [(rel, n, w) for w in MAKERS if re.search(re.escape(w), rest, re.I)]
    return hits


def test_6b_maker_names_only_where_allowed():
    hits = [h for rel, t in _texts() for h in _maker_hits(rel, t)]
    assert hits == []


def test_6c_no_home_paths():
    hits = [(rel, h) for rel, t in _texts() for h in HOME if h in t]
    assert hits == []


def test_6c_no_private_addresses_hosts_emails_or_keys():
    hits = []
    for rel, t in _texts():
        for name, rx in (("net", PRIVATE_NET), ("host", HOSTS),
                         ("email", EMAIL), ("key", SECRETS)):
            if rx.search(t):
                hits.append((rel, name))
    assert hits == []


def test_6d_no_dashes_and_no_emoji():
    hits = []
    for rel, t in _texts():
        if any(d in t for d in DASHES):
            hits.append((rel, "dash"))
        if any(_is_emoji(c) for c in t):
            hits.append((rel, "emoji"))
    assert hits == []


def test_the_checks_fire_on_bad_text():
    assert EMAIL.search(_join("write to someone", "@", "example.com"))
    assert not EMAIL.search(_join("pip install pkg", "@", "v0.1.0"))
    assert PRIVATE_NET.search(_join("host 192.", "168.1.20"))
    assert HOSTS.search(_join("box", ".local"))
    assert SECRETS.search("sk-" + "a" * 24)
    assert _is_emoji(chr(0x1F600)) and not _is_emoji("a")
    assert _word(ASSISTANTS[0]).search("Use " + ASSISTANTS[0].upper())


def test_the_assistant_check_allows_only_the_listed_places():
    name = ASSISTANTS[0].title()
    assert _assistant_hits("docs/x.md", "Uses " + name + " here.\n") == [("docs/x.md", 1, ASSISTANTS[0])]
    assert _assistant_hits("README.md", "Uses " + name + " here.\n") != []
    for rel in ("tests/test_x.py", "tests/fixtures/x.json",
                "agentspend/prices.yaml", "docs/setup-x.md"):
        assert _assistant_hits(rel, name + "\n") == []
        assert _assistant_hits(rel, ASSISTANTS[1] + "\n") != []
    for rel in ("docs/record-format.md", "CHANGELOG.md", "other/prices.yaml"):
        assert _assistant_hits(rel, name + "\n") != []
    assert _assistant_hits("README.md", "| " + name + " | Tested | x |\n") == []
    assert _assistant_hits("examples/x.jsonl", '{"maker": "' + ASSISTANTS[0] + '"}\n') == []
    assert _maker_hits("examples/x.jsonl", "Anthr" + "opic\n") == []


def test_the_maker_check_fires_and_accepts_the_two_forms():
    fmt = _join("open", "ai")
    compat = _join("Open", "AI-compatible")
    other = _join("Anthr", "opic")
    assert _maker_hits("docs/x.md", "Names " + other + " here.\n") == [("docs/x.md", 1, MAKERS[1])]
    assert _maker_hits("tests/test_x.py", "ok\n" + fmt + "_cached is odd\n") != []
    assert _maker_hits("README.md", compat + " usage and " + other + "\n") != []
    assert _maker_hits("README.md", "| " + other + " | Untested |\n") == []
    assert _maker_hits("agentspend/adapters.py", other + "\n") == []
    assert _maker_hits("agentspend/cli.py", "Choose jsonl or " + fmt + ".\n") == []
    assert _maker_hits("README.md", "Ingest " + compat + " records.\n") == []

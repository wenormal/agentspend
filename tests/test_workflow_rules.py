"""Rules every workflow file must obey. Fixtures under tests/data/workflows."""

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SHIPPED = ROOT / ".github" / "workflows" / "ci.yml"
FIXTURES = Path(__file__).resolve().parent / "data" / "workflows"
ALLOWED_TRIGGERS = {"push", "pull_request"}
PINNED = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}$")


def _triggers(doc):
    # YAML 1.1 reads the bare key `on` as the boolean True.
    on = doc.get("on", doc.get(True))
    if isinstance(on, str):
        return {on}
    if isinstance(on, list):
        return set(on)
    return set(on or {})


def _bad_permissions(where, perms):
    if perms is None:
        return [f"{where}: permissions missing"]
    if not isinstance(perms, dict):
        return [f"{where}: permissions must list scopes, got {perms!r}"]
    out = []
    for scope, level in perms.items():
        if level == "none" or (scope == "contents" and level == "read"):
            continue
        out.append(f"{where}: permission {scope}: {level} is above contents: read")
    return out


def _uses(doc):
    for name, job in (doc.get("jobs") or {}).items():
        for step in job.get("steps") or []:
            if "uses" in step:
                yield f"jobs.{name}", step["uses"]


def check(path):
    """Return a list of problems found in one workflow file."""
    text = Path(path).read_text(encoding="utf-8")
    doc = yaml.safe_load(text)
    problems = []
    extra = _triggers(doc) - ALLOWED_TRIGGERS
    if extra or not _triggers(doc):
        problems.append(f"triggers must be push and pull_request only: {sorted(extra)}")
    problems += _bad_permissions("top level", doc.get("permissions"))
    for name, job in (doc.get("jobs") or {}).items():
        problems += _bad_permissions(f"jobs.{name}", job.get("permissions"))
        if "self-hosted" in str(job.get("runs-on")):
            problems.append(f"jobs.{name}: self-hosted runner")
    for where, ref in _uses(doc):
        if not PINNED.match(str(ref)):
            problems.append(f"{where}: {ref} is not pinned to 40 hex characters")
    if "secrets." in text:
        problems.append("secrets. is used")
    if "self-hosted" in text and not any("self-hosted" in p for p in problems):
        problems.append("self-hosted runner")
    return problems


def test_shipped_workflow_is_quiet():
    assert check(SHIPPED) == []


def test_quiet_fixture_is_quiet():
    assert check(FIXTURES / "quiet.yml") == []


@pytest.mark.parametrize("name, needle", [
    ("fire_trigger.yml", "triggers must be"),
    ("fire_permission_top.yml", "top level: permission contents: write"),
    ("fire_permission_job.yml", "jobs.test: permission contents: write"),
    ("fire_unpinned.yml", "not pinned to 40 hex"),
    ("fire_secrets.yml", "secrets."),
    ("fire_selfhosted.yml", "self-hosted"),
])
def test_each_rule_fires_on_its_fixture(name, needle):
    problems = check(FIXTURES / name)
    assert len(problems) == 1, problems
    assert needle in problems[0]


def test_shipped_matrix_and_pins():
    doc = yaml.safe_load(SHIPPED.read_text(encoding="utf-8"))
    matrix = doc["jobs"]["test"]["strategy"]["matrix"]
    assert matrix["os"] == ["ubuntu-latest", "macos-15-intel"]
    assert matrix["python-version"] == ["3.10", "3.12"]
    refs = {ref.split("@")[0]: ref.split("@")[1] for _, ref in _uses(doc)}
    assert refs == {
        "actions/checkout": "11bd71901bbe5b1630ceea73d27597364c9af683",
        "actions/setup-python": "0b93645e9fea7318ecaed2b359559ac225c90a2b",
    }

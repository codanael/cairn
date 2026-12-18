"""CI workflows: no wasted runs (superseded commits, scans of unchanged dependencies, Renovate rebases)."""

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"


def workflow(name: str) -> dict[Any, Any]:
    data: dict[Any, Any] = yaml.safe_load((WORKFLOWS / name).read_text())
    return data


def triggers(wf: dict[Any, Any]) -> dict[str, Any]:
    on: dict[str, Any] = wf["on"] if "on" in wf else wf[True]  # PyYAML reads the key `on` as True
    return on


def test_pull_request_runs_cancel_superseded_commits() -> None:
    for name in ("ci.yml", "cve.yml"):
        concurrency = workflow(name)["concurrency"]
        assert "github.event.pull_request.number" in concurrency["group"], name
        assert concurrency["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}", name


def test_cve_paths_are_the_same_for_push_and_pull_request() -> None:
    wf = workflow("cve.yml")
    push_paths = triggers(wf)["push"]["paths"]
    step_paths = wf["jobs"]["cve"]["env"]["CVE_PATHS"].split()
    assert push_paths == step_paths


@pytest.mark.reads_docs
def test_cve_paths_match_files_of_the_repository() -> None:
    # A renamed file would silently stop the scan: each path must still match a file.
    for pattern in workflow("cve.yml")["jobs"]["cve"]["env"]["CVE_PATHS"].split():
        assert any(p.is_file() for p in ROOT.glob(pattern)), pattern


def test_required_cve_check_always_reports_on_pull_requests() -> None:
    # The job itself must run on every pull request (a required check that never starts blocks the merge):
    # only its steps after the path check are skipped.
    wf = workflow("cve.yml")
    pull_request = triggers(wf)["pull_request"]
    assert not pull_request or not ({"paths", "paths-ignore"} & set(pull_request))
    job = wf["jobs"]["cve"]
    assert "if" not in job
    steps = job["steps"]
    assert steps[0]["id"] == "changes"
    assert all(step.get("if") == "steps.changes.outputs.scan == 'true'" for step in steps[1:])


def test_renovate_rebases_only_on_conflict() -> None:
    config = json.loads((ROOT / "renovate.json").read_text())
    assert config["rebaseWhen"] == "conflicted"

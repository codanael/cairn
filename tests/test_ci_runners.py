"""All CI jobs run on self-hosted runners, never on GitHub-hosted ones."""

from pathlib import Path
from typing import Any

import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def runner_labels(job: dict[str, Any]) -> list[str]:
    runs_on = job.get("runs-on")
    if isinstance(runs_on, str):
        return [runs_on]
    if isinstance(runs_on, list):
        return [str(x) for x in runs_on]
    if isinstance(runs_on, dict):  # group/labels form
        labels = runs_on.get("labels", [])
        return [labels] if isinstance(labels, str) else list(labels)
    return []


def test_every_job_runs_on_self_hosted() -> None:
    files = sorted(WORKFLOWS.glob("*.y*ml"))
    assert files, "no workflow found"
    bad = []
    for f in files:
        jobs = (yaml.safe_load(f.read_text()) or {}).get("jobs", {})
        for name, job in jobs.items():
            if "uses" in job:  # reusable workflow: its own jobs are checked where they live
                continue
            if "self-hosted" not in runner_labels(job):
                bad.append(f"{f.name}:{name} runs-on={job.get('runs-on')!r}")
    assert bad == [], "jobs not on self-hosted runners: " + ", ".join(bad)

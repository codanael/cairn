"""The Python tests run in three CI jobs: the shards hold every test once, and only `main` writes the build cache."""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
SHARDS = 3


# Collects `tests` once and prints, as JSON, the shard, the xdist group and the file of each test.
PLACE = """
import json, sys
import pytest

class Place:
    def pytest_collection_finish(self, session):
        from conftest import group_of, shard_of
        placed = shard_of(session.items, int(sys.argv[1]))
        info = {i.nodeid: [group_of(i), i.path.name] for i in session.items}
        print("PLACED " + json.dumps([placed, info]))

pytest.main(["--collect-only", "-q", "-p", "no:cacheprovider", "-p", "no:xdist", "tests"], plugins=[Place()])
"""

# What a CI run must not inherit from the machine of the developer.
LOCAL_ENV = ("GITHUB_", "ACTIONS_", "CAIRN_CHECK_IMAGE", "CAIRN_NATIVE", "CAIRN_TEST_SHARD")


def clean_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith(LOCAL_ENV)}


def start(*args: str) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, *args], cwd=ROOT, env=clean_env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )


def run(*args: str) -> str:
    done = start(*args)
    out = done.communicate()[0]
    assert done.returncode == 0, out[-2000:]
    return out


def test_every_test_is_in_one_shard_and_a_group_stays_in_one_shard() -> None:
    line = next(x for x in run("-c", PLACE, str(SHARDS)).splitlines() if x.startswith("PLACED "))
    placed, info = json.loads(line.removeprefix("PLACED "))
    assert len(placed) > 100 and set(placed.values()) == set(range(SHARDS)), "a shard is empty: see SHARD_SECONDS"
    by_group: dict[str, set[int]] = {}
    by_file: dict[str, set[int]] = {}
    for node, (group, file) in info.items():
        if group:
            by_group.setdefault(group, set()).add(placed[node])
        else:
            by_file.setdefault(file, set()).add(placed[node])
    split = sorted(g for g, shards in by_group.items() if len(shards) > 1)
    assert not split, f"These xdist groups are in several shards: {split}. Fix `shard_of` in tests/conftest.py."
    split = sorted(f for f, shards in by_file.items() if len(shards) > 1)
    assert not split, f"The tests with no group of these files are in several shards: {split}. Fix `shard_of`."


def test_the_shard_option_keeps_exactly_the_tests_of_its_shard() -> None:
    # The whole suite, with the real option: four collections side by side.
    base = ("-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", "-p", "no:xdist", "tests")
    jobs = [start(*base)] + [start(*base, "--shard", f"{n}/{SHARDS}") for n in range(1, SHARDS + 1)]
    outs = [job.communicate()[0] for job in jobs]
    assert all(job.returncode == 0 for job in jobs), [out[-1000:] for out in outs]
    everything, *parts = ([line for line in out.splitlines() if "::" in line] for out in outs)
    flat = sum(parts, [])
    assert len(everything) > 100
    assert len(flat) == len(set(flat)), "a test is in two shards"
    assert set(flat) == set(everything), "the shards must hold every collected test"


def test_a_wrong_shard_value_stops_the_run_before_the_workers_start() -> None:
    values = ["0/3", "4/3", "abc", "3", "1/0"]
    jobs = [
        start("-m", "pytest", "-n", "2", "-q", "-p", "no:cacheprovider", "--shard", v, "tests/test_xdist_groups.py")
        for v in values
    ]
    for value, job in zip(values, jobs, strict=True):
        out = job.communicate()[0]
        assert job.returncode != 0 and "use N/M" in out, f"--shard {value} must be a usage error, got: {out[-500:]}"
        assert "bringing up nodes" not in out, f"--shard {value} must stop before the workers start (pytest_configure)"


def fake_docker(tmp: Path) -> Path:
    """A `docker` that has no image, and writes the arguments of `build` in a file."""
    log = tmp / "build.log"
    runs = tmp / "run.log"
    script = tmp / "bin" / "docker"
    script.parent.mkdir(parents=True)
    script.write_text(
        f'#!/usr/bin/env bash\n[[ "$1" == info ]] && exit 0\n[[ "$1" == image ]] && exit 1\n'
        f'[[ "$1" == build ]] && echo "$@" >> {log}\n[[ "$1" == run ]] && echo "$@" >> {runs}\nexit 0\n'
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return log


def build_args(tmp: Path, **env: str) -> str:
    """The arguments of `docker build`; the ones of `docker run` are in tmp / "run.log"."""
    log = fake_docker(tmp)
    base = clean_env()
    base.update(PATH=f"{tmp / 'bin'}:{os.environ['PATH']}", CAIRN_CONTAINER_ENGINE="docker", **env)
    subprocess.run([str(ROOT / "ci" / "in-container"), "true"], env=base, cwd=ROOT, check=True, capture_output=True)
    return log.read_text()


def test_build_cache_is_read_by_every_run_and_written_only_on_main(tmp_path: Path) -> None:
    gha = {"ACTIONS_RUNTIME_TOKEN": "t", "ACTIONS_RESULTS_URL": "https://example.invalid/"}
    main = build_args(tmp_path / "a", GITHUB_EVENT_NAME="push", GITHUB_REF="refs/heads/main", **gha)
    assert "--cache-from" in main and "--cache-to" in main
    for event, ref in (("pull_request", "refs/pull/1/merge"), ("push", "refs/heads/other")):
        other = build_args(tmp_path / ref.replace("/", "_"), GITHUB_EVENT_NAME=event, GITHUB_REF=ref, **gha)
        assert "--cache-from" in other and "--cache-to" not in other, "only a push to main may write the cache"
    assert "--cache-from" not in build_args(tmp_path / "local")


def test_the_shard_variable_is_passed_to_the_container(tmp_path: Path) -> None:
    build_args(tmp_path, CAIRN_TEST_SHARD="2/3")
    assert "-e CAIRN_TEST_SHARD" in (tmp_path / "run.log").read_text(), "ci/in-container must pass CAIRN_TEST_SHARD"


def make_targets(command: str) -> set[str]:
    return {word for word in command.split() if not word.startswith("-")} - {"ci/in-container", "make"}


def test_the_workflow_runs_every_check_and_check_needs_them() -> None:
    wf: dict[Any, Any] = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())
    jobs = wf["jobs"]
    check = jobs["check"]
    assert set(check["needs"]) == {"lint", "test"}
    # Without `always()` a failed job would skip `check`, and a skipped required check counts as green.
    assert check["if"] == "${{ always() }}"
    (step,) = check["steps"]
    assert step["run"] == 'test "$LINT" = success && test "$TEST" = success'
    assert step["env"] == {"LINT": "${{ needs.lint.result }}", "TEST": "${{ needs.test.result }}"}
    # The short paths: the scope step decides, and a step may run only under these exact conditions.
    # `!=` conditions make an empty or missing answer run everything.
    full = "steps.scope.outputs.scope != 'docs' && steps.scope.outputs.scope != 'same'"
    allowed = {
        "ci/in-container make --no-print-directory lint typecheck": "steps.scope.outputs.scope != 'same'",
        "ci/in-container pytest -q -p no:cacheprovider tests/test_ci_speed.py::"
        + "test_the_workflow_runs_every_check_and_check_needs_them": full,
        "ci/in-container pytest -q -n auto --maxprocesses 4 --dist loadgroup -p no:cacheprovider -m reads_docs tests": (
            "steps.scope.outputs.scope == 'docs'"
        ),
        "ci/in-container true": "steps.scope.outputs.scope == 'same'",
        "ci/in-container make --no-print-directory test": full,
        "ci/e2e": full,
    }
    scope_run = 'python3 ci/changed_scope.py || echo scope=full >> "$GITHUB_OUTPUT"'
    for name in ("lint", "test", "e2e", "record"):
        job = jobs[name]
        assert "continue-on-error" not in job, f"job {name}: it may fail without notice"
        assert name == "record" or "if" not in job, f"job {name}: no condition allowed, a skipped job counts as green"
        checkout, scope = job["steps"][0], job["steps"][1]
        assert checkout["with"]["fetch-depth"] == 2, f"job {name}: the scope needs the parent of the merge commit"
        assert scope["id"] == "scope" and scope["run"] == scope_run and "if" not in scope
        assert scope["env"] == {"GITHUB_TOKEN": "${{ github.token }}"}
        for x in job["steps"]:
            assert "continue-on-error" not in x, f"job {name}: a step is optional"
            if "if" in x and name != "record":
                assert x["if"] == allowed[x["run"]], f"job {name}: unexpected condition {x['if']!r}"
            elif name != "record" and "run" in x and x is not scope:
                raise AssertionError(f"job {name}: step {x['run']!r} runs on every path, put it under a condition")
    assert set(wf["permissions"]) == {"contents", "actions", "pull-requests"}
    assert all(v == "read" for v in wf["permissions"].values())
    record = jobs["record"]
    assert set(record["needs"]) == {"lint", "test", "e2e"}
    # No status function: it is written only when every needed job succeeded.
    assert record["if"] == "github.event_name == 'pull_request'"
    assert all(x.get("if") == "steps.scope.outputs.scope == 'full'" for x in record["steps"][2:])
    (upload,) = [x for x in record["steps"] if "upload-artifact" in x.get("uses", "")]
    assert upload["with"]["name"] == "tested-tree-${{ steps.tree.outputs.tree }}"
    assert [x["run"] for x in jobs["lint"]["steps"] if "run" in x][0] == scope_run
    (test_run,) = [x for x in jobs["test"]["steps"] if "run" in x and "make" in x["run"]]
    assert test_run["run"] == "ci/in-container make --no-print-directory test"
    assert test_run["env"] == {"CAIRN_TEST_SHARD": "${{ matrix.shard }}/${{ strategy.job-total }}"}
    assert jobs["test"]["strategy"]["matrix"] == {"shard": list(range(1, SHARDS + 1))}
    # The targets of CI are those of `make check-native`: a new one cannot be forgotten.
    (lint_run,) = [x for x in jobs["lint"]["steps"] if "lint typecheck" in x.get("run", "")]
    ran = make_targets(lint_run["run"]) | make_targets(test_run["run"])
    needed = next(x for x in (ROOT / "Makefile").read_text().splitlines() if x.startswith("check-native:"))
    assert ran == set(needed.removeprefix("check-native:").split()), "CI must run the targets of check-native"

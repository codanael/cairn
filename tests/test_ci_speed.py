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


# Collects `tests` once and prints, as JSON, the shard of each test and its xdist group, the way the hook reads them.
PLACE = """
import json, sys
import pytest

class Place:
    def pytest_collection_finish(self, session):
        from conftest import shard_of
        placed = shard_of(session.items, int(sys.argv[1]))
        groups = {}
        for item in session.items:
            mark = item.get_closest_marker("xdist_group")
            groups[item.nodeid] = mark.args[0] if mark and mark.args else None
        print("PLACED " + json.dumps([placed, groups]))

pytest.main(["--collect-only", "-q", "-p", "no:cacheprovider", "-p", "no:xdist", "tests"], plugins=[Place()])
"""


def run(*args: str) -> str:
    env = {k: v for k, v in os.environ.items() if k != "CAIRN_TEST_SHARD"}
    done = subprocess.run([sys.executable, *args], cwd=ROOT, env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
    return done.stdout


def collect(*args: str) -> list[str]:
    out = run("-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", "-p", "no:xdist", *args)
    return [line for line in out.splitlines() if "::" in line]


def test_every_test_is_in_one_shard_and_a_group_stays_in_one_shard() -> None:
    line = next(x for x in run("-c", PLACE, str(SHARDS)).splitlines() if x.startswith("PLACED "))
    placed, groups = json.loads(line.removeprefix("PLACED "))
    assert len(placed) > 100 and set(placed.values()) == set(range(SHARDS)), "a shard is empty: see SHARD_SECONDS"
    where: dict[str, set[int]] = {}
    for node, group in groups.items():
        if group:
            where.setdefault(group, set()).add(placed[node])
    split = sorted(group for group, shards in where.items() if len(shards) > 1)
    assert not split, f"These xdist groups are in several shards: {split}. Fix `shard_of` in tests/conftest.py."


def test_the_shard_option_keeps_exactly_the_tests_of_its_shard() -> None:
    # Two small files are enough: the full cut is checked above.
    files = ["tests/test_ci_speed.py", "tests/test_xdist_groups.py", "tests/test_net_guard.py"]
    everything = collect(*files)
    parts = [collect(*files, "--shard", f"{n}/{SHARDS}") for n in range(1, SHARDS + 1)]
    assert everything
    assert sorted(sum(parts, [])) == sorted(everything), "the shards must hold every collected test once"


def fake_docker(tmp: Path) -> Path:
    """A `docker` that has no image, and writes the arguments of `build` in a file."""
    log = tmp / "build.log"
    script = tmp / "bin" / "docker"
    script.parent.mkdir(parents=True)
    script.write_text(
        f'#!/usr/bin/env bash\n[[ "$1" == info ]] && exit 0\n[[ "$1" == image ]] && exit 1\n'
        f'[[ "$1" == build ]] && echo "$@" >> {log}\nexit 0\n'
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return log


def build_args(tmp: Path, **env: str) -> str:
    log = fake_docker(tmp)
    base = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "ACTIONS_", "CAIRN_CHECK_IMAGE"))}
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


def test_check_job_fails_when_a_job_it_needs_does_not_succeed() -> None:
    wf: dict[Any, Any] = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())
    check = wf["jobs"]["check"]
    assert set(check["needs"]) == {"lint", "test"}
    # Without `always()` a failed job would skip `check`, and a skipped required check counts as green.
    assert check["if"] == "${{ always() }}"
    (step,) = check["steps"]
    for name in check["needs"]:
        assert step["env"][name.upper()] == f"${{{{ needs.{name}.result }}}}"
        assert f'test "${name.upper()}" = success' in step["run"], "every result must be tested for `success`"
    matrix = wf["jobs"]["test"]["strategy"]["matrix"]["shard"]
    assert matrix == [f"{n}/{SHARDS}" for n in range(1, SHARDS + 1)]

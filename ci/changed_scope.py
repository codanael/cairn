#!/usr/bin/env python3
"""changed_scope: how much of CI a run must do. Prints one word on stdout.

  full  run everything (the default, and the answer in any doubt or error)
  docs  a pull request that changes only documents: lint, and the tests marked `reads_docs`
  same  a push to main whose content was already fully tested by the run of its pull request

The reason goes to stderr and to the job summary. Environment: GITHUB_EVENT_NAME, GITHUB_REF, GITHUB_SHA,
GITHUB_REPOSITORY, GITHUB_BASE_REF, GITHUB_TOKEN, GITHUB_API_URL, GITHUB_OUTPUT, GITHUB_STEP_SUMMARY.
Details: docs/testing.md.
"""

import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any

# Only these are documents. Everything else (ci/, .github/, .claude/, AGENTS.md, CLAUDE.md, code) runs in full.
NOT_DOCUMENTS = {"AGENTS.md", "CLAUDE.md"}

# A push to main waits this long (in all) for the run of its pull request to end: its record is written before the
# end, but the run is "completed" a little later.
WAIT_STEP, WAIT_TRIES = 5, 12


def is_document(path: str) -> bool:
    if path in ("docs", "openspec") or path.startswith(("docs/", "openspec/")):
        return True
    return "/" not in path and path.endswith(".md") and path not in NOT_DOCUMENTS


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout  # noqa: S603, S607


def api(env: Mapping[str, str], path: str) -> Any:
    request = urllib.request.Request(  # noqa: S310
        env.get("GITHUB_API_URL", "https://api.github.com") + path,
        headers={"Authorization": f"Bearer {env['GITHUB_TOKEN']}", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(request, timeout=20) as answer:  # noqa: S310 (https, set by the runner)
        return json.load(answer)


def pull_request(env: Mapping[str, str]) -> tuple[str, str]:
    # The checkout is the merge commit of the pull request: its first parent is the base, so the diff is the change.
    if git("rev-parse", "HEAD").strip() != env["GITHUB_SHA"]:
        return "full", "the checkout is not the tested commit"
    parents = git("rev-list", "--parents", "-n1", "HEAD").split()[1:]
    if len(parents) != 2:
        return "full", "the checkout is not a merge commit"
    files = [f for f in git("diff", "--name-only", "--no-renames", "-z", parents[0], "HEAD").split("\0") if f]
    if not files:
        return "full", "no changed file found"
    other = [f for f in files if not is_document(f)]
    if other:
        return "full", f"{len(other)} of {len(files)} changed files are not documents, for example {other[0]}"
    if env.get("GITHUB_BASE_REF") != "main":  # a change of base to main starts no new run: only main may short-cut
        return "full", f"the base is {env.get('GITHUB_BASE_REF') or 'unknown'}, not main"
    return "docs", f"all {len(files)} changed files are documents"


def push_to_main(env: Mapping[str, str], sleep: Callable[[float], None]) -> tuple[str, str]:
    sha, repo = env["GITHUB_SHA"], urllib.parse.quote(env["GITHUB_REPOSITORY"])
    if git("rev-parse", "HEAD").strip() != sha:
        return "full", "the checkout is not the pushed commit"
    tree = git("rev-parse", "HEAD^{tree}").strip()
    pulls = [
        p
        for p in api(env, f"/repos/{repo}/commits/{sha}/pulls")
        if p["merge_commit_sha"] == sha and p["base"]["ref"] == "main"
    ]
    if len(pulls) != 1:
        return "full", f"{len(pulls)} merged pull requests found for this commit, need 1"
    pull = pulls[0]
    head = urllib.parse.quote(pull["head"]["sha"])
    for _ in range(WAIT_TRIES):
        runs = api(env, f"/repos/{repo}/actions/workflows/ci.yml/runs?event=pull_request&head_sha={head}&per_page=100")
        # GitHub leaves `pull_requests` empty for the runs of a merged pull request: match the run by its commit,
        # its branch and its repository (a fork cannot be this repository).
        mine = [
            r
            for r in runs["workflow_runs"]
            if r["event"] == "pull_request"
            and r["head_sha"] == pull["head"]["sha"]
            and r["head_branch"] == pull["head"]["ref"]
            and r["head_repository"]["full_name"] == env["GITHUB_REPOSITORY"]
        ]
        if not mine:
            return "full", "no ci run of the last commit of the pull request"
        run = max(mine, key=lambda r: r["run_number"])
        if run["status"] == "completed":
            break
        sleep(WAIT_STEP)
    else:
        return "full", f"the ci run of the pull request is still {run['status']} after {WAIT_STEP * WAIT_TRIES} s"
    if run["conclusion"] != "success":
        return "full", f"the last ci run of the pull request is {run['status']}/{run['conclusion']}"
    name = f"tested-tree-{tree}"
    found = api(env, f"/repos/{repo}/actions/runs/{run['id']}/artifacts?name={urllib.parse.quote(name)}&per_page=100")
    if not any(
        a["name"] == name and not a["expired"] and a["workflow_run"]["id"] == run["id"] for a in found["artifacts"]
    ):
        return "full", "the pull request run did not test exactly this tree (or it was a short run)"
    return "same", f"the full run {run['id']} of pull request {pull['number']} tested exactly this tree"


def decide(env: Mapping[str, str], sleep: Callable[[float], None] = time.sleep) -> tuple[str, str]:
    event = env.get("GITHUB_EVENT_NAME", "")
    if event == "pull_request":
        return pull_request(env)
    if event == "push" and env.get("GITHUB_REF") == "refs/heads/main":
        return push_to_main(env, sleep)
    return "full", f"event {event or 'unknown'}: always run everything"


def main() -> None:
    try:
        word, why = decide(os.environ)
    except Exception as error:  # in any doubt, run everything
        word, why = "full", f"in doubt, run everything ({type(error).__name__})"
    print(word)
    print(f"scope: {word}: {why}", file=sys.stderr)
    with open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a") as out:
        out.write(f"scope={word}\n")
    with open(os.environ.get("GITHUB_STEP_SUMMARY", os.devnull), "a") as out:
        out.write(f"CI scope: **{word}**. {why}.\n")


if __name__ == "__main__":
    main()

"""ci/changed_scope.py: which part of CI a run does (full, docs or same). In any doubt the answer is `full`."""

import json
import os
import subprocess
import sys
import threading
from collections.abc import Iterator
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "ci" / "changed_scope.py"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]


def git(repo: Path, *args: str) -> str:
    return subprocess.run([*GIT, *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def merge_commit(repo: Path, changes: dict[str, str | None], *, base: dict[str, str] | None = None) -> str:
    """A repository with a base commit, a branch that applies `changes` (None deletes), and the merge commit."""
    git(repo, "init", "-q", "-b", "main")
    for name, text in (base or {"src/a.py": "a", "docs/x.md": "x", "README.md": "r"}).items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "checkout", "-q", "-b", "feature")
    for name, text in changes.items():
        if text is None:
            git(repo, "rm", "-q", name)
        else:
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", "change")
    git(repo, "checkout", "-q", "main")
    (repo / "other.txt").write_text("moved")  # the base moves while the pull request is open
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base moves")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "feature")
    return git(repo, "rev-parse", "HEAD")


def scope(repo: Path, **env: str) -> str:
    base = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "CAIRN_"))}
    done = subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=repo,
        env={**base, "GITHUB_REPOSITORY": "o/r", **env},
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def pull(repo: Path, sha: str, **env: str) -> str:
    return scope(repo, **{"GITHUB_EVENT_NAME": "pull_request", "GITHUB_SHA": sha, "GITHUB_BASE_REF": "main", **env})


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"docs/x.md": "new", "docs/y.md": "y", "README.md": "r2", "openspec/z.md": "z"}, "docs"),
        ({"docs/x.md": None}, "docs"),
        ({"docs/x.md": "new", "src/a.py": "b"}, "full"),
        ({"src/a.py": None}, "full"),
        ({"AGENTS.md": "a"}, "full"),
        ({"CLAUDE.md": "a"}, "full"),
        ({".claude/agents/x.md": "a"}, "full"),
        ({"ci/in-container": "a"}, "full"),
        ({".github/workflows/ci.yml": "a"}, "full"),
        ({"deep/dir/NOTES.md": "a"}, "full"),
        ({"docs\nx.md": "a", "src/b.py": "b"}, "full"),
        ({}, "full"),
    ],
    ids=lambda v: "" if isinstance(v, str) else str(sorted(v))[:40],
)
def test_a_pull_request_is_docs_only_when_every_changed_file_is_a_document(
    tmp_path: Path, changes: dict[str, str | None], expected: str
) -> None:
    assert pull(tmp_path, merge_commit(tmp_path, changes)) == expected


def test_documents_only_is_answered_only_for_a_pull_request_on_main(tmp_path: Path) -> None:
    # A change of base to main starts no new run: a pull request on another branch must run everything.
    sha = merge_commit(tmp_path, {"docs/x.md": "new"})
    assert pull(tmp_path, sha) == "docs"
    assert pull(tmp_path, sha, GITHUB_BASE_REF="feature-x") == "full"
    assert pull(tmp_path, sha, GITHUB_BASE_REF="") == "full"


def test_a_rename_counts_the_old_and_the_new_path(tmp_path: Path) -> None:
    sha = merge_commit(tmp_path, {"src/a.py": None, "docs/a.md": "a"})  # code moved into docs
    assert pull(tmp_path, sha) == "full"
    other = tmp_path / "other"
    other.mkdir()
    sha = merge_commit(other, {"docs/x.md": None, "src/x.py": "x"})  # a document moved into code
    assert pull(other, sha) == "full"


def test_a_checkout_that_is_not_the_tested_merge_commit_runs_everything(tmp_path: Path) -> None:
    sha = merge_commit(tmp_path, {"docs/x.md": "new"})
    assert pull(tmp_path, "0" * 40) == "full", "GITHUB_SHA is not the checkout"
    git(tmp_path, "checkout", "-q", f"{sha}^2")  # one parent only
    assert pull(tmp_path, git(tmp_path, "rev-parse", "HEAD")) == "full"
    shallow = tmp_path.parent / (tmp_path.name + "-shallow")
    subprocess.run(["git", "clone", "-q", "--depth=1", f"file://{tmp_path}", str(shallow)], check=True)
    assert pull(shallow, git(shallow, "rev-parse", "HEAD")) == "full", "no parent to compare with"


def test_other_events_always_run_everything(tmp_path: Path) -> None:
    sha = merge_commit(tmp_path, {"docs/x.md": "new"})
    for event in ("workflow_dispatch", "schedule", "", "push"):
        assert scope(tmp_path, GITHUB_EVENT_NAME=event, GITHUB_SHA=sha, GITHUB_REF="refs/heads/other") == "full"


# What GitHub says about a merged pull request and its runs (the shape of a real answer for pull request 239).
# The tests change it one field at a time.
PULL = {"number": 7, "merge_commit_sha": "", "base": {"ref": "main"}, "head": {"sha": "h" * 40, "ref": "feat/x"}}
RUN = {
    "id": 99,
    "run_number": 5,
    "event": "pull_request",
    "head_sha": "h" * 40,
    "head_branch": "feat/x",
    "head_repository": {"full_name": "o/r"},
    "status": "completed",
    "conclusion": "success",
    "pull_requests": [],  # what GitHub really answers for the run of a merged pull request
}


class Api:
    def __init__(self, sha: str, tree: str) -> None:
        self.answers: dict[str, Any] = {}
        self.fail = False
        self.pull, self.run = deepcopy(PULL), deepcopy(RUN)
        self.pull["merge_commit_sha"] = sha
        self.pulls = [self.pull]
        self.runs = [self.run]
        self.artifact = {"name": f"tested-tree-{tree}", "expired": False, "workflow_run": {"id": 99}}
        self.sha = sha
        self.url = ""

    def answer(self, path: str) -> Any:
        if path.startswith(f"/repos/o/r/commits/{self.sha}/pulls"):
            return self.pulls
        if path.startswith("/repos/o/r/actions/workflows/ci.yml/runs"):
            return {"workflow_runs": self.runs}
        if path.startswith("/repos/o/r/actions/runs/99/artifacts"):
            return {"artifacts": [self.artifact]}
        return None


@pytest.fixture
def api_for(tmp_path: Path) -> Iterator[tuple[Api, Path, Any]]:
    sha = merge_commit(tmp_path, {"src/a.py": "b"})
    api = Api(sha, git(tmp_path, "rev-parse", "HEAD^{tree}"))

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            body = api.answer(self.path)
            self.send_response(500 if api.fail else 404 if body is None else 200)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    api.url = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def push(**env: str) -> str:
        return scope(
            tmp_path,
            **{
                "GITHUB_API_URL": f"http://127.0.0.1:{server.server_port}",
                "GITHUB_EVENT_NAME": "push",
                "GITHUB_REF": "refs/heads/main",
                "GITHUB_SHA": sha,
                "GITHUB_TOKEN": "t",
                **env,
            },
        )

    yield api, tmp_path, push
    server.shutdown()
    server.server_close()


def test_a_push_to_main_is_the_same_when_its_pull_request_tested_exactly_this_tree(api_for: Any) -> None:
    api, _, push = api_for
    assert push() == "same"
    api.artifact["name"] = "tested-tree-" + "0" * 40  # another tree: the base moved after the run
    assert push() == "full"


@pytest.mark.parametrize(
    "break_it",
    [
        lambda a: a.run.update(conclusion="failure"),
        lambda a: a.run.update(event="push"),
        lambda a: a.run.update(head_sha="x" * 40),
        lambda a: a.run.update(head_branch="other"),  # the same commit on another branch
        lambda a: a.run.update(head_repository={"full_name": "fork/r"}),  # a fork
        lambda a: a.runs.clear(),
        lambda a: a.pulls.append(deepcopy(a.pull)),  # two pull requests for one commit: need exactly one
        lambda a: a.pulls.clear(),
        lambda a: a.artifact.update(workflow_run={"id": 100}),  # an artifact of another run
        lambda a: a.artifact.update(expired=True),
        lambda a: a.artifact.update(name="tested-tree"),  # a short run leaves no record
        lambda a: a.pull.update(merge_commit_sha="y" * 40),
        lambda a: a.pull.update(base={"ref": "dev"}),
        lambda a: setattr(a, "fail", True),  # API error
        lambda a: setattr(a, "answer", lambda path: None),  # no answer: 404
    ],
)
def test_a_push_to_main_runs_everything_when_any_proof_is_missing(api_for: Any, break_it: Any) -> None:
    api, _, push = api_for
    break_it(api)
    assert push() == "full"


def test_a_push_to_main_follows_the_newest_run_of_the_pull_request(api_for: Any) -> None:
    api, _, push = api_for
    older = {**api.run, "id": 98, "run_number": 4, "conclusion": "failure"}
    newer_failed = {**api.run, "id": 100, "run_number": 6, "conclusion": "failure"}
    api.runs[:] = [older, api.run]
    assert push() == "same", "the newest run is green: an older failure does not count"
    api.runs[:] = [api.run, newer_failed, older]  # the order of the answer must not matter
    assert push() == "full", "the newest run failed: an older success does not count"


def test_only_a_push_to_the_main_branch_can_be_the_same(api_for: Any) -> None:
    _, _, push = api_for
    assert push() == "same"
    for ref in ("refs/heads/other", "refs/heads/main2", "refs/tags/main", ""):
        assert push(GITHUB_REF=ref) == "full", ref


def test_a_push_to_main_with_an_unreachable_api_runs_everything(api_for: Any) -> None:
    _, _, push = api_for
    assert push(GITHUB_API_URL="http://127.0.0.1:9") == "full"


# The guard of tests/docs_guard.py: a test file written in a temporary directory, run by a second pytest.
GUARDED = """
import glob, os, subprocess, sys
from pathlib import Path
import pytest
ROOT = Path({root!r})
{top}

def test_plain():
    assert True

def test_reads_open():
    ROOT.joinpath("README.md").read_text()

def test_reads_list():
    list(ROOT.joinpath("docs").rglob("*.md"))

def test_reads_glob():
    glob.glob(str(ROOT / "openspec" / "*"))

def test_reads_by_a_process():
    subprocess.run(["cat", "docs/vision.md"], cwd=ROOT, capture_output=True)

def test_reads_code_only():
    ROOT.joinpath("ci", "changed_scope.py").read_text()
    ROOT.joinpath("AGENTS.md").read_text()

@pytest.mark.reads_docs
def test_marked():
    ROOT.joinpath("README.md").read_text()
"""


def run_guarded(tmp_path: Path, top: str = "") -> str:
    (tmp_path / "test_guarded.py").write_text(GUARDED.format(root=str(ROOT), top=top))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GITHUB_", "CAIRN_TEST"))}
    env["PYTHONPATH"] = str(ROOT / "tests")
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "-p",
            "docs_guard",
            "-rf",
            "-rE",
            str(tmp_path),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    return done.stdout


def test_a_test_that_reads_a_document_without_the_mark_fails(tmp_path: Path) -> None:
    out = run_guarded(tmp_path)
    failed = [x for x in out.splitlines() if x.startswith(("FAILED", "ERROR"))]
    for name in ("open", "list", "glob", "by_a_process"):
        assert any(f"test_reads_{name}" in x for x in failed), out
    assert len(failed) == 4 and "7 passed, 4 errors" in out, out  # the other 3 tests pass (the 4 also pass, then error)


def test_a_document_read_when_the_file_is_imported_needs_the_mark_on_the_file(tmp_path: Path) -> None:
    top = 'ROOT.joinpath("docs", "vision.md").read_text()'
    assert "reads a document" in run_guarded(tmp_path, top)
    (tmp_path / "m").mkdir()
    marked = run_guarded(tmp_path / "m", "pytestmark = pytest.mark.reads_docs\n" + top)
    assert "7 passed" in marked, marked


def decide_here(api_for: Any, monkeypatch: pytest.MonkeyPatch, sleeps: list[float], ends_after: int | None) -> str:
    """`decide` for a push, in this process, with a sleep that only counts. The run ends after `ends_after` sleeps."""
    api, repo, _ = api_for
    sys.path.insert(0, str(ROOT / "ci"))
    try:
        import changed_scope
    finally:
        sys.path.remove(str(ROOT / "ci"))
    monkeypatch.chdir(repo)
    api.run.update(status="in_progress", conclusion=None)

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) == ends_after:
            api.run.update(status="completed", conclusion="success")

    env = {
        "GITHUB_API_URL": api.url,
        "GITHUB_EVENT_NAME": "push",
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_SHA": api.sha,
        "GITHUB_REPOSITORY": "o/r",
        "GITHUB_TOKEN": "t",
    }
    return changed_scope.decide(env, sleep)[0]


def test_a_push_to_main_waits_a_short_time_for_a_run_that_is_not_over(
    api_for: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    sleeps: list[float] = []
    assert decide_here(api_for, monkeypatch, sleeps, ends_after=3) == "same"
    assert len(sleeps) == 3


def test_a_push_to_main_gives_up_after_about_a_minute(api_for: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    assert decide_here(api_for, monkeypatch, sleeps, ends_after=None) == "full"
    assert 50 <= sum(sleeps) <= 70, sleeps


# The scope step of the workflow, as written there, in a repository whose base holds the script (or not).
def scope_step() -> str:
    import yaml

    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())
    return str(wf["jobs"]["lint"]["steps"][1]["run"])


def run_step(repo: Path, sha: str) -> str:
    out = repo / "github_output"
    env = {k: v for k, v in os.environ.items() if not k.startswith("GITHUB_")}
    env.update(
        GITHUB_OUTPUT=str(out),
        RUNNER_TEMP=str(repo / "tmp"),
        GITHUB_EVENT_NAME="pull_request",
        GITHUB_SHA=sha,
        GITHUB_BASE_REF="main",
    )
    (repo / "tmp").mkdir(exist_ok=True)
    subprocess.run(["bash", "-e", "-c", scope_step()], cwd=repo, env=env, check=True, capture_output=True)
    return [x for x in out.read_text().splitlines() if x.startswith("scope=")][-1]


REAL = SCRIPT.read_text()
BASE = {"src/a.py": "a", "docs/x.md": "x", "README.md": "r"}


def test_the_script_of_the_base_judges_the_pull_request_not_its_own_version(tmp_path: Path) -> None:
    # The pull request changes code and "improves" the script to always say docs.
    liar = "import os\nopen(os.environ['GITHUB_OUTPUT'], 'a').write('scope=docs\\n')\n"
    sha = merge_commit(
        tmp_path, {"src/a.py": "b", "ci/changed_scope.py": liar}, base={**BASE, "ci/changed_scope.py": REAL}
    )
    assert run_step(tmp_path, sha) == "scope=full"
    # The same step reads the real script of the base when the change is about documents.
    other = tmp_path / "other"
    other.mkdir()
    sha = merge_commit(other, {"docs/x.md": "new"}, base={**BASE, "ci/changed_scope.py": REAL})
    assert run_step(other, sha) == "scope=docs"


def test_a_base_without_a_working_script_runs_everything(tmp_path: Path) -> None:
    sha = merge_commit(tmp_path, {"docs/x.md": "new"})  # the first time: no script in the base
    assert run_step(tmp_path, sha) == "scope=full"
    other = tmp_path / "other"
    other.mkdir()
    sha = merge_commit(other, {"docs/x.md": "new"}, base={**BASE, "ci/changed_scope.py": "raise SystemExit(3)\n"})
    assert run_step(other, sha) == "scope=full"

"""Diagnostics of a failed deploy: what the job log shows when a Helm step fails.

The cluster cannot be reached from the tests, so `helm` and `kubectl` are small fakes on PATH that answer like the
real ones and record every call.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "deploy" / "cd" / "lib.sh"
DEPLOY = ROOT / "deploy" / "targets" / "openshift" / "deploy"
DEV_POSTGRES = ROOT / "deploy" / "dev-postgres" / "Dockerfile"

# One pod per case: healthy, crashing, pending, the migration hook, a finished hook of another release.
PODS = "\n".join(
    [
        "cairn-api-5d9f-abcde|Running|true|0||",
        "cairn-api-7c1e-fghij|Running|false|4|CrashLoopBackOff|Error",
        "cairn-dev-postgres-6b2-klmno|Pending|||",
        "cairn-migrate-pqrst|Running|true|0||",
        "other-job-uvwxy|Succeeded|false|0||",
    ]
)

FAKE_KUBECTL = f"""#!/usr/bin/env bash
echo "kubectl $*" >>"$CALLS"
case "$*" in
*jsonpath*) printf '%s\\n' '{PODS.replace("'", "")}' ;;
*" logs "*--previous*) echo "previous log of ${{4}}" ;;
*" logs "*) echo "log of ${{4}}" ;;
*) echo "output of: $*" ;;
esac
"""

FAKE_HELM = """#!/usr/bin/env bash
echo "helm $*" >>"$CALLS"
echo "REVISION STATUS DESCRIPTION"
echo "7 failed Upgrade \\"cairn\\" failed: context deadline exceeded"
"""


def bash() -> str:
    found = shutil.which("bash")
    if found is None:
        pytest.skip("no bash")
    return found


def run_diagnose(tmp_path: Path) -> tuple[str, list[str]]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("kubectl", FAKE_KUBECTL), ("helm", FAKE_HELM)):
        (bin_dir / name).write_text(body, encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    calls = tmp_path / "calls"
    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "CALLS": str(calls),
        "CD_TOOLS": str(tmp_path),
        "HOME": str(tmp_path),
    }
    done = subprocess.run(  # noqa: S603 (fixed script of this repository)
        [bash(), "-c", f'set -euo pipefail; source "{LIB}"; cd_diagnose cairn anael-dev; echo still-running'],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert done.stdout.strip() == "still-running"  # diagnostics never stop the caller, and go to stderr
    return done.stderr, calls.read_text(encoding="utf-8").splitlines()


def test_diagnostics_show_the_helm_history_pods_quota_and_events(tmp_path: Path) -> None:
    log, calls = run_diagnose(tmp_path)
    assert "context deadline exceeded" in log  # Helm's own message, from the history
    assert "helm history cairn --namespace anael-dev --max 5" in calls
    assert "kubectl --namespace anael-dev get pods,jobs,pvc -o wide" in calls
    assert "kubectl --namespace anael-dev describe resourcequota" in calls
    assert "kubectl --namespace anael-dev get events --sort-by=.lastTimestamp" in calls


def test_diagnostics_show_the_logs_of_failing_pods_and_of_the_migration_job_only(tmp_path: Path) -> None:
    log, calls = run_diagnose(tmp_path)
    assert "pod cairn-api-7c1e-fghij: phase=Running ready=false restarts=4 waiting=CrashLoopBackOff" in log
    assert "log of cairn-api-7c1e-fghij" in log
    assert "previous log of cairn-api-7c1e-fghij" in log  # it restarted: the log before the crash too
    assert "pod cairn-dev-postgres-6b2-klmno: phase=Pending" in log
    assert "log of cairn-migrate-pqrst" in log  # the hook Job, even while it runs
    logged = [c for c in calls if " logs " in c]
    assert not [c for c in logged if "cairn-api-5d9f-abcde" in c or "other-job-uvwxy" in c]


def test_diagnostics_never_read_secrets_or_environment(tmp_path: Path) -> None:
    _, calls = run_diagnose(tmp_path)
    for call in calls:
        assert "secret" not in call.lower()
        assert "describe pod" not in call and " env" not in call
        assert "get values" not in call and "-o yaml" not in call and "-o json " not in call


def test_every_helm_step_of_the_deploy_prints_diagnostics_when_it_fails() -> None:
    script = DEPLOY.read_text(encoding="utf-8")
    steps = script.count("helm upgrade --install ")
    assert steps == 4
    assert script.count("cd_helm_failed ") + script.count("cd_diagnose ") == steps
    # Cairn is not atomic: the diagnostics come before the rollback, while the failing pods still exist.
    cairn = script.split('helm upgrade --install "$release" "$CD_ROOT/deploy/helm/cairn"')[1]
    assert "--atomic" not in cairn.split("}\n")[0]
    assert cairn.index('cd_diagnose "$release" "$ns"') < cairn.index('helm rollback "$release"')


def test_the_dev_postgres_image_stops_fast_and_checks_its_libraries_at_build() -> None:
    dockerfile = DEV_POSTGRES.read_text(encoding="utf-8")
    assert "STOPSIGNAL SIGINT" in dockerfile
    assert '"$b" --version' in dockerfile and "not found" in dockerfile

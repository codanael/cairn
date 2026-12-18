"""The throwaway PostgreSQL of the sandbox: the unchanged hardened image, a start script, no restart per deploy."""

import os
import subprocess
import time
from pathlib import Path

import pytest

from conftest import Postgres

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy" / "targets" / "openshift" / "deploy"
CHART = ROOT / "deploy" / "helm" / "cairn-dev-postgres"
START = CHART / "files" / "start.sh"


def test_the_postgres_image_is_pinned_by_digest_and_not_by_the_commit() -> None:
    script = DEPLOY.read_text(encoding="utf-8")
    assert not (ROOT / "deploy" / "dev-postgres").exists()  # no custom image any more
    assert "cairn-dev-postgres:$version" not in script
    assert 'POSTGRES_SOURCE_DEFAULT="registry.access.redhat.com/hi/postgresql@sha256:' in script
    assert 'db_tag="$POSTGRES_VERSION-${BASH_REMATCH[1]:0:8}"' in script
    assert 'pull --quiet --platform linux/amd64 "$postgres_source"' in script
    # Both PostgreSQL releases (Cairn's and Keycloak's) use the same stable tag.
    assert script.count('--set-string "image=$pull_registry/$ns/cairn-dev-postgres:$db_tag"') == 2


def test_the_pod_security_context_takes_a_numeric_uid_for_plain_clusters() -> None:
    # OpenShift's restricted SCC injects the numeric uid; a plain cluster (the connector lab on kind) cannot verify
    # the image's named user under runAsNonRoot, so the chart takes the uid and the volume group as values.
    deployment = (CHART / "templates" / "deployment.yaml").read_text(encoding="utf-8")
    assert "runAsNonRoot: true" in deployment
    assert "{{- with .Values.runAsUser }}" in deployment
    assert "{{- with .Values.fsGroup }}" in deployment
    values = (CHART / "values.yaml").read_text(encoding="utf-8")
    assert "runAsUser: null" in values
    assert "fsGroup: null" in values


def test_the_pod_runs_the_start_script_and_stops_fast() -> None:
    deployment = (CHART / "templates" / "deployment.yaml").read_text(encoding="utf-8")
    assert "command: [/bin/sh, /opt/cairn/start.sh]" in deployment
    assert "checksum/start:" in deployment  # a new script rolls the pod out
    assert "command: [pg_ctl, stop, -D, /var/lib/cairn-postgres/pgdata, -m, fast, -w]" in deployment
    # The folder pgdata of the volume, as with the former custom image: existing data is kept. Never under
    # /var/lib/pgsql, the home of the image's postgres user (mode 0700): the pod's uid cannot enter it.
    assert "mountPath: /var/lib/cairn-postgres\n" in deployment
    assert "value: /var/lib/cairn-postgres/pgdata" in deployment
    assert "/var/lib/pgsql" not in deployment.replace("not under /var/lib/pgsql", "")
    configmap = (CHART / "templates" / "configmap.yaml").read_text(encoding="utf-8")
    assert '.Files.Get "files/start.sh"' in configmap


def _wait_ready(bin_dir: Path, sockets: Path, port: int, server: subprocess.Popen[str]) -> None:
    # initdb syncs its files to disk: on a busy runner (tests in parallel) that can take a while.
    for _ in range(1200):
        assert server.poll() is None, server.communicate()[0]
        ready = subprocess.run(
            [bin_dir / "pg_isready", "-h", str(sockets), "-p", str(port)], capture_output=True, check=False
        )
        if ready.returncode == 0:
            return
        time.sleep(0.1)
    pytest.fail("PostgreSQL did not get ready")


def _start(bin_dir: Path, data: Path, sockets: Path, port: int) -> subprocess.Popen[str]:
    # Keep the rest of the environment: the check image finds the PostgreSQL libraries through LD_LIBRARY_PATH.
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "PGDATA": str(data),
        "POSTGRES_PASSWORD": "pw-for-test",
        "POSTGRES_USER": "keycloak",
        "POSTGRES_DB": "keycloak",
    }
    return subprocess.Popen(  # noqa: S603 (the script of this repository)
        [
            "/bin/sh",
            str(START),
            "-c",
            f"port={port}",
            "-c",
            "listen_addresses=",
            "-c",
            f"unix_socket_directories={sockets}",
            "-c",
            "dynamic_shared_memory_type=mmap",
            "-c",
            "fsync=off",
        ],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def test_the_start_script_creates_the_database_once_then_keeps_it(postgres: Postgres, tmp_path: Path) -> None:
    bin_dir = postgres.bin_dir  # the binaries of the test server; a second server runs from the start script
    data, sockets = tmp_path / "data" / "pgdata", tmp_path / "sock"
    sockets.mkdir()
    (tmp_path / "data").mkdir()
    port = 20000 + os.getpid() % 20000
    psql = [bin_dir / "psql", "-h", str(sockets), "-p", str(port), "-U", "keycloak", "-d", "keycloak", "-At", "-c"]
    env = {**os.environ, "PGPASSWORD": "pw-for-test"}
    for start in (1, 2):
        server = _start(bin_dir, data, sockets, port)
        try:
            _wait_ready(bin_dir, sockets, port, server)
            if start == 1:
                subprocess.run([*psql, "create table kept (x int)"], env=env, check=True, capture_output=True)
            out = subprocess.run([*psql, "select count(*) from kept"], env=env, check=True, capture_output=True)
            assert out.stdout.decode().strip() == "0"
            # A wrong password is refused: the server asks for one, even on the local socket.
            bad = subprocess.run(
                [*psql, "select 1"], env={**env, "PGPASSWORD": "wrong"}, check=False, capture_output=True
            )
            assert bad.returncode != 0
            assert oct(data.stat().st_mode & 0o777) == "0o700"
        finally:
            # What the preStop hook does.
            subprocess.run([bin_dir / "pg_ctl", "stop", "-D", str(data), "-m", "fast", "-w"], check=False)
            try:
                log = server.communicate(timeout=60)[0]
            except subprocess.TimeoutExpired:
                server.kill()
                log = server.communicate()[0]
                pytest.fail(f"PostgreSQL did not stop:\n{log}")
        assert ("creating a new cluster" in log) == (start == 1), log

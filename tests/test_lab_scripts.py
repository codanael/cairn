"""The connector lab (lab/, docs/design/connector-lab.md), as far as it can be checked without a cluster:

- The gates that `make lint` and `make typecheck` run elsewhere run here on lab/: shellcheck, shfmt, ruff, mypy (AC7).
- The shell scripts run against fake `docker`, `kind`, `kubectl` and `helm` that write down their calls.
- The seeder shapes a real vcsim, and loads the LDIF into the mock server of ldap3.
- lab/setup.py and the scenarios AC2, AC3, AC5 and AC6 run against the real API, worker and database, with that
  vcsim and that directory behind the connectors. The kind cluster itself is the rest: lab/scenarios.py on a live lab.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import importlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool", "ldap3", "pyVmomi", "yaml"):
        pytest.importorskip(_module)

import ldap3  # type: ignore[import-untyped]
import yaml  # type: ignore[import-untyped]
from pyVmomi import vim

import test_recon_vcenter as vc
from cairn.config import Settings
from cairn.recon import collect, ldap, openshift, vcenter
from test_auth import Api, run
from test_recon_match import process

sim, database = vc.sim, vc.database  # the fixtures

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / "lab"
SCRIPTS = sorted(str(path) for path in LAB.rglob("*.sh"))


# --- The gates (AC7) -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        ["shellcheck", "-x", *SCRIPTS],
        ["shfmt", "-d", *SCRIPTS],
        ["ruff", "check", "lab"],
        ["ruff", "format", "--check", "lab"],
        ["mypy", "--strict", "lab/labapi.py", "lab/setup.py", "lab/scenarios.py", "lab/seed/seed.py"],
    ],
    ids=["shellcheck", "shfmt", "ruff-check", "ruff-format", "mypy"],
)
def test_ac7_the_lab_passes_the_lints(command: list[str]) -> None:
    if shutil.which(command[0]) is None:
        assert not in_project_image(), f"{command[0]} is missing from the check image"
        pytest.skip(f"{command[0]} is not on this machine")
    env = {**os.environ, "MYPYPATH": f"{LAB}:{ROOT / 'src'}"}
    done = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0, f"fix what `{command[0]}` reports in lab/:\n{done.stdout}{done.stderr}"


@pytest.mark.reads_docs
def test_ac7_every_image_of_the_lab_is_pinned_by_digest_and_recorded() -> None:
    text = "\n".join(
        [
            (LAB / "up.sh").read_text(),
            *(p.read_text() for p in [*LAB.glob("manifests/*.yaml"), *LAB.rglob("Dockerfile")]),
        ]
    )
    images = re.findall(r"^\s*(?:FROM |image: |NODE_IMAGE=)(?!__)(\S+)", text, re.M)
    assert len(images) >= 4, images  # the node, the pause container (twice), the base of Samba
    recorded = (ROOT / "docs" / "dependencies.md").read_text()
    for image in images:
        name, _, digest = image.partition("@")
        assert re.fullmatch(r"sha256:[0-9a-f]{64}", digest), f"pin {image} by digest: <image>:<tag>@sha256:<digest>"
        repository = name.rpartition(":")[0]
        assert repository in recorded, f"record {repository} in docs/dependencies.md (ADR 0004)"


# --- The shell scripts, with fake tools ------------------------------------------------------------------------------


class Shell:
    """A copy of the files the lab scripts read, and a PATH whose tools write down their calls."""

    def __init__(self, root: Path) -> None:
        self.root = root / "repo"
        self.bin = root / "bin"
        self.log = root / "calls"
        self.bin.mkdir()
        shutil.copytree(LAB, self.root / "lab", ignore=shutil.ignore_patterns(".ca", "__pycache__"))
        (self.root / "ci").mkdir()
        (self.root / "ci" / "Dockerfile").write_text("FROM scratch\n")
        target = self.root / "deploy" / "targets" / "openshift"
        target.mkdir(parents=True)
        shutil.copy(ROOT / "deploy" / "targets" / "openshift" / "deploy", target)
        for tool in ("docker", "kind", "kubectl", "helm", "openssl", "python3"):
            self.fake(tool)

    def fake(self, tool: str, body: str = "") -> None:
        path = self.bin / tool
        # One write per call: the tools of a pipe run at the same time.
        record = f'printf "%s\\n" "{tool} ${{*//$\'\\n\'/ }}" >>"$CALLS"'
        # Read the input as the real tool does: a reader that ends early breaks the pipe of the script (exit 141).
        read_input = '[[ "$*" != *"-f -" ]] || cat >/dev/null'
        path.write_text(f"#!/usr/bin/env bash\n{record}\n{read_input}\n{body}\n")
        path.chmod(0o755)

    def run(self, script: str, *args: str) -> tuple[int, list[str]]:
        env = {"PATH": f"{self.bin}:{os.environ['PATH']}", "CALLS": str(self.log), "HOME": str(self.root)}
        command = ["bash", str(self.root / "lab" / script), *args]
        done = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
        return done.returncode, self.log.read_text().splitlines() if self.log.exists() else []


@pytest.fixture
def shell(tmp_path: Path) -> Shell:
    return Shell(tmp_path)


def test_up_builds_cairn_and_touches_only_the_lab_cluster(shell: Shell) -> None:
    code, calls = shell.run("up.sh")
    assert code == 0, calls
    # An image that is there may be an old Cairn: the lab builds it on every run.
    assert any(c.startswith("docker build -t cairn-api:lab ") for c in calls)
    for call in calls:
        if call.startswith("kubectl "):
            assert call.startswith("kubectl --context kind-cairn-lab "), f"name the cluster (lab_kubectl): {call}"
        if call.startswith("helm "):
            assert " --kube-context kind-cairn-lab " in call, f"name the cluster (--kube-context): {call}"


def test_up_run_again_restarts_the_simulators_and_then_seeds_them_again(shell: Shell) -> None:
    # Each run makes a new CA; a pod keeps the certificate it started with, and a job never runs twice.
    shell.fake("kind", "echo cairn-lab")
    code, calls = shell.run("up.sh")
    assert code == 0, calls
    assert not any(c.startswith("kind create") for c in calls)

    def first(part: str) -> int:
        return next(n for n, call in enumerate(calls) if part in call)

    ready = max(first("rollout status deployment/samba-ad"), first("rollout status deployment/vcsim"))
    assert first("openssl") < first("rollout restart deployment/samba-ad") < ready
    assert first("openssl") < first("rollout restart deployment/vcsim") < ready
    assert ready < first("delete job cairn-lab-seed") < first("wait --for=condition=complete job/cairn-lab-seed")


def test_up_stops_when_the_seed_job_fails(shell: Shell) -> None:
    shell.fake("kubectl", '[[ "$*" != *" wait "* ]]')
    code, calls = shell.run("up.sh")
    assert code != 0
    assert "logs job/cairn-lab-seed" in calls[-1]


def test_down_deletes_the_lab_cluster_only_and_fails_when_it_cannot(shell: Shell) -> None:
    ca = shell.root / "lab" / ".ca"
    ca.mkdir()
    shell.fake("kind", "exit 1")
    code, calls = shell.run("down.sh")
    assert code != 0 and ca.exists()  # the cluster is still there: say so, and keep its CA
    shell.fake("kind")
    code, calls = shell.run("down.sh")
    assert code == 0 and not ca.exists()
    assert set(calls) == {"kind delete cluster --name cairn-lab"}


def test_expose_serves_this_machine_only_unless_asked(shell: Shell) -> None:
    # The lab has no sign-in.
    _, calls = shell.run("expose.sh")
    assert " --address 127.0.0.1 " in calls[-1]
    _, calls = shell.run("expose.sh", "10.0.0.1")
    assert " --address 10.0.0.1 " in calls[-1]


# --- The estate ------------------------------------------------------------------------------------------------------


@pytest.fixture
def lab_module(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[str], ModuleType]]:
    """Import a script of lab/ by its name. They run outside the package, so they leave the import path again."""
    names = ("labapi", "setup", "scenarios", "seed")
    monkeypatch.syspath_prepend(str(LAB))
    monkeypatch.syspath_prepend(str(LAB / "seed"))
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    yield importlib.import_module
    for name in names:
        sys.modules.pop(name, None)


@pytest.fixture
def seed(sim: vc.Vcsim, lab_module: Callable[[str], ModuleType], monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """lab/seed/seed.py, with the vcsim of the test as its vCenter."""
    for name, value in {
        "VC_URL": sim.url, "VC_USER": vc.USER, "VC_PASSWORD": vc.PASSWORD, "LAB_CA_FILE": str(sim.ca),
        "LAB_SEED_DIR": str(LAB / "seed"), "LDAP_URL": "ldaps://samba-ad.test", "LDAP_PASSWORD": "pw",
        "LDAP_BIND_USER": "cn=admin,dc=cairn,dc=lab",
    }.items():  # fmt: skip
        monkeypatch.setenv(name, value)
    return lab_module("seed")


def test_the_reader_role_may_list_everything_the_connector_lists() -> None:
    # A missing right is a 403, which fails the run, also for a kind that the cluster does not have.
    documents = yaml.safe_load_all((LAB / "manifests" / "k8s-reader.yaml").read_text())
    rules = next(d for d in documents if d["kind"] == "ClusterRole")["rules"]
    granted = {
        (g, r) for rule in rules if "list" in rule["verbs"] for g in rule["apiGroups"] for r in rule["resources"]
    }
    paths = [path for _, path, _ in (*openshift._WORKLOADS, *openshift._CONTROLLERS)]
    for path in ["/api/v1/nodes", "/api/v1/namespaces", "/api/v1/pods", *paths]:
        parts = path.split("/")
        group = parts[2] if parts[1] == "apis" else ""
        assert (group, parts[-1]) in granted, f"let cairn-lab-reader list {parts[-1]} of the group {group!r}"


def test_the_seeder_shapes_vcsim_and_may_run_twice(seed: ModuleType, sim: vc.Vcsim) -> None:
    seed.seed_vcsim()
    seed.seed_vcsim()
    records = vc.collect_records(sim)
    assert set(vc.named(records, "cluster")) == {"dc1/cl-lab"}
    vms = vc.named(records, "vm")
    assert {name: (vm.payload.get("tags"), vm.payload["hostname"]) for name, vm in vms.items()} == {
        "lab-web-01": ({"Owner": "health"}, "lab-web-01"),
        "lab-app-01": ({"Owner": "health"}, "lab-app-01"),
        "lab-db-01": ({"Owner": "retail"}, "lab-db-01"),
        "lab-db-02": (None, "lab-db-02"),
    }
    assert vms["lab-db-02"].payload["folder"] == "dc1/lab-legacy"


def test_the_seeder_waits_for_a_task_and_fails_with_it(seed: ModuleType) -> None:
    class Task:
        def __init__(self, *states: str) -> None:
            self.states = list(states)

        @property
        def info(self) -> vim.TaskInfo:
            state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
            return vim.TaskInfo(state=state)

    task = Task("running", "running", "success")
    seed.wait_task(task)
    assert task.states == ["success"]
    with pytest.raises(RuntimeError, match="failed"):
        seed.wait_task(Task("running", "error"))


def test_the_seeder_loads_the_directory_over_checked_tls_and_may_run_twice(
    seed: ModuleType, sim: vc.Vcsim, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The mock server of ldap3 keeps its entries in `dit`; both runs of the seeder get the same server.
    servers: list[Any] = []
    new_server, new_connection = ldap3.Server, ldap3.Connection

    def server(*args: Any, **kwargs: Any) -> Any:
        servers[:] = servers or [new_server(*args, **kwargs)]
        return servers[0]

    def connection(server: Any, **kwargs: Any) -> Any:
        conn = new_connection(server, client_strategy=ldap3.MOCK_SYNC, **kwargs)
        conn.strategy.add_entry(kwargs["user"], {"objectClass": ["person"], "sn": "a", "userPassword": "pw"})
        return conn

    monkeypatch.setattr(ldap3, "Server", server)
    monkeypatch.setattr(ldap3, "Connection", connection)
    seed.seed_ad()
    loaded = {dn.lower() for dn in servers[0].dit}
    expected = {dn.lower() for dn, _ in seed.parse_ldif(LAB / "seed" / "ad.ldif")}
    assert expected <= loaded and len(expected) == 29  # 3 OUs, 21 people, 5 teams
    seed.seed_ad()
    assert {dn.lower() for dn in servers[0].dit} == loaded
    tls = servers[0].tls
    assert tls.validate == ssl.CERT_REQUIRED and tls.ca_certs_file == str(sim.ca)


def directory(seed: ModuleType) -> ldap.LdapConnector:
    """The connector `ldap` on the entries of the LDIF, with the objectGUID and the category a directory gives them."""

    def make(settings: ldap.Settings, password: str | None) -> Any:
        conn = ldap.make_connection(settings, password, strategy=ldap3.MOCK_SYNC)
        conn.strategy.add_entry(settings.bind_dn, {"objectClass": ["person"], "sn": "a", "userPassword": "pw"})
        for number, (dn, entry) in enumerate(seed.parse_ldif(LAB / "seed" / "ad.ldif"), 1):
            extra = {"objectGUID": number.to_bytes(16, "little"), "objectCategory": entry["objectClass"][1]}
            conn.strategy.add_entry(dn, {**entry, **extra})
        return conn

    return ldap.LdapConnector(make)


def test_an_entry_of_the_ldif_names_only_entries_above_it(seed: ModuleType) -> None:
    # The seeder adds them in order, once: a directory refuses a manager or a member that it does not have.
    seen: set[str] = set()
    for dn, entry in seed.parse_ldif(LAB / "seed" / "ad.ldif"):
        named = {*entry.get("manager", []), *entry.get("member", [])}
        assert named <= seen, f"move {dn} below {sorted(named - seen)} in lab/seed/ad.ldif"
        seen.add(dn)


# --- The setup and the scenarios, against the real API ---------------------------------------------------------------


def test_the_scenarios_pass_against_the_api(
    database: str, seed: ModuleType, sim: vc.Vcsim, lab_module: Callable[[str], ModuleType],
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    """The setup twice (it may run again), then AC2, AC3, AC5, and AC6 for the directory and the vCenter."""
    labapi, setup, scenarios = (lab_module(name) for name in ("labapi", "setup", "scenarios"))
    seed.seed_vcsim()
    source = next(s for s in setup.SOURCES if s["code"] == "vcenter")
    source["config"]["settings"] |= {"url": sim.url, "username": vc.USER, "ca_file": str(sim.ca)}
    monkeypatch.setenv("CAIRN_SECRET_VCENTER", vc.PASSWORD)
    monkeypatch.setenv("CAIRN_SECRET_AD_BIND", "pw")
    monkeypatch.setattr(labapi.time, "sleep", lambda _: None)
    dead = False
    calls: list[tuple[str, ...]] = []

    def kubectl(*args: str) -> subprocess.CompletedProcess[bytes]:
        nonlocal dead
        calls.append(args)
        if args[0] == "scale":
            dead = args[-1] == "--replicas=0"
        elif "destroy-vm" in args:
            seed.destroy_vm(args[-1])
        return subprocess.CompletedProcess(args, 0, stdout=b"1")

    monkeypatch.setattr(scenarios, "kubectl", kubectl)

    def read(settings: vcenter.Settings, password: str) -> vcenter.Inventory:
        if dead:
            raise ConnectionRefusedError(settings.url)
        return vcenter.read_vcenter(settings, password)

    async def scenario(api: Api) -> None:
        loop = asyncio.get_running_loop()

        async def call(method: str, path: str, body: object) -> object:
            reply = await api(method, path, body=body, headers={"X-Actor": "lab"})
            if reply.status >= 400:
                raise RuntimeError(f"{method} {path} -> {reply.status}: {json.dumps(reply.body)}")
            # No wait before a retry; then the worker.
            vc.rows(database, "update jobs.job set run_after = now() where state = 'queued' returning id")
            await process(database)
            return reply.body

        class Direct(labapi.Lab):  # type: ignore[misc, name-defined]
            def api(self, method: str, path: str, body: object = None, actor: str = "lab") -> object:
                return asyncio.run_coroutine_threadsafe(call(method, path, body), loop).result()

        lab = Direct()

        def steps() -> None:
            setup.setup(lab)
            setup.setup(lab)
            scenarios.check_sources(lab)
            scenarios.scenario_people(lab)
            scenarios.scenario_virtual(lab)
            scenarios.scenario_dead_source(lab)
            for code in ("ad", "vcenter"):
                scenarios.check_second_run(lab, code)

        await asyncio.to_thread(steps)

    collect.register_connector("ldap", lambda: directory(seed))
    collect.register_connector("vcenter", lambda: vcenter.VCenterConnector(read))
    try:
        run(Settings(database_url=database), scenario)
    finally:
        collect.unregister_connector("ldap")
        collect.unregister_connector("vcenter")
    assert calls[-1][-1] == "seed-vcsim"  # a new vcsim pod has lost the estate: the dead source scenario seeds it again


def test_a_run_that_ends_badly_or_without_its_approval_fails_the_scenario(
    lab_module: Callable[[str], ModuleType],
) -> None:
    labapi = lab_module("labapi")

    def lab(job: dict[str, object], sync: dict[str, object]) -> Any:
        found = labapi.Lab()

        def api(method: str, path: str, body: object = None) -> object:
            if path.startswith("/jobs?"):
                return [{"id": 7, "error": None, "result": {"run_id": 3}, **job}]
            if method == "POST":
                return {"id": 7}
            return {"items": [] if "state=done" in path else [{"id": 3, "message": "why", "approved_by": None, **sync}]}

        found.api = api
        return found

    with pytest.raises(RuntimeError, match=r"the collect of ad failed: the connector ldap failed \(X\)"):
        lab({"state": "failed", "error": "the connector ldap failed (X)"}, {}).run_and_apply("ad")
    with pytest.raises(RuntimeError, match="is failed: why"):
        lab({"state": "done"}, {"state": "failed"}).run_and_apply("ad")
    with pytest.raises(RuntimeError, match="without an approval"):
        lab({"state": "done"}, {"state": "done"}).run_and_apply("ad")

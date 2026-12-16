"""Reconciliation, step 11: the vCenter connector (roadmap 4.6, ADR 0041).

The vCenter is `vcsim`, the simulator of govmomi (in the check image; set CAIRN_VCSIM or put `vcsim` on the PATH to
run these tests elsewhere). Each test starts its own: one datacenter in a folder, a cluster of 3 hosts with a resource
pool, a standalone host, 2 VMs per pool, behind TLS with a certificate made for the test.

- The connector reads clusters, hosts and VMs in pages, with identifiers (instance UUID, BIOS UUID, MAC addresses,
  host name), links (VM `runs_on` host, host `member_of` cluster), folder, resource pool and tags.
- As the job `recon.collect`: the items are created with identifiers and links; a VM moved to another host changes its
  link; a VM removed in vcsim follows the missing policy; a VM made by hand with the same BIOS UUID is matched, not
  doubled, and vCenter wins over the hand-made CPU count (template rules).
- Owner rules by tag, resource pool and folder.
- TLS is checked (the CA file and the host name); the password is in no log, job result or error.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import base64
import json
import logging
import os
import re
import shutil
import ssl
import subprocess
import time
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool", "pyVmomi"):
        pytest.importorskip(_module)

import psycopg
from pyVim.connect import Disconnect, SmartConnect
from pyVim.task import CreateFilter, DestroyFilter
from pyVmomi import vim

from cairn import migrate
from cairn.config import Settings
from cairn.recon import collect, vcenter
from cairn.recon.sdk import Config, Record
from test_auth import Api, as_dict, run
from test_recon_match import new_org, ok, process

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "recon vcenter test"}
USER = "cairn-reader"  # vcsim takes no `@` in a user name
PASSWORD = "vc-pw-canary-93d1"  # noqa: S105 (a made-up password)


def finish(task: vim.Task) -> None:
    """Wait for a vcsim task to end, and check that it worked.

    Not pyVim's WaitForTask: while a task is still running, it reads `info.name.info.name`, and with vcsim `info.name`
    can be a method that pyVmomi does not know (no `info`), so it fails at random (CI, 2026-12-16). This waits as it
    does, on the property collector (no sleep), without that check.
    """
    pc = vim.ServiceInstance("ServiceInstance", task._stub).content.propertyCollector  # type: ignore[attr-defined]
    watch = CreateFilter(pc, task)
    try:
        version = None
        for _ in range(1000):  # an outer limit only: each call returns when the task changes
            state = task.info.state
            if state in (vim.TaskInfo.State.success, vim.TaskInfo.State.error):
                break
            version = pc.WaitForUpdates(version).version
        assert state == vim.TaskInfo.State.success, task.info.error
    finally:
        DestroyFilter(watch)


# --- vcsim ------------------------------------------------------------------------------------------------------------


def vcsim_binary() -> str:
    found = os.environ.get("CAIRN_VCSIM") or shutil.which("vcsim")
    if not found:
        if in_project_image():
            pytest.fail("vcsim is missing from the check image")
        pytest.skip("vcsim not found (set CAIRN_VCSIM, or run make check)")
    return found


TLS_FILES = Path(__file__).parent / "data/tls"


def certificate(name: str) -> tuple[Path, Path]:
    """A test-only certificate of tests/data/tls (the check image has no openssl command to make one): `good` names
    127.0.0.1, `other` is another self-signed certificate, so as a CA file it does not trust `good`."""
    file = {"good": "test-only", "other": "test-only-other"}[name]
    return TLS_FILES / f"{file}-cert.pem", TLS_FILES / f"{file}-key.pem"


@dataclass
class Vcsim:
    port: int
    ca: Path

    @property
    def url(self) -> str:
        return f"https://127.0.0.1:{self.port}"

    def settings(self, **extra: object) -> dict[str, object]:
        return {"url": self.url, "username": USER, "ca_file": str(self.ca), "page_size": 2,
                "tag_categories": ["Owner"], **extra}  # fmt: skip

    def connect(self) -> object:
        context = ssl.create_default_context(cafile=str(self.ca))
        return SmartConnect(host="127.0.0.1", port=self.port, user=USER, pwd=PASSWORD, sslContext=context)

    def find(self, kind: type, name: str) -> object:
        si = self.connect()
        content = si.RetrieveContent()  # type: ignore[attr-defined]
        view = content.viewManager.CreateContainerView(content.rootFolder, [kind], True)
        found = next(o for o in view.view if o.name == name)
        return found

    def tag(self, category: str, tag: str, moid: str) -> None:
        """Create a tag of a category and attach it to the VM `moid` (vSphere Automation API)."""
        context = ssl.create_default_context(cafile=str(self.ca))

        def call(method: str, path: str, body: object, head: dict[str, str]) -> object:
            request = urllib.request.Request(  # noqa: S310 (the test vcsim)
                f"{self.url}/rest{path}", data=None if body is None else json.dumps(body).encode(), method=method,
                headers={"Content-Type": "application/json", **head})  # fmt: skip
            with urllib.request.urlopen(request, context=context) as reply:  # noqa: S310
                raw = reply.read()
            answer = json.loads(raw) if raw else None
            return answer.get("value") if isinstance(answer, dict) else None

        basic = base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
        token = str(call("POST", "/com/vmware/cis/session", None, {"Authorization": f"Basic {basic}"}))
        head = {"vmware-api-session-id": token}
        cid = call("POST", "/com/vmware/cis/tagging/category", {"create_spec": {
            "name": category, "description": "", "cardinality": "SINGLE", "associable_types": []}}, head)  # fmt: skip
        tid = call("POST", "/com/vmware/cis/tagging/tag",
                   {"create_spec": {"name": tag, "description": "", "category_id": cid}}, head)  # fmt: skip
        call("POST", f"/com/vmware/cis/tagging/tag-association/id:{tid}?~action=attach",
             {"object_id": {"id": moid, "type": "VirtualMachine"}}, head)  # fmt: skip


@pytest.fixture
def sim() -> Iterator[Vcsim]:
    binary = vcsim_binary()
    cert, key = certificate("good")
    proc = subprocess.Popen(  # noqa: S603 (the vcsim binary)
        [binary, "-l", "127.0.0.1:0", "-folder", "1", "-pool", "1", "-username", USER, "-password", PASSWORD,
         "-tlscert", str(cert), "-tlskey", str(key)],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    )  # fmt: skip
    try:
        assert proc.stdout is not None
        line = proc.stdout.readline()
        found = re.search(r"127\.0\.0\.1:(\d+)/sdk", line)
        assert found, "vcsim did not start"
        yield Vcsim(int(found[1]), cert)
    finally:
        proc.terminate()
        proc.wait(10)


def collect_records(sim: Vcsim, **extra: object) -> list[Record]:
    config = Config(source="vc1", settings=sim.settings(**extra), secret=PASSWORD)
    return list(vcenter.VCenterConnector().collect(config))


def named(records: list[Record], kind: str) -> dict[str, Record]:
    return {str(r.payload["name"]): r for r in records if r.type == kind}


# --- The connector against vcsim, without a database -----------------------------------------------------------------


def test_the_connector_reads_clusters_hosts_and_vms_with_identifiers_links_and_owner_fields(
    sim: Vcsim, caplog: pytest.LogCaptureFixture
) -> None:
    vm0 = sim.find(vim.VirtualMachine, "DC0_H0_VM0")
    sim.tag("Owner", "health", vm0._moId)  # type: ignore[attr-defined]
    sim.tag("Backup", "daily", vm0._moId)  # type: ignore[attr-defined]
    with caplog.at_level(logging.DEBUG):
        records = collect_records(sim)
    assert vcenter.VCenterConnector.record_types == ("cluster", "host", "vm")
    clusters, hosts, vms = named(records, "cluster"), named(records, "host"), named(records, "vm")

    assert set(clusters) == {"DC0/DC0_C0"}
    cluster = clusters["DC0/DC0_C0"]
    assert cluster.key.startswith("domain-c") and cluster.payload["datacenter"] == "DC0"
    assert set(hosts) == {"DC0_H0", "DC0_C0_H0", "DC0_C0_H1", "DC0_C0_H2"}
    member = hosts["DC0_C0_H1"]
    assert list(member.links) == [{"rel_type": "member_of", "to": cluster.key, "to_type": "cluster"}]
    assert list(hosts["DC0_H0"].links) == []  # a standalone host
    assert re.fullmatch(r"[0-9a-f-]{36}", str(member.payload["bios_uuid"]))
    assert member.payload["power_state"] == "on" and isinstance(member.payload["cpu"], int)
    assert member.key.startswith("host-") and member.payload["cluster"] == "DC0_C0"

    assert set(vms) == {"DC0_H0_VM0", "DC0_H0_VM1", "DC0_C0_RP1_VM0", "DC0_C0_RP1_VM1"}
    vm = vms["DC0_H0_VM0"]
    assert vm.key == vm0._moId  # type: ignore[attr-defined]
    assert vm.payload["instance_uuid"] == vm0.config.instanceUuid.lower()  # type: ignore[attr-defined]
    assert vm.payload["bios_uuid"] == vm0.config.uuid.lower()  # type: ignore[attr-defined]
    assert vm.payload["macs"] and all(re.fullmatch(r"([0-9a-f]{2}:){5}[0-9a-f]{2}", m)
                                      for m in vm.payload["macs"])  # type: ignore[attr-defined]  # fmt: skip
    assert vm.payload["power_state"] == "on" and vm.payload["memory_mb"] == 32 and vm.payload["cpu"] == 1
    assert list(vm.links) == [{"rel_type": "runs_on", "to": hosts["DC0_H0"].key, "to_type": "host"}]
    # Owner fields: the folder path (without the hidden folder vm), the resource pool, the tags of the categories set.
    assert vm.payload["folder"] == "DC0/F0" and "resource_pool" not in vm.payload
    assert vm.payload["tags"] == {"Owner": "health"}
    pooled = vms["DC0_C0_RP1_VM0"]
    assert pooled.payload["resource_pool"] == "DC0_C0_RP1" and pooled.payload["cluster"] == "DC0_C0"
    assert "tags" not in pooled.payload
    # Hosts first, then VMs; the log holds counts only.
    logged = " ".join(r.getMessage() + json.dumps(r.__dict__, default=str) for r in caplog.records)
    assert "vcenter inventory read" in logged and PASSWORD not in logged and "DC0_H0_VM0" not in logged


def test_a_datacenter_filter_and_no_tags(sim: Vcsim) -> None:
    assert collect_records(sim, datacenters=["other"]) == []
    records = collect_records(sim, datacenters=["dc0"], tag_categories=[])
    assert len(named(records, "vm")) == 4


def test_tls_is_checked_with_the_ca_file_and_the_host_name(sim: Vcsim) -> None:
    with pytest.raises(ssl.SSLError, match="CERTIFICATE_VERIFY_FAILED"):
        collect_records(sim, ca_file=None)
    # The certificate names 127.0.0.1, not localhost.
    with pytest.raises(ssl.SSLError, match="CERTIFICATE_VERIFY_FAILED"):
        collect_records(sim, url=f"https://localhost:{sim.port}")
    other, _ = certificate("other")
    with pytest.raises(ssl.SSLError):
        collect_records(sim, ca_file=str(other))


def test_a_wrong_password_fails_and_names_no_data(sim: Vcsim) -> None:
    config = Config(source="vc1", settings=sim.settings(), secret="wrong")  # noqa: S106 (a made-up password)
    with pytest.raises(vcenter.VCenterError) as failed:
        list(vcenter.VCenterConnector().collect(config))
    assert str(failed.value) == "vCenter refused the user name or the password"
    with pytest.raises(ValueError, match="secret_name"):
        list(vcenter.VCenterConnector().collect(Config(source="vc1", settings=sim.settings())))


def test_settings_are_checked() -> None:
    read = vcenter.Settings.read
    good = read({"url": "https://vc.example.internal/sdk", "username": "reader"})
    assert (good.host, good.port, good.url) == ("vc.example.internal", 443, "https://vc.example.internal:443")
    base = {"url": "https://vc.example.internal", "username": "reader"}
    for bad in ({"username": "x"}, {"url": "https://vc.example.internal"}, {**base, "url": "http://vc.example"},
                {**base, "url": "https://u:p@vc.example"}, {**base, "url": "https://vc.example/ui"},
                {**base, "tag_categories": "Owner"}, {**base, "datacenters": [1]}, {**base, "page_size": 0},
                {**base, "timeout": 0}, {**base, "ca_file": ""}):  # fmt: skip
        with pytest.raises(ValueError, match="setting"):
            read(bad)


def test_the_connector_is_registered_with_its_mapping_and_template_rules() -> None:
    assert "cairn.recon.vcenter" in collect.CONNECTOR_MODULES
    assert isinstance(collect.find_connector("vcenter"), vcenter.VCenterConnector)
    targets = {(m["record_type"], m["target"]) for m in vcenter.MAPPING}
    assert {("vm", "identifier:cloud_resource_id"), ("vm", "identifier:smbios_uuid"), ("vm", "identifier:mac_address"),
            ("vm", "identifier:hostname"), ("host", "identifier:serial_number"),
            ("vm", "attr:power_state")} <= targets  # fmt: skip
    rules = {(r["attr"], r["source"], r["priority"]) for r in vcenter.RULES}
    assert ("attr:cpu_count", None, 10) in rules and ("attr:power_state", "manual", 20) in rules


# --- With the database: the job recon.collect ----------------------------------------------------------------------


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"recon_vc_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def rows(url: str, sql: str, *params: object) -> list[tuple[object, ...]]:
    with psycopg.connect(url) as conn:
        return conn.execute(sql.encode(), params).fetchall()


async def collect_and_apply(api: Api, url: str) -> dict[str, object]:
    """Run the job recon.collect of the source vc1, approve the run when it waits, and apply it; return the run."""
    with psycopg.connect(url) as conn:
        conn.execute(b"insert into jobs.job (kind, payload, created_by, max_attempts) "
                     b"values ('recon.collect', '{\"source\": \"vc1\"}', 'test', 1)")  # fmt: skip
    await process(url)
    result = rows(url, "select result, error from jobs.job where kind = 'recon.collect' order by id desc limit 1")[0]
    assert isinstance(result[0], dict) and result[0]["state"] == "loaded", result
    rid = int(result[0]["run_id"])
    await process(url)
    found = as_dict(ok(await api("GET", f"/sync-runs?run_id={rid}"))["items"][0])  # type: ignore[index]
    if found["state"] == "planned":
        ok(await api("POST", f"/sync-runs/approve?run_id={rid}", headers=ACTOR))
        await process(url)
        found = as_dict(ok(await api("GET", f"/sync-runs?run_id={rid}"))["items"][0])  # type: ignore[index]
    return found


ITEMS = """
select k.code, c.name, o.name, c.lifecycle
from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id join party.organization_info o on o.id = c.org_id
where c.deleted_at is null order by k.code, c.name
"""
RELS = """
select s.name, t.code, g.name from cmdb.ci_rel r
join cmdb.rel_type t on t.id = r.rel_type_id join cmdb.ci s on s.id = r.source_ci_id
join cmdb.ci g on g.id = r.target_ci_id
where r.deleted_at is null
"""


def test_ac_items_identifiers_links_a_moved_vm_a_removed_vm_and_a_vm_made_by_hand(
    database: str, sim: Vcsim, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CAIRN_SECRET_VC1_PASSWORD", PASSWORD)
    by_hand = sim.find(vim.VirtualMachine, "DC0_C0_RP1_VM1")
    tagged = sim.find(vim.VirtualMachine, "DC0_H0_VM0")
    sim.tag("Owner", "health", tagged._moId)  # type: ignore[attr-defined]

    async def scenario(api: Api) -> None:
        provider = await new_org(api, "Provider")
        orgs = {}
        for name in ("Health", "Retail", "Ops"):
            body = {"name": name, "parent_id": provider}
            orgs[name] = str(ok(await api("POST", "/organizations", body=body, headers=ACTOR), 201)["id"])
        # A VM made by hand: the same BIOS UUID, another name, a CPU count typed by hand.
        body = {"class": "virtual_machine", "name": "legacy-vm", "organization_id": provider, "lifecycle": "active",
                "attrs": {"cpu_count": 99},
                "identifiers": [{"kind": "smbios_uuid", "value": by_hand.config.uuid}]}  # type: ignore[attr-defined]  # fmt: skip
        legacy = str(ok(await api("POST", "/cis", body=body, headers=ACTOR), 201)["id"])

        config = {"settings": sim.settings(), "secret_name": "vc1-password"}
        source = {"code": "vc1", "label": "vCenter 1", "kind": "connector", "connector": "vcenter",
                  "organization_id": provider, "subject": "sub-vc1", "config": config, "on_missing": "retire",
                  "missing_grace_runs": 1, "stop_missing_pct": None, "stop_min_records_pct": None}  # fmt: skip
        ok(await api("POST", "/sources", body=source, headers=ACTOR), 201)
        rules = {"rules": [
            {"from_field": "tags.Owner", "match": "equals", "value": "health", "organization_id": orgs["Health"]},
            {"from_field": "resource_pool", "match": "equals", "value": "DC0_C0_RP1",
             "organization_id": orgs["Retail"]},
            {"from_field": "folder", "match": "prefix", "value": "DC0/F0", "organization_id": orgs["Ops"]},
        ]}  # fmt: skip
        ok(await api("PUT", "/sources/vc1/owner-rules", body=rules, headers=ACTOR))

        done = await collect_and_apply(api, database)
        assert done["state"] == "done", done
        items = rows(database, ITEMS)
        for row in [
            ("server", "DC0_C0_H0", "Provider", "active"),
            ("server", "DC0_H0", "Provider", "active"),
            ("virtual_machine", "DC0_C0_RP1_VM0", "Retail", "active"),  # the resource pool
            ("virtual_machine", "DC0_H0_VM0", "Health", "active"),  # the tag Owner
            ("virtual_machine", "DC0_H0_VM1", "Ops", "active"),  # the folder
            ("vmware_cluster", "DC0/DC0_C0", "Provider", "active"),
        ]:
            assert row in items, (row, items)
        # The VM made by hand is matched by its BIOS UUID, not doubled: it keeps its name and its owner (an item that
        # exists keeps its owner), and vCenter wins for the CPU count (the template rules of the connector).
        vms = [i for i in items if i[0] == "virtual_machine"]
        assert len(vms) == 4 and ("virtual_machine", "legacy-vm", "Provider", "active") in vms
        assert rows(database, "select attrs ->> 'cpu_count', attrs ->> 'power_state' from cmdb.ci where id = %s",
                    legacy) == [("1", "on")]  # fmt: skip
        assert rows(database, "select count(*) from cmdb.ci_identifier where kind = 'smbios_uuid' and value = %s",
                    by_hand.config.uuid.lower()) == [(1,)]  # type: ignore[attr-defined]  # fmt: skip
        reply = await api("GET", "/recon-rules")
        assert reply.status == 200 and isinstance(reply.body, list)
        assert {(as_dict(r)["attr"], as_dict(r)["source"]) for r in reply.body} >= {
            ("attr:cpu_count", "vc1"), ("attr:cpu_count", "manual"), ("attr:power_state", "vc1")}  # fmt: skip

        # The template rules come only with the first collect: an administrator may remove them for good.
        assert (await api("PUT", "/recon-rules", body={"rules": []}, headers=ACTOR)).status == 200

        # Identifiers.
        idents = rows(database, "select c.name, i.kind, i.value from cmdb.ci_identifier i "
                                "join cmdb.ci c on c.id = i.ci_id")  # fmt: skip
        vm0 = tagged
        assert ("DC0_H0_VM0", "cloud_resource_id", vm0.config.instanceUuid.lower()) in idents  # type: ignore[attr-defined]
        assert ("DC0_H0_VM0", "smbios_uuid", vm0.config.uuid.lower()) in idents  # type: ignore[attr-defined]
        assert any(n == "DC0_H0_VM0" and k == "mac_address" for n, k, _ in idents)
        assert any(n == "DC0_C0_H0" and k == "smbios_uuid" for n, k, _ in idents)
        # Links.
        rels = rows(database, RELS)
        for rel in [("DC0_H0_VM0", "runs_on", "DC0_H0"), ("DC0_C0_H1", "member_of", "DC0/DC0_C0")]:
            assert rel in rels, (rel, rels)
        moved_from = next(g for s, t, g in rels if s == "DC0_C0_RP1_VM0" and t == "runs_on")

        # In vcsim: one VM moves to another host of the cluster, another one is removed.
        si = sim.connect()
        try:
            content = si.RetrieveContent()  # type: ignore[attr-defined]
            view = content.viewManager.CreateContainerView(content.rootFolder, [vim.VirtualMachine], True)
            vms_now = {v.name: v for v in view.view}
            hview = content.viewManager.CreateContainerView(content.rootFolder, [vim.HostSystem], True)
            target = next(h for h in hview.view if h.name.startswith("DC0_C0_H") and h.name != moved_from)
            moved_to = str(target.name)
            finish(vms_now["DC0_C0_RP1_VM0"].RelocateVM_Task(vim.vm.RelocateSpec(host=target)))
            gone = vms_now["DC0_H0_VM1"]
            finish(gone.PowerOffVM_Task())
            gone.Destroy_Task()  # vcsim: waiting on this task fails once the VM is gone; wait for the VM instead
            # Compare the object ids, not the names: reading the name of a VM that vcsim has just removed raises
            # ManagedObjectNotFound (a failure seen in CI when the view still listed it).
            for _ in range(100):
                if gone._moId not in {v._moId for v in view.view}:
                    break
                time.sleep(0.1)
        finally:
            Disconnect(si)

        done = await collect_and_apply(api, database)
        assert done["state"] == "done", done
        rels = rows(database, RELS)
        assert ("DC0_C0_RP1_VM0", "runs_on", moved_to) in rels and (
            "DC0_C0_RP1_VM0", "runs_on", moved_from) not in rels  # fmt: skip
        # The removed VM follows the missing policy of the source (retire, after a grace of 1 run).
        assert ("virtual_machine", "DC0_H0_VM1", "Ops", "retired") in rows(database, ITEMS)

        reply = await api("GET", "/recon-rules")
        assert reply.status == 200 and reply.body == []

        # The password is in no job result, job error or log.
        text = json.dumps(rows(database, "select result, error from jobs.job"), default=str) + capsys.readouterr().err
        assert PASSWORD not in text

    run(Settings(database_url=database), scenario)


def test_host_names_and_uuids() -> None:
    assert vcenter._hostname("ESX-01.Example.Internal") == "esx-01.example.internal"  # noqa: SLF001
    assert vcenter._hostname("10.0.0.5") is None and vcenter._hostname("DC0_H0") is None  # noqa: SLF001
    assert vcenter._uuid("4210B3C4-0000-1111-2222-333344445555") == "4210b3c4-0000-1111-2222-333344445555"  # noqa: SLF001
    assert vcenter._uuid("not a uuid") is None  # noqa: SLF001

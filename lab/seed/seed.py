#!/usr/bin/env python3
"""The seeder of the connector lab (docs/design/connector-lab.md), run by the seed job (lab/manifests/seed-job.yaml)
with the check image, which holds pyvmomi and ldap3.

    seed.py seed               shape the vcsim inventory and load the Active Directory estate
    seed.py seed-vcsim         shape the vcsim inventory only (the dead-source scenario of lab/scenarios.py restores
                               the estate after it scales the simulator back up, and the directory is untouched)
    seed.py destroy-vm NAME    destroy one VM of vcsim (the missing policy scenario of lab/scenarios.py)

The vcsim inventory starts from the simulator's own (`-folder 1 -pool 1`: a datacenter, a cluster with three hosts, a
standalone host and four VMs); the seeder gives the datacenter, the cluster and the VMs the names of the lab estate,
gives each VM its name as guest host name, moves one VM into a folder of its own (the folder owner rule reads it) and
tags the others with the `Owner` category (the tag owner rule reads it). vcsim has no host rename, so
the hosts keep their simulator names.

The directory estate is lab/seed/ad.ldif, applied in order: an entry names (`manager`, `member`) only entries above it.
"""

import base64
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import ldap3  # type: ignore[import-untyped]
from pyVim.connect import SmartConnect
from pyVmomi import vim, vmodl

# The vcsim variables serve both commands (the seed job and `destroy-vm`, which runs inside the vcsim pod); the LDAP
# ones serve the seed command only, so the vcsim pod does not need them.
VC_URL = os.environ["VC_URL"]
VC_USER = os.environ["VC_USER"]
VC_PASSWORD = os.environ["VC_PASSWORD"]
CA_FILE = os.environ.get("LAB_CA_FILE", "/etc/cairn-lab/ca.pem")
SEED_DIR = Path(os.environ.get("LAB_SEED_DIR", "/seed"))

# The vcsim names (from `-folder 1 -pool 1`) to the names of the lab estate. vcsim renames datacenters, clusters and
# VMs, not hosts, so the hosts keep their names. A name that is not there (a second seed) is skipped; a rename the
# simulator refuses fails the seed, so the lab never runs half-seeded.
RENAMES: dict[str, str] = {
    "DC0": "dc1",
    "DC0_C0": "cl-lab",
    "DC0_H0_VM0": "lab-web-01",
    "DC0_H0_VM1": "lab-app-01",
    "DC0_C0_RP1_VM0": "lab-db-01",
    "DC0_C0_RP1_VM1": "lab-db-02",
}
# The folder the folder owner rule reads: one VM lives in it, untagged.
FOLDER = "lab-legacy"
FOLDER_VM = "lab-db-02"
# The VMs of each owner, for the `Owner` tag category (the others are owned by their folder).
TAGS = {"lab-web-01": "health", "lab-app-01": "health", "lab-db-01": "retail"}

_session_id: str | None = None


def connect_vcsim() -> Any:
    parts = urlsplit(VC_URL)
    context = ssl.create_default_context(cafile=CA_FILE)
    return SmartConnect(  # type: ignore[no-untyped-call]
        host=parts.hostname, port=parts.port or 443, user=VC_USER, pwd=VC_PASSWORD, sslContext=context
    )


def wait_task(task: Any) -> None:
    """Wait for a task: vcsim runs it beside the call, so it is often still `running` when the call returns. (Not
    pyVmomi's WaitForTask: it reads a field vcsim does not carry.) A task that fails, fails the seed."""
    deadline = time.monotonic() + 30
    while (state := task.info.state) not in (vim.TaskInfo.State.success, vim.TaskInfo.State.error):
        if time.monotonic() > deadline:
            raise RuntimeError(f"the vcsim task is still {state} after 30 s")
        time.sleep(0.05)
    if state == vim.TaskInfo.State.error:
        raise RuntimeError(f"the vcsim task failed: {task.info.error}")


def find(content: Any, kind: type, name: str) -> Any:
    view = content.viewManager.CreateContainerView(content.rootFolder, [kind], True)
    try:
        return next(o for o in view.view if o.name == name)
    finally:
        view.Destroy()


def api(method: str, path: str, body: object | None) -> Any:
    """One call of the vSphere Automation API (the tagging service of vcsim); the session is kept between calls."""
    global _session_id  # noqa: PLW0603 (the lab keeps one session)
    basic = base64.b64encode(f"{VC_USER}:{VC_PASSWORD}".encode()).decode()
    headers = {"Content-Type": "application/json", "Authorization": f"Basic {basic}"}
    if _session_id:
        headers["vmware-api-session-id"] = _session_id
    request = urllib.request.Request(  # noqa: S310 (the lab vcsim, over https with the lab CA)
        f"{VC_URL}{path}", data=None if body is None else json.dumps(body).encode(), method=method, headers=headers
    )
    with urllib.request.urlopen(request, context=ssl.create_default_context(cafile=CA_FILE)) as reply:  # noqa: S310
        raw = reply.read()
    answer = json.loads(raw) if raw else None
    value = answer.get("value") if isinstance(answer, dict) else None
    if method == "POST" and path.endswith("/session"):
        _session_id = str(value)
    return value


def _tagging_id_by_name(kind: str, name: str) -> str:
    """The id of the tag category or tag of this name. vcsim lists a kind as bare ids and does not honour a
    `?~name=` filter, so every id is read back by its own path (`/id:<quoted id>`, the form the vCenter connector
    uses) to learn its name."""
    for entity_id in api("GET", f"/rest/com/vmware/cis/tagging/{kind}", None) or []:
        entity = api("GET", f"/rest/com/vmware/cis/tagging/{kind}/id:{quote(str(entity_id), safe='')}", None)
        if isinstance(entity, dict) and entity.get("name") == name:
            return str(entity_id)
    raise RuntimeError(f"the vcsim tagging service has no {kind} named {name}")


def tag_vms(content: Any) -> None:
    """The `Owner` tag category and its tags, attached to the VMs of the estate."""
    api("POST", "/rest/com/vmware/cis/session", None)
    try:
        category = str(
            api(
                "POST",
                "/rest/com/vmware/cis/tagging/category",
                {"create_spec": {"name": "Owner", "description": "", "cardinality": "SINGLE", "associable_types": []}},
            )
        )
    except urllib.error.HTTPError:  # a second seed finds the category there
        category = _tagging_id_by_name("category", "Owner")
    tag_ids: dict[str, str] = {}
    for tag in sorted(set(TAGS.values())):
        try:
            tag_ids[tag] = str(
                api(
                    "POST",
                    "/rest/com/vmware/cis/tagging/tag",
                    {"create_spec": {"name": tag, "description": "", "category_id": category}},
                )
            )
        except urllib.error.HTTPError:  # a second seed finds the tag there
            tag_ids[tag] = _tagging_id_by_name("tag", tag)
    for name, tag in sorted(TAGS.items()):
        vm = find(content, vim.VirtualMachine, name)
        api(
            "POST",
            f"/rest/com/vmware/cis/tagging/tag-association/id:{tag_ids[tag]}?~action=attach",
            {"object_id": {"id": vm._moId, "type": "VirtualMachine"}},
        )
        print(f"tagged {name} with Owner={tag}", flush=True)


def seed_vcsim() -> None:
    content = connect_vcsim().RetrieveContent()
    for old, new in RENAMES.items():
        for kind in (vim.Datacenter, vim.ComputeResource, vim.VirtualMachine):
            try:
                found = find(content, kind, old)
            except StopIteration:
                continue
            wait_task(found.Rename(new))
            print(f"renamed {old} to {new}", flush=True)
            break
    datacenter = find(content, vim.Datacenter, "dc1")
    try:
        folder = find(content, vim.Folder, FOLDER)
    except StopIteration:
        # vcsim creates the folder and returns it (not a task), so there is no task to wait for.
        datacenter.vmFolder.CreateFolder(FOLDER)
        folder = find(content, vim.Folder, FOLDER)
    vm = find(content, vim.VirtualMachine, FOLDER_VM)
    if vm.parent._moId != folder._moId:
        # The move-into-folder method lives on the folder and takes the list of entities to move (vim.Folder),
        # not on the VM; vcsim implements it in simulator/folder.go.
        wait_task(folder.MoveIntoFolder_Task([vm]))
        print(f"moved {FOLDER_VM} into {FOLDER}", flush=True)
    for name in (*TAGS, FOLDER_VM):
        # `SET.` writes a property of the simulated VM: without a guest, the connector would find no host name.
        host_name = vim.option.OptionValue(key="SET.guest.hostName", value=name)  # type: ignore[no-untyped-call]
        spec = vim.vm.ConfigSpec(extraConfig=[host_name])  # type: ignore[no-untyped-call]
        wait_task(find(content, vim.VirtualMachine, name).ReconfigVM_Task(spec))
    tag_vms(content)


def parse_ldif(path: Path) -> Iterator[tuple[str, dict[str, list[str]]]]:
    """The entries of a plain LDIF file, in order: `dn:` starts one, a leading space continues the last value."""
    dn: str | None = None
    entry: dict[str, list[str]] = {}
    last: str | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        if line.startswith(" "):
            if last is None:
                raise ValueError(f"{path}: a continuation line without an attribute")
            entry[last][-1] += line[1:]
            continue
        name, _, value = line.partition(": ")
        if name == "dn":
            if dn is not None:
                yield dn, entry
            dn, entry, last = value, {}, None
            continue
        if dn is None:
            raise ValueError(f"{path}: an attribute before the first dn")
        entry.setdefault(name, []).append(value)
        last = name
    if dn is not None:
        yield dn, entry


def seed_ad() -> None:
    url, bind_user, password = os.environ["LDAP_URL"], os.environ["LDAP_BIND_USER"], os.environ["LDAP_PASSWORD"]
    tls = ldap3.Tls(ca_certs_file=CA_FILE, validate=ssl.VerifyMode.CERT_REQUIRED)
    server = ldap3.Server(url, use_ssl=True, tls=tls, get_info=ldap3.NONE)
    with ldap3.Connection(server, user=bind_user, password=password, authentication=ldap3.SIMPLE) as conn:
        if not conn.bind():
            raise RuntimeError("the directory refused the bind user or the password")
        failed: list[tuple[str, str]] = []
        for dn, entry in parse_ldif(SEED_DIR / "ad.ldif"):
            if conn.add(dn, attributes=entry):  # keyword: the second positional parameter of add is object_class
                print(f"added {dn}", flush=True)
            elif conn.result["result"] != ldap3.core.results.RESULT_ENTRY_ALREADY_EXISTS:  # there after a second seed
                failed.append((dn, str(conn.result["description"])))
        if failed:
            raise RuntimeError(f"the directory refused entries: {failed}")
        print("the directory estate is loaded", flush=True)


def _power_state(content: Any, vm: Any) -> str:
    """The power state of one VM. The container view that finds the VM does not carry its runtime properties, so they
    are fetched with one property-collector call, the way the connector fetches them."""
    pc: Any = vmodl.query.PropertyCollector
    spec = pc.FilterSpec(
        objectSet=[pc.ObjectSpec(obj=vm)],
        propSet=[pc.PropertySpec(type=vim.VirtualMachine, pathSet=["runtime.powerState"])],
    )
    page = content.propertyCollector.RetrievePropertiesEx([spec], pc.RetrieveOptions())
    return str(page.objects[0].propSet[0].val)


def destroy_vm(name: str) -> None:
    content = connect_vcsim().RetrieveContent()
    vm = find(content, vim.VirtualMachine, name)
    # vSphere refuses to destroy a VM that is on, and to power off a VM that is off.
    if _power_state(content, vm) == "poweredOn":
        wait_task(vm.PowerOffVM_Task())
    wait_task(vm.Destroy_Task())
    print(f"destroyed {name}", flush=True)


def _retry_until_ready(work: Callable[[], None]) -> None:
    """Run `work` until it stops raising: the simulators start beside their caller, so the first calls meet a closed
    port. Both seed commands are idempotent, so a retry re-runs what already succeeded without duplicating it."""
    deadline = time.monotonic() + 300
    while True:
        try:
            work()
            return
        except Exception as exc:  # noqa: BLE001 (a simulator is not ready yet)
            if time.monotonic() > deadline:
                raise
            print(f"not ready yet ({type(exc).__name__}: {exc}), waiting", flush=True)
            time.sleep(5)


def seed_everything() -> None:
    """Shape the vcsim inventory and load the Active Directory estate: the two steps of the `seed` command."""
    seed_vcsim()
    seed_ad()


def main() -> None:
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "seed":
        _retry_until_ready(seed_everything)
    elif command == "seed-vcsim":
        _retry_until_ready(seed_vcsim)
    elif command == "destroy-vm":
        destroy_vm(sys.argv[2])
    else:
        raise SystemExit("usage: seed.py seed | seed-vcsim | destroy-vm NAME")


if __name__ == "__main__":
    main()

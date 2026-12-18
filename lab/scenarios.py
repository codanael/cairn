#!/usr/bin/env python3
"""The scenarios of the connector lab (docs/design/connector-lab.md): what the lab proves, one function per scenario
of the spec (AC1 to AC6), run in order after lab/up.sh. Each scenario raises when the estate is not what it should
be; the script prints a line per scenario and exits non-zero when one failed.

The scenarios talk to the lab API through a port-forward (lab/labapi.py) and to the cluster with kubectl; they hold
no password and no token.
"""

import re
import subprocess
import sys
import urllib.request
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

from labapi import CLUSTER, NAMESPACE, Lab
from setup import SOURCES

# What a run counts when it writes something, or a record is refused.
WRITES = ("created", "updated", "failed", "dropped", "party_error",
          "party_created", "party_updated", "party_deactivated", "party_removed")  # fmt: skip
# Open a TLS connection to host:port, checked against the lab CA; it runs in the vcsim pod, which has Python and the CA.
TLS_CHECK = (
    "import socket, ssl, sys; c = ssl.create_default_context(cafile='/etc/cairn-lab/ca.pem'); "
    "c.wrap_socket(socket.create_connection((sys.argv[1], int(sys.argv[2])), 10), server_hostname=sys.argv[1]).close()"
)


def check(condition: object, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def kubectl(*args: str) -> subprocess.CompletedProcess[bytes]:
    done = subprocess.run(
        ["kubectl", "--context", f"kind-{CLUSTER}", "-n", NAMESPACE, *args], capture_output=True, check=False
    )
    check(done.returncode == 0, f"kubectl {args[0]} failed: {done.stderr.decode(errors='replace').strip()[-400:]}")
    return done


def path_name(name: str) -> str:
    """The name of a CI without the path its connector prefixes it with: a cluster is named "<datacenter>/<name>",
    a namespace "<cluster>/<name>", a workload "<cluster>/<namespace>/<name>", so a scenario that knows the short
    name has to compare the last part of the stored one."""
    return name.rsplit("/", 1)[-1]


def find_cis(lab: Lab, name: str, include_obsolete: bool = False) -> list[dict[str, Any]]:
    """The items of this name. The list leaves out the retired and disposed items unless `include_obsolete`: AC3
    retires a VM and then has to see it, so it passes the flag."""
    obsolete = "&include_obsolete=true" if include_obsolete else ""
    page = lab.api("GET", f"/cis?q={quote(name)}{obsolete}")
    return [ci for ci in page["items"] if path_name(ci["name"]) == name]


def identifiers(lab: Lab, item: dict[str, Any]) -> set[str]:
    """The kinds of identifier of an item; a list row leaves them out."""
    return {i["kind"] for i in lab.api("GET", f"/cis/{item['id']}")["identifiers"]}


def people(lab: Lab, name: str) -> list[dict[str, Any]]:
    page = lab.api("GET", f"/people?q={quote(name)}&include_inactive=true")
    return [p for p in page["items"] if p["name"] == name]


def person(lab: Lab, name: str) -> dict[str, Any]:
    found = people(lab, name)
    check(found, f"the person {name} is not in the party module")
    full: dict[str, Any] = lab.api("GET", f"/people/{found[0]['id']}")
    return full


def team(lab: Lab, name: str) -> dict[str, Any]:
    found: list[dict[str, Any]] = [t for t in lab.api("GET", "/teams")["items"] if t["name"] == name]
    check(found, f"the team {name} is not in the party module")
    return found[0]


def totals(lab: Lab) -> dict[str, int]:
    """How many items, people and teams Cairn holds."""
    return {path: lab.api("GET", f"{path}?limit=1")["total"] for path in ("/cis", "/people", "/teams")}


# --- AC1 -------------------------------------------------------------------------------------------------------------


def scenario_up(lab: Lab) -> None:
    """The stack answers, the simulators answer over TLS with the lab CA, and the three sources exist with their
    settings and secret names."""
    with urllib.request.urlopen(f"{lab.base}/healthz", timeout=10) as reply:  # noqa: S310 (the lab API)
        check(reply.status == 200, "the API is not healthy")
    with urllib.request.urlopen(f"{lab.base}/", timeout=10) as reply:  # noqa: S310 (the lab UI)
        check(reply.status == 200 and "html" in reply.headers.get("Content-Type", ""), "the UI does not answer")
    kubectl("rollout", "status", "deployment/cairn-worker", "--timeout=60s")
    for host, port in (("samba-ad", "636"), ("vcsim", "443")):
        name = f"{host}.{NAMESPACE}.svc"
        kubectl("exec", "deploy/vcsim", "--", "python3", "-c", TLS_CHECK, name, port)
    check_sources(lab)


def check_sources(lab: Lab) -> None:
    sources = {source["code"]: source for source in lab.api("GET", "/sources")}
    for expected in SOURCES:
        code = expected["code"]
        check(code in sources, f"the source {code} does not exist")
        check(sources[code]["connector"] == expected["connector"], f"the source {code} has another connector")
        config = sources[code]["config"]
        check(config["secret_name"] == expected["config"]["secret_name"], f"the source {code} has another secret name")
        check(config["settings"] == expected["config"]["settings"], f"the source {code} has other settings")


# --- AC2 -------------------------------------------------------------------------------------------------------------


def scenario_people(lab: Lab) -> None:
    """The active people, teams and memberships of the directory arrive, in their organizations. The connector marks
    disabled AD accounts inactive (unit-tested); the party module creates no party for an account that was never
    active, so disabled accounts do not appear here."""
    run = lab.run_and_apply("ad")
    check(not run["counts"].get("party_error"), "a person, team or membership of the directory was refused")
    health, retail, it = lab.org("Health"), lab.org("Retail"), lab.org("IT")
    amara = person(lab, "Amara Okafor")
    check(amara["organization"]["id"] == health, "Amara Okafor is not in Health")
    check(amara["manager"]["name"] == "Nadia Farouk", "Amara Okafor has no manager")
    check("health-care" in [t["team"]["name"] for t in amara["teams"]], "Amara Okafor is not in health-care")
    nadia = person(lab, "Nadia Farouk")
    check(nadia["organization"]["id"] == health, "Nadia Farouk is not in Health")
    omar = person(lab, "Omar Haddad")
    check(omar["organization"]["id"] == retail, "Omar Haddad is not in Retail")
    yusuf = person(lab, "Yusuf Demir")
    check(yusuf["organization"]["id"] == it, "Yusuf Demir is not in IT")
    for name, owner in (("health-care", health), ("health-clinical", health), ("retail-stores", retail),
                        ("retail-online", retail), ("it-ops", it)):  # fmt: skip
        check(team(lab, name)["organization"]["id"] == owner, f"the team {name} is not in its organization")
    for name in ("Ivan Ilic", "Mira Costa"):
        check(not people(lab, name), f"{name} has a disabled account and must not be in the party module")


# --- AC3 -------------------------------------------------------------------------------------------------------------


def scenario_virtual(lab: Lab) -> None:
    """The virtual estate arrives with its identifiers and links, owned by the tag and folder rules; a VM removed in
    vcsim follows the missing policy after the grace of the source."""
    lab.run_and_apply("vcenter")
    health, retail = lab.org("Health"), lab.org("Retail")
    web = find_cis(lab, "lab-web-01")
    check(len(web) == 1, "the VM lab-web-01 is not an item")
    missing = {"smbios_uuid", "cloud_resource_id", "hostname"} - identifiers(lab, web[0])
    check(not missing, f"lab-web-01 has no identifier {sorted(missing)}")
    check(web[0]["organization_id"] == health, "lab-web-01 is not owned by Health (tag rule)")
    db01 = find_cis(lab, "lab-db-01")
    check(db01 and db01[0]["organization_id"] == retail, "lab-db-01 is not owned by Retail (tag rule)")
    db02 = find_cis(lab, "lab-db-02")
    check(db02 and db02[0]["organization_id"] == retail, "lab-db-02 is not owned by Retail (folder rule)")
    host = find_cis(lab, "DC0_H0")
    check(host and "smbios_uuid" in identifiers(lab, host[0]), "the host has no smbios uuid")
    relationships = lab.api("GET", f"/cis/{web[0]['id']}/relationships")
    check(
        any(r["rel_type"] == "runs_on" and r["ci"]["name"] == "DC0_H0" for r in relationships),
        "lab-web-01 does not run on its host",
    )
    # vcsim has no rename for hosts, so the cluster members keep their simulator names.
    member = find_cis(lab, "DC0_C0_H0")
    check(member, "the host DC0_C0_H0 is not an item")
    relationships = lab.api("GET", f"/cis/{member[0]['id']}/relationships")
    check(
        any(r["rel_type"] == "member_of" and r["ci"]["name"] == "dc1/cl-lab" for r in relationships),
        "DC0_C0_H0 is not a member of the cluster cl-lab",
    )
    # A VM leaves the simulator: the missing policy applies after the grace of the source (one run).
    kubectl("exec", "deploy/vcsim", "--", "python3", "/seed/seed.py", "destroy-vm", "lab-db-01")
    lab.run_and_apply("vcenter")
    lab.run_and_apply("vcenter")
    gone = find_cis(lab, "lab-db-01", include_obsolete=True)
    check(gone and gone[0]["lifecycle"] == "retired", "the removed VM did not follow the missing policy")


# --- AC4 -------------------------------------------------------------------------------------------------------------


def scenario_workloads(lab: Lab) -> None:
    """The workloads of the lab cluster arrive, owned by their namespace label; Cairn's own workloads are among
    them."""
    lab.run_and_apply("kubernetes")
    health, retail, cairn = lab.org("Health"), lab.org("Retail"), lab.org("Cairn")
    for name, owner in (
        ("cairn-api", cairn),
        ("cairn-worker", cairn),
        ("health-records", health),
        ("retail-shop", retail),
    ):
        found = [ci for ci in find_cis(lab, name) if ci["class"] == "openshift_workload"]
        check(found, f"the workload {name} is not an item")
        check(found[0]["organization_id"] == owner, f"the workload {name} is not owned by {owner}")
    # The platform of the cluster is named like the namespace, so take the namespace by its class.
    namespaces = [ci for ci in find_cis(lab, "cairn-lab") if ci["class"] == "namespace"]
    check(namespaces, "the namespace cairn-lab is not an item")
    check(namespaces[0]["organization_id"] == cairn, "the namespace cairn-lab is not owned by Cairn")
    platforms = lab.api("GET", "/cis?class=container_platform&limit=1")
    check(platforms["total"] >= 1, "the platform of the cluster is not an item")
    check(find_cis(lab, f"{CLUSTER}-control-plane"), "the node of the cluster is not an item")


# --- AC5 -------------------------------------------------------------------------------------------------------------


def scenario_dead_source(lab: Lab) -> None:
    """A dead source aborts its run: nothing is written and the job fails with the kind of error only."""
    before = totals(lab)
    kubectl("scale", "deploy/vcsim", "--replicas=0")
    try:
        # A pod that is stopping may still answer: the source is dead once its pod is gone.
        kubectl("wait", "--for=delete", "pod", "-l", "app=vcsim", "--timeout=60s")
        job = lab.run_source("vcenter")
        check(job["state"] == "failed", "the collect of a dead vcsim did not fail")
        check(
            re.fullmatch(r"RuntimeError: the connector vcenter failed \(\w+\)", job["error"] or ""),
            f"the job error says more than the kind of error: {job['error']}",
        )
        run = lab.api("GET", "/sync-runs?source=vcenter&limit=1")["items"][0]
        check(run["state"] == "cancelled", "the run of the dead source was not aborted")
        check(totals(lab) == before, "the run of the dead source wrote something")
    finally:
        # vcsim keeps its inventory in memory only, and the seed job ran once at up.sh, so a pod scaled back up
        # starts with the simulator's default inventory. Reseed it (idempotent) so the estate survives this scenario,
        # and wait for the pod to be ready first so the exec does not race the closing port.
        kubectl("scale", "deploy/vcsim", "--replicas=1")
        lab.wait(
            "the vcsim pod to be ready",
            lambda: kubectl("get", "deploy", "vcsim", "-o", "jsonpath={.status.readyReplicas}").stdout.strip(),
        )
        kubectl("exec", "deploy/vcsim", "--", "python3", "/seed/seed.py", "seed-vcsim")


# --- AC6 -------------------------------------------------------------------------------------------------------------


def check_second_run(lab: Lab, code: str) -> None:
    """Run a source again: the run writes no item, claim, relationship, person or team."""
    run = lab.run_and_apply(code)
    written = {what: run["counts"][what] for what in WRITES if run["counts"].get(what)}
    check(not written, f"the second run of {code} wrote {written}")
    # The change sets of the run show the claims and the relationships too; `seen` only says when it saw an item.
    sets = lab.api("GET", f"/sync-runs/change-sets?run_id={run['id']}")["change_sets"]
    kinds = sorted({c["kind"] for c in sets} - {"seen"})
    check(not kinds, f"the second run of {code} has change sets of the kinds {kinds}")


def scenario_idempotent(lab: Lab) -> None:
    """A second full run of every source changes nothing."""
    # Settle the estate first: an earlier scenario retired a VM that a later one brought back, and bringing it back
    # is what the missing policy asks for. One run puts every source in step, so this measures a genuine second run.
    for code in ("ad", "vcenter", "kubernetes"):
        lab.run_and_apply(code)
    for code in ("ad", "vcenter", "kubernetes"):
        check_second_run(lab, code)


SCENARIOS: list[tuple[str, Callable[[Lab], None]]] = [
    ("AC1 the lab comes up", scenario_up),
    ("AC2 the people of the directory arrive", scenario_people),
    ("AC3 the virtual estate arrives and one VM leaves", scenario_virtual),
    ("AC4 the workloads of the cluster arrive", scenario_workloads),
    ("AC5 a dead source aborts its run", scenario_dead_source),
    ("AC6 a second run changes nothing", scenario_idempotent),
]


def main() -> int:
    failed = 0
    with Lab() as lab:
        for name, scenario in SCENARIOS:
            try:
                scenario(lab)
            except Exception as exc:  # noqa: BLE001 (a scenario tells what failed)
                failed += 1
                print(f"FAIL {name}: {exc}", flush=True)
            else:
                print(f"PASS {name}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

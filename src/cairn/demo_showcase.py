"""The showcase part of the demo estate, through the API and the worker: `python -m cairn.demo --showcase`.

`demo_showcase.sql` adds the items. This module then does what people and tools do with them, through the same API
calls, SQL functions and jobs as in production, so that every screen has data that Cairn made itself:

- Sync sources and runs (phase 4): a virtualization inventory with a field mapping, an endpoint agent that also sends
  installed packages, a directory (people, teams), a code hosting tool (repositories and code quality projects).
  Runs that are done, one waiting for approval, one stopped by the safety stop, missing items, "which source wins"
  rules and conflicting claims for the explain panel.
- CVE feeds from a small sample mirror shipped with Cairn (`demo_feeds/`): OSV (Maven, npm, PyPI), NVD, Red Hat VEX,
  CISA KEV and EPSS. Log4Shell (CVE-2021-44228) reaches a critical business service.
- SBOMs (CycloneDX, with licences) on the components, RPM packages on the VMs, then the match, the business reach and
  the counts of the day (phase 5). Decisions on some exposures: mitigated, not affected.
- Links from code hosting records to the components (roadmap 8.2).
- Saved searches shared with everyone (phase 6).
- Templates of new items for every organization (phase 6).
- A deleted item, to try the restore.

The API runs in this process with sign-in off (no network, nothing listens): the actor of every change is
`demo-data`. Safe to run again: each step looks first at what exists and adds only what is missing.
"""

import asyncio
import json
import logging
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import psycopg
from fastapi import FastAPI
from starlette.types import Message

from cairn.app import create_app
from cairn.config import Settings
from cairn.jobs import store as jobs_store
from cairn.jobs import worker
from cairn.jobs.registry import REGISTRY, Registry
from cairn.telemetry import Telemetry
from cairn.vuln import feeds
from cairn.vuln.jobs import import_feed

log = logging.getLogger("cairn.demo")

FEEDS = Path(__file__).parent / "demo_feeds"
FEED_CODES = ("osv-maven", "osv-npm", "osv-pypi", "nvd", "redhat-vex", "kev", "epss")
ACTOR = {"X-Actor": "demo-data", "X-Change-Reason": "Showcase of the demo estate"}
# The jobs this loader runs itself. The worker of the deployment may take some of them too: they share the work.
JOB_KINDS = ("recon.run", "vuln.match", "vuln.reach", "vuln.snapshot")
LOG4J = "pkg:maven/org.apache.logging.log4j"
# The BIOS UUIDs of the demo VMs (the virtualization inventory and the agent both read them: a global identifier).
BIOS = {
    name: f"4200d3e0-0000-4000-8000-0000000000{n:02d}"
    for n, name in enumerate(
        (
            "demo-vm-billing-01",
            "demo-vm-billing-02",
            "demo-vm-portal-01",
            "demo-vm-portal-02",
            "demo-vm-crm-01",
            "demo-vm-crm-02",
            "demo-vm-proxy-01",
            "demo-vm-batch-01",
            "demo-vm-sandbox-01",
        ),
        start=1,
    )
}


class ShowcaseError(RuntimeError):
    """A call of the showcase was refused: the message names the call and Cairn's answer."""


type Json = object


class _Api:
    """Calls of the API in this process, without HTTP (an ASGI call per request)."""

    def __init__(self, app: FastAPI) -> None:
        self.app = app

    async def call(self, method: str, path: str, body: Json = None, query: str = "", raw: bytes | None = None) -> Json:
        data = raw if raw is not None else (b"" if body is None else json.dumps(body).encode())
        head = [(b"content-type", b"application/json"), (b"content-length", str(len(data)).encode())]
        head += [(k.lower().encode(), v.encode()) for k, v in ACTOR.items()]
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method,
            "path": path,
            "raw_path": path.encode(),
            "root_path": "",
            "scheme": "http",
            "query_string": query.encode(),
            "headers": head,
            "client": ("127.0.0.1", 1),
            "server": ("demo", 80),
            "app": self.app,
        }
        sent: list[Message] = []

        async def receive() -> Message:
            return {"type": "http.request", "body": data, "more_body": False}

        async def send(message: Message) -> None:
            sent.append(message)

        await self.app(scope, receive, send)
        start = next(m for m in sent if m["type"] == "http.response.start")
        answer = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
        status = int(start["status"])
        reply: Json = json.loads(answer) if answer else None
        if status >= 400:
            raise ShowcaseError(f"{method} {path}?{query} answered {status}: {reply}")
        return reply


def _dict(value: Json) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ShowcaseError(f"expected an object, got {value!r}")
    return cast("dict[str, object]", value)


def _list(value: object) -> list[object]:
    if not isinstance(value, list):
        raise ShowcaseError(f"expected a list, got {value!r}")
    return cast("list[object]", value)


class Showcase:
    """One load of the showcase: the API, a worker for the jobs it queues, and a connection to look things up."""

    def __init__(
        self, api: _Api, conn: psycopg.AsyncConnection, pool_worker: worker.Worker, fetch: jobs_store.Db
    ) -> None:
        self.api = api
        self.conn = conn
        self.worker = pool_worker
        self.db = fetch
        self.done: dict[str, int] = {}

    # --- helpers -------------------------------------------------------------------------------------------------

    async def scalar(self, sql: str, *params: object) -> object:
        cur = await self.conn.execute(sql.encode(), params)
        row = await cur.fetchone()
        await self.conn.commit()
        return None if row is None else row[0]

    async def ci(self, name: str) -> str:
        found = await self.scalar("select id::text from cmdb.ci where name = %s and deleted_at is null", name)
        if not isinstance(found, str):
            raise ShowcaseError(f"the demo item {name} is missing: load demo_data.sql and demo_showcase.sql first")
        return found

    async def org(self, external_id: str) -> str:
        found = await self.scalar(
            "select id::text from party.party where kind = 'organization' and external_id = %s", external_id
        )
        if not isinstance(found, str):
            raise ShowcaseError(f"the demo organization {external_id} is missing")
        return found

    async def work(self, seconds: float = 60) -> None:
        """Run the queued jobs of JOB_KINDS until none is left (or the time is up: another worker holds one)."""
        end = asyncio.get_running_loop().time() + seconds
        while True:
            while await self.worker.run_once():
                pass
            busy = await self.scalar(
                "select count(*) from jobs.job where kind = any(%s) and state in "
                "('queued', 'running') and run_after <= now()",
                list(JOB_KINDS),
            )
            if not busy or asyncio.get_running_loop().time() > end:
                return
            await asyncio.sleep(0.5)

    def count(self, what: str, n: int = 1) -> None:
        self.done[what] = self.done.get(what, 0) + n

    # --- 1. Feeds ------------------------------------------------------------------------------------------------

    async def load_feeds(self) -> None:
        """Turn the sample feeds on and import them from the sample mirror. An import applies only new files."""
        listed = _list(await self.api.call("GET", "/feeds"))
        for code in ("nvd", "redhat-vex"):
            if not any(_dict(f).get("code") == code and _dict(f).get("enabled") for f in listed):
                await self.api.call("PATCH", f"/feeds/{code}", {"enabled": True})
        mirror = feeds.FolderMirror(FEEDS)
        for code in FEED_CODES:
            result = await import_feed(self.db.fetch, mirror, code, None)
            if result.get("state") not in ("done", "busy"):
                raise ShowcaseError(f"the import of the sample feed {code} ended as {result}")
            if result.get("files_applied"):
                self.count("feed files")

    # --- 2. Sources and sync runs --------------------------------------------------------------------------------

    async def source(self, code: str, label: str, org: str, **more: object) -> bool:
        """Add the source when it is missing; True when it is new."""
        listed = _list(await self.api.call("GET", "/sources"))
        if any(_dict(s).get("code") == code for s in listed):
            return False
        body = {"code": code, "label": label, "kind": "push", "organization_id": await self.org(org), **more}
        await self.api.call("POST", "/sources", body)
        self.count("sources")
        return True

    async def send(
        self, code: str, records: list[dict[str, object]], *, full: bool, types: list[str], mode: str = "auto"
    ) -> int:
        """Open a run, send the records, complete it, and let the worker plan (and apply) it. Returns the run id."""
        opened = _dict(
            await self.api.call("POST", f"/sources/{code}/runs", {"full": full, "record_types": types, "mode": mode})
        )
        rid = opened["id"]
        if not isinstance(rid, int):
            raise ShowcaseError("the run has no id")
        await self.api.call("POST", f"/sources/{code}/runs/{rid}/records", {"records": records})
        counts: dict[str, int] = {}
        for r in records:
            counts[str(r["type"])] = counts.get(str(r["type"]), 0) + 1
        await self.api.call("POST", f"/sources/{code}/runs/{rid}/complete", {"counts": counts})
        await self.work()
        self.count("sync runs")
        return rid

    async def state(self, rid: int) -> str:
        return str(await self.scalar("select state from recon.run where id = %s", rid))

    async def approve(self, rid: int) -> None:
        """Approve a run that waits for a person, and let the worker apply it."""
        if await self.state(rid) == "planned":
            await self.api.call("POST", "/sync-runs/approve", query=f"run_id={rid}")
            await self.work()
        if (state := await self.state(rid)) != "done":
            message = await self.scalar("select message from recon.run where id = %s", rid)
            raise ShowcaseError(f"the run {rid} ended as {state}: {message}")

    async def virtualization(self) -> None:
        """A virtualization inventory with a field mapping (the records use the tool's own field names)."""
        code = "demo-virtualization"
        if not await self.source(
            code,
            "Demo virtualization inventory",
            "demo-org-infra",
            priority=60,
            on_missing="mark",
            missing_grace_runs=1,
            stop_missing_pct=40,
        ):
            return
        rows = [
            {"record_type": "vm", "target": "class", "transform": "const", "transform_arg": "virtual_machine"},
            {"record_type": "vm", "target": "name", "from_field": "vm_name", "transform": "lower", "may_create": True},
            {"record_type": "vm", "target": "identifier:smbios_uuid", "from_field": "bios_uuid", "transform": "lower"},
            {"record_type": "vm", "target": "identifier:hostname", "from_field": "dns_name", "transform": "lower"},
            {"record_type": "vm", "target": "lifecycle", "transform": "const", "transform_arg": "active"},
            {"record_type": "vm", "target": "attr:cpu_count", "from_field": "num_cpu"},
            {"record_type": "vm", "target": "attr:memory_mb", "from_field": "memory_mb"},
            {
                "record_type": "vm",
                "target": "attr:power_state",
                "from_field": "power",
                "transform": "map",
                "transform_arg": {"poweredOn": "on", "poweredOff": "off", "suspended": "suspended", "*": "unknown"},
            },
        ]
        await self.api.call("PUT", f"/sources/{code}/mapping", {"rows": rows})

        def vm(name: str, cpu: int, mem: int, power: str = "poweredOn") -> dict[str, object]:
            payload = {
                "vm_name": name.upper(),
                "dns_name": f"{name}.demo.invalid",
                "num_cpu": cpu,
                "memory_mb": mem,
                "power": power,
                "bios_uuid": BIOS[name].upper(),
            }
            return {"type": "vm", "key": f"vm-{name}", "payload": payload}

        inventory = [
            vm("demo-vm-billing-01", 4, 16384),
            vm("demo-vm-billing-02", 4, 16384),
            vm("demo-vm-portal-01", 2, 8192),
            vm("demo-vm-portal-02", 2, 12288),
            vm("demo-vm-crm-01", 4, 16384),
            vm("demo-vm-crm-02", 4, 16384, "poweredOff"),
            vm("demo-vm-proxy-01", 2, 4096),
            vm("demo-vm-batch-01", 2, 4096),
            vm("demo-vm-sandbox-01", 1, 2048),
        ]
        # 1. The first run of a source waits for an administrator: approved here.
        first = await self.send(code, inventory, full=True, types=["vm"])
        await self.approve(first)
        # 2. A later run: one VM is gone (missing, marked), one has more memory.
        later = [r for r in inventory if r["key"] != "vm-demo-vm-sandbox-01"]
        later[2] = vm("demo-vm-portal-01", 2, 16384)
        await self.approve(await self.send(code, later, full=True, types=["vm"]))
        # 3. A run in review mode: planned, it waits on the Sync runs page.
        await self.send(code, later, full=True, types=["vm"], mode="review")

    async def endpoint_agent(self) -> None:
        """An endpoint agent: hosts with Cairn's field names, and the RPM packages installed on them."""
        code = "demo-endpoint-agent"
        if not await self.source(code, "Demo endpoint agent", "demo-org-infra", priority=40, stop_update_pct=60):
            return
        await self.api.call(
            "PUT", f"/sources/{code}/mapping", {"rows": [{"record_type": "host", "target": "identity"}]}
        )

        def host(name: str, cpu: int, mem: int) -> dict[str, object]:
            payload = {
                "class": "virtual_machine",
                "name": name,
                "identifiers": {"smbios_uuid": BIOS[name], "hostname": f"{name}.demo.invalid"},
                "attrs": {"cpu_count": cpu, "memory_mb": mem, "os_family": "linux"},
            }
            return {"type": "host", "key": f"agent-{name}", "payload": payload}

        def rpm(name: str, version: str, distro: str) -> str:
            return f"pkg:rpm/redhat/{name}@{version}?arch=x86_64&epoch=1&distro={distro}"

        def packages(name: str, purls: list[str]) -> dict[str, object]:
            subject = {"identifiers": {"hostname": f"{name}.demo.invalid"}}
            return {"type": "packages", "key": f"pkgs-{name}", "payload": {"subject": subject, "packages": purls}}

        old_ssl = [rpm("openssl-libs", "3.0.1-43.el9_0", "rhel-9.0"), rpm("openssl", "3.0.1-43.el9_0", "rhel-9.0")]
        new_ssl = [rpm("openssl-libs", "3.0.1-47.el9_1", "rhel-9.1"), rpm("openssl", "3.0.1-47.el9_1", "rhel-9.1")]
        records = [
            # The agent counts the CPU threads: 8, where the virtualization inventory says 4 (a conflict to explain).
            host("demo-vm-billing-01", 8, 16384),
            host("demo-vm-billing-02", 8, 16384),
            host("demo-vm-portal-01", 2, 16384),
            host("demo-vm-portal-02", 2, 12288),
            packages("demo-vm-billing-01", old_ssl),
            packages("demo-vm-billing-02", new_ssl),
            packages("demo-vm-portal-01", old_ssl),
            packages("demo-vm-portal-02", new_ssl),
            # No item has this host name: the record waits in the review queue.
            packages("demo-vm-unknown-01", new_ssl),
        ]
        await self.approve(await self.send(code, records, full=False, types=[]))

    async def winner_rules(self) -> None:
        """Which source wins: the virtualization inventory for the size of a VM, the agent for its OS family."""
        listed = _list(await self.api.call("GET", "/recon-rules"))
        if any(_dict(r).get("source") == "demo-virtualization" for r in listed):
            return
        rules = [_dict(r) for r in listed]
        keep = [
            {"class_code": r["class_code"], "attr": r["attr"], "source": r["source"], "priority": r["priority"]}
            for r in rules
        ]
        keep += [
            {
                "class_code": "virtual_machine",
                "attr": "attr:cpu_count",
                "source": "demo-virtualization",
                "priority": 10,
            },
            {
                "class_code": "virtual_machine",
                "attr": "attr:memory_mb",
                "source": "demo-virtualization",
                "priority": 10,
            },
            {
                "class_code": "virtual_machine",
                "attr": "attr:os_family",
                "source": "demo-endpoint-agent",
                "priority": 10,
            },
        ]
        await self.api.call("PUT", "/recon-rules", {"rules": keep})
        self.count("winner rules", 3)

    async def directory(self) -> None:
        """A directory: people, a team and its members (party sync, ADR 0035)."""
        code = "demo-directory"
        if not await self.source(code, "Demo directory", "demo-org-group"):
            return
        people = [
            ("p-1001", "Hana Example", "hana.example", "Demo Commerce", None),
            ("p-1002", "Ivo Sample", "ivo.sample", "Demo Commerce", "p-1001"),
            ("p-1003", "Jade Specimen", "jade.specimen", "Demo Health", None),
            ("p-1004", "Kai Template", "kai.template", "Demo Energy", None),
        ]
        records: list[dict[str, object]] = [
            {
                "type": "person",
                "key": key,
                "payload": {
                    "name": name,
                    "username": user,
                    "email": f"{user}@demo.invalid",
                    "organization": org,
                    **({"manager": boss} if boss else {}),
                },
            }
            for key, name, user, org, boss in people
        ]
        records.append(
            {
                "type": "team",
                "key": "t-shop-ops",
                "payload": {"name": "Demo Shop operations team", "organization": "Demo Commerce"},
            }
        )
        records += [
            {"type": "membership", "key": "m-1", "payload": {"team": "t-shop-ops", "person": "p-1001", "role": "lead"}},
            {
                "type": "membership",
                "key": "m-2",
                "payload": {"team": "t-shop-ops", "person": "p-1002", "role": "member"},
            },
        ]
        await self.approve(await self.send(code, records, full=True, types=["person", "team", "membership"]))

    async def code_hosting(self) -> None:
        """A code hosting tool: repositories and code quality projects, linked by hand to the components."""
        code = "demo-code-hosting"
        if not await self.source(code, "Demo code hosting", "demo-org-apps"):
            return
        repos = [
            ("shop/shop", "https://git.demo.invalid/shop/shop"),
            ("shop/shop-batch", "https://git.demo.invalid/shop/shop-batch"),
            ("finance/billing-core", "https://git.demo.invalid/finance/billing-core"),
            ("portal/portal-web", "https://git.demo.invalid/portal/portal-web"),
            ("health/crm-server", "https://git.demo.invalid/health/crm-server"),
            ("sandbox/old-prototype", "https://git.demo.invalid/sandbox/old-prototype"),
        ]
        records: list[dict[str, object]] = [
            {"type": "repository", "key": key, "payload": {"name": key, "url": url, "default_branch": "main"}}
            for key, url in repos
        ]
        records += [
            {"type": "sonar_project", "key": key, "payload": {"name": key, "quality_gate": gate}}
            for key, gate in (("demo-shop-api", "passed"), ("demo-billing-core", "failed"))
        ]
        await self.approve(await self.send(code, records, full=True, types=["repository", "sonar_project"]))

    async def asset_register(self) -> None:
        """An asset register whose second run lost most of its list: the safety stop holds the run (nothing applied):
        it waits for a person on the Sync runs page."""
        code = "demo-asset-register"
        if not await self.source(
            code,
            "Demo asset register",
            "demo-org-infra",
            on_missing="retire",
            missing_grace_runs=1,
            stop_missing_pct=30,
        ):
            return
        await self.api.call(
            "PUT", f"/sources/{code}/mapping", {"rows": [{"record_type": "asset", "target": "identity"}]}
        )
        servers = [
            ("demo-esx-01", "ESX-01"),
            ("demo-esx-02", "ESX-02"),
            ("demo-esx-03", "ESX-03"),
            ("demo-esx-04", "ESX-04"),
            ("demo-srv-db-01", "DB-01"),
            ("demo-srv-db-02", "DB-02"),
            ("demo-srv-app-01", "APP-01"),
        ]
        records: list[dict[str, object]] = [
            {
                "type": "asset",
                "key": f"DEMO-SN-{sn}",
                "payload": {"class": "server", "name": name, "identifiers": {"serial_number": f"DEMO-SN-{sn}"}},
            }
            for name, sn in servers
        ]
        await self.approve(await self.send(code, records, full=True, types=["asset"]))
        held = await self.send(code, records[:2], full=True, types=["asset"])
        if await self.scalar("select stop_reason from recon.run where id = %s", held) is None:
            raise ShowcaseError(f"the safety stop did not hold the run {held} of the asset register")

    async def record_links(self) -> None:
        """Link the records of the code hosting tool to the components (roadmap 8.2)."""
        links = [
            ("demo-cmp-shop-web", "repository", "shop/shop", "source_code"),
            ("demo-cmp-shop-api", "repository", "shop/shop", "source_code"),
            ("demo-cmp-shop-api", "sonar_project", "demo-shop-api", "quality"),
            ("demo-cmp-shop-batch", "repository", "shop/shop-batch", "source_code"),
            ("demo-cmp-billing-core", "repository", "finance/billing-core", "source_code"),
            ("demo-cmp-billing-core", "sonar_project", "demo-billing-core", "quality"),
            ("demo-cmp-portal-web", "repository", "portal/portal-web", "source_code"),
        ]
        for name, rtype, key, role in links:
            ci = await self.ci(name)
            record = await self.scalar(
                "select r.id from recon.source_record r join recon.source s on s.id = r.source_id"
                " where s.code = 'demo-code-hosting' and r.record_type = %s and r.external_key = %s",
                rtype,
                key,
            )
            if not isinstance(record, int):
                raise ShowcaseError(f"no record {rtype} {key} of the demo code hosting tool")
            linked = await self.scalar(
                "select 1 from recon.record_link where record_id = %s and ci_id = %s", record, ci
            )
            if linked is None:
                await self.api.call("POST", f"/cis/{ci}/record-links", {"record_ids": [record], "role": role})
                self.count("record links")

    # --- 3. SBOMs, matching, decisions ---------------------------------------------------------------------------

    async def sboms(self) -> None:
        """SBOMs on the components and the proxy. Uploading the same file again changes nothing."""

        def lib(name: str, purl: str, version: str, licence: str, *nested: dict[str, object]) -> dict[str, object]:
            item: dict[str, object] = {
                "type": "library",
                "name": name,
                "version": version,
                "purl": f"{purl}@{version}",
                "licenses": [{"license": {"id": licence}}],
            }
            if nested:
                item["components"] = list(nested)
            return item

        def log4j(version: str) -> dict[str, object]:
            api = lib("log4j-api", f"{LOG4J}/log4j-api", version, "Apache-2.0")
            return lib("log4j-core", f"{LOG4J}/log4j-core", version, "Apache-2.0", api)

        spring = lib("spring-core", "pkg:maven/org.springframework/spring-core", "6.1.14", "Apache-2.0")
        jackson = lib(
            "jackson-databind", "pkg:maven/com.fasterxml.jackson.core/jackson-databind", "2.17.2", "Apache-2.0"
        )
        boms = {
            # Log4Shell: reaches the invoicing service (critical) through the billing instances.
            "demo-cmp-billing-core": [log4j("2.14.1"), spring, jackson],
            # Fixed for Log4Shell, not for CVE-2021-45046 (a decision says it is mitigated).
            "demo-cmp-shop-api": [
                log4j("2.15.0"),
                spring,
                jackson,
                lib("postgresql", "pkg:maven/org.postgresql/postgresql", "42.7.4", "BSD-2-Clause"),
            ],
            "demo-cmp-shop-web": [
                lib("lodash", "pkg:npm/lodash", "4.17.15", "MIT"),
                lib("rxjs", "pkg:npm/rxjs", "7.8.1", "Apache-2.0"),
            ],
            "demo-cmp-portal-web": [lib("lodash", "pkg:npm/lodash", "4.17.21", "MIT")],
            "demo-cmp-shop-batch": [
                lib("requests", "pkg:pypi/requests", "2.28.1", "Apache-2.0"),
                lib("psycopg", "pkg:pypi/psycopg", "3.2.3", "LGPL-3.0-only"),
            ],
            "demo-cmp-crm-server": [
                lib("Newtonsoft.Json", "pkg:nuget/Newtonsoft.Json", "13.0.3", "MIT"),
                {"type": "library", "name": "in-house-reporting", "version": "1.2"},
            ],
        }
        for name, components in boms.items():
            doc = {
                "bomFormat": "CycloneDX",
                "specVersion": "1.5",
                "serialNumber": f"urn:uuid:{await self.ci(name)}",
                "metadata": {"component": {"type": "application", "name": name, "version": "1.0", "bom-ref": "app"}},
                "components": components,
            }
            loaded = _dict(
                await self.api.call("POST", f"/cis/{await self.ci(name)}/sbom", raw=json.dumps(doc).encode())
            )
            if loaded.get("changed"):
                self.count("SBOMs")
        # The reverse proxy: a product known by its CPE only (matched by the NVD feed).
        proxy = {
            "bomFormat": "CycloneDX",
            "specVersion": "1.5",
            "metadata": {"component": {"type": "application", "name": "demo-vm-proxy-01", "bom-ref": "host"}},
            "components": [
                {
                    "type": "application",
                    "name": "httpd",
                    "version": "2.4.49",
                    "cpe": "cpe:2.3:a:apache:http_server:2.4.49:*:*:*:*:*:*:*",
                }
            ],
        }
        loaded = _dict(
            await self.api.call(
                "POST", f"/cis/{await self.ci('demo-vm-proxy-01')}/sbom", raw=json.dumps(proxy).encode()
            )
        )
        if loaded.get("changed"):
            self.count("SBOMs")

    async def match(self) -> None:
        """Match, compute the business reach, and write the counts of today (the trend of exposures)."""
        await self.scalar(
            "insert into jobs.job (kind, payload, created_by) values ('vuln.match', '{}', 'demo-data') returning id"
        )
        await self.work(120)
        today = datetime.now(UTC).date().isoformat()
        await self.scalar(
            "insert into jobs.job (kind, payload, created_by) values ('vuln.snapshot', %s, 'demo-data') returning id",
            json.dumps({"day": today}),
        )
        await self.work()

    async def decisions(self) -> None:
        """Decisions by a person on some exposures (VEX): mitigated, and not affected."""
        wanted = [
            (
                "CVE-2021-45046",
                "demo-cmp-shop-api",
                "mitigated",
                None,
                "JNDI lookups are turned off in the configuration (log4j2.formatMsgNoLookups); upgrade planned.",
            ),
            (
                "CVE-2020-8203",
                "demo-cmp-shop-web",
                "not_affected",
                "code_not_reachable",
                "The web front end never calls zipObjectDeep.",
            ),
        ]
        expires = (datetime.now(UTC) + timedelta(days=60)).isoformat()
        for cve, name, status, why, note in wanted:
            ci = await self.ci(name)
            page = _dict(await self.api.call("GET", "/vulnerabilities/decisions", query=f"id={cve}&ci_id={ci}"))
            if _list(page.get("items")):
                continue
            body: dict[str, object] = {"id": cve, "ci_ids": [ci], "status": status, "note": note}
            if why:
                body["justification"] = why
            if status in ("mitigated", "risk_accepted"):
                body["expires_at"] = expires
            await self.api.call("POST", "/vulnerabilities/decisions", body)
            self.count("decisions")

    # --- 4. Saved searches, a deleted item ------------------------------------------------------------------------

    async def saved_searches(self) -> None:
        """Searches shared with everyone (phase 6): they also show the filter engine (fields, links, contacts)."""
        searches: list[tuple[str, str, dict[str, object]]] = [
            (
                "Demo: Linux VMs",
                "Virtual machines with a Linux OS, by memory",
                {
                    "v": 1,
                    "class": "virtual_machine",
                    "where": {"field": "attr:os_family", "op": "eq", "value": "linux"},
                    "columns": ["name", "organization", "attr:cpu_count", "attr:memory_mb", "lifecycle"],
                    "sort": [{"field": "attr:memory_mb", "dir": "desc"}],
                },
            ),
            (
                "Demo: servers out of support",
                "Servers whose hardware model is out of support",
                {
                    "v": 1,
                    "class": "server",
                    "where": {"field": "eol_status", "op": "eq", "value": "ended"},
                    "columns": ["name", "organization", "eol_status", "lifecycle"],
                },
            ),
            (
                "Demo: hosts of the North datacenter",
                "Hosts located in the North datacenter",
                {
                    "v": 1,
                    "class": "host",
                    "where": {
                        "rel": "located_in",
                        "direction": "out",
                        "where": {"field": "name", "op": "eq", "value": "demo-dc-north"},
                    },
                },
            ),
            (
                "Demo: applications without an owner",
                "Applications with no contact of the role owner",
                {"v": 1, "class": "application", "where": {"not": {"contact": "owner"}}},
            ),
            (
                "Demo: everything with 'billing'",
                "A search in names, attributes and identifiers",
                {"v": 1, "text": "billing", "include_obsolete": True},
            ),
            (
                "Demo: retired and disposed items",
                "Items in an obsolete lifecycle state",
                {
                    "v": 1,
                    "where": {"field": "lifecycle", "op": "in", "value": ["retired", "disposed"]},
                    "include_obsolete": True,
                },
            ),
        ]
        listed = _dict(await self.api.call("GET", "/saved-queries", query="limit=500"))
        have = {_dict(q).get("name") for q in _list(listed.get("items"))}
        for name, description, query in searches:
            if name in have:
                continue
            body = {"name": name, "description": description, "query": query, "visibility": "everyone"}
            await self.api.call("POST", "/saved-queries", body)
            self.count("saved searches")

    async def templates(self) -> None:
        """Templates for every organization (phase 6, ADR 0063): "New item" starts from them."""
        templates: list[dict[str, object]] = [
            {
                "name": "demo-linux-vm",
                "description": "A small Linux virtual machine, planned",
                "class": "virtual_machine",
                "values": {
                    "lifecycle": "planned",
                    "criticality": "medium",
                    "attrs": {"os_family": "linux", "cpu_count": 2, "memory_mb": 4096},
                },
            },
            {
                "name": "demo-business-application",
                "description": "An application that the business uses every day",
                "class": "application",
                "values": {"lifecycle": "planned", "criticality": "high"},
            },
        ]
        listed = _dict(await self.api.call("GET", "/templates", query="limit=500"))
        have = {_dict(t).get("name") for t in _list(listed.get("items"))}
        for body in templates:
            if body["name"] in have:
                continue
            await self.api.call("POST", "/templates", body)
            self.count("templates")

    async def deleted_item(self) -> None:
        """A VM that was deleted, to try the list of deleted items and the restore."""
        name = "demo-vm-legacy-01"
        if await self.scalar("select 1 from cmdb.ci where name = %s", name) is not None:
            return
        made = _dict(
            await self.api.call(
                "POST",
                "/cis",
                {
                    "class": "virtual_machine",
                    "name": name,
                    "lifecycle": "retired",
                    "organization_id": await self.org("demo-org-health"),
                    "attrs": {
                        "fqdn": f"{name}.demo.invalid",
                        "os_family": "windows",
                        "cpu_count": 2,
                        "memory_mb": 8192,
                    },
                },
            )
        )
        await self.api.call("DELETE", f"/cis/{made['id']}")
        self.count("deleted items")


class _QuietSignInWarning(logging.Filter):
    """Drops the warning "sign-in is off" of the API in this process: here nothing listens on the network."""

    def filter(self, record: logging.LogRecord) -> bool:
        return getattr(record, "auth_mode", None) != "open"


async def _run(database_url: str, given: Telemetry | None) -> dict[str, int]:
    settings = Settings(database_url=database_url, auth_mode="open")
    telemetry = given or Telemetry.create(settings)
    quiet = _QuietSignInWarning()
    auth_log = logging.getLogger("cairn.auth")
    auth_log.addFilter(quiet)
    for module in worker.HANDLER_MODULES:
        __import__(module)
    registry = Registry()
    for kind in JOB_KINDS:
        handler = REGISTRY.get(kind)
        if handler is not None:
            registry.register(kind)(handler)
    app = create_app(settings, telemetry)
    try:
        async with app.router.lifespan_context(app):
            pool = app.state.pool
            async with await psycopg.AsyncConnection.connect(database_url) as conn:
                show = Showcase(
                    _Api(app),
                    conn,
                    worker.Worker(pool, telemetry, registry, "demo-data"),
                    jobs_store.Db(pool, telemetry),
                )
                await show.load_feeds()
                await show.virtualization()
                await show.endpoint_agent()
                await show.winner_rules()
                await show.directory()
                await show.code_hosting()
                await show.asset_register()
                await show.record_links()
                await show.sboms()
                await show.match()
                await show.decisions()
                await show.saved_searches()
                await show.templates()
                await show.deleted_item()
                return show.done
    finally:
        auth_log.removeFilter(quiet)
        if given is None:
            telemetry.shutdown()


def load(database_url: str, telemetry: Telemetry | None = None) -> Mapping[str, int]:
    """Do the showcase steps that are missing; return what this call added, by kind. The API and the worker run in
    this process with `telemetry` (by default, their own)."""
    log.info("demo showcase: the API runs inside this process, with sign-in off; nothing listens on the network")
    return asyncio.run(_run(database_url, telemetry))

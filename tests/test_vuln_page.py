"""The CVE page ranked by business impact (phase 5 step 5, roadmap 5.3 part 2, ADR 0043, migration 0047).

- A CVE on a host under a critical business service ranks above the same kind of CVE on a host under nothing; a known
  exploited (KEV) entry ranks first. Each row has what gives its rank.
- A unit user: the rank uses only items they read; the CVE page counts the hidden items and names none. An
  administrator and an overseer see the true rank.
- The organization filter limits the list and the counts.
- The CVE page: the record, what each feed says, the exposed items with their owner and fixed version, the business
  services at risk; a CVE can be named by an alias; an unknown one is 404.
- The business reach is computed after each match and again by the nightly job `vuln.reach`; a scoped caller reads a
  row of `vuln.ci_reach` only when it reads both organizations.
- From the review of step 4: a retired or deleted item that comes back is matched again at the next run, not at the
  weekly full run.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn import migrate
from cairn.config import Settings
from test_auth import Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_recon_match import ACTOR, new_ci, new_org, ok, process, refused, scalar, user
from test_tenancy_rls import assert_no_leak, build
from test_vuln_feeds import DATA, rows
from test_vuln_match import advisory, feed_import, periods, publish
from test_vuln_software import bom, comp, log4j_bom, upload

CVE = "CVE-2021-44228"
GHSA = "GHSA-jfh8-c2jp-5v3q"


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("vuln-page-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"vuln_page_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


def import_all(url: str) -> None:
    """The sample feeds: OSV Maven (Log4Shell) and npm (lodash), CISA KEV and EPSS."""
    for code in ("osv-maven", "osv-npm", "kev", "epss"):
        assert asyncio.run(feed_import(url, DATA, code))["state"] == "done", code


async def ranked(api: Api, query: str = "", token: str | None = None) -> dict[str, object]:
    return ok(await api("GET", f"/vulnerabilities{'?' + query if query else ''}", token=token))


def codes(page: dict[str, object]) -> list[str]:
    return [str(as_dict(x)["code"]) for x in page["items"]]  # type: ignore[union-attr]


def row_of(page: dict[str, object], code: str) -> dict[str, object]:
    return next(as_dict(x) for x in page["items"] if as_dict(x)["code"] == code)  # type: ignore[union-attr]


async def rel(api: Api, rel_type: str, source: str, target: str, token: str | None = None) -> None:
    body = {"rel_type": rel_type, "source_id": source, "target_id": target}
    ok(await api("POST", "/relationships", body=body, headers=ACTOR, token=token), 201)


async def service(api: Api, name: str, org: str, criticality: str, token: str | None = None) -> str:
    body = {"class": "business_service", "name": name, "organization_id": org, "lifecycle": "active",
            "criticality": criticality}  # fmt: skip
    return str(ok(await api("POST", "/cis", body=body, headers=ACTOR, token=token), 201)["id"])


# --- AC1 and AC2: a critical service ranks a CVE higher; KEV first; each row says why --------------------------------


def test_ac1_ac2_a_cve_under_a_critical_service_ranks_higher_and_kev_ranks_first(database: str, tmp_path: Path) -> None:
    import_all(database)
    # Two vulnerabilities of the same kind (same CVSS, no EPSS, not known exploited) on two npm packages.
    root = publish(tmp_path / "mirror", "osv-npm", [
        advisory("GHSA-test-0000-0101", "npm", "pad-a", [{"introduced": "0"}, {"fixed": "2.0.0"}], "CVE-2099-0101",
                 kind="SEMVER"),
        advisory("GHSA-test-0000-0102", "npm", "pad-b", [{"introduced": "0"}, {"fixed": "2.0.0"}], "CVE-2099-0102",
                 kind="SEMVER"),
    ])  # fmt: skip
    assert asyncio.run(feed_import(database, root, "osv-npm"))["state"] == "done"

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        host_a = await new_ci(api, "server", "host-under-service", org)
        host_b = await new_ci(api, "server", "host-alone", org)
        inst = await new_ci(api, "application_instance", "shop-prod", org)
        svc = await service(api, "online-shop", org, "critical")
        await rel(api, "runs_on", inst, host_a)
        await rel(api, "depends_on", svc, inst)
        # pad-b and Log4Shell on the host under nothing; pad-a on the host under the critical service.
        await upload(api, host_a, bom([comp("pad-a", "pkg:npm/pad-a@1.0.0")]))
        log4j = comp("log4j-core", "pkg:maven/org.apache.logging.log4j/log4j-core@2.14.1")
        await upload(api, host_b, bom([comp("pad-b", "pkg:npm/pad-b@1.0.0"), log4j]))
        await process(database)  # the match, then the reach of the new exposed items in the same job
        assert scalar(database, "select count(distinct ci_id) from vuln.ci_reach") == 2

        page = await ranked(api)
        order = codes(page)
        # Known exploited first (Log4Shell and its incomplete fix), though their host reaches nothing; then by EPSS.
        assert order[:2] == [CVE, "CVE-2021-45046"]
        assert order.index("CVE-2099-0101") < order.index("CVE-2099-0102")
        assert page["total"] == len(order) and page["items_exposed"] == 2
        assert page["reach_computed_at"] is not None
        assert {as_dict(f)["code"] for f in page["feeds"]} >= {"osv-maven", "kev", "epss"}  # type: ignore[union-attr]
        # Each row has what gives its rank.
        kev = row_of(page, CVE)
        assert kev["kev_added"] == "2021-12-10" and kev["items"] == 1 and kev["reach_criticality"] is None
        assert kev["epss_score"] is not None and kev["severity"] == "critical"
        high = row_of(page, "CVE-2099-0101")
        assert high["kev_added"] is None and high["reach_criticality"] == "critical"
        assert high["service_criticality"] == "critical" and high["items"] == 1
        low = row_of(page, "CVE-2099-0102")
        assert low["reach_criticality"] is None and low["service_criticality"] is None
        assert (high["cvss_score"], high["epss_score"]) == (low["cvss_score"], low["epss_score"])

        # Filters: KEV only, a reach of at least `high`, a class, a text, a status; the counts follow.
        assert codes(await ranked(api, "kev=true")) == [CVE, "CVE-2021-45046"]
        assert codes(await ranked(api, "criticality=high")) == ["CVE-2099-0101"]
        assert set(codes(await ranked(api, "class=host"))) == set(order)
        assert codes(await ranked(api, "class=application")) == []
        assert codes(await ranked(api, "q=jfh8")) == [CVE]  # an alias
        assert codes(await ranked(api, "q=cve-2099-0102")) == ["CVE-2099-0102"]
        assert codes(await ranked(api, "status=to_check")) == []
        assert (await ranked(api, "severity=low"))["items_exposed"] == 0
        paged = await ranked(api, "limit=1&offset=1")
        assert codes(paged) == [order[1]] and paged["total"] == len(order)

        # A criticality set later counts after the nightly job: the host alone becomes critical itself.
        ok(await api("PATCH", f"/cis/{host_b}", body={"criticality": "critical"}, headers=ACTOR))
        before = scalar(database, "select max(computed_at) from vuln.ci_reach where ci_id = %s", host_b)
        with psycopg.connect(database) as conn:
            conn.execute(b"insert into jobs.job (kind, payload, created_by) values ('vuln.reach', '{}', 'test')")
        await process(database)
        after = scalar(database, "select max(computed_at) from vuln.ci_reach where ci_id = %s", host_b)
        assert after > before  # type: ignore[operator]
        assert scalar(database, "select crit_rank from vuln.ci_reach where ci_id = %s", host_b) == 4
        assert row_of(await ranked(api), "CVE-2099-0102")["reach_criticality"] == "critical"
        # The item itself always counts, even before the worker computes its reach.
        with psycopg.connect(database) as conn:
            conn.execute(b"delete from vuln.ci_reach")
        assert row_of(await ranked(api), "CVE-2099-0102")["reach_criticality"] == "critical"
        assert row_of(await ranked(api), "CVE-2099-0101")["reach_criticality"] is None

    run(open_mode(database), scenario)


# --- The CVE page: record, feeds, exposed items with owner and fix, services at risk ---------------------------------


def test_the_cve_page_shows_the_record_the_feeds_the_items_their_owner_and_the_services(database: str) -> None:
    import_all(database)

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        app = await new_ci(api, "application", "shop-app", org)
        svc = await service(api, "online-shop", org, "high")
        await rel(api, "depends_on", svc, app)
        owner = str(ok(await api("POST", "/people", body={"name": "Olivia Owner", "organization_id": org},
                                 headers=ACTOR), 201)["id"])  # fmt: skip
        ok(await api("POST", f"/cis/{app}/contacts", body={"party_id": owner, "role": "owner"}, headers=ACTOR), 201)
        await upload(api, app, log4j_bom("2.14.1"))
        await process(database)

        for name in (CVE, GHSA):  # by its code, and by an alias
            detail = ok(await api("GET", f"/vulnerabilities/detail?id={name}"))
            assert detail["code"] == CVE and detail["kev_added"] == "2021-12-10"
        assert detail["summary"] and detail["cvss_score"] == 10.0 and GHSA in detail["aliases"]  # type: ignore[operator]
        assert detail["epss_score"] is not None and detail["epss_as_of"] is not None
        assert all(isinstance(as_dict(x)["url"], str) for x in detail["links"])  # type: ignore[union-attr]
        statement = next(as_dict(s) for s in detail["statements"] if as_dict(s)["name"] == "log4j-core")  # type: ignore[union-attr]
        assert statement["feed"] == "osv-maven" and statement["status"] == "affected"
        assert statement["data_date"] is not None
        assert {"introduced": "2.13.0", "fixed": "2.15.0", "last_affected": None} in statement["ranges"]  # type: ignore[operator]
        assert detail["exposed_items"] == 1 and detail["to_check"] == 0 and detail["hidden"] == 0
        assert [as_dict(o)["name"] for o in detail["organizations"]] == ["Retail"]  # type: ignore[union-attr]
        assert detail["reach_criticality"] == "high" and detail["services_total"] == 1
        svc_row = as_dict(detail["services"][0])  # type: ignore[index]
        assert (svc_row["name"], svc_row["criticality"], svc_row["depth"]) == ("online-shop", "high", 1)

        exposed = ok(await api("GET", f"/vulnerabilities/exposed?id={CVE}"))
        assert exposed["code"] == CVE and exposed["total"] == 1
        item = as_dict(exposed["items"][0])  # type: ignore[index]
        assert as_dict(item["ci"])["name"] == "shop-app" and as_dict(item["ci"])["organization_name"] == "Retail"
        assert as_dict(item["contact"]) == {"name": "Olivia Owner", "kind": "person", "role": "owner",
                                            "role_label": "Owner"}  # fmt: skip
        reason = as_dict(item["reasons"][0])  # type: ignore[index]
        assert (reason["version"], reason["fixed_version"]) == ("2.14.1", "2.15.0")
        assert item["reach_criticality"] == "high" and item["service_criticality"] == "high"
        assert (await api("GET", "/vulnerabilities/exposed?id=CVE-2021-44228&class=server")).body["total"] == 0  # type: ignore[index]

        # A vulnerability no item has: the record, with nothing exposed. An unknown one: 404.
        none = ok(await api("GET", "/vulnerabilities/detail?id=CVE-2020-8203"))
        assert none["exposed_items"] == 0 and none["services"] == [] and none["reach_criticality"] is None
        unknown = await api("GET", "/vulnerabilities/detail?id=CVE-1999-0001")
        refused(unknown, 404, "vulnerability not found")
        feeds = {as_dict(f)["code"]: as_dict(f) for f in unknown.body["feeds"]}  # type: ignore[index, union-attr]
        for code in ("osv-maven", "osv-npm", "kev", "epss"):  # imported: the time of the last successful import
            assert isinstance(feeds[code]["last_success_at"], str), code
        assert all(set(f) == {"code", "label", "last_success_at"} for f in feeds.values())
        refused(await api("GET", "/vulnerabilities/exposed?id=CVE-1999-0001"), 404)
        refused(await api("GET", "/vulnerabilities/detail?id=not%20an%20id"), 422)
        refused(await api("GET", "/vulnerabilities/detail"), 422)

    run(open_mode(database), scenario)


def test_an_unknown_cve_with_no_import_says_that_each_feed_was_never_imported(database: str) -> None:
    async def scenario(api: Api) -> None:
        unknown = await api("GET", "/vulnerabilities/detail?id=CVE-1999-0001")
        refused(unknown, 404, "vulnerability not found")
        feeds = [as_dict(f) for f in unknown.body["feeds"]]  # type: ignore[index, union-attr]
        assert feeds and all(f["last_success_at"] is None for f in feeds)

    run(open_mode(database), scenario)


# --- AC3 and AC4: a unit sees a masked rank and hidden counts; the true rank for an overseer; the org filter ---------


def test_ac3_ac4_a_unit_ranks_with_what_it_reads_an_overseer_sees_the_truth_and_the_filter_limits(
    database: str, key: TestKey
) -> None:
    e = build(database)
    import_all(database)
    root = user(key, "root", "admin")
    alma = user(key, "alma", "product-owner")
    olga = user(key, "olga", "risk-manager")

    async def scenario(api: Api) -> None:
        # The shared server runs an instance of each unit. Unit B has a critical service on its instance; unit A's
        # application is of medium criticality.
        zeta_svc = await service(api, "zeta-critical-service", e.health, "critical", root)
        await rel(api, "depends_on", zeta_svc, e.zeta_inst, root)
        ok(await api("PATCH", f"/cis/{e.alpha_app}", body={"criticality": "medium"}, headers=ACTOR, token=root))
        for ci in (e.it_esx, e.alpha_app, e.zeta_app):
            await upload(api, ci, log4j_bom("2.14.1"), root)
        await process(database)

        # The administrator and the overseer: the true rank, every exposed item.
        for token in (root, olga):
            page = await ranked(api, token=token)
            top = row_of(page, CVE)
            assert top["reach_criticality"] == "critical" and top["service_criticality"] == "critical"
            assert top["items"] == 3 and page["items_exposed"] == 3
        # Unit A: only the items it reads count (its own and the shared server), the rank is masked.
        mine = await ranked(api, token=alma)
        top = row_of(mine, CVE)
        assert top["items"] == 2 and top["reach_criticality"] == "medium" and top["service_criticality"] is None
        detail = ok(await api("GET", f"/vulnerabilities/detail?id={CVE}", token=alma))
        assert detail["exposed_items"] == 2 and detail["reach_criticality"] == "medium"
        assert detail["hidden"] >= 2 and detail["services"] == []  # type: ignore[operator]
        assert {as_dict(o)["name"] for o in detail["organizations"]} == {"Alpha Retail", "IT Shared"}  # type: ignore[union-attr]
        truth = ok(await api("GET", f"/vulnerabilities/detail?id={CVE}", token=olga))
        assert truth["reach_criticality"] == "critical" and truth["hidden"] == 0
        assert [as_dict(s)["name"] for s in truth["services"]] == ["zeta-critical-service"]  # type: ignore[union-attr]
        exposed = ok(await api("GET", f"/vulnerabilities/exposed?id={CVE}", token=alma))
        assert {as_dict(as_dict(i)["ci"])["name"] for i in exposed["items"]} == {"it-esx", "alpha-app"}  # type: ignore[union-attr]

        # The organization filter limits the list and the counts.
        only_a = await ranked(api, f"organization={e.retail}", olga)
        assert row_of(only_a, CVE)["items"] == 1 and only_a["items_exposed"] == 1
        group = await ranked(api, f"organization={e.group}", root)  # the group and the organizations under it
        assert row_of(group, CVE)["items"] == 3
        assert (await ranked(api, f"organization={e.group}&include_sub_organizations=false", root))["total"] == 0
        # The overseer does not read the group itself: a filter on it gives nothing, as an unknown organization.
        assert (await ranked(api, f"organization={e.group}", olga))["total"] == 0
        filtered = ok(await api("GET", f"/vulnerabilities/detail?id={CVE}&organization={e.health}", token=olga))
        assert filtered["exposed_items"] == 1
        only_b = ok(await api("GET", f"/vulnerabilities/exposed?id={CVE}&organization={e.health}", token=olga))
        assert [as_dict(as_dict(i)["ci"])["name"] for i in only_b["items"]] == ["zeta-app"]  # type: ignore[union-attr]

        # Unit A asks for unit B: nothing, and no name, id or count of unit B anywhere.
        assert (await ranked(api, f"organization={e.health}", alma))["total"] == 0
        for path in ("/vulnerabilities", f"/vulnerabilities?organization={e.health}",
                     f"/vulnerabilities?organization={e.group}", "/vulnerabilities?criticality=critical",
                     "/vulnerabilities?q=zeta", f"/vulnerabilities/detail?id={CVE}",
                     f"/vulnerabilities/detail?id={CVE}&organization={e.health}", f"/vulnerabilities/exposed?id={CVE}",
                     f"/vulnerabilities/exposed?id={GHSA}&organization={e.group}&limit=500"):  # fmt: skip
            assert_no_leak(e, f"GET {path}", await api("GET", path, token=alma))
        assert CVE not in codes(await ranked(api, "criticality=critical", alma))

    run(oidc(database), scenario, FakeIssuer([key]))
    # The policy of ci_reach, not only the API: a row needs both organizations in the read scope.
    with psycopg.connect(database) as conn:
        conn.execute(b"select set_config('cairn.read_orgs', %s, true)", ("{" + e.retail + "," + e.it + "}",))
        conn.execute(b"set local role cairn_scoped")
        seen = {str(r[0]) for r in conn.execute(b"select impacted_org_id from vuln.ci_reach").fetchall()}
        assert seen and seen <= {e.retail, e.it}
    with psycopg.connect(database) as conn:
        assert scalar(database, "select count(*) from vuln.ci_reach where impacted_org_id = %s", e.health) != 0
        conn.execute(b"set local role cairn_scoped")
        assert conn.execute(b"select count(*) from vuln.ci_reach").fetchone() == (0,)  # no scope, no rows
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(b"select count(*) from vuln.match_mark")


# --- From the review of step 4: an item that comes back is matched again at the next run -----------------------------


def test_a_retired_or_deleted_item_that_comes_back_is_matched_again_at_the_next_run(database: str) -> None:
    import_all(database)

    def sweep() -> dict[str, object]:
        return as_dict(scalar(database, "select vuln.run_match(false)"))

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        app = await new_ci(api, "application", "old-shop", org)
        await upload(api, app, log4j_bom("2.14.1"))
        await process(database)
        assert periods(database, app) == [(True, None)]

        # Retired, then active again: the next run opens a new period (before: only the weekly full run did).
        ok(await api("PATCH", f"/cis/{app}", body={"lifecycle": "retired"}, headers=ACTOR))
        sweep()
        assert periods(database, app) == [(False, "item_gone")]
        ok(await api("PATCH", f"/cis/{app}", body={"lifecycle": "active"}, headers=ACTOR))
        assert sweep()["opened"] >= 1
        assert periods(database, app) == [(False, "item_gone"), (True, None)]
        assert CVE in codes(await ranked(api))

        # Deleted, then restored: the same.
        reply = await api("DELETE", f"/cis/{app}", headers=ACTOR)
        assert reply.status in (200, 204), reply.body
        sweep()
        assert periods(database, app)[-1] == (False, "item_gone")
        assert CVE not in codes(await ranked(api))
        ok(await api("POST", f"/cis/{app}/restore", headers=ACTOR))
        sweep()
        assert periods(database, app)[-1] == (True, None) and len(periods(database, app)) == 3

        # The run notes when it looked: an item whose row did not change since (with the margin) is not taken again.
        with psycopg.connect(database) as conn:
            conn.execute(b"update vuln.match_mark set items_seen_at = now() + interval '1 hour'")
        assert sweep()["items"] == 0
        seen = scalar(database, "select items_seen_at from vuln.match_mark")
        assert seen is not None
        # The full run (the weekly check) finds nothing to change.
        full = as_dict(scalar(database, "select vuln.run_match(true)"))
        assert (full["versions_changed"], full["opened"], full["closed"], full["updated"]) == (0, 0, 0, 0)

    run(open_mode(database), scenario)


def test_reach_rows_follow_the_open_exposures_and_the_nightly_job_is_scheduled(database: str) -> None:
    import_all(database)

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        app = await new_ci(api, "application", "shop", org)
        await upload(api, app, log4j_bom("2.14.1"))
        await process(database)
        found = rows(database, "select org_id::text, impacted_org_id::text, crit_rank, service_rank, services, items "
                               "from vuln.ci_reach where ci_id = %s", app)  # fmt: skip
        assert found == [(org, org, 0, 0, 0, 1)]
        result = as_dict(scalar(database, "select result from jobs.job where kind = 'vuln.match' "
                                          "order by id desc limit 1"))  # fmt: skip
        assert result["reach_items"] == 1
        # The fix closes the exposure: the reach row goes at the next computation.
        await upload(api, app, log4j_bom("2.17.1"))
        await process(database)
        assert scalar(database, "select count(*) from vuln.ci_reach where ci_id = %s", app) == 0
        assert codes(await ranked(api)) == []
        assert (await ranked(api))["reach_computed_at"] is None
        # Nothing to compute: the job ends at once.
        assert scalar(database, "select vuln.refresh_reach('-infinity', 10)") == 0
        assert ("vuln_reach",) in rows(database, "select name from jobs.job_schedule where kind = 'vuln.reach'")
        # The job takes no payload.
        with psycopg.connect(database) as conn:
            conn.execute(b"insert into jobs.job (kind, payload, created_by) values ('vuln.reach', '{\"x\": 1}', 't')")
        await process(database)
        assert scalar(database, "select error from jobs.job where kind = 'vuln.reach'") is not None

    run(open_mode(database), scenario)

"""Matching and exposures (phase 5 step 4, roadmap 5.3 part 1, ADR 0042, migration 0046).

- An application with log4j-core 2.14.1 gets an exposure to CVE-2021-44228; with 2.17.1 it gets none.
- A new SBOM with the fixed version closes the exposure with the reason `fixed`; going back opens a new period.
- A new advisory for a package already in the estate opens exposures at the next import, with no upload.
- A version with no key, a package with no version or a range that cannot be read gives "to check", never "safe".
- A retired item has no open exposure.
- An image SBOM by digest: the application instance that uses the image shows the exposure with
  `include=dependencies`.
- Unit A sees no exposure of unit B. An overseer sees both.
- Matching is queued by the changes (one job waits at most), the full run finds nothing to change, and the daily
  snapshot counts the exposures.
- A scoped caller writes only the software lists of its own organizations (no write through a list it only reads).
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import json
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg
from psycopg_pool import AsyncConnectionPool

from cairn import migrate
from cairn.config import Settings
from cairn.jobs import store as jobs_store
from cairn.telemetry import Telemetry
from cairn.vuln import feeds, mirror
from cairn.vuln.jobs import import_feed
from test_auth import Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_recon_match import ACTOR, new_ci, new_org, ok, process, refused, scalar, user
from test_tenancy_rls import assert_no_leak, build
from test_vuln_feeds import DATA, rows
from test_vuln_software import DIGEST, LOG4J, bom, comp, log4j_bom, upload

CVE = "CVE-2021-44228"


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("vuln-match-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"vuln_match_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


async def feed_import(url: str, root: Path, code: str) -> dict[str, object]:
    """Import feed `code` from the folder `root`, as the job does."""
    telemetry = Telemetry.create(Settings(database_url=url))
    try:
        async with AsyncConnectionPool(url, min_size=1, max_size=2, open=False) as pool:
            return await import_feed(jobs_store.Db(pool, telemetry).fetch, feeds.FolderMirror(root), code, None)
    finally:
        telemetry.shutdown()


def import_maven(url: str) -> None:
    assert asyncio.run(feed_import(url, DATA, "osv-maven"))["state"] == "done"


def publish(root: Path, feed: str, docs: list[dict[str, object]]) -> Path:
    """A mirror folder of feed `feed` with these OSV documents (and its manifest)."""
    folder = root / feed
    folder.mkdir(parents=True, exist_ok=True)
    for doc in docs:
        (folder / f"{doc['id']}.json").write_text(json.dumps(doc))
    mirror.index(folder, "2026-12-11T06:00:00Z")
    return root


def advisory(code: str, ecosystem: str, name: str, events: list[dict[str, str]], cve: str | None = None,
             kind: str = "ECOSYSTEM") -> dict[str, object]:  # fmt: skip
    return {
        "id": code,
        "modified": "2026-12-11T00:00:00Z",
        "aliases": [cve] if cve else [],
        "summary": f"test advisory {code}",
        "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"}],
        "affected": [{"package": {"ecosystem": ecosystem, "name": name}, "ranges": [{"type": kind, "events": events}]}],
    }


async def vulns(api: Api, ci: str, query: str = "", token: str | None = None) -> dict[str, object]:
    return ok(await api("GET", f"/cis/{ci}/vulnerabilities{'?' + query if query else ''}", token=token))


def codes(found: dict[str, object]) -> set[str]:
    return {str(as_dict(as_dict(e)["vulnerability"])["code"]) for e in found["items"]}  # type: ignore[union-attr]


def by_code(found: dict[str, object]) -> dict[str, dict[str, object]]:
    return {str(as_dict(as_dict(e)["vulnerability"])["code"]): as_dict(e) for e in found["items"]}  # type: ignore[union-attr]


def periods(url: str, ci: str, code: str = CVE) -> list[tuple[object, ...]]:
    return rows(url, """
        select e.closed_at is null, e.close_reason
        from vuln.exposure e join vuln.vulnerability v on v.id = e.vuln_id
        where e.ci_id = %s and v.code = %s order by e.id""", ci, code)  # fmt: skip


# --- AC1 and AC2: log4j 2.14.1 is exposed, 2.17.1 is not; a fix closes, going back opens a new period --------------


def test_ac1_ac2_log4j_2_14_1_is_exposed_and_the_fixed_version_closes_the_period(database: str) -> None:
    import_maven(database)

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        old = await new_ci(api, "application", "old-app", org)
        new = await new_ci(api, "application", "new-app", org)
        await upload(api, old, log4j_bom("2.14.1"))
        await upload(api, new, log4j_bom("2.17.1"))
        assert await process(database) >= 1
        found = await vulns(api, old)
        assert CVE in codes(found) and found["open"] >= 1 and found["to_check"] == 0
        exposure = by_code(found)[CVE]
        assert exposure["to_check"] is False and exposure["exact"] is True and exposure["closed_at"] is None
        vuln = as_dict(exposure["vulnerability"])
        assert vuln["cvss_score"] == 10.0 and vuln["severity"] == "critical"
        reason = as_dict(exposure["reasons"][0])  # type: ignore[index]
        assert reason["purl"] == LOG4J and reason["version"] == "2.14.1" and reason["result"] == "affected"
        assert reason["fixed_version"] == "2.15.0" and reason["feed"] == "osv-maven"
        assert reason["source"] == "sbom-upload"
        assert as_dict(exposure["ci"])["name"] == "old-app" and exposure["depth"] == 0
        assert {as_dict(f)["code"] for f in found["feeds"]} >= {"osv-maven"}  # type: ignore[union-attr]
        assert CVE not in codes(await vulns(api, new))

        # The fixed version closes the period with the reason `fixed`.
        await upload(api, old, log4j_bom("2.17.1"))
        await process(database)
        assert CVE not in codes(await vulns(api, old))
        closed = by_code(await vulns(api, old, "state=closed"))[CVE]
        assert closed["close_reason"] == "fixed" and closed["reasons"] == []
        # Going back opens a new period; the old one stays in the history.
        await upload(api, old, log4j_bom("2.14.1"))
        await process(database)
        assert periods(database, old) == [(False, "fixed"), (True, None)]
        assert len((await vulns(api, old, "state=all"))["items"]) >= 2  # type: ignore[arg-type]
        # The SBOM goes away: the software is removed.
        await upload(api, old, bom([comp("left-pad", "pkg:npm/left-pad@1.3.0")]))
        await process(database)
        assert periods(database, old) == [(False, "fixed"), (False, "removed")]
        # The full run (the weekly check) finds nothing to change.
        full = as_dict(scalar(database, "select vuln.run_match(true)"))
        assert (full["versions_changed"], full["opened"], full["closed"], full["updated"]) == (0, 0, 0, 0)

    run(open_mode(database), scenario)


# --- AC3: a new advisory for a package in the estate opens exposures at the next import -----------------------------


def test_ac3_a_new_advisory_opens_exposures_at_the_next_import_with_no_upload(database: str, tmp_path: Path) -> None:
    root = publish(tmp_path / "mirror", "osv-maven", [])

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        app = await new_ci(api, "application", "shop", org)
        await upload(api, app, log4j_bom("2.14.1"))
        await process(database)
        assert (await vulns(api, app))["items"] == []
        api_name = "org.apache.logging.log4j:log4j-api"
        events = [{"introduced": "2.0"}, {"fixed": "2.15.0"}]
        publish(root, "osv-maven", [advisory("GHSA-test-0000-0001", "Maven", api_name, events, "CVE-2099-0001")])
        assert (await feed_import(database, root, "osv-maven"))["state"] == "done"
        # The import queued the matcher; nobody uploaded anything.
        assert scalar(database, "select count(*) from jobs.job where kind = 'vuln.match' and state = 'queued'") == 1
        await process(database)
        found = await vulns(api, app)
        assert codes(found) == {"CVE-2099-0001"}
        assert as_dict(by_code(found)["CVE-2099-0001"]["reasons"][0])["purl"] == (  # type: ignore[index]
            "pkg:maven/org.apache.logging.log4j/log4j-api"
        )
        # The advisory changes its range: the version is no longer in it, the period closes with the reason `feed`.
        publish(root, "osv-maven", [advisory("GHSA-test-0000-0001", "Maven", "org.apache.logging.log4j:log4j-api",
                                             [{"introduced": "2.0"}, {"fixed": "2.10.0"}], "CVE-2099-0001")
                                    | {"modified": "2026-12-12T00:00:00Z"}])  # fmt: skip
        assert (await feed_import(database, root, "osv-maven"))["state"] == "done"
        await process(database)
        assert periods(database, app, "CVE-2099-0001") == [(False, "feed")]

    run(open_mode(database), scenario)


# --- AC4: a version with no key gives "to check", never "safe" ------------------------------------------------------


def test_ac4_what_cannot_be_compared_is_to_check_never_safe(database: str, tmp_path: Path) -> None:
    root = publish(tmp_path / "mirror", "osv-npm", [
        advisory("GHSA-test-0000-0002", "npm", "left-pad", [{"introduced": "0"}, {"fixed": "not a version!"}],
                 "CVE-2099-0002", kind="SEMVER"),
    ])  # fmt: skip
    import_maven(database)
    assert asyncio.run(feed_import(database, root, "osv-npm"))["state"] == "done"

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        odd = await new_ci(api, "application", "odd-version", org)
        bare = await new_ci(api, "application", "no-version", org)
        pad = await new_ci(api, "application", "pad-app", org)
        # A Maven version with a space has no key; a component with no version at all; a range that cannot be read.
        await upload(api, odd, bom([comp("log4j-core", f"{LOG4J}@2.14.1%20patched")]))
        await upload(api, bare, bom([comp("log4j-core", LOG4J)]))
        await upload(api, pad, bom([comp("left-pad", "pkg:npm/left-pad@1.3.0")]))
        await process(database)
        for ci in (odd, bare):
            found = await vulns(api, ci)
            exposure = by_code(found)[CVE]
            assert exposure["to_check"] is True and found["to_check"] == found["open"] >= 1
            assert as_dict(exposure["reasons"][0])["result"] == "to_check"  # type: ignore[index]
        assert by_code(await vulns(api, pad))["CVE-2099-0002"]["to_check"] is True
        assert rows(database, "select result from vuln.version_match m join vuln.package_version v "
                              "on v.id = m.package_version_id "
                              "where v.version = '1.3.0'") == [("to_check",)]  # fmt: skip

    run(open_mode(database), scenario)


# --- AC5: a retired item has no open exposure -----------------------------------------------------------------------


def test_ac5_a_retired_item_has_no_open_exposure(database: str) -> None:
    import_maven(database)

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        app = await new_ci(api, "application", "old-shop", org)
        await upload(api, app, log4j_bom("2.14.1"))
        await process(database)
        assert periods(database, app) == [(True, None)]
        ok(await api("PATCH", f"/cis/{app}", body={"lifecycle": "retired"}, headers=ACTOR))
        # The hourly sweep (an empty match) closes it.
        with psycopg.connect(database) as conn:
            conn.execute(b"insert into jobs.job (kind, payload, created_by) values ('vuln.match', '{}', 'test')")
        await process(database)
        assert periods(database, app) == [(False, "item_gone")]
        assert (await vulns(api, app))["items"] == []
        # An SBOM of a retired item opens nothing.
        await upload(api, app, log4j_bom("2.14.0"))
        await process(database)
        assert periods(database, app) == [(False, "item_gone")]

    run(open_mode(database), scenario)


# --- AC6: an image SBOM by digest reaches the instance that uses the image ------------------------------------------


def test_ac6_an_image_sbom_shows_on_the_instance_that_uses_the_image_with_its_dependencies(database: str) -> None:
    import_maven(database)

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Platform")
        ok(await api("POST", "/sources", body={"code": "ci-pipe", "label": "Pipelines", "kind": "push",
                                               "organization_id": org},
                     headers=ACTOR), 201)  # fmt: skip
        image = await new_ci(api, "container_image", "shop-image", org, image_digest=DIGEST)
        inst = await new_ci(api, "application_instance", "shop-prod", org)
        ok(await api("POST", "/relationships", body={"rel_type": "uses_image", "source_id": inst, "target_id": image},
                     headers=ACTOR), 201)  # fmt: skip
        rid = int(str(ok(await api("POST", "/sources/ci-pipe/runs", body={}, headers=ACTOR), 201)["id"]))
        records = [{"type": "sbom", "key": "img", "payload": {"subject": {"image_digest": DIGEST},
                                                             "bom": log4j_bom("2.14.1")}}]  # fmt: skip
        ok(await api("POST", f"/sources/ci-pipe/runs/{rid}/records", body={"records": records}, headers=ACTOR))
        ok(await api("POST", f"/sources/ci-pipe/runs/{rid}/complete", body={"counts": {"sbom": 1}}, headers=ACTOR))
        await process(database)
        await process(database)
        state = scalar(database, "select state from recon.run where id = %s", rid)
        if state == "planned":
            ok(await api("POST", f"/sync-runs/approve?run_id={rid}", headers=ACTOR))
            await process(database)
        await process(database)
        assert CVE in codes(await vulns(api, image))
        assert (await vulns(api, inst))["items"] == []
        found = await vulns(api, inst, "include=dependencies")
        exposure = by_code(found)[CVE]
        assert as_dict(exposure["ci"])["name"] == "shop-image" and exposure["depth"] == 1
        assert found["dependencies"] is True and found["hidden_dependencies"] == 0

    run(open_mode(database), scenario)


# --- AC7: unit A sees no exposure of unit B; an overseer sees both --------------------------------------------------


def test_ac7_unit_a_sees_no_exposure_of_unit_b_and_an_overseer_sees_both(database: str, key: TestKey) -> None:
    e = build(database)
    import_maven(database)
    alma = user(key, "alma", "product-owner")
    zelda = user(key, "zelda", "product-owner")
    olga = user(key, "olga", "risk-manager")

    async def scenario(api: Api) -> None:
        await upload(api, e.alpha_app, log4j_bom("2.14.1"), alma)
        await upload(api, e.zeta_app, log4j_bom("2.14.1"), zelda)
        await process(database)
        assert CVE in codes(await vulns(api, e.alpha_app, token=alma))
        assert CVE in codes(await vulns(api, e.zeta_app, token=zelda))
        # Unit A: the item of unit B is unknown, and its exposure is not in what A depends on.
        refused(await api("GET", f"/cis/{e.zeta_app}/vulnerabilities", token=alma), 404)
        deps = await vulns(api, e.alpha_app2, "include=dependencies&state=all", alma)
        assert deps["items"] == [] and deps["hidden_dependencies"] >= 1
        for path in (f"/cis/{e.alpha_app}/vulnerabilities?state=all",
                     f"/cis/{e.alpha_app2}/vulnerabilities?include=dependencies&state=all",
                     f"/cis/{e.zeta_app}/vulnerabilities?include=dependencies"):  # fmt: skip
            assert_no_leak(e, f"GET {path}", await api("GET", path, token=alma))
        # The overseer of both units sees both exposures.
        assert CVE in codes(await vulns(api, e.alpha_app, token=olga))
        assert CVE in codes(await vulns(api, e.zeta_app, token=olga))
        both = await vulns(api, e.alpha_app2, "include=dependencies", olga)
        assert {as_dict(as_dict(i)["ci"])["name"] for i in both["items"]} == {"zeta-app"}  # type: ignore[union-attr]

    run(oidc(database), scenario, FakeIssuer([key]))
    # The same as a scoped SQL caller: the policy, not only the API.
    with psycopg.connect(database) as conn:
        conn.execute(b"select set_config('cairn.read_orgs', %s, true)", ("{" + e.retail + "}",))
        conn.execute(b"set local role cairn_scoped")
        seen = conn.execute(b"select distinct org_id::text from vuln.exposure").fetchall()
        assert seen == [(e.retail,)]
        assert conn.execute(b"select count(*) from vuln.version_match").fetchone() != (0,)


# --- Queue, snapshot and who writes -----------------------------------------------------------------------------------


def test_changes_queue_one_match_job_and_the_job_turns_the_flag_off(database: str) -> None:
    import_maven(database)

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        apps = [await new_ci(api, "application", f"app-{n}", org) for n in range(3)]
        for n, app in enumerate(apps):
            await upload(api, app, log4j_bom(f"2.14.{n}"))
        queued = "select count(*) from jobs.job where kind = 'vuln.match' and state = 'queued'"
        assert scalar(database, queued) == 1
        assert scalar(database, "select queued from vuln.match_queue") is True
        assert await process(database) == 1
        assert scalar(database, "select queued from vuln.match_queue") is False
        assert scalar(database, "select count(*) from vuln.dirty") == 0
        open_cve = (
            "select count(*) from vuln.exposure e join vuln.vulnerability v on v.id = e.vuln_id "
            "where e.closed_at is null and v.code = %s"
        )
        assert scalar(database, open_cve, CVE) == 3
        result = as_dict(scalar(database, "select result from jobs.job where kind = 'vuln.match'"))
        assert result["opened"] == scalar(database, "select count(*) from vuln.exposure")
        # The same file again changes nothing and queues nothing.
        await upload(api, apps[0], log4j_bom("2.14.0"))
        assert scalar(database, queued) == 0
        # The schedules: an hourly sweep, a weekly full check, a daily snapshot.
        assert {str(r[0]) for r in rows(database, "select name from jobs.job_schedule where kind like 'vuln.%%'")} >= {
            "vuln_match_sweep", "vuln_match_full", "vuln_snapshot"}  # fmt: skip

    run(open_mode(database), scenario)
    # A scoped caller may queue the matcher with no payload, and nothing else.
    with psycopg.connect(database) as conn:
        conn.execute(b"set local role cairn_scoped")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                b"insert into jobs.job (kind, payload, created_by) values ('vuln.match', '{\"full\": true}', 't')"
            )
        conn.rollback()


def test_the_daily_snapshot_counts_the_exposures_of_a_day(database: str) -> None:
    import_maven(database)

    async def scenario(api: Api) -> str:
        org = await new_org(api, "Retail")
        for n in range(2):
            await upload(api, await new_ci(api, "application", f"app-{n}", org), log4j_bom("2.14.1"))
        await process(database)
        with psycopg.connect(database) as conn:
            conn.execute(b"insert into jobs.job (kind, payload, created_by) values ('vuln.snapshot', %s, 'test')",
                         (json.dumps({"day": time.strftime("%Y-%m-%d", time.gmtime())}),))  # fmt: skip
        await process(database)
        return org

    org = run(open_mode(database), scenario)
    found = rows(database, "select org_id::text, severity, kev, open_pairs, open_items, opened, closed "
                           "from vuln.exposure_daily where severity = 'critical'")  # fmt: skip
    pairs = scalar(database, "select count(*) from vuln.exposure e join vuln.vulnerability v on v.id = e.vuln_id "
                             "where v.severity = 'critical'")  # fmt: skip
    assert found == [(org, "critical", False, pairs, 2, pairs, 0)]
    # Run again for the same day: the rows are replaced, not added.
    day = rows(database, "select day from vuln.exposure_daily limit 1")[0][0]
    before = scalar(database, "select count(*) from vuln.exposure_daily")
    scalar(database, "select vuln.snapshot(%s)", day)
    assert scalar(database, "select count(*) from vuln.exposure_daily") == before


def test_a_scoped_caller_writes_no_list_of_another_unit_that_it_reads_through_an_image(
    database: str, key: TestKey
) -> None:
    """Unit B's image SBOM reaches unit A's item (A holds the digest): A reads the list, and cannot change it."""
    e = build(database)
    zelda = user(key, "zelda", "product-owner")
    alma = user(key, "alma", "product-owner")

    async def scenario(api: Api) -> None:
        image = await new_ci(api, "container_image", "zeta-image", e.health, zelda, image_digest=DIGEST)
        await upload(api, image, log4j_bom("2.14.1"), zelda)
        ok(await api("POST", "/cis", body={"class": "container_image", "name": "alpha-image",
                                           "organization_id": e.retail, "lifecycle": "active",
                                           "identifiers": [{"kind": "image_digest", "value": DIGEST}]},
                     token=alma), 201)  # fmt: skip

    run(oidc(database), scenario, FakeIssuer([key]))
    # A hash list of unit B that reaches the item of unit A.
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('test')")
        conn.execute(b"""
            select vuln.load_list(s.id, r.id, r.last_seen_run, 'sbom', r.payload, null, 'image_digest', %s, %s)
            from recon.source s join recon.source_record r on r.source_id = s.id
            where s.code = 'sbom-upload' limit 1""", (DIGEST, e.health))  # fmt: skip
    hash_list = scalar(database, "select id from vuln.software_list where subject_hash is not null")
    assert scalar(database, "select count(*) from vuln.list_ci where list_id = %s", hash_list) == 2
    with psycopg.connect(database) as conn:
        for name, value in (("read_orgs", e.retail), ("write_orgs", e.retail)):
            conn.execute(b"select set_config(%s, %s, true)", (f"cairn.{name}", "{" + value + "}"))
        conn.execute(b"set local role cairn_scoped")
        assert conn.execute(b"select count(*) from vuln.software_list where id = %s", (hash_list,)).fetchone() == (1,)
        assert conn.execute(b"select count(*) from vuln.software_item where list_id = %s", (hash_list,)).fetchone() != (
            0,
        )
        for sql in (
            b"delete from vuln.software_list where id = %s",
            b"update vuln.software_list set serial = 'x' where id = %s",
            b"delete from vuln.software_item where list_id = %s",
            b"update vuln.software_item set direct = true where list_id = %s",
            b"delete from vuln.list_ci where list_id = %s",
        ):
            assert conn.execute(sql, (hash_list,)).rowcount == 0, sql
    assert scalar(database, "select count(*) from vuln.list_ci where list_id = %s", hash_list) == 2
    assert scalar(database, "select count(*) from vuln.software_item where list_id = %s", hash_list) == 2


def test_new_vuln_tables_have_row_level_security_and_scoped_callers_do_not_read_the_work_tables(database: str) -> None:
    with psycopg.connect(database) as conn:
        found = dict(
            conn.execute(b"""
            select c.relname, c.relrowsecurity from pg_class c join pg_namespace n on n.oid = c.relnamespace
            where n.nspname = 'vuln' and c.relkind = 'r'
              and c.relname in ('version_match', 'exposure', 'exposure_daily', 'dirty', 'match_queue')""").fetchall()
        )
        assert found == dict.fromkeys(("version_match", "exposure", "exposure_daily", "dirty", "match_queue"), True)
        readable = {
            r[0]
            for r in conn.execute(b"""
            select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
            where n.nspname = 'vuln' and c.relkind = 'r' and has_table_privilege('cairn_scoped', c.oid, 'select')""")
        }
        assert "dirty" not in readable and {"exposure", "version_match"} <= readable
        # Without a scope, a scoped caller reads no exposure.
        conn.execute(b"set local role cairn_scoped")
        assert conn.execute(b"select count(*) from vuln.exposure").fetchone() == (0,)


# --- Range semantics, several ranges, listed versions, ecosystems, withdrawn advisories, moved items ----------------


def test_bounds_of_ranges_listed_versions_and_ecosystems_decide_each_version(database: str, tmp_path: Path) -> None:
    """`introduced` is in, `fixed` and `limit` are out, `last_affected` is in; any of several ranges holds; versions
    listed one by one; a range of another ecosystem names nothing; a withdrawn advisory closes (reason `feed`)."""
    multi = advisory("GHSA-test-0000-0010", "npm", "left-pad", [{"introduced": "1.0.0"}, {"fixed": "1.3.0"}],
                     "CVE-2099-0010", kind="SEMVER")  # fmt: skip
    multi["affected"][0]["ranges"].append(  # type: ignore[index]
        {"type": "SEMVER", "events": [{"introduced": "2.0.0"}, {"last_affected": "2.1.0"}]}
    )
    multi["affected"][0]["ranges"].append(  # type: ignore[index]
        {"type": "SEMVER", "events": [{"introduced": "3.0.0"}, {"limit": "3.2.0"}]}
    )
    listed = advisory("GHSA-test-0000-0011", "npm", "left-pad", [], "CVE-2099-0011")
    listed["affected"] = [{"package": {"ecosystem": "npm", "name": "left-pad"}, "versions": ["1.5.0", "9.9.9"]}]
    other = advisory("PYSEC-test-0012", "PyPI", "left-pad", [{"introduced": "0"}], "CVE-2099-0012")
    root = publish(tmp_path / "mirror", "osv-npm", [multi, listed])
    publish(root, "osv-pypi", [other])
    assert asyncio.run(feed_import(database, root, "osv-npm"))["state"] == "done"
    assert asyncio.run(feed_import(database, root, "osv-pypi"))["state"] == "done"
    expected = {
        "0.9.0": set(), "1.0.0": {"CVE-2099-0010"}, "1.2.9": {"CVE-2099-0010"}, "1.3.0": set(),
        "1.5.0": {"CVE-2099-0011"}, "2.0.0": {"CVE-2099-0010"}, "2.1.0": {"CVE-2099-0010"}, "2.1.1": set(),
        "3.1.0": {"CVE-2099-0010"}, "3.2.0": set(),
    }  # fmt: skip

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        other_org = await new_org(api, "Health")
        apps = {}
        for version in expected:
            apps[version] = await new_ci(api, "application", f"pad-{version}", org)
            await upload(api, apps[version], bom([comp("left-pad", f"pkg:npm/left-pad@{version}")]))
        await process(database)
        for version, want in expected.items():
            found = await vulns(api, apps[version])
            assert codes(found) == want, version
            assert found["to_check"] == 0, version
        assert by_code(await vulns(api, apps["1.2.9"]))["CVE-2099-0010"]["reasons"][0]["fixed_version"] == "1.3.0"  # type: ignore[index]
        # Nothing changes on a second full run.
        full = as_dict(scalar(database, "select vuln.run_match(true)"))
        assert (full["versions_changed"], full["opened"], full["closed"], full["updated"]) == (0, 0, 0, 0)
        # The item moves to another unit: the sweep gives its open exposures the organization of now.
        ok(await api("PATCH", f"/cis/{apps['1.0.0']}", body={"organization_id": other_org}, headers=ACTOR))
        scalar(database, "select vuln.run_match(false)")
        assert {str(r[0]) for r in rows(database, "select org_id from vuln.exposure where ci_id = %s and "
                                        "closed_at is null", apps["1.0.0"])} == {other_org}  # fmt: skip
        # The advisory is withdrawn: its exposures close with the reason `feed`.
        publish(root, "osv-npm", [multi | {"withdrawn": "2026-12-12T00:00:00Z", "modified": "2026-12-12T00:00:00Z"}])
        assert (await feed_import(database, root, "osv-npm"))["state"] == "done"
        await process(database)
        assert periods(database, apps["1.0.0"], "CVE-2099-0010") == [(False, "feed")]
        assert periods(database, apps["1.5.0"], "CVE-2099-0011") == [(True, None)]

    run(open_mode(database), scenario)


def test_a_change_committed_while_the_job_starts_is_never_left_without_a_job(database: str) -> None:
    """A transaction adds to vuln.dirty while a job waits (the flag is on), and commits only after that job started:
    its rows are taken by that job or another job is queued. Never rows of dirty with no job to take them."""
    import threading

    with psycopg.connect(database) as conn:
        conn.execute(b"insert into vuln.dirty (package_id) values (-1)")
    assert scalar(database, "select queued from vuln.match_queue") is True
    writer = psycopg.connect(database)
    writer.execute(b"insert into vuln.dirty (package_id) values (-2)")  # not committed yet: the flag was on

    def job() -> None:
        with psycopg.connect(database) as conn:
            conn.execute(b"delete from jobs.job where kind = 'vuln.match'")  # the worker took the job
            conn.execute(b"select vuln.start_match()")
            conn.commit()
            conn.execute(b"select vuln.run_match(false)")

    started = threading.Thread(target=job)
    started.start()
    started.join(timeout=1.0)
    writer.commit()
    writer.close()
    started.join(timeout=10)
    assert not started.is_alive()
    left = scalar(database, "select count(*) from vuln.dirty")
    waiting = scalar(database, "select count(*) from jobs.job where kind = 'vuln.match' and state = 'queued'")
    assert left == 0 or waiting >= 1, (left, waiting)

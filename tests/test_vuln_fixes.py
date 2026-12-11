"""Fixed versions and patches (phase 5 step 9, roadmap 5.4 part 1, ADR 0047, migration 0051).

- The item page says "upgrade to X fixes N vulnerabilities" when the feeds give fixed versions, and says so when they
  do not: log4j-core 2.14.1 with four Log4Shell advisories is upgraded to 2.17.1, which fixes all four; a package
  whose advisory has no fix has no upgrade; a fixed version that a later range holds again is not recommended.
- The missing patches of a host list the RHSA ids; a host at the fixed version misses none. A decision "not affected"
  takes the advisory out of the counts.
- `GET /patches` lists the advisories with the number of items that miss them; `GET /patches/items` the items.
- The reports follow the read scope: unit A sees no fix, advisory or count of unit B; an overseer sees both.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn import migrate
from cairn.config import Settings
from cairn.vuln import feeds
from test_auth import Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_recon_match import ACTOR, new_ci, new_org, ok, process, refused, scalar, user
from test_tenancy_rls import assert_no_leak, build
from test_vuln_feeds import DATA, do_import
from test_vuln_match import advisory, publish
from test_vuln_redhat import OPENSSL, TEST_CVE, import_redhat, rpm
from test_vuln_software import LOG4J, bom, comp, log4j_bom, upload

LOG4J_CVES = {"CVE-2021-44228", "CVE-2021-45046", "CVE-2021-45105", "CVE-2021-44832"}
RHSA_9 = "RHSA-2023:0946"
RHSA_8 = "RHSA-2023:1405"
RHBA = "RHBA-2099:0001"


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("vuln-fixes-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"vuln_fixes_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    with psycopg.connect(url) as conn:
        conn.execute(b"update vuln.feed set enabled = true where code = 'redhat-vex'")
    yield url


def maven_feed(root: Path) -> Path:
    """The OSV Maven samples (CVE-2021-44228 fixed in 2.15.0, CVE-2021-45046 in 2.16.0) and four more advisories:
    CVE-2021-45105 fixed in 2.17.0 and CVE-2021-44832 in 2.17.1 for log4j-core; one with no fix for
    `com.example:nofix`; two for `com.example:demo` where 1.1 fixes one and 1.2 the other, but 1.3 is the first that
    fixes both (a later range holds 1.2 again)."""
    docs = [json.loads(p.read_text()) for p in sorted((DATA / "osv-maven").glob("GHSA-*.json"))]
    log4j = "org.apache.logging.log4j:log4j-core"
    docs.append(advisory("GHSA-test-0001", "Maven", log4j, [{"introduced": "2.0-beta9"}, {"fixed": "2.17.0"}],
                         "CVE-2021-45105"))  # fmt: skip
    docs.append(advisory("GHSA-test-0002", "Maven", log4j, [{"introduced": "2.0-beta7"}, {"fixed": "2.17.1"}],
                         "CVE-2021-44832"))  # fmt: skip
    docs.append(advisory("GHSA-test-0003", "Maven", "com.example:nofix", [{"introduced": "0"}], "CVE-2099-9001"))
    docs.append(advisory("GHSA-test-0004", "Maven", "com.example:demo", [{"introduced": "0"}, {"fixed": "1.2"}],
                         "CVE-2099-9002"))  # fmt: skip
    twice = advisory("GHSA-test-0005", "Maven", "com.example:demo", [{"introduced": "0"}, {"fixed": "1.1"}],
                     "CVE-2099-9003")  # fmt: skip
    entry = as_dict(twice["affected"][0])  # type: ignore[index]
    entry["ranges"] = [*entry["ranges"], {"type": "ECOSYSTEM", "events": [{"introduced": "1.2"}, {"fixed": "1.3"}]}]  # type: ignore[misc]
    docs.append(twice)
    return publish(root, "osv-maven", docs)


async def fixes(api: Api, ci: str, token: str | None = None) -> dict[str, object]:
    return ok(await api("GET", f"/cis/{ci}/fixes", token=token))


def by_purl(found: dict[str, object]) -> dict[str, dict[str, object]]:
    return {str(as_dict(p)["purl"]): as_dict(p) for p in found["packages"]}  # type: ignore[union-attr]


def patch_codes(found: dict[str, object]) -> set[str]:
    return {str(as_dict(p)["code"]) for p in found["patches" if "patches" in found else "items"]}  # type: ignore[union-attr]


def by_vuln(package: dict[str, object]) -> dict[str, dict[str, object]]:
    return {str(as_dict(v)["code"]): as_dict(v) for v in package["vulnerabilities"]}  # type: ignore[union-attr]


# --- AC1: "upgrade to X fixes N vulnerabilities", and when the feeds give no fixed version ----------------------------


def test_ac1_the_item_says_which_upgrade_fixes_how_many_and_when_no_fix_is_known(database: str, tmp_path: Path) -> None:
    assert do_import(database, feeds.FolderMirror(maven_feed(tmp_path / "mirror")), "osv-maven")["state"] == "done"

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        shop = await new_ci(api, "application", "shop", org)
        fixed = await new_ci(api, "application", "shop-fixed", org)
        other = await new_ci(api, "application", "tools", org)
        await upload(api, shop, log4j_bom("2.14.1"))
        await upload(api, fixed, log4j_bom("2.17.1"))
        await upload(api, other, bom([comp("nofix", "pkg:maven/com.example/nofix@1.0", "1.0"),
                                      comp("demo", "pkg:maven/com.example/demo@1.0", "1.0")]))  # fmt: skip
        assert await process(database) >= 1

        found = await fixes(api, shop)
        assert found["ci_id"] == shop and found["open"] == 4 and found["patches"] == []
        log4j = by_purl(found)[LOG4J]
        assert (log4j["version"], log4j["upgrade_to"], log4j["fixes"], log4j["no_fix"]) == ("2.14.1", "2.17.1", 4, 0)
        said = by_vuln(log4j)
        assert set(said) == LOG4J_CVES
        assert said["CVE-2021-44228"]["fixed_version"] == "2.15.0"
        assert said["CVE-2021-45046"]["fixed_version"] == "2.16.0"
        assert all(v["fixed_by_upgrade"] is True for v in said.values())
        # log4j-api has no advisory: it is not listed.
        assert "pkg:maven/org.apache.logging.log4j/log4j-api" not in by_purl(found)
        assert {as_dict(f)["code"] for f in found["feeds"]} >= {"osv-maven"}  # type: ignore[union-attr]

        # At the fixed version: nothing to upgrade.
        none = await fixes(api, fixed)
        assert (none["open"], none["packages"], none["patches"]) == (0, [], [])

        tools = by_purl(await fixes(api, other))
        # No fixed version in the feeds: no upgrade, and it says so.
        nofix = tools["pkg:maven/com.example/nofix"]
        assert (nofix["upgrade_to"], nofix["fixes"], nofix["no_fix"]) == (None, 0, 1)
        assert by_vuln(nofix)["CVE-2099-9001"]["fixed_version"] is None
        # 1.1 fixes one and 1.2 the other, but a later range holds 1.2 again: 1.3 fixes both.
        demo = tools["pkg:maven/com.example/demo"]
        assert (demo["upgrade_to"], demo["fixes"], demo["no_fix"]) == ("1.3", 2, 0)
        assert by_vuln(demo)["CVE-2099-9003"]["fixed_version"] == "1.1"
        assert by_vuln(demo)["CVE-2099-9002"]["fixed_version"] == "1.2"

        # Unknown item: 404.
        refused(await api("GET", "/cis/00000000-0000-0000-0000-000000000000/fixes"), 404)

    run(Settings(database_url=database), scenario)


# --- AC2: the missing patches of a host list the RHSA ids; a host at the fixed version misses none --------------------


def test_ac2_missing_patches_list_the_rhsa_ids_and_a_host_at_the_fixed_version_misses_none(database: str) -> None:
    import_redhat(database)

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        old = await new_ci(api, "server", "host-old", org)
        fixed = await new_ci(api, "server", "host-fixed", org)
        no_distro = await new_ci(api, "server", "host-no-distro", org)
        rhel8 = await new_ci(api, "server", "host-rhel-8", org)
        await upload(api, old, bom([rpm("openssl-libs", "3.0.1-43.el9_0", "rhel-9.0"),
                                    rpm("example-lib", "2.4.1-5.el9", "rhel-9.3", None)]))  # fmt: skip
        await upload(api, fixed, bom([rpm("openssl-libs", "3.0.1-47.el9_1")]))
        await upload(api, no_distro, bom([rpm("openssl", "3.0.1-46.el9_0", distro=None)]))
        await upload(api, rhel8, bom([rpm("openssl", "1.1.1k-7.el8_6", "rhel-8.6"),
                                      rpm("example-lib", "2.4.1-2.el8_9", "rhel-8.9", None)]))  # fmt: skip
        assert await process(database) >= 1

        found = await fixes(api, old)
        assert patch_codes(found) == {RHSA_9}
        patch = as_dict(found["patches"][0])  # type: ignore[index]
        assert patch["vulnerabilities"] == [OPENSSL] and patch["feed"] == "redhat-vex"
        assert patch["url"] == f"https://access.redhat.com/errata/{RHSA_9}"
        assert patch["packages"] == [{"purl": "pkg:rpm/redhat/openssl-libs?distro=rhel-9.0",
                                      "version": "1:3.0.1-43.el9_0", "fixed_version": "1:3.0.1-47.el9_1"}]  # fmt: skip
        packages = by_purl(found)
        openssl = packages["pkg:rpm/redhat/openssl-libs?distro=rhel-9.0"]
        assert (openssl["upgrade_to"], openssl["fixes"]) == ("1:3.0.1-47.el9_1", 1)
        # example-lib in RHEL 9: affected, no fix from Red Hat; said so.
        lib = packages["pkg:rpm/redhat/example-lib?distro=rhel-9.3"]
        assert (lib["upgrade_to"], lib["no_fix"]) == (None, 1)

        # At the fixed version: no patch is missing.
        assert (await fixes(api, fixed))["patches"] == []
        # No distro: the stream of its release; the same advisory.
        assert patch_codes(await fixes(api, no_distro)) == {RHSA_9}
        # RHEL 8: the advisories of RHEL 8, also an RHBA.
        assert patch_codes(await fixes(api, rhel8)) == {RHSA_8, RHBA}

        page = ok(await api("GET", "/patches"))
        listed = {str(as_dict(p)["code"]): as_dict(p) for p in page["items"]}  # type: ignore[union-attr]
        assert set(listed) == {RHSA_9, RHSA_8, RHBA} and page["total"] == 3 and page["items_missing"] == 3
        assert (listed[RHSA_9]["items"], listed[RHSA_9]["vulnerabilities"], listed[RHSA_9]["severity"]) == (
            2,
            1,
            "high",
        )
        assert set(listed[RHSA_9]["packages"]) == {"openssl", "openssl-libs"}  # type: ignore[arg-type]
        assert listed[RHSA_8]["items"] == 1
        assert "redhat-vex" in {as_dict(f)["code"] for f in page["feeds"]}  # type: ignore[union-attr]
        # Filters: the vulnerability, a part of the id, the organization.
        assert patch_codes(ok(await api("GET", f"/patches?vulnerability={TEST_CVE}"))) == {RHBA}
        assert patch_codes(ok(await api("GET", f"/patches?vulnerability={OPENSSL}"))) == {RHSA_9, RHSA_8}
        assert patch_codes(ok(await api("GET", "/patches?q=rhba"))) == {RHBA}
        assert patch_codes(ok(await api("GET", "/patches?vulnerability=CVE-1999-0001"))) == set()
        other = await new_org(api, "Health")
        assert ok(await api("GET", f"/patches?organization={other}"))["total"] == 0

        missing = ok(await api("GET", f"/patches/items?id={RHSA_9}"))
        assert as_dict(missing["patch"])["code"] == RHSA_9 and missing["total"] == 2
        assert {as_dict(as_dict(i)["ci"])["name"] for i in missing["items"]} == {"host-old", "host-no-distro"}  # type: ignore[union-attr]
        assert OPENSSL in {as_dict(v)["code"] for v in missing["vulnerabilities"]}  # type: ignore[union-attr]
        refused(await api("GET", "/patches/items?id=RHSA-1999:0001"), 404)
        refused(await api("GET", "/patches/items"), 422)

        # "Not affected" on the old host: it no longer misses the advisory, and its count drops.
        body = {"id": OPENSSL, "ci_ids": [old], "status": "not_affected", "justification": "code_not_reachable",
                "note": "the service never parses X.400 addresses"}  # fmt: skip
        assert (await api("POST", "/vulnerabilities/decisions", body=body, headers=ACTOR)).status == 201
        assert (await fixes(api, old))["patches"] == []
        again = {str(as_dict(p)["code"]): as_dict(p) for p in ok(await api("GET", "/patches"))["items"]}  # type: ignore[union-attr]
        assert again[RHSA_9]["items"] == 1

        # The host is upgraded: it misses nothing more.
        await upload(api, no_distro, bom([rpm("openssl", "3.0.1-47.el9_1", distro=None)]))
        await process(database)
        assert (await fixes(api, no_distro))["patches"] == []
        assert RHSA_9 not in patch_codes(ok(await api("GET", "/patches")))

    run(Settings(database_url=database), scenario)


# --- AC3: the reports follow the read scope ---------------------------------------------------------------------------


def test_ac3_unit_a_sees_no_fix_or_patch_of_unit_b_and_an_overseer_sees_both(database: str, key: TestKey) -> None:
    e = build(database)
    import_redhat(database)
    alma = user(key, "alma", "product-owner")
    zelda = user(key, "zelda", "product-owner")
    olga = user(key, "olga", "risk-manager")
    old = bom([rpm("openssl-libs", "3.0.1-43.el9_0", "rhel-9.0")])

    async def scenario(api: Api) -> None:
        await upload(api, e.alpha_app, old, alma)
        await upload(api, e.zeta_app, old, zelda)
        await process(database)

        assert patch_codes(await fixes(api, e.alpha_app, alma)) == {RHSA_9}
        refused(await api("GET", f"/cis/{e.zeta_app}/fixes", token=alma), 404)
        mine = ok(await api("GET", "/patches", token=alma))
        assert as_dict(mine["items"][0])["items"] == 1 and mine["items_missing"] == 1  # type: ignore[index]
        items = ok(await api("GET", f"/patches/items?id={RHSA_9}", token=alma))
        assert [as_dict(as_dict(i)["ci"])["name"] for i in items["items"]] == ["alpha-app"]  # type: ignore[union-attr]
        for path in (f"/cis/{e.alpha_app}/fixes", f"/cis/{e.zeta_app}/fixes", "/patches",
                     f"/patches?organization={e.health}", f"/patches?vulnerability={OPENSSL}",
                     f"/patches/items?id={RHSA_9}", f"/patches/items?id={RHSA_9}&organization={e.health}"):  # fmt: skip
            assert_no_leak(e, f"GET {path}", await api("GET", path, token=alma))

        # The overseer of both units sees both items.
        both = ok(await api("GET", "/patches", token=olga))
        assert as_dict(both["items"][0])["items"] == 2 and both["items_missing"] == 2  # type: ignore[index]
        names = {as_dict(as_dict(i)["ci"])["name"]
                 for i in ok(await api("GET", f"/patches/items?id={RHSA_9}", token=olga))["items"]}  # type: ignore[union-attr]  # fmt: skip
        assert names == {"alpha-app", "zeta-app"}
        assert patch_codes(await fixes(api, e.zeta_app, olga)) == {RHSA_9}

    run(oidc(database), scenario, FakeIssuer([key]))


def test_the_views_run_as_the_caller_and_no_function_is_security_definer(database: str) -> None:
    for view in ("ci_version", "missing_patch"):
        options = scalar(database, "select reloptions from pg_class where oid = %s::regclass", f"vuln.{view}")
        assert "security_invoker=true" in (options or [])  # type: ignore[operator]
        assert scalar(database, "select has_table_privilege('cairn_scoped', %s, 'SELECT')", f"vuln.{view}") is True
    assert scalar(database, """
        select count(*) from pg_proc p join pg_namespace n on n.oid = p.pronamespace
        where n.nspname = 'vuln' and p.prosecdef""") == 0  # fmt: skip


# --- Review: an upgrade never brings another vulnerability; an accepted risk still misses its advisory ----------------


def test_the_recommended_upgrade_is_never_held_by_a_range_of_another_vulnerability(
    database: str, tmp_path: Path
) -> None:
    """`com.example:intro` 1.0: CVE-2099-9011 is fixed in 1.1, but CVE-2099-9012 is introduced in 1.1 and fixed in
    1.2. Version 1.0 does not have CVE-2099-9012, so 1.1 would bring it: 1.2 is recommended. `com.example:broken`
    1.0: CVE-2099-9013 is fixed in 2.0, but CVE-2099-9014 holds every version from 2.0 with no fix: no version is
    recommended, and the answer says why."""
    docs = [
        advisory("GHSA-test-0011", "Maven", "com.example:intro", [{"introduced": "0"}, {"fixed": "1.1"}],
                 "CVE-2099-9011"),
        advisory("GHSA-test-0012", "Maven", "com.example:intro", [{"introduced": "1.1"}, {"fixed": "1.2"}],
                 "CVE-2099-9012"),
        advisory("GHSA-test-0013", "Maven", "com.example:broken", [{"introduced": "0"}, {"fixed": "2.0"}],
                 "CVE-2099-9013"),
        advisory("GHSA-test-0014", "Maven", "com.example:broken", [{"introduced": "2.0"}], "CVE-2099-9014"),
    ]  # fmt: skip
    mirror = publish(tmp_path / "mirror", "osv-maven", docs)
    assert do_import(database, feeds.FolderMirror(mirror), "osv-maven")["state"] == "done"

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        app = await new_ci(api, "application", "intro-app", org)
        await upload(api, app, bom([comp("intro", "pkg:maven/com.example/intro@1.0", "1.0"),
                                    comp("broken", "pkg:maven/com.example/broken@1.0", "1.0")]))  # fmt: skip
        assert await process(database) >= 1
        found = by_purl(await fixes(api, app))
        intro = found["pkg:maven/com.example/intro"]
        assert set(by_vuln(intro)) == {"CVE-2099-9011"}
        assert (intro["upgrade_to"], intro["fixes"], intro["no_fix"]) == ("1.2", 1, 0)
        assert by_vuln(intro)["CVE-2099-9011"]["fixed_version"] == "1.1"
        broken = found["pkg:maven/com.example/broken"]
        assert (broken["upgrade_to"], broken["fixes"], broken["no_fix"]) == (None, 0, 0)
        assert by_vuln(broken)["CVE-2099-9013"]["fixed_by_upgrade"] is False

    run(Settings(database_url=database), scenario)


def test_an_accepted_risk_still_misses_its_advisory(database: str) -> None:
    import_redhat(database)
    expires = (datetime.now(UTC) + timedelta(days=30)).isoformat()

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        host = await new_ci(api, "server", "host-accepted", org)
        await upload(api, host, bom([rpm("openssl-libs", "3.0.1-43.el9_0", "rhel-9.0")]))
        assert await process(database) >= 1
        assert patch_codes(await fixes(api, host)) == {RHSA_9}
        for status in ("risk_accepted", "mitigated"):
            body = {"id": OPENSSL, "ci_ids": [host], "status": status, "expires_at": expires,
                    "note": "patched at the next window"}  # fmt: skip
            assert (await api("POST", "/vulnerabilities/decisions", body=body, headers=ACTOR)).status == 201
            found = await fixes(api, host)
            assert patch_codes(found) == {RHSA_9} and found["open"] == 1
            assert by_purl(found)["pkg:rpm/redhat/openssl-libs?distro=rhel-9.0"]["fixes"] == 1
            listed = {str(as_dict(p)["code"]): as_dict(p) for p in ok(await api("GET", "/patches"))["items"]}  # type: ignore[union-attr]
            assert listed[RHSA_9]["items"] == 1
            assert ok(await api("GET", f"/patches/items?id={RHSA_9}"))["total"] == 1
        # False positive: out of every count.
        body = {"id": OPENSSL, "ci_ids": [host], "status": "false_positive", "note": "not this openssl"}
        assert (await api("POST", "/vulnerabilities/decisions", body=body, headers=ACTOR)).status == 201
        found = await fixes(api, host)
        assert (found["open"], found["packages"], found["patches"]) == (0, [], [])
        assert ok(await api("GET", "/patches"))["total"] == 0
        assert ok(await api("GET", f"/patches/items?id={RHSA_9}"))["total"] == 0

    run(Settings(database_url=database), scenario)


def test_a_version_that_cannot_be_read_is_to_check(database: str, tmp_path: Path) -> None:
    """`example-pkg` "abc" has no key in PEP 440: its vulnerability is to check, never safe; the version the feeds say
    is fixed (2.0, which no range holds) is still the one to reach."""
    docs = [advisory("GHSA-test-0021", "PyPI", "example-pkg", [{"introduced": "0"}, {"fixed": "2.0"}], "CVE-2099-9021")]
    mirror = publish(tmp_path / "mirror", "osv-pypi", docs)
    assert do_import(database, feeds.FolderMirror(mirror), "osv-pypi")["state"] == "done"

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        app = await new_ci(api, "application", "odd-app", org)
        await upload(api, app, bom([comp("example-pkg", "pkg:pypi/example-pkg@abc", "abc")]))
        assert await process(database) >= 1
        found = await fixes(api, app)
        pkg = by_purl(found)["pkg:pypi/example-pkg"]
        assert (pkg["version"], pkg["to_check"], pkg["upgrade_to"], pkg["fixes"]) == ("abc", 1, "2.0", 1)
        assert by_vuln(pkg)["CVE-2099-9021"]["to_check"] is True
        assert found["patches"] == []

    run(Settings(database_url=database), scenario)

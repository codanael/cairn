"""The NVD feed (phase 5 step 6, roadmap 5.2 part 2, ADR 0044, migration 0048).

- A full set of sample pages of the NVD API 2.0 loads the CVE records: summary, dates, links, CVSS (3.x before 4.0
  before 2.0, the metric of NVD before the one of the numbering authority), one statement per CPE product with its
  ranges; a rejected CVE is withdrawn; a record that cannot be read is counted. The same import again writes nothing.
- Then a "modified" window: only the changed CVEs are written (an older copy of a record does not come back).
- CVSS and the summary come from NVD; an OSV-only advisory keeps its own; while NVD has no metric, OSV gives the CVSS.
- A `software` item with a CPE identifier and a version is matched and marked less exact; the version may come from
  the attribute `version`; a CPE with no version is "to check"; a purl identifier is a list of one too. The status
  filter `exact` leaves the less exact matches out. An identifier removed closes the exposure.
- An SBOM component with a CPE and no purl is identified (package `pkg:cpe/...`) and matched by CPE; a package with a
  purl gets the CPE of its component, which a scoped caller can never change after.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import shutil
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
from cairn.vuln import feeds, mirror
from test_auth import Api, as_dict, run
from test_recon_match import ACTOR, new_ci, new_org, ok, process, scalar
from test_vuln_feeds import DATA, do_import, rows
from test_vuln_match import advisory, by_code, codes, feed_import, publish, vulns
from test_vuln_software import bom, comp, upload

WINDOW = DATA / "nvd-window" / "nvd-mod-20261211T081500Z-00001.json"
HTTPD_2_4_49 = "cpe:2.3:a:apache:http_server:2.4.49:*:*:*:*:*:*:*"


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"vuln_nvd_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    with psycopg.connect(url) as conn:
        conn.execute(b"update vuln.feed set enabled = true where code = 'nvd'")
    yield url


def nvd_mirror(tmp_path: Path) -> Path:
    """A mirror folder with the full set of sample pages of NVD."""
    root = tmp_path / "mirror"
    shutil.copytree(DATA / "nvd", root / "nvd")
    return root


def add_window(root: Path) -> None:
    """The window of CVEs modified after the full set, at the end of the manifest."""
    shutil.copy(WINDOW, root / "nvd" / WINDOW.name)
    mirror.index(root / "nvd", "2026-12-11T08:15:00Z")


def import_nvd(url: str, root: Path) -> dict[str, object]:
    found = do_import(url, feeds.FolderMirror(root), "nvd")
    assert found["state"] == "done", found
    return found


def record(url: str, code: str) -> dict[str, object]:
    found = scalar(url, "select to_jsonb(v) from vuln.vulnerability v where v.code = %s", code)
    return as_dict(found)


def statements(url: str, code: str) -> dict[str, list[tuple[object, ...]]]:
    """The statements of NVD for one CVE: per CPE product, its intervals."""
    found: dict[str, list[tuple[object, ...]]] = {}
    for vendor, product, introduced, fixed, last, readable in rows(url, """
            select a.cpe_vendor, a.cpe_product, r.introduced, r.fixed, r.last_affected, r.readable
            from vuln.affected a
            join vuln.vulnerability v on v.id = a.vuln_id
            left join vuln.affected_range r on r.affected_id = a.id
            where v.code = %s and a.feed = 'nvd'
            order by 1, 2, 3 nulls first, 4, 5""", code):  # fmt: skip
        found.setdefault(f"{vendor}:{product}", []).append((introduced, fixed, last, readable))
    return found


def writes(url: str) -> list[tuple[object, ...]]:
    """What the tables of the feeds hold, with the transaction of each row: a write changes it."""
    return rows(url, """
        select 'v', count(*), coalesce(sum(xmin::text::bigint), 0) from vuln.vulnerability
        union all select 'd', count(*), coalesce(sum(xmin::text::bigint), 0) from vuln.feed_doc
        union all select 'a', count(*), coalesce(sum(xmin::text::bigint), 0) from vuln.affected
        union all select 'r', count(*), coalesce(sum(xmin::text::bigint), 0) from vuln.affected_range""")  # fmt: skip


def match_now(url: str) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(b"insert into jobs.job (kind, payload, created_by) values ('vuln.match', '{}', 'test')")


# --- A full set of pages, then a "modified" window -------------------------------------------------------------------


def test_a_full_set_then_a_window_writes_only_the_changed_cves(database: str, tmp_path: Path) -> None:
    root = nvd_mirror(tmp_path)
    first = import_nvd(database, root)
    assert (first["new"], first["changed"], first["withdrawn"], first["failed"], first["files_applied"]) == (
        6, 0, 1, 1, 2)  # fmt: skip
    problems = as_dict(scalar(database, "select vuln.imports_json('nvd', 1) -> 0"))["problems"]
    assert problems == [
        {"key": "nvd-full-20261210T060000Z-00002.json: record 5", "problem": "the record has no `cve` object"}
    ]

    log4shell = record(database, "CVE-2021-44228")
    assert log4shell["summary"].startswith("Apache Log4j2 2.0-beta9")  # type: ignore[union-attr]
    assert (log4shell["cvss_score"], log4shell["severity"], log4shell["record_feed"], log4shell["cvss_feed"]) == (
        10.0, "critical", "nvd", "nvd")  # fmt: skip
    assert log4shell["cvss_vector"] == "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H"
    assert scalar(database, """select published = '2021-12-10T10:15:09.143Z' from vuln.vulnerability
                               where code = 'CVE-2021-44228'""") is True  # fmt: skip
    assert log4shell["links"] == [
        {"type": "Vendor Advisory", "url": "https://logging.apache.org/log4j/2.x/security.html"}
    ]
    # CVSS 4.0 and 2.0: the score NVD gives; the metric of NVD itself before the one of the numbering authority.
    v4 = record(database, "CVE-2099-1000")
    assert (v4["cvss_score"], v4["severity"]) == (9.3, "critical") and str(v4["cvss_vector"]).startswith("CVSS:4.0/")
    v2 = record(database, "CVE-2099-1002")
    assert (v2["cvss_score"], v2["severity"], v2["cvss_vector"]) == (7.5, "high", "AV:N/AC:L/Au:N/C:P/I:P/A:P")
    primary = record(database, "CVE-2099-1003")
    assert (primary["cvss_score"], primary["severity"]) == (5.5, "medium")
    assert str(primary["cvss_vector"]).startswith("CVSS:3.0/AV:L")
    # A rejected CVE that Cairn did not know is not added; its document is withdrawn.
    assert scalar(database, "select count(*) from vuln.vulnerability where code = 'CVE-2099-1001'") == 0
    assert scalar(database, "select withdrawn from vuln.feed_doc where feed = 'nvd' and doc_key = 'CVE-2099-1001'")

    # One statement per CPE product, the vulnerable parts only (not the platform, not a negated node).
    assert statements(database, "CVE-2021-44228") == {
        "apache:log4j": [("2.0", None, "2.0", True), ("2.0.1", "2.3.1", None, True), ("2.13.0", "2.15.0", None, True),
                         ("2.4.0", "2.12.2", None, True)],
        "siemens:sppa-t3000_ses3000_firmware": [(None, None, None, True)],
    }  # fmt: skip
    assert statements(database, "CVE-2099-1004") == {
        "example:gadget": [("1.0", None, "1.4", True), ("2.0", None, None, True)],
    }
    assert statements(database, "CVE-2021-41773") == {"apache:http_server": [("2.4.49", None, "2.4.49", True)]}
    assert scalar(database, "select data_date from vuln.feed where code = 'nvd'") is not None

    # The same import again writes nothing.
    before = writes(database)
    again = import_nvd(database, root)
    assert again["files_applied"] == 0 and writes(database) == before

    # The window: the changed CVE is written, the same one and an older copy are not, a new one is added.
    kept = rows(
        database, "select code, xmin::text from vuln.vulnerability where code in ('CVE-2099-1000', 'CVE-2099-1003')"
    )
    add_window(root)
    window = import_nvd(database, root)
    assert (window["new"], window["changed"], window["unchanged"], window["files_applied"]) == (1, 1, 2, 1)
    assert statements(database, "CVE-2021-41773") == {
        "apache:http_server": [("2.4.49", None, "2.4.49", True), ("2.4.50", None, "2.4.50", True)]
    }
    assert (
        rows(
            database, "select code, xmin::text from vuln.vulnerability where code in ('CVE-2099-1000', 'CVE-2099-1003')"
        )
        == kept
    )
    assert record(database, "CVE-2099-1003")["summary"] != "An older version of the record: it must not come back."
    fresh = record(database, "CVE-2099-1005")
    assert fresh["cvss_score"] is None and fresh["cvss_feed"] is None and fresh["record_feed"] == "nvd"


def test_a_lower_bound_that_excludes_its_version_leaves_it_out(database: str, tmp_path: Path) -> None:
    import_nvd(database, nvd_mirror(tmp_path))
    # CVE-2099-1004: example:gadget from after 1.0 (versionStartExcluding) up to and with 1.4, and from 2.0.
    assert rows(database, """
        select r.introduced, r.introduced_excluded from vuln.affected_range r
        join vuln.affected a on a.id = r.affected_id join vuln.vulnerability v on v.id = a.vuln_id
        where v.code = 'CVE-2099-1004' order by 1""") == [("1.0", True), ("2.0", False)]  # fmt: skip
    with psycopg.connect(database) as conn:
        conn.execute(b"""insert into vuln.package (ecosystem, namespace, name, purl_base, scheme)
                         values ('cpe', 'example', 'gadget', 'pkg:cpe/example/gadget', 'generic')""")  # fmt: skip
        conn.execute(b"""insert into vuln.package_version (package_id, version, key_rev)
                         select p.id, v, 0 from vuln.package p, unnest('{0.9,1.0,1.0.1,1.4,1.5,2.0,2.5}'::text[]) v
                         where p.purl_base = 'pkg:cpe/example/gadget'""")  # fmt: skip
        conn.execute(b"select vuln.start_match()")
        conn.execute(b"select vuln.run_match(false)")
    found = rows(database, """
        select pv.version from vuln.version_match m
        join vuln.package_version pv on pv.id = m.package_version_id
        join vuln.vulnerability v on v.id = m.vuln_id
        where v.code = 'CVE-2099-1004' and m.result = 'affected' and not m.exact order by 1""")  # fmt: skip
    assert [str(f[0]) for f in found] == ["1.0.1", "1.4", "2.0", "2.5"]


# --- Feeds that disagree: NVD over OSV for the record, OSV while NVD has no CVSS ------------------------------------


def test_the_record_comes_from_nvd_and_an_osv_only_advisory_keeps_its_own(database: str, tmp_path: Path) -> None:
    assert do_import(database, feeds.FolderMirror(DATA), "osv-maven")["state"] == "done"
    osv_summary = record(database, "CVE-2021-45046")["summary"]
    root = nvd_mirror(tmp_path)
    import_nvd(database, root)
    log4shell = record(database, "CVE-2021-44228")
    assert str(log4shell["summary"]).startswith("Apache Log4j2") and log4shell["record_feed"] == "nvd"
    assert log4shell["cvss_feed"] == "nvd"
    # An advisory that only OSV knows keeps its own record.
    other = record(database, "CVE-2021-45046")
    assert other["summary"] == osv_summary and other["record_feed"] == "osv-maven"
    # OSV statements stay: each feed keeps its own.
    assert scalar(database, """
        select count(distinct a.feed) from vuln.affected a join vuln.vulnerability v on v.id = a.vuln_id
        where v.code = 'CVE-2021-44228'""") == 2  # fmt: skip

    # A new OSV advisory for a CVE that NVD has with no metric yet: OSV gives the CVSS, NVD keeps the summary.
    add_window(root)
    import_nvd(database, root)
    osv = publish(tmp_path / "osv", "osv-pypi", [
        advisory("GHSA-test-nvd-0001", "PyPI", "example-widget", [{"introduced": "0"}, {"fixed": "4.1"}],
                 "CVE-2099-1005"),
        advisory("GHSA-test-nvd-0002", "PyPI", "example-other", [{"introduced": "0"}], "CVE-2021-44228"),
    ])  # fmt: skip
    assert do_import(database, feeds.FolderMirror(osv), "osv-pypi")["state"] == "done"
    fresh = record(database, "CVE-2099-1005")
    assert fresh["summary"] == "A new test record, awaiting analysis: NVD has no metric yet."
    assert (fresh["cvss_score"], fresh["cvss_feed"], fresh["record_feed"]) == (9.8, "osv-pypi", "nvd")
    # An OSV advisory never writes over what NVD wrote.
    again = record(database, "CVE-2021-44228")
    assert again["summary"] == log4shell["summary"] and again["cvss_vector"] == log4shell["cvss_vector"]


# --- Items with a CPE or purl identifier, matched by CPE -------------------------------------------------------------


def test_a_software_item_with_a_cpe_identifier_is_matched_and_marked_less_exact(database: str, tmp_path: Path) -> None:
    root = nvd_mirror(tmp_path)
    import_nvd(database, root)
    assert do_import(database, feeds.FolderMirror(DATA), "osv-maven")["state"] == "done"

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        web = await new_ci(api, "software", "httpd-a", org, cpe=HTTPD_2_4_49)
        by_attr = await new_ci(api, "software", "httpd-b", org, cpe="cpe:2.3:a:apache:http_server:*:*:*:*:*:*:*:*")
        no_version = await new_ci(api, "software", "httpd-c", org, cpe="cpe:/a:apache:http_server")
        lib = await new_ci(api, "software", "log4j-d", org,
                           purl="pkg:maven/org.apache.logging.log4j/log4j-core@2.14.1")  # fmt: skip
        ok(
            await api(
                "PATCH", f"/cis/{by_attr}", body={"attrs": {"version": "2.4.48"}, "row_version": 1}, headers=ACTOR
            )
        )
        match_now(database)
        assert await process(database) >= 1

        found = await vulns(api, web)
        exposure = by_code(found)["CVE-2021-41773"]
        assert exposure["exact"] is False and exposure["to_check"] is False
        reason = as_dict(exposure["reasons"][0])  # type: ignore[index]
        assert reason == {"purl": "pkg:cpe/apache/http_server", "version": "2.4.49", "result": "affected",
                          "feed": "nvd", "fixed_version": None, "exact": False, "list_id": None, "source": "identifier",
                          "source_label": "CPE identifier of the item"}  # fmt: skip
        assert {as_dict(f)["code"] for f in found["feeds"]} >= {"nvd"}  # type: ignore[union-attr]
        assert "CVE-2021-41773" not in codes(await vulns(api, by_attr))  # 2.4.48: not affected
        unknown = by_code(await vulns(api, no_version))["CVE-2021-41773"]
        assert unknown["to_check"] is True and unknown["exact"] is False
        # A purl identifier is a list of one too, matched exactly by OSV (and by NVD only through a CPE).
        log4j = by_code(await vulns(api, lib))["CVE-2021-44228"]
        assert log4j["exact"] is True and {as_dict(r)["feed"] for r in log4j["reasons"]} == {"osv-maven"}  # type: ignore[union-attr]

        # The status filter `exact` leaves the less exact matches out.
        listed = ok(await api("GET", "/vulnerabilities"))
        assert {"CVE-2021-41773", "CVE-2021-44228"} <= {as_dict(i)["code"] for i in listed["items"]}  # type: ignore[union-attr]
        exact = ok(await api("GET", "/vulnerabilities?status=exact"))
        exact_codes = {as_dict(i)["code"] for i in exact["items"]}  # type: ignore[union-attr]
        assert "CVE-2021-44228" in exact_codes and "CVE-2021-41773" not in exact_codes
        detail = ok(await api("GET", "/vulnerabilities/detail?id=CVE-2021-41773"))
        assert {(as_dict(s)["cpe_vendor"], as_dict(s)["cpe_product"]) for s in detail["statements"]} == {  # type: ignore[union-attr]
            ("apache", "http_server")
        }
        page = ok(await api("GET", "/vulnerabilities/exposed?id=CVE-2021-41773&status=exact"))
        assert page["total"] == 0

        # The window adds 2.4.50; the attribute moves to it: the item is exposed now.
        add_window(root)
        assert (await feed_import(database, root, "nvd"))["state"] == "done"
        ok(
            await api(
                "PATCH", f"/cis/{by_attr}", body={"attrs": {"version": "2.4.50"}, "row_version": 2}, headers=ACTOR
            )
        )
        match_now(database)
        await process(database)
        assert "CVE-2021-41773" in codes(await vulns(api, by_attr))

        # The identifier removed: the exposure is closed (no list and no identifier any more).
        idents = (await api("GET", f"/cis/{web}/identifiers")).body
        assert isinstance(idents, list)
        cpe_id = next(as_dict(i)["id"] for i in idents if as_dict(i)["kind"] == "cpe")
        reply = await api("DELETE", f"/cis/{web}/identifiers/{cpe_id}", headers=ACTOR)
        assert reply.status in (200, 204), reply.body
        match_now(database)
        await process(database)
        closed = by_code(await vulns(api, web, "state=closed"))["CVE-2021-41773"]
        assert closed["close_reason"] == "list_gone"
        assert scalar(database, "select count(*) from vuln.ci_package where ci_id = %s", web) == 0

        # The full run (the weekly check) finds nothing to change.
        full = as_dict(scalar(database, "select vuln.run_match(true)"))
        assert (full["versions_changed"], full["opened"], full["closed"], full["updated"]) == (0, 0, 0, 0)

    run(Settings(database_url=database), scenario)


# --- SBOM components with a CPE --------------------------------------------------------------------------------------


def test_sbom_components_with_a_cpe_are_matched_by_cpe(database: str, tmp_path: Path) -> None:
    import_nvd(database, nvd_mirror(tmp_path))

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        app = await new_ci(api, "application", "portal", org)
        doc = bom([
            comp("httpd", None, "2.4.49", cpe=HTTPD_2_4_49),
            comp("log4j-core", "pkg:maven/org.apache.logging.log4j/log4j-core@2.14.1", "2.14.1",
                 cpe="cpe:2.3:a:apache:log4j:2.14.1:*:*:*:*:*:*:*"),
            comp("no-id", None, "1.0"),
        ])  # fmt: skip
        await upload(api, app, doc)
        assert scalar(database, "select unidentified_count from vuln.software_list where subject_ci_id = %s", app) == 1
        assert rows(
            database,
            """
            select purl_base, cpe_vendor, cpe_product from vuln.package
            where purl_base in ('pkg:cpe/apache/http_server', 'pkg:maven/org.apache.logging.log4j/log4j-core')
            order by 1""",
        ) == [  # fmt: skip
            ("pkg:cpe/apache/http_server", "apache", "http_server"),
            ("pkg:maven/org.apache.logging.log4j/log4j-core", "apache", "log4j"),
        ]
        await process(database)
        found = by_code(await vulns(api, app))
        assert found["CVE-2021-41773"]["exact"] is False
        log4j = found["CVE-2021-44228"]
        assert log4j["exact"] is False and {as_dict(r)["feed"] for r in log4j["reasons"]} == {"nvd"}  # type: ignore[union-attr]
        # The version of log4j-core in the generic scheme is in 2.13.0 to 2.15.0 of NVD: affected, less exact.
        assert {as_dict(r)["result"] for r in log4j["reasons"]} == {"affected"}  # type: ignore[union-attr]

        # Another SBOM gives the package another CPE: the first one stays.
        other = await new_ci(api, "application", "portal-2", org)
        await upload(api, other, bom([comp("log4j-core", "pkg:maven/org.apache.logging.log4j/log4j-core@2.17.1",
                                           "2.17.1", cpe="cpe:2.3:a:other:thing:2.17.1:*:*:*:*:*:*:*")]))  # fmt: skip
        assert (
            scalar(
                database,
                """select cpe_vendor from vuln.package
                                   where purl_base = 'pkg:maven/org.apache.logging.log4j/log4j-core'""",
            )
            == "apache"
        )

    run(Settings(database_url=database), scenario)


def test_a_scoped_caller_never_changes_the_cpe_of_a_package_and_reads_ci_package_by_organization(database: str) -> None:
    with psycopg.connect(database) as conn:
        conn.execute(b"""insert into vuln.package (ecosystem, namespace, name, purl_base, scheme)
                         values ('cpe', 'Apache', 'Http_Server', 'pkg:cpe/Apache/Http_Server', 'generic'),
                                ('maven', 'g', 'a', 'pkg:maven/g/a', 'maven')""")  # fmt: skip
        assert conn.execute(b"""select cpe_vendor, cpe_product from vuln.package
                                where purl_base = 'pkg:cpe/Apache/Http_Server'""").fetchone() == (
            "apache",
            "http_server",
        )
        conn.execute(b"update vuln.package set cpe_vendor = 'a', cpe_product = 'b' where purl_base = 'pkg:maven/g/a'")
        conn.execute(b"set local role cairn_scoped")
        changed = conn.execute(b"update vuln.package set cpe_vendor = 'x', cpe_product = 'y' returning id").fetchall()
        assert changed == []
        conn.rollback()
    # A package with no CPE product gets vendor and product together, or nothing.
    with psycopg.connect(database) as conn:
        conn.execute(b"insert into vuln.package (ecosystem, namespace, name, purl_base, scheme) "
                     b"values ('maven', 'g', 'b', 'pkg:maven/g/b', 'maven')")  # fmt: skip
        conn.execute(b"set local role cairn_scoped")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(b"update vuln.package set cpe_product = 'y' where purl_base = 'pkg:maven/g/b'")
        conn.rollback()
    assert scalar(database, "select relrowsecurity from pg_class where oid = 'vuln.ci_package'::regclass") is True
    found = rows(database, """select policyname, cmd, roles::text from pg_policies
                              where schemaname = 'vuln' and tablename = 'ci_package'""")  # fmt: skip
    assert found == [("ci_package_read", "SELECT", "{cairn_scoped}")]
    assert scalar(database, "select has_table_privilege('cairn_scoped', 'vuln.ci_package', 'INSERT')") is False


# --- The NVD reader does not trust the files -------------------------------------------------------------------------


def test_the_reader_of_nvd_files_counts_what_it_cannot_read(database: str, tmp_path: Path) -> None:
    root = tmp_path / "mirror"
    (root / "nvd").mkdir(parents=True)
    bad_doc = {"id": "CVE-2099-2000", "lastModified": "not a time"}
    no_id = {"id": "GHSA-xxxx", "lastModified": "2026-12-01T00:00:00.000"}
    page = {"vulnerabilities": [{"cve": bad_doc}, {"cve": no_id}, {"cve": "text"}, 5]}
    (root / "nvd" / "page-1.json").write_text(json.dumps(page))
    (root / "nvd" / "page-2.json.gz").write_bytes(feeds.gzip_bytes(b"[1, 2]"))
    (root / "nvd" / "page-3.json").write_bytes(b'{"vulnerabilities": [NaN]}')
    mirror.index(root / "nvd", "2026-12-12T00:00:00Z")
    found = import_nvd(database, root)
    assert found["failed"] == 6 and found["new"] == 0, found
    problems = as_dict(scalar(database, "select vuln.imports_json('nvd', 1) -> 0"))["problems"]
    texts = {(as_dict(p)["key"], as_dict(p)["problem"]) for p in problems}  # type: ignore[union-attr]
    assert ("CVE-2099-2000", "the record has no last modified time that can be read") in texts
    assert ("GHSA-xxxx", "the record has no CVE id that can be read") in texts
    assert ("page-2.json.gz", "the file is not a list of NVD records (`vulnerabilities`)") in texts
    assert any(k == "page-3.json" and str(p).startswith("the file cannot be read") for k, p in texts)

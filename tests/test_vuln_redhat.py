"""The Red Hat CSAF VEX feed and RPM versions (phase 5 step 8, roadmap 5.2 part 3, ADR 0046, migration 0050).

- A test set of RPM versions (epoch, `~`, `^`, release) orders as rpm does; a version that gives no epoch takes the
  epoch of the bound it is compared with.
- The sample documents of tests/data/vuln/redhat-vex load one statement per rpm name and product stream (not per
  architecture): `fixed` gives "before the fixed version", `known_affected` "every version", `under_investigation`
  "to check", `known_not_affected` "not affected"; the advisories that deliver the fixes are kept. Streams not in the
  options of the feed are not loaded. The same import again writes nothing.
- A RHEL 9 package below the fixed version is exposed; at or above it, not, even when NVD's range says otherwise:
  for an rpm of Red Hat only the Red Hat feed counts.
- "Not affected" by Red Hat gives no exposure and is shown on the CVE page.
- A document Red Hat deleted is withdrawn; documents that cannot be read are counted, and the others load.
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
from test_recon_match import new_ci, new_org, ok, process, scalar
from test_vuln_feeds import DATA, do_import, rows
from test_vuln_match import by_code, codes, vulns
from test_vuln_packages import assert_order
from test_vuln_software import bom, comp, upload

OPENSSL = "CVE-2023-0286"
TEST_CVE = "CVE-2099-3000"
OPENSSL_CPE = "cpe:2.3:a:openssl:openssl:3.0.1:*:*:*:*:*:*:*"


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"vuln_redhat_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    with psycopg.connect(url) as conn:
        conn.execute(b"update vuln.feed set enabled = true where code in ('redhat-vex', 'nvd')")
    yield url


def import_redhat(url: str, root: Path = DATA) -> dict[str, object]:
    found = do_import(url, feeds.FolderMirror(root), "redhat-vex")
    assert found["state"] == "done", found
    return found


def statements(url: str, code: str) -> dict[tuple[object, ...], list[tuple[object, ...]]]:
    """The Red Hat statements of one CVE: per (name, stream, status), its ranges (introduced, fixed, readable)."""
    found: dict[tuple[object, ...], list[tuple[object, ...]]] = {}
    for name, stream, status, scheme, introduced, fixed, readable in rows(url, """
            select a.name, a.distro, a.status, a.scheme, r.introduced, r.fixed, r.readable
            from vuln.affected a
            join vuln.vulnerability v on v.id = a.vuln_id
            left join vuln.affected_range r on r.affected_id = a.id
            where v.code = %s and a.feed = 'redhat-vex' and a.ecosystem = 'rpm' and a.namespace = 'redhat'
            order by 1, 2, 3, 6 nulls first""", code):  # fmt: skip
        assert scheme == "rpm"
        ranges = found.setdefault((name, stream, status), [])
        if readable is not None:
            ranges.append((introduced, fixed, readable))
    return found


def writes(url: str) -> list[tuple[object, ...]]:
    """What the tables of the feeds hold, with the transaction of each row: a write changes it."""
    return rows(url, """
        select 'v', count(*), coalesce(sum(xmin::text::bigint), 0) from vuln.vulnerability
        union all select 'd', count(*), coalesce(sum(xmin::text::bigint), 0) from vuln.feed_doc
        union all select 'a', count(*), coalesce(sum(xmin::text::bigint), 0) from vuln.affected
        union all select 'r', count(*), coalesce(sum(xmin::text::bigint), 0) from vuln.affected_range
        union all select 'p', count(*), coalesce(sum(xmin::text::bigint), 0) from vuln.patch
        union all select 'f', count(*), coalesce(sum(xmin::text::bigint), 0) from vuln.patch_fix""")  # fmt: skip


def nvd_openssl(root: Path) -> Path:
    """A mirror folder `nvd` with one NVD record: CVE-2023-0286 for openssl from 3.0.0 to before 3.0.8."""
    folder = root / "nvd"
    folder.mkdir(parents=True, exist_ok=True)
    record = {
        "id": OPENSSL, "lastModified": "2026-11-21T00:00:00.000", "vulnStatus": "Analyzed",
        "published": "2023-02-08T20:15:23.973",
        "descriptions": [{"lang": "en", "value": "There is a type confusion vulnerability (NVD)."}],
        "metrics": {"cvssMetricV31": [{"type": "Primary", "cvssData": {
            "version": "3.1", "vectorString": "CVSS:3.1/AV:N/AC:H/PR:N/UI:N/S:U/C:H/I:N/A:H", "baseScore": 7.4}}]},
        "configurations": [{"nodes": [{"operator": "OR", "negate": False, "cpeMatch": [
            {"vulnerable": True, "criteria": "cpe:2.3:a:openssl:openssl:*:*:*:*:*:*:*:*",
             "versionStartIncluding": "3.0.0", "versionEndExcluding": "3.0.8"}]}]}],
    }  # fmt: skip
    (folder / "nvd-page-1.json").write_text(json.dumps({"vulnerabilities": [{"cve": record}]}))
    mirror.index(folder, "2026-12-10T06:00:00Z")
    return root


def rpm(
    name: str, version: str, distro: str | None = "rhel-9.1", epoch: str | None = "1", **extra: object
) -> dict[str, object]:
    qualifiers = "arch=x86_64" + (f"&epoch={epoch}" if epoch else "") + (f"&distro={distro}" if distro else "")
    return comp(name, f"pkg:rpm/redhat/{name}@{version}?{qualifiers}", version, **extra)


# --- RPM versions -----------------------------------------------------------------------------------------------------

RHEL_VERSIONS = [
    ["1.1.1k-7.el8_6"],
    ["1.1.1k-9.el8_7"],
    ["3.0.1-43.el9_0"],
    ["3.0.1-47.el9_1"],
    ["3.0.1-47.el9_1.1"],
    ["3.0.7-6.el9_2"],
    ["3.0.7~beta1-1.el9"],  # a tilde before everything: below 3.0.7-anything
    ["3.0.7-24.el9"],
    ["3.0.7-27.el9", "3.0.7-27_el9"],  # separators only separate
    ["3.0.7-27.el9.0"],  # one more part is higher
    ["3.0.7^20230101git1-1.el9"],  # a caret after the end, below 3.0.7.x and 3.0.8
    ["3.0.7.1-1.el9"],
    ["3.0.8-1.el9"],
    ["0:3.0.9-1.el9", "3.0.9-1.el9"],
    ["1:1.0-1.el9"],  # any epoch 1 is above every epoch 0
    ["1:3.0.1-47.el9_1"],
    ["1:3.0.7-27.el9"],
    ["2:0.1-1"],
]


def test_rpm_versions_order_as_rpm_does(database: str) -> None:
    order = [g for g in RHEL_VERSIONS if not g[0].startswith("3.0.7~")]
    assert_order(database, "rpm", order)
    # The tilde: 3.0.7~beta1 is below every 3.0.7 release and above 3.0.6.
    assert_order(database, "rpm", [["3.0.6-1.el9"], ["3.0.7~beta1-1.el9"], ["3.0.7-1"], ["3.0.7^a-1"], ["3.0.7a-1"]])


def test_a_version_without_epoch_takes_the_epoch_of_the_bound(database: str) -> None:
    with psycopg.connect(database) as conn:
        found = conn.execute(b"""
            select vuln.rpm_epoch('1:3.0.7-27.el9'), vuln.rpm_epoch('0:3.0.7-27.el9'), vuln.rpm_epoch('3.0.7-27.el9'),
                   vuln.rpm_release_stream('3.0.7-27.el9_3'), vuln.rpm_release_stream('1:3.0.7-27.el9'),
                   vuln.rpm_release_stream('18.17.1-1.module+el8.6.0+19729+5bd3a4ff'),
                   vuln.rpm_release_stream('5.14.0-70.13.1.el10'), vuln.rpm_release_stream('2.4.1-3.fc39'),
                   vuln.rpm_release_stream('el9-1')""").fetchone()  # fmt: skip
    assert found == ("1", None, None, "rhel-9", "rhel-9", "rhel-8", "rhel-10", None, None)


def test_product_streams_of_red_hat_and_of_packages(database: str) -> None:
    with psycopg.connect(database) as conn:
        streams = conn.execute(b"""
            select vuln.redhat_stream(c) from unnest(array[
                'cpe:/o:redhat:enterprise_linux:9::baseos', 'cpe:/a:redhat:enterprise_linux:8::appstream',
                'cpe:/o:redhat:enterprise_linux:9', 'cpe:/a:redhat:rhel_eus:9.2::appstream',
                'cpe:/a:redhat:rhel_e4s:8.6::appstream', 'cpe:/a:redhat:openshift:4.14::el9',
                'cpe:2.3:o:redhat:enterprise_linux:10.0:*:*:*:*:*:*:*', 'cpe:/a:other:enterprise_linux:9',
                'cpe:/o:redhat:enterprise_linux', 'not a cpe', 'cpe:/a:redhat:rhel_sap:8.4::appstream'])
                with ordinality u(c, o) order by o""").fetchall()  # fmt: skip
        assert [s[0] for s in streams] == ["rhel-9", "rhel-8", "rhel-9", "rhel-9.2-eus", "rhel-8.6-e4s",
                                           "openshift-4.14", "rhel-10", None, None, None, "rhel_sap-8.4"]  # fmt: skip
        packages = conn.execute(b"""
            select vuln.package_stream(e, n, d) from (values
                ('rpm', 'redhat', 'rhel-9'), ('rpm', 'redhat', 'rhel-9.4'), ('rpm', 'redhat', 'redhat-9.4'),
                ('rpm', 'redhat', 'el9'), ('rpm', 'redhat', 'rhel-9.2-eus'), ('rpm', 'redhat', ''),
                ('rpm', 'fedora', 'fedora-39'), ('rpm', 'centos', 'el9'), ('maven', 'g', '')
            ) x(e, n, d)""").fetchall()  # fmt: skip
        assert [p[0] for p in packages] == ["rhel-9", "rhel-9", "rhel-9", "rhel-9", "rhel-9.2-eus", "", "fedora-39",
                                            "el9", ""]  # fmt: skip


# --- The loader -------------------------------------------------------------------------------------------------------


def test_the_sample_documents_load_one_statement_per_rpm_name_and_stream(database: str) -> None:
    first = import_redhat(database)
    assert (first["new"], first["changed"], first["failed"], first["files_applied"]) == (2, 0, 0, 2)

    # openssl: fixed in RHEL 9 and 8; the 8.6 EUS stream and RHEL 7 are not in the options of the feed.
    fixed9, fixed8 = [(None, "1:3.0.1-47.el9_1", True)], [(None, "1:1.1.1k-9.el8_7", True)]
    assert statements(database, OPENSSL) == {
        ("openssl", "rhel-8", "affected"): fixed8,
        ("openssl", "rhel-9", "affected"): fixed9,
        ("openssl-libs", "rhel-8", "affected"): fixed8,
        ("openssl-libs", "rhel-9", "affected"): fixed9,
    }
    # The test document: no fix, not affected, under investigation, and a fix in RHEL 8; the container image (not an
    # rpm) is left out.
    assert statements(database, TEST_CVE) == {
        ("example-lib", "rhel-8", "affected"): [(None, "2.4.1-3.el8_9", True)],
        ("example-lib", "rhel-9", "affected"): [(None, None, True)],
        ("example-new", "rhel-9", "affected"): [],
        ("example-tool", "rhel-9", "not_affected"): [],
    }
    assert scalar(database, "select count(*) from vuln.affected where feed = 'redhat-vex' and ecosystem <> 'rpm'") == 0

    # The record: summary, date, CVSS, links; the severity of Red Hat when there is no CVSS score.
    openssl = as_dict(scalar(database, "select to_jsonb(v) from vuln.vulnerability v where code = %s", OPENSSL))
    assert str(openssl["summary"]).startswith("A type confusion vulnerability was found in OpenSSL")
    assert (openssl["cvss_score"], openssl["severity"], openssl["record_feed"], openssl["cvss_feed"]) == (
        7.4, "high", "redhat-vex", "redhat-vex")  # fmt: skip
    assert {"type": "external", "url": "https://bugzilla.redhat.com/show_bug.cgi?id=2164440"} in openssl["links"]  # type: ignore[operator]
    test = as_dict(scalar(database, "select to_jsonb(v) from vuln.vulnerability v where code = %s", TEST_CVE))
    assert (test["cvss_score"], test["severity"], test["cvss_feed"]) == (None, "medium", None)

    # The advisories that deliver the fixes, linked to the statements and versions (not the EUS one: not loaded).
    assert rows(database, """
        select p.code, p.url, p.released::date::text, a.name, a.distro, f.fixed_version
        from vuln.patch p join vuln.patch_fix f on f.patch_id = p.id join vuln.affected a on a.id = f.affected_id
        order by 1, 4""") == [  # fmt: skip
        ("RHBA-2099:0001", "https://access.redhat.com/errata/RHBA-2099:0001", "2026-11-20", "example-lib", "rhel-8",
         "2.4.1-3.el8_9"),
        ("RHSA-2023:0946", "https://access.redhat.com/errata/RHSA-2023:0946", "2023-02-28", "openssl", "rhel-9",
         "1:3.0.1-47.el9_1"),
        ("RHSA-2023:0946", "https://access.redhat.com/errata/RHSA-2023:0946", "2023-02-28", "openssl-libs", "rhel-9",
         "1:3.0.1-47.el9_1"),
        ("RHSA-2023:1405", "https://access.redhat.com/errata/RHSA-2023:1405", "2023-03-21", "openssl", "rhel-8",
         "1:1.1.1k-9.el8_7"),
        ("RHSA-2023:1405", "https://access.redhat.com/errata/RHSA-2023:1405", "2023-03-21", "openssl-libs", "rhel-8",
         "1:1.1.1k-9.el8_7"),
    ]  # fmt: skip

    # The same import again writes nothing; the same files again (forgotten) change nothing either.
    before = writes(database)
    again = import_redhat(database)
    assert again["files_applied"] == 0 and writes(database) == before
    with psycopg.connect(database) as conn:
        conn.execute(b"delete from vuln.feed_file where feed = 'redhat-vex'")
    same = import_redhat(database)
    assert (same["unchanged"], same["changed"], same["files_applied"]) == (2, 0, 2) and writes(database) == before


def test_streams_not_in_the_options_are_not_loaded_and_a_new_option_loads_them(database: str) -> None:
    with psycopg.connect(database) as conn:
        conn.execute(b"""update vuln.feed set options = '{"streams": ["rhel-8.6-eus", "rhel-7", "bad stream!"]}'
                         where code = 'redhat-vex'""")  # fmt: skip
    import_redhat(database)
    assert statements(database, OPENSSL) == {
        ("openssl", "rhel-7", "not_affected"): [],
        ("openssl", "rhel-8.6-eus", "affected"): [(None, "1:1.1.1k-8.el8_6", True)],
        ("openssl-libs", "rhel-8.6-eus", "affected"): [(None, "1:1.1.1k-8.el8_6", True)],
    }
    assert statements(database, TEST_CVE) == {}
    assert rows(database, "select code from vuln.patch order by 1") == [("RHSA-2023:1199",)]

    # Back to RHEL 9 only: the files applied again (forgotten by hand) change every document, since the streams are
    # part of the hash.
    with psycopg.connect(database) as conn:
        conn.execute(b"""update vuln.feed set options = '{"streams": ["rhel-9"]}' where code = 'redhat-vex'""")
        conn.execute(b"delete from vuln.feed_file where feed = 'redhat-vex'")
    again = import_redhat(database)
    assert (again["changed"], again["unchanged"]) == (2, 0)
    assert {k[1] for k in statements(database, OPENSSL)} == {"rhel-9"}


def test_a_document_red_hat_deleted_is_withdrawn(database: str, tmp_path: Path) -> None:
    root = tmp_path / "mirror"
    shutil.copytree(DATA / "redhat-vex", root / "redhat-vex")
    import_redhat(database, root)
    gone = {"cairn_deleted": {"id": TEST_CVE, "time": "2026-12-01T00:00:00+00:00"}}
    (root / "redhat-vex" / "cve-2099-3000-deleted.json").write_text(json.dumps(gone))
    mirror.index(root / "redhat-vex", "2026-12-11T06:00:00Z")
    found = import_redhat(database, root)
    assert (found["withdrawn"], found["files_applied"]) == (1, 1)
    assert statements(database, TEST_CVE) == {}
    assert scalar(database, "select withdrawn from vuln.vulnerability where code = %s", TEST_CVE) is True
    assert scalar(database, "select withdrawn from vuln.vulnerability where code = %s", OPENSSL) is False


def test_documents_that_cannot_be_read_are_counted_and_the_others_load(database: str, tmp_path: Path) -> None:
    root = tmp_path / "mirror"
    folder = root / "redhat-vex"
    folder.mkdir(parents=True)
    good = json.loads((DATA / "redhat-vex" / "cve-2099-3000.json").read_text())
    odd = json.loads(json.dumps(good))
    odd["document"]["tracking"]["id"] = "CVE-2099-3001"
    # Fields of the wrong type and products that cannot be read are ignored.
    odd["product_tree"]["relationships"].append({"full_product_name": 5, "product_reference": ["x"]})
    odd["product_tree"]["branches"].append("a branch that is a text")
    odd["product_tree"]["branches"][0]["branches"][0]["branches"][0]["product"]["product_identification_helper"] = {
        "cpe": 12
    }
    odd["vulnerabilities"][0]["product_status"]["fixed"] = "not a list"
    odd["vulnerabilities"][0]["scores"] = [{"cvss_v3": {"vectorString": "CVSS:3.1/AV:X"}}]
    odd["vulnerabilities"][0]["remediations"].append({"category": "vendor_fix", "url": "javascript:RHSA-2099:2",
                                                      "product_ids": ["x"]})  # fmt: skip
    no_id = json.loads(json.dumps(good))
    no_id["document"]["tracking"]["id"] = "not a CVE"
    no_date = json.loads(json.dumps(good))
    no_date["document"]["tracking"]["id"] = "CVE-2099-3002"
    no_date["document"]["tracking"]["current_release_date"] = "yesterday"
    (folder / "odd.json").write_text(json.dumps(odd))
    (folder / "no-id.json").write_text(json.dumps(no_id))
    (folder / "no-date.json").write_text(json.dumps(no_date))
    (folder / "list.json").write_text("[1, 2]")
    (folder / "broken.json").write_bytes(b'{"document": NaN}')
    (folder / "bad.txt").write_text("hello")
    mirror.index(folder, "2026-12-12T00:00:00Z")
    found = import_redhat(database, root)
    assert (found["new"], found["failed"]) == (1, 5), found
    problems = as_dict(scalar(database, "select vuln.imports_json('redhat-vex', 1) -> 0"))["problems"]
    texts = {(as_dict(p)["key"], as_dict(p)["problem"]) for p in problems}  # type: ignore[union-attr]
    assert ("not a CVE", "the document has no CVE id that can be read") in texts
    assert ("CVE-2099-3002", "the document has no release date that can be read") in texts
    assert ("list.json", "the document is not a JSON object") in texts
    assert any(k == "broken.json" and str(p).startswith("the document cannot be read") for k, p in texts)
    assert ("bad.txt", "the file is not a .json or .zip file of Red Hat CSAF VEX documents") in texts
    # The odd document loads what it can: RHEL 9 is no longer a stream (its CPE is not a text), RHEL 8 has no fix.
    assert statements(database, "CVE-2099-3001") == {}
    assert scalar(database, "select cvss_score from vuln.vulnerability where code = 'CVE-2099-3001'") is None
    assert scalar(database, "select count(*) from vuln.patch") == 0


def test_patches_have_row_level_security_and_scoped_callers_only_read_them(database: str) -> None:
    import_redhat(database)
    for table in ("patch", "patch_fix"):
        assert scalar(database, "select relrowsecurity from pg_class where oid = %s::regclass", f"vuln.{table}") is True
        assert scalar(database, "select has_table_privilege('cairn_scoped', %s, 'INSERT')", f"vuln.{table}") is False
    with psycopg.connect(database) as conn:
        conn.execute(b"set local role cairn_scoped")
        assert conn.execute(b"select count(*) from vuln.patch").fetchone() == (3,)
        conn.rollback()
    # No function of this step is SECURITY DEFINER.
    assert scalar(database, """
        select count(*) from pg_proc p join pg_namespace n on n.oid = p.pronamespace
        where n.nspname = 'vuln' and p.prosecdef""") == 0  # fmt: skip


# --- Matching: only the vendor feed counts for its packages -----------------------------------------------------------


def test_a_rhel_9_package_below_the_fix_is_exposed_and_at_it_not_even_when_nvd_says_otherwise(
    database: str, tmp_path: Path
) -> None:
    import_redhat(database)
    assert do_import(database, feeds.FolderMirror(nvd_openssl(tmp_path / "mirror")), "nvd")["state"] == "done"
    # NVD writes over the record of Red Hat; its statements stay its own.
    assert scalar(database, "select record_feed from vuln.vulnerability where code = %s", OPENSSL) == "nvd"

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        old = await new_ci(api, "application", "host-old", org)
        fixed = await new_ci(api, "application", "host-fixed", org)
        newer = await new_ci(api, "application", "host-newer", org)
        no_epoch = await new_ci(api, "application", "host-no-epoch", org)
        no_distro = await new_ci(api, "application", "host-no-distro", org)
        other = await new_ci(api, "application", "not-red-hat", org)
        await upload(api, old, bom([rpm("openssl-libs", "3.0.1-43.el9_0", "rhel-9.0", cpe=OPENSSL_CPE)]))
        await upload(api, fixed, bom([rpm("openssl-libs", "3.0.1-47.el9_1", cpe=OPENSSL_CPE)]))
        await upload(api, newer, bom([rpm("openssl-libs", "3.0.7-27.el9", "rhel-9.4", cpe=OPENSSL_CPE)]))
        await upload(api, no_epoch, bom([rpm("openssl-libs", "3.0.1-47.el9_1", epoch=None)]))
        await upload(api, no_distro, bom([rpm("openssl", "3.0.1-46.el9_0", distro=None)]))
        # Not an rpm of Red Hat: NVD counts, through the CPE name of the component.
        await upload(api, other, bom([comp("openssl", "pkg:generic/openssl@3.0.1", "3.0.1", cpe=OPENSSL_CPE)]))
        assert await process(database) >= 1

        exposure = by_code(await vulns(api, old))[OPENSSL]
        assert exposure["exact"] is True and exposure["to_check"] is False
        assert exposure["reasons"] == [{
            "purl": "pkg:rpm/redhat/openssl-libs?distro=rhel-9.0", "version": "1:3.0.1-43.el9_0", "result": "affected",
            "feed": "redhat-vex", "fixed_version": "1:3.0.1-47.el9_1", "exact": True,
            "list_id": as_dict(exposure["reasons"][0])["list_id"], "source": "sbom-upload",  # type: ignore[index]
            "source_label": as_dict(exposure["reasons"][0])["source_label"],  # type: ignore[index]
        }]  # fmt: skip
        # At the fixed version and above: no exposure, though the range of NVD (3.0.0 to 3.0.8) holds 3.0.1 and 3.0.7.
        assert OPENSSL not in codes(await vulns(api, fixed))
        assert OPENSSL not in codes(await vulns(api, newer))
        # No epoch given: the epoch of the fixed version is taken; at the fixed version, not exposed.
        assert OPENSSL not in codes(await vulns(api, no_epoch))
        # No distro: the stream its release names (el9), below the fix: exposed.
        assert {as_dict(r)["fixed_version"] for r in by_code(await vulns(api, no_distro))[OPENSSL]["reasons"]} == {  # type: ignore[union-attr]
            "1:3.0.1-47.el9_1"
        }
        # A package that is not of Red Hat with the same CPE name: NVD says it is affected (less exact).
        nvd = by_code(await vulns(api, other))[OPENSSL]
        assert nvd["exact"] is False and {as_dict(r)["feed"] for r in nvd["reasons"]} == {"nvd"}  # type: ignore[union-attr]

        # The fix is installed on the old host: its exposure is closed as fixed.
        await upload(api, old, bom([rpm("openssl-libs", "3.0.1-47.el9_1", "rhel-9.1", cpe=OPENSSL_CPE)]))
        await process(database)
        closed = by_code(await vulns(api, old, "state=closed"))[OPENSSL]
        assert closed["close_reason"] == "fixed"

        # The full run (the weekly check) finds nothing to change.
        full = as_dict(scalar(database, "select vuln.run_match(true)"))
        assert (full["versions_changed"], full["opened"], full["closed"], full["updated"]) == (0, 0, 0, 0)

    run(Settings(database_url=database), scenario)


def test_not_affected_by_red_hat_gives_no_exposure_and_is_shown_on_the_cve_page(database: str) -> None:
    import_redhat(database)

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        tool = await new_ci(api, "application", "has-example-tool", org)
        lib9 = await new_ci(api, "application", "has-example-lib-9", org)
        new = await new_ci(api, "application", "has-example-new", org)
        lib8_old = await new_ci(api, "application", "has-example-lib-8-old", org)
        lib8_fixed = await new_ci(api, "application", "has-example-lib-8-fixed", org)
        rhel7 = await new_ci(api, "application", "has-openssl-rhel-7", org)
        await upload(api, tool, bom([rpm("example-tool", "1.0-1.el9", "rhel-9", None)]))
        await upload(api, lib9, bom([rpm("example-lib", "2.4.1-5.el9", "rhel-9.3", None)]))
        await upload(api, new, bom([rpm("example-new", "0.9-1.el9", "rhel-9", None)]))
        await upload(api, lib8_old, bom([rpm("example-lib", "2.4.1-2.el8_9", "rhel-8.9", None)]))
        await upload(api, lib8_fixed, bom([rpm("example-lib", "2.4.1-3.el8_9", "rhel-8.9", None)]))
        await upload(api, rhel7, bom([rpm("openssl", "1.0.2k-26.el7_9", "rhel-7", "1")]))
        assert await process(database) >= 1

        # Not affected, says Red Hat: no exposure; the match says so.
        assert TEST_CVE not in codes(await vulns(api, tool))
        assert scalar(database, """
            select m.result from vuln.version_match m
            join vuln.package_version pv on pv.id = m.package_version_id
            join vuln.package p on p.id = pv.package_id
            where p.name = 'example-tool'""") == "not_affected"  # fmt: skip
        # Affected with no fix: every version; under investigation: to check, never safe.
        lib = by_code(await vulns(api, lib9))[TEST_CVE]
        assert lib["to_check"] is False and as_dict(lib["reasons"][0])["fixed_version"] is None  # type: ignore[index]
        assert by_code(await vulns(api, new))[TEST_CVE]["to_check"] is True
        # RHEL 8: below the fix, exposed; at the fix, not.
        assert TEST_CVE in codes(await vulns(api, lib8_old))
        assert TEST_CVE not in codes(await vulns(api, lib8_fixed))
        # RHEL 7 is not a stream of the options: no statement, no exposure.
        assert OPENSSL not in codes(await vulns(api, rhel7))

        detail = ok(await api("GET", f"/vulnerabilities/detail?id={TEST_CVE}"))
        said = {(as_dict(s)["name"], as_dict(s)["distro"], as_dict(s)["status"], as_dict(s)["feed"])
                for s in detail["statements"]}  # type: ignore[union-attr]  # fmt: skip
        assert ("example-tool", "rhel-9", "not_affected", "redhat-vex") in said
        assert ("example-lib", "rhel-8", "affected", "redhat-vex") in said
        assert detail["exposed_items"] == 3
        assert "redhat-vex" in {as_dict(f)["code"] for f in detail["feeds"]}  # type: ignore[union-attr]

    run(Settings(database_url=database), scenario)

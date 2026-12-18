"""Software inventory, step 2: software lists and the SBOM upload (roadmap 5.1, part 2, ADR 0038, migration 0043).

- A CycloneDX 1.4, 1.5, 1.6 and 1.7 file loads; nested components are found; components without purl are not identified.
- A second upload for the same item replaces the first list; an upload of the same file changes nothing.
- A file that is not CycloneDX JSON, or is too large, is refused with a plain message.
- A push source sends an `sbom` record with a hash; the items that hold the hash get the list; a record with no match
  waits in the review queue and creates no item.
- A user without the right or the write scope gets 403. Unit A sees no list or package count of unit B.
- "Below version" finds log4j-core 2.14.1 and not 2.17.1.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import threading
import time
from collections.abc import Iterator
from urllib.parse import quote

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn import migrate
from cairn.config import Settings
from cairn.vuln.sbom import SbomError, read_sbom
from test_auth import Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_recon_match import get_run, new_ci, new_org, ok, process, refused, scalar, send, user
from test_tenancy_rls import assert_no_leak, build

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "sbom test"}
LOG4J = "pkg:maven/org.apache.logging.log4j/log4j-core"
DIGEST = "sha256:" + "ab" * 32


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("vuln-software-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"vuln_software_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


def comp(name: str, purl: str | None = None, version: str | None = None, **extra: object) -> dict[str, object]:
    found: dict[str, object] = {"type": "library", "name": name, **extra}
    if purl is not None:
        found["purl"] = purl
        found["bom-ref"] = purl
    if version is not None:
        found["version"] = version
    return found


def bom(components: list[dict[str, object]], spec: str = "1.6", **extra: object) -> dict[str, object]:
    return {
        "bomFormat": "CycloneDX",
        "specVersion": spec,
        "serialNumber": "urn:uuid:3e671687-395b-41f5-a30f-a58921a69b79",
        "version": 1,
        "metadata": {"component": {"type": "application", "name": "shop", "version": "1.0", "bom-ref": "shop"}},
        "components": components,
        **extra,
    }


def log4j_bom(version: str, spec: str = "1.6") -> dict[str, object]:
    return bom(
        [
            comp("log4j-core", f"{LOG4J}@{version}", version),
            comp("log4j-api", f"pkg:maven/org.apache.logging.log4j/log4j-api@{version}", version),
        ],
        spec,
    )


async def upload(api: Api, ci: str, doc: object, token: str | None = None) -> dict[str, object]:
    body = doc if isinstance(doc, str) else json.dumps(doc)
    return ok(await api("POST", f"/cis/{ci}/sbom", body=body, headers=None if token else ACTOR, token=token))


async def software(api: Api, ci: str, token: str | None = None, query: str = "") -> dict[str, object]:
    return ok(await api("GET", f"/cis/{ci}/software{'?' + query if query else ''}", token=token))


def purls(found: dict[str, object]) -> set[tuple[object, object]]:
    return {(as_dict(i)["purl"], as_dict(i)["version"]) for i in found["items"]}  # type: ignore[union-attr]


# --- AC1: CycloneDX 1.4 to 1.7, nested components, components without purl ----------------------------------------


@pytest.mark.parametrize("spec", ["1.4", "1.5", "1.6", "1.7"])
def test_ac1_a_cyclonedx_file_loads_with_nested_components_and_counts_the_unidentified(
    database: str, spec: str
) -> None:
    doc = bom(
        [
            comp(
                "shop-war",
                "pkg:maven/com.example/shop-war@1.0",
                "1.0",
                components=[
                    comp("log4j-core", f"{LOG4J}@2.14.1", "2.14.1", scope="required",
                         components=[comp("nested-deep", "pkg:npm/%40Scope/Deep@1.2.3")]),
                ],
            ),
            comp("requests", "pkg:pypi/Requests", "2.31.0"),  # the version of the component, the purl has none
            comp("in-house-lib", None, "3"),  # no purl: not identified
            comp("bad-purl", "not a purl", "1"),  # a purl that cannot be read: not identified
        ],
        spec,
        dependencies=[{"ref": "shop", "dependsOn": ["pkg:maven/com.example/shop-war@1.0"]}],
    )  # fmt: skip

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        app = await new_ci(api, "application", "shop", org)
        loaded = await upload(api, app, doc)
        assert loaded["changed"] is True and loaded["source"] == "sbom-upload" and loaded["spec_version"] == spec
        assert loaded["item_count"] == 6 and loaded["unidentified_count"] == 2 and loaded["identified_count"] == 4
        assert loaded["subject_ci_id"] == app and loaded["subject_name"] == "shop"
        found = await software(api, app)
        assert found["total"] == 6
        assert {
            (LOG4J, "2.14.1"),
            ("pkg:npm/%40scope/deep", "1.2.3"),
            ("pkg:pypi/requests", "2.31.0"),
            (None, "3"),
        } <= purls(found)
        by_name = {as_dict(i)["name"]: as_dict(i) for i in found["items"]}  # type: ignore[union-attr]
        assert by_name["in-house-lib"]["identified"] is False
        assert by_name["shop-war"]["direct"] is True and by_name["log4j-core"]["direct"] is False
        assert by_name["log4j-core"]["scope"] == "required"
        # The upload is a run of the source sbom-upload, done at once, whose record holds the file.
        rid = int(str(loaded["run_id"]))
        assert (await get_run(api, rid))["state"] == "done"
        stored = scalar(database, "select payload from recon.source_record where last_seen_run = %s", rid)
        assert as_dict(stored)["specVersion"] == spec
        # A search in the software of the item.
        assert purls(await software(api, app, query="q=log4j")) == {(LOG4J, "2.14.1")}

    run(open_mode(database), scenario)


# --- AC2: a second upload replaces the list; the same file changes nothing ------------------------------------------


def test_ac2_a_second_upload_replaces_the_list_and_the_same_file_changes_nothing(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        app = await new_ci(api, "application", "shop", org)
        first = await upload(api, app, log4j_bom("2.14.1"))
        again = await upload(api, app, log4j_bom("2.14.1"))
        assert again["changed"] is False and again["id"] == first["id"] and again["run_id"] == first["run_id"]
        assert again["received_at"] == first["received_at"]
        assert scalar(database, "select count(*) from recon.run r join recon.source s on s.id = r.source_id "
                                "where s.code = 'sbom-upload'") == 1  # fmt: skip

        second = await upload(api, app, log4j_bom("2.17.1"))
        assert second["changed"] is True and second["id"] == first["id"] and second["run_id"] != first["run_id"]
        found = await software(api, app)
        assert (LOG4J, "2.17.1") in purls(found) and (LOG4J, "2.14.1") not in purls(found)
        assert len(as_dict(found)["lists"]) == 1  # type: ignore[arg-type]
        assert scalar(database, "select count(*) from vuln.software_item") == 2
        # Both versions stay known to the estate's catalogue rows; only the list changed.
        assert scalar(database, "select count(*) from vuln.package_version") == 4

    run(open_mode(database), scenario)


# --- AC3: a file that is not CycloneDX JSON, or too large, is refused with a plain message --------------------------


def test_ac3_a_file_that_is_not_cyclonedx_json_or_is_too_large_is_refused(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        app = await new_ci(api, "application", "shop", org)

        async def refuse(body: str, code: int, *words: str) -> None:
            refused(await api("POST", f"/cis/{app}/sbom", body=body, headers=ACTOR), code, *words)

        await refuse("class,name\nserver,a\n", 422, "not a CycloneDX SBOM in JSON")
        await refuse(json.dumps({"spdxVersion": "SPDX-2.3"}), 422, "not a CycloneDX SBOM in JSON")
        await refuse(json.dumps(bom([], "1.3")), 422, "CycloneDX 1.3", "1.4, 1.5, 1.6 and 1.7")
        await refuse('{"bomFormat": "CycloneDX", "specVersion": "1.6", "x": NaN}', 422, "not a CycloneDX")
        await refuse("[" * 5000 + "]" * 5000, 422, "nested")
        await refuse(json.dumps(bom([comp("a", "pkg:npm/a@1", "1", name2="\ud800")])), 422, "not valid Unicode")
        deep: dict[str, object] = comp("leaf", "pkg:npm/leaf@1")
        for n in range(40):
            deep = comp(f"c{n}", f"pkg:npm/c{n}@1", components=[deep])
        await refuse(json.dumps(bom([deep])), 422, "nested more than 32 levels")
        many = [comp(f"c{n}", f"pkg:npm/c{n}@1") for n in range(50_001)]
        await refuse(json.dumps(bom(many)), 422, "more than 50,000 components")
        big = json.dumps(bom([comp("a", "pkg:npm/a@1", description="x" * (11 * 1024 * 1024))]))
        await refuse(big, 413, "larger than 10 MiB")
        assert scalar(database, "select count(*) from vuln.software_list") == 0
        assert scalar(database, "select count(*) from recon.run") == 0

    run(open_mode(database), scenario)


def test_the_reader_accepts_missing_fields_and_duplicate_refs() -> None:
    doc = {"bomFormat": "CycloneDX", "specVersion": "1.5", "components": [{"bom-ref": "a"}, {"bom-ref": "a"}, 3]}
    assert read_sbom(json.dumps(doc).encode()) == doc
    assert read_sbom(b'\xef\xbb\xbf{"bomFormat": "CycloneDX", "specVersion": "1.4"}')["specVersion"] == "1.4"
    for bad in (b"\xff\xfe", b'{"bomFormat": "CycloneDX", "specVersion": "1.6", "n": 1e999}', b"1" * 5000):
        with pytest.raises(SbomError):
            read_sbom(bad)


def test_duplicate_refs_and_components_load_once(database: str) -> None:
    """Two components with the same `bom-ref`, the same package twice, and a dependency on an unknown ref."""
    doc = bom(
        [
            {"type": "library", "name": "log4j-core", "version": "2.14.1", "purl": f"{LOG4J}@2.14.1", "bom-ref": "x"},
            {"type": "library", "name": "log4j-core", "version": "2.14.1", "purl": f"{LOG4J}@2.14.1", "bom-ref": "x"},
            {"type": "library", "name": "other", "version": "1", "bom-ref": "x"},
        ],
        dependencies=[{"ref": "shop", "dependsOn": ["x", "nowhere", 7]}, {"ref": "shop", "dependsOn": ["x"]}],
    )

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        app = await new_ci(api, "application", "shop", org)
        loaded = await upload(api, app, doc)
        assert loaded["item_count"] == 3 and loaded["unidentified_count"] == 1
        found = await software(api, app)
        assert found["total"] == 2
        assert purls(found) == {(LOG4J, "2.14.1"), (None, "1")}

    run(open_mode(database), scenario)


def test_the_database_refuses_a_document_it_cannot_load(database: str) -> None:
    """The loader checks the document again (a push record does not go through the reader of the API)."""
    with psycopg.connect(database) as conn:
        problem = conn.execute(b"select vuln.document_problem('sbom', '{\"bomFormat\": \"SPDX\"}')").fetchone()
        assert problem is not None and "not a CycloneDX" in str(problem[0])
        ok_doc = conn.execute(
            b"select vuln.document_problem('sbom', %s::jsonb)", (json.dumps(log4j_bom("1.0")),)
        ).fetchone()
        assert ok_doc == (None,)
        bad = conn.execute(b"select vuln.document_problem('packages', '{\"packages\": 3}')").fetchone()
        assert bad is not None and "list of package URLs" in str(bad[0])


async def finish(api: Api, url: str, rid: int) -> dict[str, object]:
    """Run the job of run `rid`; when it waits for a person (the first run, the safety stop), approve it."""
    await process(url)
    found = await get_run(api, rid)
    if found["state"] == "planned":
        ok(await api("POST", f"/sync-runs/approve?run_id={rid}", headers=ACTOR))
        await process(url)
        found = await get_run(api, rid)
    return found


# --- AC4: a push source sends an `sbom` record with a hash ---------------------------------------------------------


def test_ac4_a_push_record_with_a_hash_reaches_the_items_and_one_with_no_match_waits_for_review(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await new_org(api, "Platform")
        ok(await api("POST", "/sources", body={"code": "ci-pipe", "label": "Pipelines", "kind": "push",
                                               "organization_id": org}, headers=ACTOR), 201)  # fmt: skip
        image = await new_ci(api, "container_image", "shop-image", org, image_digest=DIGEST.upper())
        other = await new_ci(api, "container_image", "other-image", org, image_digest="sha256:" + "cd" * 32)
        host = await new_ci(api, "server", "host-1", org, hostname="host-1.example")
        before = scalar(database, "select count(*) from cmdb.ci")

        def by_name(host: str) -> dict[str, object]:
            return {"identifiers": {"hostname": host}}

        openssl = "pkg:rpm/redhat/openssl@3.0.7-27.el9?distro=rhel-9"
        records = [
            {
                "type": "sbom",
                "key": "img",
                "payload": {"subject": {"image_digest": DIGEST}, "bom": log4j_bom("2.14.1")},
            },
            {
                "type": "sbom",
                "key": "lost",
                "payload": {"subject": by_name("nowhere.example"), "bom": log4j_bom("2.17.1")},
            },
            {
                "type": "packages",
                "key": "host-1",
                "payload": {"subject": by_name("HOST-1.example"), "packages": [openssl, "nonsense"]},
            },
            {"type": "sbom", "key": "broken", "payload": {"subject": {"file_sha256": "ef" * 32}, "bom": {"x": 1}}},
        ]
        rid = await send(api, "ci-pipe", records, full=True)
        await process(database)
        assert (await get_run(api, rid))["state"] == "planned"  # the first run of a source waits for an administrator
        ok(await api("POST", f"/sync-runs/approve?run_id={rid}", headers=ACTOR))
        await process(database)
        done = await get_run(api, rid)
        assert done["state"] == "done", (done, scalar(database, "select message from recon.run where id = %s", rid))
        counts = as_dict(done["counts"])
        assert counts["software_created"] == 2 and counts["software_unmatched"] == 1 and counts["software_error"] == 1

        # The image that holds the digest has the list; the other image has none; the host has its packages.
        assert (LOG4J, "2.14.1") in purls(await software(api, image))
        assert (await software(api, other))["lists"] == []
        host_sw = await software(api, host)
        assert purls(host_sw) == {("pkg:rpm/redhat/openssl?distro=rhel-9", "3.0.7-27.el9"), (None, None)} or (
            ("pkg:rpm/redhat/openssl?distro=rhel-9", "3.0.7-27.el9") in purls(host_sw)
        )
        assert as_dict(as_dict(host_sw)["lists"][0])["unidentified_count"] == 1  # type: ignore[index]

        # No item was created; the record with no match waits in the review queue, with a plain message.
        assert scalar(database, "select count(*) from cmdb.ci") == before
        queue = ok(await api("GET", "/sync-review?source=ci-pipe"))
        waiting = {as_dict(r)["key"]: as_dict(r) for r in queue["items"]}  # type: ignore[union-attr]
        assert set(waiting) == {"lost"}
        assert waiting["lost"]["status"] == "unmatched" and "never creates an item" in str(waiting["lost"]["message"])
        assert "cannot be loaded" in str(
            scalar(database, "select message from recon.source_record where external_key = 'broken'")
        )

        # A person links the waiting record to an item: the next run loads it there.
        ok(await api("POST", f"/sync-review/{waiting['lost']['id']}/decide", body={"decision": "link", "ci_id": other},
                     headers=ACTOR))  # fmt: skip
        # A new image item with the digest gets the list at the next run, with no new document.
        late = await new_ci(api, "container_image", "late-image", org, image_digest=DIGEST)
        rid2 = await send(api, "ci-pipe", records[:3], full=True)
        done2 = await finish(api, database, rid2)
        assert done2["state"] == "done", done2
        assert as_dict(done2["counts"])["software_unchanged"] == 2, done2["counts"]
        assert (LOG4J, "2.14.1") in purls(await software(api, late))
        assert (LOG4J, "2.17.1") in purls(await software(api, other))

        # A full run without the image record: after the grace of the source (2 runs), its list goes.
        for _ in range(2):
            rid3 = await send(api, "ci-pipe", records[1:3], full=True)
            assert (await finish(api, database, rid3))["state"] == "done"
        assert (await software(api, image))["lists"] == []
        assert scalar(database, "select status from recon.source_record where external_key = 'img'") == "gone"

    run(open_mode(database), scenario)


# --- AC5: rights, write scope and read isolation --------------------------------------------------------------------


def test_ac5_rights_and_write_scope_give_403_and_unit_a_sees_nothing_of_unit_b(database: str, key: TestKey) -> None:
    e = build(database)
    alma = user(key, "alma", "product-owner")
    zelda = user(key, "zelda", "product-owner")
    reader = user(key, "rita", "rssi")
    shared = "pkg:npm/shared-lib"
    zeta_doc = bom([comp("zeta-secret-lib", "pkg:npm/zeta-secret-lib@9.9.9"), comp("shared", f"{shared}@1.0.0")])
    alpha_doc = bom([comp("shared", f"{shared}@2.0.0"), comp("log4j", f"{LOG4J}@2.14.1")])

    async def scenario(api: Api) -> None:
        await upload(api, e.zeta_app, zeta_doc, zelda)
        await upload(api, e.alpha_app, alpha_doc, alma)
        # No right to update: 403. No write access to the organization of the item (shared, read only): 403.
        refused(await api("POST", f"/cis/{e.alpha_app}/sbom", body=json.dumps(alpha_doc), token=reader), 403)
        refused(await api("POST", f"/cis/{e.it_esx}/sbom", body=json.dumps(alpha_doc), token=alma), 403)
        # An item unit A may not read is unknown.
        refused(await api("POST", f"/cis/{e.zeta_app}/sbom", body=json.dumps(alpha_doc), token=alma), 404)
        refused(await api("GET", f"/cis/{e.zeta_app}/software", token=alma), 404)

        # Unit A: its own packages only, and counts of its own items.
        page = ok(await api("GET", "/software?limit=500", token=alma))
        listed = {as_dict(p)["purl"]: as_dict(p) for p in page["items"]}  # type: ignore[union-attr]
        assert "pkg:npm/zeta-secret-lib" not in listed
        assert listed[shared]["items"] == 1 and listed[shared]["versions"] == 1
        versions = ok(await api("GET", f"/software/versions?purl={shared}", token=alma))
        assert [as_dict(v)["version"] for v in versions["versions"]] == ["2.0.0"]  # type: ignore[union-attr]
        refused(await api("GET", "/software/versions?purl=pkg:npm/zeta-secret-lib", token=alma), 404)
        refused(await api("GET", "/software/installs?purl=pkg:npm/zeta-secret-lib", token=alma), 404)
        installs = ok(await api("GET", f"/software/installs?purl={shared}", token=alma))
        assert [as_dict(as_dict(i)["ci"])["name"] for i in installs["items"]] == ["alpha-app"]  # type: ignore[union-attr]
        for path in ("/software", "/software?q=zeta", f"/software/versions?purl={shared}",
                     f"/software/installs?purl={shared}", f"/software/installs?purl={shared}&below=9",
                     f"/cis/{e.alpha_app}/software", f"/cis/{e.zeta_app}/software"):  # fmt: skip
            assert_no_leak(e, f"GET {path}", await api("GET", path, token=alma))

        # Unit B and an overseer.
        page_b = ok(await api("GET", "/software", token=zelda))
        assert "pkg:npm/zeta-secret-lib" in {as_dict(p)["purl"] for p in page_b["items"]}  # type: ignore[union-attr]
        olga = user(key, "olga", "it-manager")
        both = ok(await api("GET", "/software?limit=500", token=olga))
        counted = {as_dict(p)["purl"]: as_dict(p)["items"] for p in both["items"]}  # type: ignore[union-attr]
        assert counted[shared] == 2

    run(oidc(database), scenario, FakeIssuer([key]))


def test_vuln_tables_have_row_level_security_and_no_definer_function(database: str) -> None:
    with psycopg.connect(database) as conn:
        open_tables = conn.execute(
            b"select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            b"where n.nspname = 'vuln' and c.relkind = 'r' and not c.relrowsecurity"
        ).fetchall()
        assert open_tables == []
        without_policy = conn.execute(
            b"select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            b"where n.nspname = 'vuln' and c.relkind = 'r' "
            b"and has_table_privilege('cairn_scoped', c.oid, 'select') "
            b"and not exists (select 1 from pg_policy p where p.polrelid = c.oid)"
        ).fetchall()
        assert without_policy == []
        definers = conn.execute(
            b"select p.proname from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            b"where n.nspname = 'vuln' and p.prosecdef"
        ).fetchall()
        assert definers == []


def test_a_scoped_upload_finds_a_package_another_unit_added(database: str, key: TestKey) -> None:
    """Packages are global rows: the second unit's upload uses the row the first one added (one package, one row)."""
    e = build(database)

    async def scenario(api: Api) -> None:
        await upload(api, e.zeta_app, log4j_bom("2.14.1"), user(key, "zelda", "product-owner"))
        await upload(api, e.alpha_app, log4j_bom("2.14.1"), user(key, "alma", "product-owner"))

    run(oidc(database), scenario, FakeIssuer([key]))
    assert scalar(database, "select count(*) from vuln.package where name = 'log4j-core'") == 1
    assert scalar(database, "select count(*) from vuln.software_list") == 2


# --- AC6: below version ---------------------------------------------------------------------------------------------


def test_ac6_below_version_finds_log4j_2_14_1_and_not_2_17_1(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        old = await new_ci(api, "application", "old-app", org)
        new = await new_ci(api, "application", "new-app", org)
        odd = await new_ci(api, "application", "odd-app", org)
        await upload(api, old, log4j_bom("2.14.1"))
        await upload(api, new, log4j_bom("2.17.1"))
        await upload(api, odd, bom([comp("left-pad", "pkg:npm/left-pad@latest"), comp("log4j-core", f"{LOG4J}@2.0")]))
        await upload(api, new, bom([comp("log4j-core", f"{LOG4J}@2.17.1"), comp("left-pad", "pkg:npm/left-pad@1.3.0")]))
        found = ok(await api("GET", f"/software/installs?purl={LOG4J}&below=2.15.0"))
        rows = {as_dict(as_dict(i)["ci"])["name"]: as_dict(i) for i in found["items"]}  # type: ignore[union-attr]
        assert "old-app" in rows and "new-app" not in rows
        assert rows["old-app"]["version"] == "2.14.1" and rows["old-app"]["to_check"] is False
        # A version that cannot be compared is never taken as safe.
        pads = ok(await api("GET", "/software/installs?purl=pkg:npm/left-pad&below=2.0.0"))
        pad = {as_dict(as_dict(i)["ci"])["name"]: as_dict(i) for i in pads["items"]}  # type: ignore[union-attr]
        assert pad["odd-app"]["to_check"] is True and pad["new-app"]["to_check"] is False
        assert as_dict(rows["old-app"]["ci"])["organization_name"] == "Retail"
        # An exact version from the purl, and all installs without one.
        exact = ok(await api("GET", f"/software/installs?purl={LOG4J}@2.17.1"))
        assert [as_dict(as_dict(i)["ci"])["name"] for i in exact["items"]] == ["new-app"]  # type: ignore[union-attr]
        assert ok(await api("GET", f"/software/installs?purl={LOG4J}"))["total"] == 3
        versions = ok(await api("GET", f"/software/versions?purl={LOG4J}@2.14.1"))
        assert [as_dict(v)["version"] for v in versions["versions"]] == ["2.0", "2.14.1", "2.17.1"]  # type: ignore[union-attr]
        pad_versions = ok(await api("GET", "/software/versions?purl=pkg:npm/left-pad"))
        assert [(as_dict(v)["version"], as_dict(v)["to_check"]) for v in pad_versions["versions"]] == [  # type: ignore[union-attr]
            ("1.3.0", False),
            ("latest", True),
        ]
        refused(await api("GET", "/software/installs?purl=pkg:npm/left-pad&below=one"), 422, "cannot be read")
        refused(await api("GET", "/software/installs?purl=pkg:maven/no/such"), 404)

    run(open_mode(database), scenario)


# --- Review follow-ups ------------------------------------------------------------------------------------------------


def test_an_item_moved_to_another_unit_keeps_its_list_for_the_new_owner(database: str, key: TestKey) -> None:
    """An item of unit B with an SBOM moves to unit A: unit A sees its software and may upload a new SBOM on it."""
    e = build(database)
    alma = user(key, "alma", "product-owner")
    zelda = user(key, "zelda", "product-owner")

    async def scenario(api: Api) -> None:
        moving = str(
            ok(
                await api(
                    "POST",
                    "/cis",
                    body={"class": "application", "name": "zeta-moving", "organization_id": e.health,
                          "lifecycle": "active", "attrs": {}},
                    token=zelda,
                ),
                201,
            )["id"]
        )  # fmt: skip
        await upload(api, moving, log4j_bom("2.14.1"), zelda)
        with psycopg.connect(database) as conn:
            conn.execute(b"select cmdb.begin_change('move')")
            conn.execute(b"update cmdb.ci set org_id = %s where id = %s", (e.retail, moving))
        assert purls(await software(api, moving, alma)) == {
            (LOG4J, "2.14.1"),
            ("pkg:maven/org.apache.logging.log4j/log4j-api", "2.14.1"),
        }
        again = await upload(api, moving, log4j_bom("2.17.1"), alma)
        assert again["changed"] is True
        assert (LOG4J, "2.17.1") in purls(await software(api, moving, alma))
        # Unit B no longer reads the item, nor its software.
        refused(await api("GET", f"/cis/{moving}/software", token=zelda), 404)
        page = ok(await api("GET", "/software?limit=500", token=zelda))
        assert LOG4J not in {as_dict(p)["purl"] for p in page["items"]}  # type: ignore[union-attr]

    run(oidc(database), scenario, FakeIssuer([key]))


def test_below_that_cannot_be_read_does_not_tell_a_unit_about_a_package_of_another(database: str, key: TestKey) -> None:
    e = build(database)
    alma = user(key, "alma", "product-owner")
    zelda = user(key, "zelda", "product-owner")

    async def scenario(api: Api) -> None:
        await upload(api, e.zeta_app, bom([comp("secret", "pkg:npm/zeta-secret-lib@9.9.9")]), zelda)
        refused(await api("GET", "/software/installs?purl=pkg:npm/zeta-secret-lib&below=%40%40", token=alma), 404)
        refused(await api("GET", "/software/installs?purl=pkg:npm/no-such-lib&below=%40%40", token=alma), 404)
        refused(await api("GET", "/software/installs?purl=pkg:npm/zeta-secret-lib&below=%40%40", token=zelda), 422)

    run(oidc(database), scenario, FakeIssuer([key]))


def test_two_first_uploads_on_one_item_at_the_same_time_give_one_list(database: str) -> None:
    """The second upload waits for the first, then replaces its list (no duplicate error)."""

    async def setup(api: Api) -> str:
        org = await new_org(api, "Retail")
        return await new_ci(api, "application", "shop", org)

    app = run(open_mode(database), setup)
    upload_sql = b"select vuln.upload_sbom(%s::uuid, %s::jsonb) ->> 'changed'"
    answers: list[object] = []

    def second_upload() -> None:
        with psycopg.connect(database) as second:
            second.execute(b"select cmdb.begin_change('ada', 'race')")
            try:
                answers.append(second.execute(upload_sql, (app, json.dumps(log4j_bom("2.17.1")))).fetchone())
            except psycopg.Error as exc:
                answers.append(exc)

    with psycopg.connect(database) as first:
        first.execute(b"select cmdb.begin_change('ada', 'race')")
        assert first.execute(upload_sql, (app, json.dumps(log4j_bom("2.14.1")))).fetchone() == ("true",)
        racer = threading.Thread(target=second_upload)
        racer.start()
        time.sleep(0.5)  # the second upload now waits for the first
        assert racer.is_alive()
    racer.join(30)
    assert answers == [("true",)]
    assert scalar(database, "select count(*) from vuln.software_list") == 1
    assert scalar(database, "select v.version from vuln.software_item i join vuln.package_version v "
                            "on v.id = i.package_version_id join vuln.package p on p.id = v.package_id "
                            "where p.name = 'log4j-core'") == "2.17.1"  # fmt: skip


def test_installs_of_one_version_of_a_package_with_a_distro(database: str) -> None:
    """The Software page asks for one version as `<purl without qualifiers>@<encoded version>?<qualifiers>`."""
    openssl = "pkg:rpm/redhat/openssl?distro=rhel-9"

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        host = await new_ci(api, "server", "host-1", org)
        other = await new_ci(api, "server", "host-2", org)
        await upload(api, host, bom([comp("openssl", "pkg:rpm/redhat/openssl@3.0.7-27.el9?distro=rhel-9&epoch=1")]))
        await upload(api, other, bom([comp("openssl", "pkg:rpm/redhat/openssl@3.0.7-29.el9?distro=rhel-9&epoch=1")]))
        versions = ok(await api("GET", f"/software/versions?purl={quote(openssl)}"))
        assert [as_dict(v)["version"] for v in versions["versions"]] == ["1:3.0.7-27.el9", "1:3.0.7-29.el9"]  # type: ignore[union-attr]
        one = "pkg:rpm/redhat/openssl@" + quote("1:3.0.7-27.el9", safe="") + "?distro=rhel-9"
        found = ok(await api("GET", f"/software/installs?purl={quote(one)}"))
        assert [as_dict(as_dict(i)["ci"])["name"] for i in found["items"]] == ["host-1"]  # type: ignore[union-attr]
        assert found["version"] == "1:3.0.7-27.el9"

    run(open_mode(database), scenario)

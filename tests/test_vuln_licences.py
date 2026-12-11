"""Software inventory and CVEs, step 10: licences (roadmap 5.4, part 2, ADR 0048, migration 0052).

- A licence contract is created, linked to items and shown on their pages (class pack `software_licence`, relationship
  type `licensed_for`, ADR 0026 pattern). Its dates and quantity are checked; no impact flows through it.
- The licences of an SBOM's components appear on the components of the item and on the packages; the Software page
  filters by licence; a unit sees only the licences of the lists it reads.
- The SBOMs loaded before the migration get their licences.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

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

from cairn import demo, migrate
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_recon_match import new_ci, new_org, ok, refused, scalar, user
from test_tenancy_rls import assert_no_leak, build

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "licence test"}
MIGRATION = Path(__file__).resolve().parents[1] / "src" / "cairn" / "migrations" / "0052_vuln_licences.sql"


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("vuln-licences-key-1")


def _fresh(postgres: Postgres, prefix: str) -> str:
    name = f"{prefix}_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    return url


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _fresh(postgres, "vuln_licences")


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


def rows(reply: Answer) -> list[dict[str, object]]:
    assert reply.status == 200, (reply.status, reply.body)
    assert isinstance(reply.body, list), reply.body
    return [as_dict(x) for x in reply.body]


def items(found: dict[str, object]) -> list[dict[str, object]]:
    listed = found["items"]
    assert isinstance(listed, list)
    return [as_dict(x) for x in listed]


async def licence(api: Api, name: str, org: str, token: str | None = None, **attrs: object) -> Answer:
    body = {"class": "software_licence", "name": name, "organization_id": org, "lifecycle": "active", "attrs": attrs}
    return await api("POST", "/cis", body=body, headers=None if token else ACTOR, token=token)


async def link(api: Api, source: str, target: str, token: str | None = None) -> Answer:
    body = {"rel_type": "licensed_for", "source_id": source, "target_id": target, "attrs": {}}
    return await api("POST", "/relationships", body=body, headers=None if token else ACTOR, token=token)


def comp(name: str, purl: str | None, licences: object = None, **extra: object) -> dict[str, object]:
    found: dict[str, object] = {"type": "library", "name": name, **extra}
    if purl is not None:
        found["purl"] = purl
    if licences is not None:
        found["licenses"] = licences
    return found


def bom(components: list[dict[str, object]]) -> dict[str, object]:
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "version": 1,
        "metadata": {"component": {"type": "application", "name": "shop", "version": "1.0", "bom-ref": "shop"}},
        "components": components,
    }


def spdx(*ids: str) -> list[dict[str, object]]:
    return [{"license": {"id": i}} for i in ids]


async def upload(api: Api, ci: str, doc: object, token: str | None = None) -> dict[str, object]:
    body = json.dumps(doc)
    return ok(await api("POST", f"/cis/{ci}/sbom", body=body, headers=None if token else ACTOR, token=token))


async def packages(api: Api, query: str = "", token: str | None = None) -> dict[str, dict[str, object]]:
    page = ok(await api("GET", f"/software?limit=500{query}", token=token))
    return {str(p["purl"]): p for p in items(page)}


# --- AC1: a licence contract, linked to items and shown on their pages ------------------------------------------------


def test_ac1_a_licence_contract_is_created_linked_to_items_and_shown_on_their_pages(database: str) -> None:
    assert (
        scalar(database, "select path::text from cmdb.ci_class where code = 'software_licence'")
        == "ci.software_licence"
    )
    assert scalar(database, "select impact_flows from cmdb.rel_type where code = 'licensed_for'") == "none"
    assert scalar(database, "select count(*) from metamodel.history") == 0
    kinds = scalar(
        database,
        "select array_agg(r.kind order by r.kind) from catalog.class_model_rule r "
        "join cmdb.ci_class k on k.id = r.class_id where k.code = 'software_licence' and r.field = 'product_model'",
    )
    assert kinds == ["os", "software"]

    async def scenario(api: Api) -> None:
        attrs = {str(a["code"]): a for a in rows(await api("GET", "/classes/software_licence/attributes"))}
        assert attrs["licence_kind"]["data_type"] == "lookup" and attrs["licence_metric"]["data_type"] == "lookup"
        assert attrs["licence_quantity"]["data_type"] == "int" and attrs["licence_end"]["data_type"] == "date"
        assert "no key" in str(attrs["contract_ref"]["help_text"]).lower()
        org = await new_org(api, "Retail")
        made = ok(
            await licence(api, "M365 E3 2026", org, publisher="Microsoft", licence_kind="subscription",
                          licence_metric="named_user", licence_quantity=250, licence_start="2026-01-01",
                          licence_end="2026-12-31", contract_ref="EA-12345"),
            201,
        )  # fmt: skip
        lic = str(made["id"])
        assert as_dict(made["attrs"])["licence_quantity"] == 250
        refused(await licence(api, "bad-kind", org, licence_kind="stolen"), 422)

        vm = await new_ci(api, "virtual_machine", "vm-1", org)
        app = await new_ci(api, "application", "billing", org)
        service = await new_ci(api, "business_service", "payments", org)
        ok(await link(api, lic, vm), 201)
        ok(await link(api, lic, app), 201)
        refused(await link(api, lic, service), 422, "no rule")
        refused(await link(api, vm, lic), 422, "no rule")

        # The page of a covered item shows the licence; the page of the licence shows what it covers.
        for item in (vm, app):
            mine = [r for r in rows(await api("GET", f"/cis/{item}/relationships")) if r["rel_type"] == "licensed_for"]
            assert [(r["label"], r["direction"], as_dict(r["ci"])["name"]) for r in mine] == [
                ("is covered by licence", "incoming", "M365 E3 2026")
            ]
        covered = [r for r in rows(await api("GET", f"/cis/{lic}/relationships")) if r["rel_type"] == "licensed_for"]
        assert {as_dict(r["ci"])["name"] for r in covered} == {"vm-1", "billing"}
        assert {r["label"] for r in covered} == {"covers"}

        # No impact: a covered item does not reach the licence, nor the other covered items.
        impact = json.dumps(ok(await api("GET", f"/cis/{vm}/impact")))
        assert "M365" not in impact and "billing" not in impact

    run(open_mode(database), scenario)


def test_the_dates_and_the_quantity_of_a_licence_are_checked(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        refused(await licence(api, "l1", org, licence_start="2026-06-01", licence_end="2026-01-01"), 422, "before")
        refused(await licence(api, "l2", org, licence_quantity=0), 422, "at least 1")
        made = ok(await licence(api, "l3", org, licence_start="2026-01-01", licence_end="2026-01-01"), 201)
        ok(await licence(api, "perpetual", org, licence_start="2020-01-01", licence_kind="perpetual"), 201)
        body = {"attrs": {"licence_end": "2025-12-31"}}
        refused(await api("PATCH", f"/cis/{made['id']}", body=body, headers=ACTOR), 422, "before")
        body = {"attrs": {"licence_quantity": -5}}
        refused(await api("PATCH", f"/cis/{made['id']}", body=body, headers=ACTOR), 422, "at least 1")

    run(open_mode(database), scenario)


def test_a_product_owner_manages_the_licences_of_their_unit(database: str, key: TestKey) -> None:
    e = build(database)
    alma = user(key, "alma", "product-owner")

    async def scenario(api: Api) -> None:
        made = ok(await licence(api, "alpha-licence", e.retail, alma, licence_quantity=10), 201)
        ok(await link(api, str(made["id"]), e.alpha_app, alma), 201)
        # An item of another unit is unknown; a licence of another unit cannot be made.
        refused(await link(api, str(made["id"]), e.zeta_app, alma), 422, "does not exist")
        assert (await licence(api, "zeta-licence", e.health, alma)).status in (403, 404, 422)

    run(oidc(database), scenario, FakeIssuer([key]))


# --- AC2: the licences of an SBOM's components appear on the packages ---------------------------------------------


LOG4J = "pkg:maven/org.apache.logging.log4j/log4j-core"


def licensed_bom(log4j_licence: str = "Apache-2.0") -> dict[str, object]:
    return bom(
        [
            comp("log4j-core", f"{LOG4J}@2.14.1", spdx(log4j_licence), version="2.14.1",
                 components=[comp("nested", "pkg:npm/nested@1.0.0", [{"expression": "MIT OR Apache-2.0"}])]),
            comp("requests", "pkg:pypi/requests@2.31.0", [{"license": {"name": "Apache License, Version 2.0"}}]),
            comp("plain", "pkg:npm/plain@1.0.0"),  # no licence: null
            comp("odd", "pkg:npm/odd@1.0.0", [{"license": {}}, "not an object", {"license": {"id": " "}}]),
            comp("in-house", None, spdx("LicenseRef-Internal"), version="3"),  # not identified, keeps its licence
            comp("twice", "pkg:npm/twice@1.0.0", spdx("BSD-3-Clause")),
            comp("twice-again", "pkg:npm/twice@1.0.0", spdx("ISC", "BSD-3-Clause")),  # same item: the union
        ]
    )  # fmt: skip


def test_ac2_the_licences_of_an_sboms_components_appear_on_the_packages(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        app = await new_ci(api, "application", "shop", org)
        await upload(api, app, licensed_bom())
        found = ok(await api("GET", f"/cis/{app}/software"))
        by = {(i["purl"] or i["name"]): i["licences"] for i in items(found)}
        assert by[LOG4J] == ["Apache-2.0"]
        assert by["pkg:npm/nested"] == ["MIT OR Apache-2.0"]
        assert by["pkg:pypi/requests"] == ["Apache License, Version 2.0"]
        assert by["pkg:npm/plain"] is None and by["pkg:npm/odd"] is None
        assert by["in-house"] == ["LicenseRef-Internal"]
        assert by["pkg:npm/twice"] == ["BSD-3-Clause", "ISC"]

        listed = await packages(api)
        assert listed[LOG4J]["licences"] == ["Apache-2.0"] and listed["pkg:npm/plain"]["licences"] == []

        # The filter: an id, also inside an expression; case does not count.
        assert set(await packages(api, "&licence=apache-2.0")) == {LOG4J, "pkg:npm/nested"}
        assert set(await packages(api, "&licence=MIT")) == {"pkg:npm/nested"}
        assert set(await packages(api, "&licence=Apache License, Version 2.0")) == {"pkg:pypi/requests"}
        assert set(await packages(api, "&licence=GPL-3.0-only")) == set()
        assert set(await packages(api, "&licence=isc&q=twice")) == {"pkg:npm/twice"}
        refused(await api("GET", "/software?licence="), 422)

        versions = ok(await api("GET", f"/software/versions?purl={LOG4J}"))
        assert versions["licences"] == ["Apache-2.0"]
        assert [as_dict(v)["licences"] for v in versions["versions"]] == [["Apache-2.0"]]  # type: ignore[union-attr]

        seen = {str(x["licence"]): x for x in items(ok(await api("GET", "/software/licences")))}
        assert seen["Apache-2.0"]["packages"] == 1 and seen["Apache-2.0"]["items"] == 1
        assert seen["BSD-3-Clause"]["packages"] == 1
        assert "LicenseRef-Internal" not in seen  # a component that is not a package is not a package of the page

        # A new SBOM replaces the licences.
        await upload(api, app, licensed_bom("Apache-1.1"))
        listed = await packages(api)
        assert listed[LOG4J]["licences"] == ["Apache-1.1"]

    run(open_mode(database), scenario)


def test_licences_are_bounded(database: str) -> None:
    many = [{"license": {"id": f"LicenseRef-{n:02}"}} for n in range(30)]
    long = [{"license": {"name": "x" * 500}}]

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        app = await new_ci(api, "application", "shop", org)
        await upload(
            api, app, bom([comp("many", "pkg:npm/many@1.0.0", many), comp("long", "pkg:npm/long@1.0.0", long)])
        )
        by = {i["purl"]: i["licences"] for i in items(ok(await api("GET", f"/cis/{app}/software")))}
        assert isinstance(by["pkg:npm/many"], list) and len(by["pkg:npm/many"]) == 20
        assert by["pkg:npm/long"] == ["x" * 200]

    run(open_mode(database), scenario)
    with psycopg.connect(database) as conn, pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(b"update vuln.software_item set licences = array['']")


def test_unit_a_sees_no_licence_of_unit_b(database: str, key: TestKey) -> None:
    e = build(database)
    alma = user(key, "alma", "product-owner")
    zelda = user(key, "zelda", "product-owner")
    shared = "pkg:npm/shared-lib"

    async def scenario(api: Api) -> None:
        zeta = [
            comp("s", f"{shared}@1.0.0", spdx("LicenseRef-Zeta-Secret")),
            comp("z", "pkg:npm/zeta-only@1.0.0", spdx("Zeta-Proprietary")),
        ]
        await upload(api, e.zeta_app, bom(zeta), zelda)
        await upload(api, e.alpha_app, bom([comp("s", f"{shared}@2.0.0", spdx("MIT"))]), alma)
        listed = await packages(api, token=alma)
        assert listed[shared]["licences"] == ["MIT"]
        assert set(await packages(api, "&licence=LicenseRef-Zeta-Secret", alma)) == set()
        versions = ok(await api("GET", f"/software/versions?purl={shared}", token=alma))
        assert versions["licences"] == ["MIT"]
        seen = {str(x["licence"]) for x in items(ok(await api("GET", "/software/licences", token=alma)))}
        assert seen == {"MIT"}
        for path in ("/software", "/software?licence=MIT", "/software/licences", f"/software/versions?purl={shared}",
                     f"/cis/{e.alpha_app}/software"):  # fmt: skip
            assert_no_leak(e, f"GET {path}", await api("GET", path, token=alma))

        # An overseer reads both units.
        olga = user(key, "olga", "it-manager")
        assert (await packages(api, token=olga))[shared]["licences"] == ["LicenseRef-Zeta-Secret", "MIT"]

    run(oidc(database), scenario, FakeIssuer([key]))


def test_sboms_loaded_before_the_migration_get_their_licences(database: str) -> None:
    """Section 9 of the migration, run again on a list whose items lost their licences (as before the migration)."""
    backfill = MIGRATION.read_text(encoding="utf-8").split("-- 9. The SBOMs loaded before this migration", 1)[1]
    backfill = backfill.split("\n", 1)[1]

    async def scenario(api: Api) -> str:
        org = await new_org(api, "Retail")
        app = await new_ci(api, "application", "shop", org)
        await upload(api, app, licensed_bom())
        return app

    app = run(open_mode(database), scenario)
    with psycopg.connect(database) as conn:
        before = conn.execute(b"select received_at, received_by, doc_hash from vuln.software_list").fetchone()
        conn.execute(b"update vuln.software_item set licences = null")
    with psycopg.connect(database) as conn:
        conn.execute(backfill.encode())
    with psycopg.connect(database) as conn:
        after = conn.execute(b"select received_at, received_by, doc_hash from vuln.software_list").fetchone()
        assert after == before
        found = conn.execute(
            b"select vuln.ci_software_json(%s::uuid, 'log4j', 10, 0) -> 'items' -> 0 -> 'licences'", (app,)
        ).fetchone()
        assert found is not None and found[0] == ["Apache-2.0"]
        assert conn.execute(b"select count(*) from vuln.software_item where licences is not null").fetchone() == (5,)


def test_the_large_seed_has_licences(postgres: Postgres) -> None:
    url = _fresh(postgres, "vuln_licences_large")
    assert demo.load(url, large=True) >= 5_000
    covered = scalar(
        url,
        "select jsonb_object_agg(l.name, n) from (select r.source_ci_id, count(*) n from cmdb.ci_rel r "
        "join cmdb.rel_type t on t.id = r.rel_type_id where t.code = 'licensed_for' and r.deleted_at is null "
        "group by r.source_ci_id) m join cmdb.ci l on l.id = m.source_ci_id",
    )
    assert covered == {"demo-big-lic-rhel": 400, "demo-big-lic-windows": 700, "demo-big-lic-oracle": 60,
                       "demo-big-lic-office": 20}  # fmt: skip
    assert demo.load(url, large=True) == 0


def test_a_list_that_cannot_be_loaded_again_never_stops_the_migration(database: str) -> None:
    """Section 9 of the migration: a document the loader refuses now is skipped; the other lists get their licences."""
    backfill = MIGRATION.read_text(encoding="utf-8").split("-- 9. The SBOMs loaded before this migration", 1)[1]
    backfill = backfill.split("\n", 1)[1]

    async def scenario(api: Api) -> tuple[str, str]:
        org = await new_org(api, "Retail")
        good = await new_ci(api, "application", "shop", org)
        bad = await new_ci(api, "application", "legacy", org)
        await upload(api, good, licensed_bom())
        await upload(api, bad, licensed_bom())
        return good, bad

    good, bad = run(open_mode(database), scenario)
    broken = json.dumps({**licensed_bom(), "specVersion": "1.2"})  # a version the loader refuses
    with psycopg.connect(database) as conn:
        conn.execute(b"update vuln.software_item set licences = null")
        conn.execute(
            b"update recon.source_record r set payload = %s::jsonb from vuln.software_list l "
            b"where l.record_id = r.id and l.subject_ci_id = %s::uuid",
            (broken, bad),
        )
        conn.execute(
            b"update vuln.software_list l set doc_hash = sha256(convert_to(r.payload::text, 'UTF8')) "
            b"from recon.source_record r where r.id = l.record_id and l.subject_ci_id = %s::uuid",
            (bad,),
        )
        before = conn.execute(
            b"select doc_hash, received_at from vuln.software_list where subject_ci_id = %s::uuid", (bad,)
        ).fetchone()
    with psycopg.connect(database) as conn:
        conn.execute(backfill.encode())  # no error
    with psycopg.connect(database) as conn:
        after = conn.execute(
            b"select doc_hash, received_at from vuln.software_list where subject_ci_id = %s::uuid", (bad,)
        ).fetchone()
        assert after == before
        licensed = conn.execute(
            b"select l.subject_ci_id::text, count(*) filter (where i.licences is not null) from vuln.software_list l "
            b"join vuln.software_item i on i.list_id = l.id group by l.subject_ci_id"
        ).fetchall()
        assert dict(licensed) == {good: 5, bad: 0}


def test_blank_text_and_expression_operators_name_no_licence(database: str) -> None:
    for text in (" ", "OR", "and", "With"):
        found = scalar(
            database, "select vuln.licence_matches(array['(MIT OR Apache-2.0)', 'GPL-2.0 WITH x'], %s)", text
        )
        assert found is False, text
    assert scalar(database, "select vuln.licence_matches(array['(MIT OR Apache-2.0)'], ' mit ')") is True

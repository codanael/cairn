"""Reconciliation, step 3: claims, winner rules and the manual lock (roadmap 4.2, part 1, ADR 0030, migration 0034).

- A write of an item by a person (origin ui, api, csv) gives each field it changed a claim of the source `manual`, and
  no other field; a sync or a job writes none.
- Unlock removes the manual claim and writes the next winner to the item in the same statement.
- With a rule that puts a source above `manual` for a field the source claims, an edit of that field by hand answers
  422.
- The winner is the same on every call for the same claims.
- A unit user reads no claim of an item of another unit, and not the details of a claim written while the item
  belonged to another unit.
- Items written before the migration: a field last changed by a person gets a manual claim.

The apply step of a run (step 4) does not exist yet: the tests write the claims of other sources in SQL.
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
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, claims, mint, oidc, run
from test_csv_import import send as send_csv
from test_csv_import import with_app
from test_tenancy_rls import assert_no_leak, build

ACTOR = {"X-Actor": "olga", "X-Change-Reason": "recon claims test"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("recon-claims-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"recon_claims_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


def user(key: TestKey, name: str, *roles: str) -> str:
    return mint(key, claims(realm_access={"roles": list(roles)}, preferred_username=name, sub=f"sub-{name}"))


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def refused(reply: Answer, code: int, *words: str) -> None:
    assert reply.status == code, (reply.status, reply.body)
    text = json.dumps(reply.body)
    for word in words:
        assert word in text, (word, text)


def scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
    assert row is not None
    return row[0]


def manual_claims(url: str, ci: str) -> dict[str, tuple[object, str | None]]:
    """The manual claims of item `ci`: field -> (value, actor)."""
    with psycopg.connect(url) as conn:
        rows = conn.execute(
            b"select x.attr, x.value, x.actor from recon.ci_attr_claim x join recon.source s on s.id = x.source_id "
            b"where x.ci_id = %s and s.kind = 'manual'",
            (ci,),
        ).fetchall()
    return {str(r[0]): (r[1], r[2]) for r in rows}


def claim(url: str, ci: str, field: str, source: str, value: object, age_s: int = 60) -> None:
    """A claim of source `source` on a field, as the apply step (step 4) will write it; `age_s` seconds old."""
    with psycopg.connect(url) as conn:
        conn.execute(
            b"insert into recon.ci_attr_claim (ci_id, attr, source_id, value, observed_at) "
            b"select %s, %s, s.id, %s::jsonb, now() - make_interval(secs => %s) from recon.source s where s.code = %s",
            (ci, field, json.dumps(value), age_s, source),
        )


def sql_write(url: str, origin: str, sql: str, *params: object) -> None:
    """A write in its own change set of origin `origin`, as the owner (a sync or a job)."""
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('robot', 'test', gen_random_uuid(), null, %s)", (origin,))
        conn.execute(sql.encode(), params)


async def new_org(api: Api, name: str) -> str:
    return str(ok(await api("POST", "/organizations", body={"name": name}, headers=ACTOR), 201)["id"])


async def new_source(api: Api, code: str, org: str) -> None:
    body = {"code": code, "label": code.upper(), "kind": "push", "organization_id": org}
    ok(await api("POST", "/sources", body=body, headers=ACTOR), 201)


async def new_server(api: Api, name: str, org: str, **attrs: object) -> str:
    body = {"class": "server", "name": name, "organization_id": org, "lifecycle": "active", "attrs": attrs}
    return str(ok(await api("POST", "/cis", body=body, headers=ACTOR), 201)["id"])


def by_field(sources: dict[str, object]) -> dict[str, dict[str, object]]:
    fields = sources["fields"]
    assert isinstance(fields, list)
    return {str(as_dict(f)["field"]): as_dict(f) for f in fields}


# --- AC1: a person's edit is a manual claim of each changed field, and of no other ---------------------------------


def test_ac1_an_edit_by_hand_claims_each_changed_field_and_no_other(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        srv = await new_server(api, "srv-a", it, cpu_count=4)
        # A new item: every field with a value; no claim for an empty field (criticality, models).
        made = manual_claims(database, srv)
        assert set(made) == {"name", "lifecycle", "organization", "attr:cpu_count"}
        assert made["name"] == ("srv-a", "olga") and made["attr:cpu_count"] == (4, "olga")
        assert made["organization"][0] == it
        at = scalar(
            database, "select observed_at from recon.ci_attr_claim where ci_id = %s and attr = 'lifecycle'", srv
        )

        # A PATCH: only the fields that changed.
        body = {"name": "srv-b", "attrs": {"fqdn": "srv-b.example"}, "criticality": "high"}
        ok(await api("PATCH", f"/cis/{srv}", body=body, headers={**ACTOR, "X-Actor": "ann"}))
        after = manual_claims(database, srv)
        assert after["name"] == ("srv-b", "ann")
        assert after["attr:fqdn"] == ("srv-b.example", "ann") and after["criticality"] == ("high", "ann")
        assert after["lifecycle"] == ("active", "olga") and after["attr:cpu_count"] == (4, "olga")
        assert (
            scalar(database, "select observed_at from recon.ci_attr_claim where ci_id = %s and attr = 'lifecycle'", srv)
            == at
        )

        # Same values again: nothing changes. A field emptied by hand: a claim of the empty value.
        ok(await api("PATCH", f"/cis/{srv}", body=body, headers={**ACTOR, "X-Actor": "zoe"}))
        assert manual_claims(database, srv) == after
        ok(await api("PATCH", f"/cis/{srv}", body={"attrs": {"cpu_count": None}}, headers=ACTOR))
        assert manual_claims(database, srv)["attr:cpu_count"] == (None, "olga")

        # A sync or a job writes no manual claim.
        before = manual_claims(database, srv)
        sql_write(database, "sync", "update cmdb.ci set name = 'srv-sync', attrs = attrs || '{\"cpu_count\": 8}' "
                  "where id = %s", srv)  # fmt: skip
        sql_write(database, "job", "update cmdb.ci set lifecycle = 'retired' where id = %s", srv)
        assert manual_claims(database, srv) == before
        sql_write(database, "sync", "insert into cmdb.ci (class_id, name, org_id) "
                  "select id, 'from-sync', %s from cmdb.ci_class where code = 'server'", it)  # fmt: skip
        synced = str(scalar(database, "select id from cmdb.ci where name = 'from-sync'"))
        assert manual_claims(database, synced) == {}
        # A heartbeat changes no field.
        ok(await api("PATCH", f"/cis/{srv}", body={}, headers=ACTOR))
        assert manual_claims(database, srv) == before

    run(open_mode(database), scenario)


def test_ac1_a_csv_import_is_an_edit_by_hand(database: str) -> None:
    async def scenario(api: Api) -> None:
        reply = await send_csv(api, "cis", "class,name,cpu_count\nserver,web01,4\n", apply=True,
                               headers={"X-Actor": "ivan"})  # fmt: skip
        assert reply.status == 200, reply.body
        web = str(scalar(database, "select id from cmdb.ci where name = 'web01'"))
        made = manual_claims(database, web)
        assert made["name"] == ("web01", "ivan") and made["attr:cpu_count"] == (4, "ivan")
        origin = scalar(
            database,
            "select c.origin from recon.ci_attr_claim x join cmdb.change_set c on c.id = x.change_set_id "
            "where x.ci_id = %s and x.attr = 'name'",
            web,
        )
        assert origin == "csv"
        reply = await send_csv(api, "cis", "class,name,cpu_count\nserver,web01,6\n", apply=True,
                               headers={"X-Actor": "jo"})  # fmt: skip
        assert reply.status == 200, reply.body
        assert manual_claims(database, web)["attr:cpu_count"] == (6, "jo")
        assert manual_claims(database, web)["name"] == ("web01", "ivan")

    with_app(database, scenario)


# --- AC2: unlock writes the next winner in the same statement -----------------------------------------------------


def test_ac2_unlock_removes_the_manual_claim_and_writes_the_next_winner(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        await new_source(api, "vc", it)
        srv = await new_server(api, "srv-a", it, cpu_count=8)
        claim(database, srv, "attr:cpu_count", "vc", 16)
        claim(database, srv, "name", "vc", "srv-a")

        panel = ok(await api("GET", f"/cis/{srv}/sources"))
        fields = by_field(panel)
        cpu = fields["attr:cpu_count"]
        assert cpu["value"] == 8 and cpu["claimed"] is True and cpu["differs"] is False
        assert as_dict(cpu["winner"])["source"] == "manual"
        assert as_dict(cpu["set_by_hand"])["actor"] == "olga" and as_dict(cpu["set_by_hand"])["wins"] is True
        lost = [as_dict(c) for c in cpu["claims"]]  # type: ignore[union-attr]
        assert [c["source"] for c in lost] == ["manual", "vc"]
        assert lost[1]["value"] == 16 and lost[1]["wins"] is False and lost[1]["why"] == "priority 100 against 0"
        assert panel["may_unlock"] is True and panel["records"] == []
        # Fields no source claims are listed too; empty fields are not.
        assert "criticality" not in fields

        versions = scalar(database, "select count(*) from cmdb.ci_history where ci_id = %s", srv)
        unlocked = ok(await api("DELETE", f"/cis/{srv}/claims/attr:cpu_count", headers={**ACTOR, "X-Actor": "una"}))
        cpu = by_field(unlocked)["attr:cpu_count"]
        assert cpu["value"] == 16 and as_dict(cpu["winner"])["source"] == "vc" and cpu["set_by_hand"] is None
        assert scalar(database, "select attrs ->> 'cpu_count' from cmdb.ci where id = %s", srv) == "16"
        # One new version, by the person who unlocked; the value of the source gets no manual claim.
        assert scalar(database, "select count(*) from cmdb.ci_history where ci_id = %s", srv) == versions + 1
        assert (
            scalar(
                database,
                "select c.actor from cmdb.ci_history h join cmdb.change_set c on c.id = h.change_set_id "
                "where h.ci_id = %s order by h.row_version desc limit 1",
                srv,
            )
            == "una"
        )
        assert "attr:cpu_count" not in manual_claims(database, srv)

        # Nothing set by hand any more: 404. A field without another claim keeps its value.
        refused(await api("DELETE", f"/cis/{srv}/claims/attr:cpu_count", headers=ACTOR), 404)
        ok(await api("DELETE", f"/cis/{srv}/claims/lifecycle", headers=ACTOR))
        assert scalar(database, "select lifecycle from cmdb.ci where id = %s", srv) == "active"
        life = by_field(ok(await api("GET", f"/cis/{srv}/sources")))["lifecycle"]
        assert life["claimed"] is False and life["winner"] is None and life["claims"] == []
        # The same value: no new version.
        versions = scalar(database, "select count(*) from cmdb.ci_history where ci_id = %s", srv)
        ok(await api("DELETE", f"/cis/{srv}/claims/name", headers=ACTOR))
        assert scalar(database, "select count(*) from cmdb.ci_history where ci_id = %s", srv) == versions

        # Unknown items, bad fields.
        refused(await api("DELETE", f"/cis/{it}/claims/name", headers=ACTOR), 404)
        refused(await api("DELETE", f"/cis/{srv}/claims/colour", headers=ACTOR), 422)
        refused(await api("GET", f"/cis/{it}/sources"), 404)

    run(open_mode(database), scenario)


def test_ac2_unlock_checks_the_rights_and_the_rules_of_the_item(database: str, key: TestKey) -> None:
    e = build(database)
    alma = user(key, "alma", "product-owner")  # writes Alpha Retail, reads IT Shared
    rssi = user(key, "rita", "rssi")

    async def scenario(api: Api) -> None:
        ok(await api("PATCH", f"/cis/{e.alpha_app}", body={"criticality": "high"}, token=alma))
        # A read-only role, and an item of IT Shared that alma may read but not write: 403.
        refused(await api("DELETE", f"/cis/{e.alpha_app}/claims/criticality", token=rssi), 403)
        refused(await api("DELETE", f"/cis/{e.it_esx}/claims/name", token=alma), 403)
        # An item of another unit is unknown.
        refused(await api("DELETE", f"/cis/{e.zeta_app}/claims/name", token=alma), 404)
        assert "criticality" in manual_claims(database, e.alpha_app)
        # The next winner is checked as any write of the item: an invalid value answers 422 and nothing changes.
        with psycopg.connect(database) as conn:
            conn.execute(
                b"insert into recon.source (code, label, kind, org_id) values ('feed', 'Feed', 'push', %s)",
                (e.retail,),
            )
        claim(database, e.alpha_app, "criticality", "feed", "extreme")
        refused(await api("DELETE", f"/cis/{e.alpha_app}/claims/criticality", token=alma), 422)
        assert "criticality" in manual_claims(database, e.alpha_app)
        claim(database, e.alpha_app, "lifecycle", "feed", "retired")
        ok(await api("DELETE", f"/cis/{e.alpha_app}/claims/lifecycle", token=alma))
        assert scalar(database, "select lifecycle from cmdb.ci where id = %s", e.alpha_app) == "retired"

    run(oidc(database), scenario, FakeIssuer([key]))


# --- AC3: a source ranked above manual: an edit by hand of that field answers 422 ----------------------------------


def test_ac3_a_field_a_source_manages_is_refused_to_an_edit_by_hand(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        await new_source(api, "vc", it)
        srv = await new_server(api, "srv-a", it, cpu_count=8)
        other = await new_server(api, "srv-other", it, cpu_count=8)
        claim(database, srv, "attr:cpu_count", "vc", 16)
        # Edits by hand rank below vCenter for the CPU count of servers (and of their subclasses).
        rules = [
            {"class_code": "server", "attr": "attr:cpu_count", "source": "manual", "priority": 200},
            {"class_code": "ci", "attr": "*", "source": "vc", "priority": 150},
        ]
        listed = ok_list(await api("PUT", "/recon-rules", body={"rules": rules}, headers=ACTOR))
        assert {(r["class_code"], r["attr"], r["source"], r["priority"]) for r in listed} == {
            ("server", "attr:cpu_count", "manual", 200),
            ("ci", "*", "vc", 150),
        }
        panel = by_field(ok(await api("GET", f"/cis/{srv}/sources")))["attr:cpu_count"]
        winner = as_dict(panel["winner"])
        assert winner["source"] == "vc" and as_dict(winner["rule"])["class_code"] == "ci"
        assert panel["differs"] is True and as_dict(panel["set_by_hand"])["wins"] is False
        lost = as_dict(panel["claims"][1])  # type: ignore[index]
        assert (
            lost["source"] == "manual" and lost["why"] == "priority 200 against 150 (rule on class Configuration item)"
        )

        refused(await api("PATCH", f"/cis/{srv}", body={"attrs": {"cpu_count": 12}}, headers=ACTOR), 422,
                "managed by the source VC")  # fmt: skip
        assert scalar(database, "select attrs ->> 'cpu_count' from cmdb.ci where id = %s", srv) == "8"
        # Other fields of the item, and the same field of an item the source does not claim, stay free.
        ok(await api("PATCH", f"/cis/{srv}", body={"name": "srv-a2"}, headers=ACTOR))
        ok(await api("PATCH", f"/cis/{other}", body={"attrs": {"cpu_count": 12}}, headers=ACTOR))
        assert len(ok_list(await api("GET", "/recon-rules"))) == 2

    run(open_mode(database), scenario)


def ok_list(reply: Answer) -> list[dict[str, object]]:
    assert reply.status == 200, (reply.status, reply.body)
    assert isinstance(reply.body, list)
    return [as_dict(r) for r in reply.body]


def test_ac3_winner_rules_are_for_administrators_and_kept_in_the_history(database: str, key: TestKey) -> None:
    admin = user(key, "ada", "admin")
    importer = user(key, "ivan", "importer")
    reader = user(key, "rita", "rssi")

    async def scenario(api: Api) -> None:
        rule = {"class_code": "server", "attr": "attr:cpu_count", "source": "manual", "priority": 300}
        refused(await api("PUT", "/recon-rules", body={"rules": [rule]}, token=importer), 403)
        assert ok_list(await api("GET", "/recon-rules", token=reader)) == []
        ok_list(await api("PUT", "/recon-rules", body={"rules": [rule]}, token=admin))
        assert ok_list(await api("GET", "/recon-rules", token=reader))[0]["attr_label"] == "CPU count"
        for bad, word in (
            ({**rule, "class_code": "nope"}, "unknown class"),
            ({**rule, "attr": "attr:colour"}, "no attribute"),
            ({**rule, "source": "nope"}, "unknown source"),
        ):
            refused(await api("PUT", "/recon-rules", body={"rules": [bad]}, token=admin), 422, word)
        refused(await api("PUT", "/recon-rules", body={"rules": [rule, rule]}, token=admin), 422, "twice")
        refused(await api("PUT", "/recon-rules", body={"rules": [{**rule, "attr": "colour"}]}, token=admin), 422)
        # Saving the same rules again writes no history; a real change writes one row.
        ok_list(await api("PUT", "/recon-rules", body={"rules": [rule]}, token=admin))
        ok_list(await api("PUT", "/recon-rules", body={"rules": []}, token=admin))
        kinds = scalar(database, "select array_agg(kind order by id) from recon.config_history "
                       "where kind = 'recon_rules'")  # fmt: skip
        assert kinds == ["recon_rules", "recon_rules"]

    run(oidc(database), scenario, FakeIssuer([key]))


# --- AC4: the winner is the same on every call --------------------------------------------------------------------


def test_ac4_the_winner_is_the_same_on_every_call_for_the_same_claims(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        await new_source(api, "aa", it)
        await new_source(api, "bb", it)
        srv = await new_server(api, "srv-a", it)
        ok(await api("DELETE", f"/cis/{srv}/claims/name", headers=ACTOR))
        # Same priority, same time: the source code decides.
        with psycopg.connect(database) as conn:
            conn.execute(
                b"insert into recon.ci_attr_claim (ci_id, attr, source_id, value, observed_at) "
                b"select %s, 'name', s.id, to_jsonb(s.code), '2026-01-01' from recon.source s "
                b"where s.code in ('bb', 'aa')",
                (srv,),
            )
        answers = [ok(await api("GET", f"/cis/{srv}/sources")) for _ in range(5)]
        assert all(a == answers[0] for a in answers)
        name = by_field(answers[0])["name"]
        assert as_dict(name["winner"])["source"] == "aa"
        assert as_dict(name["claims"][1])["why"] == "same priority (100) and time: the source code comes later"  # type: ignore[index]
        # The newest claim wins a tie of priority.
        with psycopg.connect(database) as conn:
            conn.execute(
                b"update recon.ci_attr_claim set observed_at = '2026-02-01' where ci_id = %s and value = '\"bb\"'",
                (srv,),
            )
        name = by_field(ok(await api("GET", f"/cis/{srv}/sources")))["name"]
        assert as_dict(name["winner"])["source"] == "bb"
        assert as_dict(name["claims"][1])["why"] == "same priority (100), an older claim"  # type: ignore[index]
        # The same answer from the view, in SQL.
        assert scalar(database, "select source_code from recon.claim_ranked where ci_id = %s and attr = 'name' "
                      "and place = 1", srv) == "bb"  # fmt: skip

    run(open_mode(database), scenario)


# --- AC5: tenancy -----------------------------------------------------------------------------------------------------


def test_ac5_a_unit_user_reads_no_claim_of_an_item_of_another_unit(database: str, key: TestKey) -> None:
    e = build(database)
    alma = user(key, "alma", "product-owner")

    async def scenario(api: Api) -> None:
        refused(await api("GET", f"/cis/{e.zeta_app}/sources", token=alma), 404)
        mine = ok(await api("GET", f"/cis/{e.alpha_app}/sources", token=alma))
        assert as_dict(by_field(mine)["name"]["set_by_hand"])["actor"] == "olga"
        # An item of unit B moved to unit A: the claims written while it was in unit B show no value, time or actor.
        moved = ok(await api("GET", f"/cis/{e.alpha_moved}/sources", token=alma))
        text = json.dumps(moved).lower()
        for canary in e.canaries():
            assert canary.lower() not in text, canary
        life = by_field(moved)["lifecycle"]
        assert as_dict(life["winner"])["hidden"] is True and as_dict(life["winner"])["actor"] is None
        assert as_dict(by_field(moved)["name"]["winner"])["actor"] == "olga"
        # In SQL, as a scoped caller of unit A: no claim of an item of unit B.
        with psycopg.connect(database) as conn:
            total = conn.execute(b"select count(*) from recon.ci_attr_claim where ci_id = %s", (e.zeta_app,)).fetchone()
            assert total is not None and total[0] > 0
            conn.execute(b"select rights.set_caller('{product-owner}', 'sub-alma')")
            for table in ("recon.ci_attr_claim", "recon.claim_ranked"):
                hidden = conn.execute(
                    f"select count(*) from {table} where ci_id = %s".encode(),  # noqa: S608 (constant names)
                    (e.zeta_app,),
                ).fetchone()
                assert hidden == (0,), table

    run(oidc(database), scenario, FakeIssuer([key]))


def test_recon_tables_have_policies_and_no_definer_function(database: str) -> None:
    with psycopg.connect(database) as conn:
        tables = dict(
            conn.execute(
                b"select c.relname, c.relrowsecurity from pg_class c join pg_namespace n on n.oid = c.relnamespace "
                b"where n.nspname = 'recon' and c.relkind in ('r', 'p')"
            ).fetchall()
        )
        assert {"ci_attr_claim", "rel_claim", "recon_rule"} <= set(tables)
        assert all(tables.values()), tables
        policies = {r[0] for r in conn.execute(b"select tablename from pg_policies where schemaname = 'recon'")}
        assert {"ci_attr_claim", "rel_claim", "recon_rule"} <= policies
        definers = conn.execute(
            b"select p.proname from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            b"where n.nspname = 'recon' and p.prosecdef"
        ).fetchall()
        assert definers == []
        invoker = conn.execute(
            b"select 'security_invoker=true' = any (reloptions) from pg_class "
            b"where oid = 'recon.claim_ranked'::regclass"
        ).fetchone()
        assert invoker == (True,)
        # Fail closed: cairn_scoped without a scope reads no claim.
        conn.execute(b"set local role cairn_scoped")
        assert conn.execute(b"select count(*) from recon.ci_attr_claim").fetchone() == (0,)


# --- Items written before the migration -----------------------------------------------------------------------------


def test_the_backfill_claims_the_fields_a_person_changed_last(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        srv = await new_server(api, "srv-a", it, cpu_count=4, fqdn="a.example")
        ok(await api("PATCH", f"/cis/{srv}", body={"criticality": "low"}, headers={**ACTOR, "X-Actor": "ann"}))
        sql_write(database, "sync", "update cmdb.ci set attrs = attrs || '{\"cpu_count\": 32}', name = 'srv-s' "
                  "where id = %s", srv)  # fmt: skip
        sql_write(database, "job", "update cmdb.ci set attrs = attrs - 'fqdn' where id = %s", srv)
        ok(
            await api(
                "PATCH", f"/cis/{srv}", body={"attrs": {"os_family": "linux"}}, headers={**ACTOR, "X-Actor": "bo"}
            )
        )
        # As before the migration: no claim at all.
        with psycopg.connect(database) as conn:
            conn.execute(b"delete from recon.ci_attr_claim")
            written = conn.execute(b"select recon.backfill_manual_claims()").fetchone()
        made = manual_claims(database, srv)
        assert written == (len(made),)
        # Last changed by a person: lifecycle and organization (created), criticality (ann), os_family (bo).
        assert made == {
            "lifecycle": ("active", "olga"),
            "organization": (it, "olga"),
            "criticality": ("low", "ann"),
            "attr:os_family": ("linux", "bo"),
        }
        # Run again: a claim that exists stays.
        assert scalar(database, "select recon.backfill_manual_claims()") == 0

    run(open_mode(database), scenario)


def test_the_migration_backfilled_the_items_written_before_it(postgres: Postgres, tmp_path: Path) -> None:
    """Migrate to 0033, write items as people and as a sync, then migrate to the end: migration 0034 claims the fields
    a person changed last."""
    name = f"recon_claims_bf_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    for path in migrate.MIGRATIONS_DIR.glob("*.sql"):
        if path.name < "0034":
            shutil.copy(path, tmp_path / path.name)
    assert migrate.migrate(url, tmp_path)[-1] == "0033"
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('pia', 'by hand', gen_random_uuid(), null, 'ui')")
        conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, attrs) select id, 'old-1', 'active', "
            b"'{\"cpu_count\": 2}' from cmdb.ci_class where code = 'server'"
        )
    sql_write(url, "sync", "update cmdb.ci set name = 'old-1-sync' where name = 'old-1'")
    sql_write(url, "sync", "insert into cmdb.ci (class_id, name) select id, 'old-2' from cmdb.ci_class "
              "where code = 'server'")  # fmt: skip
    assert migrate.migrate(url)[0] == "0034"  # later migrations may follow
    old1 = str(scalar(url, "select id from cmdb.ci where name = 'old-1-sync'"))
    old2 = str(scalar(url, "select id from cmdb.ci where name = 'old-2'"))
    made = manual_claims(url, old1)
    assert set(made) == {"lifecycle", "organization", "attr:cpu_count"}
    assert made["attr:cpu_count"] == (2, "pia")
    assert manual_claims(url, old2) == {}


def test_ac3_a_csv_import_of_a_field_a_source_manages_is_refused(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        await new_source(api, "vc", it)
        reply = await send_csv(api, "cis", "class,name,cpu_count\nserver,web01,4\n", apply=True)
        assert reply.status == 200, reply.body
        web = str(scalar(database, "select id from cmdb.ci where name = 'web01'"))
        claim(database, web, "attr:cpu_count", "vc", 16)
        rules = [{"class_code": "server", "attr": "attr:cpu_count", "source": "vc", "priority": 0}]
        ok_list(await api("PUT", "/recon-rules", body={"rules": rules}, headers=ACTOR))
        # Same priority as edits by hand: the newest claim wins, so an edit by hand is not refused.
        reply = await send_csv(api, "cis", "class,name,cpu_count\nserver,web01,6\n", apply=True)
        assert reply.status == 200, reply.body
        rules[0]["source"], rules[0]["priority"] = "manual", 300
        ok_list(await api("PUT", "/recon-rules", body={"rules": rules}, headers=ACTOR))
        reply = await send_csv(api, "cis", "class,name,cpu_count\nserver,web01,8\n", apply=True)
        assert reply.status == 422, reply.body
        assert "managed by the source VC" in json.dumps(reply.body)
        assert scalar(database, "select attrs ->> 'cpu_count' from cmdb.ci where id = %s", web) == "6"

    with_app(database, scenario)


# --- Review fixes -----------------------------------------------------------------------------------------------------


def test_unlock_is_refused_when_a_claim_hidden_from_the_caller_would_win(database: str, key: TestKey) -> None:
    """The next winner was written while the item belonged to a unit the caller may not read: the unlock answers 403,
    says nothing of its value, and nothing changes. The same claim, shown, is written."""
    e = build(database)
    alma = user(key, "alma", "product-owner")

    async def scenario(api: Api) -> None:
        ok(await api("PATCH", f"/cis/{e.alpha_moved}", body={"criticality": "high"}, token=alma))
        with psycopg.connect(database) as conn:
            conn.execute(
                b"insert into recon.source (code, label, kind, org_id) values ('feed', 'Feed', 'push', %s)",
                (e.retail,),
            )
            run_id = conn.execute(
                b"insert into recon.run (source_id, run_as_roles, started_by) "
                b"select id, '{importer}', 'robot' from recon.source where code = 'feed' returning id"
            ).fetchone()
            assert run_id is not None
            # Written while the item belonged to Zeta Health: hidden from alma.
            conn.execute(
                b"insert into recon.ci_attr_claim (ci_id, attr, source_id, value, observed_at, run_id, org_id) "
                b"select %s, 'criticality', s.id, '\"low\"', now() - interval '1 minute', %s, %s "
                b"from recon.source s where s.code = 'feed'",
                (e.alpha_moved, run_id[0], e.health),
            )
        panel = by_field(ok(await api("GET", f"/cis/{e.alpha_moved}/sources", token=alma)))["criticality"]
        hidden = [as_dict(c) for c in panel["claims"] if as_dict(c)["source"] == "feed"]  # type: ignore[union-attr]
        assert hidden[0]["hidden"] is True and hidden[0]["value"] is None and hidden[0]["run_id"] is None

        reply = await api("DELETE", f"/cis/{e.alpha_moved}/claims/criticality", token=alma)
        refused(reply, 403, "may not read")
        assert '"low"' not in json.dumps(reply.body)
        assert_no_leak(e, "unlock", reply)
        assert scalar(database, "select criticality from cmdb.ci where id = %s", e.alpha_moved) == "high"
        assert "criticality" in manual_claims(database, e.alpha_moved)

        # The same claim written while the item belonged to Alpha Retail: shown, so the unlock writes it.
        with psycopg.connect(database) as conn:
            conn.execute(
                b"update recon.ci_attr_claim set org_id = %s where ci_id = %s and attr = 'criticality' "
                b"and run_id is not null",
                (e.retail, e.alpha_moved),
            )
        cri = by_field(ok(await api("DELETE", f"/cis/{e.alpha_moved}/claims/criticality", token=alma)))["criticality"]
        assert cri["value"] == "low" and as_dict(cri["winner"])["run_id"] is not None
        assert scalar(database, "select criticality from cmdb.ci where id = %s", e.alpha_moved) == "low"

    run(oidc(database), scenario, FakeIssuer([key]))


def test_a_csv_row_that_changes_a_managed_field_is_an_error_of_the_row_in_the_preview(database: str) -> None:
    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        await new_source(api, "vc", it)
        reply = await send_csv(api, "cis", "class,name,cpu_count\nserver,web01,4\nserver,web02,4\n", apply=True)
        assert reply.status == 200, reply.body
        web1 = str(scalar(database, "select id from cmdb.ci where name = 'web01'"))
        claim(database, web1, "attr:cpu_count", "vc", 16)
        rules = [{"class_code": "server", "attr": "attr:cpu_count", "source": "manual", "priority": 300}]
        ok_list(await api("PUT", "/recon-rules", body={"rules": rules}, headers=ACTOR))
        csv = "class,name,cpu_count,criticality\nserver,web01,8,low\nserver,web02,8,low\nserver,web01b,2,\n"

        preview = await send_csv(api, "cis", csv)
        assert preview.status == 200, preview.body
        body = as_dict(preview.body)
        assert body["applied"] is False and body["errors"] == 1 and body["updated"] == 1 and body["created"] == 1
        rows = {int(as_dict(r)["line"]): as_dict(r) for r in body["rows"]}  # type: ignore[union-attr]
        assert rows[2]["action"] == "error"
        assert any("managed by the source VC" in str(m) and "CPU count" in str(m) for m in rows[2]["messages"])  # type: ignore[union-attr]
        assert rows[3]["action"] == "update" and rows[4]["action"] == "create"

        applied = await send_csv(api, "cis", csv, apply=True)
        assert applied.status == 422, applied.body
        assert as_dict(applied.body)["errors"] == 1
        assert scalar(database, "select attrs ->> 'cpu_count' from cmdb.ci where id = %s", web1) == "4"
        # The same row without the managed field is fine (its other fields are free).
        reply = await send_csv(api, "cis", "class,name,criticality\nserver,web01,low\n", apply=True)
        assert reply.status == 200, reply.body
        assert scalar(database, "select criticality from cmdb.ci where id = %s", web1) == "low"

    with_app(database, scenario)


def test_the_backfill_counts_change_sets_without_origin_as_made_by_a_person(database: str) -> None:
    """Change sets older than migration 0010 have no origin: a person made them, unless Cairn itself did."""

    async def scenario(api: Api) -> None:
        it = await new_org(api, "IT")
        srv = await new_server(api, "srv-a", it)
        with psycopg.connect(database) as conn:
            conn.execute(b"alter table cmdb.change_set drop constraint change_set_origin_required")
            for actor, sql in (
                ("pia", b"update cmdb.ci set criticality = 'high' where id = %s"),
                ("cairn", b"update cmdb.ci set attrs = attrs || '{\"cpu_count\": 2}' where id = %s"),
                ("cairn-migrate", b'update cmdb.ci set attrs = attrs || \'{"fqdn": "a.example"}\' where id = %s'),
            ):
                cs = conn.execute(b"select cmdb.begin_change(%s, 'old', gen_random_uuid(), null, 'api')", (actor,))
                row = cs.fetchone()
                assert row is not None
                conn.execute(b"update cmdb.change_set set origin = null where id = %s", (row[0],))
                conn.execute(sql, (srv,))
                conn.commit()
            conn.execute(b"delete from recon.ci_attr_claim")
            conn.execute(b"select recon.backfill_manual_claims()")
        made = manual_claims(database, srv)
        assert made["criticality"] == ("high", "pia")
        assert "attr:cpu_count" not in made and "attr:fqdn" not in made

    run(open_mode(database), scenario)

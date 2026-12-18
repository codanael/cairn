"""Identifiers, uniqueness rules and the duplicates report (roadmap 3.3, ADR 0024, migration 0022).

A CI has identifiers (serial number, asset tag, host name, MAC address, cloud resource id, external key), each kept as
written and normalized for its kind. Administrators say which identifier kinds or attributes must be unique for the
items of a class, over all organizations or within each; the database keeps the rule without a race, and its message
names the other item only when the caller may read it. The duplicates report pairs the items that share an
identifier or have the same or a very similar name, within the caller's read scope.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import os
import random
import string
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg"):
        pytest.importorskip(_module)

import psycopg

from cairn import demo, migrate
from cairn.cmdb import store
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, claims, mint, oidc, run
from test_tenancy_rls import build

ROOT = Path(__file__).resolve().parents[1]
ACTOR = {"X-Actor": "ivo", "X-Change-Reason": "identifier test", "X-Change-Ticket": "CHG-33"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("identifiers-key-1")


def _new_database(postgres: Postgres, prefix: str) -> str:
    name = f"{prefix}_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    return url


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "identifiers")


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


def token(key: TestKey, user: str, *roles: str) -> str:
    return mint(key, claims(realm_access={"roles": list(roles)}, preferred_username=user, sub=f"sub-{user}"))


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body) if reply.body is not None else {}


def rows(reply: Answer) -> list[dict[str, object]]:
    assert reply.status == 200, (reply.status, reply.body)
    assert isinstance(reply.body, list), reply.body
    return [as_dict(x) for x in reply.body]


def refused(reply: Answer, code: int, *words: str) -> str:
    assert reply.status == code, (reply.status, reply.body)
    text = json.dumps(reply.body)
    for word in words:
        assert word in text, (word, text)
    return text


def idents(ci: dict[str, object]) -> dict[str, str]:
    """kind -> normalized value of the identifiers of a CI as the API gives it."""
    found = ci["identifiers"]
    assert isinstance(found, list)
    return {str(as_dict(i)["kind"]): str(as_dict(i)["normalized"]) for i in found}


async def new_ci(api: Api, cls: str, name: str, tok: str | None = None, **fields: object) -> Answer:
    body = {"class": cls, "name": name, "lifecycle": "active", **fields}
    return await api("POST", "/cis", body=body, headers=ACTOR, token=tok)


async def rule(api: Api, cls: str, tok: str | None = None, **fields: object) -> Answer:
    return await api("POST", "/uniqueness-rules", body={"class": cls, **fields}, headers=ACTOR, token=tok)


def pairs(reply: Answer) -> list[tuple[str, str, list[str]]]:
    report = ok(reply)
    found = report["pairs"]
    assert isinstance(found, list)
    out = []
    for p in found:
        pair = as_dict(p)
        reasons = pair["reasons"]
        assert isinstance(reasons, list)
        out.append((str(as_dict(pair["a"])["name"]), str(as_dict(pair["b"])["name"]),
                    [str(as_dict(r)["reason"]) for r in reasons]))  # fmt: skip
    return out


# --- Identifiers -----------------------------------------------------------------------------------------------------


def test_identifiers_are_normalized_per_kind_kept_on_the_item_and_in_its_history(database: str) -> None:
    async def scenario(api: Api) -> None:
        kinds = {str(k["code"]): k for k in rows(await api("GET", "/identifier-kinds"))}
        assert {"serial_number", "asset_tag", "hostname", "mac_address", "cloud_resource_id", "external_key"} <= set(
            kinds
        )
        assert kinds["mac_address"]["normalize"] == "mac" and kinds["hostname"]["normalize"] == "fqdn"

        given = [
            {"kind": "serial_number", "value": " cz-123 "},
            {"kind": "hostname", "value": "Web01.Example.COM."},
            {"kind": "mac_address", "value": "00-50-56-AB-CD-EF", "source": "vcenter"},
            {"kind": "external_key", "value": "Asset-42"},
        ]
        srv = ok(await new_ci(api, "server", "web01", identifiers=given), 201)
        assert idents(srv) == {
            "serial_number": "CZ-123",
            "hostname": "web01.example.com",
            "mac_address": "00:50:56:ab:cd:ef",
            "external_key": "Asset-42",
        }
        mac = next(as_dict(i) for i in srv["identifiers"] if as_dict(i)["kind"] == "mac_address")  # type: ignore[union-attr]
        assert mac["value"] == "00-50-56-AB-CD-EF" and mac["source"] == "vcenter" and mac["kind_label"] == "MAC address"
        assert idents(ok(await api("GET", f"/cis/{srv['id']}"))) == idents(srv)
        listed = rows(await api("GET", f"/cis/{srv['id']}/identifiers"))
        assert [i["kind"] for i in listed][:2] == ["serial_number", "hostname"]  # in the order of the kinds

        # Not valid for its kind, unknown kind, or an identifier the item has already.
        refused(await new_ci(api, "server", "bad", identifiers=[{"kind": "mac_address", "value": "00:50"}]), 422,
                "is not a valid MAC address")  # fmt: skip
        refused(await new_ci(api, "server", "bad", identifiers=[{"kind": "nothing", "value": "x"}]), 422,
                "unknown identifier kind")  # fmt: skip
        refused(await new_ci(api, "server", "bad", identifiers=[{"kind": "hostname", "value": "a b"}]), 422)
        assert ok(await api("GET", "/cis?q=bad"))["total"] == 0  # nothing was written
        path = f"/cis/{srv['id']}/identifiers"
        refused(await api("POST", path, body={"kind": "serial_number", "value": "CZ-123"}, headers=ACTOR), 409,
                "has this serial number already")  # fmt: skip
        added = ok(await api("POST", path, body={"kind": "asset_tag", "value": "inv-7"}, headers=ACTOR), 201)
        assert added["normalized"] == "INV-7"

        # PATCH with a list: the list becomes the identifiers; an entry without source keeps the source.
        keep = [{"kind": "mac_address", "value": "0050.56ab.cdef"}, {"kind": "serial_number", "value": "CZ-999"}]
        patched = ok(await api("PATCH", f"/cis/{srv['id']}", body={"identifiers": keep}, headers=ACTOR))
        assert idents(patched) == {"mac_address": "00:50:56:ab:cd:ef", "serial_number": "CZ-999"}
        mac = next(as_dict(i) for i in patched["identifiers"] if as_dict(i)["kind"] == "mac_address")  # type: ignore[union-attr]
        assert mac["source"] == "vcenter" and mac["value"] == "0050.56ab.cdef" and mac["row_version"] == 2
        unchanged = ok(await api("PATCH", f"/cis/{srv['id']}", body={"lifecycle": "maintenance"}, headers=ACTOR))
        assert idents(unchanged) == idents(patched)

        serial = next(str(as_dict(i)["id"]) for i in patched["identifiers"] if as_dict(i)["kind"] == "serial_number")  # type: ignore[union-attr]
        assert (await api("DELETE", f"/cis/{srv['id']}/identifiers/{serial}", headers=ACTOR)).status == 204
        assert (await api("DELETE", f"/cis/{srv['id']}/identifiers/{serial}", headers=ACTOR)).status == 404
        unknown = "00000000-0000-0000-0000-000000000001"
        refused(await api("GET", f"/cis/{unknown}/identifiers"), 404)
        refused(await api("POST", f"/cis/{unknown}/identifiers", body={"kind": "hostname", "value": "x"}), 404)

        # History: every version of an identifier is in the history of the item, with its change set.
        versions = [v for v in rows(await api("GET", f"/cis/{srv['id']}/history")) if v["kind"] == "identifier"]
        ops = [(as_dict(v["diff"]).get("kind"), v["op"]) for v in versions]
        assert ([None, "serial_number"], "I") in ops and (["serial_number", None], "D") in ops
        assert any(v["op"] == "U" and "value" in as_dict(v["diff"]) for v in versions)
        added_serial = next(v for v in versions if as_dict(v["diff"]).get("kind") == [None, "serial_number"])
        assert as_dict(added_serial["refs"]) == {"serial_number": "Serial number"}
        assert as_dict(versions[-1]["change_set"])["ticket_ref"] == "CHG-33"

        # A deleted item keeps its identifiers as they were.
        assert (await api("DELETE", f"/cis/{srv['id']}", headers=ACTOR)).status == 204
        refused(await api("POST", path, body={"kind": "hostname", "value": "late"}, headers=ACTOR), 422, "deleted")

    run(open_mode(database), scenario)


def test_rights_on_identifiers_are_checked_by_the_database(database: str) -> None:
    async def scenario(api: Api) -> str:
        return str(ok(await new_ci(api, "server", "srv-1"), 201)["id"])

    srv = run(open_mode(database), scenario)
    with psycopg.connect(database) as conn:
        # A read-only role: changing the identifiers of an item is changing the item (CMD03).
        conn.execute(b"select cmdb.begin_change('ria', null, null, null, 'api', null, array['risk-manager'])")
        with pytest.raises(psycopg.Error) as caught:
            conn.execute(b"insert into cmdb.ci_identifier (ci_id, kind, value) values (%s, 'hostname', 'x')", (srv,))
        assert caught.value.sqlstate == "CMD03"
    with psycopg.connect(database) as conn:
        # Without a change set, nothing is written (the history needs one).
        with pytest.raises(psycopg.Error) as caught:
            conn.execute(b"insert into cmdb.ci_identifier (ci_id, kind, value) values (%s, 'hostname', 'x')", (srv,))
        assert caught.value.sqlstate == "CMD01"
    with psycopg.connect(database) as conn:
        # Only administrators change rules.
        conn.execute(b"select cmdb.begin_change('pia', null, null, null, 'api', null, array['product-owner'])")
        with pytest.raises(psycopg.Error) as caught:
            conn.execute(b"select cmdb.uniqueness_rule_create('server', 'serial_number', null, 'global')")
        assert caught.value.sqlstate == "CMD03"


# --- Uniqueness rules ------------------------------------------------------------------------------------------------


def test_uniqueness_rules_per_class_and_scope_are_kept_by_the_database(database: str, key: TestKey) -> None:
    async def scenario(api: Api) -> None:
        org_a = str(ok(await api("POST", "/organizations", body={"name": "Unit A"}, headers=ACTOR), 201)["id"])
        org_b = str(ok(await api("POST", "/organizations", body={"name": "Unit B"}, headers=ACTOR), 201)["id"])
        sn = [{"kind": "serial_number", "value": "SN-1"}]
        srv = ok(await new_ci(api, "server", "srv-1", identifiers=sn), 201)

        # A rule on `host` covers servers and virtual machines.
        made = ok(await rule(api, "host", identifier_kind="serial_number"), 201)
        assert made["scope"] == "global" and made["field_label"] == "serial number" and made["class"] == "host"
        refused(await rule(api, "host", identifier_kind="serial_number"), 409)
        text = refused(await new_ci(api, "virtual_machine", "vm-1", identifiers=[{"kind": "serial_number",
                                                                                 "value": " sn-1"}]), 409)  # fmt: skip
        assert 'Serial number \\"SN-1\\" is already used by the item \\"srv-1\\"' in text
        assert ok(await api("GET", "/cis?q=vm-1"))["total"] == 0  # the whole statement was undone
        vm = ok(await new_ci(api, "virtual_machine", "vm-1"), 201)
        refused(await api("POST", f"/cis/{vm['id']}/identifiers", body=sn[0], headers=ACTOR), 409, "srv-1")
        # Applications are not hosts: no rule for them.
        ok(await new_ci(api, "application", "app-1", identifiers=sn), 201)

        # A deleted item holds no value: it is free again.
        assert (await api("DELETE", f"/cis/{srv['id']}", headers=ACTOR)).status == 204
        ok(await api("POST", f"/cis/{vm['id']}/identifiers", body=sn[0], headers=ACTOR), 201)

        # A rule on the name, within each organization.
        ok(await rule(api, "server", attribute="name", scope="organization"), 201)
        ok(await new_ci(api, "server", "db-1", organization_id=org_a), 201)
        ok(await new_ci(api, "server", "DB-1 ", organization_id=org_b), 201)
        refused(await new_ci(api, "server", "db-1", organization_id=org_a), 409, "within an organization")
        moved = ok(await new_ci(api, "server", "db-1x", organization_id=org_a), 201)
        refused(await api("PATCH", f"/cis/{moved['id']}", body={"name": "Db-1"}, headers=ACTOR), 409)
        # Moving an item to another organization checks its values there.
        refused(await api("PATCH", f"/cis/{moved['id']}", body={"name": "db-1", "organization_id": org_b},
                          headers=ACTOR), 409)  # fmt: skip

        # A rule on an attribute: case and spaces around do not count.
        ok(await new_ci(api, "virtual_machine", "vm-2", attrs={"fqdn": "vm2.example"}), 201)
        ok(await rule(api, "host", attribute="fqdn"), 201)
        refused(await new_ci(api, "server", "srv-9", attrs={"fqdn": " VM2.example"}), 409, "Attribute FQDN")

        # A rule is refused while live items share a value; the message names some of them.
        ok(await new_ci(api, "application", "app-2", identifiers=sn), 201)
        text = refused(await rule(api, "application", identifier_kind="serial_number"), 422, "app-1", "app-2")
        assert "1 value(s)" in text
        refused(await rule(api, "nothing", identifier_kind="serial_number"), 422, "unknown class")
        refused(await rule(api, "server", identifier_kind="nothing"), 422, "unknown identifier kind")
        refused(await rule(api, "server", attribute="engine"), 422, "has no attribute")
        refused(await rule(api, "server", identifier_kind="serial_number", attribute="name"), 422, "one identifier")
        refused(await rule(api, "server", identifier_kind="serial_number", scope="planet"), 422)

        listed = rows(await api("GET", "/uniqueness-rules"))
        assert {("host", "serial_number", None, "global"), ("server", None, "name", "organization")} <= {
            (r["class"], r["identifier_kind"], r["attribute"], r["scope"]) for r in listed
        }
        first = next(r for r in listed if r["identifier_kind"] == "serial_number")
        assert (await api("DELETE", f"/uniqueness-rules/{first['id']}", headers=ACTOR)).status == 204
        assert (await api("DELETE", f"/uniqueness-rules/{first['id']}", headers=ACTOR)).status == 404
        ok(await new_ci(api, "server", "srv-2", identifiers=sn), 201)  # the rule is gone

        history = rows(await api("GET", "/uniqueness-rules/history"))
        assert (history[0]["op"], as_dict(history[0]["rule"])["identifier_kind"]) == ("D", "serial_number")
        assert as_dict(history[0]["rule"])["class"] == "host"
        assert as_dict(history[0]["change_set"])["actor"] == "ivo"

    run(open_mode(database), scenario)

    async def signed_in(api: Api) -> None:
        owner = token(key, "pia", "product-owner")
        refused(await rule(api, "server", owner, identifier_kind="asset_tag"), 403)
        assert rows(await api("GET", "/uniqueness-rules", token=owner))  # every role reads them
        admin = token(key, "ada", "admin")
        ok(await rule(api, "server", admin, identifier_kind="asset_tag"), 201)

    run(oidc(database), signed_in, FakeIssuer([key]))


def test_two_items_written_at_the_same_time_cannot_take_the_same_value(database: str) -> None:
    async def scenario(api: Api) -> tuple[str, str]:
        ok(await rule(api, "host", identifier_kind="serial_number"), 201)
        a = str(ok(await new_ci(api, "server", "srv-a"), 201)["id"])
        b = str(ok(await new_ci(api, "server", "srv-b"), 201)["id"])
        return a, b

    a, b = run(open_mode(database), scenario)
    insert = b"insert into cmdb.ci_identifier (ci_id, kind, value) values (%s, 'serial_number', 'RACE-1')"
    outcome: dict[str, object] = {}
    with psycopg.connect(database) as first:
        first.execute(b"select cmdb.begin_change('first')")
        first.execute(insert, (a,))  # not committed yet

        def second() -> None:
            with psycopg.connect(database) as conn:
                conn.execute(b"select cmdb.begin_change('second')")
                try:
                    conn.execute(insert, (b,))
                    conn.commit()
                    outcome["result"] = "written"
                except psycopg.Error as exc:
                    outcome["result"] = exc.sqlstate

        waiter = threading.Thread(target=second)
        waiter.start()
        time.sleep(0.5)
        assert waiter.is_alive(), "the second write must wait for the first transaction"
        first.commit()
        waiter.join(10)
    assert outcome["result"] == "CMD05"
    with psycopg.connect(database) as conn:
        row = conn.execute(b"select count(*) from cmdb.ci_identifier where normalized = 'RACE-1'").fetchone()
        assert row is not None and row[0] == 1


# --- Read isolation --------------------------------------------------------------------------------------------------


def test_identifiers_rules_and_duplicates_follow_the_read_scope(database: str, key: TestKey) -> None:
    e = build(database)

    async def setup(api: Api) -> None:
        # Sign-in off is trusted: identifiers on items of both units.
        sn = {"kind": "external_key", "value": "SHARED-KEY-1"}
        ok(await api("POST", f"/cis/{e.zeta_app}/identifiers", body=sn, headers=ACTOR), 201)
        ok(await api("POST", f"/cis/{e.alpha_app2}/identifiers", body=sn, headers=ACTOR), 201)
        ok(await api("POST", f"/cis/{e.alpha_app}/identifiers", body=sn, headers=ACTOR), 201)
        ok(await rule(api, "application", identifier_kind="serial_number"), 201)
        zeta_sn = {"kind": "serial_number", "value": "zeta-sn-1"}
        ok(await api("POST", f"/cis/{e.zeta_app}/identifiers", body=zeta_sn, headers=ACTOR), 201)
        ok(await api("POST", f"/cis/{e.alpha_app2}/identifiers", body={"kind": "serial_number", "value": "A-1"},
                     headers=ACTOR), 201)  # fmt: skip

    run(open_mode(database), setup)
    alma = token(key, "alma", "product-owner")

    async def as_alma(api: Api) -> None:
        def no_leak(reply: Answer) -> None:
            text = json.dumps(reply.body).lower()
            for canary in (*e.canaries(), "zeta-sn"):
                assert canary.lower() not in text, (canary, reply.body)

        # The identifiers of a hidden item are unknown.
        refused(await api("GET", f"/cis/{e.zeta_app}/identifiers", token=alma), 404)
        body = {"kind": "hostname", "value": "x"}
        refused(await api("POST", f"/cis/{e.zeta_app}/identifiers", body=body, headers=ACTOR, token=alma), 404)
        mine = rows(await api("GET", f"/cis/{e.alpha_app}/identifiers", token=alma))
        assert [i["normalized"] for i in mine] == ["SHARED-KEY-1"]

        # A value an item of another unit holds: refused, without naming it.
        taken = {"kind": "serial_number", "value": "ZETA-SN-1"}
        reply = await api("POST", f"/cis/{e.alpha_app}/identifiers", body=taken, headers=ACTOR, token=alma)
        text = refused(reply, 409, "already used by another item")
        assert "zeta-app" not in text.lower()
        # A value an item the caller may read holds: named.
        mine_sn = {"kind": "serial_number", "value": "a-1"}
        reply = await api("POST", f"/cis/{e.alpha_app}/identifiers", body=mine_sn, headers=ACTOR, token=alma)
        refused(reply, 409, "alpha-app2")

        # The duplicates report pairs only items the caller may read.
        report = await api("GET", "/reports/duplicates", token=alma)
        no_leak(report)
        found = pairs(report)
        assert ("alpha-app", "alpha-app2", ["identifier"]) in found or (
            "alpha-app2",
            "alpha-app",
            ["identifier"],
        ) in found
        assert all("zeta" not in a and "zeta" not in b for a, b, _ in found)
        for path in ("/uniqueness-rules", "/uniqueness-rules/history", "/identifier-kinds",
                     f"/cis/{e.alpha_app}/history", f"/cis/{e.alpha_app2}/identifiers"):  # fmt: skip
            reply = await api("GET", path, token=alma)
            assert reply.status == 200, (path, reply.body)
            no_leak(reply)

        # CSV: a value of another unit is not named in the check either.
        csv = "class,name,identifier:serial_number\napplication,alpha-app,ZETA-SN-1\n"
        result = await api("POST", "/imports/cis", body=csv, headers=ACTOR, token=alma)
        no_leak(result)
        refused(await api("POST", "/imports/cis?apply=true", body=csv, headers=ACTOR, token=alma), 409,
                "another item")  # fmt: skip

        # A scoped caller changes identifiers of its own items: the version of the item moves on (no lost update).
        before = ok(await api("GET", f"/cis/{e.alpha_app}", token=alma))["row_version"]
        host = {"kind": "hostname", "value": "alpha.example"}
        ok(await api("POST", f"/cis/{e.alpha_app}/identifiers", body=host, headers=ACTOR, token=alma), 201)
        after = ok(await api("GET", f"/cis/{e.alpha_app}", token=alma))["row_version"]
        assert after == int(str(before)) + 1
        stale = {"identifiers": [host], "row_version": before}
        refused(await api("PATCH", f"/cis/{e.alpha_app}", body=stale, headers=ACTOR, token=alma), 409)
        fresh = {"identifiers": [host], "row_version": after}
        assert ok(await api("PATCH", f"/cis/{e.alpha_app}", body=fresh, headers=ACTOR, token=alma))["row_version"] == (
            int(str(after)) + 1
        )

    run(oidc(database), as_alma, FakeIssuer([key]))

    async def as_admin(api: Api) -> None:
        admin = token(key, "ada", "admin")
        found = pairs(await api("GET", "/reports/duplicates", token=admin))
        names = {frozenset((a, b)) for a, b, _ in found}
        assert frozenset(("zeta-app", "alpha-app")) in names or frozenset(("zeta-app", "alpha-app2")) in names

    run(oidc(database), as_admin, FakeIssuer([key]))


# --- Duplicates report -----------------------------------------------------------------------------------------------


def test_duplicates_report_pairs_shared_identifiers_and_alike_names(database: str) -> None:
    async def scenario(api: Api) -> None:
        tag = [{"kind": "asset_tag", "value": "INV-1"}]
        for name in ("pc-old", "pc-new", "pc-spare"):
            ok(await new_ci(api, "server", name, identifiers=tag), 201)
        ok(await new_ci(api, "server", "web-01"), 201)
        ok(await new_ci(api, "server", "WEB01"), 201)
        ok(await new_ci(api, "application", "payroll-portal"), 201)
        ok(await new_ci(api, "application", "payrol-portal"), 201)
        ok(await new_ci(api, "virtual_machine", "web01"), 201)  # another class: not paired by name
        for n in range(1, 4):
            ok(await new_ci(api, "server", f"srv-000{n}"), 201)  # numbered names are not pairs
        gone = ok(await new_ci(api, "server", "pc-gone", identifiers=tag), 201)
        assert (await api("DELETE", f"/cis/{gone['id']}", headers=ACTOR)).status == 204

        report = ok(await api("GET", "/reports/duplicates"))
        found = pairs(await api("GET", "/reports/duplicates"))
        # Three items with one asset tag: each one paired with the first (2 pairs, not 3).
        by_tag = [(a, b) for a, b, r in found if r == ["identifier"]]
        assert len(by_tag) == 2 and by_tag[0][0] == by_tag[1][0] == "pc-old"
        assert found[0][2] == ["identifier"]  # shared identifiers first
        reasons = {frozenset((a, b)): r for a, b, r in found}
        assert reasons[frozenset(("web-01", "WEB01"))] == ["same_name"]
        assert reasons[frozenset(("payroll-portal", "payrol-portal"))] == ["similar_name"]
        assert not any(n.startswith("srv-") for pair in reasons for n in pair)
        assert all("pc-gone" not in pair for pair in reasons)
        assert report["total"] == len(found) == 4
        first = {k: v for k, v in as_dict(as_dict(report["pairs"][0])["reasons"][0]).items() if v is not None}  # type: ignore[index]
        assert first == {"reason": "identifier", "kind": "asset_tag", "value": "INV-1"}
        similar = next(p for p in report["pairs"] if as_dict(as_dict(p)["a"])["class"] == "application")  # type: ignore[union-attr]
        assert 0.8 <= float(as_dict(as_dict(similar)["reasons"][0])["similarity"]) <= 1  # type: ignore[index,arg-type]

        assert {frozenset((a, b)) for a, b, _ in pairs(await api("GET", "/reports/duplicates?class=application"))} == {
            frozenset(("payroll-portal", "payrol-portal"))
        }
        page = ok(await api("GET", "/reports/duplicates?limit=1&offset=1"))
        assert page["total"] == 4 and len(page["pairs"]) == 1  # type: ignore[arg-type]
        refused(await api("GET", "/reports/duplicates?class=nothing"), 422, "unknown class")

    run(open_mode(database), scenario)


def test_duplicates_report_leaves_out_false_pairs_and_keeps_real_ones(database: str) -> None:
    """A value one source gives to 3 items, and kinds of item that are never the same, make no pair (ADR 0077)."""

    async def scenario(api: Api) -> None:
        def ident(kind: str, value: str, source: str | None = None) -> list[dict[str, str]]:
            return [{"kind": kind, "value": value} | ({"source": source} if source else {})]

        for n in range(4):  # simulated hosts: one source, one serial
            ok(await new_ci(api, "server", f"sim-{n}", identifiers=ident("serial_number", "SIM-1", "vcenter")), 201)
        ok(await new_ci(api, "container_platform", "lab", identifiers=ident("cloud_resource_id", "uid-1")), 201)
        ok(await new_ci(api, "namespace", "lab/kube-system", identifiers=ident("cloud_resource_id", "uid-1")), 201)
        # real: two sources; a server and a virtual machine; two by hand; one source twice (a rename).
        ok(await new_ci(api, "server", "a1", identifiers=ident("serial_number", "S-A", "vcenter")), 201)
        ok(await new_ci(api, "server", "a2", identifiers=ident("serial_number", "S-A", "tanium")), 201)
        ok(await new_ci(api, "server", "b1", identifiers=ident("serial_number", "S-B")), 201)
        ok(await new_ci(api, "virtual_machine", "b2", identifiers=ident("serial_number", "S-B")), 201)
        ok(await new_ci(api, "server", "c1", identifiers=ident("serial_number", "S-C")), 201)
        ok(await new_ci(api, "server", "c2", identifiers=ident("serial_number", "S-C")), 201)
        ok(await new_ci(api, "server", "old-name", identifiers=ident("serial_number", "S-D", "vcenter")), 201)
        ok(await new_ci(api, "server", "new-label", identifiers=ident("serial_number", "S-D", "vcenter")), 201)

        found = {frozenset((a, b)) for a, b, _ in pairs(await api("GET", "/reports/duplicates"))}
        assert found == {frozenset(p) for p in (("a1", "a2"), ("b1", "b2"), ("c1", "c2"), ("old-name", "new-label"))}

    run(open_mode(database), scenario)


# --- CSV import ------------------------------------------------------------------------------------------------------


def test_csv_import_adds_identifiers_and_checks_them(database: str) -> None:
    async def scenario(api: Api) -> None:
        ok(await rule(api, "host", identifier_kind="serial_number"), 201)
        ok(await new_ci(api, "server", "srv-old", identifiers=[{"kind": "serial_number", "value": "OLD-1"}]), 201)
        csv = (
            "class,name,identifier:serial_number,identifier:mac_address\n"
            "server,srv-1,sn-1,00:50:56:00:00:01\n"
            "server,srv-2,SN-1,\n"
            "server,srv-3,old-1,\n"
            "server,srv-4,,zz\n"
            "server,srv-old,old-1,\n"
        )
        result = ok(await api("POST", "/imports/cis", body=csv, headers=ACTOR))
        by_line = {r["line"]: r for r in result["rows"]}  # type: ignore[union-attr]
        assert "gives the serial number" in str(by_line[2]["messages"]) and "lines" in str(by_line[3]["messages"])
        assert 'already used by the item \\"srv-old\\"' in json.dumps(by_line[4]["messages"])
        assert "is not a valid MAC address" in str(by_line[5]["messages"])
        assert "(lines 4, 6)" in str(by_line[6]["messages"])

        refused(await api("POST", "/imports/cis", body="class,name,identifier:Bad Kind\nserver,x,1\n"), 422)
        unknown = ok(await api("POST", "/imports/cis", body="class,name,identifier:nothing\nserver,x,1\n"))
        assert 'unknown identifier kind \\"nothing\\"' in json.dumps(unknown["rows"])

        csv = (
            "class,name,identifier:serial_number,identifier:mac_address\n"
            "server,srv-1,sn-1,00:50:56:00:00:01\n"
            "server,srv-old,,005056000002\n"
        )
        applied = ok(await api("POST", "/imports/cis?apply=true", body=csv, headers=ACTOR))
        assert (applied["created"], applied["updated"]) == (1, 1)
        found = {str(i["name"]): i for i in as_dict(ok(await api("GET", "/cis?q=srv")))["items"]}  # type: ignore[union-attr]
        srv1 = ok(await api("GET", f"/cis/{found['srv-1']['id']}"))
        assert idents(srv1) == {"serial_number": "SN-1", "mac_address": "00:50:56:00:00:01"}
        assert {str(as_dict(i)["source"]) for i in srv1["identifiers"]} == {"csv"}  # type: ignore[union-attr]
        old = ok(await api("GET", f"/cis/{found['srv-old']['id']}"))
        assert idents(old) == {"serial_number": "OLD-1", "mac_address": "00:50:56:00:00:02"}
        again = ok(await api("POST", "/imports/cis", body=csv, headers=ACTOR))
        assert again["unchanged"] == 2

    run(open_mode(database), scenario)


def test_the_identifier_endpoints_are_in_the_committed_openapi() -> None:
    doc = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))
    paths = doc["paths"]
    assert {"get", "post"} <= set(paths["/cis/{ci_id}/identifiers"])
    assert "delete" in paths["/cis/{ci_id}/identifiers/{identifier_id}"]
    assert {"get", "post"} <= set(paths["/uniqueness-rules"])
    assert "delete" in paths["/uniqueness-rules/{rule_id}"]
    assert "get" in paths["/reports/duplicates"] and "get" in paths["/identifier-kinds"]
    assert "identifiers" in doc["components"]["schemas"]["CI"]["properties"]
    assert "identifiers" in doc["components"]["schemas"]["CIIn"]["properties"]


# --- Plan check on the large seed ------------------------------------------------------------------------------------

# About 80 ms on the large seed (ADR 0024); the margin is for slow CI machines.
REPORT_MS = 500


def test_duplicates_report_on_the_large_seed(postgres: Postgres) -> None:
    """The report on the large seed (about 5,000 CIs, 4,600 identifiers), as the owner and as a scoped caller: fast,
    and the four VMs that share a host name are found. Set CAIRN_DUPLICATES_EXPLAIN to a file name to keep the plans
    (docs/data-access.md rule 7)."""
    url = _new_database(postgres, "dups_large")
    assert demo.load(url, large=True) >= 5_000
    params: dict[str, object] = {"class": None, "limit": 200, "offset": 0}
    plans = []
    with psycopg.connect(url) as conn:
        count = conn.execute(b"select count(*) from cmdb.ci_identifier").fetchone()
        assert count is not None and count[0] >= 4_600
        sql = store.DUPLICATES.encode()
        conn.execute(sql, params).fetchone()  # warm
        start = time.perf_counter()
        row = conn.execute(sql, params).fetchone()
        elapsed_ms = (time.perf_counter() - start) * 1000
        assert row is not None and elapsed_ms < REPORT_MS, elapsed_ms
        report = row[0]
        hosts = {
            frozenset((p["a"]["name"], p["b"]["name"]))
            for p in report["pairs"]
            if p["reasons"][0]["kind"] == "hostname"
        }
        assert frozenset(("demo-big-vm-0499", "demo-big-vm-0500")) in hosts and len(hosts) == 4
        plan = "\n".join(r[0] for r in conn.execute(b"explain (analyze, buffers) " + sql, params))
        plans.append(f"-- duplicates ({elapsed_ms:.1f} ms)\n{plan}\n")

        # As a scoped caller that reads Demo Infrastructure (the owner of the virtual machines).
        scope = conn.execute(
            b"select array_agg(id)::text from party.party where kind = 'organization' "
            b"and external_id = 'demo-org-infra'"
        ).fetchone()
        assert scope is not None and scope[0]
        for setting, value in (("cairn.read_orgs", scope[0]), ("cairn.covered_orgs", scope[0])):
            conn.execute(b"select set_config(%s, %s, true)", (setting, value))
        conn.execute(b"select set_config('cairn.read_isolated', 'on', true)")
        conn.execute(b"set local role cairn_scoped")
        conn.execute(sql, params).fetchone()  # warm
        start = time.perf_counter()
        row = conn.execute(sql, params).fetchone()
        elapsed_ms = (time.perf_counter() - start) * 1000
        plan = "\n".join(r[0] for r in conn.execute(b"explain (analyze, buffers) " + sql, params))
        conn.execute(b"reset role")
        assert row is not None and elapsed_ms < REPORT_MS, ("scoped", elapsed_ms)
        assert row[0]["total"] >= 4
        plans.append(f"-- duplicates, scoped ({elapsed_ms:.1f} ms)\n{plan}\n")
    out = os.environ.get("CAIRN_DUPLICATES_EXPLAIN")
    if out:
        Path(out).write_text("\n".join(plans), encoding="utf-8")


# --- Review fixes ----------------------------------------------------------------------------------------------------

# A class of 2,000 items whose names have no digits took 12.7 s (every pair of names was compared). Now well under a
# second (about 200 ms here); the margin is for slow CI machines.
LARGE_GROUP_MS = 1_500


def _insert_servers(url: str, names: list[str]) -> None:
    """Servers with these names, in the default organization, written in one statement (fast)."""
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('loader')")
        conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, attrs) "
            b"select (select id from cmdb.ci_class where code = 'server'), n, 'active', '{}' "
            b"from unnest(%s::text[]) with ordinality as x(n, o) order by o",
            (names,),
        )
        conn.execute(b"analyze cmdb.ci")


def _names_without_digits(rnd: random.Random, count: int) -> list[str]:
    def word() -> str:
        return "".join(rnd.choice(string.ascii_lowercase) for _ in range(rnd.randint(3, 8)))

    return ["-".join(word() for _ in range(rnd.randint(1, 3))) for _ in range(count)]


def _report(conn: psycopg.Connection[tuple[object, ...]], limit: int = 200) -> tuple[dict[str, object], float]:
    params: dict[str, object] = {"class": None, "limit": limit, "offset": 0}
    sql = store.DUPLICATES.encode()
    conn.execute(sql, params).fetchone()  # warm
    start = time.perf_counter()
    row = conn.execute(sql, params).fetchone()
    elapsed_ms = (time.perf_counter() - start) * 1000
    assert row is not None
    return as_dict(row[0]), elapsed_ms


def _scoped(conn: psycopg.Connection[tuple[object, ...]]) -> None:
    """Read as a scoped caller (cairn_scoped) that reads every organization: row level security applies."""
    scope = conn.execute(b"select array_agg(id)::text from party.party where kind = 'organization'").fetchone()
    assert scope is not None and scope[0]
    for setting, value in (("cairn.read_orgs", scope[0]), ("cairn.covered_orgs", scope[0])):
        conn.execute(b"select set_config(%s, %s, true)", (setting, value))
    conn.execute(b"select set_config('cairn.read_isolated', 'on', true)")
    conn.execute(b"set local role cairn_scoped")


def test_duplicates_report_stays_fast_on_a_large_class_of_names_without_digits(database: str) -> None:
    """2,000 servers with names without digits (one group for the comparison of names), and a few typos and copies
    among them: the report finds them, fast, as the owner and as a scoped caller."""
    rnd = random.Random(33)  # noqa: S311 (test data, not a secret)
    names = _names_without_digits(rnd, 2_000)
    names += ["payroll-portal", "payrol-portal", "Laptop", "laptop", "LAPTOP"]
    _insert_servers(database, names)
    with psycopg.connect(database) as conn:
        for who in ("owner", "scoped"):
            if who == "scoped":
                _scoped(conn)
            report, elapsed_ms = _report(conn, limit=1000)
            assert elapsed_ms < LARGE_GROUP_MS, (who, elapsed_ms)
            found = {
                frozenset((str(as_dict(as_dict(p)["a"])["name"]), str(as_dict(as_dict(p)["b"])["name"]))):
                [str(as_dict(r)["reason"]) for r in as_list(as_dict(p)["reasons"])]
                for p in as_list(report["pairs"])
            }  # fmt: skip
            assert found[frozenset(("payroll-portal", "payrol-portal"))] == ["similar_name"], who
            # Items with the same name are paired with the oldest of them: 2 pairs, not 3.
            laptops = [pair for pair, reasons in found.items() if reasons == ["same_name"]]
            assert len(laptops) == 2 and len(laptops[0] & laptops[1]) == 1, (who, laptops)
            assert report["total"] == len(found), who


def test_the_candidate_filter_of_names_finds_every_similar_pair(database: str) -> None:
    """A group of more than 50 names goes through the filter of candidates: it finds the same pairs as a
    comparison of every pair (pg_trgm similarity of at least 0.8)."""
    rnd = random.Random(7)  # noqa: S311 (test data, not a secret)
    base = _names_without_digits(rnd, 150)
    names = list(base)
    for b in base:  # a typo of each name: a letter dropped, changed, doubled or a space added
        i = rnd.randrange(len(b))
        names.append(b[:i] + rnd.choice(["", "x", b[i] * 2, " "]) + b[i + 1 :])
    _insert_servers(database, names)
    with psycopg.connect(database) as conn:
        report, _ = _report(conn, limit=1000)
        got = {
            (str(as_dict(as_dict(p)["a"])["id"]), str(as_dict(as_dict(p)["b"])["id"]))
            for p in as_list(report["pairs"])
            if any(as_dict(r)["reason"] == "similar_name" for r in as_list(as_dict(p)["reasons"]))
        }
        every = {
            (str(a), str(b))
            for a, b in conn.execute(
                b"with n as (select id, created_at, lower(name) as l, "
                b"lower(regexp_replace(name, '[^[:alnum:]]', '', 'g')) as t from cmdb.ci where deleted_at is null) "
                b"select a.id, b.id from n a join n b on (b.created_at, b.id) > (a.created_at, a.id) "
                b"where a.t <> b.t and similarity(a.l, b.l) >= 0.8"
            )
        }
        assert len(every) > 20 and got == every


def as_list(value: object) -> list[object]:
    assert isinstance(value, list), value
    return value


def test_a_change_of_identifiers_raises_the_version_of_the_item(database: str) -> None:
    """No lost update: a client that sends a full list of identifiers read before someone else changed them gets
    409. Every way of changing identifiers raises the row_version of the item, once per request."""

    async def scenario(api: Api) -> None:
        sn = [{"kind": "serial_number", "value": "SN-1"}]
        srv = ok(await new_ci(api, "server", "srv-1", identifiers=sn), 201)
        assert srv["row_version"] == 1  # created with its identifiers: one version
        path = f"/cis/{srv['id']}"
        stale = srv["row_version"]

        # Someone adds an identifier: the version of the item moves on.
        tag = {"kind": "asset_tag", "value": "INV-1"}
        added = ok(await api("POST", f"{path}/identifiers", body=tag, headers=ACTOR), 201)
        now = ok(await api("GET", path))
        assert now["row_version"] == 2
        # The full list read before would remove that identifier: refused.
        body = {"identifiers": [*sn, {"kind": "hostname", "value": "srv-1.example"}], "row_version": stale}
        refused(await api("PATCH", path, body=body, headers=ACTOR), 409)
        assert idents(ok(await api("GET", path))) == {"serial_number": "SN-1", "asset_tag": "INV-1"}

        # With the current version it is written, and the answer gives the version after the identifiers.
        body["row_version"] = now["row_version"]
        patched = ok(await api("PATCH", path, body=body, headers=ACTOR))
        assert patched["row_version"] == 3 == ok(await api("GET", path))["row_version"]
        # A change of the item and of its identifiers in one request: one version.
        both = {"lifecycle": "maintenance", "identifiers": sn, "row_version": 3}
        patched = ok(await api("PATCH", path, body=both, headers=ACTOR))
        assert patched["row_version"] == 4 == ok(await api("GET", path))["row_version"]
        # The same list again changes nothing: same version.
        again = ok(await api("PATCH", path, body={"identifiers": sn, "row_version": 4}, headers=ACTOR))
        assert again["row_version"] == 4

        # Removing an identifier moves the version on too.
        assert (await api("DELETE", f"{path}/identifiers/{added['id']}", headers=ACTOR)).status in (204, 404)
        ok(await api("POST", f"{path}/identifiers", body=tag, headers=ACTOR), 201)
        listed = rows(await api("GET", f"{path}/identifiers"))
        tag_id = next(i["id"] for i in listed if i["kind"] == "asset_tag")
        before = ok(await api("GET", path))["row_version"]
        assert (await api("DELETE", f"{path}/identifiers/{tag_id}", headers=ACTOR)).status == 204
        assert ok(await api("GET", path))["row_version"] == int(str(before)) + 1

        # The CSV import too, for a row that only adds an identifier to an existing item.
        before = ok(await api("GET", path))["row_version"]
        csv = "class,name,identifier:hostname\nserver,srv-1,srv-1.example\n"
        applied = ok(await api("POST", "/imports/cis?apply=true", body=csv, headers=ACTOR))
        assert applied["updated"] == 1
        assert ok(await api("GET", path))["row_version"] == int(str(before)) + 1

        # The history shows the identifiers, not the empty versions of the item that only raised its version.
        history = rows(await api("GET", f"{path}/history"))
        assert all(as_dict(v["diff"]) for v in history if v["kind"] == "ci")
        assert [v["op"] for v in history if v["kind"] == "ci"] == ["I", "U"]  # created, then maintenance

    run(open_mode(database), scenario)


def _wait_then(database: str, first: bytes, first_args: tuple[object, ...], second: bytes,
               second_args: tuple[object, ...]) -> object:  # fmt: skip
    """Run `first` in a transaction left open, then `second` in another one, which must wait; commit the first and
    return what the second gave: "written" or the SQLSTATE of its error."""
    outcome: dict[str, object] = {}
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('first')")
        conn.execute(first, first_args)  # not committed yet

        def other() -> None:
            with psycopg.connect(database) as other_conn:
                other_conn.execute(b"select cmdb.begin_change('second')")
                try:
                    other_conn.execute(second, second_args)
                    other_conn.commit()
                    outcome["result"] = "written"
                except psycopg.Error as exc:
                    outcome["result"] = exc.sqlstate

        waiter = threading.Thread(target=other)
        waiter.start()
        time.sleep(0.5)
        assert waiter.is_alive(), "the second transaction must wait for the first"
        conn.commit()
        waiter.join(10)
        assert not waiter.is_alive()
    return outcome["result"]


ADD = b"select cmdb.ci_identifier_add(%s, 'serial_number', %s, null)"
RULE = b"select cmdb.uniqueness_rule_create('host', 'serial_number', null, 'global')"


def test_a_rule_created_while_an_item_is_written_sees_its_value(database: str) -> None:
    async def scenario(api: Api) -> tuple[str, str, str]:
        a = str(ok(await new_ci(api, "server", "srv-a", identifiers=[{"kind": "serial_number", "value": "R-1"}]),
                   201)["id"])  # fmt: skip
        b = str(ok(await new_ci(api, "server", "srv-b"), 201)["id"])
        c = str(ok(await new_ci(api, "server", "srv-c"), 201)["id"])
        return a, b, c

    _, b, c = run(open_mode(database), scenario)
    # The item is written first: the rule waits for it, then sees the shared value and is refused.
    assert _wait_then(database, ADD, (b, "r-1"), RULE, ()) == "CMD01"
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('fix')")
        conn.execute(b"delete from cmdb.ci_identifier where ci_id = %s", (b,))
        conn.commit()
    # The rule is written first: the item waits for it, then is refused by it.
    assert _wait_then(database, RULE, (), ADD, (c, "R-1")) == "CMD05"


def test_a_rule_deleted_while_an_item_is_written(database: str) -> None:
    """The write waits for the delete of the rule and then goes through (it failed with 23503 before: 422)."""

    async def scenario(api: Api) -> tuple[str, str]:
        made = ok(await rule(api, "host", identifier_kind="serial_number"), 201)
        return str(made["id"]), str(ok(await new_ci(api, "server", "srv-a"), 201)["id"])

    rule_id, srv = run(open_mode(database), scenario)
    delete = b"delete from cmdb.uniqueness_rule where id = %s"
    assert _wait_then(database, delete, (int(rule_id),), ADD, (srv, "D-1")) == "written"
    with psycopg.connect(database) as conn:
        row = conn.execute(b"select count(*) from cmdb.ci_unique_key").fetchone()
        assert row is not None and row[0] == 0


def test_moving_an_item_and_a_new_value_at_the_same_time(database: str) -> None:
    async def scenario(api: Api) -> tuple[str, str, str]:
        org_a = str(ok(await api("POST", "/organizations", body={"name": "Unit A"}, headers=ACTOR), 201)["id"])
        org_b = str(ok(await api("POST", "/organizations", body={"name": "Unit B"}, headers=ACTOR), 201)["id"])
        ok(await rule(api, "server", attribute="name", scope="organization"), 201)
        moving = str(ok(await new_ci(api, "server", "web", organization_id=org_b), 201)["id"])
        return org_a, org_b, moving

    org_a, _, moving = run(open_mode(database), scenario)
    move = b"update cmdb.ci set org_id = %s where id = %s"
    create = (
        b"insert into cmdb.ci (class_id, name, lifecycle, attrs, org_id) "
        b"select id, 'WEB', 'active', '{}', %s from cmdb.ci_class where code = 'server'"
    )
    # The move into Unit A is not committed yet: a new "WEB" in Unit A waits for it, then is refused.
    assert _wait_then(database, move, (org_a, moving), create, (org_a,)) == "CMD05"


def test_retired_items_keep_their_values_and_a_moved_item_frees_its_name(database: str) -> None:
    async def scenario(api: Api) -> None:
        org_a = str(ok(await api("POST", "/organizations", body={"name": "Unit A"}, headers=ACTOR), 201)["id"])
        org_b = str(ok(await api("POST", "/organizations", body={"name": "Unit B"}, headers=ACTOR), 201)["id"])
        ok(await rule(api, "host", identifier_kind="serial_number"), 201)
        ok(await rule(api, "server", attribute="name", scope="organization"), 201)

        # A retired item is still live: it keeps its values.
        sn = [{"kind": "serial_number", "value": "OLD-1"}]
        old = ok(await new_ci(api, "server", "old-1", identifiers=sn, organization_id=org_a), 201)
        ok(await api("PATCH", f"/cis/{old['id']}", body={"lifecycle": "retired"}, headers=ACTOR))
        refused(await new_ci(api, "virtual_machine", "vm-1", identifiers=sn), 409, "old-1")

        # A server takes a name once the item that held it moved to another organization.
        web = ok(await new_ci(api, "server", "web", organization_id=org_a), 201)
        refused(await new_ci(api, "server", "Web", organization_id=org_a), 409, "within an organization")
        ok(await api("PATCH", f"/cis/{web['id']}", body={"organization_id": org_b}, headers=ACTOR))
        ok(await new_ci(api, "server", "Web", organization_id=org_a), 201)

    run(open_mode(database), scenario)


def test_csv_dry_run_checks_name_and_attribute_rules_and_new_items_without_organization(database: str) -> None:
    async def scenario(api: Api) -> None:
        ok(await rule(api, "host", attribute="name", scope="organization"), 201)
        ok(await rule(api, "host", attribute="fqdn"), 201)
        ok(await new_ci(api, "server", "db-1", attrs={"fqdn": "db1.example"}), 201)  # the default organization
        csv = (
            "class,name,fqdn\n"
            "virtual_machine,DB-1,\n"  # a new item, no organization: the default one, where "db-1" is
            "server,web-x,\n"
            "virtual_machine,WEB-X,\n"  # twice in the file
            "virtual_machine,vm-1,DB1.example\n"  # the FQDN of db-1 (case does not count)
            "server,ok-1,ok1.example\n"
        )
        result = ok(await api("POST", "/imports/cis", body=csv, headers=ACTOR))
        by_line = {r["line"]: r for r in result["rows"]}  # type: ignore[union-attr]
        assert 'the name \\"db-1\\" is already used by the item \\"db-1\\"' in json.dumps(by_line[2]["messages"])
        assert "gives the name" in str(by_line[3]["messages"]) and "(lines 3, 4)" in str(by_line[4]["messages"])
        assert "already used by the item" in str(by_line[5]["messages"]) and "FQDN" in str(by_line[5]["messages"])
        assert by_line[6]["action"] == "create" and result["errors"] == 4

    run(open_mode(database), scenario)


def test_attribute_rules_compare_mac_addresses_and_numbers_as_values(database: str) -> None:
    async def scenario(api: Api) -> None:
        for code, label, data_type in (("nic_mac", "NIC MAC", "mac"), ("asset_no", "Asset number", "decimal"),
                                       ("long_key", "Long key", "string")):  # fmt: skip
            body = {"code": code, "label": label, "data_type": data_type}
            ok(await api("POST", "/metamodel/classes/server/attributes", body=body, headers=ACTOR), 201)
            ok(await rule(api, "server", attribute=code), 201)
        ok(await new_ci(api, "server", "a", attrs={"nic_mac": "00:50:56:aa:bb:cc", "asset_no": 1.5}), 201)
        refused(await new_ci(api, "server", "b", attrs={"nic_mac": "00-50-56-AA-BB-CC"}), 409, "NIC MAC")
        refused(await new_ci(api, "server", "c", attrs={"asset_no": 1.50}), 409, "Asset number")
        refused(await new_ci(api, "server", "d", attrs={"asset_no": 15e-1}), 409, "Asset number")
        ok(await new_ci(api, "server", "e", attrs={"asset_no": 1.25}), 201)

        # A value past 1,000 characters is kept by its SHA-256; the message shows the start of the value.
        long = "k" * 1_500
        ok(await new_ci(api, "server", "f", attrs={"long_key": long}), 201)
        text = refused(await new_ci(api, "server", "g", attrs={"long_key": long}), 409, "k" * 100 + "...")
        assert "sha256" not in text and "k" * 101 not in text

    run(open_mode(database), scenario)

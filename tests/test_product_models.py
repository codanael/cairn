"""Lookup lists, product models and end-of-life dates (roadmap 3.2, ADR 0021, migration 0020).

Administrators edit lists of values; an attribute of type `lookup` takes its values from a list. Administrators and
importers edit manufacturers and product models; a CI points to its product model and to the model of its operating
system, of the kinds its class takes. The end of support of a CI comes from its models, filters the list of CIs and
feeds a report that follows the read scope of the caller.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import datetime
import json
import os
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

ACTOR = {"X-Actor": "mira", "X-Change-Reason": "product model test", "X-Change-Ticket": "CHG-32"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("product-models-key-1")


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
    yield _new_database(postgres, "product_models")


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


def token(key: TestKey, user: str, *roles: str) -> str:
    return mint(key, claims(realm_access={"roles": list(roles)}, preferred_username=user, sub=f"sub-{user}"))


def scalar(url: str, statement: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(statement.encode(), params).fetchone()
        assert row is not None
        return row[0]


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body) if reply.body is not None else {}


def rows(reply: Answer) -> list[dict[str, object]]:
    assert reply.status == 200, (reply.status, reply.body)
    assert isinstance(reply.body, list), reply.body
    return [as_dict(x) for x in reply.body]


def refused(reply: Answer, code: int, *words: str) -> None:
    assert reply.status == code, (reply.status, reply.body)
    text = json.dumps(reply.body)
    for word in words:
        assert word in text, (word, text)


def day(offset: int) -> str:
    """The day `offset` days from today, read now: a day read when the module loads is wrong after midnight."""
    return (datetime.date.today() + datetime.timedelta(days=offset)).isoformat()


async def manufacturer(api: Api, name: str, headers: dict[str, str] = ACTOR, tok: str | None = None) -> str:
    return str(ok(await api("POST", "/manufacturers", body={"name": name}, headers=headers, token=tok), 201)["id"])


async def model(api: Api, maker: str, name: str, kind: str, tok: str | None = None, **fields: object) -> str:
    body = {"manufacturer_id": maker, "name": name, "kind": kind, **fields}
    return str(ok(await api("POST", "/product-models", body=body, headers=ACTOR, token=tok), 201)["id"])


async def new_ci(api: Api, cls: str, name: str, **fields: object) -> Answer:
    body = {"class": cls, "name": name, "lifecycle": "active", **fields}
    return await api("POST", "/cis", body=body, headers=ACTOR)


def items(reply: Answer) -> list[dict[str, object]]:
    page = ok(reply)
    found = page["items"]
    assert isinstance(found, list)
    return [as_dict(i) for i in found]


# --- Lookup lists ----------------------------------------------------------------------------------------------------


def test_lookup_lists_feed_a_lookup_attribute_checked_by_the_api_and_the_csv_import(database: str) -> None:
    # The four-argument form of attr_value_ok still works (the fifth argument has a default).
    assert scalar(database, "select cmdb.attr_value_ok('string', null, null, '\"x\"')") is True

    async def scenario(api: Api) -> None:
        lists = {str(x["code"]): x for x in rows(await api("GET", "/lookup-lists"))}
        seeded = {str(as_dict(v)["code"]) for v in lists["os_family"]["values"]}  # type: ignore[union-attr]
        assert {"windows", "rhel", "aix", "linux_other"} <= seeded

        made = ok(await api("POST", "/lookup-lists", body={"code": "tier", "label": "Tier"}, headers=ACTOR), 201)
        assert made["values"] == [] and made["attributes"] == []
        refused(await api("POST", "/lookup-lists", body={"code": "tier", "label": "Again"}, headers=ACTOR), 409)
        for code, label, order in (("gold", "Gold", 10), ("silver", "Silver", 20), ("bronze", "Bronze", 30)):
            body = {"code": code, "label": label, "sort_order": order}
            value = ok(await api("POST", "/lookup-lists/tier/values", body=body, headers=ACTOR), 201)
            assert value["list"] == "tier" and value["active"] is True
        refused(await api("POST", "/lookup-lists/nothing/values", body={"code": "a", "label": "A"}), 404)
        refused(await api("POST", "/lookup-lists/tier/values", body={"code": "Bad Code", "label": "B"}), 422)

        # An attribute of type lookup needs a list, and only a lookup has one.
        attr = {"code": "tier", "label": "Tier", "data_type": "lookup"}
        path = "/metamodel/classes/application/attributes"
        refused(await api("POST", path, body=attr, headers=ACTOR), 422, "needs a list")
        refused(await api("POST", path, body=attr | {"lookup_list": "nothing"}, headers=ACTOR), 422, "unknown list")
        bad = {"code": "tier", "label": "Tier", "data_type": "string", "lookup_list": "tier"}
        refused(await api("POST", path, body=bad, headers=ACTOR), 422, "only an attribute of type lookup")
        created = ok(await api("POST", path, body=attr | {"lookup_list": "tier"}, headers=ACTOR), 201)
        assert created["lookup_list"] == "tier"
        defs = {str(a["code"]): a for a in rows(await api("GET", "/classes/application/attributes"))}
        assert defs["tier"]["lookup_list"] == "tier"
        assert [as_dict(v)["code"] for v in defs["tier"]["lookup_values"]] == ["gold", "silver", "bronze"]  # type: ignore[union-attr]
        assert "lookup_list" not in defs.get("criticality_note", {})  # other types have no lookup keys

        app = ok(await new_ci(api, "application", "billing", attrs={"tier": "gold"}), 201)
        refused(await new_ci(api, "application", "crm", attrs={"tier": "platinum"}), 422, "tier")
        refused(await new_ci(api, "application", "crm", attrs={"tier": "Gold"}), 422, "tier")  # the code, not the label

        # An inactive value is not offered any more, but the items that have it stay valid and may change.
        off = ok(await api("PATCH", "/lookup-lists/tier/values/gold", body={"active": False}, headers=ACTOR))
        assert off["active"] is False and off["label"] == "Gold"
        ok(await api("PATCH", f"/cis/{app['id']}", body={"lifecycle": "maintenance"}, headers=ACTOR))
        refused(await api("PATCH", "/lookup-lists/tier/values/nothing", body={"active": False}), 404)
        refused(await api("PATCH", "/lookup-lists/tier/values/silver", body={"code": "x"}), 422)

        # CSV: the code or the label of a value; anything else names the list.
        csv = "class,name,tier\napplication,portal,Silver\napplication,hr,bronze\napplication,erp,Diamond\n"
        result = ok(await api("POST", "/imports/cis", body=csv, headers=ACTOR))
        by_line = {r["line"]: r for r in result["rows"]}  # type: ignore[union-attr]
        assert by_line[2]["action"] == "create" and by_line[3]["action"] == "create"
        assert 'is not a value of the list "Tier"' in str(by_line[4]["messages"])
        csv = "class,name,tier\napplication,portal,Silver\n"
        ok(await api("POST", "/imports/cis?apply=true", body=csv, headers=ACTOR))
        portal = items(await api("GET", "/cis?q=portal"))[0]
        assert ok(await api("GET", f"/cis/{portal['id']}"))["attrs"] == {"tier": "silver"}

        # A change of type to lookup must fit every live value.
        ok(await api("POST", path, body={"code": "zone", "label": "Zone", "data_type": "string"}, headers=ACTOR), 201)
        ok(await new_ci(api, "application", "zoned", attrs={"zone": "silver"}), 201)
        ok(await new_ci(api, "application", "odd", attrs={"zone": "purple"}), 201)
        retype = {"data_type": "lookup", "lookup_list": "tier"}
        refused(await api("PATCH", f"{path}/zone", body=retype, headers=ACTOR), 422, "odd")

        # A list in use is not deleted; a value is never deleted.
        refused(await api("DELETE", "/lookup-lists/tier", headers=ACTOR), 422, "application.tier")
        ok(await api("POST", "/lookup-lists", body={"code": "spare", "label": "Spare"}, headers=ACTOR), 201)
        ok(await api("POST", "/lookup-lists/spare/values", body={"code": "a", "label": "A"}, headers=ACTOR), 201)
        assert (await api("DELETE", "/lookup-lists/spare", headers=ACTOR)).status == 204
        assert (await api("DELETE", "/lookup-lists/spare", headers=ACTOR)).status == 404
        changed = ok(await api("PATCH", "/lookup-lists/tier", body={"label": "Service tier"}, headers=ACTOR))
        assert changed["label"] == "Service tier" and as_dict(changed["attributes"][0])["code"] == "tier"  # type: ignore[index]

        history = rows(await api("GET", "/catalog/history"))
        assert ("lookup_value", "tier.gold", "U") in {(h["kind"], h["item"], h["op"]) for h in history}
        latest = as_dict(history[0]["change_set"])
        assert latest["actor"] == "mira" and latest["ticket_ref"] == "CHG-32"

    run(open_mode(database), scenario)
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('root', null, null, null, 'api', null, array['admin'])")
        with pytest.raises(psycopg.Error) as caught:
            conn.execute(b"delete from catalog.lookup_value where code = 'bronze'")
        assert caught.value.sqlstate == "CMD01"


# --- Product models --------------------------------------------------------------------------------------------------


def test_product_models_their_rules_and_the_end_of_support_of_items(database: str) -> None:
    async def scenario(api: Api) -> None:
        makers = {str(m["name"]): m for m in rows(await api("GET", "/manufacturers"))}
        assert {"Dell", "HPE", "Microsoft", "Red Hat"} <= set(makers)
        acme = await manufacturer(api, "Acme Systems")
        refused(await api("POST", "/manufacturers", body={"name": "acme systems"}, headers=ACTOR), 409)

        old_box = await model(api, acme, "Box 100", "hardware", end_of_support=day(-30))
        new_box = await model(api, acme, "Box 200", "hardware", end_of_support=day(2000), end_of_sale=day(100))
        linux8 = await model(api, acme, "Acme Linux", "os", version="8", end_of_support=day(60))
        linux9 = await model(api, acme, "Acme Linux", "os", version="9")
        refused(
            await api(
                "POST",
                "/product-models",
                body={"manufacturer_id": acme, "name": "acme linux", "version": "8", "kind": "os"},
                headers=ACTOR,
            ),
            409,
        )
        bad_dates = {"manufacturer_id": acme, "name": "Box 300", "kind": "hardware",
                     "end_of_sale": day(10), "end_of_support": day(5)}  # fmt: skip
        refused(await api("POST", "/product-models", body=bad_dates, headers=ACTOR), 422, "end of sale")
        unknown = {"manufacturer_id": "00000000-0000-0000-0000-000000000001", "name": "X", "kind": "os"}
        refused(await api("POST", "/product-models", body=unknown, headers=ACTOR), 422, "manufacturer")

        listed = {str(m["id"]): m for m in rows(await api("GET", "/product-models?q=acme"))}
        assert listed[old_box]["eol_status"] == "ended" and listed[linux8]["eol_status"] == "ending_soon"
        assert listed[new_box]["eol_status"] == "supported" and listed[linux9]["eol_status"] == "unknown"
        assert as_dict(listed[linux8]["manufacturer"])["name"] == "Acme Systems" and listed[linux8]["version"] == "8"
        assert [m["id"] for m in rows(await api("GET", f"/product-models?id={linux9}"))] == [linux9]
        assert {m["id"] for m in rows(await api("GET", "/product-models?kind=os&q=acme"))} == {linux8, linux9}
        assert [m["id"] for m in rows(await api("GET", "/product-models?eol_status=ended&q=acme"))] == [old_box]

        # The kind of a model fits the class of the item, in each field (rules inherited down the class tree).
        assert ok(await api("GET", "/classes/server/model-kinds")) == {
            "product_model": ["appliance", "hardware"], "os_model": ["os"]
        }  # fmt: skip
        assert ok(await api("GET", "/classes/application/model-kinds")) == {"product_model": [], "os_model": []}
        refused(await api("GET", "/classes/nothing/model-kinds"), 404)
        refused(await new_ci(api, "server", "srv-x", product_model_id=linux8), 422, "kind os", "allowed: appliance")
        refused(await new_ci(api, "application", "app-x", product_model_id=old_box), 422, "have no product model")
        refused(await new_ci(api, "virtual_machine", "vm-x", os_model_id=old_box), 422, "operating system")

        srv = ok(await new_ci(api, "server", "srv-1", product_model_id=old_box, os_model_id=linux9), 201)
        assert as_dict(srv["product_model"])["name"] == "Box 100" and as_dict(srv["os_model"])["version"] == "9"
        assert srv["eol_status"] == "ended" and srv["end_of_support"] == day(-30)
        vm = ok(await new_ci(api, "virtual_machine", "vm-1", os_model_id=linux8), 201)
        assert vm["eol_status"] == "ending_soon" and vm["product_model"] is None
        bare = ok(await new_ci(api, "virtual_machine", "vm-2"), 201)
        assert bare["eol_status"] == "unknown" and bare["end_of_support"] is None

        # A change of model is a version of the item; the history names the models.
        moved = ok(await api("PATCH", f"/cis/{srv['id']}", body={"product_model_id": new_box}, headers=ACTOR))
        assert moved["eol_status"] == "supported"  # Box 200 ends in 2000 days; Acme Linux 9 has no date
        assert as_dict(moved["os_model"])["id"] == linux9  # unchanged
        versions = rows(await api("GET", f"/cis/{srv['id']}/history"))
        last = versions[-1]
        assert as_dict(last["diff"])["product_model_id"] == [old_box, new_box]
        assert as_dict(last["refs"])[new_box] == "Acme Systems Box 200"
        cleared = ok(await api("PATCH", f"/cis/{srv['id']}", body={"os_model_id": None}, headers=ACTOR))
        assert cleared["os_model"] is None and as_dict(cleared["product_model"])["id"] == new_box

        # The list of items: end of support in each row, and filters on it and on a model.
        page = {str(i["name"]): i for i in items(await api("GET", "/cis?class=host"))}
        assert page["vm-1"]["eol_status"] == "ending_soon" and page["vm-1"]["end_of_support"] == day(60)
        assert page["vm-2"]["eol_status"] == "unknown"
        names = {str(i["name"]) for i in items(await api("GET", "/cis?eol_status=ending_soon&eol_status=ended"))}
        assert names == {"vm-1"}
        assert {str(i["name"]) for i in items(await api("GET", f"/cis?product_model={linux8}"))} == {"vm-1"}
        assert {str(i["name"]) for i in items(await api("GET", "/cis?eol_status=unknown&class=host"))} == {"vm-2"}
        counts = {str(m["id"]): m["items"] for m in rows(await api("GET", "/product-models?q=acme"))}
        assert counts[linux8] == 1 and counts[old_box] == 0 and counts[new_box] == 1

        # Dates change, the kind never does; a stale row_version is a conflict.
        current = {str(m["id"]): m for m in rows(await api("GET", f"/product-models?id={linux8}"))}[linux8]
        change = {"end_of_support": day(-1), "row_version": current["row_version"]}
        changed = ok(await api("PATCH", f"/product-models/{linux8}", body=change, headers=ACTOR))
        assert changed["eol_status"] == "ended" and changed["row_version"] == int(str(current["row_version"])) + 1
        refused(await api("PATCH", f"/product-models/{linux8}", body=change, headers=ACTOR), 409)
        refused(await api("PATCH", f"/product-models/{linux8}", body={"kind": "hardware"}, headers=ACTOR), 422)
        assert ok(await api("GET", f"/cis/{vm['id']}"))["eol_status"] == "ended"
        refused(await api("PATCH", "/product-models/00000000-0000-0000-0000-000000000001", body={"notes": "x"}), 404)

        # A model in use, by a live or a deleted item, is not deleted; a manufacturer with models neither.
        refused(await api("DELETE", f"/product-models/{linux8}", headers=ACTOR), 422, "items use this product model")
        assert (await api("DELETE", f"/cis/{vm['id']}", headers=ACTOR)).status == 204
        refused(await api("DELETE", f"/product-models/{linux8}", headers=ACTOR), 422, "deleted items count too")
        assert (await api("DELETE", f"/product-models/{old_box}", headers=ACTOR)).status == 204
        refused(await api("DELETE", f"/manufacturers/{acme}", headers=ACTOR), 422, "has product models")
        spare = await manufacturer(api, "Spare Maker")
        assert (await api("DELETE", f"/manufacturers/{spare}", headers=ACTOR)).status == 204

        # Rules are data: a rule that live items need stays.
        rules = rows(await api("GET", "/product-model-rules"))
        assert {"class": "host", "class_label": "Host", "field": "os_model", "kind": "os"} in rules
        path = "/product-model-rules/server/product_model/hardware"
        refused(await api("DELETE", path, headers=ACTOR), 422, "need this rule")  # srv-1 is a Box 200
        rule = {"class": "application", "field": "product_model", "kind": "software"}
        ok(await api("POST", "/product-model-rules", body=rule, headers=ACTOR), 201)
        refused(await api("POST", "/product-model-rules", body=rule, headers=ACTOR), 409)
        assert ok(await api("GET", "/classes/application/model-kinds"))["product_model"] == ["software"]
        assert (await api("DELETE", "/product-model-rules/application/product_model/software")).status == 204
        refused(await api("POST", "/product-model-rules", body=rule | {"class": "nothing"}, headers=ACTOR), 422)

        kinds = {(h["kind"], h["op"]) for h in rows(await api("GET", "/catalog/history"))}
        assert {("manufacturer", "I"), ("product_model", "U"), ("product_model", "D"), ("model_rule", "D")} <= kinds

    run(open_mode(database), scenario)
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('root')")
        with pytest.raises(psycopg.Error) as caught:
            conn.execute(b"update catalog.product_model set kind = 'hardware' where kind = 'os'")
        assert caught.value.sqlstate == "CMD01"


def test_csv_import_names_the_product_model_and_the_operating_system(database: str) -> None:
    async def scenario(api: Api) -> None:
        acme = await manufacturer(api, "Acme Systems")
        box = await model(api, acme, "Box 100", "hardware", end_of_support=day(-30))
        await model(api, acme, "Acme Linux", "os", version="9", end_of_support=day(900))
        csv = (
            "class,name,product_model,os\n"
            "server,srv-1, acme systems / BOX 100 ,Acme Systems/Acme Linux/9\n"
            "server,srv-2,Acme Systems/Box 999,\n"
            "server,srv-3,,Acme Systems/Box 100\n"
            "virtual_machine,vm-1,Acme Systems/Box 100,\n"
        )
        result = ok(await api("POST", "/imports/cis", body=csv, headers=ACTOR))
        by_line = {r["line"]: r for r in result["rows"]}  # type: ignore[union-attr]
        assert by_line[2]["action"] == "create", by_line[2]
        assert "is unknown" in json.dumps(by_line[3]["messages"])
        assert "kind hardware cannot be the operating system" in json.dumps(by_line[4]["messages"])
        assert "allowed: appliance" in json.dumps(by_line[5]["messages"])
        ok(await api("POST", "/imports/cis?apply=true", body=csv.split("server,srv-2")[0], headers=ACTOR))
        srv = items(await api("GET", "/cis?q=srv-1"))[0]
        assert srv["eol_status"] == "ended"
        got = ok(await api("GET", f"/cis/{srv['id']}"))
        assert as_dict(got["product_model"])["id"] == box and as_dict(got["os_model"])["version"] == "9"
        # Unchanged when imported again; an update when only the model changes.
        again_csv = "class,name,product_model\nserver,srv-1,Acme Systems/Box 100\n"
        again = ok(await api("POST", "/imports/cis", body=again_csv))
        assert again["unchanged"] == 1
        await model(api, acme, "Box 200", "hardware")
        moved_csv = "class,name,product_model\nserver,srv-1,Acme Systems/Box 200\n"
        moved = ok(await api("POST", "/imports/cis", body=moved_csv))
        assert moved["updated"] == 1

    run(open_mode(database), scenario)


# --- Rights and read scope -------------------------------------------------------------------------------------------


def test_who_changes_lists_and_models_and_the_report_follows_the_read_scope(database: str, key: TestKey) -> None:
    e = build(database)  # reading by organization is on: other roles than admin run as cairn_scoped
    admin = token(key, "root", "admin")
    importer = token(key, "ivy", "importer")
    owner = token(key, "alma", "product-owner")  # unit A (Alpha Retail) only
    reader = token(key, "rita", "rssi")
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('setup')")
        conn.execute(b"insert into rights.org_grant (subject, org_id, level) values ('sub-ivy', %s, 'write')", (e.it,))

    async def scenario(api: Api) -> None:
        # Lists: administrators only. Manufacturers and models: administrators and importers (also as cairn_scoped).
        body = {"code": "tier", "label": "Tier"}
        for who in (importer, owner):
            refused(await api("POST", "/lookup-lists", body=body, token=who), 403, "administrator")
        ok(await api("POST", "/lookup-lists", body=body, token=admin, headers=ACTOR), 201)
        refused(await api("POST", "/manufacturers", body={"name": "Nope"}, token=owner), 403, "importer")
        acme = await manufacturer(api, "Acme Systems", tok=importer)
        old = await model(api, acme, "Box 100", "hardware", tok=importer, end_of_support=day(-10))
        soon = await model(api, acme, "Box 200", "hardware", tok=admin, end_of_support=day(100))
        refused(await api("PATCH", f"/product-models/{old}", body={"notes": "x"}, token=owner), 403)
        ok(await api("PATCH", f"/product-models/{old}", body={"notes": "End of life"}, token=importer))
        rule = {"class": "application", "field": "product_model", "kind": "software"}
        refused(await api("POST", "/product-model-rules", body=rule, token=importer), 403, "administrator")
        for who in (admin, importer, owner, reader):
            assert "tier" in {x["code"] for x in rows(await api("GET", "/lookup-lists", token=who))}
            assert old in {m["id"] for m in rows(await api("GET", "/product-models", token=who))}
            assert rows(await api("GET", "/product-model-rules", token=who))
            assert rows(await api("GET", "/catalog/history", token=who))

        # Items of two organizations on old models: each caller sees the ones of their read scope only.
        with psycopg.connect(database) as conn:
            conn.execute(b"select cmdb.begin_change('setup')")
            conn.execute(
                b"update cmdb.ci set product_model_id = %s where name = 'it-esx'", (old,)
            )  # IT Shared, read by everyone (shared_read)
            for name, org in (("alpha-srv", e.retail), ("zeta-srv", e.health)):
                conn.execute(
                    b"insert into cmdb.ci (class_id, name, lifecycle, org_id, product_model_id) "
                    b"select id, %s, 'active', %s, %s from cmdb.ci_class where code = 'server'",
                    (name, org, soon),
                )
        report = ok(await api("GET", "/reports/end-of-support", token=owner))
        seen = {as_dict(i["ci"])["name"]: i for i in report["items"]}  # type: ignore[union-attr]
        assert set(seen) == {"it-esx", "alpha-srv"} and report["total"] == 2
        assert seen["it-esx"]["eol_status"] == "ended" and seen["alpha-srv"]["eol_status"] == "ending_soon"
        assert list(seen) == ["it-esx", "alpha-srv"]  # earliest first
        assert "zeta" not in json.dumps(report)
        every = ok(await api("GET", "/reports/end-of-support", token=admin))
        assert {as_dict(i["ci"])["name"] for i in every["items"]} == {"it-esx", "alpha-srv", "zeta-srv"}  # type: ignore[union-attr]
        narrow = ok(await api("GET", "/reports/end-of-support?within_days=0", token=admin))
        assert {as_dict(i["ci"])["name"] for i in narrow["items"]} == {"it-esx"}  # type: ignore[union-attr]
        counts = {m["id"]: m["items"] for m in rows(await api("GET", "/product-models", token=owner))}
        assert counts[soon] == 1  # the item of unit B is not counted for unit A

    run(oidc(database), scenario, FakeIssuer([key]))


def test_who_may_not_write_and_a_model_used_by_a_hidden_item(database: str, key: TestKey) -> None:
    """AC4 for the other roles: an rssi changes no list, model or rule, a product owner no rule (403). A scoped
    importer cannot delete a model that an item they may not read uses, and the answer names no item."""
    e = build(database)
    importer = token(key, "ivy", "importer")
    owner = token(key, "alma", "product-owner")
    reader = token(key, "rita", "rssi")
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('setup')")
        conn.execute(b"insert into rights.org_grant (subject, org_id, level) values ('sub-ivy', %s, 'write')", (e.it,))

    async def scenario(api: Api) -> None:
        acme = await manufacturer(api, "Acme Systems", tok=importer)
        box = await model(api, acme, "Box 100", "hardware", tok=importer)
        rule = {"class": "application", "field": "product_model", "kind": "software"}
        writes = (
            ("POST", "/lookup-lists", {"code": "tier", "label": "Tier"}),
            ("POST", "/lookup-lists/os_family/values", {"code": "plan9", "label": "Plan 9"}),
            ("PATCH", "/lookup-lists/os_family/values/aix", {"label": "IBM AIX"}),
            ("POST", "/manufacturers", {"name": "Nope"}),
            ("POST", "/product-models", {"manufacturer_id": acme, "name": "Nope", "kind": "hardware"}),
            ("PATCH", f"/product-models/{box}", {"notes": "x"}),
            ("POST", "/product-model-rules", rule),
        )
        for method, path, body in writes:
            refused(await api(method, path, body=body, token=reader, headers=ACTOR), 403)
        refused(await api("DELETE", f"/product-models/{box}", token=reader, headers=ACTOR), 403)
        refused(await api("DELETE", "/product-model-rules/host/os_model/os", token=reader, headers=ACTOR), 403)
        refused(await api("POST", "/product-model-rules", body=rule, token=owner, headers=ACTOR), 403, "administrator")
        refused(await api("DELETE", "/product-model-rules/host/os_model/os", token=owner, headers=ACTOR), 403)
        assert "plan9" not in json.dumps(rows(await api("GET", "/lookup-lists", token=reader)))
        assert {"class": "host", "class_label": "Host", "field": "os_model", "kind": "os"} in rows(
            await api("GET", "/product-model-rules", token=reader)
        )

        # An item of Zeta Health, which the importer may not read, uses the model.
        with psycopg.connect(database) as conn:
            conn.execute(b"select cmdb.begin_change('setup')")
            conn.execute(
                b"insert into cmdb.ci (class_id, name, lifecycle, org_id, product_model_id) "
                b"select id, 'zeta-srv', 'active', %s, %s from cmdb.ci_class where code = 'server'",
                (e.health, box),
            )
        assert items(await api("GET", f"/cis?product_model={box}", token=importer)) == []
        counts = {m["id"]: m["items"] for m in rows(await api("GET", f"/product-models?id={box}", token=importer))}
        assert counts == {box: 0}
        answer = await api("DELETE", f"/product-models/{box}", token=importer, headers=ACTOR)
        refused(answer, 422, "items use this product model")
        assert "zeta" not in json.dumps(answer.body).lower()
        assert len(rows(await api("GET", f"/product-models?id={box}", token=importer))) == 1

    run(oidc(database), scenario, FakeIssuer([key]))


def test_review_fixes_null_manufacturer_history_of_a_deleted_list_and_history_writes(database: str) -> None:
    """A null manufacturer is refused with 422 (not 500); the values deleted with their list keep the code of the list
    in the history; a scoped caller cannot write a history row with a plain insert; the report gives each item the
    status of the item page (180 days), whatever its window."""

    async def scenario(api: Api) -> None:
        acme = await manufacturer(api, "Acme Systems")
        box = await model(api, acme, "Box 100", "hardware", end_of_support=day(300))
        refused(await api("PATCH", f"/product-models/{box}", body={"manufacturer_id": None}, headers=ACTOR), 422)
        got = rows(await api("GET", f"/product-models?id={box}"))[0]
        assert as_dict(got["manufacturer"])["id"] == acme and got["row_version"] == 1

        ok(await api("POST", "/lookup-lists", body={"code": "spare", "label": "Spare"}, headers=ACTOR), 201)
        for code in ("a", "b"):
            body = {"code": code, "label": code.upper()}
            ok(await api("POST", "/lookup-lists/spare/values", body=body, headers=ACTOR), 201)
        assert (await api("DELETE", "/lookup-lists/spare", headers=ACTOR)).status == 204
        history = rows(await api("GET", "/catalog/history"))
        gone = {(h["kind"], h["item_id"]) for h in history if h["op"] == "D"}
        assert {("lookup_list", "spare"), ("lookup_value", "spare.a"), ("lookup_value", "spare.b")} <= gone

        # Within 365 days the server is listed; its status is the one of the item page.
        srv = ok(await new_ci(api, "server", "srv-1", product_model_id=box), 201)
        assert srv["eol_status"] == "supported"
        report = ok(await api("GET", "/reports/end-of-support?within_days=365"))
        listed = {as_dict(i["ci"])["name"]: i for i in report["items"]}  # type: ignore[union-attr]
        assert listed["srv-1"]["eol_status"] == "supported"
        assert ok(await api("GET", "/reports/end-of-support"))["total"] == 0

    run(open_mode(database), scenario)
    with psycopg.connect(database) as conn:
        cs = conn.execute(b"select cmdb.begin_change('ivy', null, null, null, 'api', null, array['importer'])")
        row = cs.fetchone()
        assert row is not None
        conn.execute(b"set local role cairn_scoped")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                b"insert into catalog.history (change_set_id, kind, item_id, item, op, diff) "
                b"values (%s, 'manufacturer', 'x', 'Fake', 'I', '{}')",
                (row[0],),
            )


# --- Plan check on the large seed ------------------------------------------------------------------------------------

REPORT_MS = 2_000


def test_end_of_support_report_and_filter_on_the_large_seed(postgres: Postgres) -> None:
    """The report and the list filter on the large seed, as the owner: fast, and the report starts from the models.
    Set CAIRN_EOL_EXPLAIN to a file name to keep the plans (docs/data-access.md rule 7)."""
    url = _new_database(postgres, "eol_large")
    assert demo.load(url, large=True) >= 5_000
    with psycopg.connect(url) as conn:
        servers = conn.execute(
            b"select count(*) filter (where product_model_id is not null), count(*) from cmdb.ci c "
            b"join cmdb.ci_class k on k.id = c.class_id where k.code = 'server' and c.name like 'demo-big-%'"
        ).fetchone()
        assert servers is not None and servers[0] == servers[1] == 400
        plans = []
        cases = (
            ("report", store.END_OF_SUPPORT, {"within_days": 180, "limit": 200, "offset": 0}),
            ("filter", store.list_cis_sql(eol=True), {"q": None, "class": None, "limit": 50, "offset": 0,
                                                      "eol": ["ended"]}),
        )  # fmt: skip
        for label, sql, params in cases:
            conn.execute(sql.encode(), params).fetchone()  # warm
            start = time.perf_counter()
            row = conn.execute(sql.encode(), params).fetchone()
            elapsed_ms = (time.perf_counter() - start) * 1000
            assert row is not None and elapsed_ms < REPORT_MS, (label, elapsed_ms)
            assert int(row[0]["total"]) > 100, label
            plan = "\n".join(r[0] for r in conn.execute(b"explain (analyze, buffers) " + sql.encode(), params))
            plans.append(f"-- {label} ({elapsed_ms:.1f} ms)\n{plan}\n")

        # The same as a scoped caller (role cairn_scoped) that reads Demo Infrastructure (the owner of the servers
        # and virtual machines) and Demo Finance, as rights.set_caller sets them (migration 0016).
        scope = conn.execute(
            b"select array_agg(id)::text from party.party where kind = 'organization' "
            b"and external_id in ('demo-org-infra', 'demo-org-finance')"
        ).fetchone()
        assert scope is not None and scope[0]
        for setting, value in (("cairn.read_orgs", scope[0]), ("cairn.covered_orgs", scope[0])):
            conn.execute(b"select set_config(%s, %s, true)", (setting, value))
        conn.execute(b"select set_config('cairn.read_isolated', 'on', true)")
        for label, sql, params in cases:
            conn.execute(b"set local role cairn_scoped")
            conn.execute(sql.encode(), params).fetchone()  # warm
            start = time.perf_counter()
            row = conn.execute(sql.encode(), params).fetchone()
            elapsed_ms = (time.perf_counter() - start) * 1000
            plan = "\n".join(r[0] for r in conn.execute(b"explain (analyze, buffers) " + sql.encode(), params))
            conn.execute(b"reset role")
            assert row is not None and elapsed_ms < REPORT_MS, (label, "scoped", elapsed_ms)
            assert int(row[0]["total"]) > 100, (label, "scoped")
            plans.append(f"-- {label}, scoped ({elapsed_ms:.1f} ms)\n{plan}\n")
    out = os.environ.get("CAIRN_EOL_EXPLAIN")
    if out:
        Path(out).write_text("\n".join(plans), encoding="utf-8")

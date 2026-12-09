"""Attributes on relationships (roadmap 3.4, ADR 0024, migration 0023).

A relationship type declares typed attributes, with the types and the checks of the attributes of classes (lookup
lists included). The database checks the values of every relationship, keeps their versions in the history of the
relationship, applies the rights and the write scope of the relationship to a change of them, and shows them only
with the relationship (both ends readable). Administrators manage the definitions through the metamodel API. The CSV
import of relationships takes them as columns.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import time
from collections.abc import Iterator

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg"):
        pytest.importorskip(_module)

import psycopg

from cairn import migrate
from cairn.cmdb import csv_rows
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, claims, mint, oidc, run
from test_tenancy_rls import assert_no_leak, build

ACTOR = {"X-Actor": "lena", "X-Change-Reason": "link attributes test", "X-Change-Ticket": "CHG-34"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("link-attributes-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"link_attrs_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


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


async def new_ci(api: Api, cls: str, name: str, tok: str | None = None) -> str:
    body = {"class": cls, "name": name, "lifecycle": "active"}
    return str(ok(await api("POST", "/cis", body=body, headers=ACTOR, token=tok), 201)["id"])


async def link(api: Api, rel_type: str, source: str, target: str, tok: str | None = None, **attrs: object) -> Answer:
    body = {"rel_type": rel_type, "source_id": source, "target_id": target, "attrs": attrs}
    return await api("POST", "/relationships", body=body, headers=ACTOR, token=tok)


def rel_type(model: dict[str, object], code: str) -> dict[str, object]:
    found = model["rel_types"]
    assert isinstance(found, list)
    return next(as_dict(t) for t in found if as_dict(t)["code"] == code)


def codes(items: object) -> list[str]:
    assert isinstance(items, list)
    return [str(as_dict(i)["code"]) for i in items]


# --- Seed and definitions ---------------------------------------------------------------------------------------


def test_the_seed_has_a_data_flow_and_a_cable_with_their_attributes(database: str) -> None:
    async def scenario(api: Api) -> None:
        model = ok(await api("GET", "/metamodel"))
        flow = rel_type(model, "data_flow")
        assert flow["forward_label"] == "sends data to" and flow["impact_flows"] == "none"
        assert codes(flow["attributes"]) == ["direction", "port", "protocol"]
        protocol = next(as_dict(a) for a in as_dict_list(flow["attributes"]) if a["code"] == "protocol")
        assert protocol["data_type"] == "lookup" and protocol["lookup_list"] == "protocol"
        assert {"cable", "source_port", "target_port"} <= set(codes(rel_type(model, "cabled_to")["attributes"]))
        # A type without attributes keeps the shape it had.
        assert "attributes" not in rel_type(model, "runs_on")
        # The rules of a class give the attributes of their type, with the values of a list, for the forms.
        rules = rows(await api("GET", "/classes/application_instance/relationship-rules"))
        flow_rule = next(r for r in rules if r["rel_type"] == "data_flow" and r["direction"] == "outgoing")
        attrs = as_dict_list(flow_rule["attributes"])
        protocol = next(a for a in attrs if a["code"] == "protocol")
        assert {"https", "tcp"} <= {str(as_dict(v)["code"]) for v in as_dict_list(protocol["lookup_values"])}
        runs_on = next(r for r in rules if r["rel_type"] == "runs_on")
        assert runs_on["attributes"] == []
        # The seed is not a change of the metamodel.
        assert model["version"] == 0
        lists = rows(await api("GET", "/lookup-lists"))
        used = next(x for x in lists if x["code"] == "protocol")
        assert {"rel_type": "data_flow", "code": "protocol", "label": "Protocol"} in as_dict_list(
            used["rel_attributes"]
        )

    run(Settings(database_url=database), scenario)


def as_dict_list(value: object) -> list[dict[str, object]]:
    assert isinstance(value, list), value
    return [as_dict(v) for v in value]


def test_only_an_administrator_defines_attributes_and_the_rules_keep_the_values_valid(
    database: str, key: TestKey
) -> None:
    admin = token(key, "root", "admin")
    owner = token(key, "pat", "product-owner")
    base = "/metamodel/rel-types/runs_on/attributes"

    async def scenario(api: Api) -> None:
        port = {"code": "port", "label": "Port", "data_type": "int"}
        refused(await api("POST", base, body=port, headers=ACTOR, token=owner), 403)
        made = ok(await api("POST", base, body=port, headers=ACTOR, token=admin), 201)
        assert made == {
            "code": "port",
            "label": "Port",
            "data_type": "int",
            "enum_values": None,
            "ref_class": None,
            "is_required": False,
            "help_text": None,
        }
        refused(await api("POST", base, body=port, headers=ACTOR, token=admin), 409)
        refused(await api("POST", "/metamodel/rel-types/nope/attributes", body=port, headers=ACTOR, token=admin), 404)
        ref = {"code": "peer", "label": "Peer", "data_type": "ci_ref"}
        refused(await api("POST", base, body=ref, headers=ACTOR, token=admin), 422)
        reserved = {"code": "rel_type", "label": "Kind", "data_type": "string"}
        refused(await api("POST", base, body=reserved, headers=ACTOR, token=admin), 422, "reserved")
        no_list = {"code": "zone", "label": "Zone", "data_type": "lookup"}
        refused(await api("POST", base, body=no_list, headers=ACTOR, token=admin), 422, "list")

        vm = await new_ci(api, "virtual_machine", "vm-1", admin)
        srv = await new_ci(api, "server", "srv-1", admin)
        refused(await link(api, "runs_on", vm, srv, admin, port="22"), 422, "port")
        rel = ok(await link(api, "runs_on", vm, srv, admin), 201)

        # Required only once every live relationship of the type has a value.
        required = {"is_required": True}
        refused(await api("PATCH", f"{base}/port", body=required, headers=ACTOR, token=admin), 422, "vm-1 to srv-1")
        ok(await api("PATCH", f"/relationships/{rel['id']}", body={"attrs": {"port": 22}}, headers=ACTOR, token=admin))
        assert ok(await api("PATCH", f"{base}/port", body=required, headers=ACTOR, token=admin))["is_required"]
        vm2 = await new_ci(api, "virtual_machine", "vm-2", admin)
        refused(await link(api, "runs_on", vm2, srv, admin), 422, "requires", "port")
        # A new type must fit every live value.
        refused(
            await api("PATCH", f"{base}/port", body={"data_type": "bool"}, headers=ACTOR, token=admin),
            422,
            "does not fit",
        )
        changed = ok(await api("PATCH", f"{base}/port", body={"data_type": "decimal", "label": "Port number"},
                               headers=ACTOR, token=admin))  # fmt: skip
        assert changed["data_type"] == "decimal" and changed["label"] == "Port number"
        refused(await api("PATCH", f"{base}/nope", body={"label": "X"}, headers=ACTOR, token=admin), 404)

        history = rows(await api("GET", "/metamodel/history", token=admin))
        mine = [h for h in history if h["kind"] == "rel_attribute"]
        assert [h["item"] for h in mine][:2] == ["runs_on.port", "runs_on.port"]
        assert mine[-1]["op"] == "I" and as_dict(mine[-1]["change_set"])["ticket_ref"] == "CHG-34"
        model = ok(await api("GET", "/metamodel", token=owner))
        assert codes(rel_type(model, "runs_on")["attributes"]) == ["port"]

        # A list that a relationship attribute uses cannot be deleted.
        refused(await api("DELETE", "/lookup-lists/protocol", headers=ACTOR, token=admin), 422, "data_flow.protocol")

    run(oidc(database), scenario, FakeIssuer([key]))


# --- Values on relationships --------------------------------------------------------------------------------------


def test_values_are_checked_kept_with_history_and_changed_with_a_merge_patch(database: str) -> None:
    async def scenario(api: Api) -> None:
        web = await new_ci(api, "application_instance", "web-1")
        db = await new_ci(api, "database_instance", "db-1")
        api_inst = await new_ci(api, "application_instance", "api-1")
        refused(await link(api, "data_flow", web, api_inst, colour="red"), 422, "colour")
        refused(await link(api, "data_flow", web, api_inst, port="443"), 422, "port")
        refused(await link(api, "data_flow", web, api_inst, protocol="carrier-pigeon"), 422, "protocol")
        refused(await link(api, "data_flow", web, api_inst, direction="sideways"), 422, "direction")
        refused(await link(api, "runs_on", web, db, port=1), 422)  # no rule; and runs_on has no attribute
        flow = ok(await link(api, "data_flow", web, api_inst, protocol="https", port=443, direction="one way"), 201)
        assert flow["attrs"] == {"protocol": "https", "port": 443, "direction": "one way"}
        to_db = ok(await link(api, "data_flow", web, db, protocol="tcp", port=5432), 201)

        listed = rows(await api("GET", f"/cis/{web}/relationships"))
        mine = next(r for r in listed if r["id"] == flow["id"])
        assert mine["attrs"] == {"protocol": "https", "port": 443, "direction": "one way"}
        assert mine["row_version"] == 1 and mine["label"] == "sends data to"
        incoming = next(r for r in rows(await api("GET", f"/cis/{db}/relationships")) if r["id"] == to_db["id"])
        assert incoming["label"] == "receives data from" and as_dict(incoming["attrs"])["port"] == 5432

        path = f"/relationships/{flow['id']}"
        changed = ok(await api("PATCH", path, body={"attrs": {"port": 8443, "direction": None}, "row_version": 1},
                               headers=ACTOR))  # fmt: skip
        assert changed["attrs"] == {"protocol": "https", "port": 8443} and changed["row_version"] == 2
        refused(await api("PATCH", path, body={"attrs": {"port": 1}, "row_version": 1}, headers=ACTOR), 409)
        refused(await api("PATCH", path, body={"attrs": {"port": "x"}}, headers=ACTOR), 422)
        refused(await api("PATCH", path, body={"attrs": {"colour": "red"}}, headers=ACTOR), 422)
        refused(await api("PATCH", path, body={"rel_type": "runs_on", "attrs": {}}, headers=ACTOR), 422)
        same = ok(await api("PATCH", path, body={"attrs": {"port": 8443}}, headers=ACTOR))
        assert same["row_version"] == 2  # nothing changed: no version
        assert ok(await api("GET", path))["attrs"] == {"protocol": "https", "port": 8443}

        history = rows(await api("GET", f"/cis/{api_inst}/history"))
        versions = [h for h in history if h["kind"] == "relationship" and h["entity_id"] == flow["id"]]
        assert [v["op"] for v in versions] == ["I", "U"]
        assert as_dict(versions[1]["diff"]) == {"attrs.port": [443, 8443], "attrs.direction": ["one way", None]}
        assert as_dict(versions[1]["change_set"])["ticket_ref"] == "CHG-34"

        ok(await api("DELETE", path, headers=ACTOR), 204)
        refused(await api("PATCH", path, body={"attrs": {"port": 1}}, headers=ACTOR), 404)
        refused(await api("PATCH", "/relationships/00000000-0000-7000-8000-000000000000", body={"attrs": {}},
                          headers=ACTOR), 404)  # fmt: skip

    run(Settings(database_url=database), scenario)


def test_a_change_of_attributes_needs_the_link_right(database: str, key: TestKey) -> None:
    owner = token(key, "pat", "product-owner")
    auditor = token(key, "rose", "rssi")

    async def scenario(api: Api) -> None:
        web = await new_ci(api, "application_instance", "web-r", owner)
        other = await new_ci(api, "application_instance", "api-r", owner)
        flow = ok(await link(api, "data_flow", web, other, owner, port=80), 201)
        path = f"/relationships/{flow['id']}"
        refused(await api("PATCH", path, body={"attrs": {"port": 81}}, headers=ACTOR, token=auditor), 403)
        assert ok(await api("GET", path, token=auditor))["attrs"] == {"port": 80}
        assert (
            as_dict(ok(await api("PATCH", path, body={"attrs": {"port": 81}}, headers=ACTOR, token=owner))["attrs"])[
                "port"
            ]
            == 81
        )

    run(oidc(database), scenario, FakeIssuer([key]))


def test_attributes_follow_the_read_and_write_scope_of_the_relationship(database: str, key: TestKey) -> None:
    async def define(api: Api) -> None:
        body = {"code": "note", "label": "Note", "data_type": "string"}
        ok(await api("POST", "/metamodel/rel-types/runs_on/attributes", body=body, headers=ACTOR), 201)
        ok(await api("POST", "/metamodel/rel-types/depends_on/attributes", body=body, headers=ACTOR), 201)

    run(Settings(database_url=database), define)
    e = build(database)
    alma = token(key, "alma", "product-owner")
    zelda = token(key, "zelda", "product-owner")

    async def scenario(api: Api) -> None:
        mine = e.alpha_rels[0]  # alpha-inst runs on it-esx (shared, read only)
        changed = ok(await api("PATCH", f"/relationships/{mine}", body={"attrs": {"note": "rack 4"}}, headers=ACTOR,
                               token=alma))  # fmt: skip
        assert changed["attrs"] == {"note": "rack 4"}
        # Unit B's relationship, and the link between unit A and unit B: unknown to unit A.
        for hidden in e.zeta_rels:
            reply = await api("PATCH", f"/relationships/{hidden}", body={"attrs": {"note": "x"}}, headers=ACTOR,
                              token=alma)  # fmt: skip
            assert reply.status == 404, (reply.status, reply.body)
        ok(await api("PATCH", f"/relationships/{e.zeta_rels[0]}", body={"attrs": {"note": "zeta secret"}},
                     headers=ACTOR, token=zelda))  # fmt: skip
        for path in (f"/cis/{e.it_esx}/relationships", f"/cis/{e.it_esx}/history", f"/relationships/{mine}"):
            reply = await api("GET", path, token=alma)
            assert "zeta secret" not in json.dumps(reply.body)
            assert_no_leak(e, path, reply)
        listed = rows(await api("GET", f"/cis/{e.it_esx}/relationships", token=alma))
        assert [r["attrs"] for r in listed] == [{"note": "rack 4"}]

    run(oidc(database), scenario, FakeIssuer([key]))


def test_the_graph_gives_the_attributes_of_an_edge(database: str) -> None:
    async def scenario(api: Api) -> None:
        body = {"code": "port", "label": "Port", "data_type": "int"}
        ok(await api("POST", "/metamodel/rel-types/depends_on/attributes", body=body, headers=ACTOR), 201)
        app = await new_ci(api, "application_instance", "shop-1")
        db = await new_ci(api, "database_instance", "shop-db")
        plain = await new_ci(api, "application_instance", "batch-1")
        ok(await link(api, "depends_on", app, db, port=5432), 201)
        ok(await link(api, "depends_on", plain, db), 201)
        graph = ok(await api("GET", f"/cis/{db}/graph?direction=impact"))
        edges = {str(as_dict(x)["to"]): as_dict(x) for x in as_dict_list(graph["edges"])}
        assert edges[app]["attrs"] == {"port": 5432}
        assert "attrs" not in edges[plain]

    run(Settings(database_url=database), scenario)


# --- CSV import -----------------------------------------------------------------------------------------------------


def test_csv_reading_takes_attribute_columns() -> None:
    table = csv_rows.read(
        "source_class;source_name;rel_type;target_class;target_name;port;protocol\n"
        "application_instance;a;data_flow;application_instance;b;8443;HTTPS\n"
        "application_instance;a;data_flow;database_instance;c;;\n"
    )
    found = csv_rows.relationship_rows(table)
    assert found[0]["attrs"] == {"port": "8443", "protocol": "HTTPS"}
    assert found[1]["attrs"] == {}
    with pytest.raises(csv_rows.CsvError, match="not attribute codes"):
        csv_rows.relationship_rows(
            csv_rows.read("source_class,source_name,rel_type,target_class,target_name,Port Number\na,b,c,d,e,1\n")
        )


def test_the_csv_import_of_relationships_checks_and_writes_the_attributes(database: str) -> None:
    head = "source_class,source_name,rel_type,target_class,target_name,protocol,port,direction\n"

    async def scenario(api: Api) -> None:
        await new_ci(api, "application_instance", "csv-web")
        await new_ci(api, "application_instance", "csv-api")
        await new_ci(api, "database_instance", "csv-db")
        bad = (
            head
            + "application_instance,csv-web,data_flow,application_instance,csv-api,gopher,443,one way\n"
            + "application_instance,csv-web,data_flow,database_instance,csv-db,tcp,many,\n"
        )
        result = ok(await api("POST", "/imports/relationships", body=bad, headers=ACTOR))
        messages = json.dumps(result["rows"])
        assert result["errors"] == 2 and "Protocol" in messages and "a whole number" in messages
        good = (
            head
            + "application_instance,csv-web,data_flow,application_instance,csv-api,HTTPS,443,one way\n"
            + "application_instance,csv-web,data_flow,database_instance,csv-db,tcp,5432,\n"
        )
        dry = ok(await api("POST", "/imports/relationships", body=good, headers=ACTOR))
        assert dry["created"] == 2 and dry["applied"] is False
        done = ok(await api("POST", "/imports/relationships?apply=true", body=good, headers=ACTOR))
        assert done["applied"] is True and done["created"] == 2
        rel_id = str(as_dict_list(done["rows"])[0]["id"])
        assert ok(await api("GET", f"/relationships/{rel_id}"))["attrs"] == {
            "protocol": "https",
            "port": 443,
            "direction": "one way",
        }
        # Again with one new value and an empty cell: updated, the empty cell keeps its value; the other unchanged.
        again = (
            head
            + "application_instance,csv-web,data_flow,application_instance,csv-api,,8443,\n"
            + "application_instance,csv-web,data_flow,database_instance,csv-db,tcp,5432,\n"
        )
        second = ok(await api("POST", "/imports/relationships?apply=true", body=again, headers=ACTOR))
        assert (second["created"], second["updated"], second["unchanged"]) == (0, 1, 1)
        assert ok(await api("GET", f"/relationships/{rel_id}"))["attrs"] == {
            "protocol": "https",
            "port": 8443,
            "direction": "one way",
        }
        unknown = (
            "source_class,source_name,rel_type,target_class,target_name,colour\n"
            "application_instance,csv-web,data_flow,database_instance,csv-db,red\n"
        )
        refused(await api("POST", "/imports/relationships?apply=true", body=unknown, headers=ACTOR), 422, "colour")

    run(Settings(database_url=database), scenario)


def test_a_definition_is_read_as_a_scoped_caller(database: str, key: TestKey) -> None:
    """The definitions are data of no organization: a scoped caller reads them, and cannot change them."""
    e = build(database)
    alma = token(key, "alma", "product-owner")
    del e

    async def scenario(api: Api) -> None:
        model = ok(await api("GET", "/metamodel", token=alma))
        assert codes(rel_type(model, "data_flow")["attributes"]) == ["direction", "port", "protocol"]
        body = {"code": "x", "label": "X", "data_type": "string"}
        refused(await api("POST", "/metamodel/rel-types/data_flow/attributes", body=body, headers=ACTOR, token=alma),
                403)  # fmt: skip

    run(oidc(database), scenario, FakeIssuer([key]))

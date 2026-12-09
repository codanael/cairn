"""Changing the metamodel through the API (roadmap 3.1, ADR 0020, migration 0019), and the new attribute types.

Administrators add and change classes, attributes, relationship types and relationship rules. The database checks
the caller (403 for other roles) and the rules that keep the stored items valid (422 with a message), and keeps every
change in the history of the metamodel with its change set. A new class works at once through the API, the CSV import
and the rights, without code.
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
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, claims, mint, oidc, run
from test_tenancy_rls import build

ACTOR = {"X-Actor": "mira", "X-Change-Reason": "metamodel test", "X-Change-Ticket": "CHG-31"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("metamodel-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"metamodel_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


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


async def new_class(api: Api, code: str, parent: str = "ci", **fields: object) -> dict[str, object]:
    body = {"code": code, "label": code.replace("_", " ").capitalize(), "parent": parent, **fields}
    return ok(await api("POST", "/metamodel/classes", body=body, headers=ACTOR), 201)


async def new_attr(api: Api, cls: str, code: str, data_type: str, **fields: object) -> Answer:
    body = {"code": code, "label": code.replace("_", " ").capitalize(), "data_type": data_type, **fields}
    return await api("POST", f"/metamodel/classes/{cls}/attributes", body=body, headers=ACTOR)


async def new_ci(api: Api, cls: str, name: str, **attrs: object) -> Answer:
    body = {"class": cls, "name": name, "lifecycle": "active", "attrs": attrs}
    return await api("POST", "/cis", body=body, headers=ACTOR)


async def ci_id(api: Api, cls: str, name: str, **attrs: object) -> str:
    return str(ok(await new_ci(api, cls, name, **attrs), 201)["id"])


def metamodel_class(body: dict[str, object], code: str) -> dict[str, object]:
    classes = body["classes"]
    assert isinstance(classes, list)
    return next(as_dict(c) for c in classes if as_dict(c)["code"] == code)


# --- The new attribute types -----------------------------------------------------------------------------------------

VALID = {
    "url": ["https://wiki.example.org/runbooks/billing?x=1#top", "http://10.0.0.5:8080/", "HTTPS://Example.org"],
    "email": ["ops@example.org", "first.last+tag@mail.example.co.uk"],
    "phone": ["+33123456789", "+33 1 23 45 67 89", "+1 (555) 123-4567", "+49.30.1234567"],
    "duration": ["PT4H", "P2D", "P1Y2M3DT4H5M6S", "P2W", "PT0.5S", "PT30M"],
    "markdown": ["# Runbook\n\n<script>alert(1)</script> is stored as text", ""],
}
INVALID = {
    "url": [
        "javascript:alert(1)",
        "JAVASCRIPT:alert(1)",
        "data:text/html,<b>x</b>",
        "ftp://example.org/file",
        "//example.org/x",
        "https://",
        "https://exa mple.org",
        "https://user@evil.example",
        "example.org",
        42,
    ],
    "email": ["ops", "ops@", "@example.org", "ops@example..org", "a b@example.org", "ops@-example.org", 1],
    "phone": ["0123456789", "+0123456789", "+33 12", "+1234567890123456", "+33 1 23 45 67 89 ext", "+33--1"],
    "duration": ["P", "PT", "4h", "PT4", "P1DT", "P1H", "PT1D", "1 day", "P-1D"],
    "markdown": [12, True, {"a": 1}],
}


def test_each_new_type_takes_valid_values_and_refuses_the_others(database: str) -> None:
    for data_type, values in VALID.items():
        for value in values:
            assert scalar(database, "select cmdb.attr_value_ok(%s, null, null, %s)", data_type, json.dumps(value)), (
                data_type,
                value,
            )
    for data_type, values in INVALID.items():
        for value in values:
            assert (
                scalar(database, "select cmdb.attr_value_ok(%s, null, null, %s)", data_type, json.dumps(value)) is False
            ), (data_type, value)

    async def scenario(api: Api) -> None:
        await new_class(api, "web_service")
        for data_type in VALID:
            ok(await new_attr(api, "web_service", f"a_{data_type}", data_type), 201)
        good = {f"a_{t}": v[0] for t, v in VALID.items()}
        created = ok(await new_ci(api, "web_service", "portal", **good), 201)
        assert created["attrs"] == good
        for data_type, values in INVALID.items():
            reply = await new_ci(api, "web_service", f"bad-{data_type}", **{f"a_{data_type}": values[0]})
            refused(reply, 422, f"a_{data_type}")
        attrs = {str(a["code"]): a for a in rows(await api("GET", "/classes/web_service/attributes"))}
        assert {attrs[f"a_{t}"]["data_type"] for t in VALID} == set(VALID)

    run(open_mode(database), scenario)


# --- Only administrators -------------------------------------------------------------------------------------------


def test_only_an_administrator_changes_the_metamodel_and_every_role_reads_it(database: str, key: TestKey) -> None:
    e = build(database)  # reading by organization is on: other roles run as cairn_scoped
    admin = token(key, "root", "admin")
    writers = [token(key, "pat", "product-owner"), token(key, "ivy", "importer")]
    reader = token(key, "rita", "rssi")

    async def scenario(api: Api) -> None:
        body = {"code": "firewall", "label": "Firewall", "parent": "host"}
        for who in writers:
            refused(await api("POST", "/metamodel/classes", body=body, token=who), 403, "administrator")
            refused(await api("PATCH", "/metamodel/classes/server", body={"label": "X"}, token=who), 403)
            refused(await api("DELETE", "/metamodel/rel-rules/runs_on/software/host", token=who), 403)
            attr = {"code": "zone", "label": "Zone", "data_type": "string"}
            refused(await api("POST", "/metamodel/classes/server/attributes", body=attr, token=who), 403)
            rel = {"code": "backs_up", "forward_label": "backs up", "reverse_label": "is backed up by"}
            refused(await api("POST", "/metamodel/rel-types", body=rel, token=who), 403)
        refused(await api("POST", "/metamodel/classes", body=body, token=reader), 403)
        for who in [*writers, reader, admin]:
            model = ok(await api("GET", "/metamodel", token=who))
            assert metamodel_class(model, "server")["parent"] == "host"
            assert rows(await api("GET", "/metamodel/history", token=who)) == []
        made = ok(await api("POST", "/metamodel/classes", body=body, token=admin, headers=ACTOR), 201)
        assert made["parent"] == "host" and made["attributes"] == []
        changes = rows(await api("GET", "/metamodel/history", token=writers[0]))
        assert changes[0]["item"] == "firewall"
        change_set = as_dict(changes[0]["change_set"])
        assert change_set["actor"] == "root" and change_set["reason"] == "metamodel test"
        # Counts follow the read scope: the product owner of unit A does not count the items of unit B.
        mine = metamodel_class(ok(await api("GET", "/metamodel", token=writers[0])), "application")
        every = metamodel_class(ok(await api("GET", "/metamodel", token=admin)), "application")
        assert int(str(mine["items"])) < int(str(every["items"]))

    run(oidc(database), scenario, FakeIssuer([key]))
    assert e.retail  # the estate is there


def test_the_database_refuses_a_direct_change_with_the_roles_of_a_non_administrator(database: str) -> None:
    for table, statement in [
        ("ci_class", "update cmdb.ci_class set label = 'Box' where code = 'server'"),
        ("attr_def", "update cmdb.attr_def set label = 'Name' where code = 'fqdn'"),
        ("rel_type", "update cmdb.rel_type set forward_label = 'x' where code = 'runs_on'"),
        ("rel_rule", "delete from cmdb.rel_rule where max_targets is null"),
    ]:
        with psycopg.connect(database) as conn:
            conn.execute(b"select cmdb.begin_change('pat', null, null, null, 'api', null, array['product-owner'])")
            with pytest.raises(psycopg.Error) as caught:
                conn.execute(statement.encode())
            assert caught.value.sqlstate == "CMD03", table
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('root', null, null, null, 'api', null, array['admin'])")
        conn.execute(b"update cmdb.ci_class set label = 'Box' where code = 'server'")
    assert scalar(database, "select label from cmdb.ci_class where code = 'server'") == "Box"


# --- Classes -------------------------------------------------------------------------------------------------------


def test_class_rules_code_parent_abstract_deprecate_and_delete(database: str) -> None:
    async def scenario(api: Api) -> None:
        made = await new_class(api, "appliance", "host", description="A box from a vendor")
        assert made == {
            "code": "appliance", "label": "Appliance", "parent": "host", "description": "A box from a vendor",
            "is_abstract": False, "deprecated": False, "depth": 2, "items": 0, "attributes": [],
        }  # fmt: skip
        refused(await api("POST", "/metamodel/classes", body=made | {"items": 1}, headers=ACTOR), 422)
        again = {"code": "appliance", "label": "Again", "parent": "ci"}
        refused(await api("POST", "/metamodel/classes", body=again, headers=ACTOR), 409)
        bad = {"code": "x", "label": "X", "parent": "nothing"}
        refused(await api("POST", "/metamodel/classes", body=bad, headers=ACTOR), 422, "unknown parent class")
        refused(await api("POST", "/metamodel/classes", body=bad | {"code": "Bad-Code", "parent": "ci"}), 422)
        # The code and the parent are final: the patch has no such fields.
        refused(await api("PATCH", "/metamodel/classes/appliance", body={"code": "box"}, headers=ACTOR), 422)
        refused(await api("PATCH", "/metamodel/classes/appliance", body={"parent": "ci"}, headers=ACTOR), 422)
        refused(await api("PATCH", "/metamodel/classes/nothing", body={"label": "X"}, headers=ACTOR), 404)
        changed = ok(await api("PATCH", "/metamodel/classes/appliance", body={"label": "Vendor appliance"}))
        assert changed["label"] == "Vendor appliance" and changed["description"] == "A box from a vendor"

        # A class with live items cannot become abstract, nor be deleted: it is deprecated instead.
        box = await ci_id(api, "appliance", "box-1", fqdn="box-1.example.org")
        refused(
            await api("PATCH", "/metamodel/classes/appliance", body={"is_abstract": True}, headers=ACTOR),
            422,
            "cannot become abstract",
        )
        refused(await api("DELETE", "/metamodel/classes/appliance", headers=ACTOR), 422, "deprecate it instead")
        await new_class(api, "big_appliance", "appliance")
        deprecated = ok(await api("PATCH", "/metamodel/classes/appliance", body={"deprecated": True}, headers=ACTOR))
        assert deprecated["deprecated"] is True and deprecated["items"] == 1
        refused(await new_ci(api, "appliance", "box-2"), 422, "deprecated")
        refused(await new_ci(api, "big_appliance", "box-3"), 422, "deprecated")  # under a deprecated class
        ok(await api("PATCH", f"/cis/{box}", body={"lifecycle": "maintenance"}, headers=ACTOR))  # its items stay
        classes = {str(c["code"]): c for c in rows(await api("GET", "/classes"))}
        assert classes["big_appliance"]["deprecated"] is True and classes["server"]["deprecated"] is False
        refused(await api("PATCH", "/metamodel/classes/ci", body={"deprecated": True}, headers=ACTOR), 422, "root")
        refused(await new_class_reply(api, "tiny_appliance", "appliance"), 422, "deprecated")
        ok(await api("PATCH", "/metamodel/classes/appliance", body={"deprecated": False}, headers=ACTOR))
        ok(await new_ci(api, "appliance", "box-2"), 201)

        # A deleted item still counts: its history keeps its class.
        ok(await api("DELETE", f"/cis/{box}", headers=ACTOR), 204)
        refused(await api("DELETE", "/metamodel/classes/big_appliance", headers=ACTOR), 204)
        refused(await api("DELETE", "/metamodel/classes/appliance", headers=ACTOR), 422, "deprecate it instead")
        refused(await api("DELETE", "/metamodel/classes/big_appliance", headers=ACTOR), 404)

        # A class never used goes away with its attributes and rules.
        await new_class(api, "sensor")
        ok(await new_attr(api, "sensor", "unit", "string"), 201)
        rule = {"rel_type": "runs_on", "source_class": "sensor", "target_class": "host"}
        ok(await api("POST", "/metamodel/rel-rules", body=rule, headers=ACTOR), 201)
        ok(await api("DELETE", "/metamodel/classes/sensor", headers=ACTOR), 204)
        model = ok(await api("GET", "/metamodel"))
        assert "sensor" not in {as_dict(c)["code"] for c in model["classes"]}  # type: ignore[attr-defined]
        assert not any(as_dict(r)["source_class"] == "sensor" for r in model["rel_rules"])  # type: ignore[attr-defined]
        refused(await api("DELETE", "/metamodel/classes/server", headers=ACTOR), 422, "comes with Cairn")
        # Rights set on a class stay in their history: the class stays too.
        await new_class(api, "kiosk")
        with psycopg.connect(database) as conn:
            conn.execute(b"select cmdb.begin_change('mira')")
            conn.execute(
                b"insert into rights.class_right (role, class_id, action, allowed) "
                b"select 'importer', id, 'create', false from cmdb.ci_class where code = 'kiosk'"
            )
        refused(await api("DELETE", "/metamodel/classes/kiosk", headers=ACTOR), 422, "rights")
        refused(await api("DELETE", "/metamodel/classes/ci", headers=ACTOR), 422, "root")

    run(open_mode(database), scenario)


async def new_class_reply(api: Api, code: str, parent: str) -> Answer:
    body = {"code": code, "label": code, "parent": parent}
    return await api("POST", "/metamodel/classes", body=body, headers=ACTOR)


# --- Attributes ------------------------------------------------------------------------------------------------------


def test_attribute_rules_reserved_codes_type_changes_and_required(database: str) -> None:
    async def scenario(api: Api) -> None:
        for code in ("class", "name", "lifecycle", "organization", "criticality"):
            refused(await new_attr(api, "server", code, "string"), 422, "reserved")
        refused(await new_attr(api, "server", "fqdn", "string"), 422, "already defined")  # defined on host
        refused(await new_attr(api, "host", "rack", "string"), 201)
        refused(await new_attr(api, "host", "rack", "string"), 409)
        refused(await new_attr(api, "server", "rack", "string"), 422, "already defined on class host")
        refused(await new_attr(api, "nothing", "rack", "string"), 404)
        refused(await new_attr(api, "server", "tier", "enum"), 422, "at least one value")
        refused(
            await new_attr(api, "server", "tier", "string", enum_values=["a"]), 422, "only an attribute of type enum"
        )
        refused(await new_attr(api, "server", "tier", "enum", enum_values=["a", "a"]), 422, "twice")
        refused(await new_attr(api, "server", "owner_app", "string", ref_class="application"), 422)
        refused(await new_attr(api, "server", "owner_app", "ci_ref", ref_class="nothing"), 422, "unknown class")
        made = ok(
            await new_attr(api, "server", "docs", "string", help_text="Link to the runbook", is_required=False), 201
        )
        assert made == {
            "code": "docs", "label": "Docs", "data_type": "string", "enum_values": None, "ref_class": None,
            "is_required": False, "help_text": "Link to the runbook",
        }  # fmt: skip
        inherited = {str(a["code"]): a for a in rows(await api("GET", "/classes/server/attributes"))}
        assert inherited["docs"]["help_text"] == "Link to the runbook" and "fqdn" in inherited

        # A type change must fit every live value.
        a = await ci_id(api, "server", "srv-a", docs="https://wiki.example.org/a")
        await ci_id(api, "server", "srv-b", docs="see the wiki")
        await ci_id(api, "virtual_machine", "vm-c", fqdn="vm-c.example.org")
        url = {"data_type": "url"}
        refused(await api("PATCH", "/metamodel/classes/server/attributes/docs", body=url, headers=ACTOR), 422, "srv-b")
        b = str(as_dict(as_dict(ok(await api("GET", "/cis?q=srv-b")))["items"][0])["id"])  # type: ignore[index]
        ok(await api("PATCH", f"/cis/{b}", body={"attrs": {"docs": "https://wiki.example.org/b"}}, headers=ACTOR))
        changed = ok(await api("PATCH", "/metamodel/classes/server/attributes/docs", body=url, headers=ACTOR))
        assert changed["data_type"] == "url" and changed["help_text"] == "Link to the runbook"
        refused(await api("PATCH", "/metamodel/classes/host/attributes/docs", body=url, headers=ACTOR), 404)
        refused(await api("PATCH", "/metamodel/classes/server/attributes/fqdn", body=url, headers=ACTOR), 404)

        # A value of a list cannot go while an item uses it.
        smaller = {"enum_values": ["linux", "unix", "other"]}
        ok(await api("PATCH", f"/cis/{a}", body={"attrs": {"os_family": "windows"}}, headers=ACTOR))
        refused(
            await api("PATCH", "/metamodel/classes/host/attributes/os_family", body=smaller, headers=ACTOR),
            422,
            "srv-a",
        )

        # Required only when every live item has a value, or with a value to fill them.
        required = {"is_required": True}
        reply = await api("PATCH", "/metamodel/classes/host/attributes/fqdn", body=required, headers=ACTOR)
        refused(reply, 422, "2 live item(s) have no value", "srv-a", "srv-b")
        fill = {"is_required": True, "fill_value": "unknown.example.org"}
        refused(await api("PATCH", "/metamodel/classes/host/attributes/fqdn", body={"fill_value": "x"}), 422)
        done = ok(await api("PATCH", "/metamodel/classes/host/attributes/fqdn", body=fill, headers=ACTOR))
        assert done["is_required"] is True
        assert as_dict(ok(await api("GET", f"/cis/{a}"))["attrs"])["fqdn"] == "unknown.example.org"
        versions = rows(await api("GET", f"/cis/{a}/history"))
        assert as_dict(versions[-1]["change_set"])["reason"] == "metamodel test"
        refused(await new_ci(api, "server", "srv-d"), 422, "requires")
        # A new required attribute: refused while items lack it, filled when asked.
        refused(await new_attr(api, "server", "zone", "string", is_required=True), 422, "no value")
        bad_fill = await new_attr(api, "server", "site_url", "url", is_required=True, fill_value="not a url")
        refused(bad_fill, 422, "not a valid url")
        zone = ok(await new_attr(api, "server", "zone", "string", is_required=True, fill_value="eu"), 201)
        assert zone["is_required"] is True
        assert as_dict(ok(await api("GET", f"/cis/{a}"))["attrs"])["zone"] == "eu"

    run(open_mode(database), scenario)


# --- Relationship types and rules ----------------------------------------------------------------------------------


def test_relationship_types_and_rules_can_change_only_as_the_relationships_allow(database: str) -> None:
    async def scenario(api: Api) -> None:
        rel = {"code": "backs_up", "forward_label": "backs up", "reverse_label": "is backed up by"}
        made = ok(await api("POST", "/metamodel/rel-types", body=rel, headers=ACTOR), 201)
        assert made == {
            "code": "backs_up", "forward_label": "backs up", "reverse_label": "is backed up by",
            "impact_flows": "to_source", "provider_mode": "all_required", "is_symmetric": False,
            "is_containment": False, "relationships": 0,
        }  # fmt: skip
        refused(await api("POST", "/metamodel/rel-types", body=rel, headers=ACTOR), 409)
        rule = {"rel_type": "backs_up", "source_class": "server", "target_class": "database_instance"}
        ok(await api("POST", "/metamodel/rel-rules", body=rule, headers=ACTOR), 201)
        refused(await api("POST", "/metamodel/rel-rules", body=rule, headers=ACTOR), 409)
        refused(await api("POST", "/metamodel/rel-rules", body=rule | {"rel_type": "nope"}, headers=ACTOR), 422)
        refused(await api("POST", "/metamodel/rel-rules", body=rule | {"source_class": "nope"}, headers=ACTOR), 422)

        srv = await ci_id(api, "server", "bk-srv")
        dbs = [await ci_id(api, "database_instance", f"db-{n}") for n in range(2)]
        for target in dbs:
            body = {"rel_type": "backs_up", "source_id": srv, "target_id": target}
            ok(await api("POST", "/relationships", body=body, headers=ACTOR), 201)

        path = "/metamodel/rel-rules/backs_up/server/database_instance"
        refused(await api("PATCH", path, body={"max_targets": 1}, headers=ACTOR), 422, "more than 1")
        two = ok(await api("PATCH", path, body={"max_targets": 2, "impact_flows": "none"}, headers=ACTOR))
        assert two["max_targets"] == 2 and two["impact_flows"] == "none"
        refused(await api("PATCH", path, body={"max_targets": 0}, headers=ACTOR), 422)
        refused(await api("PATCH", "/metamodel/rel-rules/backs_up/server/host", body={}, headers=ACTOR), 404)
        refused(await api("DELETE", path, headers=ACTOR), 422, "need this rule")
        sym = {"is_symmetric": True}
        refused(await api("PATCH", "/metamodel/rel-types/backs_up", body=sym, headers=ACTOR), 422, "symmetric")
        labels = {"forward_label": "keeps a copy of", "impact_flows": "to_target"}
        changed = ok(await api("PATCH", "/metamodel/rel-types/backs_up", body=labels, headers=ACTOR))
        assert changed["forward_label"] == "keeps a copy of" and changed["relationships"] == 2
        refused(await api("PATCH", "/metamodel/rel-types/nope", body=labels, headers=ACTOR), 404)
        refused(await api("PATCH", "/metamodel/rel-types/backs_up", body={"code": "x"}, headers=ACTOR), 422)

        # A wider rule covers the relationships: the narrow one may go.
        wide = {"rel_type": "backs_up", "source_class": "host", "target_class": "database_instance"}
        ok(await api("POST", "/metamodel/rel-rules", body=wide, headers=ACTOR), 201)
        ok(await api("DELETE", path, headers=ACTOR), 204)
        refused(await api("DELETE", path, headers=ACTOR), 404)
        rules = rows(await api("GET", "/classes/server/relationship-rules"))
        assert ("backs_up", "database_instance") in {(r["rel_type"], r["other_class"]) for r in rules}

    run(open_mode(database), scenario)


# --- History and version -------------------------------------------------------------------------------------------


def test_every_change_is_in_the_history_and_moves_the_version(database: str) -> None:
    async def scenario(api: Api) -> None:
        start = ok(await api("GET", "/metamodel"))["version"]
        assert start == 0
        await new_class(api, "printer")
        ok(await new_attr(api, "printer", "model_url", "url"), 201)
        ok(await api("PATCH", "/metamodel/classes/printer/attributes/model_url", body={"label": "Model page"}))
        ok(await api("PATCH", "/metamodel/classes/printer", body={"description": "Network printer"}, headers=ACTOR))
        ok(await api("PATCH", "/metamodel/classes/printer", body={"description": "Network printer"}, headers=ACTOR))
        rule = {"rel_type": "depends_on", "source_class": "printer", "target_class": "host", "max_targets": 2}
        ok(await api("POST", "/metamodel/rel-rules", body=rule, headers=ACTOR), 201)
        changes = rows(await api("GET", "/metamodel/history"))
        assert [(c["kind"], c["item"], c["op"]) for c in changes] == [
            ("rel_rule", "depends_on: printer to host", "I"),
            ("class", "printer", "U"),  # the same description twice: one change
            ("attribute", "printer.model_url", "U"),
            ("attribute", "printer.model_url", "I"),
            ("class", "printer", "I"),
        ]
        assert changes[1]["diff"] == {"description": [None, "Network printer"]}
        assert changes[2]["diff"] == {"label": ["Model url", "Model page"]}
        assert as_dict(changes[3]["diff"])["data_type"] == [None, "url"]
        assert as_dict(changes[0]["diff"])["max_targets"] == [None, 2]
        first = as_dict(changes[1]["change_set"])
        assert first["actor"] == "mira" and first["ticket_ref"] == "CHG-31" and first["origin"] == "api"
        assert changes[2]["change_set"] is not None  # no headers: still a change set (anonymous)
        version = ok(await api("GET", "/metamodel"))["version"]
        assert version == changes[0]["id"]
        assert len(rows(await api("GET", "/metamodel/history?limit=2"))) == 2

    run(open_mode(database), scenario)

    # A change made in the database directly is kept too, without a change set.
    with psycopg.connect(database) as conn:
        conn.execute(b"update cmdb.ci_class set label = 'Printer (network)' where code = 'printer'")

    async def after(api: Api) -> None:
        latest = rows(await api("GET", "/metamodel/history?limit=1"))[0]
        assert latest["item"] == "printer" and latest["change_set"] is None
        assert ok(await api("GET", "/metamodel"))["version"] == latest["id"]

    run(open_mode(database), after)


# --- A new class works without code --------------------------------------------------------------------------------


def test_a_new_class_is_usable_through_the_api_the_csv_import_and_the_rights(database: str, key: TestKey) -> None:
    async def scenario(api: Api) -> None:
        await new_class(api, "saas_app", "application", description="An application run by a vendor")
        ok(await new_attr(api, "saas_app", "portal", "url", help_text="The sign-in page"), 201)
        ok(await new_attr(api, "saas_app", "vendor_contact", "email"), 201)
        ok(await new_attr(api, "saas_app", "hotline", "phone"), 201)
        ok(await new_attr(api, "saas_app", "rto", "duration"), 201)
        ok(await new_attr(api, "saas_app", "notes", "markdown"), 201)
        ok(await new_attr(api, "saas_app", "plan", "enum", enum_values=["basic", "pro"]), 201)

        attrs = {str(a["code"]): a for a in rows(await api("GET", "/classes/saas_app/attributes"))}
        assert attrs["portal"] == {
            "code": "portal", "label": "Portal", "data_type": "url", "enum_values": None, "ref_class": None,
            "is_required": False, "help_text": "The sign-in page",
        }  # fmt: skip
        assert "ha_mode" not in attrs  # application has no HA mode; its instances do
        app = await ci_id(api, "saas_app", "crm", portal="https://crm.example.org", rto="PT4H")
        inst = await ci_id(api, "application_instance", "crm-prod")
        body = {"rel_type": "contains", "source_id": app, "target_id": inst}
        ok(await api("POST", "/relationships", body=body, headers=ACTOR), 201)  # inherits the rules of application

        csv = (
            "class,name,portal,vendor_contact,hotline,rto,notes,plan\n"
            "saas_app,mail,https://mail.example.org,help@example.org,"
            '+33 1 23 45 67 89,P1D,"# Mail\n\nSee **wiki**",pro\n'
            "saas_app,chat,javascript:alert(1),help,0123,1 day,,gold\n"
        )
        check = ok(await api("POST", "/imports/cis", body=csv, headers=ACTOR))
        lines = [as_dict(r) for r in check["rows"]]  # type: ignore[attr-defined]
        assert lines[0]["action"] == "create"
        text = " ".join(str(m) for m in lines[1]["messages"])  # type: ignore[attr-defined]
        for words in (
            'Portal: "javascript:alert(1)" is not a web address',
            "is not an email address",
            "is not a phone number",
            "is not a duration",
            "one of: basic, pro",
        ):
            assert words in text, (words, text)
        good = 'class,name,portal,notes\nsaas_app,mail,https://mail.example.org,"# Mail\n\n  See **wiki**  "\n'
        applied = ok(await api("POST", "/imports/cis?apply=true", body=good, headers=ACTOR))
        mail = str(as_dict(applied["rows"][0])["id"])  # type: ignore[index]
        stored = as_dict(ok(await api("GET", f"/cis/{mail}"))["attrs"])
        assert stored["notes"] == "# Mail\n\n  See **wiki**  "  # markdown is kept as typed, like text

        # Deprecated: the import refuses new items of the class, and still updates the existing ones.
        ok(await api("PATCH", "/metamodel/classes/saas_app", body={"deprecated": True}, headers=ACTOR))
        later = ok(await api("POST", "/imports/cis", body="class,name,rto\nsaas_app,mail,PT2H\nsaas_app,new,PT1H\n"))
        actions = [as_dict(r)["action"] for r in later["rows"]]  # type: ignore[attr-defined]
        assert actions == ["update", "error"]
        assert "deprecated" in json.dumps(later["rows"])

    run(open_mode(database), scenario)

    admin = token(key, "root", "admin")

    async def rights(api: Api) -> None:
        matrix = ok(await api("GET", "/rights", token=admin))
        classes = {str(as_dict(c)["code"]): as_dict(c) for c in matrix["classes"]}  # type: ignore[attr-defined]
        assert classes["saas_app"]["parent"] == "application" and classes["saas_app"]["depth"] == 2
        effective = [as_dict(x) for x in matrix["effective"]]  # type: ignore[attr-defined]
        po = next(x for x in effective if x["role"] == "product-owner" and x["class"] == "saas_app")
        assert "delete" in po["actions"]  # type: ignore[operator]  # inherited from application

    run(oidc(database), rights, FakeIssuer([key]))

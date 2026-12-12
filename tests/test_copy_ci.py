"""Phase 6, step 15: copy an item (roadmap 6.7, part 3; design phase 6, section 3.6; migration 0070).

- `POST /cis/{ci_id}/copy` makes a new item with the class, attributes, criticality and product model of the item,
  the name given and the lifecycle `planned`, in the organization of the item or the one chosen. Identifiers and the
  attributes a uniqueness rule covers are not copied (the answer names the attributes). The history of the copy is
  its own: one version, with the reason "Copy of ..." or the one given.
- On request: the contacts (not those of an inactive person or a retired role), and the relationships of the chosen
  types in which the item is the source, both directions for a symmetric type; never the relationships that point to
  the item. A place in a rack is not copied.
- Errors cancel the whole copy: an unknown item is 404, an unknown relationship type and a deleted item 422, a name
  a uniqueness rule refuses 409.
- Tenancy: a scoped caller cannot copy a hidden item (404), cannot copy into an organization they may not write, and
  a relationship to a hidden item is not copied. A read-only role is refused.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import time
from collections.abc import Iterator
from dataclasses import dataclass

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn import migrate
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_tenancy_rls import build, token

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "copy test"}
NO_REASON = {"X-Actor": "ada"}


def _fresh(postgres: Postgres, prefix: str) -> str:
    name = f"{prefix}_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    return url


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, reply.body
    return as_dict(reply.body)


def rows(reply: Answer) -> list[dict[str, object]]:
    assert reply.status == 200, reply.body
    assert isinstance(reply.body, list), reply.body
    return [as_dict(x) for x in reply.body]


def scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
    assert row is not None
    return row[0]


@dataclass
class Estate:
    url: str
    srv: str
    dc: str
    peer: str
    vm: str
    enc: str
    rack: str
    model: str
    ada: str
    linux: str


async def _post(api: Api, path: str, body: dict[str, object]) -> str:
    return str(ok(await api("POST", path, body=body, headers=ACTOR), 201)["id"])


def _estate(url: str) -> Estate:
    async def scenario(api: Api) -> Estate:
        maker = await _post(api, "/manufacturers", {"name": "Copy Maker"})
        model = await _post(api, "/product-models", {"manufacturer_id": maker, "name": "CM-1", "kind": "hardware"})
        ok(await api("POST", "/uniqueness-rules", body={"class": "host", "attribute": "fqdn"}, headers=ACTOR), 201)
        srv = await _post(api, "/cis", {
            "class": "server", "name": "srv-orig", "lifecycle": "active", "criticality": "high",
            "product_model_id": model, "attrs": {"fqdn": "orig.copy.example", "cpu_count": 8},
            "identifiers": [{"kind": "serial_number", "value": "SN-COPY-1"}],
        })  # fmt: skip
        dc = await _post(api, "/cis", {"class": "datacenter", "name": "dc-copy", "lifecycle": "active"})
        peer = await _post(api, "/cis", {"class": "server", "name": "srv-peer", "lifecycle": "active"})
        vm = await _post(api, "/cis", {"class": "virtual_machine", "name": "vm-on-orig", "lifecycle": "active"})
        await _post(api, "/relationships", {"rel_type": "located_in", "source_id": srv, "target_id": dc})
        # Symmetric, stored with the item as the target.
        await _post(api, "/relationships", {"rel_type": "connected_to", "source_id": peer, "target_id": srv})
        # Points to the item: never copied.
        await _post(api, "/relationships", {"rel_type": "runs_on", "source_id": vm, "target_id": srv})
        # An enclosure at units 10-11 of a rack.
        rack = await _post(api, "/cis", {"class": "rack", "name": "rack-copy", "lifecycle": "active",
                                         "attrs": {"height_u": 42}})  # fmt: skip
        enc = await _post(api, "/cis", {"class": "enclosure", "name": "enc-orig", "lifecycle": "active"})
        await _post(api, "/relationships", {"rel_type": "located_in", "source_id": enc, "target_id": rack,
                                            "attrs": {"position_u": 10, "height_units": 2}})  # fmt: skip
        ada = await _post(api, "/people", {"name": "Ada Copy"})
        old = await _post(api, "/people", {"name": "Old Copy"})
        org = str(ok(await api("GET", f"/cis/{srv}"))["organization_id"])
        linux = await _post(api, "/teams", {"name": "Linux Copy", "organization_id": org})
        await _post(api, f"/cis/{srv}/contacts", {"party_id": ada, "role": "owner"})
        await _post(api, f"/cis/{srv}/contacts", {"party_id": linux, "role": "support_team"})
        await _post(api, f"/cis/{srv}/contacts", {"party_id": old, "role": "technical_owner"})
        ok(await api("PATCH", f"/people/{old}", body={"active": False}, headers=ACTOR))
        return Estate(url, srv, dc, peer, vm, enc, rack, model, ada, linux)

    return run(Settings(database_url=url), scenario)


@pytest.fixture(scope="module")
def estate(postgres: Postgres) -> Iterator[Estate]:
    yield _estate(_fresh(postgres, "copy_ci"))


def _rels(reply: Answer) -> set[tuple[str, str, str]]:
    return {(str(r["rel_type"]), str(r["direction"]), str(as_dict(r["ci"])["name"])) for r in rows(reply)}


def _copies(url: str, name: str) -> int:
    return int(str(scalar(url, "select count(*) from cmdb.ci where name = %s", name)))


def test_ac1_a_copy_takes_the_fields_and_the_chosen_links_not_the_identifiers(estate: Estate) -> None:
    async def scenario(api: Api) -> None:
        before = ok(await api("GET", f"/cis/{estate.srv}"))
        body = {"name": "srv-copy", "contacts": True, "relationship_types": ["located_in", "connected_to", "runs_on"]}
        answer = ok(await api("POST", f"/cis/{estate.srv}/copy", body=body, headers=NO_REASON), 201)
        assert answer["name"] == "srv-copy"
        assert (answer["relationships"], answer["contacts"]) == (2, 2), answer
        assert answer["left_out_attributes"] == ["fqdn"]
        copy = ok(await api("GET", f"/cis/{answer['id']}"))
        assert copy["id"] != estate.srv
        assert (copy["class"], copy["name"], copy["lifecycle"], copy["criticality"]) == (
            "server", "srv-copy", "planned", "high")  # fmt: skip
        assert copy["organization_id"] == before["organization_id"] == answer["organization_id"]
        assert as_dict(copy["product_model"])["id"] == estate.model
        assert copy["attrs"] == {"cpu_count": 8}, "the attribute a uniqueness rule covers is left out"
        assert copy["identifiers"] == []
        assert copy["row_version"] == 1
        # Its own links: where it is, and the symmetric link, stored in the same direction as the one of the item; not
        # what runs on the item.
        assert _rels(await api("GET", f"/cis/{answer['id']}/relationships")) == {
            ("located_in", "outgoing", "dc-copy"),
            ("connected_to", "incoming", "srv-peer"),
        }
        contacts = {(str(as_dict(c["party"])["name"]), str(c["role"]))
                    for c in rows(await api("GET", f"/cis/{answer['id']}/contacts"))}  # fmt: skip
        assert contacts == {("Ada Copy", "owner"), ("Linux Copy", "support_team")}, "not the inactive person"
        # The history of the copy is its own, with the reason "Copy of ...".
        history = rows(await api("GET", f"/cis/{answer['id']}/history"))
        ci_versions = [v for v in history if v["kind"] == "ci"]
        assert len(ci_versions) == 1 and ci_versions[0]["op"] == "I"
        change_set = as_dict(ci_versions[0]["change_set"])
        assert change_set["reason"] == f"Copy of item {estate.srv}"
        assert change_set["actor"] == "ada"
        assert all(as_dict(v["change_set"])["id"] == change_set["id"] for v in history), history
        # The item itself does not change.
        after = ok(await api("GET", f"/cis/{estate.srv}"))
        assert after["row_version"] == before["row_version"] and after["identifiers"] == before["identifiers"]
        assert ("runs_on", "incoming", "vm-on-orig") in _rels(await api("GET", f"/cis/{estate.srv}/relationships"))

    run(Settings(database_url=estate.url), scenario)
    assert scalar(estate.url, "select count(*) from cmdb.ci_identifier where normalized = 'SN-COPY-1'") == 1


def test_ac1_without_choices_no_link_and_no_contact_and_the_reason_given(estate: Estate) -> None:
    async def scenario(api: Api) -> None:
        answer = ok(await api("POST", f"/cis/{estate.srv}/copy", body={"name": "srv-bare"}, headers=ACTOR), 201)
        assert (answer["relationships"], answer["contacts"]) == (0, 0)
        assert rows(await api("GET", f"/cis/{answer['id']}/relationships")) == []
        assert rows(await api("GET", f"/cis/{answer['id']}/contacts")) == []
        history = rows(await api("GET", f"/cis/{answer['id']}/history"))
        assert as_dict(history[0]["change_set"])["reason"] == "copy test"

    run(Settings(database_url=estate.url), scenario)


def test_ac1_a_place_in_a_rack_is_not_copied(estate: Estate) -> None:
    async def scenario(api: Api) -> None:
        body = {"name": "enc-copy", "relationship_types": ["located_in"]}
        answer = ok(await api("POST", f"/cis/{estate.enc}/copy", body=body, headers=ACTOR), 201)
        rels = rows(await api("GET", f"/cis/{answer['id']}/relationships"))
        assert [(r["rel_type"], as_dict(r["ci"])["name"]) for r in rels] == [("located_in", "rack-copy")]
        assert "position_u" not in as_dict(rels[0]["attrs"]) and "height_units" not in as_dict(rels[0]["attrs"])

    run(Settings(database_url=estate.url), scenario)


def test_ac2_errors_cancel_the_whole_copy(estate: Estate) -> None:
    async def scenario(api: Api) -> None:
        unknown = "00000000-0000-0000-0000-000000000000"
        assert (await api("POST", f"/cis/{unknown}/copy", body={"name": "x-none"}, headers=ACTOR)).status == 404
        body = {"name": "x-bad-type", "contacts": True, "relationship_types": ["located_in", "no_such_type"]}
        reply = await api("POST", f"/cis/{estate.srv}/copy", body=body, headers=ACTOR)
        assert reply.status == 422 and "no_such_type" in str(as_dict(reply.body)["detail"]), reply.body
        for wrong in ({"name": ""}, {"name": "x", "relationship_types": ["Bad Type"]}, {"name": "x", "extra": 1}):
            assert (await api("POST", f"/cis/{estate.srv}/copy", body=wrong, headers=ACTOR)).status == 422, wrong
        # A name a uniqueness rule refuses: 409, nothing written (not even the contacts).
        rule = {"class": "datacenter", "attribute": "name"}
        ok(await api("POST", "/uniqueness-rules", body=rule, headers=ACTOR), 201)
        reply = await api("POST", f"/cis/{estate.dc}/copy", body={"name": "dc-copy"}, headers=ACTOR)
        assert reply.status == 409, reply.body
        # A deleted item is refused.
        gone = await _post(api, "/cis", {"class": "server", "name": "srv-gone", "lifecycle": "active"})
        assert (await api("DELETE", f"/cis/{gone}", headers=ACTOR)).status == 204
        reply = await api("POST", f"/cis/{gone}/copy", body={"name": "x-from-gone"}, headers=ACTOR)
        assert reply.status == 422 and "deleted" in str(as_dict(reply.body)["detail"]), reply.body

    run(Settings(database_url=estate.url), scenario)
    for name in ("x-none", "x-bad-type", "x-from-gone"):
        assert _copies(estate.url, name) == 0, name
    assert _copies(estate.url, "dc-copy") == 1


def test_ac3_a_scoped_caller_copies_only_what_they_may_read_into_what_they_may_write(
    postgres: Postgres,
) -> None:
    url = _fresh(postgres, "copy_ci_rls")
    e = build(url)
    key = TestKey.make("copy-ci-key-1")
    alma = token(key, "alma", "product-owner")
    reader = token(key, "rita", "rssi")

    async def scenario(api: Api) -> None:
        # A hidden item is unknown.
        reply = await api("POST", f"/cis/{e.zeta_app}/copy", token=alma, body={"name": "alpha-from-zeta"})
        assert reply.status == 404, reply.body
        # The link to a hidden item is not copied.
        body = {"name": "alpha-app2-copy", "relationship_types": ["depends_on"]}
        answer = ok(await api("POST", f"/cis/{e.alpha_app2}/copy", token=alma, body=body), 201)
        assert answer["relationships"] == 0 and answer["organization_id"] == e.retail
        # Not into an organization they may only read, nor into one they cannot see.
        body = {"name": "alpha-into-it", "organization_id": e.it}
        assert (await api("POST", f"/cis/{e.alpha_app}/copy", token=alma, body=body)).status == 403
        body = {"name": "alpha-into-zeta", "organization_id": e.health}
        assert (await api("POST", f"/cis/{e.alpha_app}/copy", token=alma, body=body)).status == 422
        # A read-only role writes nothing.
        reply = await api("POST", f"/cis/{e.alpha_app}/copy", token=reader, body={"name": "alpha-by-reader"})
        assert reply.status == 403, reply.body

    run(oidc(url), scenario, FakeIssuer([key]))
    for name in ("alpha-from-zeta", "alpha-into-it", "alpha-into-zeta", "alpha-by-reader"):
        assert _copies(url, name) == 0, name
    assert _copies(url, "alpha-app2-copy") == 1
    assert scalar(url, "select reason from cmdb.change_set cs join cmdb.ci c on true "
                       "join cmdb.ci_history h on h.ci_id = c.id and h.change_set_id = cs.id "
                       "where c.name = 'alpha-app2-copy'") == f"Copy of item {e.alpha_app2}"  # fmt: skip


def test_ac1_a_symmetric_link_stored_the_other_way_keeps_its_direction(estate: Estate) -> None:
    """The rule of a symmetric type may allow one direction only: the copy takes the place of the item, so the rule
    that allowed the relationship of the item allows the new one."""

    async def scenario(api: Api) -> None:
        rel_type = {"code": "copy_paired", "forward_label": "is paired with", "reverse_label": "is paired with",
                    "is_symmetric": True}  # fmt: skip
        ok(await api("POST", "/metamodel/rel-types", body=rel_type, headers=ACTOR), 201)
        rule = {"rel_type": "copy_paired", "source_class": "datacenter", "target_class": "server"}
        ok(await api("POST", "/metamodel/rel-rules", body=rule, headers=ACTOR), 201)
        srv = await _post(api, "/cis", {"class": "server", "name": "srv-paired", "lifecycle": "active"})
        await _post(api, "/relationships", {"rel_type": "copy_paired", "source_id": estate.dc, "target_id": srv})
        body = {"name": "srv-paired-copy", "relationship_types": ["copy_paired"]}
        answer = ok(await api("POST", f"/cis/{srv}/copy", body=body, headers=ACTOR), 201)
        assert answer["relationships"] == 1, answer
        assert _rels(await api("GET", f"/cis/{answer['id']}/relationships")) == {("copy_paired", "incoming", "dc-copy")}

    run(Settings(database_url=estate.url), scenario)


def test_ac1_a_required_attribute_that_must_be_unique_takes_the_value_given(estate: Estate) -> None:
    """Without a value, a copy of an item whose required attribute a uniqueness rule covers is refused as a create
    without it; with `attrs`, the copy takes the value given, and a taken value is refused."""

    async def scenario(api: Api) -> None:
        box = {"code": "copy_box", "label": "Copy box", "parent": "ci"}
        ok(await api("POST", "/metamodel/classes", body=box, headers=ACTOR), 201)
        tag = {"code": "tag", "label": "Tag", "data_type": "string", "is_required": True}
        ok(await api("POST", "/metamodel/classes/copy_box/attributes", body=tag, headers=ACTOR), 201)
        ok(await api("POST", "/uniqueness-rules", body={"class": "copy_box", "attribute": "tag"}, headers=ACTOR), 201)
        item = await _post(api, "/cis", {"class": "copy_box", "name": "box-1", "lifecycle": "active",
                                         "attrs": {"tag": "T-1"}})  # fmt: skip
        reply = await api("POST", f"/cis/{item}/copy", body={"name": "box-none"}, headers=ACTOR)
        assert reply.status == 422 and "tag" in str(as_dict(reply.body)["detail"]), reply.body
        taken = {"name": "box-taken", "attrs": {"tag": "t-1 "}}
        assert (await api("POST", f"/cis/{item}/copy", body=taken, headers=ACTOR)).status == 409
        body = {"name": "box-2", "attrs": {"tag": "T-2"}}
        answer = ok(await api("POST", f"/cis/{item}/copy", body=body, headers=ACTOR), 201)
        assert answer["left_out_attributes"] == []
        assert ok(await api("GET", f"/cis/{answer['id']}"))["attrs"] == {"tag": "T-2"}

    run(Settings(database_url=estate.url), scenario)
    for name in ("box-none", "box-taken"):
        assert _copies(estate.url, name) == 0, name


def test_ac3_the_contacts_of_a_copy_need_the_right_to_change_the_copy(postgres: Postgres) -> None:
    """Adding contacts to the copy is a change of the copy (right `update`): a role that may only create gets a 403,
    and nothing is written; without the contacts the copy is made."""
    url = _fresh(postgres, "copy_ci_update")
    e = build(url)

    async def contacts(api: Api) -> None:
        await _post(api, f"/cis/{e.alpha_app}/contacts", {"party_id": e.alpha_team, "role": "support_team"})

    run(Settings(database_url=url), contacts)
    key = TestKey.make("copy-ci-key-2")
    alma = token(key, "alma", "product-owner")
    admin = token(key, "ada", "admin")

    async def scenario(api: Api) -> None:
        matrix = as_dict((await api("GET", "/rights", token=admin)).body)
        assert isinstance(matrix["rules"], list)
        rules = [as_dict(r) for r in matrix["rules"]]
        rules = [r for r in rules if not (r["role"] == "product-owner" and r["action"] == "update")]
        body = {"rules": rules, "version": matrix["version"]}
        assert (await api("PUT", "/rights", token=admin, body=body)).status == 200
        body = {"name": "alpha-with-contacts", "contacts": True}
        reply = await api("POST", f"/cis/{e.alpha_app}/copy", token=alma, body=body)
        assert reply.status == 403 and "changing" in str(as_dict(reply.body)["detail"]), reply.body
        body = {"name": "alpha-without-contacts", "contacts": False}
        assert ok(await api("POST", f"/cis/{e.alpha_app}/copy", token=alma, body=body), 201)["contacts"] == 0

    run(oidc(url), scenario, FakeIssuer([key]))
    assert _copies(url, "alpha-with-contacts") == 0
    assert _copies(url, "alpha-without-contacts") == 1

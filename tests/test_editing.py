"""Editing in the UI: the metamodel reads the edit forms need, and edits that do not overwrite each other."""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "opentelemetry.sdk"):
        pytest.importorskip(_module)

import test_cmdb
from http_client import Reply
from test_cmdb import as_dict, make, with_app

database = test_cmdb.database  # the fixture: a fresh database with every migration

ROOT = Path(__file__).resolve().parent.parent
Api = Callable[..., Awaitable[Reply]]


def as_list(reply: Reply) -> list[dict[str, object]]:
    assert reply.status == 200, reply.body
    assert isinstance(reply.body, list)
    return [as_dict(x) for x in reply.body]


# --- Attributes of a class ----------------------------------------------------------------------


def test_class_attributes_include_inherited_ones_with_their_type(database: str) -> None:
    async def scenario(api: Api) -> None:
        attrs = {a["code"]: a for a in as_list(await api("GET", "/classes/server/attributes"))}
        assert {"fqdn", "os_family", "cpu_count", "memory_mb"} <= attrs.keys()  # defined on `host`
        assert attrs["cpu_count"]["data_type"] == "int"
        assert attrs["cpu_count"]["enum_values"] is None
        assert attrs["os_family"]["data_type"] == "enum"
        assert "linux" in as_list_of_str(attrs["os_family"]["enum_values"])
        assert attrs["fqdn"]["is_required"] is False
        assert attrs["fqdn"]["label"] == "FQDN"
        assert "ref_class" in attrs["fqdn"]

    with_app(database, scenario)


def as_list_of_str(value: object) -> list[str]:
    assert isinstance(value, list)
    return [str(v) for v in value]


def test_class_attributes_of_a_class_with_none_is_empty_and_unknown_class_is_404(database: str) -> None:
    async def scenario(api: Api) -> None:
        assert as_list(await api("GET", "/classes/application/attributes")) == []
        assert (await api("GET", "/classes/no_such_class/attributes")).status == 404

    with_app(database, scenario)


# --- Lifecycle states ---------------------------------------------------------------------------


def test_lifecycle_states_come_in_order_with_label(database: str) -> None:
    async def scenario(api: Api) -> None:
        states = as_list(await api("GET", "/lifecycle-states"))
        codes = [s["code"] for s in states]
        assert codes.index("planned") < codes.index("active") < codes.index("retired")
        active = next(s for s in states if s["code"] == "active")
        assert active["label"] == "Active" and active["is_operational"] is True

    with_app(database, scenario)


# --- Relationship rules of a class --------------------------------------------------------------


def test_relationship_rules_read_from_the_class_side_in_both_directions(database: str) -> None:
    async def scenario(api: Api) -> None:
        rules = as_list(await api("GET", "/classes/server/relationship-rules"))
        found = {(r["rel_type"], r["direction"], r["other_class"]) for r in rules}
        # A rule on `host` covers `server`: outgoing and incoming.
        assert ("located_in", "outgoing", "datacenter") in found
        assert ("runs_on", "incoming", "application_instance") in found
        assert ("runs_on", "incoming", "virtual_machine") in found  # rule written on server itself
        hosts = next(r for r in rules if r["rel_type"] == "runs_on" and r["other_class"] == "application_instance")
        assert hosts["label"] == "hosts"
        located = next(r for r in rules if r["rel_type"] == "located_in")
        assert located["label"] == "is located in" and located["max_targets"] == 1
        assert located["other_class_label"] == "Datacenter"
        # A symmetric type between one class and itself is listed once.
        connected = [r for r in rules if r["rel_type"] == "connected_to" and r["other_class"] == "host"]
        assert len(connected) == 1

    with_app(database, scenario)


def test_relationship_rules_of_an_unknown_class_is_404(database: str) -> None:
    async def scenario(api: Api) -> None:
        assert (await api("GET", "/classes/no_such_class/relationship-rules")).status == 404

    with_app(database, scenario)


# --- Edits do not overwrite each other ----------------------------------------------------------


def test_update_with_the_current_row_version_saves(database: str) -> None:
    async def scenario(api: Api) -> None:
        ci = await make(api, "server", "web01", cpu_count=4)
        reply = await api("PATCH", f"/cis/{ci}", {"attrs": {"cpu_count": 8}, "row_version": 1})
        assert reply.status == 200, reply.body
        body = as_dict(reply.body)
        assert body["row_version"] == 2
        assert as_dict(body["attrs"])["cpu_count"] == 8

    with_app(database, scenario)


def test_update_with_an_old_row_version_is_409_and_changes_nothing(database: str) -> None:
    async def scenario(api: Api) -> None:
        ci = await make(api, "server", "web01", cpu_count=4)
        assert (await api("PATCH", f"/cis/{ci}", {"name": "web02"})).status == 200  # now at version 2
        reply = await api("PATCH", f"/cis/{ci}", {"attrs": {"cpu_count": 8}, "row_version": 1})
        assert reply.status == 409, reply.body
        current = as_dict((await api("GET", f"/cis/{ci}")).body)
        assert current["row_version"] == 2
        assert as_dict(current["attrs"])["cpu_count"] == 4

    with_app(database, scenario)


def test_update_with_row_version_of_a_missing_or_deleted_ci_is_404(database: str) -> None:
    async def scenario(api: Api) -> None:
        missing = "00000000-0000-7000-8000-000000000000"
        assert (await api("PATCH", f"/cis/{missing}", {"name": "x", "row_version": 1})).status == 404
        ci = await make(api, "server", "web01")
        assert (await api("DELETE", f"/cis/{ci}")).status == 204
        assert (await api("PATCH", f"/cis/{ci}", {"name": "x", "row_version": 2})).status == 404

    with_app(database, scenario)


def test_update_without_row_version_still_works(database: str) -> None:
    async def scenario(api: Api) -> None:
        ci = await make(api, "server", "web01")
        assert (await api("PATCH", f"/cis/{ci}", {"name": "a"})).status == 200
        assert (await api("PATCH", f"/cis/{ci}", {"name": "b"})).status == 200

    with_app(database, scenario)


def test_the_edit_endpoints_are_in_the_committed_openapi() -> None:
    doc = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))
    assert "get" in doc["paths"]["/classes/{code}/attributes"]
    assert "get" in doc["paths"]["/classes/{code}/relationship-rules"]
    assert "get" in doc["paths"]["/lifecycle-states"]
    assert "409" in doc["paths"]["/cis/{ci_id}"]["patch"]["responses"]
    assert "row_version" in doc["components"]["schemas"]["CIPatch"]["properties"]

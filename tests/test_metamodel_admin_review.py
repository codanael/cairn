"""Review of the metamodel changes (migration 0019, ADR 0020).

- The CSV import of a scoped caller still matches an item only in the organization of the row (migration 0016):
  migration 0019 rebuilt `cmdb.import_cis_check` and must keep that.
- A change that counts items locks them first: an item written at the same time is counted, or gets the value to fill.
- The relationship types and rules that come with Cairn keep what code reads.
- A Markdown value has at most 20,000 characters, and a web address refuses every white space of JavaScript's `\\s`.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import threading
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

ACTOR = {"X-Actor": "mira", "X-Change-Reason": "metamodel review", "X-Change-Ticket": "CHG-32"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("metamodel-review-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"metamodel_review_{time.monotonic_ns()}"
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


def refused(reply: Answer, code: int, *words: str) -> None:
    assert reply.status == code, (reply.status, reply.body)
    text = json.dumps(reply.body)
    for word in words:
        assert word in text, (word, text)


def scalar(url: str, statement: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(statement.encode(), params).fetchone()
        assert row is not None
        return row[0]


# --- 1. CSV import: matching by organization ------------------------------------------------------------------------


def test_a_scoped_import_matches_a_name_only_in_the_organization_of_the_row(database: str, key: TestKey) -> None:
    e = build(database)  # olga oversees Alpha Retail and Zeta Health: she writes both and reads both
    olga = token(key, "olga", "product-owner")

    async def scenario(api: Api) -> None:
        csv = "class,name,organization\napplication,alpha-app,Zeta Health\napplication,alpha-app2,Alpha Retail\n"
        result = ok(await api("POST", "/imports/cis", token=olga, body=csv))
        rows = {int(str(r["line"])): as_dict(r) for r in result["rows"]}  # type: ignore[union-attr]
        # alpha-app is in Alpha Retail: in Zeta Health the row is a new item, not a move of the item of unit A.
        assert rows[2]["action"] == "create" and rows[2]["id"] is None, rows[2]
        assert rows[3]["id"] == e.alpha_app2, rows[3]

    run(oidc(database), scenario, FakeIssuer([key]))


# --- 2. Changes at the same time ------------------------------------------------------------------------------------


def _setup_kiosk(database: str) -> None:
    async def scenario(api: Api) -> None:
        body = {"code": "kiosk", "label": "Kiosk", "parent": "ci"}
        ok(await api("POST", "/metamodel/classes", body=body, headers=ACTOR), 201)
        attr = {"code": "site_code", "label": "Site code", "data_type": "string"}
        ok(await api("POST", "/metamodel/classes/kiosk/attributes", body=attr, headers=ACTOR), 201)

    run(Settings(database_url=database), scenario)


def _while_an_item_is_written(database: str, statement: str) -> tuple[BaseException | None, bool]:
    """Write a kiosk without site_code and keep the transaction open; run `statement` meanwhile in another
    transaction. Returns the error of `statement` (None when it worked) and whether it waited for the item."""
    outcome: list[BaseException | None] = []

    def change() -> None:
        try:
            with psycopg.connect(database) as conn:
                conn.execute(b"select cmdb.begin_change('ada', 'metamodel change')")
                conn.execute(statement.encode())
            outcome.append(None)
        except psycopg.Error as error:
            outcome.append(error)

    with psycopg.connect(database) as writer:
        writer.execute(b"select cmdb.begin_change('bob', 'new kiosk')")
        writer.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle) "
            b"values ((select id from cmdb.ci_class where code = 'kiosk'), 'kiosk-1', 'active')"
        )
        thread = threading.Thread(target=change)
        thread.start()
        waited = False
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and thread.is_alive():
            waiting = scalar(
                database,
                "select count(*) from pg_stat_activity where wait_event_type = 'Lock' and query like %s",
                "%metamodel_update_attribute%",
            )
            if waiting:
                waited = True
                break
            time.sleep(0.05)
        writer.commit()
    thread.join(30)
    assert not thread.is_alive()
    return outcome[0], waited


def test_an_attribute_becomes_required_only_after_the_items_written_at_the_same_time(database: str) -> None:
    _setup_kiosk(database)
    error, waited = _while_an_item_is_written(
        database, "select cmdb.metamodel_update_attribute('kiosk', 'site_code', '{\"is_required\": true}')"
    )
    assert waited, "making the attribute required did not wait for the item being written"
    assert isinstance(error, psycopg.Error) and error.sqlstate == "CMD01", error
    assert "no value for site_code" in str(error)
    assert scalar(database, "select is_required from cmdb.attr_def where code = 'site_code'") is False
    assert scalar(database, "select count(*) from cmdb.ci where name = 'kiosk-1'") == 1


def test_a_value_to_fill_reaches_an_item_written_at_the_same_time(database: str) -> None:
    _setup_kiosk(database)
    error, waited = _while_an_item_is_written(
        database,
        "select cmdb.metamodel_update_attribute('kiosk', 'site_code', "
        '\'{"is_required": true, "fill_value": "PAR-1"}\')',
    )
    assert waited and error is None, error
    assert scalar(database, "select is_required from cmdb.attr_def where code = 'site_code'") is True
    assert scalar(database, "select attrs ->> 'site_code' from cmdb.ci where name = 'kiosk-1'") == "PAR-1"


def test_a_class_is_deprecated_only_after_the_items_written_at_the_same_time(database: str) -> None:
    _setup_kiosk(database)
    outcome: list[BaseException | None] = []

    def insert() -> None:
        try:
            with psycopg.connect(database) as conn:
                conn.execute(b"select cmdb.begin_change('bob', 'new kiosk')")
                conn.execute(
                    b"insert into cmdb.ci (class_id, name, lifecycle) "
                    b"values ((select id from cmdb.ci_class where code = 'kiosk'), 'kiosk-late', 'active')"
                )
            outcome.append(None)
        except psycopg.Error as error:
            outcome.append(error)

    with psycopg.connect(database) as admin:
        admin.execute(b"select cmdb.begin_change('ada', 'deprecate')")
        admin.execute(b"select cmdb.metamodel_update_class('kiosk', '{\"deprecated\": true}')")
        thread = threading.Thread(target=insert)
        thread.start()
        time.sleep(0.5)
        assert thread.is_alive(), "a new item was written while the class was being deprecated"
        admin.commit()
    thread.join(30)
    assert isinstance(outcome[0], psycopg.Error) and "deprecated" in str(outcome[0]), outcome


# --- 3. Built-in relationship types and rules -----------------------------------------------------------------------


def test_built_in_relationship_types_and_rules_keep_what_code_reads(database: str) -> None:
    async def scenario(api: Api) -> None:
        refused(
            await api("PATCH", "/metamodel/rel-types/runs_on", body={"is_symmetric": True}, headers=ACTOR),
            422,
            "comes with Cairn",
        )
        refused(
            await api("PATCH", "/metamodel/rel-types/contains", body={"is_containment": False}, headers=ACTOR),
            422,
            "comes with Cairn",
        )
        labels = {"forward_label": "runs on top of", "is_symmetric": False}  # unchanged symmetry: allowed
        assert ok(await api("PATCH", "/metamodel/rel-types/runs_on", body=labels, headers=ACTOR))["forward_label"]

        located = "/metamodel/rel-rules/located_in/room/building"
        refused(await api("PATCH", located, body={"max_targets": None}, headers=ACTOR), 422, "comes with Cairn")
        refused(await api("PATCH", located, body={"max_targets": 2}, headers=ACTOR), 422, "comes with Cairn")
        assert ok(await api("PATCH", located, body={"max_targets": 1, "impact_flows": "to_source"}, headers=ACTOR))
        refused(await api("DELETE", located, headers=ACTOR), 422, "comes with Cairn")
        refused(await api("DELETE", "/metamodel/rel-rules/runs_on/software/host", headers=ACTOR), 422, "comes with")

        # The same changes on a type and rules added through the API work.
        ok(
            await api(
                "POST", "/metamodel/classes", body={"code": "kiosk", "label": "Kiosk", "parent": "ci"}, headers=ACTOR
            ),
            201,
        )
        rel = {"code": "mirrors", "forward_label": "mirrors", "reverse_label": "is mirrored by"}
        ok(await api("POST", "/metamodel/rel-types", body=rel, headers=ACTOR), 201)
        flags = {"is_symmetric": True, "is_containment": True}
        changed = ok(await api("PATCH", "/metamodel/rel-types/mirrors", body=flags, headers=ACTOR))
        assert changed["is_symmetric"] is True and changed["is_containment"] is True
        rule = {"rel_type": "located_in", "source_class": "kiosk", "target_class": "room", "max_targets": 1}
        ok(await api("POST", "/metamodel/rel-rules", body=rule, headers=ACTOR), 201)
        mine = "/metamodel/rel-rules/located_in/kiosk/room"
        assert ok(await api("PATCH", mine, body={"max_targets": None}, headers=ACTOR))["max_targets"] is None
        ok(await api("DELETE", mine, headers=ACTOR), 204)

    run(Settings(database_url=database), scenario)


# --- 4. and 6. Markdown length, white space in web addresses --------------------------------------------------------


def test_markdown_has_at_most_20000_characters_and_urls_refuse_unicode_white_space(database: str) -> None:
    def fits(data_type: str, value: object) -> object:
        return scalar(database, "select cmdb.attr_value_ok(%s, null, null, %s)", data_type, json.dumps(value))

    assert fits("markdown", "a" * 20000) is True
    assert fits("markdown", "a" * 20001) is False
    assert fits("text", "a" * 20001) is True  # only Markdown is rendered
    for space in [" ", "\t", "\u000b", " ", " ", " ", " ", " ", " ", " ",
                  " ", "　", "﻿", "\u0085"]:  # fmt: skip
        assert fits("url", f"https://a{space}b.example/") is False, repr(space)
        assert fits("url", f"https://a.example/x{space}y") is False, repr(space)
    assert fits("url", "https://a.example/x​y") is True  # zero width space: not white space in JavaScript
    assert fits("url", "HTTPS://Example.org/café?q=1#top") is True

    async def scenario(api: Api) -> None:
        ok(
            await api(
                "POST", "/metamodel/classes", body={"code": "kiosk", "label": "Kiosk", "parent": "ci"}, headers=ACTOR
            ),
            201,
        )
        attr = {"code": "notes", "label": "Notes", "data_type": "markdown"}
        ok(await api("POST", "/metamodel/classes/kiosk/attributes", body=attr, headers=ACTOR), 201)
        csv = f"class,name,notes\nkiosk,k-1,{'a' * 20001}\n"
        check = ok(await api("POST", "/imports/cis", body=csv, headers=ACTOR))
        assert "a text of at most 20,000 characters" in json.dumps(check["rows"])

    run(Settings(database_url=database), scenario)

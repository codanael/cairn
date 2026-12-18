"""Phase 7, step 1: the tenancy checks of tests/test_tenancy_rls.py for the schema `collab` (ADR 0017, ADR 0067).

- Every table of `collab` has row level security, a policy and a grant for `cairn_scoped`; no function of `collab` is
  SECURITY DEFINER; `cairn_scoped` without a scope sees no row.
- A unit sees nothing of another unit's notes and links: a reader of unit B gets 404 on the notes and the links of an
  item of unit A, cannot add or remove there, and no answer names anything of unit A. The leak suite of
  tests/test_tenancy_rls.py also calls the new GET operations.
- A version of a link cannot be forged with a plain insert.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
from collections.abc import Iterator

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_tenancy_rls import Estate, _new_database, build, token

ADMIN = {"X-Actor": "olga", "X-Change-Reason": "collab tenancy test"}
# Words only unit A writes: none may reach unit B.
CANARY = "alphanote"


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("collab-tenancy-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "collab_rls")


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def _zara(url: str, e: Estate) -> None:
    """Zara (rssi, read-only) with a read grant on Zeta Health: a reader of unit B."""

    async def scenario(api: Api) -> None:
        zara = ok(
            await api(
                "POST",
                "/people",
                body={"name": "Zara Reader", "organization_id": e.health, "keycloak_subject": "sub-zara"},
                headers=ADMIN,
            ),
            201,
        )
        body = {"organization_id": e.health, "level": "read", "party_id": zara["id"]}
        ok(await api("POST", "/grants", body=body, headers=ADMIN), 201)

    run(Settings(database_url=url), scenario)


def test_a_reader_of_unit_b_gets_404_on_the_notes_and_links_of_unit_a(database: str, key: TestKey) -> None:
    e = build(database)
    _zara(database, e)
    alma = token(key, "alma", "product-owner")
    zelda = token(key, "zelda", "product-owner")
    zara = token(key, "zara", "rssi")

    async def scenario(api: Api) -> None:
        note = ok(await api("POST", f"/cis/{e.alpha_app}/notes", token=alma, body={"body": f"{CANARY} 1"}), 201)
        link = ok(
            await api(
                "POST",
                f"/cis/{e.alpha_app}/links",
                token=alma,
                body={"label": CANARY, "url": f"https://{CANARY}.example/"},
            ),
            201,
        )
        # Unit B adds its own note; unit A cannot see it.
        theirs = ok(await api("POST", f"/cis/{e.zeta_app}/notes", token=zara, body={"body": "zeta note"}), 201)
        assert (await api("GET", f"/cis/{e.zeta_app}/notes", token=alma)).status == 404
        assert (await api("DELETE", f"/notes/{theirs['id']}", token=alma)).status == 404

        for who in (zara, zelda):
            for method, path, body in (
                ("GET", f"/cis/{e.alpha_app}/notes", None),
                ("GET", f"/cis/{e.alpha_app}/links", None),
                ("POST", f"/cis/{e.alpha_app}/notes", {"body": "from b"}),
                ("DELETE", f"/notes/{note['id']}", None),
            ):
                reply = await api(method, path, token=who, body=body)
                assert reply.status == 404, (method, path, reply.body)
                assert CANARY not in json.dumps(reply.body)
            # Writes of links by a writer of unit B: as for an id that does not exist.
            if who == zelda:
                for method, path, body in (
                    ("POST", f"/cis/{e.alpha_app}/links", {"label": "x", "url": "https://x/"}),
                    ("PATCH", f"/links/{link['id']}", {"label": "x"}),
                    ("DELETE", f"/links/{link['id']}", None),
                ):
                    reply = await api(method, path, token=who, body=body)
                    assert reply.status == 404, (method, path, reply.body)
            # The delete preview of an item of unit B counts nothing of unit A.
            preview = ok(await api("GET", f"/cis/{e.zeta_app}/delete-preview", token=zelda))
            assert CANARY not in json.dumps(preview)
        # Unit A still has its note and its link, unchanged.
        page = ok(await api("GET", f"/cis/{e.alpha_app}/notes", token=alma))
        assert page["total"] == 1 and as_dict(page["items"][0])["body"] == f"{CANARY} 1"  # type: ignore[index]
        links = ok(await api("GET", f"/cis/{e.alpha_app}/links", token=alma))
        assert [as_dict(x)["label"] for x in links["items"]] == [CANARY]  # type: ignore[attr-defined]

    run(oidc(database), scenario, FakeIssuer([key]))


def test_every_table_of_collab_has_row_level_security_and_no_definer_function(database: str) -> None:
    with psycopg.connect(database) as conn:
        tables = conn.execute(
            b"select c.relname, c.relrowsecurity, has_table_privilege('cairn_scoped', c.oid, 'select'), "
            b"exists (select 1 from pg_policy p where p.polrelid = c.oid) "
            b"from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            b"where n.nspname = 'collab' and c.relkind in ('r', 'p')"
        ).fetchall()
        definers = conn.execute(
            b"select p.proname from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            b"where (n.nspname = 'collab' or p.proname = 'check_ci_addition') and p.prosecdef"
        ).fetchall()
        views = conn.execute(
            b"select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            b"where n.nspname = 'collab' and c.relkind in ('v', 'm')"
        ).fetchall()
    assert {t[0] for t in tables} >= {"note", "link", "history"}
    assert all(t[1] and t[2] and t[3] for t in tables), tables
    assert definers == []
    assert views == [], "a view of collab needs security_invoker = true: add it to this test"


def test_fail_closed_cairn_scoped_without_a_scope_sees_no_note_link_or_version(database: str) -> None:
    e = build(database)

    async def scenario(api: Api) -> None:
        ok(await api("POST", f"/cis/{e.alpha_app}/notes", body={"body": "n"}, headers=ADMIN), 201)
        ok(await api("POST", f"/cis/{e.it_esx}/notes", body={"body": "shared"}, headers=ADMIN), 201)
        link = {"label": "l", "url": "https://l/"}
        ok(await api("POST", f"/cis/{e.alpha_app}/links", body=link, headers=ADMIN), 201)

    run(Settings(database_url=database), scenario)
    with psycopg.connect(database) as conn:
        assert conn.execute(b"select count(*) from collab.note").fetchone() == (2,)
        conn.execute(b"set local role cairn_scoped")
        for table in ("collab.note", "collab.link", "collab.history"):
            row = conn.execute(f"select count(*) from {table}".encode()).fetchone()  # noqa: S608 (constant names)
            assert row == (0,), table
        assert conn.execute(b"update collab.note set body = null").rowcount == 0
        assert conn.execute(b"delete from collab.link").rowcount == 0


def test_a_scoped_caller_cannot_forge_a_version_or_a_note_of_another_unit(database: str) -> None:
    e = build(database)
    with psycopg.connect(database) as conn:
        conn.execute(
            b"select cmdb.begin_change('alma', null, null, null, 'api', 'sub-alma', %s::text[])", (["product-owner"],)
        )
        assert conn.execute(b"select current_user").fetchone() == ("cairn_scoped",)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute(
                b"insert into collab.history (kind, ref, ci_id, op, snapshot, actor, change_set_id) "
                b"values ('link', 'x', %s, 'insert', '{}', 'alma', cmdb.current_change_set())",
                (e.alpha_app,),
            )
        # A note on an item of unit B: the item is hidden, so the check finds no item.
        with pytest.raises(psycopg.Error) as caught, conn.transaction():
            conn.execute(
                b"insert into collab.note (ci_id, body, author, change_set_id) values (%s, 'x', '', 0)", (e.zeta_app,)
            )
        assert caught.value.sqlstate == "CMD01"
        assert conn.execute(b"select collab.add_note(%s, 'x', 'sub-alma')", (e.zeta_app,)).fetchone() == (None,)
        assert conn.execute(b"select collab.notes_json(%s, 'sub-alma', 10, 0)", (e.zeta_app,)).fetchone() == (None,)
        assert conn.execute(b"select collab.links_json(%s)", (e.zeta_app,)).fetchone() == (None,)


def test_the_notes_of_an_item_are_read_through_its_index_as_a_scoped_caller(database: str) -> None:
    """docs/data-access.md rule 7: the notes of one item, as a scoped caller, use the index `note_ci` (uuid equality is
    LEAKPROOF, so row level security does not stop it), with many notes on other items."""
    e = build(database)
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('seed', 'many notes')")
        conn.execute(
            b"insert into collab.note (ci_id, body, author, change_set_id) "
            b"select c, 'n' || g, '', 0 from generate_series(1, 1500) g, unnest(%s::uuid[]) c",
            ([e.alpha_inst, e.zeta_app],),
        )
        conn.execute(b"insert into collab.note (ci_id, body, author, change_set_id) values (%s, 'one', '', 0)",
                     (e.alpha_app,))  # fmt: skip
        conn.commit()
        conn.execute(b"analyze collab.note")
        conn.execute(
            b"select cmdb.begin_change('alma', null, null, null, 'api', 'sub-alma', %s::text[])", (["product-owner"],)
        )
        plan = "\n".join(
            str(r[0])
            for r in conn.execute(
                b"explain select n from collab.note n where n.ci_id = %s "
                b"order by n.created_at desc, n.id desc limit 50",
                (e.alpha_app,),
            ).fetchall()
        )
        page = conn.execute(b"select collab.notes_json(%s, 'sub-alma', 50, 0)", (e.alpha_app,)).fetchone()
    assert "note_ci" in plan, plan
    assert page is not None and page[0]["total"] == 1

"""Phase 7, step 1: notes and web links on an item (roadmap 7.1, ADR 0067, migration 0079).

- A writer of unit A adds a note and a link on an item of A, and reads them back.
- A read-only role adds a note (owner's answer to question 7 of the design) but gets 403 on links.
- A note never changes; its author or an administrator removes it, and a removed note shows who and when, no text.
- A `javascript:` address, and other addresses that are not http or https, are refused (also in SQL).
- Notes and links are in the delete preview, and stay with a deleted item.
- Only the note writes carry the mark `x-cairn-notes`, in the app and in the committed OpenAPI file.

The estate is the one of tests/test_tenancy_rls.py, with read isolation on; unit B is in tests/test_collab_tenancy.py.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn.app import create_app
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_tenancy_rls import Estate, _new_database, build, token

ADMIN = {"X-Actor": "olga", "X-Change-Reason": "collab test"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("collab-notes-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "collab")


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def items(reply: Answer) -> list[dict[str, object]]:
    body = ok(reply)
    found = body["items"]
    assert isinstance(found, list)
    return [as_dict(x) for x in found]


def _rita(url: str, e: Estate) -> None:
    """Rita (rssi, read-only) with a read grant on Alpha Retail."""

    async def scenario(api: Api) -> None:
        rita = ok(
            await api(
                "POST",
                "/people",
                body={"name": "Rita Reader", "organization_id": e.retail, "keycloak_subject": "sub-rita"},
                headers=ADMIN,
            ),
            201,
        )
        body = {"organization_id": e.retail, "level": "read", "party_id": rita["id"]}
        ok(await api("POST", "/grants", body=body, headers=ADMIN), 201)

    run(Settings(database_url=url), scenario)


def test_a_writer_adds_a_note_and_a_link_and_reads_them_back(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")

    async def scenario(api: Api) -> None:
        empty = ok(await api("GET", f"/cis/{e.alpha_app}/notes", token=alma))
        assert empty["total"] == 0 and empty["items"] == [] and empty["may_add"] is True
        note = ok(
            await api("POST", f"/cis/{e.alpha_app}/notes", token=alma, body={"body": "Disk **full** on Monday"}), 201
        )
        assert note["body"] == "Disk **full** on Monday" and note["author"] == "alma"
        assert note["mine"] is True and note["may_remove"] is True and note["removed"] is False
        assert note["ci_id"] == e.alpha_app and note["removed_at"] is None and note["removed_by"] is None
        second = ok(await api("POST", f"/cis/{e.alpha_app}/notes", token=alma, body={"body": "Fixed"}), 201)
        page = ok(await api("GET", f"/cis/{e.alpha_app}/notes", token=alma))
        assert page["total"] == 2 and [n["id"] for n in items_of(page)] == [second["id"], note["id"]]
        one = ok(await api("GET", f"/cis/{e.alpha_app}/notes?limit=1&offset=1", token=alma))
        assert one["total"] == 2 and [n["id"] for n in items_of(one)] == [note["id"]]

        link = ok(
            await api(
                "POST",
                f"/cis/{e.alpha_app}/links",
                token=alma,
                body={"label": " Runbook ", "url": "https://wiki.example/runbook?x=1#top"},
            ),
            201,
        )
        assert link["label"] == "Runbook" and link["url"] == "https://wiki.example/runbook?x=1#top"
        assert link["created_by"] == "alma" and link["row_version"] == 1
        await api("POST", f"/cis/{e.alpha_app}/links", token=alma, body={"label": "API docs", "url": "http://docs/a"})
        links = items(await api("GET", f"/cis/{e.alpha_app}/links", token=alma))
        assert [x["label"] for x in links] == ["API docs", "Runbook"]

        changed = ok(
            await api("PATCH", f"/links/{link['id']}", token=alma, body={"label": "Run book", "row_version": 1})
        )
        assert changed["label"] == "Run book" and changed["row_version"] == 2 and changed["url"] == link["url"]
        stale = await api("PATCH", f"/links/{link['id']}", token=alma, body={"label": "Old", "row_version": 1})
        assert stale.status == 409, stale.body
        assert (await api("DELETE", f"/links/{link['id']}", token=alma)).status == 204
        assert (await api("DELETE", f"/links/{link['id']}", token=alma)).status == 404
        assert [x["label"] for x in items(await api("GET", f"/cis/{e.alpha_app}/links", token=alma))] == ["API docs"]

    run(oidc(database), scenario, FakeIssuer([key]))
    with psycopg.connect(database) as conn:
        rows = conn.execute(b"select op from collab.history where kind = 'link' order by id").fetchall()
        origin = conn.execute(
            b"select i.actor, i.actor_subject from collab.note n join cmdb.change_set_info i on i.id = n.change_set_id "
            b"limit 1"
        ).fetchone()
    assert [r[0] for r in rows] == ["insert", "insert", "update", "delete"]
    assert origin == ("alma", "sub-alma")


def items_of(page: dict[str, object]) -> list[dict[str, object]]:
    found = page["items"]
    assert isinstance(found, list)
    return [as_dict(x) for x in found]


def test_a_read_only_role_adds_a_note_but_no_link(database: str, key: TestKey) -> None:
    e = build(database)
    _rita(database, e)
    rita = token(key, "rita", "rssi")
    alma = token(key, "alma", "product-owner")

    async def scenario(api: Api) -> None:
        link = ok(
            await api("POST", f"/cis/{e.alpha_app}/links", token=alma, body={"label": "Wiki", "url": "https://w/"}),
            201,
        )
        assert ok(await api("GET", f"/cis/{e.alpha_app}/notes", token=rita))["may_add"] is True
        note = ok(await api("POST", f"/cis/{e.alpha_app}/notes", token=rita, body={"body": "Audit finding 12"}), 201)
        assert note["author"] == "rita" and note["mine"] is True
        assert [x["label"] for x in items(await api("GET", f"/cis/{e.alpha_app}/links", token=rita))] == ["Wiki"]
        for method, path, body in (
            ("POST", f"/cis/{e.alpha_app}/links", {"label": "x", "url": "https://x/"}),
            ("PATCH", f"/links/{link['id']}", {"label": "y"}),
            ("DELETE", f"/links/{link['id']}", None),
        ):
            reply = await api(method, path, token=rita, body=body)
            assert reply.status == 403, (method, path, reply.body)
        # A shared organization that rita reads only because it is shared: no note there.
        shared = ok(await api("GET", f"/cis/{e.it_esx}/notes", token=rita))
        assert shared["may_add"] is False
        refused = await api("POST", f"/cis/{e.it_esx}/notes", token=rita, body={"body": "hello"})
        assert refused.status == 403, refused.body
        assert "grant" in str(as_dict(refused.body)["detail"])

    run(oidc(database), scenario, FakeIssuer([key]))


def test_a_removed_note_shows_who_and_when_and_no_text(database: str, key: TestKey) -> None:
    e = build(database)
    _rita(database, e)
    rita = token(key, "rita", "rssi")
    alma = token(key, "alma", "product-owner")
    admin = token(key, "ada", "admin")

    async def scenario(api: Api) -> None:
        mine = ok(await api("POST", f"/cis/{e.alpha_app}/notes", token=alma, body={"body": "secret: jane@x"}), 201)
        hers = ok(await api("POST", f"/cis/{e.alpha_app}/notes", token=rita, body={"body": "by rita"}), 201)
        seen = {n["id"]: n for n in items_of(ok(await api("GET", f"/cis/{e.alpha_app}/notes", token=rita)))}
        assert seen[mine["id"]]["may_remove"] is False and seen[mine["id"]]["mine"] is False
        refused = await api("DELETE", f"/notes/{mine['id']}", token=rita)
        assert refused.status == 403, refused.body

        removed = ok(await api("DELETE", f"/notes/{mine['id']}", token=alma))
        assert removed["removed"] is True and removed["body"] is None and removed["removed_by"] == "alma"
        assert removed["removed_at"] is not None and removed["may_remove"] is False
        again = await api("DELETE", f"/notes/{mine['id']}", token=alma)
        assert again.status == 422, again.body
        listed = {n["id"]: n for n in items_of(ok(await api("GET", f"/cis/{e.alpha_app}/notes", token=rita)))}
        assert listed[mine["id"]]["body"] is None and listed[mine["id"]]["author"] == "alma"
        assert listed[mine["id"]]["removed_by"] == "alma"
        assert "jane" not in json.dumps(listed)

        # An administrator removes any note.
        assert ok(await api("DELETE", f"/notes/{hers['id']}", token=admin))["removed_by"] == "ada"
        missing = await api("DELETE", "/notes/00000000-0000-0000-0000-000000000001", token=admin)
        assert missing.status == 404

    run(oidc(database), scenario, FakeIssuer([key]))
    with psycopg.connect(database) as conn:
        assert conn.execute(b"select count(*) from collab.note where body is not null").fetchone() == (0,)
        assert conn.execute(b"select count(*) from collab.note where body like '%jane%'").fetchone() == (0,)


def test_a_note_never_changes_and_is_never_deleted(database: str) -> None:
    e = build(database, isolated=False)

    async def scenario(api: Api) -> str:
        note = ok(await api("POST", f"/cis/{e.alpha_app}/notes", body={"body": "first"}, headers=ADMIN), 201)
        assert note["author"] == "olga" and note["may_remove"] is True
        return str(note["id"])

    note_id = run(Settings(database_url=database), scenario)
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('dba', 'test')")
        for sql in (
            b"update collab.note set body = 'changed' where id = %s",
            b"update collab.note set author = 'someone' where id = %s",
            b"delete from collab.note where id = %s",
        ):
            with pytest.raises(psycopg.Error) as caught, conn.transaction():
                conn.execute(sql, (note_id,))
            assert caught.value.sqlstate == "CMD01", sql
        # The author comes from the change set, never from the input.
        conn.execute(
            b"insert into collab.note (ci_id, body, author, author_subject, change_set_id) "
            b"values (%s, 'x', 'forged', 'sub-forged', 1)",
            (e.alpha_app,),
        )
        row = conn.execute(b"select author, author_subject from collab.note where body = 'x'").fetchone()
    assert row == ("dba", None)


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "JavaScript:alert(1)",
        "data:text/html,<script>x</script>",
        "ftp://files/x",
        "https://user:pw@host/x",
        "https://host/a b",
        "//host/x",
        "https://host/\nx",
        "https://h/" + "a" * 2000,
        # Unicode spaces and invisible format characters, refused whatever the locale of the database.
        "https://x\u202emoc.evil/",
        "https://x\u200b",
        "https://x\u00a0y/",
        "https://x\u0085y/",
        "https://x\u1680y/",
        "https://x\u180ey/",
        "https://x\u2000y/",
        "https://x\u200fy/",
        "https://x\u2028y/",
        "https://x\u202fy/",
        "https://x\u205fy/",
        "https://x\u2066y/",
        "https://x\u206fy/",
        "https://x\u3000y/",
        "https://x\ufeffy/",
        "https://x/\u0001",
        "https://x/\u009f",
    ],
)
def test_an_address_that_is_not_http_or_https_is_refused(database: str, url: str) -> None:
    e = build(database, isolated=False)

    async def scenario(api: Api) -> list[int]:
        added = await api("POST", f"/cis/{e.alpha_app}/links", body={"label": "x", "url": url}, headers=ADMIN)
        good = ok(
            await api("POST", f"/cis/{e.alpha_app}/links", body={"label": "ok", "url": "https://h/"}, headers=ADMIN),
            201,
        )
        changed = await api("PATCH", f"/links/{good['id']}", body={"url": url}, headers=ADMIN)
        return [added.status, changed.status]

    assert run(Settings(database_url=database), scenario) == [422, 422]
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('dba', 'test')")
        with pytest.raises(psycopg.Error) as caught:
            conn.execute(
                b"insert into collab.link (ci_id, label, url, created_by, updated_by, change_set_id) "
                b"values (%s, 'x', %s, '', '', 0)",
                (e.alpha_app, url),
            )
    assert caught.value.sqlstate == "CMD01"


def test_notes_and_links_are_in_the_delete_preview_and_stay_with_a_deleted_item(database: str) -> None:
    e = build(database, isolated=False)

    async def scenario(api: Api) -> None:
        await api("POST", f"/cis/{e.alpha_app}/notes", body={"body": "one"}, headers=ADMIN)
        gone = ok(await api("POST", f"/cis/{e.alpha_app}/notes", body={"body": "two"}, headers=ADMIN), 201)
        await api("DELETE", f"/notes/{gone['id']}", headers=ADMIN)
        await api("POST", f"/cis/{e.alpha_app}/links", body={"label": "a", "url": "https://a/"}, headers=ADMIN)
        preview = ok(await api("GET", f"/cis/{e.alpha_app}/delete-preview"))
        counts = {as_dict(x)["code"]: as_dict(x)["count"] for x in preview["effects"]}  # type: ignore[attr-defined]
        assert counts["notes"] == 1 and counts["links"] == 1

        assert (await api("DELETE", f"/cis/{e.alpha_app}", headers=ADMIN)).status == 204
        page = ok(await api("GET", f"/cis/{e.alpha_app}/notes"))
        assert page["total"] == 2 and page["may_add"] is False
        refused = await api("POST", f"/cis/{e.alpha_app}/notes", body={"body": "three"}, headers=ADMIN)
        assert refused.status == 422 and "deleted" in str(as_dict(refused.body)["detail"])
        assert len(items(await api("GET", f"/cis/{e.alpha_app}/links"))) == 1
        refused = await api("POST", f"/cis/{e.alpha_app}/links", body={"label": "b", "url": "https://b/"})
        assert refused.status == 422

    run(Settings(database_url=database), scenario)


def test_unknown_items_and_bad_bodies(database: str) -> None:
    build(database, isolated=False)
    nobody = "00000000-0000-0000-0000-000000000001"

    async def scenario(api: Api) -> None:
        for method, path, body in (
            ("GET", f"/cis/{nobody}/notes", None),
            ("POST", f"/cis/{nobody}/notes", {"body": "x"}),
            ("GET", f"/cis/{nobody}/links", None),
            ("POST", f"/cis/{nobody}/links", {"label": "x", "url": "https://x/"}),
            ("PATCH", f"/links/{nobody}", {"label": "x"}),
            ("DELETE", f"/links/{nobody}", None),
            ("DELETE", f"/notes/{nobody}", None),
        ):
            reply = await api(method, path, body=body, headers=ADMIN)
            assert reply.status == 404, (method, path, reply.body)
        e_ci = str(as_dict((await api("GET", "/cis?limit=1")).body)["items"][0]["id"])  # type: ignore[index]
        for body in ({"body": ""}, {"body": "   "}, {"body": "x" * 20001}, {"body": "a\x00b"}, {"text": "x"}):
            reply = await api("POST", f"/cis/{e_ci}/notes", body=body, headers=ADMIN)
            assert reply.status == 422, (body, reply.body)
        for body in ({"label": "", "url": "https://x/"}, {"label": "a\nb", "url": "https://x/"}, {"label": "x"}):
            reply = await api("POST", f"/cis/{e_ci}/links", body=body, headers=ADMIN)
            assert reply.status == 422, (body, reply.body)

    run(Settings(database_url=database), scenario)


def test_only_the_note_writes_carry_the_mark_notes() -> None:
    """`x-cairn-notes` opens a write to the read-only roles. A route that carried it by mistake would let a reader
    write: pin the list, in the app and in the committed OpenAPI file."""
    from cairn.auth.api import is_note_write

    def routes(found: list[object]) -> Iterator[object]:
        for item in found:
            inner = getattr(item, "original_router", None) or item
            if hasattr(inner, "routes"):
                yield from routes(list(inner.routes))
            else:
                yield item

    every = list(routes(list(create_app(Settings(database_url="postgresql://?host=/nonexistent")).routes)))
    marked = {(m, str(getattr(r, "path", ""))) for r in every if is_note_write(r) for m in getattr(r, "methods", ())}
    expected = {("POST", "/cis/{ci_id}/notes"), ("DELETE", "/notes/{note_id}")}
    assert marked == expected
    spec = json.loads((Path(__file__).parent.parent / "openapi.json").read_text(encoding="utf-8"))
    in_spec = {
        (method.upper(), path)
        for path, item in spec["paths"].items()
        for method, operation in item.items()
        if isinstance(operation, dict) and operation.get("x-cairn-notes") is True
    }
    assert in_spec == expected
    assert not is_note_write(None) and not is_note_write(object())

"""Phase 7, step 3: ticket links with a URL template (roadmap 7.4, migration 0081, ADR 0069).

- With the template `https://jira.example/browse/{ref}`, the reference `OPS-12` gives that link; `OPS-12/../x` is
  refused by the pattern; with no pattern, `?`, `#`, `/` and spaces in a reference are percent-encoded.
- A template without `{ref}`, with it twice or in the host, or with `javascript:` is refused; so are a pattern that
  does not compile and one with a back reference. By the API and by the database.
- Only an administrator manages the tools (403, CMD03 in the database); everyone reads them.
- A reader with a read grant cannot add a ticket link (403); who may change the item adds and removes one.
- `GET /tickets?system=&ref=` lists only the items the caller reads (read isolation on); with the write check on and
  read isolation off, a writer of unit B reads the links of unit A but cannot add or remove there.
- One default tool at most; a tool with links is not deleted, only turned off; links are in the delete preview and
  in collab.history.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

from collections.abc import Iterator
from urllib.parse import quote

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_tenancy_rls import Estate, _new_database, build, token

ADMIN = {"X-Actor": "olga", "X-Change-Reason": "collab tickets test"}
JIRA = {
    "code": "jira",
    "name": "Jira",
    "url_template": "https://jira.example/browse/{ref}",
    "ref_pattern": "^[A-Z][A-Z0-9]+-[0-9]+$",
    "is_default": True,
}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("collab-tickets-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "collab_tk")


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def items(body: dict[str, object]) -> list[dict[str, object]]:
    found = body["items"]
    assert isinstance(found, list)
    return [as_dict(x) for x in found]


def detail(reply: Answer) -> str:
    return str(as_dict(reply.body).get("detail"))


def _jira(url: str, **changes: object) -> None:
    """The tool Jira, added with sign-in off."""

    async def scenario(api: Api) -> None:
        ok(await api("POST", "/ticket-systems", body={**JIRA, **changes}, headers=ADMIN), 201)

    run(Settings(database_url=url), scenario)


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


def test_the_template_and_a_reference_give_the_link_and_the_pattern_refuses_a_path(database: str, key: TestKey) -> None:
    e = build(database)
    _jira(database)
    alma = token(key, "alma", "product-owner")

    async def scenario(api: Api) -> None:
        tools = ok(await api("GET", "/ticket-systems", token=alma))
        assert tools["default_code"] == "jira" and tools["may_manage"] is False
        assert [t["code"] for t in items(tools)] == ["jira"]

        link = ok(
            await api("POST", f"/cis/{e.alpha_app}/tickets", token=alma, body={"system": "jira", "ref": " OPS-12 "}),
            201,
        )
        assert link["url"] == "https://jira.example/browse/OPS-12"
        assert link["ref"] == "OPS-12" and link["system"] == "jira" and link["system_name"] == "Jira"
        assert link["label"] is None and link["created_by"] == "alma"
        listed = items(ok(await api("GET", f"/cis/{e.alpha_app}/tickets", token=alma)))
        assert [(t["ref"], t["url"]) for t in listed] == [("OPS-12", "https://jira.example/browse/OPS-12")]

        for ref in ("OPS-12/../x", "ops-12", "OPS-12?x=1", "OPS-"):
            refused = await api("POST", f"/cis/{e.alpha_app}/tickets", token=alma, body={"system": "jira", "ref": ref})
            assert refused.status == 422, (ref, refused.body)
            assert "does not have the form of the references of Jira" in detail(refused)
        again = await api("POST", f"/cis/{e.alpha_app}/tickets", token=alma, body={"system": "jira", "ref": "OPS-12"})
        assert again.status == 409, again.body
        unknown = await api("POST", f"/cis/{e.alpha_app}/tickets", token=alma, body={"system": "glpi", "ref": "1"})
        assert unknown.status == 422 and "unknown ticket tool" in detail(unknown)
        assert len(items(ok(await api("GET", f"/cis/{e.alpha_app}/tickets", token=alma)))) == 1

        found = ok(await api("GET", "/tickets?system=jira&ref=OPS-12", token=alma))
        assert found["url"] == "https://jira.example/browse/OPS-12"
        assert [(i["ci_id"], i["ticket_id"], i["deleted"]) for i in items(found)] == [(e.alpha_app, link["id"], False)]
        assert (await api("DELETE", f"/tickets/{link['id']}", token=alma)).status == 204
        assert (await api("DELETE", f"/tickets/{link['id']}", token=alma)).status == 404
        assert items(ok(await api("GET", f"/cis/{e.alpha_app}/tickets", token=alma))) == []

    run(oidc(database), scenario, FakeIssuer([key]))
    with psycopg.connect(database) as conn:
        rows = conn.execute(
            b"select kind, op, ci_id::text, snapshot ->> 'ref' from collab.history "
            b"where kind in ('ticket', 'ticket_system') order by id"
        ).fetchall()
    assert rows == [
        ("ticket_system", "insert", None, None),
        ("ticket", "insert", e.alpha_app, "OPS-12"),
        ("ticket", "delete", e.alpha_app, "OPS-12"),
    ]


@pytest.mark.parametrize(
    ("ref", "encoded"),
    [
        ("A?b#c", "A%3Fb%23c"),
        ("OPS-12/../x", "OPS-12%2F..%2Fx"),
        ("a b&c=d", "a%20b%26c%3Dd"),
        ("Été_1~2", "%C3%89t%C3%A9_1~2"),
        ("x'(y)*!", "x%27%28y%29%2A%21"),
    ],
)
def test_a_reference_is_percent_encoded_when_the_tool_has_no_pattern(database: str, ref: str, encoded: str) -> None:
    e = build(database, isolated=False)

    async def scenario(api: Api) -> None:
        tool = {"code": "desk", "name": "Service desk", "url_template": "http://desk.example/t?id={ref}&v=1"}
        ok(await api("POST", "/ticket-systems", body=tool, headers=ADMIN), 201)
        link = ok(
            await api("POST", f"/cis/{e.alpha_app}/tickets", body={"system": "desk", "ref": ref}, headers=ADMIN), 201
        )
        assert link["url"] == f"http://desk.example/t?id={encoded}&v=1"
        assert link["ref"] == ref
        found = ok(await api("GET", f"/tickets?system=desk&ref={quote(ref, safe='')}"))
        assert found["url"] == link["url"] and len(items(found)) == 1

    run(Settings(database_url=database), scenario)


@pytest.mark.parametrize(
    "template",
    [
        "https://jira.example/browse/",
        "https://jira.example/browse/{ref}/{ref}",
        "https://{ref}.example/browse",
        "https://jira.example:{ref}/browse",
        "https://jira.example{ref}",
        "javascript:alert(1)//{ref}",
        "JavaScript:alert(1)//{ref}",
        "https://jira.example/go?u=javascript:{ref}",
        "ftp://jira.example/{ref}",
        "https://user@jira.example/{ref}",
        "https://jira.example/browse/{REF}",
        "https://jira.example/browse/{ref}{x}",
        "https://jira.example/a b/{ref}",
        "https://jira.example/\u202e/{ref}",
    ],
)
def test_a_template_without_ref_once_after_the_host_or_with_javascript_is_refused(database: str, template: str) -> None:
    build(database, isolated=False)

    async def scenario(api: Api) -> list[int]:
        added = await api(
            "POST", "/ticket-systems", body={"code": "t", "name": "T", "url_template": template}, headers=ADMIN
        )
        good = {"code": "g", "name": "G", "url_template": "https://g.example/{ref}"}
        ok(await api("POST", "/ticket-systems", body=good, headers=ADMIN), 201)
        changed = await api("PATCH", "/ticket-systems/g", body={"url_template": template}, headers=ADMIN)
        return [added.status, changed.status]

    assert run(Settings(database_url=database), scenario) == [422, 422]
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('dba', 'test')")
        with pytest.raises(psycopg.Error) as caught:
            conn.execute(
                b"insert into collab.ticket_system (code, name, url_template, created_by, updated_by, change_set_id) "
                b"values ('x', 'X', %s, '', '', 0)",
                (template,),
            )
    assert caught.value.sqlstate == "CMD01"


@pytest.mark.parametrize("pattern", ["([A-Z", "(a)\\1", "[[:nope:]]", "(?i)abc", "a{2,1}"])
def test_a_pattern_that_does_not_compile_or_has_a_back_reference_is_refused(database: str, pattern: str) -> None:
    build(database, isolated=False)

    async def scenario(api: Api) -> list[int]:
        tool = {"code": "t", "name": "T", "url_template": "https://t.example/{ref}", "ref_pattern": pattern}
        added = await api("POST", "/ticket-systems", body=tool, headers=ADMIN)
        good = {"code": "g", "name": "G", "url_template": "https://g.example/{ref}"}
        ok(await api("POST", "/ticket-systems", body=good, headers=ADMIN), 201)
        changed = await api("PATCH", "/ticket-systems/g", body={"ref_pattern": pattern}, headers=ADMIN)
        return [added.status, changed.status]

    assert run(Settings(database_url=database), scenario) == [422, 422]


def test_an_unanchored_pattern_still_matches_the_whole_reference(database: str) -> None:
    e = build(database, isolated=False)

    async def scenario(api: Api) -> list[int]:
        tool = {"code": "t", "name": "T", "url_template": "https://t.example/{ref}", "ref_pattern": "[0-9]+|INC[0-9]+"}
        ok(await api("POST", "/ticket-systems", body=tool, headers=ADMIN), 201)
        answers = []
        for ref in ("123", "INC42", "123/../x", "x123", "INC42x"):
            reply = await api("POST", f"/cis/{e.alpha_app}/tickets", body={"system": "t", "ref": ref}, headers=ADMIN)
            answers.append(reply.status)
        return answers

    assert run(Settings(database_url=database), scenario) == [201, 201, 422, 422, 422]


def test_only_an_administrator_manages_the_tools_and_everyone_reads_them(database: str, key: TestKey) -> None:
    e = build(database)
    _jira(database)
    _rita(database, e)
    olga = token(key, "olga", "admin")
    callers = [token(key, "alma", "product-owner"), token(key, "ivan", "importer"), token(key, "rita", "rssi")]

    async def scenario(api: Api) -> None:
        for who in callers:
            assert ok(await api("GET", "/ticket-systems", token=who))["may_manage"] is False
            tool = {"code": "desk", "name": "Desk", "url_template": "https://d.example/{ref}"}
            assert (await api("POST", "/ticket-systems", token=who, body=tool)).status == 403
            assert (await api("PATCH", "/ticket-systems/jira", token=who, body={"name": "X"})).status == 403
            assert (await api("DELETE", "/ticket-systems/jira", token=who)).status == 403
            # Before any lookup: an unknown code answers the same.
            assert (await api("DELETE", "/ticket-systems/nothing", token=who)).status == 403
        assert ok(await api("GET", "/ticket-systems", token=olga))["may_manage"] is True
        changed = ok(await api("PATCH", "/ticket-systems/jira", token=olga, body={"name": "Jira Ops"}))
        assert changed["name"] == "Jira Ops" and changed["row_version"] == 2 and changed["updated_by"] == "olga"
        assert (await api("PATCH", "/ticket-systems/nothing", token=olga, body={"name": "X"})).status == 404

    run(oidc(database), scenario, FakeIssuer([key]))
    # The database says no too, to a scoped caller without the role admin.
    with psycopg.connect(database) as conn:
        conn.execute(
            b"select cmdb.begin_change('alma', null, null, null, 'api', 'sub-alma', %s::text[])", (["product-owner"],)
        )
        with pytest.raises(psycopg.Error) as caught, conn.transaction():
            conn.execute(
                b"insert into collab.ticket_system (code, name, url_template, created_by, updated_by, change_set_id) "
                b"values ('x', 'X', 'https://x/{ref}', '', '', 0)"
            )
        assert caught.value.sqlstate == "CMD03"
        # A change or a removal finds no row to write (the policy), so nothing changes.
        assert conn.execute(b"update collab.ticket_system set name = 'X'").rowcount == 0
        assert conn.execute(b"delete from collab.ticket_system").rowcount == 0
        assert conn.execute(b"select name from collab.ticket_system").fetchall() == [("Jira Ops",)]
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute(
                b"insert into collab.history (kind, ref, ci_id, op, snapshot, actor, change_set_id) "
                b"values ('ticket_system', 'x', null, 'insert', '{}', 'alma', cmdb.current_change_set())"
            )


def test_a_reader_with_a_grant_cannot_add_or_remove_a_ticket_link(database: str, key: TestKey) -> None:
    e = build(database)
    _jira(database)
    _rita(database, e)
    alma = token(key, "alma", "product-owner")
    rita = token(key, "rita", "rssi")

    async def scenario(api: Api) -> None:
        link = ok(
            await api("POST", f"/cis/{e.alpha_app}/tickets", token=alma, body={"system": "jira", "ref": "OPS-1"}), 201
        )
        refused = await api("POST", f"/cis/{e.alpha_app}/tickets", token=rita, body={"system": "jira", "ref": "OPS-2"})
        assert refused.status == 403, refused.body
        assert (await api("DELETE", f"/tickets/{link['id']}", token=rita)).status == 403
        # Rita reads them, and the ticket lists the item for her.
        assert [t["ref"] for t in items(ok(await api("GET", f"/cis/{e.alpha_app}/tickets", token=rita)))] == ["OPS-1"]
        found = ok(await api("GET", "/tickets?system=jira&ref=OPS-1", token=rita))
        assert [i["ci_id"] for i in items(found)] == [e.alpha_app]

    run(oidc(database), scenario, FakeIssuer([key]))


def test_the_items_of_a_ticket_are_only_those_the_caller_reads(database: str, key: TestKey) -> None:
    e = build(database)
    _jira(database)
    alma = token(key, "alma", "product-owner")
    zelda = token(key, "zelda", "product-owner")
    olga = token(key, "olga", "admin")

    async def scenario(api: Api) -> None:
        ids = {}
        for ci in (e.alpha_app, e.zeta_app, e.it_esx):
            body = {"system": "jira", "ref": "OPS-7", "label": "outage"}
            ids[ci] = ok(await api("POST", f"/cis/{ci}/tickets", token=olga, body=body), 201)["id"]
        seen = {
            who: [i["ci_id"] for i in items(ok(await api("GET", "/tickets?system=jira&ref=OPS-7", token=t)))]
            for who, t in (("alma", alma), ("zelda", zelda), ("olga", olga))
        }
        assert set(seen["olga"]) == {e.alpha_app, e.zeta_app, e.it_esx}
        assert set(seen["alma"]) == {e.alpha_app, e.it_esx}
        assert set(seen["zelda"]) == {e.zeta_app, e.it_esx}
        # Unit B: the item of unit A and its ticket link are unknown.
        assert (await api("GET", f"/cis/{e.alpha_app}/tickets", token=zelda)).status == 404
        hidden = await api("POST", f"/cis/{e.alpha_app}/tickets", token=zelda, body={"system": "jira", "ref": "OPS-8"})
        assert hidden.status == 404, hidden.body
        assert (await api("DELETE", f"/tickets/{ids[e.alpha_app]}", token=zelda)).status == 404
        # A shared organization is read, not written, by unit B.
        assert (await api("DELETE", f"/tickets/{ids[e.it_esx]}", token=zelda)).status == 403
        assert (await api("GET", "/tickets?system=nothing&ref=OPS-7", token=alma)).status == 404
        assert items(ok(await api("GET", "/tickets?system=jira&ref=OPS-9", token=alma))) == []
        assert (await api("GET", "/tickets?system=jira", token=alma)).status == 422

    run(oidc(database), scenario, FakeIssuer([key]))
    with psycopg.connect(database) as conn:
        conn.execute(b"set local role cairn_scoped")
        assert conn.execute(b"select count(*) from collab.ci_ticket").fetchone() == (0,)
        # The tools hold no data of an organization: every caller reads them.
        assert conn.execute(b"select count(*) from collab.ticket_system").fetchone() == (1,)


def test_with_the_write_check_on_a_writer_of_unit_b_reads_but_does_not_write_on_unit_a(
    database: str, key: TestKey
) -> None:
    e = build(database, isolated=False)
    _jira(database)
    zelda = token(key, "zelda", "product-owner")
    olga = token(key, "olga", "admin")

    async def check_writes(api: Api) -> None:
        ok(await api("PUT", "/write-scope", body={"checked": True}, headers=ADMIN))

    run(Settings(database_url=database), check_writes)

    async def scenario(api: Api) -> None:
        theirs = ok(
            await api("POST", f"/cis/{e.alpha_app}/tickets", token=olga, body={"system": "jira", "ref": "OPS-3"}), 201
        )
        assert [t["ref"] for t in items(ok(await api("GET", f"/cis/{e.alpha_app}/tickets", token=zelda)))] == ["OPS-3"]
        refused = await api("POST", f"/cis/{e.alpha_app}/tickets", token=zelda, body={"system": "jira", "ref": "OPS-4"})
        assert refused.status == 403, refused.body
        assert (await api("DELETE", f"/tickets/{theirs['id']}", token=zelda)).status == 403
        ok(await api("POST", f"/cis/{e.zeta_app}/tickets", token=zelda, body={"system": "jira", "ref": "OPS-3"}), 201)
        found = items(ok(await api("GET", "/tickets?system=jira&ref=OPS-3", token=zelda)))
        assert {i["ci_id"] for i in found} == {e.alpha_app, e.zeta_app}

    run(oidc(database), scenario, FakeIssuer([key]))


def test_one_default_tool_a_tool_with_links_is_turned_off_not_deleted(database: str) -> None:
    e = build(database, isolated=False)

    async def scenario(api: Api) -> None:
        ok(await api("POST", "/ticket-systems", body=JIRA, headers=ADMIN), 201)
        glpi = {"code": "glpi", "name": "GLPI", "url_template": "https://glpi.example/ticket.form.php?id={ref}"}
        ok(await api("POST", "/ticket-systems", body={**glpi, "is_default": True}, headers=ADMIN), 201)
        tools = ok(await api("GET", "/ticket-systems"))
        assert tools["default_code"] == "glpi"
        assert {t["code"]: t["is_default"] for t in items(tools)} == {"jira": False, "glpi": True}
        ok(await api("PATCH", "/ticket-systems/jira", body={"is_default": True}, headers=ADMIN))
        assert ok(await api("GET", "/ticket-systems"))["default_code"] == "jira"
        ok(await api("PATCH", "/ticket-systems/jira", body={"is_default": False}, headers=ADMIN))
        assert ok(await api("GET", "/ticket-systems"))["default_code"] is None

        stale = await api("PATCH", "/ticket-systems/jira", body={"name": "J", "row_version": 1}, headers=ADMIN)
        assert stale.status == 409, stale.body
        empty = await api("PATCH", "/ticket-systems/jira", body={}, headers=ADMIN)
        assert empty.status == 422
        twice = await api("POST", "/ticket-systems", body=JIRA, headers=ADMIN)
        assert twice.status == 409
        # The pattern may be taken away.
        cleared = ok(await api("PATCH", "/ticket-systems/jira", body={"ref_pattern": None}, headers=ADMIN))
        assert cleared["ref_pattern"] is None

        body = {"system": "jira", "ref": "ops 1"}
        ok(await api("POST", f"/cis/{e.alpha_app}/tickets", body=body, headers=ADMIN), 201)
        refused = await api("DELETE", "/ticket-systems/jira", headers=ADMIN)
        assert refused.status == 422 and "turn it off instead" in detail(refused)
        ok(await api("PATCH", "/ticket-systems/jira", body={"active": False}, headers=ADMIN))
        off = await api("POST", f"/cis/{e.alpha_app}/tickets", body={"system": "jira", "ref": "2"}, headers=ADMIN)
        assert off.status == 422 and "turned off" in detail(off)
        # The link of a tool turned off stays, with its address.
        kept = items(ok(await api("GET", f"/cis/{e.alpha_app}/tickets")))
        assert [t["url"] for t in kept] == ["https://jira.example/browse/ops%201"]
        assert (await api("DELETE", "/ticket-systems/glpi", headers=ADMIN)).status == 204
        assert (await api("DELETE", "/ticket-systems/glpi", headers=ADMIN)).status == 404

    run(Settings(database_url=database), scenario)
    with psycopg.connect(database) as conn:
        ops = conn.execute(
            b"select op from collab.history where kind = 'ticket_system' and ref = 'glpi' order by id"
        ).fetchall()
    assert [o[0] for o in ops][0] == "insert" and ops[-1] == ("delete",)


def test_ticket_links_are_in_the_delete_preview_and_stay_with_a_deleted_item(database: str) -> None:
    e = build(database, isolated=False)
    _jira(database)

    async def scenario(api: Api) -> None:
        for ref in ("OPS-1", "OPS-2"):
            body = {"system": "jira", "ref": ref}
            ok(await api("POST", f"/cis/{e.alpha_app}/tickets", body=body, headers=ADMIN), 201)
        preview = ok(await api("GET", f"/cis/{e.alpha_app}/delete-preview"))
        counts = {as_dict(x)["code"]: as_dict(x)["count"] for x in preview["effects"]}  # type: ignore[attr-defined]
        assert counts["tickets"] == 2
        assert (await api("DELETE", f"/cis/{e.alpha_app}", headers=ADMIN)).status == 204
        assert len(items(ok(await api("GET", f"/cis/{e.alpha_app}/tickets")))) == 2
        found = items(ok(await api("GET", "/tickets?system=jira&ref=OPS-1")))
        assert [i["deleted"] for i in found] == [True]
        refused = await api("POST", f"/cis/{e.alpha_app}/tickets", body={"system": "jira", "ref": "OPS-3"})
        assert refused.status == 422 and "deleted" in detail(refused)

    run(Settings(database_url=database), scenario)


def test_a_bad_reference_or_label_is_refused(database: str) -> None:
    e = build(database, isolated=False)

    async def scenario(api: Api) -> list[int]:
        tool = {"code": "t", "name": "T", "url_template": "https://t.example/{ref}"}
        ok(await api("POST", "/ticket-systems", body=tool, headers=ADMIN), 201)
        answers = []
        for body in (
            {"system": "t", "ref": ""},
            {"system": "t", "ref": "x" * 101},
            {"system": "t", "ref": "a\u202eb"},
            {"system": "t", "ref": "a\tb"},
            {"system": "t", "ref": "ok", "label": "a\u200bb"},
            {"system": "T", "ref": "ok"},
        ):
            answers.append((await api("POST", f"/cis/{e.alpha_app}/tickets", body=body, headers=ADMIN)).status)
        return answers

    assert run(Settings(database_url=database), scenario) == [422] * 6
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('dba', 'test')")
        with pytest.raises(psycopg.Error) as caught:
            conn.execute(
                b"insert into collab.ci_ticket (ci_id, system_id, ref, created_by, change_set_id) "
                b"select %s, s.id, ' padded', '', 0 from collab.ticket_system s",
                (e.alpha_app,),
            )
    assert caught.value.sqlstate == "CMD01"


def test_the_items_of_a_ticket_are_read_through_its_index(database: str) -> None:
    """docs/data-access.md rule 7: the items of one ticket use the index `ci_ticket_ref`, also as a scoped caller."""
    e = build(database)
    _jira(database)
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('seed', 'many tickets')")
        conn.execute(
            b"insert into collab.ci_ticket (ci_id, system_id, ref, created_by, change_set_id) "
            b"select c, s.id, 'OPS-' || g, '', 0 from generate_series(1, 1500) g, unnest(%s::uuid[]) c, "
            b"collab.ticket_system s",
            ([e.alpha_inst, e.zeta_app],),
        )
        conn.commit()
        conn.execute(b"analyze collab.ci_ticket")
        conn.execute(
            b"select cmdb.begin_change('alma', null, null, null, 'api', 'sub-alma', %s::text[])", (["product-owner"],)
        )
        plan = "\n".join(
            str(r[0])
            for r in conn.execute(
                b"explain select t.id from collab.ci_ticket t join collab.ticket_system s on s.id = t.system_id "
                b"where s.code = 'jira' and t.ref = 'OPS-7'"
            ).fetchall()
        )
        found = conn.execute(b"select collab.ticket_items_json('jira', 'OPS-7')").fetchone()
    assert "ci_ticket_ref" in plan or "ci_ticket_once" in plan, plan
    assert found is not None and [i["ci_id"] for i in found[0]["items"]] == [e.alpha_inst]


def _links(*refs: str) -> str:
    return "/ticket-links?" + "&".join(f"ref={quote(r, safe='')}" for r in refs)


def _urls(body: dict[str, object]) -> list[tuple[object, object]]:
    return [(i["ref"], i["url"]) for i in items(body)]


def test_the_tickets_of_changes_link_to_the_default_tool_when_the_database_says_they_match(
    database: str, key: TestKey
) -> None:
    """`GET /ticket-links`: the database runs the pattern of the default tool, never the browser. The answer is the
    same for every caller: it reads only the tools, nothing about items."""
    e = build(database)
    _jira(database)
    _rita(database, e)
    alma = token(key, "alma", "product-owner")
    rita = token(key, "rita", "rssi")
    refs = ("OPS-12", "OPS-12/../x", "not a ticket", "OPS-12", "A" * 101, "OPS-\x00", " OPS-12")

    async def scenario(api: Api) -> list[dict[str, object]]:
        return [ok(await api("GET", _links(*refs), token=who)) for who in (alma, rita)]

    for answer in run(oidc(database), scenario, FakeIssuer([key])):
        assert _urls(answer) == [
            ("OPS-12", "https://jira.example/browse/OPS-12"),
            ("OPS-12/../x", None),
            ("not a ticket", None),
            ("OPS-12", "https://jira.example/browse/OPS-12"),
            ("A" * 101, None),
            ("OPS-\x00", None),
            (" OPS-12", None),
        ]


def test_the_tickets_of_changes_are_not_links_without_a_default_tool_that_is_on(database: str) -> None:
    build(database, isolated=False)

    async def scenario(api: Api) -> list[list[tuple[object, object]]]:
        answers = [_urls(ok(await api("GET", _links("OPS-1"))))]
        ok(await api("POST", "/ticket-systems", body={**JIRA, "is_default": False}, headers=ADMIN), 201)
        answers.append(_urls(ok(await api("GET", _links("OPS-1")))))
        ok(await api("PATCH", "/ticket-systems/jira", body={"is_default": True, "active": False}, headers=ADMIN))
        answers.append(_urls(ok(await api("GET", _links("OPS-1")))))
        ok(await api("PATCH", "/ticket-systems/jira", body={"active": True}, headers=ADMIN))
        answers.append(_urls(ok(await api("GET", _links("OPS-1")))))
        # Without a pattern, any valid reference is a link, percent-encoded.
        ok(await api("PATCH", "/ticket-systems/jira", body={"ref_pattern": None}, headers=ADMIN))
        answers.append(_urls(ok(await api("GET", _links("a b", "x/y")))))
        return answers

    assert run(Settings(database_url=database), scenario) == [
        [("OPS-1", None)],
        [("OPS-1", None)],
        [("OPS-1", None)],
        [("OPS-1", "https://jira.example/browse/OPS-1")],
        [("a b", "https://jira.example/browse/a%20b"), ("x/y", "https://jira.example/browse/x%2Fy")],
    ]


def test_the_tickets_of_changes_are_asked_one_to_100_at_a_time(database: str) -> None:
    build(database, isolated=False)
    _jira(database)

    async def scenario(api: Api) -> list[int]:
        hundred = await api("GET", _links(*(f"OPS-{i}" for i in range(100))))
        assert len(items(ok(hundred))) == 100
        return [
            (await api("GET", _links(*(f"OPS-{i}" for i in range(101))))).status,
            (await api("GET", "/ticket-links")).status,
        ]

    assert run(Settings(database_url=database), scenario) == [422, 422]


def test_a_pattern_with_unbalanced_parentheses_cannot_escape_the_whole_match(database: str) -> None:
    """`OPS-[0-9]+)|(.*` compiles once wrapped as ^(?:...)$, and would then match any reference: it is refused."""
    build(database, isolated=False)
    pattern = "OPS-[0-9]+)|(.*"

    async def scenario(api: Api) -> list[int]:
        tool = {"code": "t", "name": "T", "url_template": "https://t.example/{ref}", "ref_pattern": pattern}
        added = await api("POST", "/ticket-systems", body=tool, headers=ADMIN)
        good = {"code": "g", "name": "G", "url_template": "https://g.example/{ref}"}
        ok(await api("POST", "/ticket-systems", body=good, headers=ADMIN), 201)
        changed = await api("PATCH", "/ticket-systems/g", body={"ref_pattern": pattern}, headers=ADMIN)
        assert "not a valid regular expression" in detail(changed)
        return [added.status, changed.status]

    assert run(Settings(database_url=database), scenario) == [422, 422]
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('dba', 'test')")
        with pytest.raises(psycopg.Error) as caught:
            conn.execute(
                b"insert into collab.ticket_system (code, name, url_template, ref_pattern, created_by, updated_by, "
                b"change_set_id) values ('x', 'X', 'https://x.example/{ref}', %s, '', '', 0)",
                (pattern,),
            )
    assert caught.value.sqlstate == "CMD01"


def test_a_pattern_is_trimmed_on_add_as_on_change(database: str) -> None:
    build(database, isolated=False)

    async def scenario(api: Api) -> list[object]:
        tool = {"code": "t", "name": "T", "url_template": "https://t.example/{ref}", "ref_pattern": " [0-9]+ "}
        added = ok(await api("POST", "/ticket-systems", body=tool, headers=ADMIN), 201)
        changed = ok(await api("PATCH", "/ticket-systems/t", body={"ref_pattern": " INC[0-9]+ "}, headers=ADMIN))
        blank = {**tool, "code": "b", "ref_pattern": "  "}
        return [
            added["ref_pattern"],
            changed["ref_pattern"],
            (await api("POST", "/ticket-systems", body=blank, headers=ADMIN)).status,
            (await api("PATCH", "/ticket-systems/t", body={"ref_pattern": "  "}, headers=ADMIN)).status,
        ]

    assert run(Settings(database_url=database), scenario) == ["[0-9]+", "INC[0-9]+", 422, 422]

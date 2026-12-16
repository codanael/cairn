"""Phase 7, step 1: notes and web links with read isolation OFF and the write check ON (ADR 0017, ADR 0067).

The other tests of the module use the estate of tests/test_tenancy_rls.py with both checks on. Here every unit reads
every item, but only writes where its grants allow:

- a reader with a read grant on unit A adds a note on an item of A (201), not on an item of unit B nor of the shared
  organization (403), and `may_add` says so;
- a reader with no grant adds no note (403, `may_add` false);
- a writer of unit B adds no note and no link on an item of A (403), and adds both on an item of B (201);
- with sign-in off, any actor removes the note of another actor (no subject to compare);
- a PATCH of a link that changes nothing is refused (422), and the link stays as it was;
- a label with a control or an invisible format character is refused, by the API and by the database.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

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

ADMIN = {"X-Actor": "olga", "X-Change-Reason": "collab write check test"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("collab-write-check-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "collab_wc")


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def build_write_checked(url: str) -> Estate:
    """The estate with read isolation off and the write check on; Rita (rssi) holds a read grant on Alpha Retail."""
    e = build(url, isolated=False)

    async def scenario(api: Api) -> None:
        ok(await api("PUT", "/write-scope", body={"checked": True}, headers=ADMIN))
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
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select current_setting('cairn.read_isolated', true)").fetchone()
    assert row is None or row[0] in (None, "", "off")
    return e


def test_a_reader_adds_notes_only_where_a_grant_covers_the_item(database: str, key: TestKey) -> None:
    e = build_write_checked(database)
    rita = token(key, "rita", "rssi")
    nora = token(key, "nora", "rssi")  # no person, no grant

    async def scenario(api: Api) -> None:
        # Read isolation is off: Rita reads the items of every unit.
        for ci in (e.alpha_app, e.zeta_app, e.it_esx):
            assert (await api("GET", f"/cis/{ci}", token=rita)).status == 200, ci
        assert ok(await api("GET", f"/cis/{e.alpha_app}/notes", token=rita))["may_add"] is True
        ok(await api("POST", f"/cis/{e.alpha_app}/notes", token=rita, body={"body": "seen on A"}), 201)
        for ci in (e.zeta_app, e.it_esx):
            assert ok(await api("GET", f"/cis/{ci}/notes", token=rita))["may_add"] is False, ci
            refused = await api("POST", f"/cis/{ci}/notes", token=rita, body={"body": "not here"})
            assert refused.status == 403, (ci, refused.body)
            assert "grant" in str(as_dict(refused.body)["detail"])
        # A reader with no grant at all adds no note anywhere.
        for ci in (e.alpha_app, e.zeta_app, e.it_esx):
            assert ok(await api("GET", f"/cis/{ci}/notes", token=nora))["may_add"] is False, ci
            refused = await api("POST", f"/cis/{ci}/notes", token=nora, body={"body": "nobody"})
            assert refused.status == 403, (ci, refused.body)
        # Only Rita's note is there.
        page = ok(await api("GET", f"/cis/{e.alpha_app}/notes", token=rita))
        assert page["total"] == 1
        for ci in (e.zeta_app, e.it_esx):
            assert ok(await api("GET", f"/cis/{ci}/notes", token=rita))["total"] == 0

    run(oidc(database), scenario, FakeIssuer([key]))


def test_a_writer_of_unit_b_writes_notes_and_links_only_on_unit_b(database: str, key: TestKey) -> None:
    e = build_write_checked(database)
    zelda = token(key, "zelda", "product-owner")
    olga = token(key, "olga", "admin")

    async def scenario(api: Api) -> None:
        assert ok(await api("GET", f"/cis/{e.alpha_app}/notes", token=zelda))["may_add"] is False
        refused = await api("POST", f"/cis/{e.alpha_app}/notes", token=zelda, body={"body": "from b"})
        assert refused.status == 403, refused.body
        link = {"label": "Runbook", "url": "https://wiki.example/runbook"}
        refused = await api("POST", f"/cis/{e.alpha_app}/links", token=zelda, body=link)
        assert refused.status == 403, refused.body
        # A link of unit A, added by an administrator: unit B may not change or remove it.
        theirs = ok(await api("POST", f"/cis/{e.alpha_app}/links", token=olga, body=link), 201)
        patched = await api("PATCH", f"/links/{theirs['id']}", token=zelda, body={"label": "x"})
        assert patched.status == 403, patched.body
        assert (await api("DELETE", f"/links/{theirs['id']}", token=zelda)).status == 403

        assert ok(await api("GET", f"/cis/{e.zeta_app}/notes", token=zelda))["may_add"] is True
        ok(await api("POST", f"/cis/{e.zeta_app}/notes", token=zelda, body={"body": "on b"}), 201)
        ok(await api("POST", f"/cis/{e.zeta_app}/links", token=zelda, body=link), 201)
        assert ok(await api("GET", f"/cis/{e.alpha_app}/notes", token=zelda))["total"] == 0
        links = ok(await api("GET", f"/cis/{e.alpha_app}/links", token=zelda))["items"]
        assert [as_dict(x)["label"] for x in links] == ["Runbook"]  # type: ignore[attr-defined]

    run(oidc(database), scenario, FakeIssuer([key]))


def test_with_sign_in_off_any_actor_removes_the_note_of_another(database: str) -> None:
    """Sign-in off: no subject, so no author to compare. Every caller manages every note, as an administrator does
    (collab.may_manage). Pinned, so a change of this rule is seen."""
    e = build(database, isolated=False)

    async def scenario(api: Api) -> None:
        bob = {"X-Actor": "bob"}
        eve = {"X-Actor": "eve"}
        note = ok(await api("POST", f"/cis/{e.alpha_app}/notes", body={"body": "bob writes"}, headers=bob), 201)
        assert note["author"] == "bob" and note["mine"] is False and note["may_remove"] is True
        seen = ok(await api("GET", f"/cis/{e.alpha_app}/notes", headers=eve))
        assert as_dict(seen["items"][0])["may_remove"] is True  # type: ignore[index]
        gone = ok(await api("DELETE", f"/notes/{note['id']}", headers=eve))
        assert gone["removed"] is True and gone["removed_by"] == "eve" and gone["body"] is None
        assert gone["author"] == "bob"

    run(Settings(database_url=database), scenario)


@pytest.mark.parametrize("body", [{}, {"row_version": 1}])
def test_a_link_patch_that_changes_nothing_is_refused(database: str, body: dict[str, object]) -> None:
    e = build(database, isolated=False)

    async def scenario(api: Api) -> None:
        link = {"label": "Runbook", "url": "https://wiki.example/runbook"}
        added = ok(await api("POST", f"/cis/{e.alpha_app}/links", body=link, headers=ADMIN), 201)
        refused = await api("PATCH", f"/links/{added['id']}", body=body, headers=ADMIN)
        assert refused.status == 422, refused.body
        assert "give the label or the address to change" in str(refused.body)
        after = ok(await api("GET", f"/cis/{e.alpha_app}/links"))["items"]
        assert as_dict(after[0])["row_version"] == 1  # type: ignore[index]

    run(Settings(database_url=database), scenario)
    with psycopg.connect(database) as conn:
        row = conn.execute(b"select count(*) from collab.history where kind = 'link'").fetchone()
    assert row == (1,)


@pytest.mark.parametrize(
    "label",
    ["Run\u202ebook", "Run\u200bbook", "Run\u2066book", "Run\u2028book", "Run\ufeffbook", "Run\u0085book", "a\tb"],
)
def test_a_label_with_a_control_or_an_invisible_format_character_is_refused(database: str, label: str) -> None:
    e = build(database, isolated=False)

    async def scenario(api: Api) -> list[int]:
        added = await api(
            "POST", f"/cis/{e.alpha_app}/links", body={"label": label, "url": "https://h/"}, headers=ADMIN
        )
        good = ok(
            await api("POST", f"/cis/{e.alpha_app}/links", body={"label": "ok", "url": "https://h/"}, headers=ADMIN),
            201,
        )
        changed = await api("PATCH", f"/links/{good['id']}", body={"label": label}, headers=ADMIN)
        return [added.status, changed.status]

    assert run(Settings(database_url=database), scenario) == [422, 422]
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('dba', 'test')")
        with pytest.raises(psycopg.Error) as caught:
            conn.execute(
                b"insert into collab.link (ci_id, label, url, created_by, updated_by, change_set_id) "
                b"values (%s, %s, 'https://h/', '', '', 0)",
                (e.alpha_app, label),
            )
    assert caught.value.sqlstate == "CMD01"


def test_a_label_with_spaces_also_no_break_ones_is_fine(database: str) -> None:
    e = build(database, isolated=False)

    async def scenario(api: Api) -> None:
        body = {"label": "Prix\u202f: 10\u00a0EUR", "url": "https://h/"}
        added = ok(await api("POST", f"/cis/{e.alpha_app}/links", body=body, headers=ADMIN), 201)
        assert added["label"] == "Prix\u202f: 10\u00a0EUR"

    run(Settings(database_url=database), scenario)

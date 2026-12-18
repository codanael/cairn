"""Phase 7, step 9: mentions in notes (roadmap 7.3, part 3; migration 0087; ADR 0075).

- `@jdoe` in a note gives one line of kind `mention` to that person, with the note it is about (`note_id`), and no
  trigger is needed. Mentioning the same person twice gives one line; the author is not told about their own name.
- A person who may not read the item gets nothing. An unknown name stays text.
- A caller cannot find out, by mentions, that a person they cannot see exists: the answer for a hidden name is the
  answer for an unknown one, in both read isolation modes (with it off, the person is seen, so they are mentioned).
- A reader (read-only role) may mention. The email follows `email_mentions`. `GET /events` does not show the ids.
- The rule of the names (emails are not mentions, the dot of a sentence ends a name), at most 50 names in a note, and
  the people search for the picker (`with_username`).

The estate is the one of tests/test_tenancy_rls.py.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn.config import Settings
from cairn.notify import texts
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_tenancy_rls import Estate, _new_database, build, token

ADMIN = {"X-Actor": "olga", "X-Change-Reason": "mentions test"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("collab-mentions-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "mentions")


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def sql(url: str, query: bytes, *params: object) -> list[tuple[object, ...]]:
    with psycopg.connect(url) as conn:
        return conn.execute(query, params).fetchall()


def write(url: str, query: bytes, *params: object) -> None:
    with psycopg.connect(url) as conn:
        conn.execute(query, params)


def collect(url: str, email: bool = False) -> dict[str, object]:
    return as_dict(sql(url, b"select notify.collect(100000, %s)", email)[0][0])


def open_api(url: str, method: str, path: str, body: object = None) -> Answer:
    async def scenario(api: Api) -> Answer:
        return await api(method, path, body=body, headers=ADMIN)

    return run(Settings(database_url=url), scenario)


def person(url: str, name: str, org: str, username: str, *, grant: str | None = "read") -> str:
    """A person with a sign-in (`sub-<username>`), a user name, an email, and a grant on `org`."""
    body = {"name": name, "organization_id": org, "keycloak_subject": f"sub-{username}", "username": username,
            "email": f"{username}@example.test"}  # fmt: skip
    found = str(ok(open_api(url, "POST", "/people", body), 201)["id"])
    if grant:
        ok(open_api(url, "POST", "/grants", {"organization_id": org, "level": grant, "party_id": found}), 201)
    return found


def setup(url: str, *, isolated: bool) -> tuple[Estate, str]:
    """The estate, with John Doe (`jdoe`, a read grant on Alpha Retail) and Zelda named `zelda`; its changes read."""
    e = build(url, isolated=isolated)
    jdoe = person(url, "John Doe", e.retail, "jdoe")
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('setup')")
        conn.execute(b"update party.party set username = 'zelda' where id = %s", (e.zelda,))
    collect(url)
    return e, jdoe


def add_note(url: str, key: TestKey, user: str, role: str, ci: str, text: str) -> Answer:
    who = token(key, user, role)

    async def scenario(api: Api) -> Answer:
        return await api("POST", f"/cis/{ci}/notes", token=who, body={"body": text})

    return run(oidc(url), scenario, FakeIssuer([key]))


def lines(url: str, who: str) -> list[dict[str, object]]:
    rows = sql(
        url,
        b"select jsonb_build_object('kind', n.kind, 'ci_id', n.ci_id, 'org_id', n.org_id, 'params', n.params) "
        b"from notify.notification n where n.person_id = %s order by n.id",
        who,
    )
    return [as_dict(r[0]) for r in rows]


def mine(url: str, key: TestKey, user: str) -> dict[str, object]:
    who = token(key, user, "rssi")

    async def scenario(api: Api) -> dict[str, object]:
        return ok(await api("GET", "/notifications", token=who))

    return run(oidc(url), scenario, FakeIssuer([key]))


def mentions_of(note: dict[str, object]) -> list[str]:
    found = note["mentions"]
    assert isinstance(found, list)
    return [str(as_dict(m)["username"]) for m in found]


# --- A mention tells the person -------------------------------------------------------------------------------------


def test_a_mention_gives_one_line_with_the_note_and_needs_no_trigger(database: str, key: TestKey) -> None:
    e, jdoe = setup(database, isolated=True)
    assert sql(database, b"select count(*) from notify.trigger where enabled") == [(0,)]
    note = ok(add_note(database, key, "alma", "product-owner", e.alpha_app,
                       "Disk full. @jdoe please look, and again @JDoe. Mail jane@jdoe.example."), 201)  # fmt: skip
    assert mentions_of(note) == ["jdoe"]
    assert as_dict(note["mentions"][0]) == {"person_id": jdoe, "username": "jdoe", "name": "John Doe"}  # type: ignore[index]
    done = collect(database)
    assert done["mentions"] == 1 and done["events"] == 1 and done["notifications"] == 0, done
    found = lines(database, jdoe)
    assert len(found) == 1, found
    line = found[0]
    assert line["kind"] == "mention" and line["ci_id"] == e.alpha_app and line["org_id"] == e.retail
    params = as_dict(line["params"])
    assert params["note_id"] == note["id"] and params["actor"] == "alma"
    assert as_dict(params["item"]) == {"name": "alpha-app", "class": "application"}
    # Read again by a later pass: still one line.
    write(
        database, b"update cmdb.change_set set events_pending = true where id = (select max(id) from cmdb.change_set)"
    )
    assert collect(database).get("mentions", 0) == 0
    assert len(lines(database, jdoe)) == 1

    page = mine(database, key, "jdoe")
    item = as_dict(page["items"][0])  # type: ignore[index]
    assert item["kind"] == "mention" and item["ci_id"] == e.alpha_app and page["unread"] == 1
    assert as_dict(item["params"])["note_id"] == note["id"]


def test_a_trigger_on_notes_and_a_mention_share_one_event(database: str, key: TestKey) -> None:
    e, jdoe = setup(database, isolated=True)
    body = {"code": "notes", "name": "Notes", "event_types": ["note.added"], "action": "notify",
            "recipients": {"people": [jdoe]}}  # fmt: skip
    ok(open_api(database, "POST", "/triggers", body), 201)
    ok(add_note(database, key, "alma", "product-owner", e.alpha_app, "@jdoe see this"), 201)
    done = collect(database)
    assert done["events"] == 1 and done["notifications"] == 1 and done["mentions"] == 1, done
    assert sorted(str(x["kind"]) for x in lines(database, jdoe)) == ["mention", "trigger"]


def test_nobody_who_may_not_read_the_item_and_not_the_author_is_told(database: str, key: TestKey) -> None:
    e, _ = setup(database, isolated=True)
    # Nora is of Alpha Retail (so Alma sees her) but has no grant: with read isolation on she may not read the item.
    nora = person(database, "Nora Nogrant", e.retail, "nora", grant=None)
    alma_name = "alma"
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('setup')")
        conn.execute(b"update party.party set username = %s where id = %s", (alma_name, e.alma))
    note = ok(add_note(database, key, "alma", "product-owner", e.alpha_app, "@nora and me, @alma"), 201)
    assert mentions_of(note) == ["alma", "nora"]  # both are seen: the note shows them
    assert collect(database)["mentions"] == 0
    assert lines(database, nora) == [] and lines(database, e.alma) == []


def test_a_note_removed_before_the_pass_tells_nobody(database: str, key: TestKey) -> None:
    e, jdoe = setup(database, isolated=True)
    note = ok(add_note(database, key, "alma", "product-owner", e.alpha_app, "@jdoe oops, a password"), 201)
    who = token(key, "alma", "product-owner")

    async def remove(api: Api) -> dict[str, object]:
        return ok(await api("DELETE", f"/notes/{note['id']}", token=who))

    removed = run(oidc(database), remove, FakeIssuer([key]))
    assert removed["mentions"] == [] and removed["body"] is None
    collect(database)
    assert lines(database, jdoe) == []


def test_a_reader_can_mention(database: str, key: TestKey) -> None:
    e, jdoe = setup(database, isolated=True)
    person(database, "Rita Reader", e.retail, "rita")
    note = ok(add_note(database, key, "rita", "rssi", e.alpha_app, "Seen in the scan, @jdoe"), 201)
    assert mentions_of(note) == ["jdoe"]
    assert collect(database)["mentions"] == 1
    assert [x["kind"] for x in lines(database, jdoe)] == ["mention"]


# --- No leak of hidden people ---------------------------------------------------------------------------------------


def _same_shape(note: dict[str, object]) -> dict[str, object]:
    return {k: v for k, v in note.items() if k not in ("id", "created_at", "body")}


@pytest.mark.parametrize("isolated", [True, False])
def test_a_hidden_person_looks_like_an_unknown_name(database: str, key: TestKey, isolated: bool) -> None:
    e, _ = setup(database, isolated=isolated)
    who = token(key, "alma", "product-owner")

    async def scenario(api: Api) -> tuple[Answer, Answer, dict[str, object]]:
        unknown = await api("POST", f"/cis/{e.alpha_app}/notes", token=who, body={"body": "Ask @ghost"})
        hidden = await api("POST", f"/cis/{e.alpha_app}/notes", token=who, body={"body": "Ask @zelda"})
        page = ok(await api("GET", f"/cis/{e.alpha_app}/notes", token=who))
        return unknown, hidden, page

    unknown, hidden, page = run(oidc(database), scenario, FakeIssuer([key]))
    assert unknown.status == 201
    assert hidden.status == unknown.status
    shown = [as_dict(x) for x in page["items"]]  # type: ignore[union-attr]
    if isolated:
        # Zelda is of Zeta Health, which Alma may not read: her name stays text, as an unknown one.
        assert _same_shape(as_dict(hidden.body)) == _same_shape(as_dict(unknown.body))
        assert _same_shape(shown[0]) == _same_shape(shown[1])
        assert "zelda" not in str(hidden.body).replace("Ask @zelda", "").lower()
        assert sql(database, b"select count(*) from collab.note_mention") == [(0,)]
    else:
        # With read isolation off everyone sees everyone: Zelda is mentioned and told.
        assert mentions_of(as_dict(hidden.body)) == ["zelda"] and mentions_of(as_dict(unknown.body)) == []
        assert collect(database)["mentions"] == 1
        assert [x["kind"] for x in lines(database, e.zelda)] == ["mention"]


def test_a_reader_of_a_note_sees_only_the_mentions_they_may_see(database: str, key: TestKey) -> None:
    e, jdoe = setup(database, isolated=True)
    # Olga (overseer of both units) mentions Zelda and John on an item of Alpha Retail.
    olga = token(key, "olga", "admin")
    alma = token(key, "alma", "product-owner")

    async def scenario(api: Api) -> tuple[dict[str, object], dict[str, object]]:
        note = ok(await api("POST", f"/cis/{e.alpha_app}/notes", token=olga, body={"body": "@zelda @jdoe"}), 201)
        page = ok(await api("GET", f"/cis/{e.alpha_app}/notes", token=alma))
        return note, page

    note, page = run(oidc(database), scenario, FakeIssuer([key]))
    assert mentions_of(note) == ["jdoe", "zelda"]
    assert mentions_of(as_dict(page["items"][0])) == ["jdoe"]  # type: ignore[index]
    assert jdoe


def test_events_do_not_show_the_mentioned_people(database: str, key: TestKey) -> None:
    e, jdoe = setup(database, isolated=False)
    ok(add_note(database, key, "alma", "product-owner", e.alpha_app, "@jdoe"), 201)
    collect(database)
    assert sql(database, b"select data -> 'mentions' from notify.event where type = 'note.added'") == [([jdoe],)]
    events = ok(open_api(database, "GET", "/events?type=note.added"))
    data = as_dict(as_dict(events["items"][0])["data"])  # type: ignore[index]
    assert "mentions" not in data and "note_id" in data


# --- Email ----------------------------------------------------------------------------------------------------------


def test_the_mail_follows_email_mentions(database: str, key: TestKey) -> None:
    e, jdoe = setup(database, isolated=True)
    ok(add_note(database, key, "alma", "product-owner", e.alpha_app, "@jdoe one"), 201)
    assert collect(database, email=True)["emails"] == 1
    assert sql(database, b"select count(*) from notify.delivery where channel = 'email' and person_id = %s", jdoe) == [
        (1,)
    ]
    write(database, b"insert into notify.person_setting (person_id, email_mentions) values (%s, false)", jdoe)
    ok(add_note(database, key, "alma", "product-owner", e.alpha_app, "@jdoe two"), 201)
    done = collect(database, email=True)
    assert done["mentions"] == 1 and done["emails"] == 0, done
    assert len(lines(database, jdoe)) == 2


# --- Names and the picker -------------------------------------------------------------------------------------------


def test_the_names_of_a_text(database: str) -> None:
    found = sql(
        database,
        b"select collab.mention_names(%s)",
        "@Ann, (@bob) a@carl.example x@ @dan. @e.f_g- **@hal** `@ivy` @-no @_no mid@no /@no",
    )[0][0]
    assert found == ["ann", "bob", "dan", "e.f_g", "hal", "ivy"]


def test_a_note_holds_at_most_50_names(database: str, key: TestKey) -> None:
    e, _ = setup(database, isolated=True)
    many = " ".join(f"@ghost{i}" for i in range(51))
    reply = add_note(database, key, "alma", "product-owner", e.alpha_app, many)
    assert reply.status == 422 and "50" in str(reply.body), reply.body
    fifty = " ".join(f"@ghost{i}" for i in range(50)) + " @ghost1"
    ok(add_note(database, key, "alma", "product-owner", e.alpha_app, fifty), 201)


def test_the_people_search_of_the_picker(database: str, key: TestKey) -> None:
    e, jdoe = setup(database, isolated=True)
    who = token(key, "alma", "product-owner")

    async def scenario(api: Api) -> tuple[dict[str, object], dict[str, object], dict[str, object]]:
        by_name = ok(await api("GET", "/people?q=john&with_username=true", token=who))
        by_user = ok(await api("GET", "/people?q=jd&with_username=true", token=who))
        hidden = ok(await api("GET", "/people?q=zel&with_username=true", token=who))
        return by_name, by_user, hidden

    by_name, by_user, hidden = run(oidc(database), scenario, FakeIssuer([key]))
    for page in (by_name, by_user):
        people = [as_dict(x) for x in page["items"]]  # type: ignore[union-attr]
        assert [(p["id"], p["username"]) for p in people] == [(jdoe, "jdoe")]
    assert hidden["items"] == []
    # Without the flag, the user name does not match (the search of a name is unchanged).
    assert ok(open_api(database, "GET", "/people?q=jd"))["items"] == []


def test_the_mail_of_a_mention_names_the_author_and_links_to_the_note() -> None:
    ci = "0190a0a0-0000-7000-8000-000000000001"
    note = "0190a0a0-0000-7000-8000-000000000002"
    params: dict[str, object] = {"note_id": note, "actor": "ana", "item": {"name": "alpha-app", "class": "application"}}
    line = texts.Line.model_validate({"id": 1, "kind": "mention", "created_at": datetime.now(UTC),
                                      "organization": "Alpha Retail", "ci_id": ci, "item_count": 1,
                                      "change_set_id": 1, "params": params})  # fmt: skip
    assert texts.line_text(line, "en") == "ana mentioned you in a note on alpha-app"
    assert texts.line_text(line, "fr") == "ana vous a mentionné dans une note sur alpha-app"
    mail = texts.lines_mail([line], 0, "en", "https://cairn.example")
    assert mail.subject == "Cairn: ana mentioned you in a note on alpha-app"
    assert f"https://cairn.example/ui/cis/{ci}?tab=activity#note-{note}" in mail.body
    odd = line.model_copy(update={"params": {"note_id": "x#y", "actor": "ana"}})
    assert texts.line_path(odd) == f"cis/{ci}"

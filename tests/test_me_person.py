"""UX plan step U4: "me" as a person (migration 0072).

- `GET /me/person` gives `person_id`: the active person whose Keycloak subject is the caller's. Null for a signed-in
  user with no person, a machine client, and with sign-in off (the last two read no database). Like every data
  route it needs a role: a user with no role gets 403 (Home is not open to them).
- The value `me` in a contact test of the filter engine: the caller's person and their teams. With read isolation on
  it never finds an item of another unit; an administrator (who keeps the owner role) finds their own items too; a
  caller with no person, and sign-in off, get an empty answer, not an error. `members` with `me`, and any other word,
  are refused (422).
- The search of the block "My items" of Home (owner, business owner, technical owner or support team is `me`) gives
  each person their own items. It is no saved search: Home runs it through the search API.
- `GET /me` stays as it was: no database read, no `person_id`, so the sign-in never waits on the database.

The estate of tests/test_tenancy_rls.py: Alma (unit A, Alpha Retail, in Alpha Team), Zelda (unit B, Zeta Health, in
Alpha Team and Zeta Team), Olga (an overseer of both).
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

from cairn.config import Settings
from test_auth import DEAD_URL, Answer, Api, FakeIssuer, TestKey, as_dict, claims, mint, oidc, run
from test_tenancy_rls import ACTOR, Estate, _new_database, assert_no_leak, build, token

MINE_OWNER = {"contact": "owner", "party": "me"}
MINE_ANY = {"or": [MINE_OWNER, {"contact": "support_team", "party": "me"}]}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("me-person-key-1")


@dataclass(frozen=True)
class Setup:
    url: str
    e: Estate


@pytest.fixture(scope="module")
def estate(postgres: Postgres) -> Iterator[Setup]:
    """The estate with contacts: Alma owns alpha-app, Alpha Team supports alpha-app2, Zelda owns zeta-app, Zeta Team
    supports zeta-inst, Olga owns it-esx."""
    url = _new_database(postgres, "me")
    e = build(url)

    async def scenario(api: Api) -> None:
        for ci, party, role in (
            (e.alpha_app, e.alma, "owner"),
            (e.alpha_app2, e.alpha_team, "support_team"),
            (e.zeta_app, e.zelda, "owner"),
            (e.zeta_inst, e.zeta_team, "support_team"),
            (e.it_esx, e.olga, "owner"),
        ):
            body = {"party_id": party, "role": role}
            reply = await api("POST", f"/cis/{ci}/contacts", body=body, headers=ACTOR)
            assert reply.status == 201, reply.body

    run(Settings(database_url=url), scenario)
    yield Setup(url, e)


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


async def found(api: Api, where: dict[str, object], who: str | None) -> set[str]:
    query = {"v": 1, "where": where, "columns": ["name"]}
    page = ok(await api("POST", "/search/cis", body={"query": query, "limit": 200}, token=who))
    items = page["items"]
    assert isinstance(items, list)
    names = {str(as_dict(as_dict(i)["cells"])["name"]) for i in items}
    assert page["total"] == len(names), page
    return names


def _person_id(reply: Answer) -> object:
    return ok(reply)["person_id"]


# --- GET /me/person ---------------------------------------------------------------------------------------------------


def test_me_person_gives_the_person_of_the_signed_in_user(estate: Setup, key: TestKey) -> None:
    e, url = estate.e, estate.url

    async def scenario(api: Api) -> None:
        assert _person_id(await api("GET", "/me/person", token=token(key, "alma", "product-owner"))) == e.alma
        assert _person_id(await api("GET", "/me/person", token=token(key, "zelda", "rssi"))) == e.zelda
        # An administrator keeps the owner role: the same rule.
        assert _person_id(await api("GET", "/me/person", token=token(key, "olga", "admin"))) == e.olga
        # A signed-in user that no person of Cairn has: a clear, empty answer.
        nobody = ok(await api("GET", "/me/person", token=token(key, "newcomer", "it-manager")))
        assert nobody == {"person_id": None}
        # No role: refused, like every data route; a machine client is no person.
        no_role = mint(key, claims(realm_access={"roles": []}, sub="sub-alma", preferred_username="alma"))
        assert (await api("GET", "/me/person", token=no_role)).status == 403
        machine = mint(
            key,
            claims(sub="sub-alma", azp="robot", client_id="robot", preferred_username="service-account-robot",
                   realm_access={"roles": ["importer"]}),
        )  # fmt: skip
        assert _person_id(await api("GET", "/me/person", token=machine)) is None
        assert_no_leak(e, "person of alma", await api("GET", "/me/person", token=token(key, "alma", "product-owner")))

    run(oidc(url), scenario, FakeIssuer([key]))

    async def open_mode(api: Api) -> None:
        assert ok(await api("GET", "/me/person")) == {"person_id": None}

    run(Settings(database_url=url), open_mode)


def test_an_inactive_person_is_no_longer_me(estate: Setup, key: TestKey, postgres: Postgres) -> None:
    url = _new_database(postgres, "me_inactive")
    with psycopg.connect(url) as conn:
        conn.execute(b"select cmdb.begin_change('setup')")
        conn.execute(
            b"insert into party.party (kind, name, keycloak_subject, active) values ('person', 'Ina Inactive', "
            b"'sub-ina', false)"
        )

    async def scenario(api: Api) -> None:
        assert _person_id(await api("GET", "/me/person", token=token(key, "ina", "it-manager"))) is None

    run(oidc(url), scenario, FakeIssuer([key]))


# --- `me` in a contact test -------------------------------------------------------------------------------------------


def test_me_finds_the_items_of_the_person_and_their_teams_within_their_scope(estate: Setup, key: TestKey) -> None:
    e = estate.e
    alma = token(key, "alma", "product-owner")
    zelda = token(key, "zelda", "rssi")

    async def scenario(api: Api) -> None:
        assert await found(api, MINE_OWNER, alma) == {"alpha-app"}
        # Through Alpha Team, Alma supports alpha-app2.
        assert await found(api, MINE_ANY, alma) == {"alpha-app", "alpha-app2"}
        reply = await api("POST", "/search/cis", body={"query": {"v": 1, "where": MINE_ANY}}, token=alma)
        assert_no_leak(e, "my items of alma", reply)
        # Zelda is in Alpha Team too, but reads only unit B: alpha-app2 never shows, nor is it counted.
        assert await found(api, MINE_OWNER, zelda) == {"zeta-app"}
        assert await found(api, MINE_ANY, zelda) == {"zeta-app", "zeta-inst"}
        # `not me`: the items where the caller has no such role, still within the scope.
        others = await found(api, {"not": MINE_OWNER}, alma)
        assert "alpha-app" not in others and "alpha-app2" in others and not any("zeta" in n for n in others)

    run(oidc(estate.url), scenario, FakeIssuer([key]))


def test_an_administrator_finds_their_own_items_with_me(estate: Setup, key: TestKey) -> None:
    async def scenario(api: Api) -> None:
        assert await found(api, MINE_OWNER, token(key, "olga", "admin")) == {"it-esx"}

    run(oidc(estate.url), scenario, FakeIssuer([key]))


def test_a_caller_with_no_person_finds_nothing_and_no_error(estate: Setup, key: TestKey) -> None:
    async def signed_in(api: Api) -> None:
        assert await found(api, MINE_ANY, token(key, "newcomer", "it-manager")) == set()
        assert await found(api, MINE_ANY, token(key, "newadmin", "admin")) == set()

    run(oidc(estate.url), signed_in, FakeIssuer([key]))

    async def open_mode(api: Api) -> None:
        assert await found(api, MINE_ANY, None) == set()
        # The same filter without `me` still works for everyone.
        assert "alpha-app" in await found(api, {"contact": "owner"}, None)

    run(Settings(database_url=estate.url), open_mode)


def test_me_with_members_or_another_word_is_refused(estate: Setup, key: TestKey) -> None:
    alma = token(key, "alma", "product-owner")

    async def scenario(api: Api) -> None:
        for where, words in (
            ({"contact": "owner", "party": "me", "members": True}, "members is not used with me"),
            ({"contact": "owner", "party": "you"}, ""),
            ({"contact": "owner", "party": "ME"}, ""),
        ):
            reply = await api("POST", "/search/cis", body={"query": {"v": 1, "where": where}}, token=alma)
            assert reply.status == 422, (where, reply.body)
            assert words in str(reply.body), reply.body

    run(oidc(estate.url), scenario, FakeIssuer([key]))
    # The database refuses them too, for a stored query that does not pass the API model.
    with psycopg.connect(estate.url) as conn:
        for party in ("you", "ME"):
            with pytest.raises(psycopg.Error) as caught, conn.transaction():
                conn.execute(
                    b"select cmdb.search_json(jsonb_build_object('where', "
                    b"jsonb_build_object('contact', 'owner', 'party', %s::text)))",
                    (party,),
                )
            assert caught.value.sqlstate == "CMD01"
        with pytest.raises(psycopg.Error) as caught, conn.transaction():
            conn.execute(
                b"""select cmdb.search_json('{"where": {"contact": "owner", "party": "me", "members": true}}')"""
            )
        assert caught.value.sqlstate == "CMD01" and "members is not used with me" in str(caught.value)


# --- The search of the block "My items" of Home -----------------------------------------------------------------------

# The query of the block "My items" (ui/src/app/home-blocks.ts, MY_ITEMS_QUERY): no saved search, Home runs it.
MY_ITEMS = {
    "v": 1,
    "where": {"or": [{"contact": role, "party": "me"} for role in
                     ("owner", "business_owner", "technical_owner", "support_team")]},
    "sort": [{"field": "name", "dir": "asc"}],
}  # fmt: skip


def test_the_search_of_my_items_gives_each_person_their_own_items(estate: Setup, key: TestKey) -> None:
    e = estate.e
    alma = token(key, "alma", "product-owner")
    zelda = token(key, "zelda", "rssi")

    async def scenario(api: Api) -> None:
        # Alma is the business owner of alpha-inst; Zeta Team (Zelda's) the technical owner of zeta-app.
        for ci, party, role in ((e.alpha_inst, e.alma, "business_owner"), (e.zeta_app, e.zeta_team, "technical_owner")):
            body = {"party_id": party, "role": role}
            reply = await api("POST", f"/cis/{ci}/contacts", body=body, token=token(key, "olga", "admin"))
            assert reply.status == 201, reply.body
        where = MY_ITEMS["where"]
        assert isinstance(where, dict)
        assert await found(api, where, alma) == {"alpha-app", "alpha-app2", "alpha-inst"}
        assert await found(api, where, zelda) == {"zeta-app", "zeta-inst"}
        assert await found(api, where, token(key, "nobody", "rssi")) == set()
        reply = await api("POST", "/search/cis", body={"query": MY_ITEMS, "limit": 10}, token=alma)
        assert_no_leak(e, "my items of alma", reply)
        page = ok(reply)
        assert page["total"] == 3 and page["limit"] == 10
        items = page["items"]
        assert isinstance(items, list)
        # Sorted by name, as the block lists them.
        assert [as_dict(as_dict(i)["cells"])["name"] for i in items] == ["alpha-app", "alpha-app2", "alpha-inst"]

    run(oidc(estate.url), scenario, FakeIssuer([key]))


# --- GET /me reads no database ----------------------------------------------------------------------------------------


def test_me_reads_no_database_and_gives_no_person(key: TestKey) -> None:
    """The web UI reads `/me` to finish the sign-in: with the database down, `/me` answers 200 at once, with the
    token's facts only. `/me/person` needs no database for a caller who cannot be a person; for a person it needs it
    (503 when it is down: Home shows the error in the block "My items" alone)."""
    machine = mint(
        key,
        claims(sub="sub-robot", azp="robot", client_id="robot", preferred_username="service-account-robot",
               realm_access={"roles": ["importer"]}),
    )  # fmt: skip

    async def scenario(api: Api) -> None:
        started = time.monotonic()
        me = ok(await api("GET", "/me", token=token(key, "alma", "product-owner")))
        waited = time.monotonic() - started
        assert "person_id" not in me and me["roles"] == ["product-owner"] and me["preferred_username"] == "alma"
        assert waited < 1, waited
        assert ok(await api("GET", "/me/person", token=machine)) == {"person_id": None}
        reply = await api("GET", "/me/person", token=token(key, "alma", "product-owner"))
        assert reply.status == 503, reply.body

    run(oidc(DEAD_URL), scenario, FakeIssuer([key]))

    async def open_mode(api: Api) -> None:
        assert ok(await api("GET", "/me/person")) == {"person_id": None}

    run(Settings(database_url=DEAD_URL), open_mode)

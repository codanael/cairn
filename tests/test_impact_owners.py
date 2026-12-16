"""The owners and the criticality of each item in the impact and the dependencies of an item (UX plan U13).

`GET /cis/{id}/impact` and `GET /cis/{id}/dependencies` give, for each item listed, its criticality and its owners
(the people and teams with the role `owner`), so the item page can show them and export the owners for the mail
before a maintenance. Read isolation (ADR 0017) still holds: an item of another organization is only counted, with
no name and no owner, and an owner the caller may not read is left out.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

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
from test_tenancy_rls import Estate, assert_no_leak, build

ACTOR = {"X-Actor": "dora", "X-Change-Reason": "impact owners test"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("impact-owners-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"impown_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def token(key: TestKey, user: str, *roles: str) -> str:
    return mint(key, claims(realm_access={"roles": list(roles)}, preferred_username=user, sub=f"sub-{user}"))


def ok(reply: Answer) -> dict[str, object]:
    assert reply.status == 200, reply.body
    return as_dict(reply.body)


def listed(body: dict[str, object], key: str) -> dict[str, dict[str, object]]:
    value = body[key]
    assert isinstance(value, list), body
    return {str(as_dict(x)["name"]): as_dict(x) for x in value}


def owner_names(row: dict[str, object]) -> list[str]:
    owners = row["owners"]
    assert isinstance(owners, list), row
    return [str(as_dict(o)["name"]) for o in owners]


def _estate(url: str) -> Estate:
    """The estate of tests/test_tenancy_rls.py, with owners: unit A, unit B, and a person of unit B on an item of A."""
    e = build(url)

    async def owners(api: Api) -> None:
        async def owner(ci: str, party: str) -> None:
            body = {"party_id": party, "role": "owner"}
            reply = await api("POST", f"/cis/{ci}/contacts", body=body, headers=ACTOR)
            assert reply.status == 201, reply.body

        await owner(e.alpha_app, e.alma)
        await owner(e.alpha_app, e.alpha_team)
        await owner(e.alpha_inst, e.zelda)  # a person of unit B: unit A may not read her
        await owner(e.zeta_app, e.zelda)
        await owner(e.it_esx, e.alpha_team)
        reply = await api("PATCH", f"/cis/{e.alpha_app}", body={"criticality": "critical"}, headers=ACTOR)
        assert reply.status == 200, reply.body

    run(Settings(database_url=url), owners)
    return e


def test_impact_lists_the_owners_and_the_criticality_of_each_item(database: str, key: TestKey) -> None:
    e = _estate(database)
    alma = token(key, "alma", "product-owner")

    async def scenario(api: Api) -> None:
        mine = ok(await api("GET", f"/cis/{e.it_esx}/impact", token=alma))
        impacted = listed(mine, "impacted")
        assert owner_names(impacted["alpha-app"]) == ["Alma Alpha", "Alpha Team"]
        assert impacted["alpha-app"]["criticality"] == "critical"
        kinds = {str(as_dict(o)["kind"]) for o in impacted["alpha-app"]["owners"]}  # type: ignore[union-attr]
        assert kinds == {"person", "team"}
        # The owner of alpha-inst is a person of unit B: left out, as are the items of unit B (only counted).
        assert owner_names(impacted["alpha-inst"]) == []
        assert mine["hidden"] == 2
        assert "zeta-app" not in impacted
        assert_no_leak(e, "impact with owners", Answer(200, {}, mine))

    run(oidc(database), scenario, FakeIssuer([key]))


def test_dependencies_list_the_owners_too(database: str, key: TestKey) -> None:
    e = _estate(database)
    alma = token(key, "alma", "product-owner")

    async def scenario(api: Api) -> None:
        mine = ok(await api("GET", f"/cis/{e.alpha_app}/dependencies", token=alma))
        needed = listed(mine, "dependencies")
        assert owner_names(needed["it-esx"]) == ["Alpha Team"]
        assert owner_names(needed["alpha-inst"]) == []
        assert needed["it-esx"]["criticality"] is None
        assert_no_leak(e, "dependencies with owners", Answer(200, {}, mine))

    run(oidc(database), scenario, FakeIssuer([key]))


def test_an_administrator_and_open_mode_see_every_owner(database: str, key: TestKey) -> None:
    e = _estate(database)
    ada = token(key, "ada", "admin")

    async def signed_in(api: Api) -> None:
        impacted = listed(ok(await api("GET", f"/cis/{e.it_esx}/impact", token=ada)), "impacted")
        assert owner_names(impacted["zeta-app"]) == ["Zelda Zeta"]
        assert owner_names(impacted["alpha-inst"]) == ["Zelda Zeta"]

    run(oidc(database), signed_in, FakeIssuer([key]))

    async def open_mode(api: Api) -> None:
        impacted = listed(ok(await api("GET", f"/cis/{e.it_esx}/impact")), "impacted")
        assert owner_names(impacted["zeta-app"]) == ["Zelda Zeta"]
        assert owner_names(impacted["alpha-app"]) == ["Alma Alpha", "Alpha Team"]

    run(Settings(database_url=database), open_mode)

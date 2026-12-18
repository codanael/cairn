"""Phase 7, step 7: notifications in Cairn, the bell (roadmap 7.3, part 1; migration 0085; ADR 0073).

- A trigger with the action `notify` tells its recipients: people, the members of teams, and the contacts of the item
  with some roles. The seeded trigger "my items" (off) tells the owner of an item when it is retired: one line.
- A team recipient gives one line per member. A person with no grant on the organization gets nothing when read
  isolation is on (an administrator with no grant too: the worker knows no token); with read isolation off everyone
  reads every organization, so they get it.
- A bulk change of 500 items gives one line, with `item_count` 500.
- A person reads and marks only their own lines, and loses their old lines when they lose access to the organization.
- `GET /notifications/unread-count` says whether the caller is a person (no bell otherwise: sign-in off, no person);
  `POST /notifications/read` marks some lines (ids) or all; readers may call it (the mark `x-cairn-own-notifications`,
  pinned).
- The checks of a trigger of the action notify; the volume guard counts notify triggers; read lines go after 90 days.
- A moved item: an owner who reads only the old organization gets the `ci.moved_out` line, one who reads the new one
  the `ci.moved` line. A recipient who is no longer active blocks only new or changed recipients, not turning the
  trigger off. Recipients given to a trigger that is or stays `webhook` get 422, not dropped.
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

from cairn.app import create_app
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_tenancy_rls import Estate, _new_database, build, token

ADMIN = {"X-Actor": "olga", "X-Change-Reason": "inbox test"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("notify-inbox-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "notify_inbox")


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


def sql(url: str, query: bytes, *params: object) -> list[tuple[object, ...]]:
    with psycopg.connect(url) as conn:
        return conn.execute(query, params).fetchall()


def collect(url: str) -> dict[str, object]:
    return as_dict(sql(url, b"select notify.collect(100000)")[0][0])


def estate(url: str, *, isolated: bool) -> Estate:
    """The estate of tests/test_tenancy_rls.py, its change sets read already."""
    e = build(url, isolated=isolated)
    collect(url)
    return e


def open_api(url: str, method: str, path: str, body: object = None) -> Answer:
    async def scenario(api: Api) -> Answer:
        return await api(method, path, body=body, headers=ADMIN)

    return run(Settings(database_url=url), scenario)


def add_notify_trigger(url: str, code: str, recipients: dict[str, object], **fields: object) -> dict[str, object]:
    body: dict[str, object] = {"code": code, "name": f"Tell {code}", "event_types": ["ci.created"],
                               "action": "notify", "recipients": recipients, **fields}  # fmt: skip
    return ok(open_api(url, "POST", "/triggers", body), 201)


def add_app(url: str, name: str, org: str) -> str:
    body = {"class": "application", "name": name, "organization_id": org, "lifecycle": "active"}
    return str(ok(open_api(url, "POST", "/cis", body), 201)["id"])


def lines(url: str, person: str) -> list[dict[str, object]]:
    rows = sql(
        url,
        b"select jsonb_build_object('id', n.id, 'org_id', n.org_id, 'ci_id', n.ci_id, 'item_count', n.item_count, "
        b"'params', n.params, 'trigger', t.code) from notify.notification n left join notify.trigger t "
        b"on t.id = n.trigger_id where n.person_id = %s order by n.id",
        person,
    )
    return [as_dict(r[0]) for r in rows]


def mine(url: str, key: TestKey, user: str, query: str = "") -> dict[str, object]:
    who = token(key, user, "rssi")

    async def scenario(api: Api) -> dict[str, object]:
        return ok(await api("GET", f"/notifications{query}", token=who))

    return run(oidc(url), scenario, FakeIssuer([key]))


def person(url: str, name: str, org: str, subject: str | None) -> str:
    body: dict[str, object] = {"name": name, "organization_id": org}
    if subject:
        body["keycloak_subject"] = subject
    return str(ok(open_api(url, "POST", "/people", body), 201)["id"])


# --- Who gets a line -------------------------------------------------------------------------------------------------


def test_the_owner_of_an_item_gets_one_line_when_it_is_retired_by_the_seeded_trigger(
    database: str, key: TestKey
) -> None:
    e = estate(database, isolated=True)
    seeded = ok(open_api(database, "GET", "/triggers/my-items"))
    assert seeded["enabled"] is False and seeded["action"] == "notify" and seeded["lifecycle_to"] == ["retired"]
    assert {"ci.deleted", "ci.lifecycle_changed", "ci.moved", "ci.moved_out"} == set(
        seeded["event_types"]  # type: ignore[arg-type]
    )
    roles = {r["code"] for r in as_dict(seeded["recipients"])["contact_roles"]}  # type: ignore[union-attr,index]
    assert "owner" in roles
    ok(open_api(database, "PATCH", "/triggers/my-items", {"enabled": True}))
    ok(open_api(database, "POST", f"/cis/{e.alpha_app}/contacts", {"party_id": e.alma, "role": "owner"}), 201)
    collect(database)
    ok(open_api(database, "PATCH", f"/cis/{e.alpha_app}", {"lifecycle": "maintenance"}))
    assert collect(database)["notifications"] == 0  # a lifecycle change, but not to retired
    ok(open_api(database, "PATCH", f"/cis/{e.alpha_app}", {"lifecycle": "retired"}))
    assert collect(database)["notifications"] == 1
    found = lines(database, e.alma)
    assert len(found) == 1, found
    line = found[0]
    assert line["ci_id"] == e.alpha_app and line["org_id"] == e.retail and line["item_count"] == 1
    params = as_dict(line["params"])
    assert params["trigger"] == "my-items" and params["types"] == ["ci.lifecycle_changed"]
    assert as_dict(params["item"])["name"] == "alpha-app"
    assert as_dict(params["lifecycle"]) == {"from": "maintenance", "to": "retired"}
    assert sql(database, b"select count(*) from notify.notification where person_id <> %s", e.alma) == [(0,)]

    page = mine(database, key, "alma")
    assert page["unread"] == 1 and len(page["items"]) == 1  # type: ignore[arg-type]
    item = as_dict(page["items"][0])  # type: ignore[index]
    assert item["kind"] == "trigger" and item["ci_id"] == e.alpha_app and item["read_at"] is None
    assert as_dict(item["organization"]) == {"id": e.retail, "name": "Alpha Retail"}


@pytest.mark.parametrize("isolated", [True, False])
def test_a_team_gives_one_line_per_member_who_reads_the_organization(database: str, isolated: bool) -> None:
    e = estate(database, isolated=isolated)
    # The members of Alpha Team: Alma (a grant on Alpha Retail) and Zelda (a grant on Zeta Health only).
    add_notify_trigger(database, "team", {"teams": [e.alpha_team]}, organization_id=e.retail)
    add_app(database, "inbox-team-1", e.retail)
    assert collect(database)["notifications"] == (1 if isolated else 2)
    assert len(lines(database, e.alma)) == 1
    # With read isolation on, Zelda may not read Alpha Retail: nothing. Off, everyone reads every organization.
    assert len(lines(database, e.zelda)) == (0 if isolated else 1)


@pytest.mark.parametrize("isolated", [True, False])
def test_a_person_or_an_administrator_with_no_grant_gets_nothing_under_read_isolation(
    database: str, key: TestKey, isolated: bool
) -> None:
    e = estate(database, isolated=isolated)
    adam = person(database, "Adam Admin", e.it, "sub-adam")
    ivan = person(database, "Ivan Nosignin", e.retail, None)  # no sign-in: reads nothing in Cairn
    add_notify_trigger(database, "nogrant", {"people": [adam, ivan, e.alma]})
    add_app(database, "inbox-nogrant-1", e.retail)
    add_app(database, "inbox-shared-1", e.it)  # the shared organization: everyone reads it
    collect(database)
    assert lines(database, ivan) == []
    adam_orgs = {str(x["org_id"]) for x in lines(database, adam)}
    assert adam_orgs == ({e.it} if isolated else {e.it, e.retail})
    assert {str(x["org_id"]) for x in lines(database, e.alma)} == {e.retail, e.it}
    admin = token(key, "adam", "admin")

    async def scenario(api: Api) -> None:
        page = ok(await api("GET", "/notifications", token=admin))
        assert {as_dict(as_dict(x)["organization"])["id"] for x in page["items"]} == adam_orgs  # type: ignore[union-attr]

    run(oidc(database), scenario, FakeIssuer([key]))


def test_a_bulk_change_of_500_items_gives_one_line(database: str, key: TestKey) -> None:
    e = estate(database, isolated=True)
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('bulk-writer', 'Items for a bulk test', null, null, 'ui')")
        conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, org_id) select k.id, 'inbox-bulk-' || n, 'active', %s "
            b"from cmdb.ci_class k, generate_series(1, 500) n where k.code = 'application'",
            (e.retail,),
        )
    collect(database)
    add_notify_trigger(database, "bulk", {"people": [e.alma]}, event_types=["ci.lifecycle_changed"],
                       lifecycle_to=["retired"])  # fmt: skip
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('bulk-writer', 'Retire them all', null, 'OPS-7', 'ui')")
        conn.execute(b"update cmdb.ci set lifecycle = 'retired' where name like 'inbox-bulk-%%'")
    done = collect(database)
    assert done["events"] == 500 and done["notifications"] == 1, done
    found = lines(database, e.alma)
    assert len(found) == 1 and found[0]["item_count"] == 500 and found[0]["ci_id"] is None, found
    params = as_dict(found[0]["params"])
    assert params["actor"] == "bulk-writer" and "item" not in params
    assert as_dict(params["lifecycle"])["to"] == "retired"
    page = mine(database, key, "alma")
    assert as_dict(page["items"][0])["item_count"] == 500  # type: ignore[index]


def test_a_change_of_two_organizations_gives_one_line_per_organization(database: str) -> None:
    e = estate(database, isolated=False)
    add_notify_trigger(database, "two", {"people": [e.olga]})
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('writer', 'Two units at once', null, null, 'ui')")
        conn.execute(
            b"insert into cmdb.ci (class_id, name, lifecycle, org_id) select k.id, x.name, 'active', x.org::uuid "
            b"from cmdb.ci_class k, "
            b"(values ('inbox-two-a', %s), ('inbox-two-b', %s), ('inbox-two-c', %s)) x(name, org) "
            b"where k.code = 'application'",
            (e.retail, e.health, e.health),
        )
    collect(database)
    found = {str(x["org_id"]): x["item_count"] for x in lines(database, e.olga)}
    assert found == {e.retail: 1, e.health: 2}


def test_the_contacts_of_a_role_are_told_and_a_team_contact_gives_its_members(database: str) -> None:
    e = estate(database, isolated=False)
    ok(open_api(database, "POST", f"/cis/{e.alpha_app2}/contacts", {"party_id": e.alpha_team, "role": "support_team"}),
       201)  # fmt: skip
    ok(open_api(database, "POST", f"/cis/{e.alpha_app2}/contacts", {"party_id": e.olga, "role": "owner"}), 201)
    add_notify_trigger(database, "support", {"contact_roles": ["support_team"]}, event_types=["ci.updated"])
    collect(database)
    ok(open_api(database, "PATCH", f"/cis/{e.alpha_app2}", {"name": "alpha-app2-renamed"}))
    collect(database)
    assert len(lines(database, e.alma)) == 1 and len(lines(database, e.zelda)) == 1
    assert lines(database, e.olga) == []  # the owner, not the support team


def test_a_moved_item_tells_each_owner_in_the_organization_they_read(database: str, key: TestKey) -> None:
    """ci.moved is an event of the new organization, ci.moved_out of the old one: "my items" listens to both, and
    notify.person_reads keeps for each owner the line of the organization they may read."""
    e = estate(database, isolated=True)
    ok(open_api(database, "PATCH", "/triggers/my-items", {"enabled": True}))
    # Alma reads only Alpha Retail (the old organization), Zelda only Zeta Health (the new one).
    ok(open_api(database, "POST", f"/cis/{e.alpha_app}/contacts", {"party_id": e.alma, "role": "owner"}), 201)
    ok(open_api(database, "POST", f"/cis/{e.alpha_app}/contacts", {"party_id": e.zelda, "role": "owner"}), 201)
    collect(database)
    ok(open_api(database, "PATCH", f"/cis/{e.alpha_app}", {"organization_id": e.health}))
    assert collect(database)["notifications"] == 2
    alma = lines(database, e.alma)
    assert len(alma) == 1, alma
    assert alma[0]["org_id"] == e.retail and as_dict(alma[0]["params"])["types"] == ["ci.moved_out"]
    zelda = lines(database, e.zelda)
    assert len(zelda) == 1, zelda
    assert zelda[0]["org_id"] == e.health and as_dict(zelda[0]["params"])["types"] == ["ci.moved"]
    item = as_dict(mine(database, key, "zelda")["items"][0])  # type: ignore[index]
    assert as_dict(item["organization"])["id"] == e.health  # the UI says "was moved to" this organization
    item = as_dict(mine(database, key, "alma")["items"][0])  # type: ignore[index]
    assert as_dict(item["organization"])["id"] == e.retail


# --- Reading and marking ---------------------------------------------------------------------------------------------


def test_a_person_reads_and_marks_only_their_own_lines_and_loses_them_with_access(database: str, key: TestKey) -> None:
    e = estate(database, isolated=True)
    add_notify_trigger(database, "own", {"people": [e.alma, e.olga]}, organization_id=e.retail)
    for n in range(3):
        add_app(database, f"inbox-own-{n}", e.retail)
    collect(database)
    alma_ids = [int(str(x["id"])) for x in lines(database, e.alma)]
    olga_ids = [int(str(x["id"])) for x in lines(database, e.olga)]
    assert len(alma_ids) == 3 and len(olga_ids) == 3
    alma = token(key, "alma", "rssi")  # a read-only role may mark its own lines

    async def scenario(api: Api) -> None:
        page = ok(await api("GET", "/notifications?limit=2", token=alma))
        assert [x["id"] for x in page["items"]] == alma_ids[::-1][:2] and page["more"] is True  # type: ignore[union-attr]
        assert ok(await api("GET", "/notifications/unread-count", token=alma)) == {"person": True, "unread": 3}
        # Olga's lines are not Alma's: marking them does nothing.
        assert ok(await api("POST", "/notifications/read", body={"ids": olga_ids}, token=alma)) == {
            "marked": 0, "unread": 3}  # fmt: skip
        marked = ok(await api("POST", "/notifications/read", body={"ids": alma_ids[:1]}, token=alma))
        assert marked == {"marked": 1, "unread": 2}
        unread = ok(await api("GET", "/notifications?unread=true", token=alma))
        assert {x["id"] for x in unread["items"]} == set(alma_ids[1:]) and unread["unread"] == 2  # type: ignore[union-attr]
        assert ok(await api("POST", "/notifications/read", body={"all": True}, token=alma)) == {
            "marked": 2,
            "unread": 0,
        }
        for bad in ({}, {"ids": []}, {"ids": [1], "all": True}, {"all": False}, {"ids": [0]}):
            assert (await api("POST", "/notifications/read", body=bad, token=alma)).status == 422, bad

    run(oidc(database), scenario, FakeIssuer([key]))
    assert sql(database, b"select count(*) from notify.notification where person_id = %s and read_at is null",
               e.olga) == [(3,)]  # fmt: skip
    # Alma loses her grant on Alpha Retail: her old lines of Alpha Retail are hidden from her.
    grant = sql(database, b"select id from rights.org_grant where party_id = %s and org_id = %s", e.alma, e.retail)
    assert (open_api(database, "DELETE", f"/grants/{grant[0][0]}")).status in (200, 204)
    page = mine(database, key, "alma")
    assert page["items"] == [] and page["unread"] == 0


def test_no_person_no_line_open_mode_and_unknown_sign_in(database: str, key: TestKey) -> None:
    e = estate(database, isolated=False)
    add_notify_trigger(database, "open", {"people": [e.alma]})
    add_app(database, "inbox-open-1", e.retail)
    collect(database)
    assert len(lines(database, e.alma)) == 1
    stranger = token(key, "stranger", "admin")  # no person of Cairn has this sign-in

    async def signed_in(api: Api) -> None:
        assert ok(await api("GET", "/notifications/unread-count", token=stranger)) == {"person": False, "unread": 0}
        assert ok(await api("GET", "/notifications", token=stranger))["items"] == []
        assert ok(await api("POST", "/notifications/read", body={"all": True}, token=stranger))["marked"] == 0

    run(oidc(database), signed_in, FakeIssuer([key]))

    async def open_mode(api: Api) -> None:
        assert ok(await api("GET", "/notifications/unread-count")) == {"person": False, "unread": 0}
        assert ok(await api("GET", "/notifications"))["items"] == []

    run(Settings(database_url=database), open_mode)
    assert sql(database, b"select count(*) from notify.notification where read_at is null") == [(1,)]


def test_the_policy_keeps_the_own_lines_of_a_scoped_caller(database: str) -> None:
    e = estate(database, isolated=True)
    add_notify_trigger(database, "policy", {"people": [e.alma, e.olga]})
    add_app(database, "inbox-policy-1", e.retail)
    collect(database)
    with psycopg.connect(database) as conn:
        conn.execute(b"select rights.set_caller(array['rssi'], 'sub-alma')")
        assert conn.execute(b"select current_user").fetchone() == ("cairn_scoped",)
        rows = conn.execute(b"select person_id::text from notify.notification").fetchall()
        assert rows == [(e.alma,)]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(b"update notify.notification set item_count = 9")


# --- Triggers of the action notify -----------------------------------------------------------------------------------


def test_a_notify_trigger_is_checked_and_versioned(database: str) -> None:
    e = estate(database, isolated=False)
    made = add_notify_trigger(database, "checked", {"people": [e.alma], "teams": [e.alpha_team],
                                                    "contact_roles": ["owner"]})  # fmt: skip
    assert made["action"] == "notify" and made["webhook"] is None
    recipients = as_dict(made["recipients"])
    assert recipients["people"] == [{"id": e.alma, "name": "Alma Alpha"}]
    assert recipients["teams"] == [{"id": e.alpha_team, "name": "Alpha Team"}]
    assert recipients["contact_roles"] == [{"code": "owner", "label": "Owner"}]
    base = {"code": "bad", "name": "Bad", "event_types": ["ci.created"]}
    for bad in (
        {"action": "notify"},
        {"action": "notify", "recipients": {}},
        {"action": "notify", "recipients": {"people": [e.it]}},  # an organization, not a person
        {"action": "notify", "recipients": {"contact_roles": ["no_such_role"]}},
        {"action": "notify", "recipients": {"people": [e.alma]}, "webhook": "x"},
        {"action": "webhook", "recipients": {"people": [e.alma]}},
        {"action": "notify", "recipients": {"people": [e.alma]}, "lifecycle_to": ["retired"]},  # no lifecycle type
        {
            "action": "notify",
            "recipients": {"people": [e.alma]},
            "event_types": ["ci.lifecycle_changed"],
            "lifecycle_to": ["no_such_state"],
        },
    ):
        reply = open_api(database, "POST", "/triggers", {**base, **bad})
        assert reply.status == 422, (bad, reply.body)
    changed = ok(open_api(database, "PATCH", "/triggers/checked", {"recipients": {"contact_roles": ["support_team"]},
                                                                   "row_version": 1}))  # fmt: skip
    assert as_dict(changed["recipients"])["people"] == [] and changed["row_version"] == 2
    assert open_api(database, "PATCH", "/triggers/checked", {"action": "webhook"}).status == 422  # no webhook
    history = sql(database, b"select snapshot from notify.history where kind = 'trigger' and code = 'checked' "
                            b"order by id")  # fmt: skip
    assert [as_dict(h[0])["recipients"] for h in history] == [
        {"people": [e.alma], "teams": [e.alpha_team], "contact_roles": ["owner"]},
        {"people": [], "teams": [], "contact_roles": ["support_team"]},
    ]


def test_the_volume_guard_counts_the_triggers_of_the_action_notify(database: str) -> None:
    e = estate(database, isolated=False)
    assert sql(database, b"select origins, types from notify.collect_rule()") == [([], [])]  # "my items" is off
    add_notify_trigger(database, "guard", {"people": [e.alma]}, event_types=["ci.deleted"])
    assert sql(database, b"select types from notify.collect_rule()") == [(["ci.deleted"],)]
    ci = add_app(database, "inbox-guard-1", e.retail)
    assert collect(database)["events"] == 0  # ci.created: nobody listens
    assert open_api(database, "DELETE", f"/cis/{ci}").status in (200, 204)
    assert collect(database)["by_type"] == {"ci.deleted": 1}
    assert len(lines(database, e.alma)) == 1


def test_read_lines_are_deleted_after_90_days_and_unread_ones_stay(database: str) -> None:
    e = estate(database, isolated=False)
    add_notify_trigger(database, "old", {"people": [e.alma]})
    for n in range(3):
        add_app(database, f"inbox-old-{n}", e.retail)
    collect(database)
    ids = [int(str(x["id"])) for x in lines(database, e.alma)]
    with psycopg.connect(database) as conn:
        conn.execute(b"update notify.notification set read_at = now() - interval '91 days', "
                     b"created_at = now() - interval '100 days' where id = any (%s)", (ids[:2],))  # fmt: skip
        conn.execute(b"update notify.notification set created_at = now() - interval '100 days' where id = %s",
                     (ids[2],))  # fmt: skip
        conn.execute(b"update notify.notification set read_at = now() - interval '89 days' where id = %s", (ids[1],))
    assert sql(database, b"select notify.cleanup_notifications()") == [({"deleted": 1},)]
    assert [int(str(x["id"])) for x in lines(database, e.alma)] == ids[1:]


def test_only_marking_notifications_read_carries_the_mark_of_own_notifications() -> None:
    """`x-cairn-own-notifications` opens a write to the read-only roles: pin the list, in the app and in the committed
    OpenAPI file."""
    from pathlib import Path

    from cairn.auth.api import is_own_notifications

    def routes(items: list[object]) -> Iterator[object]:
        for item in items:
            inner = getattr(item, "original_router", None) or item
            if hasattr(inner, "routes"):
                yield from routes(list(inner.routes))
            else:
                yield item

    every = list(routes(list(create_app(Settings(database_url="postgresql://?host=/nonexistent")).routes)))
    marked = {(m, str(getattr(r, "path", ""))) for r in every if is_own_notifications(r)
              for m in getattr(r, "methods", set())}  # fmt: skip
    assert marked == {("POST", "/notifications/read")}
    spec = json.loads((Path(__file__).parent.parent / "openapi.json").read_text(encoding="utf-8"))
    in_spec = {(method.upper(), path) for path, item in spec["paths"].items() for method, operation in item.items()
               if isinstance(operation, dict) and operation.get("x-cairn-own-notifications") is True}  # fmt: skip
    assert in_spec == {("POST", "/notifications/read")}
    assert not is_own_notifications(None) and not is_own_notifications(object())


def test_a_recipient_who_is_no_longer_active_does_not_block_other_changes(database: str) -> None:
    e = estate(database, isolated=False)
    pia = person(database, "Pia Leaving", e.retail, "sub-pia")
    add_notify_trigger(database, "leaver", {"people": [pia, e.alma]})
    ok(open_api(database, "PATCH", f"/people/{pia}", {"active": False}))
    # The recipients stay the same: turning the trigger off or renaming it is saved.
    assert ok(open_api(database, "PATCH", "/triggers/leaver", {"enabled": False}))["enabled"] is False
    assert ok(open_api(database, "PATCH", "/triggers/leaver", {"name": "Tell the leaver"}))["name"] == "Tell the leaver"
    # New or changed recipients are checked again: Pia is no longer active.
    reply = open_api(database, "PATCH", "/triggers/leaver", {"recipients": {"people": [pia]}})
    assert reply.status == 422 and "no longer active" in str(reply.body), reply.body
    changed = ok(open_api(database, "PATCH", "/triggers/leaver", {"recipients": {"people": [e.alma]}}))
    assert as_dict(changed["recipients"])["people"] == [{"id": e.alma, "name": "Alma Alpha"}]
    # The same for a team and a contact role that are no longer used.
    add_notify_trigger(database, "leaver-team", {"teams": [e.zeta_team], "contact_roles": ["owner"]})
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('olga', 'Old role', null, null, 'api')")
        conn.execute(b"update party.contact_role set active = false where code = 'owner'")
    assert ok(open_api(database, "PATCH", "/triggers/leaver-team", {"enabled": False}))["enabled"] is False
    reply = open_api(database, "PATCH", "/triggers/leaver-team", {"recipients": {"contact_roles": ["owner"]}})
    assert reply.status == 422 and "no longer used" in str(reply.body), reply.body


def test_recipients_for_a_trigger_that_calls_a_webhook_are_refused_not_dropped(database: str) -> None:
    e = estate(database, isolated=False)
    hooks = Settings(database_url=database, webhook_allowed_hosts=("other.example",))

    async def scenario(api: Api) -> None:
        body = {"code": "hook", "name": "Hook", "url": "https://other.example/hooks/t0k3n", "secret_name": "hook-s"}
        ok(await api("POST", "/webhooks", body=body, headers=ADMIN), 201)
        body = {"code": "calls", "name": "Calls", "event_types": ["ci.created"], "webhook": "hook"}
        ok(await api("POST", "/triggers", body=body, headers=ADMIN), 201)
        for bad in (
            {"recipients": {"people": [e.alma]}},  # stays webhook
            {"action": "webhook", "recipients": {"people": [e.alma]}},  # is webhook
        ):
            reply = await api("PATCH", "/triggers/calls", body=bad, headers=ADMIN)
            assert reply.status == 422 and "has no recipients" in str(reply.body), (bad, reply.body)
        # From webhook to notify, the recipients are taken.
        body = {"action": "notify", "recipients": {"people": [e.alma]}}
        changed = ok(await api("PATCH", "/triggers/calls", body=body, headers=ADMIN))
        assert changed["action"] == "notify" and changed["webhook"] is None
        # Back to webhook: the recipients go, as before.
        changed = ok(await api("PATCH", "/triggers/calls", body={"action": "webhook", "webhook": "hook"},
                               headers=ADMIN))  # fmt: skip
        assert changed["action"] == "webhook" and changed["recipients"] is None

    run(hooks, scenario)

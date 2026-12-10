"""Reconciliation, step 9: people, teams and memberships from a source (roadmap 4.5, ADR 0035, migration 0040).

Records of the types `person`, `team` and `membership` are not items: once the run may apply, the job `recon.run` sends
them to `party.sync_parties`, a set-based function of the party module that runs as the source. recon never writes the
party tables itself.

- People records create, update and deactivate people through the party triggers and history (change sets of origin
  `sync`, the actor `source:<code>`).
- A person is found by external id, then by username; never by name. The sync never writes the Keycloak subject.
- A missing person is deactivated, never deleted; a missing membership is removed; a person seen again is active again.
- A row a rule refuses is an error of its record; the other rows are written.
- With the check of writes on, a source changes no member of a team that holds a grant: a record error (owner
  question 7, the recommended answer).
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import time
from collections.abc import Iterator

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn import migrate
from cairn.config import Settings
from test_auth import Api, run
from test_recon_match import get_run, new_org, ok, process, scalar, send

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "recon party sync test"}
TYPES = ["person", "team", "membership"]


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"recon_party_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


def rows(url: str, sql: str, *params: object) -> list[tuple[object, ...]]:
    with psycopg.connect(url) as conn:
        return conn.execute(sql.encode(), params).fetchall()


def person(key: str, **payload: object) -> dict[str, object]:
    return {"type": "person", "key": key, "payload": payload}


def team(key: str, **payload: object) -> dict[str, object]:
    return {"type": "team", "key": key, "payload": payload}


def member(team_key: str, person_key: str, role: str = "member") -> dict[str, object]:
    return {"type": "membership", "key": f"{team_key}/{person_key}",
            "payload": {"team": team_key, "person": person_key, "role": role}}  # fmt: skip


async def directory(api: Api, code: str = "dir", **extra: object) -> str:
    """A push source of people and teams; its missing records count at once, and the safety stop is off."""
    org = await new_org(api, "Directory Org")
    body = {"code": code, "label": "Directory", "kind": "push", "organization_id": org, "missing_grace_runs": 1,
            "stop_missing_pct": None, "stop_min_records_pct": None, **extra}  # fmt: skip
    ok(await api("POST", "/sources", body=body, headers=ACTOR), 201)
    return org


async def finish(api: Api, url: str, rid: int) -> dict[str, object]:
    """Run the worker on run `rid`; the first run of a source waits for an administrator: approve it."""
    await process(url)
    found = await get_run(api, rid)
    if found["state"] == "planned":
        ok(await api("POST", f"/sync-runs/approve?run_id={rid}", headers=ACTOR))
        await process(url)
        found = await get_run(api, rid)
    return found


PEOPLE = """
select p.name, p.username, p.email, p.external_id, p.active, m.name, p.keycloak_subject
from party.party p left join party.party m on m.id = p.manager_id
where p.kind = 'person' order by p.name
"""

HISTORY = """
select h.op, h.diff, c.origin, c.actor
from party.history h join cmdb.change_set c on c.id = h.change_set_id join party.party p on p.id = h.entity_id
where p.external_id = %s order by h.row_version
"""


# --- Acceptance: people records create, update and deactivate people through the party triggers and history -------


def test_ac_people_records_create_update_and_deactivate_people_through_the_triggers_and_history(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await directory(api)
        first = [
            person("u1", name="Alice Able", username="aable", email="alice@example.org", manager="u2"),
            person("u2", name="Bob Boss", username="bboss"),
            team("t1", name="Ops"),
            member("t1", "u1", "lead"),
            member("t1", "u2"),
        ]
        rid = await send(api, "dir", first, full=True, record_types=TYPES)
        done = await finish(api, database, rid)
        assert done["state"] == "done", done
        counts = done["counts"]
        assert isinstance(counts, dict)
        assert counts["party_created"] == 5 and counts["party_error"] == 0, counts
        # No item and no work row for people: they are not items.
        assert scalar(database, "select count(*) from cmdb.ci") == 0
        assert scalar(database, "select count(*) from recon.run_item where run_id = %s", rid) == 0
        assert rows(database, PEOPLE) == [
            ("Alice Able", "aable", "alice@example.org", "u1", True, "Bob Boss", None),
            ("Bob Boss", "bboss", None, "u2", True, None, None),
        ]
        assert rows(database, "select name, parent_id::text, external_id from party.party where kind = 'team'") == [
            ("Ops", org, "t1")
        ]
        assert scalar(database, "select parent_id::text from party.party where external_id = 'u1'") == org
        assert rows(
            database,
            "select p.external_id, m.role from party.team_member m join party.party p on p.id = m.person_id order by 1",
        ) == [("u1", "lead"), ("u2", "member")]
        # The party triggers wrote the history, with the change set of the source.
        hist = rows(database, HISTORY, "u1")
        assert [(h[0], h[2], h[3]) for h in hist] == [("I", "sync", "source:dir"), ("U", "sync", "source:dir")]
        assert scalar(database, "select party_id is not null from recon.source_record where external_key = 'u1'")

        # Someone gives Alice a sign-in subject by hand; the directory never writes it, even when a record holds one.
        with psycopg.connect(database) as conn:
            conn.execute(b"select cmdb.begin_change('admin')")
            conn.execute(b"update party.party set keycloak_subject = 'sub-alice' where external_id = 'u1'")

        # Run 2: Alice changes her email, Bob and his membership are gone from the directory.
        second = [
            person("u1", name="Alice Able", username="aable", email="alice@new.example.org", manager="u2",
                   keycloak_subject="sub-evil"),
            team("t1", name="Ops"),
            member("t1", "u1", "lead"),
        ]  # fmt: skip
        rid2 = await send(api, "dir", second, full=True, record_types=TYPES)
        done = await finish(api, database, rid2)
        assert done["state"] == "done", done
        counts = done["counts"]
        assert isinstance(counts, dict)
        assert counts["party_updated"] == 1 and counts["party_deactivated"] == 1 and counts["party_removed"] == 1
        assert rows(database, PEOPLE) == [
            ("Alice Able", "aable", "alice@new.example.org", "u1", True, "Bob Boss", "sub-alice"),
            ("Bob Boss", "bboss", None, "u2", False, None, None),
        ]
        # Deactivated, never deleted; the membership row is gone, its history stays.
        assert scalar(database, "select count(*) from party.party where kind = 'person'") == 2
        assert rows(
            database,
            "select p.external_id from party.team_member m join party.party p on p.id = m.person_id",
        ) == [("u1",)]
        assert scalar(database, "select count(*) from party.history where entity = 'team_member' and op = 'D'") == 1
        hist = rows(database, HISTORY, "u1")
        assert hist[-1][0] == "U" and set(hist[-1][1]) == {"email"}, hist  # type: ignore[arg-type]
        bob = rows(database, HISTORY, "u2")
        assert bob[-1][0] == "U" and bob[-1][1] == {"active": [True, False]} and bob[-1][3] == "source:dir"
        assert scalar(database, "select status from recon.source_record where external_key = 'u2'") == "gone"

        # Run 3: nothing changed for Alice (no new version); Bob is back and active again.
        versions = scalar(database, "select count(*) from party.history")
        rid3 = await send(api, "dir", [*second, first[1]], full=True, record_types=TYPES)
        done = await finish(api, database, rid3)
        assert done["state"] == "done", done
        assert scalar(database, "select active from party.party where external_id = 'u2'") is True
        assert scalar(database, "select count(*) from party.history") == int(str(versions)) + 1

        # Run 4: the same records again: nothing to sync, no version, no change set.
        sets = scalar(database, "select count(*) from cmdb.change_set")
        rid4 = await send(api, "dir", [*second, first[1]], full=True, record_types=TYPES)
        assert (await finish(api, database, rid4))["state"] == "done"
        assert scalar(database, "select count(*) from party.history") == int(str(versions)) + 1
        # The push calls open change sets of their own (open, records, complete); the run itself opens none.
        assert scalar(database, "select count(*) from cmdb.change_set") == int(str(sets)) + 3

    run(open_mode(database), scenario)


def test_a_person_is_found_by_username_never_by_name(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await directory(api)
        carol = ok(await api("POST", "/people", body={"name": "Carol", "username": "Carol", "organization_id": org},
                             headers=ACTOR), 201)["id"]  # fmt: skip
        dave = ok(await api("POST", "/people", body={"name": "Dave Same"}, headers=ACTOR), 201)["id"]
        records = [person("e-carol", name="Carol Cole", username="carol"), person("e-dave", name="Dave Same")]
        rid = await send(api, "dir", records, full=True, record_types=["person"])
        assert (await finish(api, database, rid))["state"] == "done"
        # Carol is found by her username (any case) and gets the external id; Dave is not found by his name.
        assert rows(database, "select name, external_id from party.party where id = %s", carol) == [
            ("Carol Cole", "e-carol")
        ]
        assert scalar(database, "select external_id from party.party where id = %s", dave) is None
        assert scalar(database, "select count(*) from party.party where name = 'Dave Same'") == 2

    run(open_mode(database), scenario)


def test_a_refused_row_is_an_error_of_its_record_and_the_others_are_written(database: str) -> None:
    async def scenario(api: Api) -> None:
        await directory(api)
        records = [
            person("ok-1", name="Olive Ok"),
            person("bad-mail", name="Bad Mail", email="not an address"),
            team("no-name"),
            member("t-none", "ok-1"),
            person("org-x", name="Out Of Place", organization="No Such Org"),
            person("late", name="Late Boss", manager="nobody"),
        ]
        rid = await send(api, "dir", records, full=True, record_types=TYPES)
        done = await finish(api, database, rid)
        assert done["state"] == "done", done
        status = dict(rows(database, "select external_key, status || ':' || coalesce(message, '') "
                                     "from recon.source_record"))  # fmt: skip
        assert status["ok-1"] == "created:"
        assert status["bad-mail"] == "error:the email address is not valid"
        assert status["no-name"] == "error:a new person or team needs a name"
        assert status["t-none/ok-1"] == "error:the team of the membership is not known"
        assert status["org-x"] == 'error:unknown organization "No Such Org"'
        assert str(status["late"]).startswith("created:the manager is not known yet")
        counts = done["counts"]
        assert isinstance(counts, dict) and counts["party_error"] == 4 and counts["party_created"] == 2

    run(open_mode(database), scenario)


def test_sync_parties_goes_one_row_at_a_time_when_a_trigger_refuses_one(database: str) -> None:
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('setup')")
        org = conn.execute(b"insert into party.party (kind, name) values ('organization', 'Org') returning id")
        org_id = str(org.fetchone()[0])  # type: ignore[index]
        conn.execute(b"insert into party.party (kind, name, external_id, active) values ('person', 'Gone', 'g', false)")
        out = conn.execute(
            b"select party.sync_parties(%s::jsonb)",
            (json.dumps([
                {"n": 1, "kind": "person", "external_id": "a", "name": "A", "default_organization_id": org_id},
                # The manager is inactive: the party trigger refuses the row (CMD01).
                {"n": 2, "kind": "person", "external_id": "b", "name": "B", "manager_external_id": "g"},
                {"n": 3, "kind": "team", "external_id": "t", "name": "T", "organization_id": org_id},
                {"n": 4, "kind": "membership", "team_external_id": "t", "person_external_id": "a"},
                {"n": 5, "kind": "robot", "external_id": "r"},
            ]),),
        ).fetchone()  # fmt: skip
    assert out is not None
    result = {r["n"]: (r["result"], r["message"]) for r in out[0]}
    assert result[1] == ("created", None)
    assert result[2] == ("error", "the manager is inactive")
    assert result[3] == ("created", None)
    assert result[4] == ("created", None)
    assert result[5][0] == "error"
    assert scalar(database, "select count(*) from party.party where external_id = 'b'") == 0
    assert scalar(database, "select count(*) from party.team_member") == 1


def test_q7_a_source_changes_no_member_of_a_team_that_holds_a_grant(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await directory(api, subject="sub-dir")
        first = [person("u1", name="Una"), team("ops", name="Ops"), team("dev", name="Dev")]
        rid = await send(api, "dir", first, full=True, record_types=TYPES)
        assert (await finish(api, database, rid))["state"] == "done"
        ops = scalar(database, "select id::text from party.party where external_id = 'ops'")
        ok(await api("POST", "/grants", body={"party_id": ops, "organization_id": org, "level": "write"},
                     headers=ACTOR), 201)  # fmt: skip
        ok(await api("POST", "/grants", body={"subject": "sub-dir", "organization_id": org, "level": "write"},
                     headers=ACTOR), 201)  # fmt: skip
        ok(await api("PUT", "/write-scope", body={"checked": True}, headers=ACTOR))

        second = [*first, member("ops", "u1"), member("dev", "u1")]
        rid2 = await send(api, "dir", second, full=True, record_types=TYPES)
        done = await finish(api, database, rid2)
        assert done["state"] == "done", done
        # The team with a grant keeps its members; the record says why. The other membership is written.
        assert rows(database, "select status, message from recon.source_record where external_key = 'ops/u1'") == [
            ("error", "only an administrator can change the members of a team with access grants")
        ]
        assert rows(
            database,
            "select t.external_id from party.team_member m join party.party t on t.id = m.team_id",
        ) == [("dev",)]

    run(open_mode(database), scenario)


def test_recon_writes_party_tables_only_through_sync_parties_and_no_function_is_definer(database: str) -> None:
    # No function of recon inserts, updates or deletes rows of the party tables: party.sync_parties does.
    writers = scalar(
        database,
        "select count(*) from pg_proc p join pg_namespace n on n.oid = p.pronamespace where n.nspname = 'recon' "
        "and p.prosrc ~* '(insert\\s+into|update|delete\\s+from)\\s+party\\.(party|team_member)\\M'",
    )
    assert writers == 0
    assert (
        scalar(
            database,
            "select count(*) from pg_proc p where p.prosecdef and p.proname in ('sync_parties', 'sync_rows', "
            "'sync_party_batch', 'party_pending', 'party_due', 'party_types', 'trg_source_config_schedule')",
        )
        == 0
    )

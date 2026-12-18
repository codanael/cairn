"""Decisions on a vulnerability and exposure over time (phase 5 step 7, roadmap 5.3 part 3, ADR 0045, migration 0049).

- "Not affected" with a justification takes the item out of the open lists and the rank; the filter shows it again;
  the exposure period does not change.
- An accepted risk needs an end date; it stays in the lists, lower; after the end date the exposure counts as open
  again.
- A decision cannot be changed or deleted, only revoked; the history shows who and when.
- A user without write access to the organization of the item, or without the right to update it, gets 403; nothing
  is written when one item of many is refused.
- The trend counts the open exposures per day; a unit sees only its organizations; the decided ones are counted apart.
- From the review of step 6: the CPE name in one unit's SBOM no longer changes the CPE matches of another unit.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn import migrate
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_recon_match import ACTOR, new_ci, new_org, ok, process, refused, scalar, user
from test_tenancy_rls import assert_no_leak, build
from test_vuln_feeds import DATA, rows
from test_vuln_match import by_code, feed_import, periods, vulns
from test_vuln_nvd import HTTPD_2_4_49, import_nvd, nvd_mirror
from test_vuln_software import bom, comp, log4j_bom, upload

CVE = "CVE-2021-44228"
LOG4J = "pkg:maven/org.apache.logging.log4j/log4j-core"


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("vuln-decisions-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"vuln_decisions_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


def import_all(url: str) -> None:
    """The sample feeds: OSV Maven (Log4Shell), CISA KEV and EPSS."""
    for code in ("osv-maven", "kev", "epss"):
        assert asyncio.run(feed_import(url, DATA, code))["state"] == "done", code


def ok_list(reply: Answer, code: int = 200) -> list[dict[str, object]]:
    assert reply.status == code, (reply.status, reply.body)
    assert isinstance(reply.body, list)
    return [as_dict(x) for x in reply.body]


def items_of(page: dict[str, object]) -> list[dict[str, object]]:
    found = page["items"]
    assert isinstance(found, list)
    return [as_dict(x) for x in found]


def ranked_codes(page: dict[str, object]) -> list[str]:
    return [str(x["code"]) for x in items_of(page)]


def exposed_names(page: dict[str, object]) -> list[str]:
    return [str(as_dict(x["ci"])["name"]) for x in items_of(page)]


async def decide(api: Api, body: dict[str, object], token: str | None = None) -> Answer:
    return await api("POST", "/vulnerabilities/decisions", body=body, headers=None if token else ACTOR, token=token)


def in_days(days: int) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).isoformat()


# --- AC1: "not affected" leaves the open lists and the rank; the filter shows it; the period does not change --------


def test_ac1_not_affected_leaves_the_open_lists_and_the_rank_and_the_filter_shows_it(database: str) -> None:
    import_all(database)

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        app = await new_ci(api, "application", "shop-app", org)
        other = await new_ci(api, "application", "other-app", org)
        await upload(api, app, log4j_bom("2.14.1"))
        await upload(api, other, log4j_bom("2.14.1"))
        await process(database)
        before = periods(database, app)
        assert before == [(True, None)]
        assert ok(await api("GET", f"/vulnerabilities/detail?id={CVE}"))["exposed_items"] == 2

        made = ok_list(await decide(api, {"id": CVE, "ci_ids": [app], "status": "not_affected",
                                          "justification": "code_not_reachable",
                                          "note": "The JNDI lookup is turned off."}), 201)  # fmt: skip
        assert len(made) == 1
        d = made[0]
        assert (d["code"], d["status"], d["justification"], d["state"]) == (
            CVE,
            "not_affected",
            "code_not_reachable",
            "in_force",
        )
        assert d["decided_by"] == ACTOR["X-Actor"] and d["decided_at"] and d["may_revoke"] is True
        assert as_dict(d["ci"])["name"] == "shop-app" and d["revoked_at"] is None

        # The open lists leave it out: the item page, the CVE page, the exposed items, the ranked list.
        mine = await vulns(api, app)
        assert CVE not in by_code(mine) and mine["dismissed"] >= 1
        shown = by_code(await vulns(api, app, "decision=dismissed"))
        assert as_dict(shown[CVE]["decision"])["status"] == "not_affected"
        assert CVE in by_code(await vulns(api, app, "decision=all"))
        detail = ok(await api("GET", f"/vulnerabilities/detail?id={CVE}"))
        assert detail["exposed_items"] == 1 and detail["dismissed"] == 1
        assert exposed_names(ok(await api("GET", f"/vulnerabilities/exposed?id={CVE}"))) == ["other-app"]
        assert exposed_names(ok(await api("GET", f"/vulnerabilities/exposed?id={CVE}&decision=dismissed"))) == [
            "shop-app"]  # fmt: skip
        both = ok(await api("GET", f"/vulnerabilities/exposed?id={CVE}&decision=all"))
        assert exposed_names(both) == ["other-app", "shop-app"]  # the dismissed one last
        row = next(x for x in items_of(ok(await api("GET", "/vulnerabilities"))) if x["code"] == CVE)
        assert row["items"] == 1

        # Both items not affected: the vulnerability leaves the ranked list; the filter shows it again.
        ok_list(await decide(api, {"id": CVE, "ci_ids": [other], "status": "false_positive",
                                   "note": "Not this library."}), 201)  # fmt: skip
        assert CVE not in ranked_codes(ok(await api("GET", "/vulnerabilities?limit=500")))
        dismissed = ok(await api("GET", "/vulnerabilities?decision=dismissed&limit=500"))
        assert CVE in ranked_codes(dismissed) and dismissed["decision"] == "dismissed"
        assert CVE in ranked_codes(ok(await api("GET", "/vulnerabilities?decision=all&limit=500")))
        # The exposure period itself does not change.
        assert periods(database, app) == before
        with psycopg.connect(database) as conn:
            conn.execute(b"select vuln.start_match()")
            assert as_dict(conn.execute(b"select vuln.run_match(true)").fetchone()[0])["closed"] == 0  # type: ignore[index]
        assert periods(database, app) == before

    run(open_mode(database), scenario)


# --- AC2: an accepted risk needs an end date; it stays, lower; after it the exposure is open again -----------------


def test_ac2_an_accepted_risk_needs_an_end_date_stays_lower_and_ends(database: str, tmp_path: Path) -> None:
    import_all(database)

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        app = await new_ci(api, "application", "accepted-app", org)
        plain = await new_ci(api, "application", "plain-app", org)
        for ci in (app, plain):
            ok(await api("PATCH", f"/cis/{ci}", body={"criticality": "low"}, headers=ACTOR))
        ok(await api("PATCH", f"/cis/{app}", body={"criticality": "critical"}, headers=ACTOR))
        await upload(api, app, log4j_bom("2.14.1"))
        await upload(api, plain, log4j_bom("2.14.1"))
        await process(database)
        # Without an end date: refused, in words. Too far, or in the past: refused.
        base = {"id": CVE, "ci_ids": [app], "status": "risk_accepted", "note": "Replaced next quarter."}
        refused(await decide(api, base), 422, "end date")
        refused(await decide(api, {**base, "expires_at": in_days(400)}), 422, "one year")
        refused(await decide(api, {**base, "expires_at": in_days(-1)}), 422, "future")
        # A justification is only for "not affected"; "not affected" needs one; a note is required.
        refused(await decide(api, {**base, "expires_at": in_days(30), "justification": "code_not_present"}), 422,
                "justification")  # fmt: skip
        refused(await decide(api, {"id": CVE, "ci_ids": [app], "status": "not_affected", "note": "x"}), 422,
                "justification")  # fmt: skip
        refused(await decide(api, {**base, "expires_at": in_days(30), "note": "  "}), 422, "note")
        assert scalar(database, "select count(*) from vuln.decision") == 0

        made = ok_list(await decide(api, {**base, "expires_at": in_days(90)}), 201)
        assert made[0]["status"] == "risk_accepted" and made[0]["expires_at"] is not None
        # It stays in the lists, after the others, though its item is more critical.
        page = ok(await api("GET", f"/vulnerabilities/exposed?id={CVE}"))
        assert exposed_names(page) == ["plain-app", "accepted-app"]
        accepted = items_of(page)[1]
        assert as_dict(accepted["decision"])["status"] == "risk_accepted" and accepted["may_decide"] is True
        row = next(x for x in items_of(ok(await api("GET", "/vulnerabilities"))) if x["code"] == CVE)
        assert (row["items"], row["accepted"]) == (2, 1)
        assert ok(await api("GET", f"/vulnerabilities/detail?id={CVE}"))["accepted"] == 1
        # The vulnerabilities whose every item is an accepted risk come after the others.
        ok_list(await decide(api, {**base, "ci_ids": [plain], "expires_at": in_days(90)}), 201)
        order = ranked_codes(ok(await api("GET", "/vulnerabilities?limit=500")))
        assert len(order) > 1 and order[-1] == CVE  # known exploited, but every item is an accepted risk

        # After the end date the exposure counts as open again (a decision of 30 days that ended yesterday).
        with psycopg.connect(database) as conn:
            conn.execute(
                b"""
                insert into vuln.decision (vuln_id, ci_id, org_id, status, note, expires_at, decided_by, decided_at)
                select v.id, c.id, c.org_id, 'risk_accepted', 'old', now() - interval '1 day', 'test',
                       now() - interval '31 days'
                from vuln.vulnerability v, cmdb.ci c where v.code = 'CVE-2021-45046' and c.id = %s""",
                (app,),
            )
        exposure = by_code(await vulns(api, app))["CVE-2021-45046"]
        assert exposure["decision"] is None
        history = ok(await api("GET", f"/vulnerabilities/decisions?id=CVE-2021-45046&ci_id={app}"))
        assert [x["state"] for x in items_of(history)] == ["expired"]

    run(open_mode(database), scenario)


# --- AC3: never changed or deleted, only revoked; the history shows who and when ------------------------------------


def test_ac3_a_decision_is_only_revoked_and_the_history_shows_who_and_when(database: str) -> None:
    import_all(database)

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        app = await new_ci(api, "application", "shop-app", org)
        await upload(api, app, log4j_bom("2.14.1"))
        await process(database)
        body = {"id": CVE, "ci_ids": [app], "status": "not_affected", "justification": "code_not_present",
                "note": "Class removed."}  # fmt: skip
        first = ok_list(await decide(api, body), 201)[0]
        # In the database: no change, no delete, not even by the owner.
        with psycopg.connect(database) as conn:
            for sql in (b"update vuln.decision set note = 'other'", b"update vuln.decision set status = 'confirmed'",
                        b"delete from vuln.decision"):  # fmt: skip
                with pytest.raises(psycopg.Error) as caught:
                    conn.execute(sql)
                assert caught.value.sqlstate == "CMD01"
                conn.rollback()

        # Revoked: it stays in the history, with who and when, and no longer applies.
        revoked = ok_list(await api("POST", "/vulnerabilities/decisions/revoke", body={"ids": [first["id"]]},
                                    headers={"X-Actor": "rita.reviewer"}))  # fmt: skip
        assert revoked[0]["state"] == "revoked" and revoked[0]["revoked_by"] == "rita.reviewer"
        assert revoked[0]["revoked_at"] is not None and revoked[0]["may_revoke"] is False
        assert CVE in by_code(await vulns(api, app))
        refused(await api("POST", "/vulnerabilities/decisions/revoke", body={"ids": [first["id"]]}, headers=ACTOR),
                422, "already revoked")  # fmt: skip
        refused(await api("POST", "/vulnerabilities/decisions/revoke", body={"ids": [987654]}, headers=ACTOR), 404)
        with psycopg.connect(database) as conn:
            with pytest.raises(psycopg.Error) as caught:
                conn.execute(b"update vuln.decision set revoked_at = null, revoked_by = null")
            assert caught.value.sqlstate == "CMD01"

        # A new decision: it applies; the history lists both, newest first.
        second = ok_list(await decide(api, {"id": CVE, "ci_ids": [app], "status": "confirmed",
                                            "note": "Seen in the logs."}), 201)[0]  # fmt: skip
        assert as_dict(by_code(await vulns(api, app))[CVE]["decision"])["status"] == "confirmed"
        history = ok(await api("GET", f"/vulnerabilities/decisions?id={CVE}"))
        assert history["total"] == 2
        assert [(x["id"], x["state"]) for x in items_of(history)] == [(second["id"], "in_force"),
                                                                       (first["id"], "revoked")]  # fmt: skip
        by_item = ok(await api("GET", f"/vulnerabilities/decisions?ci_id={app}"))
        assert by_item["total"] == 2
        assert ok(await api("GET", "/vulnerabilities/decisions"))["total"] == 2
        # A newer decision replaces the older one.
        third = ok_list(await decide(api, {"id": CVE, "ci_ids": [app], "status": "mitigated",
                                           "note": "WAF rule.", "expires_at": in_days(10)}), 201)[0]  # fmt: skip
        states = {x["id"]: x["state"] for x in items_of(ok(await api("GET", f"/vulnerabilities/decisions?id={CVE}")))}
        assert states == {first["id"]: "revoked", second["id"]: "replaced", third["id"]: "in_force"}
        # Unknown vulnerability: 404. An item with no open exposure: 422.
        refused(await api("GET", "/vulnerabilities/decisions?id=CVE-1999-0001"), 404)
        refused(await decide(api, {"id": "CVE-1999-0001", "ci_ids": [app], "status": "confirmed", "note": "x"}), 404)
        clean = await new_ci(api, "application", "clean-app", org)
        refused(await decide(api, {"id": CVE, "ci_ids": [clean], "status": "confirmed", "note": "x"}), 422,
                "no open exposure")  # fmt: skip
        # The change set of the decision names the person.
        actor = scalar(database, "select c.actor from vuln.decision d join cmdb.change_set c on c.id = d.change_set_id "
                                 "where d.id = %s", second["id"])  # fmt: skip
        assert actor == ACTOR["X-Actor"]

    run(open_mode(database), scenario)


# --- AC4 and AC5: 403 without write access or the right; the trend of a unit counts only its organizations ----------


def test_ac4_ac5_rights_write_scope_and_a_trend_per_unit(database: str, key: TestKey) -> None:
    e = build(database)
    import_all(database)
    root = user(key, "root", "admin")
    alma = user(key, "alma", "product-owner", "operator")  # the class right on the server it_esx (ADR 0066)
    zelda = user(key, "zelda", "product-owner")
    olga = user(key, "olga", "risk-manager")

    async def scenario(api: Api) -> None:
        for ci in (e.it_esx, e.alpha_app, e.zeta_app):
            await upload(api, ci, log4j_bom("2.14.1"), root)
        await process(database)

        # No write access to the organization of the item (shared, read only): 403. A read-only role: 403. Nothing is
        # written when one item of many is refused.
        note = {"id": CVE, "status": "confirmed", "note": "Checked."}
        refused(await decide(api, {**note, "ci_ids": [e.it_esx]}, alma), 403, "write access")
        refused(await decide(api, {**note, "ci_ids": [e.alpha_app, e.it_esx]}, alma), 403)
        refused(await decide(api, {**note, "ci_ids": [e.alpha_app]}, olga), 403)
        # An item unit A may not read is unknown, as an id that does not exist.
        refused(await decide(api, {**note, "ci_ids": [e.zeta_app]}, alma), 404)
        assert scalar(database, "select count(*) from vuln.decision") == 0
        mine = ok_list(await decide(api, {**note, "ci_ids": [e.alpha_app]}, alma), 201)
        assert mine[0]["decided_by"] == "alma"
        theirs = ok_list(await decide(api, {"id": CVE, "ci_ids": [e.zeta_app], "status": "not_affected",
                                            "justification": "requires_configuration",
                                            "note": "zeta secret reason"}, zelda), 201)  # fmt: skip
        # Unit A neither reads nor revokes the decision of unit B; the overseer reads both, revokes none.
        refused(await api("POST", "/vulnerabilities/decisions/revoke", body={"ids": [theirs[0]["id"]]}, token=alma),
                404)  # fmt: skip
        refused(await api("POST", "/vulnerabilities/decisions/revoke", body={"ids": [theirs[0]["id"]]}, token=olga),
                403)  # fmt: skip
        assert ok(await api("GET", "/vulnerabilities/decisions", token=alma))["total"] == 1
        seen = ok(await api("GET", "/vulnerabilities/decisions", token=olga))
        assert seen["total"] == 2 and all(x["may_revoke"] is False for x in items_of(seen))
        exposed = items_of(ok(await api("GET", f"/vulnerabilities/exposed?id={CVE}&decision=all", token=alma)))
        mays = {str(as_dict(x["ci"])["name"]): x["may_decide"] for x in exposed}
        assert mays == {"alpha-app": True, "it-esx": False}

        # The trend: the daily counts of today, as the job writes them.
        with psycopg.connect(database) as conn:
            conn.execute(b"select vuln.snapshot((now() at time zone 'UTC')::date)")
        pairs = int(str(scalar(database, "select count(*) from vuln.exposure where ci_id = %s and closed_at is null",
                               e.alpha_app)))  # fmt: skip
        everything = ok(await api("GET", "/vulnerabilities/trend", token=olga))
        last = as_dict(everything["days"][-1])  # type: ignore[index]
        # Three items with the same list; unit B's item is decided "not affected" for one CVE.
        assert last["open"] == 3 * pairs - 1 and last["dismissed"] == 1
        assert as_dict(last["severity"])["critical"] >= 2 and last["opened"] == 3 * pairs
        assert everything["first_day"] == everything["last_day"]
        mine_trend = as_dict(ok(await api("GET", "/vulnerabilities/trend", token=alma))["days"][-1])  # type: ignore[index]
        assert mine_trend["open"] == 2 * pairs and mine_trend["dismissed"] == 0
        only_b = ok(await api("GET", f"/vulnerabilities/trend?organization={e.health}", token=olga))
        assert as_dict(only_b["days"][-1])["open"] == pairs - 1  # type: ignore[index]
        assert ok(await api("GET", f"/vulnerabilities/trend?organization={e.health}", token=alma))["days"] == []
        refused(await api("GET", "/vulnerabilities/trend?days=3", token=alma), 422)

        # No leak of unit B on any new read.
        for path in ("/vulnerabilities/decisions", f"/vulnerabilities/decisions?id={CVE}",
                     f"/vulnerabilities/decisions?ci_id={e.zeta_app}",
                     f"/vulnerabilities/decisions?organization={e.health}",
                     "/vulnerabilities/trend", f"/vulnerabilities/trend?organization={e.health}",
                     f"/vulnerabilities/trend?organization={e.group}", "/vulnerabilities?decision=all",
                     "/vulnerabilities?decision=dismissed", f"/vulnerabilities/exposed?id={CVE}&decision=all",
                     f"/vulnerabilities/detail?id={CVE}",
                     f"/cis/{e.alpha_app}/vulnerabilities?decision=all"):  # fmt: skip
            assert_no_leak(e, f"GET {path}", await api("GET", path, token=alma))
        reply = await api("GET", "/vulnerabilities/decisions", token=alma)
        assert "zeta secret reason" not in str(reply.body)

    run(oidc(database), scenario, FakeIssuer([key]))
    # The policies, not only the API.
    found = rows(database, """select policyname, cmd from pg_policies
                              where schemaname = 'vuln' and tablename = 'decision' order by 1""")  # fmt: skip
    assert found == [("decision_add", "INSERT"), ("decision_read", "SELECT"), ("decision_revoke", "UPDATE")]
    assert scalar(database, "select relrowsecurity from pg_class where oid = 'vuln.decision'::regclass") is True
    assert scalar(database, "select has_table_privilege('cairn_scoped', 'vuln.decision', 'DELETE')") is False
    assert scalar(database, "select has_column_privilege('cairn_scoped', 'vuln.decision', 'note', 'UPDATE')") is False
    with psycopg.connect(database) as conn:
        conn.execute(b"set local role cairn_scoped")
        assert conn.execute(b"select count(*) from vuln.decision").fetchone() == (0,)  # no scope, no rows
        assert conn.execute(b"select count(*) from vuln.current_decision").fetchone() == (0,)
        assert conn.execute(b"select count(*) from vuln.exposure_daily").fetchone() == (0,)
    options = scalar(database, "select reloptions::text from pg_class where oid = 'vuln.current_decision'::regclass")
    assert "security_invoker=true" in str(options)


# --- The daily counts: decided pairs apart, at the end of the day ---------------------------------------------------


def test_the_snapshot_counts_a_decision_in_force_at_the_end_of_the_day(database: str) -> None:
    import_all(database)

    async def scenario(api: Api) -> str:
        org = await new_org(api, "Retail")
        app = await new_ci(api, "application", "shop-app", org)
        await upload(api, app, log4j_bom("2.14.1"))
        await process(database)
        return app

    app = run(open_mode(database), scenario)
    with psycopg.connect(database) as conn:
        # Opened 3 days ago; decided not affected 2 days ago; revoked yesterday.
        conn.execute(b"update vuln.exposure set opened_at = now() - interval '3 days'")
        conn.execute(
            b"""
            insert into vuln.decision (vuln_id, ci_id, org_id, status, justification, note, decided_by, decided_at,
                                       revoked_by, revoked_at)
            select v.id, c.id, c.org_id, 'not_affected', 'code_not_present', 'n', 't', now() - interval '2 days',
                   't', now() - interval '1 day'
            from vuln.vulnerability v, cmdb.ci c where v.code = %s and c.id = %s""",
            (CVE, app),
        )
        for back in (3, 2, 1, 0):
            conn.execute(b"select vuln.snapshot(((now() at time zone 'UTC') - make_interval(days => %s))::date)",
                         (back,))  # fmt: skip

    def day(back: int) -> tuple[int, int]:
        found = rows(database, """
            select coalesce(sum(open_pairs), 0)::int, coalesce(sum(dismissed), 0)::int from vuln.exposure_daily
            where day = ((now() at time zone 'UTC') - make_interval(days => %s))::date""", back)  # fmt: skip
        return (int(str(found[0][0])), int(str(found[0][1])))

    total = day(3)[0]
    assert total >= 1
    # Decided 2 days ago (counted at the end of that day), revoked yesterday (counted again from then).
    assert day(2) == (total - 1, 1)
    assert day(1) == (total, 0) and day(0) == (total, 0)

    async def trend(api: Api) -> dict[str, object]:
        return ok(await api("GET", "/vulnerabilities/trend?days=7"))

    found = run(open_mode(database), trend)
    days = [as_dict(d) for d in found["days"]]  # type: ignore[union-attr]
    assert [d["open"] for d in days] == [total, total - 1, total, total]
    assert sum(int(str(d["opened"])) for d in days) == total


# --- From the review of step 6: one unit's CPE no longer changes the matches of another --------------------------


def test_the_cpe_of_one_sbom_matches_only_the_items_of_that_list(database: str, tmp_path: Path) -> None:
    with psycopg.connect(database) as conn:
        conn.execute(b"update vuln.feed set enabled = true where code = 'nvd'")
    import_nvd(database, nvd_mirror(tmp_path))

    async def scenario(api: Api) -> None:
        org_a = await new_org(api, "Unit A")
        org_b = await new_org(api, "Unit B")
        app_a = await new_ci(api, "application", "portal-a", org_a)
        app_b = await new_ci(api, "application", "portal-b", org_b)
        # Unit A gives log4j-core a wrong CPE name (Apache HTTP Server 2.4.49) first; unit B gives none.
        await upload(api, app_a, bom([comp("log4j-core", f"{LOG4J}@2.14.1", "2.14.1", cpe=HTTPD_2_4_49)]))
        await upload(api, app_b, bom([comp("log4j-core", f"{LOG4J}@2.14.1", "2.14.1")]))
        await process(database)
        found_a = by_code(await vulns(api, app_a))
        assert "CVE-2021-41773" in found_a  # unit A's own list says so: matched by CPE, less exact
        assert found_a["CVE-2021-41773"]["exact"] is False
        reason = as_dict(found_a["CVE-2021-41773"]["reasons"][0])  # type: ignore[index]
        assert (reason["purl"], reason["version"], reason["feed"]) == ("pkg:cpe/apache/http_server", "2.4.49", "nvd")
        # Unit B: no match by the CPE name unit A gave.
        assert "CVE-2021-41773" not in by_code(await vulns(api, app_b))
        assert by_code(await vulns(api, app_b)).keys().isdisjoint(found_a.keys())

        # Unit A uploads the right CPE name: its HTTP Server exposure closes, Log4Shell of NVD opens.
        await upload(api, app_a, bom([comp("log4j-core", f"{LOG4J}@2.14.1", "2.14.1",
                                           cpe="cpe:2.3:a:apache:log4j:2.14.1:*:*:*:*:*:*:*")]))  # fmt: skip
        await process(database)
        found_a = by_code(await vulns(api, app_a))
        assert "CVE-2021-41773" not in found_a and CVE in found_a
        assert periods(database, app_a, "CVE-2021-41773") == [(False, "removed")]
        # Unit B still has no match by CPE; the full check finds nothing to change.
        assert CVE not in by_code(await vulns(api, app_b))
        with psycopg.connect(database) as conn:
            conn.execute(b"select vuln.start_match()")
            full = as_dict(conn.execute(b"select vuln.run_match(true)").fetchone()[0])  # type: ignore[index]
        assert (full["versions_changed"], full["opened"], full["closed"], full["updated"]) == (0, 0, 0, 0)

    run(open_mode(database), scenario)


# --- From the review of step 7: a direct write as a scoped caller gets the rules of vuln.decide -----------------------


def as_scoped(conn: psycopg.Connection[tuple[object, ...]], roles: str, subject: str) -> None:
    conn.execute(b"select rights.set_caller(%s::text[], %s)", (roles, subject))


def test_a_scoped_caller_writing_decisions_directly_gets_the_rules_of_decide(database: str, key: TestKey) -> None:
    e = build(database)
    import_all(database)
    root = user(key, "root", "admin")
    alma = user(key, "alma", "product-owner")

    async def scenario(api: Api) -> int:
        for ci in (e.alpha_app, e.zeta_app):
            await upload(api, ci, log4j_bom("2.14.1"), root)
        await process(database)
        made = ok_list(await decide(api, {"id": CVE, "ci_ids": [e.alpha_app], "status": "confirmed",
                                          "note": "Seen."}, alma), 201)  # fmt: skip
        return int(str(made[0]["id"]))

    first = run(oidc(database), scenario, FakeIssuer([key]))
    insert = b"""
        insert into vuln.decision (vuln_id, ci_id, org_id, status, justification, note, expires_at, decided_by,
                                   decided_at, revoked_by, revoked_at)
        select v.id, %s, %s, 'not_affected', 'code_not_present', 'n', null, 'zelda', now() + interval '300 days',
               null, null
        from vuln.vulnerability v where v.code = %s
        returning decided_by, decided_at = now(), org_id"""
    # Who and when are the caller and now, whatever the row says.
    with psycopg.connect(database) as conn:
        as_scoped(conn, "{product-owner}", "sub-alma")
        row = conn.execute(insert, (e.alpha_app, e.retail, CVE)).fetchone()
        assert row is not None and row[0] != "zelda" and row[1] is True
        conn.rollback()
    # An item of another unit, under the caller's own organization: refused; so is an organization the item is not in.
    for ci, org in ((e.zeta_app, e.retail), (e.alpha_app, e.health), (e.zeta_app, e.health)):
        with psycopg.connect(database) as conn:
            as_scoped(conn, "{product-owner}", "sub-alma")
            with pytest.raises(psycopg.Error):
                conn.execute(insert, (ci, org, CVE))
    # A read-only role: refused.
    with psycopg.connect(database) as conn:
        as_scoped(conn, "{risk-manager}", "sub-olga")
        with pytest.raises(psycopg.Error):
            conn.execute(insert, (e.alpha_app, e.retail, CVE))
    # A revocation names the caller and now, never another person or another time; and only once.
    with psycopg.connect(database) as conn:
        as_scoped(conn, "{product-owner}", "sub-alma")
        row = conn.execute(
            b"""update vuln.decision set revoked_by = 'zelda', revoked_at = decided_at where id = %s
                returning revoked_by, revoked_at = now()""",
            (first,),
        ).fetchone()
        assert row is not None and row[0] != "zelda" and row[1] is True
        conn.commit()
        as_scoped(conn, "{product-owner}", "sub-alma")
        with pytest.raises(psycopg.Error) as caught:
            conn.execute(b"update vuln.decision set revoked_by = 'x', revoked_at = now() where id = %s", (first,))
        assert caught.value.sqlstate == "CMD01"
    assert scalar(database, "select count(*) from vuln.decision") == 1


def test_a_scoped_caller_adds_only_a_package_that_is_what_its_purl_says(database: str, key: TestKey) -> None:
    build(database)
    add = b"insert into vuln.package (ecosystem, namespace, name, purl_base, scheme, cpe_vendor, cpe_product) "
    add += b"values (%s, %s, %s, %s, %s, %s, %s) returning cpe_vendor, cpe_product"
    # Another identity than its purl_base: the CPE name apache:log4j of every unit would match nothing.
    for wrong in (
        ("cpe", "evil", "nothing", "pkg:cpe/apache/log4j", "generic", None, None),
        ("maven", "g", "other", "pkg:maven/org.apache.logging.log4j/log4j-core", "maven", None, None),
        ("maven", "org.apache.logging.log4j", "log4j-core", "pkg:maven/org.apache.logging.log4j/log4j-core",
         "generic", None, None),
    ):  # fmt: skip
        with psycopg.connect(database) as conn:
            as_scoped(conn, "{product-owner}", "sub-alma")
            with pytest.raises(psycopg.Error) as caught:
                conn.execute(add, wrong)
            assert caught.value.sqlstate == "CMD01"
    with psycopg.connect(database) as conn:
        as_scoped(conn, "{product-owner}", "sub-alma")
        # A CPE product of its own is not kept; a package of the ecosystem cpe has the one of its identity.
        assert conn.execute(add, ("maven", "g", "a", "pkg:maven/g/a", "maven", "apache", "log4j")).fetchone() == (
            None,
            None,
        )
        assert conn.execute(add, ("cpe", "apache", "http_server", "pkg:cpe/apache/http_server", "generic", "x",
                                  "y")).fetchone() == ("apache", "http_server")  # fmt: skip
        # A package of the ecosystem cpe without a vendor has none, and is never given one.
        assert conn.execute(add, ("cpe", "", "foo", "pkg:cpe/foo", "generic", None, None)).fetchone() == (None, None)
        changed = conn.execute(b"""update vuln.package set cpe_vendor = 'apache', cpe_product = 'log4j'
                                   where purl_base = 'pkg:cpe/foo' returning id""").fetchall()
        assert changed == []

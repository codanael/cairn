"""The CVE page at the scale of the design (phase 5 step 5, ADR 0043), on the generated data of step 4
(tests/test_vuln_match_scale.py: 2,000 hosts, 100,000 installs of 50,000 versions, 2 million ranges, about 200,000
open exposures), with a graph on top: 500 application instances run on the first 500 hosts, and 100 business services
(of every criticality) depend on 5 instances each.

Then: the reach of the 2,000 exposed items (the nightly job, in batches), the ranked list as the owner and as a scoped
caller (with and without the organization filter), the CVE page and its exposed items for the vulnerability with the
most items. Set CAIRN_VULN_PAGE_EXPLAIN to a file name to keep the times and the plans (auto_explain).
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import os
import time
from pathlib import Path
from typing import Any

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    pytest.importorskip("psycopg")

import psycopg

from cairn import migrate
from test_vuln_match_scale import FILLER, SETUP

# Timed against limits: under pytest-xdist the scale tests share one worker, so they never compete with each other.
pytestmark = pytest.mark.xdist_group("scale")

# Seconds. Generous: see the times in the pull request and in docs/data-access.md.
LIMITS = {"reach": 600.0, "list": 5.0, "list_scoped": 5.0, "list_org": 5.0, "detail": 5.0, "exposed": 5.0}

GRAPH = """
select cmdb.begin_change('scale', 'vuln page scale test');
insert into cmdb.ci (class_id, name, lifecycle, attrs)
select k.id, 'gen-inst-' || to_char(i, 'FM0000'), 'active', '{"ha_mode": "none"}'::jsonb
from cmdb.ci_class k cross join generate_series(0, 499) i where k.code = 'application_instance';
insert into cmdb.ci (class_id, name, lifecycle, attrs, criticality)
select k.id, 'gen-svc-' || to_char(s, 'FM000'), 'active', '{}'::jsonb,
       (array['critical', 'high', 'medium', 'low'])[s % 4 + 1]
from cmdb.ci_class k cross join generate_series(0, 99) s where k.code = 'business_service';
insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id)
select t.id, i.id, h.id
from cmdb.rel_type t
join cmdb.ci i on i.name like 'gen-inst-%'
join cmdb.ci h on h.name = 'gen-host-' || substr(i.name, 10)
where t.code = 'runs_on';
insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id)
select t.id, s.id, i.id
from cmdb.rel_type t
join cmdb.ci s on s.name like 'gen-svc-%'
join cmdb.ci i on i.name like 'gen-inst-%' and substr(i.name, 10)::int / 5 = substr(s.name, 9)::int
where t.code = 'depends_on';
"""


def test_the_ranked_list_and_the_cve_page_answer_within_the_limits(postgres: Postgres) -> None:
    name = f"vuln_page_scale_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    for sql in (SETUP, FILLER, GRAPH):
        with psycopg.connect(url) as conn:
            conn.execute(sql.encode())  # constant SQL: several statements, no parameter
    with psycopg.connect(url) as conn:
        conn.execute(b"select vuln.run_match(true)")
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(b"analyze")
        row = conn.execute(b"select count(*) from vuln.exposure where closed_at is null").fetchone()
        org = conn.execute(b"select org_id from cmdb.ci where name = 'gen-host-0000'").fetchone()
    assert row is not None and row[0] >= 150_000 and org is not None

    explain = os.environ.get("CAIRN_VULN_PAGE_EXPLAIN")
    notes: list[str] = []
    times: dict[str, float] = {}

    def timed(step: str, sql: bytes, params: tuple[object, ...] = (), scoped: bool = False) -> object:
        with psycopg.connect(url) as conn:
            if explain:
                conn.add_notice_handler(lambda d: notes.append(f"[{step}] {d.message_primary or ''}"))
                conn.execute(b"load 'auto_explain'")
                conn.execute(b"set auto_explain.log_min_duration = 50")
                conn.execute(b"set auto_explain.log_nested_statements = on")
                conn.execute(b"set auto_explain.log_analyze = on")
                conn.execute(b"set auto_explain.log_buffers = on")
                conn.execute(b"set auto_explain.log_level = notice")
            if scoped:
                conn.execute(b"select set_config('cairn.read_orgs', %s, true)", ("{" + str(org[0]) + "}",))
                conn.execute(b"set local role cairn_scoped")
            start = time.perf_counter()
            found = conn.execute(sql, params).fetchone()
            times[step] = time.perf_counter() - start
        assert found is not None
        return found[0]

    # The nightly job: every exposed item, in batches of 200 (one transaction each).
    with psycopg.connect(url) as conn:
        began = conn.execute(b"select now()").fetchone()
    assert began is not None
    start = time.perf_counter()
    computed = 0
    while True:
        with psycopg.connect(url) as conn:
            got = conn.execute(b"select vuln.refresh_reach(%s, 200)", (began[0],)).fetchone()
        assert got is not None
        if got[0] == 0:
            break
        computed += got[0]
    times["reach"] = time.perf_counter() - start
    assert computed == 2_000
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(b"analyze vuln.ci_reach")

    page = timed("list", b"select vuln.vulnerabilities_json(null, null, false, null, null, 'all', null, 50, 0)")
    assert isinstance(page, dict) and page["total"] >= 10_000 and len(page["items"]) == 50
    top = page["items"][0]
    # The hosts under the critical services rank first.
    assert top["reach_criticality"] == "critical" and top["service_criticality"] == "critical"
    every = b"select vuln.vulnerabilities_json(null, null, false, null, null, 'all', null, 50, 0)"
    scoped = timed("list_scoped", every, scoped=True)
    assert isinstance(scoped, dict) and scoped["total"] == page["total"]
    timed("list_org", b"select vuln.vulnerabilities_json(%s, null, false, 'high', null, 'all', null, 50, 0)",
          ([org[0]],), scoped=True)  # fmt: skip
    code = top["code"]
    detail = timed("detail", b"select vuln.vulnerability_detail_json(%s, null)", (code,), scoped=True)
    assert isinstance(detail, dict) and detail["services_total"] >= 1
    exposed = timed("exposed", b"select vuln.vulnerability_exposed_json(%s, null, null, 'all', 50, 0)", (code,),
                    scoped=True)  # fmt: skip
    assert isinstance(exposed, dict) and exposed["total"] >= 1

    # Review of U14: the filters of the triage list lowered the estimate of the open exposures, and the plan of the
    # default list joined the 200,000 exposures to their items by one index scan each (0.28 s -> 0.45 s).
    for label, as_scoped in (("owner", False), ("scoped", True)):
        joins = _item_joins_of_the_open_exposures(url, every, org[0] if as_scoped else None)
        assert joins and "Nested Loop" not in joins, (label, joins)

    if explain:
        lines = [f"{k}: {v:.3f} s" for k, v in times.items()]
        Path(explain).write_text("\n".join(lines) + "\n\n" + "\n\n".join(notes), encoding="utf-8")
    for step, limit in LIMITS.items():
        assert times[step] < limit, (step, times)


def _item_joins_of_the_open_exposures(url: str, sql: bytes, org: object) -> list[str]:
    """The joins of the step `by_vuln` of vuln.vulnerabilities_json (its estimated plan, by auto_explain) that read
    the items (the step `item`, about 3,000 of them, or cmdb.ci) below them. Since migration 0090 the exposures are
    joined to `item` by a hash join; one index scan per exposure is the plan this test refuses."""
    notes: list[str] = []
    with psycopg.connect(url) as conn:
        conn.add_notice_handler(lambda d: notes.append(d.message_primary or ""))
        conn.execute(b"load 'auto_explain'")
        for setting in (b"log_min_duration = 0", b"log_nested_statements = on", b"log_format = json",
                        b"log_level = notice"):  # fmt: skip
            conn.execute(b"set auto_explain." + setting)
        if org is not None:
            conn.execute(b"select set_config('cairn.read_orgs', %s, true)", ("{" + str(org) + "}",))
            conn.execute(b"set local role cairn_scoped")
        conn.execute(sql)
    plans = [json.loads(n[n.index("{") :]) for n in notes if "item as materialized" in n]
    assert len(plans) == 1, notes

    def nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
        return [node, *(n for child in node.get("Plans", []) for n in nodes(child))]

    def reads_items(node: dict[str, Any]) -> bool:
        return any(n.get("Relation Name") == "ci" or n.get("CTE Name") == "item" for n in nodes(node))

    steps = [n for n in nodes(plans[0]["Plan"]) if n.get("Subplan Name") == "CTE by_vuln"]
    assert len(steps) == 1, plans
    joins = [n for n in nodes(steps[0]) if n["Node Type"] in ("Hash Join", "Merge Join", "Nested Loop")]
    return [str(n["Node Type"]) for n in joins if reads_items(n)]

"""Matching and exposures at the scale of the design (phase 5 step 4, ADR 0042): 2,000 hosts with 100,000 installs of
50,000 distinct versions, and 2 million ranges of feeds, are matched and their exposures opened within the time limits.

The data is built with `generate_series`, no random values:
- 5,000 Maven packages with 10 versions each (50,000 versions), 2,000 servers with one software list of 50 packages
  each (100,000 installs);
- 20,000 advisories on the packages of the estate (4 per package, 5 ranges each: every other minor version is
  affected), and 180,000 advisories on 18,000 packages the estate does not have, with 11 ranges each: 2 million
  ranges in all. The ranges of the other packages are written with the keys of their bounds, without the triggers.

Then: the full match (versions and exposures), the same full match again (the weekly check: nothing changes), a new
SBOM on one host and the match of that change, the daily snapshot, and the vulnerabilities of one item. Set
CAIRN_VULN_MATCH_EXPLAIN to a file name to keep the times and the plans of the slow statements (auto_explain).
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import os
import time
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    pytest.importorskip("psycopg")

import psycopg

from cairn import migrate

# Timed against limits: under pytest-xdist the scale tests share one worker, so they never compete with each other.
pytestmark = pytest.mark.xdist_group("scale")

# Seconds. Generous: a developer machine with PostgreSQL 16 takes about 9, 5, 0.1, 0.5 and 0.1 seconds.
LIMITS = {"full": 300.0, "check": 300.0, "change": 60.0, "snapshot": 60.0, "read": 5.0}

SETUP = """
select cmdb.begin_change('scale', 'vuln match scale test');
insert into cmdb.ci (class_id, name, lifecycle, attrs)
select k.id, 'gen-host-' || to_char(h, 'FM0000'), 'active', '{}'::jsonb
from cmdb.ci_class k cross join generate_series(0, 1999) h where k.code = 'server';

insert into vuln.package (ecosystem, namespace, name, distro, purl_base, scheme)
select 'maven', 'com.example.gen', 'lib-' || p, '', 'pkg:maven/com.example.gen/lib-' || p, 'maven'
from generate_series(0, 4999) p;
insert into vuln.package_version (package_id, version, key_rev)
select x.id, '1.' || v, 0 from vuln.package x cross join generate_series(0, 9) v;

-- The lists: one per host, 50 packages each, in the version (host + item) mod 10.
create temp table gen_upload as select recon.add_upload('sbom-upload', 'sbom', 'scale', '{}'::jsonb) as up;
insert into vuln.software_list (source_id, record_id, run_id, kind, subject_ci_id, org_id, doc_hash, item_count,
                                unidentified_count, received_by)
select (u.up ->> 'source_id')::smallint, (u.up ->> 'record_id')::bigint, (u.up ->> 'run_id')::bigint, 'sbom', c.id,
       c.org_id, sha256(convert_to(c.name, 'UTF8')), 50, 0, 'scale'
from cmdb.ci c cross join gen_upload u where c.name like 'gen-host-%';
insert into vuln.software_item (list_id, item_key, package_id, package_version_id)
select l.id, 'v' || v.id, p.id, v.id
from vuln.software_list l
join cmdb.ci c on c.id = l.subject_ci_id
cross join lateral (select substr(c.name, 10)::int as h) n
cross join generate_series(0, 49) j
join vuln.package p on p.name = 'lib-' || ((n.h * 7 + j * 101) % 5000)
join vuln.package_version v on v.package_id = p.id and v.version = '1.' || ((n.h + j) % 10);
insert into vuln.list_ci (list_id, ci_id, org_id, via)
select l.id, l.subject_ci_id, l.org_id, 'subject' from vuln.software_list l;

-- The feed: 200,000 vulnerabilities; the documents and statements of the 20,000 that name packages of the estate.
insert into vuln.vulnerability (code, severity, cvss_score)
select 'CVE-2090-' || lpad(n::text, 6, '0'), (array['critical', 'high', 'medium', 'low'])[n % 4 + 1], 5.0
from generate_series(1, 200000) n;
insert into vuln.feed_doc (feed, doc_key, hash, vuln_ids)
select 'osv-maven', 'GEN-' || n, sha256(convert_to(n::text, 'UTF8')), array[v.id]
from generate_series(1, 20000) n join vuln.vulnerability v on v.code = 'CVE-2090-' || lpad(n::text, 6, '0');
insert into vuln.affected (vuln_id, feed, doc_key, entry_no, ecosystem, namespace, name, scheme)
select v.id, 'osv-maven', 'GEN-' || n, 1, 'maven', 'com.example.gen', 'lib-' || ((n - 1) / 4), 'maven'
from generate_series(1, 20000) n join vuln.vulnerability v on v.code = 'CVE-2090-' || lpad(n::text, 6, '0');
insert into vuln.affected_range (affected_id, scheme, introduced, fixed, key_rev, readable)
select a.id, 'maven', '1.' || (r * 2), '1.' || (r * 2 + 1), 0, false
from vuln.affected a cross join generate_series(0, 4) r;
"""

# The statements of packages the estate does not have, without the triggers (keys from a small table of bounds).
FILLER = """
set local session_replication_role = replica;
insert into vuln.affected (vuln_id, feed, doc_key, entry_no, ecosystem, namespace, name, scheme)
select v.id, 'osv-maven', 'FILL-' || n, 1, 'maven', 'com.example.other', 'other-' || (n % 18000), 'maven'
from generate_series(20001, 200000) n join vuln.vulnerability v on v.code = 'CVE-2090-' || lpad(n::text, 6, '0');
create temp table gen_bound as
select b, '1.' || b as version, vuln.version_key('maven', '1.' || b) as key from generate_series(0, 20) b;
insert into vuln.affected_range (affected_id, scheme, introduced, fixed, introduced_key, fixed_key, key_rev, readable)
select a.id, 'maven', lo.version, hi.version, lo.key, hi.key, 1, true
from vuln.affected a
cross join generate_series(0, 10) r
join gen_bound lo on lo.b = r * 2 % 20
join gen_bound hi on hi.b = r * 2 % 20 + 1
where a.doc_key like 'FILL-%';
"""


def test_100k_installs_and_2m_ranges_are_matched_within_the_limits(postgres: Postgres) -> None:
    name = f"vuln_match_scale_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    with psycopg.connect(url) as conn:
        conn.execute(SETUP.encode())  # constant SQL: several statements, no parameter
    with psycopg.connect(url) as conn:
        conn.execute(FILLER.encode())
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(b"analyze")
        counts = conn.execute(b"""
            select (select count(*) from vuln.package_version), (select count(*) from vuln.software_item),
                   (select count(*) from vuln.affected_range)""").fetchone()  # fmt: skip
    assert counts is not None and counts[0] == 50_000 and counts[1] == 100_000 and counts[2] >= 2_000_000

    explain = os.environ.get("CAIRN_VULN_MATCH_EXPLAIN")
    notes: list[str] = []
    times: dict[str, float] = {}
    results: dict[str, object] = {}

    def timed(step: str, sql: bytes, params: tuple[object, ...] = (), setup: bytes | None = None) -> object:
        with psycopg.connect(url) as conn:
            if explain:
                conn.add_notice_handler(lambda d: notes.append(f"[{step}] {d.message_primary or ''}"))
                conn.execute(b"load 'auto_explain'")
                conn.execute(b"set auto_explain.log_min_duration = 1000")
                conn.execute(b"set auto_explain.log_nested_statements = on")
                conn.execute(b"set auto_explain.log_analyze = on")
                conn.execute(b"set auto_explain.log_level = notice")
            if setup:
                conn.execute(setup)
            start = time.perf_counter()
            row = conn.execute(sql, params).fetchone()
            times[step] = time.perf_counter() - start
        assert row is not None
        results[step] = row[0]
        return row[0]

    full = timed("full", b"select vuln.run_match(true)")
    assert isinstance(full, dict)
    # Half of the versions are in a range of the 4 advisories of their package: about 200,000 exposures.
    assert full["opened"] >= 150_000 and full["items"] == 2_000
    check = timed("check", b"select vuln.run_match(true)")
    assert isinstance(check, dict)
    assert (check["versions_changed"], check["opened"], check["closed"], check["updated"]) == (0, 0, 0, 0)

    # A new SBOM on one host (a new version of one package, the others the same), then the match of that change.
    with psycopg.connect(url) as conn:
        host = conn.execute(b"select id from cmdb.ci where name = 'gen-host-0001'").fetchone()
        assert host is not None
        components = [{"type": "library", "name": f"lib-{(7 + j * 101) % 5000}",
                       "purl": f"pkg:maven/com.example.gen/lib-{(7 + j * 101) % 5000}@1.{(1 + j) % 10}"}
                      for j in range(50)]  # fmt: skip
        components[0]["purl"] = "pkg:maven/com.example.gen/lib-7@1.2"  # 1.1 before: not affected, 1.2 is
        doc = {"bomFormat": "CycloneDX", "specVersion": "1.6", "components": components}
        conn.execute(b"select cmdb.begin_change('scale', 'new sbom')")
        conn.execute(b"select vuln.upload_sbom(%s, %s::jsonb)", (host[0], json.dumps(doc)))
    change = timed("change", b"select vuln.run_match(false)", setup=b"select vuln.start_match()")
    assert isinstance(change, dict)
    assert change["items"] >= 1 and change["opened"] + change["closed"] >= 1

    timed("snapshot", b"select vuln.snapshot(current_date)")
    timed("read", b"select vuln.ci_vulnerabilities_json(%s, true, 'open', 100, 0)", (host[0],))
    if explain:
        lines = [f"{k}: {v:.1f} s" for k, v in times.items()] + [f"{k}: {v}" for k, v in results.items() if k != "read"]
        Path(explain).write_text("\n".join(lines) + "\n\n" + "\n\n".join(notes), encoding="utf-8")
    for step, limit in LIMITS.items():
        assert times[step] < limit, (step, times)

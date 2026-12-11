"""Reconciliation, step 2: 100,000 records are mapped, matched and planned within the time limits (ADR 0029).

The large seed (about 5,000 items, docs/data-access.md) is loaded, then one run of 100,000 generated records (built
with `generate_series`, no random values): 400 servers by serial number, 2,100 virtual machines by host name, and
97,500 new virtual machines with an SMBIOS UUID, a host name and a CPU count given as text. Each step runs as the
source (its roles and subject, as the job does), in its own transaction. Set CAIRN_RECON_EXPLAIN to a file name to keep
the plans of the slow statements (auto_explain) and the times.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import os
import time
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    pytest.importorskip("psycopg")

import psycopg

from cairn import demo, migrate

# Timed against limits: under pytest-xdist the scale tests share one worker, so they never compete with each other.
pytestmark = pytest.mark.xdist_group("scale")

RECORDS = 100_000
# Seconds per step.
LIMITS = {"prepare": 30.0, "match": 30.0, "plan": 30.0}

SETUP = """
insert into recon.source (code, label, kind, org_id, subject)
select 'scale', 'Scale test', 'push', o.id, 'sub-scale' from party.organization_info o
where o.name = (select o2.name from party.organization_info o2 join cmdb.ci c on c.org_id = o2.id
                where c.name = 'demo-big-vm-0001');
insert into recon.run (source_id, state, is_full, record_types, run_as_subject, run_as_roles, started_by, loaded_at)
select id, 'loaded', true, '{host}', 'sub-scale', '{importer}', 'test', now() from recon.source where code = 'scale';
insert into recon.source_record (source_id, record_type, external_key, payload, payload_hash, first_seen_run,
                                 last_seen_run, last_changed_run)
select s.id, 'host', 'h-' || n, p.payload, sha256(convert_to(p.payload::text, 'UTF8')), r.id, r.id, r.id
from recon.source s
join recon.run r on r.source_id = s.id
cross join generate_series(1, RECORDS) as n
cross join lateral (select case
    when n <= 400 then jsonb_build_object(
        'class', 'server', 'name', 'demo-big-srv-' || to_char(n, 'FM0000'),
        'identifiers', jsonb_build_object('serial_number', 'DBSN' || to_char(n, 'FM000000')))
    when n <= 2500 then jsonb_build_object(
        'class', 'virtual_machine', 'name', 'demo-big-vm-' || to_char(n - 400, 'FM0000'),
        'identifiers', jsonb_build_object('hostname', 'demo-big-vm-' || to_char(n - 400, 'FM0000') || '.demo.example'))
    else jsonb_build_object(
        'class', 'virtual_machine', 'name', 'gen-vm-' || n, 'attrs', jsonb_build_object('cpu_count', '4'),
        'identifiers', jsonb_build_object(
            'smbios_uuid', '00000000-0000-4000-8000-' || lpad(to_hex(n), 12, '0'),
            'hostname', 'gen-vm-' || n || '.scale.example'))
    end as payload) p
where s.code = 'scale';
-- Cairn's own field names, and the source may create items.
insert into recon.source_mapping (source_id, record_type, target, may_create, version)
select id, 'host', 'identity', true, nextval('recon.mapping_version_seq') from recon.source where code = 'scale';
analyze recon.source_record;
"""


def test_100k_records_are_prepared_matched_and_planned_within_the_limits(postgres: Postgres) -> None:
    name = f"recon_scale_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    assert demo.load(url, large=True) >= 5_000
    with psycopg.connect(url) as conn:
        conn.execute(SETUP.replace("RECORDS", str(RECORDS)).encode())  # constant SQL: several statements, no parameter
        rid = conn.execute(
            b"select id from recon.run where source_id = (select id from recon.source where code = 'scale')"
        ).fetchone()
    assert rid is not None
    explain = os.environ.get("CAIRN_RECON_EXPLAIN")
    notes: list[str] = []
    times: dict[str, float] = {}
    for step in ("prepare", "match", "plan"):
        with psycopg.connect(url) as conn:
            if explain:
                conn.add_notice_handler(lambda d: notes.append(d.message_primary or ""))
                conn.execute(b"load 'auto_explain'")
                conn.execute(b"set auto_explain.log_min_duration = 1000")
                conn.execute(b"set auto_explain.log_nested_statements = on")
                conn.execute(b"set auto_explain.log_analyze = on")
                conn.execute(b"set auto_explain.log_level = notice")
            conn.execute(b"select rights.set_caller(array['importer'], 'sub-scale')")
            start = time.perf_counter()
            done = conn.execute(f"select recon.{step}_run(%s)".encode(), rid).fetchone()  # noqa: S608 (a constant)
            times[step] = time.perf_counter() - start
            assert done is not None
    if explain:
        lines = [f"{k}: {v:.1f} s" for k, v in times.items()]
        Path(explain).write_text("\n".join(lines) + "\n\n" + "\n\n".join(notes), encoding="utf-8")
    with psycopg.connect(url) as conn:
        state, counts = conn.execute(b"select state, counts from recon.run where id = %s", rid).fetchone() or (0, 0)
    assert state == "planned"
    assert isinstance(counts, dict)
    assert counts["records"] == RECORDS and counts["processed"] == RECORDS
    # The 400 servers match by serial number; most of the 97,500 new machines are planned as creates.
    assert counts["update"] + counts["unchanged"] + counts["review"] >= 400
    assert counts["create"] >= 97_000
    for step, limit in LIMITS.items():
        assert times[step] < limit, (step, times)

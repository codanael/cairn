"""The showcase part of the demo estate (`python -m cairn.demo --showcase`, the demo data Job of the Helm chart).

The tests load it into a fresh database, as the Job does after the migrations, and check that every feature it
promises has data: items of the class packs, sync runs in each state, CVE exposures ranked by business impact
(Log4Shell first), decisions, licences, record links, saved searches, a deleted item. Then they load it again and
check that nothing is added twice.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import time

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool", "opentelemetry.sdk"):
        pytest.importorskip(_module)

import psycopg

from cairn import demo, migrate

# Counts that a second load must not change.
TOTALS = {
    "items": "select count(*) from cmdb.ci",
    "relationships": "select count(*) from cmdb.ci_rel",
    "identifiers": "select count(*) from cmdb.ci_identifier",
    "contacts": "select count(*) from party.ci_contact",
    "sources": "select count(*) from recon.source",
    "runs": "select count(*) from recon.run",
    "records": "select count(*) from recon.source_record",
    "record links": "select count(*) from recon.record_link",
    "winner rules": "select count(*) from recon.recon_rule",
    "software lists": "select count(*) from vuln.software_list",
    "exposures": "select count(*) from vuln.exposure",
    "decisions": "select count(*) from vuln.decision",
    "saved searches": "select count(*) from reporting.saved_query",
    "transitions": "select count(*) from metamodel.lifecycle_transition",
    "feed imports with files": "select count(*) from vuln.feed_import where files_applied > 0",
}


def _rows(url: str, sql: str, *params: object) -> list[tuple[object, ...]]:
    with psycopg.connect(url) as conn:
        return conn.execute(sql.encode(), params or None).fetchall()


def _scalar(url: str, sql: str, *params: object) -> object:
    rows = _rows(url, sql, *params)
    assert rows, sql
    return rows[0][0]


@pytest.fixture(scope="module")
def showcase(postgres: Postgres) -> str:
    """A fresh database with every migration and the demo estate with its showcase, loaded as the Job does."""
    name = f"showcase_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    assert demo.load(url, showcase=True) > 80
    return url


def test_every_name_is_fictional(showcase: str) -> None:
    assert _scalar(showcase, "select count(*) from cmdb.ci where name not like 'demo-%'") == 0
    people = _rows(showcase, "select email from party.party where kind = 'person' and email is not null")
    assert people and all(str(email).endswith(".invalid") for (email,) in people)


def test_items_of_the_class_packs_and_every_lifecycle_state(showcase: str) -> None:
    classes = {str(c) for (c,) in _rows(showcase, "select distinct k.code from cmdb.ci c join cmdb.ci_class k"
                                                  " on k.id = c.class_id")}  # fmt: skip
    for code in ("site", "rack", "pdu", "network_switch", "subnet", "ip_address", "storage_array", "file_share",
                 "container_platform", "openshift_workload", "component", "api", "database_schema",
                 "software_licence", "pc", "ci_group"):  # fmt: skip
        assert code in classes, code
    states = {str(s) for (s,) in _rows(showcase, "select distinct lifecycle from cmdb.ci where deleted_at is null")}
    assert {"planned", "ordered", "in_stock", "active", "maintenance", "retired", "disposed"} <= states
    assert _scalar(showcase, "select count(*) from cmdb.rack_unit") >= 10
    assert _scalar(showcase, "select count(*) from cmdb.ci where name = 'demo-vm-legacy-01'"
                             " and deleted_at is not null") == 1  # fmt: skip
    # The servers follow the allowed transitions: a retired server cannot come back to active.
    with psycopg.connect(showcase) as conn, pytest.raises(psycopg.Error, match="lifecycle"):
        conn.execute(b"select cmdb.begin_change('test', 'Try a transition', gen_random_uuid(), null)")
        conn.execute(b"update cmdb.ci set lifecycle = 'active' where name = 'demo-srv-old-01'")


def test_the_payments_api_has_consumers_of_three_criticalities(showcase: str) -> None:
    found = {str(c) for (c,) in _rows(showcase, """
        select r.attrs->>'criticality' from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id
        where t.code = 'consumes' and r.deleted_at is null""")}  # fmt: skip
    assert {"blocking", "degraded", "optional"} <= found


def test_sync_runs_in_each_state(showcase: str) -> None:
    runs = _rows(
        showcase,
        """
        select s.code, r.state, r.mode, r.stop_reason is not null from recon.run r
        join recon.source s on s.id = r.source_id where s.code like 'demo-%' order by r.id""",
    )
    assert ("demo-virtualization", "done", "auto", False) in runs
    assert ("demo-virtualization", "planned", "review", True) in runs  # waits for approval
    assert ("demo-asset-register", "planned", "auto", True) in runs  # held by the safety stop
    for code in ("demo-endpoint-agent", "demo-directory", "demo-code-hosting"):
        assert (code, "done", "auto", False) in runs, code
    # A VM gone from the inventory, the people of the directory, a record that waits in the review queue.
    assert _scalar(showcase, "select count(*) from recon.source_record where status = 'gone'") >= 1
    assert _scalar(showcase, "select count(*) from party.party where external_id = 'p-1002'"
                             " and manager_id is not null") == 1  # fmt: skip
    assert _scalar(showcase, "select count(*) from recon.source_record where status = 'unmatched'") >= 1
    # Several sources claim the CPU count of a VM: the explain panel has something to explain.
    assert (
        _scalar(
            showcase,
            """
        select count(distinct a.source_id) from recon.ci_attr_claim a join cmdb.ci c on c.id = a.ci_id
        where c.name = 'demo-vm-billing-01' and a.attr = 'attr:cpu_count'""",
        )
        >= 3
    )
    assert _scalar(showcase, "select count(*) from recon.record_link") >= 7


def test_log4shell_reaches_a_critical_business_service(showcase: str) -> None:
    exposed = {str(code): int(str(n)) for code, n in _rows(showcase, """
        select v.code, count(distinct e.ci_id) from vuln.exposure e join vuln.vulnerability v on v.id = e.vuln_id
        where e.closed_at is null group by v.code""")}  # fmt: skip
    for code in ("CVE-2021-44228", "CVE-2021-45046", "CVE-2020-8203", "CVE-2023-32681", "CVE-2023-0286",
                 "CVE-2021-41773"):  # fmt: skip
        assert exposed.get(code, 0) >= 1, code
    critical = _scalar(
        showcase,
        """
        select max(r.crit_rank) from vuln.ci_reach r join cmdb.ci c on c.id = r.ci_id
        where c.name = 'demo-cmp-billing-core'""",
    )
    assert critical == _scalar(showcase, "select max(crit_rank) from vuln.ci_reach")
    assert _scalar(showcase, "select kev_added is not null from vuln.vulnerability where code = 'CVE-2021-44228'")
    assert _scalar(showcase, "select count(*) from vuln.patch") >= 1
    assert _scalar(showcase, "select count(*) from vuln.exposure_daily") >= 1
    statuses = {str(s) for (s,) in _rows(showcase, "select status from vuln.decision where revoked_at is null")}
    assert {"mitigated", "not_affected"} <= statuses
    licences = {str(x) for (x,) in _rows(showcase, "select distinct unnest(licences) from vuln.software_item")}
    assert {"Apache-2.0", "MIT"} <= licences


def test_saved_searches_are_shared_with_everyone(showcase: str) -> None:
    rows = _rows(showcase, "select code, visibility from reporting.saved_query where name like 'Demo: %'")
    assert len(rows) >= 6 and all(v == "everyone" for _, v in rows)


def test_a_second_load_adds_nothing(showcase: str) -> None:
    before = {k: _scalar(showcase, sql) for k, sql in TOTALS.items()}
    assert demo.load(showcase, showcase=True) == 0
    after = {k: _scalar(showcase, sql) for k, sql in TOTALS.items()}
    assert after == before

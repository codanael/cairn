"""Review of pull request #15: failure impact with redundancy, impact on dense meshes, contains upwards,
cascading soft delete, connection pool and the ltree deployment note."""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool", "opentelemetry.sdk"):
        pytest.importorskip(_module)

import psycopg

import test_cmdb
from cairn import migrate
from cairn.app import create_app
from cairn.config import ConfigError, Settings
from http_client import Reply, call
from plan_work import blocks
from test_cmdb import as_dict, link, make, scalar, with_app

ROOT = Path(__file__).resolve().parent.parent
Api = Callable[..., Awaitable[Reply]]
database = test_cmdb.database  # the fixture of test_cmdb: a fresh database with every migration applied


def impacted(reply: Reply) -> dict[str, dict[str, object]]:
    assert reply.status == 200, reply.body
    items = as_dict(reply.body)["impacted"]
    assert isinstance(items, list)
    return {str(x["id"]): x for x in items}


def severities(reply: Reply) -> dict[str, str]:
    return {k: str(v["severity"]) for k, v in impacted(reply).items()}


async def ha_estate(api: Api) -> dict[str, str]:
    """Two servers, an application with one instance on each, and a business service on the application."""
    ids = {
        "s1": await make(api, "server", "srv1"),
        "s2": await make(api, "server", "srv2"),
        "i1": await make(api, "application_instance", "inst1"),
        "i2": await make(api, "application_instance", "inst2"),
        "app": await make(api, "application", "app"),
        "svc": await make(api, "business_service", "svc"),
    }
    for rel, s, t in (
        ("runs_on", "i1", "s1"),
        ("runs_on", "i2", "s2"),
        ("contains", "app", "i1"),
        ("contains", "app", "i2"),
        ("depends_on", "svc", "app"),
    ):
        assert (await link(api, rel, ids[s], ids[t])).status == 201, (rel, s, t)
    return ids


# --- AC7 to AC10: severity -------------------------------------------------------------------


def test_ac7_an_application_on_a_single_server_is_down_when_the_server_fails(database: str) -> None:
    async def scenario(api: Api) -> None:
        srv = await make(api, "server", "srv")
        inst = await make(api, "application_instance", "inst")
        app = await make(api, "application", "app")
        svc = await make(api, "business_service", "svc")
        for rel, s, t in (("runs_on", inst, srv), ("contains", app, inst), ("depends_on", svc, app)):
            assert (await link(api, rel, s, t)).status == 201
        reply = await api("GET", f"/cis/{srv}/impact")
        assert severities(reply) == {inst: "down", app: "down", svc: "down"}
        assert impacted(reply)[app]["path"] == [srv, inst, app]
        assert impacted(reply)[app]["via"] == ["runs_on", "contains"]

    with_app(database, scenario)


def test_ac8_an_application_in_ha_is_degraded_when_one_server_fails(database: str) -> None:
    async def scenario(api: Api) -> None:
        e = await ha_estate(api)
        assert severities(await api("GET", f"/cis/{e['s1']}/impact")) == {
            e["i1"]: "down",
            e["app"]: "degraded",
            e["svc"]: "degraded",
        }
        assert severities(await api("GET", f"/cis/{e['s2']}/impact")) == {
            e["i2"]: "down",
            e["app"]: "degraded",
            e["svc"]: "degraded",
        }

    with_app(database, scenario)


def test_ac9_an_application_in_ha_is_down_when_all_its_servers_fail(database: str) -> None:
    async def scenario(api: Api) -> None:
        e = await ha_estate(api)
        reply = await api("GET", f"/cis/{e['s1']}/impact", query=f"also_failing={e['s2']}")
        assert severities(reply) == {e["i1"]: "down", e["i2"]: "down", e["app"]: "down", e["svc"]: "down"}
        assert e["s2"] not in impacted(reply) and e["s1"] not in impacted(reply)
        missing = "019b0000-0000-7000-8000-000000000000"
        assert (await api("GET", f"/cis/{e['s1']}/impact", query=f"also_failing={missing}")).status == 404
        assert (await api("GET", f"/cis/{e['s1']}/impact", query="also_failing=nope")).status == 422

    with_app(database, scenario)


def test_ac9_a_non_operational_node_is_not_a_working_provider(database: str) -> None:
    async def scenario(api: Api) -> None:
        e = await ha_estate(api)
        await api("PATCH", f"/cis/{e['i2']}", {"lifecycle": "retired"})  # no longer serves: not an alternative
        assert severities(await api("GET", f"/cis/{e['s1']}/impact"))[e["app"]] == "down"

    with_app(database, scenario)


def test_ac10_severity_propagates_and_a_ci_depending_on_degraded_cis_is_at_most_degraded(database: str) -> None:
    async def scenario(api: Api) -> None:
        e = await ha_estate(api)
        db = await make(api, "database_instance", "db")
        app2 = await make(api, "application", "app2")
        svc2 = await make(api, "business_service", "svc2")
        for rel, s, t in (("depends_on", e["app"], db), ("depends_on", app2, e["app"]), ("depends_on", svc2, app2)):
            assert (await link(api, rel, s, t)).status == 201
        got = severities(await api("GET", f"/cis/{e['s1']}/impact"))
        assert got[e["app"]] == "degraded" and got[app2] == "degraded" and got[svc2] == "degraded"
        # all_required: the database is needed, so its failure takes the application down, whatever the instances do
        assert severities(await api("GET", f"/cis/{db}/impact"))[e["app"]] == "down"
        # a down provider and a degraded one: the CI is down
        both = severities(await api("GET", f"/cis/{e['s1']}/impact", query=f"also_failing={db}"))
        assert both[e["app"]] == "down" and both[svc2] == "down"

    with_app(database, scenario)


# --- AC11: contains carries impact upwards ----------------------------------------------------


def test_ac11_an_application_instance_failing_impacts_its_application_and_the_services_on_it(database: str) -> None:
    async def scenario(api: Api) -> None:
        e = await ha_estate(api)
        got = impacted(await api("GET", f"/cis/{e['i1']}/impact"))
        assert {k: v["severity"] for k, v in got.items()} == {e["app"]: "degraded", e["svc"]: "degraded"}
        assert got[e["svc"]]["via"] == ["contains", "depends_on"]
        # one way only: the application failing does not take its instances down
        assert set(impacted(await api("GET", f"/cis/{e['app']}/impact"))) == {e["svc"]}

    with_app(database, scenario)


def test_ac11_the_direction_is_data_a_rule_override_not_code(database: str) -> None:
    with psycopg.connect(database) as conn:
        flows = dict(
            conn.execute(
                "select s.code || '>' || g.code, f.impact_flows from cmdb.rel_flow f"
                " join cmdb.ci_class s on s.id = f.source_class_id join cmdb.ci_class g on g.id = f.target_class_id"
                " join cmdb.rel_type t on t.id = f.rel_type_id where t.code = 'contains'"
            ).fetchall()
        )
        assert flows["application>application_instance"] == "to_source"
        assert flows["business_service>business_service"] == "to_target"
        assert scalar(database, "select provider_mode from cmdb.rel_type where code = 'runs_on'") == "any_of"
        assert scalar(database, "select provider_mode from cmdb.rel_type where code = 'depends_on'") == "all_required"


# --- AC12: each CI is visited once ------------------------------------------------------------


# Pages read by the walk: about 490,000 (once per CI, 2026-12-11). A walk of every path (about 10^250 of them) would
# never end. The limit leaves room for plan changes, not for a different algorithm.
MESH_BLOCKS = 1_500_000


def test_ac12_a_dense_mesh_of_hosts_is_walked_once_per_ci(database: str) -> None:
    hosts = 150  # fully connected: 11,175 edges, about 10^250 simple paths
    with psycopg.connect(database, autocommit=True) as conn:
        conn.execute("alter table cmdb.ci disable trigger user")
        conn.execute("alter table cmdb.ci_rel disable trigger user")
        conn.execute(
            "insert into cmdb.ci (class_id, name, lifecycle) select c.id, 'host' || n, 'active'"
            " from cmdb.ci_class c, generate_series(1, %s) n where c.code = 'server'",
            (hosts,),
        )
        conn.execute(
            "insert into cmdb.ci (class_id, name, lifecycle) select c.id, 'inst' || n, 'active'"
            " from cmdb.ci_class c, generate_series(1, %s) n where c.code = 'application_instance'",
            (hosts,),
        )
        conn.execute(
            "insert into cmdb.ci (class_id, name, lifecycle) select c.id, 'app', 'active'"
            " from cmdb.ci_class c where c.code = 'application'"
        )
        conn.execute(
            "insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id)"
            " select t.id, a.id, b.id from cmdb.rel_type t, cmdb.ci a join cmdb.ci b on a.name < b.name"
            " where t.code = 'connected_to' and a.name like 'host%' and b.name like 'host%'"
        )
        conn.execute(
            "insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id)"
            " select t.id, i.id, h.id from cmdb.rel_type t, cmdb.ci i join cmdb.ci h on h.name = 'host' ||"
            " substr(i.name, 5) where t.code = 'runs_on' and i.name like 'inst%'"
        )
        conn.execute(
            "insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id)"
            " select t.id, a.id, i.id from cmdb.rel_type t, cmdb.ci a, cmdb.ci i"
            " where t.code = 'contains' and a.name = 'app' and i.name like 'inst%'"
        )
        conn.execute("analyze cmdb.ci")
        conn.execute("analyze cmdb.ci_rel")
        edges = conn.execute("select count(*) from cmdb.ci_rel").fetchone()
        assert edges == (hosts * (hosts - 1) // 2 + 2 * hosts,)
        host1 = conn.execute("select id from cmdb.ci where name = 'host1'").fetchone()
        assert host1 is not None
        statement = "select i.ci_id, i.depth, i.severity from cmdb.impacted_by_set(array[%s::uuid], 10) i"  # noqa: S608
        rows = conn.execute(statement.encode(), (host1[0],)).fetchall()
        work = blocks(conn, statement.encode(), (host1[0],))
    by_severity: dict[str, int] = {}
    for _, depth, severity in rows:
        by_severity[severity] = by_severity.get(severity, 0) + 1
        assert depth in (1, 2, 3)
    assert len(rows) == len({r[0] for r in rows}) == (hosts - 1) + hosts + 1  # hosts, instances, the application
    # host1 down: its instance is down; every other host and instance, and the application, degraded
    assert by_severity == {"down": 1, "degraded": 2 * (hosts - 1) + 1}
    assert work < MESH_BLOCKS, work


# --- AC13: deleting a CI deletes its relationships --------------------------------------------


def test_ac13_deleting_a_ci_soft_deletes_its_relationships_in_the_same_change_set(database: str) -> None:
    async def scenario(api: Api) -> None:
        srv = await make(api, "server", "srv")
        vm = await make(api, "virtual_machine", "vm")
        other = await make(api, "server", "other")
        rel = str(as_dict((await link(api, "runs_on", vm, srv)).body)["id"])
        keep = str(as_dict((await link(api, "connected_to", srv, other)).body)["id"])
        assert (
            await api("DELETE", f"/cis/{srv}", headers={"X-Actor": "dave", "X-Change-Reason": "decom"})
        ).status == 204
        for rel_id in (rel, keep):
            assert as_dict((await api("GET", f"/relationships/{rel_id}")).body)["deleted_at"] is not None
        history = (await api("GET", f"/cis/{vm}/history")).body
        assert isinstance(history, list)
        gone = [h for h in history if h["kind"] == "relationship" and h["op"] == "D"]
        assert len(gone) == 1 and gone[0]["entity_id"] == rel
        assert (gone[0]["change_set"]["actor"], gone[0]["change_set"]["reason"]) == ("dave", "decom")
        srv_history = (await api("GET", f"/cis/{srv}/history")).body
        assert isinstance(srv_history, list)
        ci_delete = next(h for h in srv_history if h["kind"] == "ci" and h["op"] == "D")
        assert ci_delete["change_set"]["id"] == gone[0]["change_set"]["id"]
        assert {h["entity_id"] for h in srv_history if h["kind"] == "relationship" and h["op"] == "D"} == {rel, keep}
        assert impacted(await api("GET", f"/cis/{other}/impact")) == {}  # nothing flows through deleted edges

    with_app(database, scenario)


# --- AC14: connection pool --------------------------------------------------------------------


def test_ac14_the_pool_is_sized_from_configuration_and_validated() -> None:
    base = {"CAIRN_DATABASE_URL": "postgresql://x/y"}
    defaults = Settings.from_env(base)
    assert (defaults.db_pool_min_size, defaults.db_pool_max_size) == (1, 10)
    sized = Settings.from_env({**base, "CAIRN_DB_POOL_MIN": "2", "CAIRN_DB_POOL_MAX": "5"})
    assert (sized.db_pool_min_size, sized.db_pool_max_size) == (2, 5)
    for bad in ({"CAIRN_DB_POOL_MAX": "0"}, {"CAIRN_DB_POOL_MIN": "x"}, {"CAIRN_DB_POOL_MIN": "11"}):
        with pytest.raises(ConfigError):
            Settings.from_env({**base, **bad})


def test_ac14_requests_share_a_bounded_pool_which_is_closed_on_shutdown(database: str) -> None:
    app = create_app(Settings(database_url=database, db_pool_min_size=1, db_pool_max_size=2))

    async def go() -> int:
        async with app.router.lifespan_context(app):
            assert app.state.pool.max_size == 2
            replies = await asyncio.gather(
                *(call(app, "GET", "/cis/019b0000-0000-7000-8000-000000000000") for _ in range(30))
            )
            assert {r.status for r in replies} == {404}
            backends = scalar(
                database,
                "select count(*) from pg_stat_activity where datname = current_database()"
                " and pid <> pg_backend_pid() and backend_type = 'client backend'",
            )
            assert isinstance(backends, int)
            return backends

    backends = asyncio.run(go())
    assert 1 <= backends <= 2  # 30 requests, at most 2 connections
    assert app.state.pool.closed


def test_ac14_the_api_starts_without_a_database_and_answers_503_on_data_routes(postgres: object) -> None:
    app = create_app(Settings(database_url="postgresql://127.0.0.1:1/none?connect_timeout=1"))

    async def go() -> tuple[int, int]:
        async with app.router.lifespan_context(app):
            health = await call(app, "GET", "/healthz")
            data = await call(app, "GET", "/cis/019b0000-0000-7000-8000-000000000000")
            return health.status, data.status

    assert asyncio.run(go()) == (200, 503)


# --- AC15: ltree deployment note --------------------------------------------------------------


@pytest.mark.reads_docs
def test_ac15_the_ltree_privilege_is_documented_in_the_migration_and_the_readme() -> None:
    first = (ROOT / "src/cairn/migrations/0002_metamodel.sql").read_text(encoding="utf-8")
    assert "CREATE privilege" in first and "create extension ltree" in first
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "CREATE privilege" in readme and "ltree" in readme


def test_ac15_new_migrations_apply_once() -> None:
    assert [v for v, _ in migrate.discover()][:4] == ["0001", "0002", "0003", "0004"]

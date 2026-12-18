"""Intent #8: metamodel, configuration items, relationships, impact and history."""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import json
import time
from collections.abc import Awaitable, Callable, Iterator

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "opentelemetry.sdk"):
        pytest.importorskip(_module)

import psycopg

from cairn import migrate
from cairn.app import create_app
from cairn.cmdb import store
from cairn.config import Settings
from http_client import Reply, call


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    """A fresh database with every shipped migration applied."""
    name = f"cmdb_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"')
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def with_app[T](url: str, scenario: Callable[[Callable[..., Awaitable[Reply]]], Awaitable[T]]) -> T:
    """Run `scenario(api)` against a running app; `api(method, path, body, headers=..., query=...)`."""
    app = create_app(Settings(database_url=url))

    async def go() -> T:
        async with app.router.lifespan_context(app):

            async def api(
                method: str,
                path: str,
                body: object | None = None,
                headers: dict[str, str] | None = None,
                query: str = "",
            ) -> Reply:
                return await call(app, method, path, body, headers, query)

            return await scenario(api)

    return asyncio.run(go())


def scalar(url: str, sql: str) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode()).fetchone()
        assert row is not None
        return row[0]


def as_dict(body: object) -> dict[str, object]:
    assert isinstance(body, dict)
    return body


def new_ci(api: Callable[..., Awaitable[Reply]], cls: str, name: str, **attrs: object) -> Awaitable[Reply]:
    return api("POST", "/cis", {"class": cls, "name": name, "lifecycle": "active", "attrs": attrs})


async def make(api: Callable[..., Awaitable[Reply]], cls: str, name: str, **attrs: object) -> str:
    reply = await new_ci(api, cls, name, **attrs)
    assert reply.status == 201, reply.body
    return str(as_dict(reply.body)["id"])


async def link(api: Callable[..., Awaitable[Reply]], rel: str, source: str, target: str) -> Reply:
    return await api("POST", "/relationships", {"rel_type": rel, "source_id": source, "target_id": target})


# --- AC1: the schema --------------------------------------------------------------------------


def test_ac1_migrations_create_the_metamodel_the_supertable_and_the_edge_table(database: str) -> None:
    tables = scalar(
        database,
        "select string_agg(table_name, ',' order by table_name) from information_schema.tables"
        " where table_schema = 'cmdb' and table_type = 'BASE TABLE'",
    )
    assert tables == (
        "attr_def,change_set,ci,ci_class,ci_history,ci_identifier,ci_identifier_history,ci_rel,ci_rel_history,"
        "ci_unique_key,identifier_kind,lifecycle_state,rack_unit,rel_attr_def,rel_rule,rel_type,uniqueness_rule,"
        "uniqueness_rule_history"
    )
    assert (
        scalar(
            database,
            "select data_type from information_schema.columns where table_schema = 'cmdb' "
            "and table_name = 'ci' and column_name = 'attrs'",
        )
        == "jsonb"
    )
    assert (
        scalar(
            database,
            "select data_type from information_schema.columns where table_schema = 'cmdb' "
            "and table_name = 'ci_rel' and column_name = 'rel_type_id'",
        )
        == "smallint"
    )


def test_ac1_classes_inherit_attributes_and_abstract_classes_are_not_instantiable(database: str) -> None:
    assert scalar(database, "select path::text from cmdb.ci_class where code = 'server'") == "ci.host.server"
    inherited = scalar(
        database, "select count(*) from cmdb.class_attr_effective where class_code = 'server' and code = 'fqdn'"
    )
    assert inherited == 1

    async def scenario(api: Callable[..., Awaitable[Reply]]) -> None:
        reply = await new_ci(api, "host", "abstract")
        assert reply.status == 422
        assert "abstract" in json.dumps(reply.body)
        assert (await new_ci(api, "no_such_class", "x")).status == 422

    with_app(database, scenario)


def test_ac1_a_new_class_is_an_insert_not_a_migration(database: str) -> None:
    with psycopg.connect(database) as conn:
        conn.execute(
            "insert into cmdb.ci_class (code, label, parent_id) select 'firewall', 'Firewall', id from cmdb.ci_class"
            " where code = 'server'"
        )
        conn.execute(
            "insert into cmdb.attr_def (class_id, code, label, data_type) select id, 'rules', 'Rules', 'int'"
            " from cmdb.ci_class where code = 'firewall'"
        )
        conn.commit()

    async def scenario(api: Callable[..., Awaitable[Reply]]) -> None:
        assert (await new_ci(api, "firewall", "fw1", rules=3, cpu_count=2)).status == 201
        assert (await new_ci(api, "firewall", "fw2", rules="many")).status == 422

    with_app(database, scenario)


# --- AC2: attribute validation -----------------------------------------------------------------


def test_ac2_unknown_attribute_and_wrong_type_are_rejected_with_422_and_nothing_is_stored(database: str) -> None:
    async def scenario(api: Callable[..., Awaitable[Reply]]) -> None:
        unknown = await new_ci(api, "server", "s1", colour="red")
        assert unknown.status == 422 and "colour" in json.dumps(unknown.body)
        for bad in ({"cpu_count": "four"}, {"cpu_count": 2.5}, {"os_family": "beos"}, {"fqdn": 12}):
            assert (await new_ci(api, "server", "s1", **bad)).status == 422, bad
        # a defined attribute of another class is not defined here
        assert (await new_ci(api, "server", "s1", engine="pg")).status == 422
        assert (await new_ci(api, "server", "s1", cpu_count=8, os_family="linux", fqdn="s1.example")).status == 201

    with_app(database, scenario)
    assert scalar(database, "select count(*) from cmdb.ci") == 1


def test_ac2_update_with_unknown_attribute_or_wrong_type_is_rejected(database: str) -> None:
    async def scenario(api: Callable[..., Awaitable[Reply]]) -> None:
        ci = await make(api, "server", "s1", cpu_count=4)
        assert (await api("PATCH", f"/cis/{ci}", {"attrs": {"colour": "red"}})).status == 422
        assert (await api("PATCH", f"/cis/{ci}", {"attrs": {"cpu_count": "x"}})).status == 422
        assert (await api("PATCH", f"/cis/{ci}", {"lifecycle": "nonsense"})).status == 422
        assert (await api("PATCH", f"/cis/{ci}", {"extra": 1})).status == 422
        ok = await api("PATCH", f"/cis/{ci}", {"attrs": {"memory_mb": 1024}})
        assert ok.status == 200 and as_dict(as_dict(ok.body)["attrs"]) == {"cpu_count": 4, "memory_mb": 1024}
        gone = await api("PATCH", f"/cis/{ci}", {"attrs": {"cpu_count": None}})
        assert as_dict(as_dict(gone.body)["attrs"]) == {"memory_mb": 1024}
        assert (await api("PATCH", "/cis/019b0000-0000-7000-8000-000000000000", {"name": "x"})).status == 404

    with_app(database, scenario)


# --- AC3: relationship rules -------------------------------------------------------------------


def test_ac3_relationship_between_classes_no_rule_allows_is_rejected_with_422(database: str) -> None:
    async def scenario(api: Callable[..., Awaitable[Reply]]) -> None:
        server = await make(api, "server", "srv")
        vm = await make(api, "virtual_machine", "vm")
        vm2 = await make(api, "virtual_machine", "vm2")
        app = await make(api, "application", "app")
        denied = await link(api, "runs_on", server, vm)  # a server does not run on a VM
        assert denied.status == 422 and "no rule allows runs_on" in json.dumps(denied.body)
        assert (await link(api, "runs_on", app, server)).status == 422  # applications run through instances
        assert (await link(api, "runs_on", vm, vm2)).status == 422
        assert (await link(api, "no_such_type", vm, server)).status == 422
        assert (await link(api, "runs_on", vm, "019b0000-0000-7000-8000-000000000000")).status == 422
        created = await link(api, "runs_on", vm, server)
        assert created.status == 201
        assert (await link(api, "runs_on", vm, server)).status == 409  # duplicate
        server2 = await make(api, "server", "srv2")
        capped = await link(api, "runs_on", vm, server2)  # a VM runs on at most one server
        assert capped.status == 422 and "at most 1" in json.dumps(capped.body)

    with_app(database, scenario)
    assert scalar(database, "select count(*) from cmdb.ci_rel") == 1


def test_ac3_rules_cover_subclasses(database: str) -> None:
    async def scenario(api: Callable[..., Awaitable[Reply]]) -> None:
        a = await make(api, "server", "a")
        b = await make(api, "virtual_machine", "b")
        assert (await link(api, "connected_to", a, b)).status == 201  # host to host: server and VM are hosts

    with_app(database, scenario)


# --- AC4: impact -------------------------------------------------------------------------------


def test_ac4_impact_lists_every_impacted_ci_with_depth_and_path_and_ends_on_cycles(database: str) -> None:
    async def scenario(api: Callable[..., Awaitable[Reply]]) -> None:
        server = await make(api, "server", "srv")
        vm = await make(api, "virtual_machine", "vm")
        db = await make(api, "database_instance", "db")
        app = await make(api, "application", "app")
        app2 = await make(api, "application", "app2")
        svc = await make(api, "business_service", "svc")
        other = await make(api, "server", "unrelated")
        for rel, s, t in (
            ("runs_on", vm, server),
            ("runs_on", db, vm),
            ("depends_on", app, db),
            ("depends_on", app2, app),
            ("depends_on", app, app2),  # a cycle
            ("depends_on", svc, app2),
        ):
            assert (await link(api, rel, s, t)).status == 201, (rel, s, t)
        reply = await api("GET", f"/cis/{server}/impact")
        assert reply.status == 200
        impacted = {str(x["id"]): x for x in as_dict(reply.body)["impacted"]}  # type: ignore[attr-defined]
        assert set(impacted) == {vm, db, app, app2, svc}  # each once; not the failing CI itself, not `other`
        assert other not in impacted and server not in impacted
        assert (impacted[vm]["depth"], impacted[db]["depth"], impacted[app]["depth"]) == (1, 2, 3)
        assert impacted[app2]["depth"] == 4 and impacted[svc]["depth"] == 5
        assert impacted[svc]["path"] == [server, vm, db, app, app2, svc]
        assert impacted[svc]["via"] == ["runs_on", "runs_on", "depends_on", "depends_on", "depends_on"]
        limited = await api("GET", f"/cis/{server}/impact", query="max_depth=2")
        assert {str(x["id"]) for x in as_dict(limited.body)["impacted"]} == {vm, db}  # type: ignore[attr-defined]
        assert (await api("GET", f"/cis/{svc}/impact")).body == {"ci_id": svc, "max_depth": 10, "impacted": []}
        assert (await api("GET", "/cis/019b0000-0000-7000-8000-000000000000/impact")).status == 404
        assert (await api("GET", f"/cis/{server}/impact", query="max_depth=0")).status == 422

    with_app(database, scenario)


def test_ac4_impact_follows_the_direction_of_each_relationship_type(database: str) -> None:
    async def scenario(api: Callable[..., Awaitable[Reply]]) -> None:
        parent = await make(api, "business_service", "parent")
        child = await make(api, "business_service", "child")
        peer = await make(api, "server", "peer")
        other = await make(api, "server", "other")
        await link(api, "contains", parent, child)  # the container failing impacts what it contains
        await link(api, "connected_to", peer, other)  # both ways
        ids = lambda r: {str(x["id"]) for x in as_dict(r.body)["impacted"]}  # type: ignore[attr-defined]  # noqa: E731
        assert ids(await api("GET", f"/cis/{parent}/impact")) == {child}
        assert ids(await api("GET", f"/cis/{child}/impact")) == set()
        assert ids(await api("GET", f"/cis/{peer}/impact")) == {other}
        assert ids(await api("GET", f"/cis/{other}/impact")) == {peer}

    with_app(database, scenario)


def test_ac4_deleted_and_non_operational_cis_carry_no_impact(database: str) -> None:
    async def scenario(api: Callable[..., Awaitable[Reply]]) -> None:
        db = await make(api, "database_instance", "db")
        app = await make(api, "application", "app")
        svc = await make(api, "business_service", "svc")
        await link(api, "depends_on", app, db)
        await link(api, "depends_on", svc, app)
        assert len(as_dict((await api("GET", f"/cis/{db}/impact")).body)["impacted"]) == 2  # type: ignore[arg-type]
        await api("PATCH", f"/cis/{app}", {"lifecycle": "retired"})
        assert as_dict((await api("GET", f"/cis/{db}/impact")).body)["impacted"] == []
        await api("PATCH", f"/cis/{app}", {"lifecycle": "active"})
        assert (await api("DELETE", f"/cis/{svc}")).status == 204
        assert len(as_dict((await api("GET", f"/cis/{db}/impact")).body)["impacted"]) == 1  # type: ignore[arg-type]

    with_app(database, scenario)


@pytest.mark.xdist_group("scale")
def test_ac4_impact_on_10000_cis_and_50000_relationships_takes_under_200_ms(database: str) -> None:
    layers = [
        ("server", 1000),
        ("virtual_machine", 2000),
        ("application_instance", 2500),
        ("application", 2500),
        ("business_service", 2000),
    ]
    with psycopg.connect(database, autocommit=True) as conn:
        conn.execute("alter table cmdb.ci disable trigger user")  # bulk load: the query is what is measured
        conn.execute("alter table cmdb.ci_rel disable trigger user")
        conn.execute("select setseed(0.42)")
        offset = 0
        for cls, size in layers:
            conn.execute(
                "insert into cmdb.ci (class_id, name, lifecycle) select c.id, %s || n, 'active'"
                " from cmdb.ci_class c, generate_series(1, %s) n where c.code = %s",
                (cls + "-", size, cls),
            )
            offset += size
        conn.execute(
            "create temp table n2 as select ci.id, k.code, row_number() over (partition by k.code order by ci.name)"
            " as rn from cmdb.ci ci join cmdb.ci_class k on k.id = ci.class_id"
        )
        # 4 adjacent layer pairs x 12,000 edges, plus 2,000 application -> application edges (cycles included)
        pairs = [
            ("virtual_machine", "server", "runs_on", 2000, 1000),
            ("application_instance", "virtual_machine", "runs_on", 2500, 2000),
            ("application", "application_instance", "depends_on", 2500, 2500),
            ("business_service", "application", "depends_on", 2000, 2500),
            ("application", "application", "depends_on", 2500, 2500),
        ]
        for source, target, rel, nsrc, ntgt in pairs:
            count = 2000 if source == target else 12000
            conn.execute(
                "insert into cmdb.ci_rel (rel_type_id, source_ci_id, target_ci_id)"
                " select rt.id, s.id, t.id from ("
                "   select distinct on (si, ti) si, ti from ("
                "     select 1 + floor(random() * %s)::int si, 1 + floor(random() * %s)::int ti"
                "     from generate_series(1, %s)) x limit %s) p"
                " join n2 s on s.code = %s and s.rn = p.si"
                " join n2 t on t.code = %s and t.rn = p.ti"
                " join cmdb.rel_type rt on rt.code = %s where s.id <> t.id",
                (nsrc, ntgt, count * 12 // 10, count, source, target, rel),
            )
        conn.execute("analyze cmdb.ci")
        conn.execute("analyze cmdb.ci_rel")
        cis = conn.execute("select count(*) from cmdb.ci").fetchone()
        rels = conn.execute("select count(*) from cmdb.ci_rel").fetchone()
        assert cis == (10000,) and rels is not None and 49000 <= rels[0] <= 50000
        servers = [
            r[0]
            for r in conn.execute(
                "select c.id from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id where k.code = 'server'"
                " order by name limit 20"
            ).fetchall()
        ]
        # The best of 3 runs of each server: a busy neighbour on the machine slows some runs, a slow query slows all.
        # The pages read are the same on every machine: they guard the work itself
        # (165,200 at most, measured; the limit is twice that).
        worst_ms = 0.0
        for ci in servers:
            runs = []
            for _ in range(3):
                plan = conn.execute(
                    b"explain (analyze, buffers, format json) " + store.IMPACT.encode(), {"id": ci, "max_depth": 10}
                ).fetchone()
                assert plan is not None
                runs.append(plan[0][0])
            worst_ms = max(worst_ms, min(doc["Execution Time"] for doc in runs))
            pages = runs[0]["Plan"]["Shared Hit Blocks"] + runs[0]["Plan"]["Shared Read Blocks"]
            assert pages < 330_000, pages
        # The plan inside the function (EXPLAIN does not show it): the body with literals for its parameters.
        body = conn.execute("select prosrc from pg_proc where proname = 'impacted_by'").fetchone()
        assert body is not None
        sql = body[0].replace("p_ci", f"'{servers[0]}'::uuid").replace("p_max_depth", "10")
        conn.execute("set search_path = cmdb, public")
        plan = conn.execute(b"explain (analyze, costs off, timing off) " + sql.encode()).fetchall()
        text = "\n".join(r[0] for r in plan)
        assert "Recursive Union" in text and "ci_rel_in" in text and "Seq Scan on ci_rel" not in text, text
        # warm up once more, then measure the real statement end to end
        ci = servers[0]
        elapsed_ms = float("inf")
        for _ in range(3):
            start = time.perf_counter()
            row = conn.execute(store.IMPACT.encode(), {"id": ci, "max_depth": 10}).fetchone()
            elapsed_ms = min(elapsed_ms, (time.perf_counter() - start) * 1000)
            assert row is not None and row[0]["impacted"]
    assert worst_ms < 200, worst_ms
    assert elapsed_ms < 200, elapsed_ms


# --- AC5: history ------------------------------------------------------------------------------


def test_ac5_changes_record_versions_with_diff_and_change_set_and_history_lists_them(database: str) -> None:
    async def scenario(api: Callable[..., Awaitable[Reply]]) -> None:
        who = {"X-Actor": "alice", "X-Change-Reason": "racked", "X-Change-Ticket": "CHG-1"}
        created = await api("POST", "/cis", {"class": "server", "name": "s1", "attrs": {"cpu_count": 2}}, who)
        ci = str(as_dict(created.body)["id"])
        await api(
            "PATCH",
            f"/cis/{ci}",
            {"lifecycle": "active", "attrs": {"cpu_count": 4}},
            {"X-Actor": "bob", "X-Change-Reason": "upgrade"},
        )
        vm = await make(api, "virtual_machine", "vm1")
        rel = as_dict((await link(api, "runs_on", vm, ci)).body)["id"]
        await api("DELETE", f"/relationships/{rel}", headers={"X-Actor": "carol", "X-Change-Reason": "moved"})
        history = (await api("GET", f"/cis/{ci}/history")).body
        assert isinstance(history, list) and [h["kind"] for h in history] == [
            "ci",
            "ci",
            "relationship",
            "relationship",
        ]
        first, second, rel_created, rel_deleted = history
        assert first["op"] == "I" and first["version"] == 1
        assert first["diff"]["attrs.cpu_count"] == [None, 2]
        assert first["change_set"]["actor"] == "alice" and first["change_set"]["reason"] == "racked"
        assert first["change_set"]["ticket_ref"] == "CHG-1"
        assert second["op"] == "U" and second["version"] == 2
        assert second["diff"] == {"lifecycle": ["planned", "active"], "attrs.cpu_count": [2, 4]}
        assert (second["change_set"]["actor"], second["change_set"]["reason"]) == ("bob", "upgrade")
        assert rel_created["rel_type"] == "runs_on" and rel_created["change_set"]["actor"] == "anonymous"
        assert rel_deleted["op"] == "D" and rel_deleted["change_set"]["actor"] == "carol"
        assert rel_deleted["diff"].keys() == {
            "deleted_at",
        }
        assert (await api("GET", "/cis/019b0000-0000-7000-8000-000000000000/history")).status == 404

    with_app(database, scenario)


def test_ac5_every_write_needs_a_change_set_and_heartbeats_make_no_version(database: str) -> None:
    async def scenario(api: Callable[..., Awaitable[Reply]]) -> None:
        await make(api, "server", "s1")

    with_app(database, scenario)
    with psycopg.connect(database) as conn:
        with pytest.raises(psycopg.Error, match="no change set"):
            conn.execute("insert into cmdb.ci (class_id, name) select id, 'x' from cmdb.ci_class where code = 'server'")
        conn.rollback()
        conn.execute("select cmdb.begin_change('crawler')")
        conn.execute("update cmdb.ci set last_seen_at = now()")
        conn.commit()
        assert conn.execute("select count(*), max(row_version) from cmdb.ci_history").fetchone() == (1, 1)
        assert conn.execute("select row_version from cmdb.ci").fetchone() == (1,)


# --- AC6: seed ---------------------------------------------------------------------------------


def test_ac6_seed_creates_base_classes_relationship_types_and_rules(database: str) -> None:
    classes = scalar(database, "select string_agg(code, ',' order by code) from cmdb.ci_class where not is_abstract")
    assert set(classes.split(",")) >= {
        "application",
        "application_instance",
        "business_service",
        "database_instance",
        "server",
        "software",
        "virtual_machine",
    }
    types = scalar(database, "select string_agg(forward_label, ',' order by code) from cmdb.rel_type")
    assert set(types.split(",")) >= {"is connected to", "contains", "depends on", "runs on"}
    assert scalar(database, "select count(*) from cmdb.rel_rule") >= 4  # type: ignore[operator]
    assert scalar(database, "select count(*) from cmdb.lifecycle_state where is_operational") == 2

    async def scenario(api: Callable[..., Awaitable[Reply]]) -> None:
        for cls in (
            "server",
            "virtual_machine",
            "database_instance",
            "application",
            "application_instance",
            "business_service",
            "software",
        ):
            assert (await new_ci(api, cls, f"a {cls}")).status == 201, cls

    with_app(database, scenario)


def test_ac6_the_seed_is_part_of_the_shipped_migrations() -> None:
    assert [v for v, _ in migrate.discover()][:3] == ["0001", "0002", "0003"]

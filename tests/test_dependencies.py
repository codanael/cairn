"""Dependency analysis and the graph of impact and dependencies (roadmap 2.5, migration 0021).

`GET /cis/{id}/dependencies` lists what a CI depends on, transitively: the CIs whose failure impacts it, found by
walking each relationship against the direction impact flows for its type and class pair (`cmdb.rel_flow`). A CI is
listed once, at its shortest depth, so cycles end. `GET /cis/{id}/graph` gives the impact and the dependencies as nodes
and edges to draw, with at most `max_nodes` nodes. Under read isolation (ADR 0017) both walk the full graph and mask the
CIs of other organizations: counted, never named, null in paths, a node without id in the graph.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import os
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg"):
        pytest.importorskip(_module)

import psycopg

from cairn import demo, migrate
from cairn.cmdb import store
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, claims, mint, oidc, run
from test_tenancy_rls import assert_no_leak, build

ACTOR = {"X-Actor": "dora", "X-Change-Reason": "dependency test"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("dependencies-key-1")


def _new_database(postgres: Postgres, prefix: str) -> str:
    name = f"{prefix}_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    return url


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "deps")


def token(key: TestKey, user: str, *roles: str) -> str:
    return mint(key, claims(realm_access={"roles": list(roles)}, preferred_username=user, sub=f"sub-{user}"))


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, reply.body
    return as_dict(reply.body)


def rows(body: dict[str, object], key: str) -> list[dict[str, object]]:
    value = body[key]
    assert isinstance(value, list), body
    return [as_dict(x) for x in value]


def by_name(body: dict[str, object], key: str = "dependencies") -> dict[str, dict[str, object]]:
    return {str(x["name"]): x for x in rows(body, key)}


async def _ci(api: Api, name: str, cls: str, lifecycle: str = "active", **attrs: object) -> str:
    body = {"class": cls, "name": name, "lifecycle": lifecycle, "attrs": attrs}
    return str(ok(await api("POST", "/cis", body=body, headers=ACTOR), 201)["id"])


async def _rel(api: Api, rel_type: str, source: str, target: str) -> str:
    body = {"rel_type": rel_type, "source_id": source, "target_id": target}
    return str(ok(await api("POST", "/relationships", body=body, headers=ACTOR), 201)["id"])


async def _deps(api: Api, ci: str, query: str = "") -> dict[str, object]:
    return ok(await api("GET", f"/cis/{ci}/dependencies{query}"))


async def _graph(api: Api, ci: str, query: str = "") -> dict[str, object]:
    return ok(await api("GET", f"/cis/{ci}/graph{query}"))


# --- Direction rules -------------------------------------------------------------------------------------------------


def test_dependencies_follow_each_relationship_against_the_impact_flow_of_its_type(database: str) -> None:
    """runs_on, depends_on, located_in: the source depends on the target. contains (an application and its
    instances, migration 0004): the application depends on its instances. member_of: the cluster depends on its
    members. connected_to: both ways."""

    async def scenario(api: Api) -> None:
        dc = await _ci(api, "dc-1", "datacenter")
        esx = await _ci(api, "esx-1", "server")
        esx2 = await _ci(api, "esx-2", "server")
        cluster = await _ci(api, "cluster-1", "vmware_cluster", ha_enabled=True)
        vm = await _ci(api, "vm-1", "virtual_machine")
        db = await _ci(api, "db-1", "database_instance", ha_mode="none")
        inst = await _ci(api, "inst-1", "application_instance", ha_mode="none")
        app = await _ci(api, "app-1", "application")
        svc = await _ci(api, "svc-1", "business_service")
        await _rel(api, "located_in", esx, dc)
        await _rel(api, "member_of", esx, cluster)
        await _rel(api, "runs_on", vm, esx)
        await _rel(api, "runs_on", inst, vm)
        await _rel(api, "runs_on", db, esx2)
        await _rel(api, "depends_on", inst, db)
        await _rel(api, "contains", app, inst)
        await _rel(api, "depends_on", svc, app)
        await _rel(api, "connected_to", esx, esx2)

        got = await _deps(api, svc)
        assert got["ci_id"] == svc and got["max_depth"] == 10 and "hidden" not in got
        deps = by_name(got)
        assert {"app-1", "inst-1", "vm-1", "db-1", "esx-1", "esx-2", "dc-1"} <= set(deps)
        assert deps["app-1"]["depth"] == 1 and deps["app-1"]["via"] == ["depends_on"]
        assert deps["inst-1"]["depth"] == 2 and deps["inst-1"]["via"] == ["depends_on", "contains"]
        assert deps["inst-1"]["path"] == [svc, app, inst]
        assert deps["vm-1"]["depth"] == 3 and deps["db-1"]["depth"] == 3
        assert deps["esx-1"]["path"] == [svc, app, inst, vm, esx]
        assert deps["dc-1"]["via"] == ["depends_on", "contains", "runs_on", "runs_on", "located_in"]
        # The cluster does not serve the host: impact flows from member to cluster (member_of is to_target).
        assert "cluster-1" not in deps
        # Nearest first.
        depths = [int(str(x["depth"])) for x in rows(got, "dependencies")]
        assert depths == sorted(depths)

        # The other way round: what the cluster and the instances depend on.
        assert set(by_name(await _deps(api, cluster))) >= {"esx-1", "dc-1", "esx-2"}
        assert "app-1" not in by_name(await _deps(api, inst))  # the application depends on the instance, not back
        assert "svc-1" not in by_name(await _deps(api, app))
        # connected_to goes both ways: each server depends on the other.
        assert by_name(await _deps(api, esx2))["esx-1"]["via"] == ["connected_to"]
        assert by_name(await _deps(api, esx))["esx-2"]["via"] == ["connected_to"]
        # Nothing below the datacenter.
        assert rows(await _deps(api, dc), "dependencies") == []

        # B is in the dependencies of A exactly when A is in the impact of B, at the same depth.
        for name, ci in (("svc-1", svc), ("inst-1", inst), ("cluster-1", cluster)):
            for dep, row in by_name(await _deps(api, ci)).items():
                impact = {str(x["name"]): x for x in rows(ok(await api("GET", f"/cis/{row['id']}/impact")), "impacted")}
                assert name in impact and impact[name]["depth"] == row["depth"], (name, dep)

    run(Settings(database_url=database), scenario)


def test_a_rule_that_stops_the_impact_flow_also_stops_the_dependencies(database: str) -> None:
    async def scenario(api: Api) -> None:
        svc = await _ci(api, "svc-a", "business_service")
        app = await _ci(api, "app-a", "application")
        await _rel(api, "depends_on", svc, app)
        assert "app-a" in by_name(await _deps(api, svc))
        with psycopg.connect(database) as conn:
            conn.execute(
                b"update cmdb.rel_rule set impact_flows = 'none' "
                b"where rel_type_id = (select id from cmdb.rel_type where code = 'depends_on') "
                b"and source_class_id = (select id from cmdb.ci_class where code = 'business_service') "
                b"and target_class_id = (select id from cmdb.ci_class where code = 'application')"
            )
        assert rows(await _deps(api, svc), "dependencies") == []
        assert (await _graph(api, svc))["edges"] == []

    run(Settings(database_url=database), scenario)


def test_cycles_end_and_depth_is_limited(database: str) -> None:
    async def scenario(api: Api) -> None:
        a = await _ci(api, "cyc-a", "application_instance", ha_mode="none")
        b = await _ci(api, "cyc-b", "application_instance", ha_mode="none")
        c = await _ci(api, "cyc-c", "application_instance", ha_mode="none")
        d = await _ci(api, "cyc-d", "application_instance", ha_mode="none")
        await _rel(api, "depends_on", a, b)
        await _rel(api, "depends_on", b, c)
        await _rel(api, "depends_on", c, a)
        await _rel(api, "depends_on", c, d)

        got = rows(await _deps(api, a), "dependencies")
        assert [(x["name"], x["depth"]) for x in got] == [("cyc-b", 1), ("cyc-c", 2), ("cyc-d", 3)]
        assert all(x["id"] != a for x in got)  # the CI itself is never its own dependency

        assert [x["name"] for x in rows(await _deps(api, a, "?max_depth=2"), "dependencies")] == ["cyc-b", "cyc-c"]
        assert (await _deps(api, a, "?max_depth=1"))["max_depth"] == 1
        for bad in ("0", "51", "x"):
            assert (await api("GET", f"/cis/{a}/dependencies?max_depth={bad}")).status == 422

        # The graph of a cycle: each CI once; the cycle's edges are all there.
        graph = await _graph(api, a, "?direction=both&depth=5")
        nodes = {str(n["name"]): n for n in rows(graph, "nodes")}
        assert set(nodes) == {"cyc-a", "cyc-b", "cyc-c", "cyc-d"}
        assert rows(graph, "nodes")[0]["id"] == a
        assert nodes["cyc-a"]["impact_depth"] == 0 and nodes["cyc-a"]["dependency_depth"] == 0
        assert nodes["cyc-b"]["dependency_depth"] == 1 and nodes["cyc-b"]["impact_depth"] == 2
        assert nodes["cyc-d"]["impact_depth"] is None and nodes["cyc-d"]["dependency_depth"] == 3
        edges = {(e["from"], e["to"], e["rel_type"]) for e in rows(graph, "edges")}
        # impact flows from the CI depended on to the one that depends on it
        assert {(b, a, "depends_on"), (c, b, "depends_on"), (a, c, "depends_on"), (d, c, "depends_on")} == edges

    run(Settings(database_url=database), scenario)


def test_deleted_and_non_operational_items_are_not_dependencies(database: str) -> None:
    async def scenario(api: Api) -> None:
        inst = await _ci(api, "op-inst", "application_instance", ha_mode="none")
        old = await _ci(api, "op-old-db", "database_instance", "retired", ha_mode="none")
        gone = await _ci(api, "op-gone-db", "database_instance", ha_mode="none")
        live = await _ci(api, "op-live-db", "database_instance", ha_mode="none")
        for db in (old, gone, live):
            await _rel(api, "depends_on", inst, db)
        assert (await api("DELETE", f"/cis/{gone}", headers=ACTOR)).status == 204
        assert set(by_name(await _deps(api, inst))) == {"op-live-db"}
        # A CI that is not operational still has dependencies (as it has an impact).
        planned = await _ci(api, "op-planned", "application_instance", "planned", ha_mode="none")
        await _rel(api, "depends_on", planned, live)
        assert set(by_name(await _deps(api, planned))) == {"op-live-db"}
        # Deleted or unknown: 404.
        assert (await api("GET", f"/cis/{gone}/dependencies")).status == 404
        assert (await api("GET", f"/cis/{gone}/graph")).status == 404
        unknown = "00000000-0000-4000-8000-000000000000"
        assert (await api("GET", f"/cis/{unknown}/dependencies")).status == 404
        assert (await api("GET", f"/cis/{unknown}/graph")).status == 404

    run(Settings(database_url=database), scenario)


# --- The graph -------------------------------------------------------------------------------------------------------


def test_the_graph_gives_nodes_and_edges_for_each_direction(database: str) -> None:
    async def scenario(api: Api) -> None:
        esx = await _ci(api, "g-esx", "server")
        dc = await _ci(api, "g-dc", "datacenter")
        vm = await _ci(api, "g-vm", "virtual_machine")
        inst = await _ci(api, "g-inst", "application_instance", ha_mode="none")
        app = await _ci(api, "g-app", "application")
        await _rel(api, "located_in", esx, dc)
        await _rel(api, "runs_on", vm, esx)
        await _rel(api, "runs_on", inst, vm)
        await _rel(api, "contains", app, inst)

        both = await _graph(api, vm)
        assert both["direction"] == "both" and both["max_depth"] == 3 and both["max_nodes"] == 200
        assert both["total"] == 4 and both["hidden"] == 0 and both["truncated"] is False
        nodes = {str(n["name"]): n for n in rows(both, "nodes")}
        assert nodes["g-vm"] == {
            "key": vm, "id": vm, "name": "g-vm", "class": "virtual_machine", "hidden": False,
            "impact_depth": 0, "dependency_depth": 0,
        }  # fmt: skip
        assert nodes["g-inst"]["impact_depth"] == 1 and nodes["g-inst"]["dependency_depth"] is None
        assert nodes["g-app"]["impact_depth"] == 2
        assert nodes["g-esx"]["dependency_depth"] == 1 and nodes["g-dc"]["dependency_depth"] == 2
        edges = {(e["from"], e["to"], e["rel_type"]) for e in rows(both, "edges")}
        assert edges == {
            (dc, esx, "located_in"), (esx, vm, "runs_on"), (vm, inst, "runs_on"), (inst, app, "contains"),
        }  # fmt: skip

        impact = await _graph(api, vm, "?direction=impact")
        assert {n["name"] for n in rows(impact, "nodes")} == {"g-vm", "g-inst", "g-app"}
        assert rows(impact, "nodes")[0]["dependency_depth"] is None
        deps = await _graph(api, vm, "?direction=dependencies&depth=1")
        assert {n["name"] for n in rows(deps, "nodes")} == {"g-vm", "g-esx"}
        assert {(e["from"], e["to"]) for e in rows(deps, "edges")} == {(esx, vm)}
        for bad in ("direction=sideways", "depth=0", "depth=21", "max_nodes=1", "max_nodes=501"):
            assert (await api("GET", f"/cis/{vm}/graph?{bad}")).status == 422, bad

    run(Settings(database_url=database), scenario)


def test_the_graph_keeps_at_most_max_nodes_nearest_first(database: str) -> None:
    async def scenario(api: Api) -> None:
        esx = await _ci(api, "b-esx", "server")
        vms = [await _ci(api, f"b-vm-{n:02}", "virtual_machine") for n in range(12)]
        for vm in vms:
            await _rel(api, "runs_on", vm, esx)
        inst = await _ci(api, "b-inst", "application_instance", ha_mode="none")
        await _rel(api, "runs_on", inst, vms[0])

        full = await _graph(api, esx, "?direction=impact")
        assert full["total"] == 13 and full["truncated"] is False and len(rows(full, "nodes")) == 14

        cut = await _graph(api, esx, "?direction=impact&max_nodes=5")
        nodes = rows(cut, "nodes")
        assert cut["total"] == 13 and cut["truncated"] is True and len(nodes) == 5
        assert nodes[0]["id"] == esx
        assert [n["name"] for n in nodes[1:]] == ["b-vm-00", "b-vm-01", "b-vm-02", "b-vm-03"]  # depth 1, by name
        keys = {str(n["key"]) for n in nodes}
        for e in rows(cut, "edges"):
            assert e["from"] in keys and e["to"] in keys, e
        assert len(rows(cut, "edges")) == 4

    run(Settings(database_url=database), scenario)


# --- Read isolation --------------------------------------------------------------------------------------------------


def test_hidden_items_are_counted_never_named_in_dependencies_and_graph(database: str, key: TestKey) -> None:
    """The estate of tests/test_tenancy_rls.py: alpha-app2 (unit A) depends on zeta-app (unit B), which contains
    zeta-inst, which runs on it-esx (the shared infrastructure)."""
    e = build(database)
    alma = token(key, "alma", "product-owner")
    ada = token(key, "ada", "admin")

    async def scenario(api: Api) -> None:
        mine = ok(await api("GET", f"/cis/{e.alpha_app2}/dependencies", token=alma))
        assert mine["hidden"] == 2  # zeta-app and zeta-inst
        deps = by_name(mine)
        assert set(deps) == {"it-esx"}  # the walk crosses unit B and finds the shared server behind it
        assert deps["it-esx"]["depth"] == 3 and deps["it-esx"]["path"] == [e.alpha_app2, None, None, e.it_esx]
        assert deps["it-esx"]["via"] == ["depends_on", "contains", "runs_on"]
        assert_no_leak(e, "dependencies", Answer(200, {}, mine))

        everything = ok(await api("GET", f"/cis/{e.alpha_app2}/dependencies", token=ada))
        assert "hidden" not in everything
        assert {"zeta-app", "zeta-inst", "it-esx"} <= set(by_name(everything))

        # The impact graph of the shared server: unit B's items are nodes without id, name or class.
        graph = ok(await api("GET", f"/cis/{e.it_esx}/graph?direction=impact", token=alma))
        assert_no_leak(e, "graph", Answer(200, {}, graph))
        assert graph["hidden"] == 2 and graph["total"] == 5
        nodes = rows(graph, "nodes")
        hidden = [n for n in nodes if n["hidden"]]
        assert len(hidden) == 2
        for n in hidden:
            assert n["id"] is None and n["name"] is None and n["class"] is None
            assert str(n["key"]).startswith("hidden-")
        shown = {str(n["name"]): n for n in nodes if not n["hidden"]}
        assert {"it-esx", "alpha-inst", "alpha-app", "alpha-app2"} == set(shown)
        assert shown["alpha-app2"]["impact_depth"] == 3
        # alpha-app2 hangs on the hidden zeta-app, which hangs on the hidden zeta-inst, which hangs on it-esx.
        edges = {(x["from"], x["to"]) for x in rows(graph, "edges")}
        keys = {str(n["key"]) for n in nodes}
        assert all(f in keys and t in keys for f, t in edges)
        into_app2 = [f for f, t in edges if t == e.alpha_app2]
        assert len(into_app2) == 1 and into_app2[0].startswith("hidden-")
        assert (e.it_esx, e.alpha_inst) in edges and (e.alpha_inst, e.alpha_app) in edges
        assert any(f == e.it_esx and t.startswith("hidden-") for f, t in edges)

        admin = ok(await api("GET", f"/cis/{e.it_esx}/graph?direction=impact", token=ada))
        assert admin["hidden"] == 0 and "zeta-app" in {n["name"] for n in rows(admin, "nodes")}

        # A CI of unit B: 404, as an unknown id.
        for path in ("dependencies", "graph"):
            assert (await api("GET", f"/cis/{e.zeta_app}/{path}", token=alma)).status == 404

    run(oidc(database), scenario, FakeIssuer([key]))


def test_a_hidden_item_with_nothing_readable_behind_it_is_only_counted(database: str, key: TestKey) -> None:
    """A VM of unit B on the shared server, with nothing of unit A behind it: not a node of alma's graph (it would
    tell that the server runs one more item and by which relationship), but still in `hidden`."""
    e = build(database)
    zeta = {"X-Actor": "zeta-actor", "X-Change-Reason": "zeta leaf"}

    async def setup(api: Api) -> str:
        body = {"class": "virtual_machine", "name": "zeta-leaf-vm", "organization_id": e.health, "lifecycle": "active"}
        vm = str(ok(await api("POST", "/cis", body=body, headers=zeta), 201)["id"])
        link = {"rel_type": "runs_on", "source_id": vm, "target_id": e.it_esx}
        ok(await api("POST", "/relationships", body=link, headers=zeta), 201)
        return vm

    vm = run(Settings(database_url=database), setup)
    alma = token(key, "alma", "product-owner")
    ada = token(key, "ada", "admin")

    async def scenario(api: Api) -> None:
        graph = ok(await api("GET", f"/cis/{e.it_esx}/graph?direction=impact", token=alma))
        assert_no_leak(e, "graph", Answer(200, {}, graph))
        assert vm not in str(graph) and "zeta-leaf-vm" not in str(graph)
        assert graph["hidden"] == 3 and graph["total"] == 6  # zeta-inst, zeta-app and the VM
        assert graph["truncated"] is False
        nodes = rows(graph, "nodes")
        hidden = [n for n in nodes if n["hidden"]]
        assert len(hidden) == 2  # zeta-inst and zeta-app, on the path of alpha-app2
        assert sorted(str(n["key"]) for n in hidden) == ["hidden-1", "hidden-2"]
        # numbered by depth: the one next to the server first
        assert {str(n["key"]): n["impact_depth"] for n in hidden} == {"hidden-1": 1, "hidden-2": 2}
        out_of_esx = [t for f, t in {(x["from"], x["to"]) for x in rows(graph, "edges")} if f == e.it_esx]
        assert sorted(out_of_esx) == sorted([e.alpha_inst, "hidden-1"])

        admin = ok(await api("GET", f"/cis/{e.it_esx}/graph?direction=impact", token=ada))
        assert admin["hidden"] == 0 and "zeta-leaf-vm" in {n["name"] for n in rows(admin, "nodes")}

    run(oidc(database), scenario, FakeIssuer([key]))


def test_the_dependency_walk_has_its_own_definer_wrapper(database: str) -> None:
    """`cmdb.impacted_by_set_full` stays as in migration 0016; the dependency walk runs through
    `cmdb.depends_on_set_full`."""
    with psycopg.connect(database) as conn:
        names = conn.execute(
            b"select p.proname, p.prosecdef, pg_get_function_identity_arguments(p.oid) "
            b"from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            b"where n.nspname = 'cmdb' and p.proname in ('impacted_by_set_full', 'depends_on_set', "
            b"'depends_on_set_full') order by p.proname"
        ).fetchall()
        assert names == [
            ("depends_on_set", False, "p_cis uuid[], p_max_depth integer"),
            ("depends_on_set_full", True, "p_cis uuid[], p_max_depth integer"),
            ("impacted_by_set_full", True, "p_cis uuid[], p_max_depth integer"),
        ]
        got = conn.execute(b"select count(*) from cmdb.depends_on_set_full(array[gen_random_uuid()], 3)").fetchone()
        assert got == (0,)


# --- Plan check on the large seed ------------------------------------------------------------------------------------

LIMIT_MS = 5_000


def test_dependencies_and_graph_on_the_large_seed(postgres: Postgres) -> None:
    """The dependencies of an application and a business service, and the graph from the widest walk (a datacenter)
    and from an ESXi host, on the large seed. Set CAIRN_GRAPH_EXPLAIN to a file name to keep the plans
    (docs/data-access.md rule 7)."""
    url = _new_database(postgres, "deps_large")
    assert demo.load(url, large=True) >= 5_000
    plans: list[str] = []
    with psycopg.connect(url) as conn:

        def ci(name: str) -> object:
            row = conn.execute(b"select id from cmdb.ci where name = %s", (name,)).fetchone()
            assert row is not None, name
            return row[0]

        def timed(label: str, statement: str, params: dict[str, object]) -> dict[str, object]:
            start = time.perf_counter()
            got = conn.execute(statement.encode(), params).fetchone()
            elapsed = (time.perf_counter() - start) * 1000
            assert got is not None and got[0] is not None, label
            assert elapsed < LIMIT_MS, f"{label}: {elapsed:.0f} ms"
            plan = conn.execute(b"explain (analyze, buffers) " + statement.encode(), params).fetchall()
            plans.append(f"-- {label} ({elapsed:.0f} ms)\n" + "\n".join(str(r[0]) for r in plan))
            return as_dict(got[0])

        app = ci("demo-big-app-0001")
        deps = timed("dependencies of demo-big-app-0001", store.DEPENDENCIES, {"id": app, "max_depth": 10})
        assert len(rows(deps, "dependencies")) > 0
        svc_row = conn.execute(
            b"select c.id from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id "
            b"where k.code = 'business_service' and c.name like 'demo-big-%%' order by c.name limit 1"
        ).fetchone()
        assert svc_row is not None
        timed("dependencies of the first business service", store.DEPENDENCIES, {"id": svc_row[0], "max_depth": 10})
        for name, direction in (("demo-big-dc-1", "impact"), ("demo-big-srv-0001", "both")):
            params = {"id": ci(name), "direction": direction, "max_depth": 3, "max_nodes": 200}
            graph = timed(f"graph of {name}, {direction}, depth 3", store.GRAPH, params)
            assert len(rows(graph, "nodes")) <= 200
            if name == "demo-big-dc-1":
                assert graph["truncated"] is True
        # The walk itself, inlined (EXPLAIN of the wrapper shows only a Function Scan).
        plan = conn.execute(
            b"explain (analyze, buffers) select * from cmdb.depends_on_set(array[%s::uuid], 10)", (app,)
        ).fetchall()
        plans.append("-- cmdb.depends_on_set from demo-big-app-0001, inlined\n" + "\n".join(str(r[0]) for r in plan))
    out = os.environ.get("CAIRN_GRAPH_EXPLAIN")
    if out:
        Path(out).write_text("\n\n".join(plans) + "\n", encoding="utf-8")

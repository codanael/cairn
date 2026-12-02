"""Intent #16: describe high availability and find single points of failure."""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

from collections.abc import Awaitable, Callable

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "opentelemetry.sdk"):
        pytest.importorskip(_module)

import test_cmdb
from http_client import Reply
from test_cmdb import as_dict, link, make, new_ci, scalar, with_app

database = test_cmdb.database  # the fixture: a fresh database with every migration

Api = Callable[..., Awaitable[Reply]]
MODES = ["none", "active_active", "active_passive", "vm_restart", "cluster", "container_replicas"]


async def instance(api: Api, name: str, mode: str | None, *hosts: str) -> str:
    """An application with one instance running on `hosts` (ids of hosts or clusters)."""
    attrs: dict[str, object] = {} if mode is None else {"ha_mode": mode}
    inst = await make(api, "application_instance", f"{name}-inst", **attrs)
    app = await make(api, "application", name)
    assert (await link(api, "contains", app, inst)).status == 201
    for h in hosts:
        assert (await link(api, "runs_on", inst, h)).status == 201
    return app


def nm(row: dict[str, object], key: str) -> object:
    return as_dict(row[key])["name"]


async def impact(api: Api, ci: str) -> dict[str, dict[str, object]]:
    reply = await api("GET", f"/cis/{ci}/impact")
    assert reply.status == 200, reply.body
    return {str(x["name"]): x for x in as_dict(reply.body)["impacted"]}  # type: ignore[attr-defined]


async def host_in(api: Api, name: str, dc: str, cls: str = "server") -> str:
    host = await make(api, cls, name)
    assert (await link(api, "located_in", host, dc)).status == 201
    return host


def test_ac1_datacenter_class_and_hosts_link_to_it(database: str) -> None:
    assert scalar(database, "select count(*) from cmdb.ci_class where code = 'datacenter' and not is_abstract") == 1

    async def scenario(api: Api) -> None:
        dc = await make(api, "datacenter", "dc1")
        for cls in ("server", "virtual_machine"):
            assert (await link(api, "located_in", await make(api, cls, f"h-{cls}"), dc)).status == 201
        other = await make(api, "application", "app")
        assert (await link(api, "located_in", other, dc)).status == 422

    with_app(database, scenario)


def test_ac2_cluster_classes_are_data_and_hosts_join_them(database: str) -> None:
    codes = scalar(
        database,
        "select string_agg(code, ',' order by code) from cmdb.ci_class "
        "where path <@ 'ci.cluster'::ltree and not is_abstract",
    )
    assert codes == "openshift_workload,redhat_cluster,vmware_cluster,windows_cluster"

    async def scenario(api: Api) -> None:
        vm = await make(api, "virtual_machine", "vm")
        srv = await make(api, "server", "srv")
        for cls, attrs in (
            ("vmware_cluster", {"ha_enabled": True}),
            ("redhat_cluster", {}),
            ("windows_cluster", {}),
            ("openshift_workload", {"replicas": 3}),
        ):
            cluster = await make(api, cls, f"c-{cls}", **attrs)
            assert (await link(api, "member_of", vm, cluster)).status == 201
            assert (await link(api, "member_of", srv, cluster)).status == 201
        assert (await new_ci(api, "openshift_workload", "bad", replicas="three")).status == 422
        assert (await new_ci(api, "redhat_cluster", "bad", replicas=2)).status == 422
        assert (await new_ci(api, "cluster", "abstract")).status == 422

    with_app(database, scenario)


def test_ac3_ha_mode_accepts_the_six_modes_and_nothing_else(database: str) -> None:
    async def scenario(api: Api) -> None:
        for mode in MODES:
            assert (await new_ci(api, "application_instance", f"i-{mode}", ha_mode=mode)).status == 201
        assert (await new_ci(api, "application_instance", "bad", ha_mode="magic")).status == 422
        inst = await make(api, "application_instance", "patched")
        patched = await api("PATCH", f"/cis/{inst}", {"attrs": {"ha_mode": "cluster"}})
        assert as_dict(as_dict(patched.body)["attrs"])["ha_mode"] == "cluster"

    with_app(database, scenario)


def test_ac4_report_lists_single_points_with_path_and_skips_redundant_apps(database: str) -> None:
    async def scenario(api: Api) -> None:
        dc1, dc2 = await make(api, "datacenter", "dc1"), await make(api, "datacenter", "dc2")
        s1, s2 = await host_in(api, "s1", dc1), await host_in(api, "s2", dc2)
        solo = await instance(api, "solo", "none", s1)
        await instance(api, "pair", "active_active", s1, s2)
        svc = await make(api, "business_service", "shop")
        assert (await link(api, "depends_on", svc, solo)).status == 201
        reply = await api("GET", "/reports/single-points-of-failure")
        assert reply.status == 200, reply.body
        rows = [as_dict(r) for r in reply.body]  # type: ignore[attr-defined]
        stops = {(nm(r, "ci"), nm(r, "single_point_of_failure")) for r in rows if r["outcome"] == "stops"}
        assert stops == {("solo", "s1"), ("solo", "dc1"), ("shop", "s1"), ("shop", "dc1")}
        shop = next(r for r in rows if (nm(r, "ci"), nm(r, "single_point_of_failure")) == ("shop", "s1"))
        path = [as_dict(p)["name"] for p in shop["path"]]  # type: ignore[attr-defined]
        assert path == ["shop", "solo", "solo-inst", "s1"]
        assert not [r for r in rows if as_dict(r["ci"])["name"] == "pair"]

    with_app(database, scenario)


def test_ac5_impact_says_stops_or_keeps_working_from_stored_ha_data(database: str) -> None:
    async def scenario(api: Api) -> None:
        dc1, dc2 = await make(api, "datacenter", "dc1"), await make(api, "datacenter", "dc2")
        s1, _s2 = await host_in(api, "s1", dc1), await host_in(api, "s2", dc2)
        vm1, vm2 = await host_in(api, "vm1", dc1, "virtual_machine"), await host_in(api, "vm2", dc2, "virtual_machine")
        await instance(api, "aa", "active_active", vm1, vm2)
        await instance(api, "single", "none", vm1)
        await instance(api, "ap-same-dc", "active_passive", vm1, await host_in(api, "vm3", dc1, "virtual_machine"))
        # VMware HA: VM on s1, cluster of s1 and s2
        esx1, esx2 = await host_in(api, "esx1", dc1), await host_in(api, "esx2", dc2)
        vc = await make(api, "vmware_cluster", "vc", ha_enabled=True)
        for h in (esx1, esx2):
            assert (await link(api, "member_of", h, vc)).status == 201
        vm = await make(api, "virtual_machine", "vm-ha")
        assert (await link(api, "runs_on", vm, esx1)).status == 201
        assert (await link(api, "member_of", vm, vc)).status == 201
        await instance(api, "vmha", "vm_restart", vm)
        # OpenShift: 3 replicas on two nodes, and 1 replica
        n1, n2 = await host_in(api, "n1", dc1), await host_in(api, "n2", dc2)
        os3 = await make(api, "openshift_workload", "os3", replicas=3)
        os1 = await make(api, "openshift_workload", "os1", replicas=1)
        for w in (os3, os1):
            for n in (n1, n2):
                assert (await link(api, "member_of", n, w)).status == 201
        await instance(api, "pods", "container_replicas", os3)
        await instance(api, "onepod", "container_replicas", os1)
        # Red Hat cluster
        rh = await make(api, "redhat_cluster", "rh")
        for n in (n1, n2):
            assert (await link(api, "member_of", n, rh)).status == 201
        await instance(api, "clustered", "cluster", rh)

        out = await impact(api, s1)
        assert out == {} or "single" not in out  # s1 hosts no instance directly
        out = await impact(api, vm1)
        assert out["aa"]["outcome"] == "keeps_working" and out["single"]["outcome"] == "stops"
        out = await impact(api, dc1)
        assert out["aa"]["outcome"] == "keeps_working" and out["single"]["outcome"] == "stops"
        assert out["ap-same-dc"]["outcome"] == "stops"
        assert out["vmha"]["outcome"] == "keeps_working" and out["vmha"]["reason"]
        assert out["pods"]["outcome"] == "keeps_working" and out["onepod"]["outcome"] == "stops"
        assert out["clustered"]["outcome"] == "keeps_working"
        out = await impact(api, esx1)
        assert out["vmha"]["outcome"] == "keeps_working"
        # both datacenters, together: nothing survives
        both = await api("GET", f"/cis/{dc1}/impact", query=f"also_failing={dc2}")
        by_name = {str(x["name"]): x for x in as_dict(both.body)["impacted"]}  # type: ignore[attr-defined]
        assert by_name["aa"]["outcome"] == "stops" and by_name["vmha"]["outcome"] == "stops"

    with_app(database, scenario)


def test_ac6_missing_ha_data_is_unknown_never_safe(database: str) -> None:
    async def scenario(api: Api) -> None:
        dc = await make(api, "datacenter", "dc")
        s1, s2 = await host_in(api, "s1", dc), await host_in(api, "s2", dc)
        await instance(api, "nomode", None, s1)
        await instance(api, "noreplicas", "container_replicas", s2)
        vc = await make(api, "vmware_cluster", "vc")  # ha_enabled not set
        vm = await make(api, "virtual_machine", "vm")
        assert (await link(api, "runs_on", vm, s1)).status == 201
        assert (await link(api, "member_of", vm, vc)).status == 201
        assert (await link(api, "member_of", s1, vc)).status == 201
        await instance(api, "vmunknown", "vm_restart", vm)
        unplaced = await make(api, "application_instance", "unplaced", ha_mode="none")
        app = await make(api, "application", "unplaced-app")
        assert (await link(api, "contains", app, unplaced)).status == 201
        out = await impact(api, s1)
        assert out["nomode"]["outcome"] == "unknown" and out["vmunknown"]["outcome"] == "unknown"
        assert (await impact(api, s2))["noreplicas"]["outcome"] == "unknown"
        rows = [as_dict(r) for r in (await api("GET", "/reports/single-points-of-failure")).body]  # type: ignore[attr-defined]
        outcomes = {as_dict(r["ci"])["name"]: r["outcome"] for r in rows}
        assert outcomes["nomode"] == "unknown" and outcomes["unplaced"] == "unknown"
        assert not [r for r in rows if r["outcome"] not in ("stops", "unknown")]

    with_app(database, scenario)

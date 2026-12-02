"""Review of PR #18 for intent #16: failed clusters, instances without a live host, path depth."""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "opentelemetry.sdk"):
        pytest.importorskip(_module)

import test_cmdb
from test_cmdb import as_dict, link, make, scalar, with_app
from test_high_availability import Api, host_in, impact, instance, nm

database = test_cmdb.database


def test_review_failing_a_cluster_loses_every_member_and_what_runs_on_it(database: str) -> None:
    async def scenario(api: Api) -> None:
        dc1, dc2 = await make(api, "datacenter", "dc1"), await make(api, "datacenter", "dc2")
        n1, n2 = await host_in(api, "n1", dc1), await host_in(api, "n2", dc2)
        wc = await make(api, "windows_cluster", "wc")  # a plain cluster class, hosts are members
        for n in (n1, n2):
            assert (await link(api, "member_of", n, wc)).status == 201
        await instance(api, "on-cluster", "cluster", wc)
        await instance(api, "on-cluster-none", "none", wc)
        out = await impact(api, wc)
        assert out["on-cluster"]["outcome"] == "stops"
        assert out["on-cluster-none"]["outcome"] == "stops"
        # one node alone is survivable, the cluster as a whole is not
        assert (await impact(api, n1))["on-cluster"]["outcome"] == "keeps_working"

    with_app(database, scenario)


def test_review_instance_whose_only_host_is_deleted_is_reported_unknown(database: str) -> None:
    async def scenario(api: Api) -> None:
        dc = await make(api, "datacenter", "dc")
        host = await host_in(api, "gone", dc)
        await instance(api, "orphan", "none", host)
        assert (await api("DELETE", f"/cis/{host}")).status == 204
        rows = [as_dict(r) for r in (await api("GET", "/reports/single-points-of-failure")).body]  # type: ignore[attr-defined]
        assert {nm(r, "ci"): r["outcome"] for r in rows}["orphan-inst"] == "unknown"

    with_app(database, scenario)


def test_review_single_points_of_failure_takes_the_path_depth_as_a_parameter(database: str) -> None:
    assert scalar(database, "select count(*) from cmdb.single_points_of_failure(1)") == 0

"""APIs and the CIs that expose them, step 1: the screens (design note `design-api-exposure.md`, section 4).

- `GET /cis/{ci_id}/apis` on an API gives `runs_at`: the live instances of its providers (the items that are an
  `instance_of` a provider), each with its environment and what it `runs_on`.
- The same read on an application gives, in `provides` and `consumes`, the APIs of the components it `contains`, each
  with the component (`via_id`, `via_name`).
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

from collections.abc import Iterator

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

from cairn.config import Settings
from test_api_map import _fresh, dicts, item, link
from test_auth import Api, as_dict, run
from test_recon_match import new_ci, new_org, ok

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "api exposure test"}


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _fresh(postgres, "api_exposure")


def test_an_api_says_where_it_runs_and_an_application_lists_its_apis(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await new_org(api, "Payments")
        pay = await item(api, "api", "payments-api v2", org, style="rest", version_major=2)
        backend = await item(api, "component", "payments-backend", org)
        ui = await item(api, "component", "checkout-ui", org)
        app = await new_ci(api, "application", "payments", org)
        shop = await new_ci(api, "application", "shop", org)
        ok(await link(api, "contains", app, backend), 201)
        ok(await link(api, "contains", shop, ui), 201)
        ok(await link(api, "provides", backend, pay), 201)
        ok(await link(api, "consumes", ui, pay, criticality="degraded"), 201)

        body = {"class": "application_instance", "name": "payments-backend prod", "organization_id": org,
                "lifecycle": "active", "attrs": {"environment": "prod"}}  # fmt: skip
        prod = str(ok(await api("POST", "/cis", body=body, headers=ACTOR), 201)["id"])
        wl = await new_ci(api, "openshift_workload", "payments-backend-wl", org)
        gone = await new_ci(api, "application_instance", "payments-backend old", org)
        vm = await new_ci(api, "virtual_machine", "vm-pay-01", org)
        ok(await link(api, "instance_of", prod, backend), 201)
        ok(await link(api, "instance_of", wl, backend), 201)
        ok(await link(api, "instance_of", gone, backend), 201)
        ok(await link(api, "runs_on", prod, vm), 201)
        assert (await api("DELETE", f"/cis/{gone}", headers=ACTOR)).status == 204

        found = as_dict(ok(await api("GET", f"/cis/{pay}/apis")))
        runs = {str(r["name"]): r for r in dicts(found["runs_at"])}
        assert {"payments-backend prod", "payments-backend-wl"} <= set(runs)
        assert "payments-backend old" not in runs, "a deleted instance is not listed"
        at_prod = runs["payments-backend prod"]
        assert at_prod["environment"] == "prod" and at_prod["class"] == "application_instance"
        assert at_prod["provider_id"] == backend and at_prod["provider_name"] == "payments-backend"
        assert [h["name"] for h in dicts(at_prod["runs_on"])] == ["vm-pay-01"]
        assert dicts(runs["payments-backend-wl"]["runs_on"]) == []

        mine = as_dict(ok(await api("GET", f"/cis/{app}/apis")))
        provided = dicts(mine["provides"])
        assert [(p["name"], p["via_id"], p["via_name"]) for p in provided] == [
            ("payments-api v2", backend, "payments-backend")
        ]
        assert dicts(mine["runs_at"]) == [], "only an API runs somewhere"
        theirs = as_dict(ok(await api("GET", f"/cis/{shop}/apis")))
        consumed = dicts(theirs["consumes"])
        assert [(c["name"], c["via_name"], c["criticality"]) for c in consumed] == [
            ("payments-api v2", "checkout-ui", "degraded")
        ]

        # A component keeps its own links, with no component in between.
        own = as_dict(ok(await api("GET", f"/cis/{backend}/apis")))
        assert [(p["name"], p["via_id"]) for p in dicts(own["provides"])] == [("payments-api v2", None)]

    run(Settings(database_url=database), scenario)

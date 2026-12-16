"""APIs and the CIs that expose them, step 2 (migration 0072, ADR 0065).

- An application may provide and consume an API, when its components are not in Cairn. Impact goes through it as
  through a component: its instance down, the application down, the API down, the consumers hit.
- The API page lists the application as a provider, and the application instances it contains as where the API runs.
- Two data quality rules: an active API with no live provider, and an active API with several providers.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

from collections.abc import Iterator

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

from cairn.config import Settings
from test_api_map import _fresh, dicts, hits, item, link
from test_auth import Api, as_dict, run
from test_quality_rules import findings, run_now
from test_recon_match import new_ci, new_org, ok, refused, scalar

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "api provider test"}


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _fresh(postgres, "api_app_provider")


def test_an_application_provides_and_consumes_an_api(database: str) -> None:
    assert scalar(database, "select count(*) from metamodel.history") == 0, "the rules are built-in"

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Payments")
        pay = await item(api, "api", "card-gateway v1", org, style="soap", version_major=1)
        bought = await new_ci(api, "application", "card-gateway", org)
        shop = await new_ci(api, "application", "shop", org)
        body = {"class": "application_instance", "name": "card-gateway prod", "organization_id": org,
                "lifecycle": "active", "attrs": {"environment": "prod"}}  # fmt: skip
        prod = str(ok(await api("POST", "/cis", body=body, headers=ACTOR), 201)["id"])
        vm = await new_ci(api, "virtual_machine", "vm-card-01", org)
        ok(await link(api, "contains", bought, prod), 201)
        ok(await link(api, "runs_on", prod, vm), 201)

        ok(await link(api, "provides", bought, pay), 201)
        ok(await link(api, "consumes", shop, pay, criticality="blocking", protocol="https"), 201)
        refused(await link(api, "provides", pay, bought), 422, "no rule")
        refused(await link(api, "consumes", prod, pay), 422, "no rule")

        found = as_dict(ok(await api("GET", f"/cis/{pay}/apis")))
        assert [(p["name"], p["class"]) for p in dicts(found["providers"])] == [("card-gateway", "application")]
        assert [(c["name"], c["criticality"]) for c in dicts(found["consumers"])] == [("shop", "blocking")]
        runs = dicts(found["runs_at"])
        assert [(r["name"], r["environment"], r["provider_name"]) for r in runs] == [
            ("card-gateway prod", "prod", "card-gateway")
        ]
        assert [h["name"] for h in dicts(runs[0]["runs_on"])] == ["vm-card-01"]

        mine = as_dict(ok(await api("GET", f"/cis/{bought}/apis")))
        assert [(p["name"], p["via_id"]) for p in dicts(mine["provides"])] == [("card-gateway v1", None)]

        # The VM down: its instance, the application, the API, and the application that consumes it.
        hit = hits(ok(await api("GET", f"/cis/{vm}/impact")))
        assert {"card-gateway prod", "card-gateway", "card-gateway v1", "shop"} <= set(hit)
        assert hit["shop"]["severity"] == "down"

    run(Settings(database_url=database), scenario)


def test_quality_rules_find_apis_with_no_provider_and_with_several(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await new_org(api, "Payments")
        alone = await item(api, "api", "lonely-api v1", org, style="rest")
        old_only = await item(api, "api", "old-api v1", org, style="rest")
        twice = await item(api, "api", "moving-api v1", org, style="rest")
        fine = await item(api, "api", "fine-api v1", org, style="rest")
        a = await item(api, "component", "new-backend", org)
        b = await item(api, "component", "old-backend", org)
        body = {"class": "component", "name": "retired-backend", "organization_id": org, "lifecycle": "retired"}
        retired = str(ok(await api("POST", "/cis", body=body, headers=ACTOR), 201)["id"])
        ok(await link(api, "provides", retired, old_only), 201)
        ok(await link(api, "provides", a, twice), 201)
        ok(await link(api, "provides", b, twice), 201)
        ok(await link(api, "provides", a, fine), 201)
        assert alone

    run(Settings(database_url=database), scenario)
    run_now(database)
    no_provider = findings(database, "api-without-provider")
    assert {"lonely-api v1", "old-api v1"} <= set(no_provider), no_provider
    assert "fine-api v1" not in no_provider and "moving-api v1" not in no_provider
    several = findings(database, "api-with-several-providers")
    assert set(several) == {"moving-api v1"}, several
    states = scalar(
        database,
        "select jsonb_object_agg(code, state) from reporting.quality_rule"
        " where code in ('api-without-provider', 'api-with-several-providers')",
    )
    assert states == {"api-without-provider": "ok", "api-with-several-providers": "ok"}

"""Application delivery sources, step 3: the API map, by hand (roadmap 8.10, ADR 0051, migration 0055).

- The class `api`, its lists and attributes, the types `provides` and `consumes` (with attributes on `consumes`) and
  their rules are metamodel data, seeded without history.
- A bad provider takes its API down, and a down API hits its consumers, their instances, applications and services.
  The criticality of a `consumes` link softens it: `degraded` never makes the consumer down, `optional` stops the
  walk.
- `GET /cis/{ci_id}/apis` lists the APIs of a component, and the providers, consumers and other versions of an API.
- `GET /cis/{ci_id}/api-map` gives the links around an item as a bounded graph, as the caller.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import time
from collections.abc import Iterator

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn import demo, migrate
from cairn.config import Settings
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_recon_match import new_ci, new_org, ok, refused, scalar, user
from test_tenancy_rls import assert_no_leak, build

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "api map test"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("api-map-key-1")


def _fresh(postgres: Postgres, prefix: str) -> str:
    name = f"{prefix}_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    return url


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _fresh(postgres, "api_map")


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


def rows(reply: Answer) -> list[dict[str, object]]:
    assert reply.status == 200, (reply.status, reply.body)
    assert isinstance(reply.body, list), reply.body
    return [as_dict(x) for x in reply.body]


def dicts(value: object) -> list[dict[str, object]]:
    assert isinstance(value, list), value
    return [as_dict(x) for x in value]


async def item(
    api: Api, cls: str, name: str, org: str, token: str | None = None, identifiers: list[dict[str, str]] | None = None,
    **attrs: object,
) -> str:  # fmt: skip
    body = {"class": cls, "name": name, "organization_id": org, "lifecycle": "active", "attrs": attrs,
            "identifiers": identifiers or []}  # fmt: skip
    return str(ok(await api("POST", "/cis", body=body, headers=None if token else ACTOR, token=token), 201)["id"])


async def link(api: Api, rel: str, source: str, target: str, token: str | None = None, **attrs: object) -> Answer:
    body = {"rel_type": rel, "source_id": source, "target_id": target, "attrs": attrs}
    return await api("POST", "/relationships", body=body, headers=None if token else ACTOR, token=token)


def hits(impact: dict[str, object]) -> dict[str, dict[str, object]]:
    return {str(x["name"]): x for x in dicts(impact["impacted"])}


# --- AC1: the metamodel data -----------------------------------------------------------------------------------------


def test_ac1_the_class_its_lists_the_types_and_the_rules_are_data(database: str) -> None:
    assert scalar(database, "select path::text from cmdb.ci_class where code = 'api'") == "ci.api"
    flows = scalar(
        database,
        "select jsonb_object_agg(code, impact_flows) from cmdb.rel_type where code in ('provides', 'consumes')",
    )
    assert flows == {"provides": "to_target", "consumes": "to_source"}
    assert scalar(database, "select normalize from cmdb.identifier_kind where code = 'api_id'") == "exact"
    assert scalar(database, "select count(*) from metamodel.history") == 0

    async def scenario(api: Api) -> None:
        attrs = {str(a["code"]): a for a in rows(await api("GET", "/classes/api/attributes"))}
        assert {"style", "version_major", "spec_url", "base_path", "visibility"} <= set(attrs)
        assert attrs["style"]["data_type"] == "lookup" and attrs["version_major"]["data_type"] == "int"
        assert attrs["spec_url"]["data_type"] == "url"
        lists = json.dumps((await api("GET", "/lookup-lists")).body)
        for word in ("api_style", "GraphQL", "api_visibility", "consumer_criticality", "Optional", "api_auth"):
            assert word in lists, word
        meta = as_dict(ok(await api("GET", "/metamodel")))
        consumes = next(t for t in dicts(meta["rel_types"]) if t["code"] == "consumes")
        codes = {str(a["code"]) for a in dicts(consumes["attributes"])}
        assert {"criticality", "protocol", "auth", "since_version", "notes"} <= codes

        org = await new_org(api, "Payments")
        pay = await item(api, "api", "payments-api v2", org, style="rest", version_major=2,
                         spec_url="https://git.example/pay/openapi.json", visibility="internal")  # fmt: skip
        refused(await api("POST", "/cis", body={"class": "api", "name": "bad", "organization_id": org,
                                                "attrs": {"style": "kafka"}}, headers=ACTOR), 422)  # fmt: skip
        provider = await item(api, "component", "payments-backend", org)
        consumer = await item(api, "component", "checkout-ui", org)
        app = await new_ci(api, "application", "checkout", org)
        ok(await link(api, "provides", provider, pay), 201)
        ok(await link(api, "consumes", consumer, pay, criticality="blocking", protocol="https", auth="oauth2",
                      since_version="3.1", notes="payment step"), 201)  # fmt: skip
        refused(await link(api, "consumes", provider, pay, criticality="sometimes"), 422)
        refused(await link(api, "consumes", provider, pay, colour="red"), 422)
        refused(await link(api, "provides", pay, provider), 422, "no rule")
        refused(await link(api, "consumes", app, pay), 422, "no rule")

        mine = [r for r in rows(await api("GET", f"/cis/{pay}/relationships"))]
        labels = {(r["label"], as_dict(r["ci"])["name"]) for r in mine}
        assert {("is provided by", "payments-backend"), ("is consumed by", "checkout-ui")} <= labels

    run(open_mode(database), scenario)


# --- AC2: impact through an API, softened by the criticality of each consumer ---------------------------------------


def test_ac2_a_down_api_hits_its_consumers_as_their_criticality_says(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await new_org(api, "Payments")
        pay = await item(api, "api", "payments-api v2", org, version_major=2)
        provider = await item(api, "component", "payments-backend", org)
        blocking = await item(api, "component", "checkout-backend", org)
        degraded = await item(api, "component", "loyalty-backend", org)
        optional = await item(api, "component", "report-batch", org)
        unset = await item(api, "component", "refund-backend", org)
        ok(await link(api, "provides", provider, pay), 201)
        ok(await link(api, "consumes", blocking, pay, criticality="blocking"), 201)
        ok(await link(api, "consumes", degraded, pay, criticality="degraded"), 201)
        ok(await link(api, "consumes", optional, pay, criticality="optional"), 201)
        ok(await link(api, "consumes", unset, pay), 201)
        # Each consumer runs in an instance of its own application, which serves a business service.
        for comp, name in ((blocking, "checkout"), (degraded, "loyalty"), (optional, "report")):
            app = await new_ci(api, "application", name, org)
            inst = await new_ci(api, "application_instance", f"{name}-prod", org)
            svc = await new_ci(api, "business_service", f"{name}-service", org)
            ok(await link(api, "contains", app, inst), 201)
            ok(await link(api, "instance_of", inst, comp), 201)
            ok(await link(api, "depends_on", svc, app), 201)

        # The provider is bad: the API is down, and so on down the chain.
        hit = hits(ok(await api("GET", f"/cis/{provider}/impact")))
        assert hit["payments-api v2"]["severity"] == "down"
        assert hit["checkout-backend"]["severity"] == "down"
        assert hit["checkout-backend"]["via"] == ["provides", "consumes"]
        assert hit["refund-backend"]["severity"] == "down"
        for name in ("checkout-prod", "checkout", "checkout-service"):
            assert hit[name]["severity"] == "down", name
        # Degraded: the consumer works with less, and so does what it serves.
        for name in ("loyalty-backend", "loyalty-prod", "loyalty", "loyalty-service"):
            assert hit[name]["severity"] == "degraded", name
        # Optional: the impact stops at the link.
        for name in ("report-batch", "report-prod", "report", "report-service"):
            assert name not in hit, name

        # "What breaks if this API is down", from the API itself.
        hit = hits(ok(await api("GET", f"/cis/{pay}/impact")))
        assert {"checkout-backend", "loyalty-backend", "refund-backend", "checkout-service"} <= set(hit)
        assert "payments-backend" not in hit and "report-batch" not in hit

        # The reverse walk: an optional API is not a dependency.
        needs = {str(x["name"]) for x in dicts(ok(await api("GET", f"/cis/{optional}/dependencies"))["dependencies"])}
        assert "payments-api v2" not in needs
        needs = {str(x["name"]) for x in dicts(ok(await api("GET", f"/cis/{degraded}/dependencies"))["dependencies"])}
        assert {"payments-api v2", "payments-backend"} <= needs

        # The impact graph draws no edge along an optional link.
        graph = ok(await api("GET", f"/cis/{pay}/graph?direction=both"))
        edges = {(str(e["from"]), str(e["to"]), str(e["rel_type"])) for e in dicts(graph["edges"])}
        assert (pay, blocking, "consumes") in edges and (provider, pay, "provides") in edges
        assert (pay, optional, "consumes") not in edges

        # A changed criticality changes the impact at once.
        rel = next(r for r in rows(await api("GET", f"/cis/{optional}/relationships")) if r["rel_type"] == "consumes")
        ok(await api("PATCH", f"/relationships/{rel['id']}", body={"attrs": {"criticality": "blocking"}},
                     headers=ACTOR))  # fmt: skip
        hit = hits(ok(await api("GET", f"/cis/{provider}/impact")))
        assert hit["report-batch"]["severity"] == "down" and hit["report-service"]["severity"] == "down"

        # A planned API carries no impact, as any item that is not operational.
        ok(await api("PATCH", f"/cis/{pay}", body={"lifecycle": "planned"}, headers=ACTOR))
        assert ok(await api("GET", f"/cis/{provider}/impact"))["impacted"] == []

    run(open_mode(database), scenario)


def test_ac2_calls_in_a_cycle_are_walked_once_and_a_soft_link_hides_no_blocking_one(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await new_org(api, "Payments")
        x = await item(api, "api", "x-api v1", org)
        y = await item(api, "api", "y-api v1", org)
        a = await item(api, "component", "a-backend", org)
        b = await item(api, "component", "b-backend", org)
        c = await item(api, "component", "c-backend", org)
        # a provides x, b calls x; b provides y, a calls y: a cycle of calls.
        ok(await link(api, "provides", a, x), 201)
        ok(await link(api, "consumes", b, x, criticality="blocking"), 201)
        ok(await link(api, "provides", b, y), 201)
        ok(await link(api, "consumes", a, y, criticality="blocking"), 201)
        # c calls x (degraded) and y (optional).
        ok(await link(api, "consumes", c, x, criticality="degraded"), 201)
        ok(await link(api, "consumes", c, y, criticality="optional"), 201)

        impacted = dicts(ok(await api("GET", f"/cis/{a}/impact"))["impacted"])
        names = [str(i["name"]) for i in impacted]
        assert sorted(names) == ["b-backend", "c-backend", "x-api v1", "y-api v1"], names
        hit = hits(ok(await api("GET", f"/cis/{a}/impact")))
        assert hit["b-backend"]["severity"] == "down" and hit["y-api v1"]["severity"] == "down"
        assert hit["c-backend"]["severity"] == "degraded"

        needs = [str(x["name"]) for x in dicts(ok(await api("GET", f"/cis/{a}/dependencies"))["dependencies"])]
        assert sorted(needs) == ["b-backend", "x-api v1", "y-api v1"], needs
        needs = [str(x["name"]) for x in dicts(ok(await api("GET", f"/cis/{c}/dependencies"))["dependencies"])]
        assert sorted(needs) == ["a-backend", "b-backend", "x-api v1", "y-api v1"], needs

        found = ok(await api("GET", f"/cis/{a}/api-map?depth=10"))
        nodes = [str(n["name"]) for n in dicts(found["nodes"])]
        assert sorted(nodes) == ["a-backend", "b-backend", "c-backend", "x-api v1", "y-api v1"], nodes
        assert found["total"] == 4 and found["truncated"] is False
        # The optional link is still drawn on the map, with its criticality.
        edges = {(str(e["from"]), str(e["to"])): e for e in dicts(found["edges"])}
        assert as_dict(edges[(y, c)]["attrs"])["criticality"] == "optional"

        # The same consumer with a blocking link to the other down API: down, whatever its degraded link says.
        rel = next(r for r in rows(await api("GET", f"/cis/{c}/relationships"))
                   if r["rel_type"] == "consumes" and as_dict(r["ci"])["id"] == y)  # fmt: skip
        ok(await api("PATCH", f"/relationships/{rel['id']}", body={"attrs": {"criticality": "blocking"}},
                     headers=ACTOR))  # fmt: skip
        hit = hits(ok(await api("GET", f"/cis/{a}/impact")))
        assert hit["c-backend"]["severity"] == "down"

    run(open_mode(database), scenario)


# --- AC3: the APIs of a component, the providers, consumers and versions of an API ----------------------------------


def test_ac3_the_api_lists_of_a_component_and_of_an_api(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await new_org(api, "Payments")
        code = [{"kind": "api_id", "value": "payments-api"}]
        v1 = await item(api, "api", "payments-api v1", org, identifiers=code, version_major=1)
        v2 = await item(api, "api", "payments-api v2", org, identifiers=code, version_major=2)
        v3 = await item(api, "api", "payments-api v3", org, identifiers=code, version_major=3)
        other = await item(api, "api", "orders-api v1", org, identifiers=[{"kind": "api_id", "value": "orders-api"}])
        provider = await item(api, "component", "payments-backend", org)
        consumer = await item(api, "component", "checkout-ui", org)
        ok(await link(api, "provides", provider, v2), 201)
        ok(await link(api, "provides", provider, v1), 201)
        ok(await link(api, "consumes", consumer, v2, criticality="degraded", protocol="https", auth="mtls",
                      since_version="3.1", notes="payment step"), 201)  # fmt: skip
        ok(await link(api, "consumes", consumer, other), 201)
        assert (await api("DELETE", f"/cis/{v3}", headers=ACTOR)).status == 204

        found = ok(await api("GET", f"/cis/{v2}/apis"))
        assert [p["name"] for p in dicts(found["providers"])] == ["payments-backend"]
        consumers = dicts(found["consumers"])
        assert [c["name"] for c in consumers] == ["checkout-ui"]
        c = consumers[0]
        assert (c["criticality"], c["criticality_label"], c["protocol"], c["auth"]) == (
            "degraded", "Degraded", "HTTPS", "Mutual TLS",
        )  # fmt: skip
        assert (c["since_version"], c["notes"], c["class"]) == ("3.1", "payment step", "component")
        assert c["relationship_id"]
        versions = dicts(found["versions"])
        assert [(v["name"], v["version_major"]) for v in versions] == [("payments-api v1", 1)]
        assert found["provides"] == [] and found["consumes"] == []

        found = ok(await api("GET", f"/cis/{provider}/apis"))
        assert [(p["name"], p["version_major"]) for p in dicts(found["provides"])] == [
            ("payments-api v1", 1), ("payments-api v2", 2),
        ]  # fmt: skip
        found = ok(await api("GET", f"/cis/{consumer}/apis"))
        consumes = dicts(found["consumes"])
        assert [a["name"] for a in consumes] == ["orders-api v1", "payments-api v2"]
        assert consumes[0]["criticality"] is None and consumes[0]["version_major"] is None
        assert found["providers"] == [] and found["versions"] == []

        # Another item: empty lists. Unknown: 404.
        app = await new_ci(api, "application", "payments", org)
        found = ok(await api("GET", f"/cis/{app}/apis"))
        assert all(found[k] == [] for k in ("provides", "consumes", "providers", "consumers", "versions"))
        refused(await api("GET", "/cis/00000000-0000-0000-0000-000000000000/apis"), 404)

    run(open_mode(database), scenario)


# --- AC4: the API map ------------------------------------------------------------------------------------------------


def test_ac4_the_api_map_around_an_api_a_component_and_an_application(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await new_org(api, "Payments")
        pay = await item(api, "api", "payments-api v2", org)
        orders = await item(api, "api", "orders-api v1", org)
        backend = await item(api, "component", "payments-backend", org)
        ui = await item(api, "component", "checkout-ui", org)
        order_svc = await item(api, "component", "orders-backend", org)
        app = await new_ci(api, "application", "checkout", org)
        inst = await new_ci(api, "application_instance", "checkout-prod", org)
        ok(await link(api, "provides", backend, pay), 201)
        ok(await link(api, "consumes", ui, pay, criticality="optional", protocol="https"), 201)
        ok(await link(api, "provides", order_svc, orders), 201)
        ok(await link(api, "consumes", backend, orders), 201)
        ok(await link(api, "contains", app, ui), 201)
        ok(await link(api, "contains", app, inst), 201)

        found = ok(await api("GET", f"/cis/{pay}/api-map"))
        nodes = {str(n["name"]): n for n in dicts(found["nodes"])}
        assert dicts(found["nodes"])[0]["name"] == "payments-api v2"
        layers = {name: n["layer"] for name, n in nodes.items()}
        # Left to right as a call goes: the provider of an API, the API, its consumer.
        assert layers["payments-api v2"] == 0 and layers["payments-backend"] == -1 and layers["checkout-ui"] == 1
        assert layers["orders-api v1"] == -2 and layers["orders-backend"] == -3
        assert nodes["orders-backend"]["depth"] == 3
        edges = {(str(e["from"]), str(e["to"]), str(e["rel_type"])): e for e in dicts(found["edges"])}
        assert {(backend, pay, "provides"), (pay, ui, "consumes"), (orders, backend, "consumes"),
                (order_svc, orders, "provides")} == set(edges)  # fmt: skip
        assert edges[(pay, ui, "consumes")]["attrs"] == {"criticality": "optional", "protocol": "https"}
        assert "attrs" not in edges[(backend, pay, "provides")]
        assert found["total"] == 4 and found["truncated"] is False

        # Bounded by depth and by number of nodes.
        found = ok(await api("GET", f"/cis/{pay}/api-map?depth=1"))
        assert {str(n["name"]) for n in dicts(found["nodes"])} == {"payments-api v2", "payments-backend",
                                                                  "checkout-ui"}  # fmt: skip
        found = ok(await api("GET", f"/cis/{pay}/api-map?max_nodes=2"))
        assert len(dicts(found["nodes"])) == 2 and found["truncated"] is True and found["total"] == 4

        # From an application: its components first, never its instances.
        found = ok(await api("GET", f"/cis/{app}/api-map"))
        nodes = {str(n["name"]): n for n in dicts(found["nodes"])}
        assert "checkout-prod" not in nodes
        assert nodes["checkout"]["layer"] == 0 and nodes["checkout-ui"]["layer"] == 1
        assert nodes["payments-api v2"]["layer"] == 0
        edges_list = {(str(e["from"]), str(e["to"]), str(e["rel_type"])) for e in dicts(found["edges"])}
        assert (app, ui, "contains") in edges_list and (app, inst, "contains") not in edges_list

        # An item with no API: only itself.
        lonely = await item(api, "component", "lonely", org)
        found = ok(await api("GET", f"/cis/{lonely}/api-map"))
        assert [n["name"] for n in dicts(found["nodes"])] == ["lonely"] and found["edges"] == []
        refused(await api("GET", "/cis/00000000-0000-0000-0000-000000000000/api-map"), 404)
        assert (await api("DELETE", f"/cis/{lonely}", headers=ACTOR)).status == 204
        refused(await api("GET", f"/cis/{lonely}/api-map"), 404)

    run(open_mode(database), scenario)


# --- AC5: tenancy ----------------------------------------------------------------------------------------------------


def test_ac5_a_unit_sees_only_the_links_it_may_read(database: str, key: TestKey) -> None:
    e = build(database)
    root = user(key, "root", "admin")
    alma = user(key, "alma", "product-owner")
    zelda = user(key, "zelda", "product-owner")

    async def scenario(api: Api) -> None:
        # The IT department builds the shared API and its provider (shared_read); each unit has a consumer.
        shared = await item(api, "api", "customer-api v1", e.it, root)
        provider = await item(api, "component", "customer-backend", e.it, root)
        ok(await link(api, "provides", provider, shared, root), 201)
        alpha = await item(api, "component", "alpha-shop", e.retail, alma)
        zeta = await item(api, "component", "zeta-portal", e.health, zelda)
        ok(await link(api, "consumes", alpha, shared, alma), 201)
        ok(await link(api, "consumes", zeta, shared, zelda, criticality="blocking"), 201)
        # A unit declares its consumer of a shared API, but cannot change the API.
        refused(await api("PATCH", f"/cis/{shared}", body={"name": "x"}, token=alma), 403)
        refused(await link(api, "provides", alpha, shared, zelda), 422)

        found = ok(await api("GET", f"/cis/{shared}/apis", token=alma))
        assert [c["name"] for c in dicts(found["consumers"])] == ["alpha-shop"]
        found = ok(await api("GET", f"/cis/{shared}/api-map", token=alma))
        assert {str(n["name"]) for n in dicts(found["nodes"])} == {"customer-api v1", "customer-backend",
                                                                  "alpha-shop"}  # fmt: skip
        assert found["total"] == 2
        for path in (f"/cis/{shared}/apis", f"/cis/{shared}/api-map", f"/cis/{provider}/api-map",
                     f"/cis/{alpha}/api-map", f"/cis/{alpha}/apis"):  # fmt: skip
            assert_no_leak(e, f"GET {path}", await api("GET", path, token=alma))
        assert (await api("GET", f"/cis/{zeta}/api-map", token=alma)).status == 404
        assert (await api("GET", f"/cis/{zeta}/apis", token=alma)).status == 404
        # The impact walk still crosses units, and counts what the caller may not read.
        impact = ok(await api("GET", f"/cis/{provider}/impact", token=alma))
        assert {"customer-api v1", "alpha-shop"} <= set(hits(impact)) and impact["hidden"] == 1

        # An overseer of both units sees both consumers.
        olga = user(key, "olga", "it-manager")
        found = ok(await api("GET", f"/cis/{shared}/apis", token=olga))
        assert [c["name"] for c in dicts(found["consumers"])] == ["alpha-shop", "zeta-portal"]

    run(oidc(database), scenario, FakeIssuer([key]))


# --- AC6: the large seed ---------------------------------------------------------------------------------------------


def test_ac6_the_large_seed_has_apis_providers_and_consumers(postgres: Postgres) -> None:
    url = _fresh(postgres, "api_map_large")
    assert demo.load(url, large=True) >= 5_000
    assert scalar(url, "select count(*) from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id "
                       "where k.code = 'api' and left(c.name, 9) = 'demo-big-'") == 20  # fmt: skip
    counts = scalar(
        url,
        "select jsonb_object_agg(t.code, (select count(*) from cmdb.ci_rel r where r.rel_type_id = t.id "
        "and r.deleted_at is null)) from cmdb.rel_type t where t.code in ('provides', 'consumes')",
    )
    assert counts == {"provides": 20, "consumes": 39}
    assert demo.load(url, large=True) == 0

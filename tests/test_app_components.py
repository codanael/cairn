"""Application delivery sources, step 1: components (roadmap 8.1, ADR 0049, migration 0053).

- The class `component`, its lists and attributes, the relationship type `instance_of` and the rules are metamodel
  data, seeded without history.
- The identifier kinds of the delivery tools; a Git address compares in one form (mode `git_url`).
- A bad component impacts its instances, the application and the business services; an SBOM on a component reaches
  them in the CVE ranking.
- `GET /cis/{ci_id}/components` lists the components of an application with their instances; a unit sees only its
  own instances of a shared component.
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

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "components test"}


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("app-components-key-1")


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
    yield _fresh(postgres, "app_components")


def open_mode(url: str) -> Settings:
    return Settings(database_url=url)


def rows(reply: Answer) -> list[dict[str, object]]:
    assert reply.status == 200, (reply.status, reply.body)
    assert isinstance(reply.body, list), reply.body
    return [as_dict(x) for x in reply.body]


def dicts(value: object) -> list[dict[str, object]]:
    assert isinstance(value, list), value
    return [as_dict(x) for x in value]


async def component(
    api: Api, name: str, org: str, token: str | None = None, identifiers: list[dict[str, str]] | None = None,
    **attrs: object,
) -> Answer:  # fmt: skip
    body = {"class": "component", "name": name, "organization_id": org, "lifecycle": "active", "attrs": attrs,
            "identifiers": identifiers or []}  # fmt: skip
    return await api("POST", "/cis", body=body, headers=None if token else ACTOR, token=token)


async def link(api: Api, rel: str, source: str, target: str, token: str | None = None) -> Answer:
    body = {"rel_type": rel, "source_id": source, "target_id": target, "attrs": {}}
    return await api("POST", "/relationships", body=body, headers=None if token else ACTOR, token=token)


def normalize(url: str, mode: str, value: str) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select cmdb.normalize_identifier(%s, %s)", (mode, value)).fetchone()
    assert row is not None
    return row[0]


# --- AC1: the metamodel data -----------------------------------------------------------------------------------------


def test_ac1_the_class_its_lists_the_type_and_the_rules_are_data(database: str) -> None:
    assert scalar(database, "select path::text from cmdb.ci_class where code = 'component'") == "ci.component"
    assert scalar(database, "select impact_flows from cmdb.rel_type where code = 'instance_of'") == "to_source"
    assert scalar(database, "select count(*) from metamodel.history") == 0
    kinds = scalar(
        database,
        "select jsonb_object_agg(code, normalize) from cmdb.identifier_kind where code in ('git_url', "
        "'maven_coordinates', 'npm_package', 'image_repository', 'sonar_project_key', 'k8s_workload', "
        "'image_digest', 'file_sha256')",
    )
    assert kinds == {
        "git_url": "git_url", "maven_coordinates": "exact", "npm_package": "exact", "image_repository": "lower",
        "sonar_project_key": "exact", "k8s_workload": "exact", "image_digest": "lower", "file_sha256": "lower",
    }  # fmt: skip

    async def scenario(api: Api) -> None:
        attrs = {str(a["code"]): a for a in rows(await api("GET", "/classes/component/attributes"))}
        assert {"component_kind", "language", "build_tool", "repository_path"} <= set(attrs)
        assert attrs["component_kind"]["data_type"] == "lookup" and attrs["language"]["data_type"] == "lookup"
        lists = json.dumps((await api("GET", "/lookup-lists")).body)
        assert "component_kind" in lists and "Back end" in lists and "programming_language" in lists
        assert "build_tool" in lists and "Maven" in lists
        listed = {str(k["code"]): k for k in rows(await api("GET", "/identifier-kinds"))}
        assert listed["git_url"]["normalize"] == "git_url" and listed["git_url"]["label"] == "Git URL"

        org = await new_org(api, "Payments")
        made = ok(await component(api, "payments-api", org, component_kind="backend", language="java",
                                  build_tool="maven"), 201)  # fmt: skip
        comp = str(made["id"])
        refused(await component(api, "bad", org, component_kind="database"), 422)
        app = await new_ci(api, "application", "payments", org)
        inst = await new_ci(api, "application_instance", "payments-prod", org)
        wl = await new_ci(api, "openshift_workload", "payments-api-wl", org)
        host = await new_ci(api, "virtual_machine", "vm-1", org)
        lib = ok(await component(api, "pay-common", org, component_kind="library"), 201)
        ok(await link(api, "contains", app, comp), 201)
        ok(await link(api, "instance_of", inst, comp), 201)
        ok(await link(api, "instance_of", wl, comp), 201)
        ok(await link(api, "depends_on", comp, str(lib["id"])), 201)
        refused(await link(api, "instance_of", host, comp), 422, "no rule")
        refused(await link(api, "instance_of", comp, inst), 422, "no rule")
        refused(await link(api, "instance_of", app, comp), 422, "no rule")

        mine = [r for r in rows(await api("GET", f"/cis/{comp}/relationships")) if r["rel_type"] == "instance_of"]
        assert {(r["label"], r["direction"]) for r in mine} == {("has instance", "incoming")}
        theirs = [r for r in rows(await api("GET", f"/cis/{inst}/relationships")) if r["rel_type"] == "instance_of"]
        assert [(r["label"], as_dict(r["ci"])["name"]) for r in theirs] == [("is an instance of", "payments-api")]
        rules = rows(await api("GET", "/classes/component/relationship-rules"))
        found = {(r["rel_type"], r["direction"], r["other_class"]) for r in rules}
        assert {
            ("contains", "incoming", "application"), ("instance_of", "incoming", "application_instance"),
            ("instance_of", "incoming", "openshift_workload"), ("depends_on", "outgoing", "component"),
        } <= found  # fmt: skip

    run(open_mode(database), scenario)


# --- AC2: the identifier kinds and the Git address -------------------------------------------------------------------


def test_ac2_a_git_address_compares_in_one_form(database: str) -> None:
    same = [
        "https://git.corp/pay/payments-api.git",
        "https://GIT.corp/pay/payments-api",
        "http://ann:secret@git.corp:8443/pay/payments-api.git/",
        "ssh://git@git.corp:7999/pay/payments-api.git",
        "git@git.corp:pay/payments-api.git",
        "git.corp/pay/payments-api",
        " git.corp/pay/payments-api/ ",
        "https://git.corp/pay/payments-api?path=/README.md",
    ]
    for value in same:
        assert normalize(database, "git_url", value) == "git.corp/pay/payments-api", value
    # The path keeps its case; Azure DevOps addresses keep their `_git`.
    assert (
        normalize(database, "git_url", "https://Tfs.Corp/tfs/Main/Pay/_git/Payments")
        == "tfs.corp/tfs/Main/Pay/_git/Payments"
    )
    assert (
        normalize(database, "git_url", "git@ssh.dev.azure.com:v3/org/proj/repo") == "ssh.dev.azure.com/v3/org/proj/repo"
    )
    # IPv6 hosts in brackets, a user name with `@`.
    for value in (
        "ssh://git@[2001:DB8::1]:22/pay/api.git",
        "git@[2001:db8::1]:pay/api",
        "https://[2001:db8::1]/pay/api",
    ):
        assert normalize(database, "git_url", value) == "[2001:db8::1]/pay/api", value
    assert normalize(database, "git_url", "https://ann@corp@git.corp/pay/api") == "git.corp/pay/api"
    assert normalize(database, "git_url", "ann@corp@git.corp:pay/api") == "git.corp/pay/api"
    for bad in ("", "   ", "git.corp", "https://git.corp/", "git.corp/pay /x", "https://git.corp/.git"):
        assert normalize(database, "git_url", bad) is None, bad
    # The other modes are as before.
    assert normalize(database, "mac", "00-50-56-AB-CD-EF") == "00:50:56:ab:cd:ef"
    assert normalize(database, "fqdn", "Web01.Example.COM.") == "web01.example.com"
    assert normalize(database, "upper", " cz-1 ") == "CZ-1"
    assert normalize(database, "exact", " A b ") == "A b"
    assert normalize(database, "lower", "SHA256:AB") == "sha256:ab"
    with psycopg.connect(database) as conn, pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(b"insert into cmdb.identifier_kind (code, label, normalize) values ('x_kind', 'X', 'nothing')")

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Payments")
        git = [{"kind": "git_url", "value": "git@git.corp:pay/payments-api.git"},
               {"kind": "maven_coordinates", "value": "com.corp.pay:payments-api"},
               {"kind": "sonar_project_key", "value": "PAY_API"}]  # fmt: skip
        made = ok(await component(api, "payments-api", org, identifiers=git), 201)
        got = {str(i["kind"]): i for i in dicts(made["identifiers"])}
        assert got["git_url"]["value"] == "git@git.corp:pay/payments-api.git"
        assert got["git_url"]["normalized"] == "git.corp/pay/payments-api"
        refused(await component(api, "bad", org, identifiers=[{"kind": "git_url", "value": "not a url"}]), 422)

        # The suggested rule: one live component per repository, over all organizations.
        rule = {"class": "component", "identifier_kind": "git_url", "scope": "global"}
        ok(await api("POST", "/uniqueness-rules", body=rule, headers=ACTOR), 201)
        other = await new_org(api, "Retail")
        again = [{"kind": "git_url", "value": "https://GIT.corp/pay/payments-api"}]
        refused(await component(api, "payments-api-copy", other, identifiers=again), 409)

    run(open_mode(database), scenario)


# --- AC3: impact -----------------------------------------------------------------------------------------------------


def test_ac3_a_bad_component_impacts_its_instances_the_application_and_the_services(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await new_org(api, "Payments")
        comp = str(ok(await component(api, "payments-api", org), 201)["id"])
        lib = str(ok(await component(api, "pay-common", org, component_kind="library"), 201)["id"])
        app = await new_ci(api, "application", "payments", org)
        inst = await new_ci(api, "application_instance", "payments-prod", org)
        wl = await new_ci(api, "openshift_workload", "payments-api-wl", org)
        svc = await new_ci(api, "business_service", "pay-service", org)
        lonely = str(ok(await component(api, "payments-batch", org), 201)["id"])
        ok(await link(api, "contains", app, comp), 201)
        ok(await link(api, "contains", app, inst), 201)
        ok(await link(api, "contains", app, lonely), 201)
        ok(await link(api, "instance_of", inst, comp), 201)
        ok(await link(api, "instance_of", wl, comp), 201)
        ok(await link(api, "depends_on", comp, lib), 201)
        ok(await link(api, "depends_on", svc, app), 201)

        impact = ok(await api("GET", f"/cis/{lib}/impact"))
        hit = {str(x["name"]): x for x in dicts(impact["impacted"])}
        assert {"payments-api", "payments-prod", "payments-api-wl", "payments", "pay-service"} <= set(hit)
        assert hit["payments-prod"]["via"] == ["depends_on", "instance_of"]
        # A component reaches the application through its instances only: one with no instance runs nowhere.
        impact = ok(await api("GET", f"/cis/{lonely}/impact"))
        assert impact["impacted"] == []
        # A failed instance does not reach the component.
        impact = ok(await api("GET", f"/cis/{inst}/impact"))
        assert "payments-api" not in {str(x["name"]) for x in dicts(impact["impacted"])}
        # The effective criticality of a component comes from what it impacts.
        ok(await api("PATCH", f"/cis/{svc}", body={"criticality": "critical"}, headers=ACTOR))
        crit = ok(await api("GET", f"/cis/{comp}/criticality"))
        assert crit["effective_criticality"] == "critical"

    run(open_mode(database), scenario)


# --- AC4: the components of an application ---------------------------------------------------------------------------


def test_ac4_the_components_of_an_application_with_their_instances(database: str) -> None:
    async def scenario(api: Api) -> None:
        org = await new_org(api, "Payments")
        app = await new_ci(api, "application", "payments", org)
        api_comp = str(ok(await component(
            api, "payments-api", org, component_kind="backend", language="java", build_tool="maven",
            identifiers=[{"kind": "git_url", "value": "https://git.corp/pay/payments-api.git"}],
        ), 201)["id"])  # fmt: skip
        ui_comp = str(ok(await component(api, "payments-ui", org, component_kind="frontend",
                                         language="typescript", repository_path="web"), 201)["id"])  # fmt: skip
        gone = str(ok(await component(api, "payments-old", org), 201)["id"])
        prod = ok(await api("POST", "/cis", body={"class": "application_instance", "name": "payments-prod",
                                                  "organization_id": org, "attrs": {"environment": "production"}},
                            headers=ACTOR), 201)  # fmt: skip
        test = await new_ci(api, "application_instance", "payments-test", org)
        wl = await new_ci(api, "openshift_workload", "payments-ui-wl", org)
        for target in (api_comp, ui_comp, gone, str(prod["id"]), test):
            ok(await link(api, "contains", app, target), 201)
        ok(await link(api, "instance_of", str(prod["id"]), api_comp), 201)
        ok(await link(api, "instance_of", wl, ui_comp), 201)
        assert (await api("DELETE", f"/cis/{gone}", headers=ACTOR)).status == 204

        found = ok(await api("GET", f"/cis/{app}/components"))
        comps = dicts(found["components"])
        assert [c["name"] for c in comps] == ["payments-api", "payments-ui"]
        first = comps[0]
        assert (first["kind"], first["language"], first["build_tool"]) == ("Back end", "Java", "Maven")
        assert first["organization_name"] == "Payments" and first["class"] == "component"
        assert [(i["kind"], i["kind_label"]) for i in dicts(first["identifiers"])] == [("git_url", "Git URL")]
        inst = dicts(first["instances"])
        assert [(i["name"], i["class"], i["environment"]) for i in inst] == [
            ("payments-prod", "application_instance", "production")
        ]
        assert comps[1]["repository_path"] == "web" and comps[1]["build_tool"] is None
        assert [(i["name"], i["class"]) for i in dicts(comps[1]["instances"])] == [
            ("payments-ui-wl", "openshift_workload")
        ]
        assert [i["name"] for i in dicts(found["other_instances"])] == ["payments-test"]

        # Not an application: empty lists. Unknown: 404.
        other = ok(await api("GET", f"/cis/{api_comp}/components"))
        assert other["components"] == [] and other["other_instances"] == []
        refused(await api("GET", "/cis/00000000-0000-0000-0000-000000000000/components"), 404)

    run(open_mode(database), scenario)


def test_a_unit_sees_only_its_own_instances_of_a_shared_component(database: str, key: TestKey) -> None:
    e = build(database)
    root = user(key, "root", "admin")
    alma = user(key, "alma", "product-owner")
    zelda = user(key, "zelda", "product-owner")

    async def scenario(api: Api) -> None:
        # The IT department builds the component (shared_read); each unit runs its own instance.
        shared = str(ok(await component(api, "checkout-core", e.it, root, component_kind="backend"), 201)["id"])
        ok(await link(api, "contains", e.alpha_app, shared, root), 201)
        ok(await link(api, "contains", e.zeta_app, shared, root), 201)
        ok(await link(api, "instance_of", e.alpha_inst, shared, alma), 201)
        ok(await link(api, "instance_of", e.zeta_inst, shared, zelda), 201)
        # A unit links its instances to the shared component, but cannot change it.
        refused(await api("PATCH", f"/cis/{shared}", body={"name": "x"}, token=alma), 403)

        found = ok(await api("GET", f"/cis/{e.alpha_app}/components", token=alma))
        comps = dicts(found["components"])
        assert [c["name"] for c in comps] == ["checkout-core"] and comps[0]["organization_name"] == "IT Shared"
        assert [i["name"] for i in dicts(comps[0]["instances"])] == ["alpha-inst"]
        assert found["other_instances"] == []
        for path in (f"/cis/{e.alpha_app}/components", f"/cis/{shared}/components"):
            assert_no_leak(e, f"GET {path}", await api("GET", path, token=alma))
        assert (await api("GET", f"/cis/{e.zeta_app}/components", token=alma)).status == 404

        # An overseer of both units sees both instances.
        olga = user(key, "olga", "it-manager")
        found = ok(await api("GET", f"/cis/{e.alpha_app}/components", token=olga))
        assert [i["name"] for i in dicts(dicts(found["components"])[0]["instances"])] == ["alpha-inst", "zeta-inst"]

    run(oidc(database), scenario, FakeIssuer([key]))


# --- AC5: the large seed ---------------------------------------------------------------------------------------------


def test_ac5_the_large_seed_has_components_and_their_instances(postgres: Postgres) -> None:
    url = _fresh(postgres, "app_components_large")
    assert demo.load(url, large=True) >= 5_000
    assert scalar(url, "select count(*) from cmdb.ci c join cmdb.ci_class k on k.id = c.class_id "
                       "where k.code = 'component' and left(c.name, 9) = 'demo-big-'") == 40  # fmt: skip
    linked = scalar(
        url,
        "select count(*) from cmdb.ci_rel r join cmdb.rel_type t on t.id = r.rel_type_id "
        "where t.code = 'instance_of' and r.deleted_at is null",
    )
    assert isinstance(linked, int) and linked >= 40
    gits = scalar(url, "select count(distinct normalized) from cmdb.ci_identifier where kind = 'git_url'")
    assert gits == 40
    assert demo.load(url, large=True) == 0


# --- Review: severity of an application when its instances are lost ---------------------------------------------------


def test_review_components_do_not_soften_the_loss_of_every_instance(database: str) -> None:
    """The instances and the components of an application must not be one group of alternative providers: when the
    host of every instance fails, the application is down, whatever healthy components it contains."""

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Payments")
        app = await new_ci(api, "application", "payments", org)
        vm = await new_ci(api, "virtual_machine", "vm-1", org)
        prod = await new_ci(api, "application_instance", "payments-prod", org)
        api_comp = str(ok(await component(api, "payments-api", org), 201)["id"])
        ui_comp = str(ok(await component(api, "payments-ui", org), 201)["id"])
        ok(await link(api, "runs_on", prod, vm), 201)
        for target in (prod, api_comp, ui_comp):
            ok(await link(api, "contains", app, target), 201)
        ok(await link(api, "instance_of", prod, api_comp), 201)
        ok(await link(api, "instance_of", prod, ui_comp), 201)

        hit = {str(x["name"]): x for x in dicts(ok(await api("GET", f"/cis/{vm}/impact"))["impacted"])}
        assert hit["payments-prod"]["severity"] == "down"
        assert hit["payments"]["severity"] == "down"
        # A bad component takes down every instance that runs it, so the application too.
        hit = {str(x["name"]): x for x in dicts(ok(await api("GET", f"/cis/{api_comp}/impact"))["impacted"])}
        assert hit["payments-prod"]["severity"] == "down"
        assert hit["payments"]["severity"] == "down"

    run(open_mode(database), scenario)

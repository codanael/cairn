"""Keycloak on the OpenShift sandbox (ADR 0016): static checks of the chart, the realm and the deploy script.

The cluster cannot be reached from the tests, so these read the files, like the other Helm tests do.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
CHART = ROOT / "deploy" / "helm" / "cairn-keycloak"
DEPLOY = ROOT / "deploy" / "targets" / "openshift" / "deploy"
ROLES = {"product-owner", "risk-manager", "rssi", "it-manager", "admin", "importer"}
PLACEHOLDER = re.compile(r"^\$\{[A-Z0-9_]+\}$")


def text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def realm() -> dict[str, Any]:
    doc: dict[str, Any] = json.loads(text(CHART / "files" / "cairn-realm.json"))
    return doc


def client(client_id: str) -> dict[str, Any]:
    (found,) = [c for c in realm()["clients"] if c["clientId"] == client_id]
    return found


def audiences(c: dict[str, Any]) -> set[str]:
    return {
        m["config"]["included.custom.audience"]
        for m in c.get("protocolMappers", [])
        if m["protocolMapper"] == "oidc-audience-mapper" and m["config"].get("access.token.claim") == "true"
    }


def demo_users_of_chart() -> dict[str, str]:
    helpers = text(CHART / "templates" / "_helpers.tpl")
    block = helpers.split('define "kc.demoUsers"')[1].split("{{- end }}")[0].split("-}}", 1)[1]
    users: dict[str, str] = yaml.safe_load(block)
    return users


def placeholders(value: object) -> set[str]:
    return set(re.findall(r"\$\{([A-Za-z0-9_]+)\}", json.dumps(value)))


# --- Render: `helm template` of every chart ------------------------------------------------------------------------


def render(chart: str, values: dict[str, Any], tmp_path: Path) -> list[dict[str, Any]]:
    """The objects of a chart rendered with `values`. Fails, never skips, when helm is not installed."""
    if shutil.which("helm") is None:
        pytest.fail(
            "helm is not installed: `make check` has it in the check image; for `make check-native` install Helm 4"
        )
    values_file = tmp_path / "values.json"  # JSON is YAML
    values_file.write_text(json.dumps(values))
    done = subprocess.run(
        ["helm", "template", "rel", str(ROOT / "deploy" / "helm" / chart), "-f", str(values_file)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return [doc for doc in yaml.safe_load_all(done.stdout) if doc]


def kinds(objects: list[dict[str, Any]]) -> set[str]:
    return {o["kind"] for o in objects}


CAIRN_MINIMAL = {"image": {"repository": "registry.example/cairn", "tag": "1"}, "auth": {"mode": "open"}}
CAIRN_FULL = {
    **CAIRN_MINIMAL,
    "auth": {"mode": "oidc", "issuer": "https://sso.example/realms/cairn", "audience": "cairn", "clientId": "ui"},
    "otlpEndpoint": "http://otel:4318",
    "demoData": {"enabled": True},
    "webhooks": {
        "allowedHosts": ".corp.example",
        "deniedNets": "172.30.0.0/16",
        "allowedPorts": "443",
        "publicUrl": "https://cairn.corp.example",
        "secretName": "hooks",
        "caBundle": {"configMap": "ca", "key": "ca-bundle.crt"},
    },
    "email": {
        "host": "smtp.corp.example",
        "from": "cairn@corp.example",
        "user": "cairn",
        "passwordSecret": {"name": "smtp"},
    },
}


def env_of(objects: list[dict[str, Any]], name: str) -> dict[str, str]:
    deployment = next(o for o in objects if o["kind"] == "Deployment" and o["metadata"]["name"] == name)
    return {e["name"]: e.get("value", "") for e in deployment["spec"]["template"]["spec"]["containers"][0]["env"]}


def test_the_cairn_chart_renders_with_the_minimal_values(tmp_path: Path) -> None:
    objects = render("cairn", CAIRN_MINIMAL, tmp_path)
    assert {"Deployment", "Service", "Route", "Job"} <= kinds(objects)
    assert env_of(objects, "rel-api")["CAIRN_AUTH_MODE"] == "open"


def test_the_cairn_chart_renders_with_oidc_and_every_optional_feature(tmp_path: Path) -> None:
    objects = render("cairn", CAIRN_FULL, tmp_path)
    api = env_of(objects, "rel-api")
    assert api["CAIRN_OIDC_ISSUER"] == "https://sso.example/realms/cairn" and api["CAIRN_OIDC_CLIENT_ID"] == "ui"
    worker = next(o for o in objects if o["metadata"]["name"].endswith("worker"))
    names = {e["name"] for e in worker["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert {"CAIRN_SMTP_HOST", "CAIRN_SECRET_SMTP_PASSWORD", "CAIRN_WEBHOOK_ALLOWED_HOSTS"} <= names
    assert len([o for o in objects if o["kind"] == "Job"]) == 2  # migrations and demo data


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"image": CAIRN_MINIMAL["image"]}, "auth.mode is required"),
        ({**CAIRN_MINIMAL, "auth": {"mode": "oidc"}}, "auth.issuer is required"),
        ({**CAIRN_MINIMAL, "email": {"host": "smtp.corp.example"}}, "email.from is required"),
    ],
)
def test_a_missing_required_value_stops_the_render_with_its_message(
    values: dict[str, Any], message: str, tmp_path: Path
) -> None:
    with pytest.raises(AssertionError, match=message):
        render("cairn", values, tmp_path)


def test_the_other_charts_render_with_the_values_the_deploy_sets(tmp_path: Path) -> None:
    database = {"host": "db", "secretName": "kc-db"}
    keycloak = {
        "image": "quay.io/keycloak/keycloak:26",
        "route": {"host": "kc.example"},
        "cairnUrl": "https://c.example",
    }
    assert "Deployment" in kinds(render("cairn-keycloak", {**keycloak, "database": database}, tmp_path))
    assert "Deployment" in kinds(render("cairn-dev-postgres", {"image": "postgres:18"}, tmp_path))


# --- Realm --------------------------------------------------------------------------------------------------------


def test_the_realm_has_the_six_cairn_roles() -> None:
    doc = realm()
    assert doc["realm"] == "cairn" and doc["enabled"] is True
    assert {r["name"] for r in doc["roles"]["realm"]} >= ROLES
    assert doc.get("registrationAllowed") is False


def test_the_web_ui_client_is_public_with_pkce_and_the_redirects_of_adr_0012() -> None:
    ui = client("cairn-ui")
    assert ui["publicClient"] is True and ui["standardFlowEnabled"] is True
    assert ui["implicitFlowEnabled"] is False and ui["directAccessGrantsEnabled"] is False
    assert ui["attributes"]["pkce.code.challenge.method"] == "S256"
    assert ui["redirectUris"] == ["${CAIRN_URL}/ui/signed-in"]
    assert ui["attributes"]["post.logout.redirect.uris"] == "${CAIRN_URL}/ui/signed-out"
    assert ui["webOrigins"] == ["${CAIRN_URL}"]
    assert "cairn-api" in audiences(ui)


def test_the_import_client_is_confidential_with_a_service_account_that_has_the_importer_role() -> None:
    importer = client("cairn-importer")
    assert importer["publicClient"] is False and importer["serviceAccountsEnabled"] is True
    assert importer["standardFlowEnabled"] is False and importer["directAccessGrantsEnabled"] is False
    assert PLACEHOLDER.match(importer["secret"])  # the secret comes from the pod's environment, not from git
    assert "cairn-api" in audiences(importer)
    (account,) = [u for u in realm()["users"] if u.get("serviceAccountClientId") == "cairn-importer"]
    assert account["username"] == "service-account-cairn-importer"  # Cairn's rule for machines (ADR 0011)
    assert "importer" in account["realmRoles"]


def test_one_demo_user_per_role_with_a_password_from_the_environment() -> None:
    people = [u for u in realm()["users"] if "serviceAccountClientId" not in u]
    roles = {role for u in people for role in u["realmRoles"]}
    assert roles >= ROLES
    chart_users = demo_users_of_chart()
    for user in people:
        assert user["username"].startswith("demo-") and user["enabled"] is True
        assert user["emailVerified"] is True and user["firstName"] and user["lastName"]  # no profile form at sign-in
        (password,) = user["credentials"]
        assert password["type"] == "password" and password["temporary"] is False
        env = "CAIRN_" + user["username"].upper().replace("-", "_") + "_PASSWORD"
        assert password["value"] == "${" + env + "}"
        assert chart_users[user["username"]] in user["realmRoles"]
    assert set(chart_users) == {u["username"] for u in people}


def test_no_secret_value_is_written_in_the_realm_file() -> None:
    def walk(value: object, key: str = "") -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                walk(v, k)
        elif isinstance(value, list):
            for v in value:
                walk(v, key)
        elif key in {"secret", "value", "password"}:
            assert isinstance(value, str) and PLACEHOLDER.match(value), key

    walk(realm())


# --- Chart --------------------------------------------------------------------------------------------------------


def test_every_placeholder_of_the_realm_is_set_on_the_pod() -> None:
    deployment = text(CHART / "templates" / "deployment.yaml")
    helpers = text(CHART / "templates" / "_helpers.tpl")
    demo_envs = {"CAIRN_" + u.upper().replace("-", "_") + "_PASSWORD" for u in demo_users_of_chart()}
    assert 'CAIRN_{{ . | upper | replace "-" "_" }}_PASSWORD' in helpers
    assert 'include "kc.demoEnv"' in deployment
    for name in placeholders(realm()) - demo_envs:
        assert f"- name: {name}\n" in deployment, name


def test_secrets_are_random_kept_across_upgrades_and_never_in_values() -> None:
    secrets = text(CHART / "templates" / "secrets.yaml")
    helpers = text(CHART / "templates" / "_helpers.tpl")
    assert 'lookup "v1" "Secret"' in helpers and "randAlphaNum 32" in helpers
    assert secrets.count("helm.sh/resource-policy: keep") == 3
    for name in ("-admin", "-importer", "-demo-users"):
        assert f'printf "%s{name}" .Release.Name' in secrets
    assert secrets.count('include "kc.keep"') == 3
    values = text(CHART / "values.yaml")
    assert "password:" not in values and "secret:" not in values


def test_keycloak_runs_in_production_mode_behind_the_edge_route() -> None:
    deployment = text(CHART / "templates" / "deployment.yaml")
    assert "args: [start, --import-realm]" in deployment and "start-dev" not in deployment
    assert "/opt/keycloak/data/import" in deployment
    for env, value in {
        "KC_HOSTNAME": '{{ printf "https://%s" $host | quote }}',
        "KC_PROXY_HEADERS": "xforwarded",
        "KC_HTTP_ENABLED": '"true"',
        "KC_HEALTH_ENABLED": '"true"',
        "KC_DB": "postgres",
    }.items():
        assert re.search(rf"- name: {env}\n\s+value: {re.escape(value)}\n", deployment), env
    assert "KC_BOOTSTRAP_ADMIN_PASSWORD" in deployment
    route = text(CHART / "templates" / "route.yaml")
    assert 'required "route.host is required" .Values.route.host' in route
    assert "termination: edge" in route and "insecureEdgeTerminationPolicy: Redirect" in route
    assert "targetPort: http" in route


def test_probes_use_the_management_port_and_the_pod_fits_the_restricted_scc() -> None:
    deployment = text(CHART / "templates" / "deployment.yaml")
    for probe, path in (
        ("startupProbe", "/health/started"),
        ("readinessProbe", "/health/ready"),
        ("livenessProbe", "/health/live"),
    ):
        assert re.search(rf"{probe}:\n\s+httpGet:\n\s+path: {path}\n\s+port: management\n", deployment), probe
    assert "containerPort: 9000" in deployment
    assert "runAsUser" not in deployment and "fsGroup:" not in deployment  # OpenShift picks the uid
    assert "runAsNonRoot: true" in deployment and "allowPrivilegeEscalation: false" in deployment
    assert "drop: [ALL]" in deployment and "type: Recreate" in deployment
    # The first start may take long (database, realm import, build): up to the deploy's Helm timeout of 10 minutes.
    startup = re.search(
        r"startupProbe:\n(?:\s+.*\n)*?\s+periodSeconds: (\d+)\n\s+failureThreshold: (\d+)\n", deployment
    )
    assert startup and int(startup.group(1)) * int(startup.group(2)) == 600
    assert "--wait --timeout 10m --rollback-on-failure" in text(DEPLOY)


def test_keycloak_has_memory_for_its_heap_and_start() -> None:
    values = yaml.safe_load(text(CHART / "values.yaml"))
    resources = values["resources"]
    assert resources["requests"] == {"cpu": "250m", "memory": "1Gi"}
    assert resources["limits"] == {"memory": "1536Mi"}
    # The heap is half of the limit (the image's default is 70%), so metaspace and the start build fit.
    assert values["javaHeapOptions"] == "-XX:MaxRAMPercentage=50 -XX:InitialRAMPercentage=25"
    deployment = text(CHART / "templates" / "deployment.yaml")
    assert re.search(r"- name: JAVA_OPTS_KC_HEAP\n\s+value: \{\{ \.Values\.javaHeapOptions \| quote \}\}\n", deployment)


def test_the_chart_values_need_the_deploy_settings() -> None:
    values = yaml.safe_load(text(CHART / "values.yaml"))
    assert values["image"] == "" and values["route"]["host"] == "" and values["cairnUrl"] == ""
    assert values["database"]["secretName"] == "" and values["database"]["name"] == "keycloak"
    chart = yaml.safe_load(text(CHART / "Chart.yaml"))
    assert chart["name"] == "cairn-keycloak"


# --- Deploy script ------------------------------------------------------------------------------------------------


def test_the_deploy_installs_keycloak_before_cairn_and_cairn_signs_in_with_it() -> None:
    script = text(DEPLOY)
    keycloak = script.index('helm upgrade --install "$kc_release" "$CD_ROOT/deploy/helm/cairn-keycloak"')
    database = script.index('helm upgrade --install "$kc_release-db" "$CD_ROOT/deploy/helm/cairn-dev-postgres"')
    cairn = script.index('helm upgrade --install "$release" "$CD_ROOT/deploy/helm/cairn"')
    assert database < keycloak < cairn
    assert "--wait --timeout 10m --rollback-on-failure" in script[keycloak:cairn]
    assert '.well-known/openid-configuration")' in script[keycloak:cairn]  # waits for the realm before Cairn
    assert 'issuer="https://$kc_host/realms/cairn"' in script
    for setting in (
        '"auth.mode=oidc"',
        '"auth.issuer=$issuer"',
        '"auth.audience=cairn-api"',
        '"auth.clientId=cairn-ui"',
    ):
        assert f"--set-string {setting}" in script
    assert '"${auth_args[@]}"' in script[cairn:]
    # The audience and the client match the realm.
    assert "cairn-api" in audiences(client("cairn-ui")) and "cairn-api" in audiences(client("cairn-importer"))


def test_sign_in_is_on_by_default_and_can_be_turned_off() -> None:
    script = text(DEPLOY)
    assert 'sign_in="${CAIRN_SIGN_IN:-on}"' in script
    off = script.split("else\n\t# CAIRN_SIGN_IN=off")[1].split("fi\n")[0]
    assert '--set-string "auth.mode=open"' in off
    assert "Sign-in is off (auth.mode=open) on purpose" not in script


def test_the_route_hosts_agree_with_keycloak_and_the_realm() -> None:
    script = text(DEPLOY)
    assert 'kc_host="$kc_release-$ns.$apps_domain"' in script
    assert 'cairn_host="$release-api-$ns.$apps_domain"' in script
    assert '--set-string "route.host=$kc_host"' in script
    assert '--set-string "cairnUrl=https://$cairn_host"' in script
    assert '--set-string "route.host=$cairn_host"' in script


def test_the_keycloak_image_is_pinned_by_digest_and_copied_to_the_cluster_registry() -> None:
    script = text(DEPLOY)
    # The linux/amd64 image, not the multi-arch index: the runner and the cluster get the same bytes. The version and
    # the digest are on two lines next to each other, the form that Renovate updates (renovate.json, ADR 0056).
    pin = re.search(
        r'^KEYCLOAK_VERSION=(\d+\.\d+\.\d+)\nKEYCLOAK_SOURCE_DEFAULT="quay\.io/keycloak/keycloak@sha256:[0-9a-f]{64}"$',
        script,
        re.M,
    )
    assert pin, "deploy must pin Keycloak by version and digest"
    assert 'pull --quiet --platform linux/amd64 "$keycloak_source"' in script
    assert 'tag "$keycloak_source" "$keycloak_image"' in script and 'push "$keycloak_image"' in script
    # The cluster tag names the version and the start of the digest (e.g. 26.8.2-410dba71): a new pin rolls out.
    assert "@sha256:([0-9a-f]{64})$ ]] ||" in script  # an override must be pinned by digest too
    assert 'keycloak_tag="$KEYCLOAK_VERSION-${BASH_REMATCH[1]:0:8}"' in script
    assert 'keycloak_image="$OPENSHIFT_REGISTRY/$ns/cairn-keycloak:$keycloak_tag"' in script
    assert '--set-string "image=$pull_registry/$ns/cairn-keycloak:$keycloak_tag"' in script
    assert "cairn-keycloak:$KEYCLOAK_VERSION" not in script
    # ADR 0004: the image is recorded and flagged for the owner (ADR 0005 exception).
    deps = text(ROOT / "docs" / "dependencies.md")
    row = next(line for line in deps.splitlines() if "quay.io/keycloak/keycloak" in line)
    assert "linux/amd64" in row and "Renovate" in row
    assert "Approved by the owner" in row and "ADR 0005" in row
    # The first pin, as decided.
    adr = text(ROOT / "docs" / "adr" / "0016-keycloak-on-the-sandbox.md")
    assert "sha256:410dba71" in adr and "sha256:b12c63c2" in adr and "26.8.2-410dba71" in adr


def test_the_deploy_does_not_need_a_red_hat_registry_account() -> None:
    script = text(DEPLOY)
    assert "registry.redhat.io" not in script.split("KEYCLOAK_SOURCE_DEFAULT=")[1].split("\n")[0]
    assert "REDHAT_REGISTRY_TOKEN" not in script  # only the optional login of deploy/cd/lib.sh reads it
    lib = text(ROOT / "deploy" / "cd" / "lib.sh")
    assert '[[ -n "${REDHAT_REGISTRY_USER:-}" && -n "${REDHAT_REGISTRY_TOKEN:-}" ]] || return 0' in lib


def test_the_smoke_test_checks_sign_in_without_printing_secrets() -> None:
    script = text(DEPLOY)
    assert '"$url/readyz"' in script and '"$url/config"' in script and 'check_sign_in "$url"' in script
    body = script.split("check_sign_in() {")[1].split("\n}\n")[0]
    assert "grant_type=client_credentials" in body and '"$url/me"' in body
    assert "umask 077" in body and '-K "$cfg"' in body  # secrets reach curl through a private file
    assert not re.search(r"(echo|cd_info|cd_die)[^\n]*\$(secret|token)\b", body)
    assert "set -x" not in script


def test_the_readme_tells_the_owner_how_to_read_the_passwords() -> None:
    readme = text(ROOT / "deploy" / "README.md")
    assert "## Sign-in on the sandbox" in readme
    assert "oc extract secret/cairn-keycloak-demo-users --to=-" in readme
    assert "oc extract secret/cairn-keycloak-admin --to=-" in readme
    assert "CAIRN_SIGN_IN" in readme
    # The first deploy (Keycloak's first start) may come close to the workflow's timeout; only the owner raises it.
    assert "timeout-minutes: 30" in readme and "first deploy" in readme


# --- Network policy: what each pod may reach, read from the rendered chart ------------------------------------------


def peer(address: str) -> list[dict[str, Any]]:
    return [{"ipBlock": {"cidr": f"{address}/32"}}]


POLICY_ON: dict[str, Any] = {
    "enabled": True,
    "ingress": {"from": peer("router")},
    "egress": {
        "dns": {"to": peer("dns")},
        "database": {"to": peer("database"), "port": 5433},
        "otlp": {"to": peer("otlp")},
        "oidc": {"to": peer("oidc")},
        "smtp": {"to": peer("smtp")},
        "webhooks": {"to": peer("webhooks")},
        "sources": {"to": peer("sources"), "ports": [636]},
    },
}
EVERY_POD = {("dns", 53), ("dns", 5353), ("database", 5433)}


def selects(selector: dict[str, Any], labels: dict[str, str]) -> bool:
    expressions = selector.get("matchExpressions", [])
    assert all(e["operator"] == "In" for e in expressions), "teach this test the new operator"
    return all(labels.get(k) == v for k, v in selector.get("matchLabels", {}).items()) and all(
        labels.get(e["key"]) in e["values"] for e in expressions
    )


def allowed(objects: list[dict[str, Any]], way: str) -> dict[str, set[tuple[str, int]] | None]:
    """Per kind of pod, the (peer, port) pairs open in one direction; None when no policy closes that direction."""
    side = "to" if way == "Egress" else "from"
    result: dict[str, set[tuple[str, int]] | None] = {}
    for workload in (o for o in objects if o["kind"] in ("Deployment", "Job")):
        labels = workload["spec"]["template"]["metadata"]["labels"]
        specs = [o["spec"] for o in objects if o["kind"] == "NetworkPolicy"]
        mine = [s for s in specs if way in s["policyTypes"] and selects(s["podSelector"], labels)]
        rules = [rule for s in mine for rule in s.get(way.lower()) or []]
        assert all(rule.get(side) and rule.get("ports") for rule in rules), "a rule without peers or ports opens all"
        result[labels["app.kubernetes.io/name"]] = (
            {(p["ipBlock"]["cidr"].removesuffix("/32"), q["port"]) for r in rules for p in r[side] for q in r["ports"]}
            if mine
            else None
        )
    return result


def test_the_network_policy_is_off_by_default(tmp_path: Path) -> None:
    assert "NetworkPolicy" not in kinds(render("cairn", CAIRN_FULL, tmp_path))


def test_the_network_policy_opens_to_each_pod_only_what_it_needs(tmp_path: Path) -> None:
    objects = render("cairn", {**CAIRN_FULL, "networkPolicy": POLICY_ON}, tmp_path)
    every = EVERY_POD | {("otlp", 4318)}
    assert allowed(objects, "Egress") == {
        "cairn-api": every | {("oidc", 443)},
        "cairn-worker": every | {("smtp", 587), ("webhooks", 443), ("sources", 636)},
        "cairn-migrate": every,
        "cairn-demo-data": every,
    }
    assert allowed(objects, "Ingress") == {
        "cairn-api": {("router", 8080)},
        "cairn-worker": set(),
        "cairn-migrate": set(),
        "cairn-demo-data": set(),
    }


def test_the_network_policy_opens_nothing_for_a_feature_that_is_off(tmp_path: Path) -> None:
    egress = {k: v for k, v in POLICY_ON["egress"].items() if k != "sources"}
    values = {**CAIRN_MINIMAL, "networkPolicy": {**POLICY_ON, "egress": egress}}
    reach = allowed(render("cairn", values, tmp_path), "Egress")
    assert {"cairn-api", "cairn-worker", "cairn-migrate"} <= set(reach)
    assert all(pairs == EVERY_POD for pairs in reach.values()), reach


@pytest.mark.parametrize("missing", ["dns", "database", "otlp", "oidc", "smtp", "webhooks"])
def test_the_network_policy_stops_the_render_when_a_destination_is_missing(missing: str, tmp_path: Path) -> None:
    egress = {k: v for k, v in POLICY_ON["egress"].items() if k != missing}
    values = {**CAIRN_FULL, "networkPolicy": {**POLICY_ON, "egress": egress}}
    with pytest.raises(AssertionError, match=rf"networkPolicy\.egress\.{missing}\.to is required"):
        render("cairn", values, tmp_path)


def test_the_network_policy_stops_the_render_without_callers(tmp_path: Path) -> None:
    values = {**CAIRN_FULL, "networkPolicy": {**POLICY_ON, "ingress": {}}}
    with pytest.raises(AssertionError, match=r"networkPolicy\.ingress\.from is required"):
        render("cairn", values, tmp_path)


# --- An existing Keycloak (p7s13) ---------------------------------------------------------------------------------

ISSUER = "https://sso.example.org/realms/cairn"
FAKE_CLUSTER = {
    "CD_ROOT": str(ROOT),
    "OPENSHIFT_SERVER": "https://api.cluster.example:6443",
    "OPENSHIFT_NAMESPACE": "ns",
    "OPENSHIFT_TOKEN": "not-a-real-token",
}


def run_deploy(settings: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run the script with a fake cluster. Each case stops at the settings check."""
    env = {"PATH": "/usr/bin:/bin", **FAKE_CLUSTER, **settings}
    return subprocess.run(["bash", str(DEPLOY)], capture_output=True, text=True, check=False, env=env, timeout=60)


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"CAIRN_OIDC_ISSUER": ISSUER}, "CAIRN_OIDC_AUDIENCE is required"),
        ({"CAIRN_OIDC_AUDIENCE": "cairn-api"}, "need CAIRN_OIDC_ISSUER"),
        ({"CAIRN_OIDC_CLIENT_ID": "web"}, "need CAIRN_OIDC_ISSUER"),
        ({"CAIRN_OIDC_CA_CONFIGMAP": "ca"}, "need CAIRN_OIDC_ISSUER"),
        ({"CAIRN_OIDC_ISSUER": ISSUER, "CAIRN_OIDC_AUDIENCE": "a", "CAIRN_SIGN_IN": "off"}, "CAIRN_SIGN_IN is off"),
        (
            {"CAIRN_OIDC_ISSUER": ISSUER, "CAIRN_OIDC_AUDIENCE": "a", "CAIRN_KEYCLOAK_SOURCE": "x@sha256:" + "0" * 64},
            "CAIRN_KEYCLOAK_SOURCE is set",
        ),
        (
            {"CAIRN_OIDC_ISSUER": "http://sso.example.org/realms/cairn", "CAIRN_OIDC_AUDIENCE": "a"},
            "must be an https URL",
        ),
        ({"CAIRN_OIDC_ISSUER": ISSUER + "/", "CAIRN_OIDC_AUDIENCE": "a"}, "without a final slash"),
    ],
)
def test_a_missing_or_contradictory_keycloak_setting_stops_the_deploy_with_its_message(
    settings: dict[str, str], message: str
) -> None:
    done = run_deploy(settings)
    assert done.returncode == 1 and message in done.stderr, done.stderr


def test_an_existing_keycloak_is_not_deployed_and_its_values_reach_the_chart() -> None:
    script = text(DEPLOY)
    # The own-Keycloak parts run only when no issuer is given: image copy, database, chart.
    assert "own_keycloak=true" in script and script.count('"$own_keycloak" == true') >= 3
    assert 'if [[ -n "$oidc_issuer" ]]; then\n\tissuer="$oidc_issuer"' in script
    external = script.split('if [[ -n "$oidc_issuer" ]]; then\n\tissuer=')[1].split("elif ")[0]
    assert "cairn-keycloak" not in external and "kc_release" not in external
    assert "discovery" in external and '"issuer\\":\\"$issuer\\""' in external  # the document names exactly this issuer
    for setting in ('"auth.audience=$oidc_audience"', '"auth.clientId=$oidc_client_id"'):
        assert f"--set-string {setting}" in external
    assert '"auth.caBundle.configMap=$oidc_ca_configmap"' in external
    assert "helm uninstall" not in script  # an existing Keycloak release is never deleted
    # No credentials: the check with cairn-importer is skipped, and the output says so.
    assert "NOT checked" in script and "== 401" in script


def test_an_existing_keycloak_changes_nothing_for_a_default_deploy() -> None:
    script = text(DEPLOY)
    assert "own_keycloak=false" in script
    # Without an issuer, sign-in on still means our own Keycloak, and off still means open.
    assert 'elif [[ "$sign_in" == on ]]; then\n\town_keycloak=true' in script
    assert 'oidc_issuer="${CAIRN_OIDC_ISSUER:-}"' in script


def test_the_ca_of_the_issuer_reaches_the_api_pod_only(tmp_path: Path) -> None:
    values = {**CAIRN_FULL, "auth": {**CAIRN_FULL["auth"], "caBundle": {"configMap": "sso-ca", "key": "ca.pem"}}}
    objects = render("cairn", {**values, "webhooks": {}}, tmp_path)
    api = next(o for o in objects if o["kind"] == "Deployment" and o["metadata"]["name"] == "rel-api")
    pod = api["spec"]["template"]["spec"]
    assert env_of(objects, "rel-api")["SSL_CERT_FILE"] == "/etc/cairn/ca/ca.pem"
    assert {"name": "oidc-ca-bundle", "configMap": {"name": "sso-ca"}} in pod["volumes"]
    assert pod["containers"][0]["volumeMounts"][0]["readOnly"] is True
    worker = next(o for o in objects if o["metadata"]["name"] == "rel-worker")
    assert "SSL_CERT_FILE" not in {e["name"] for e in worker["spec"]["template"]["spec"]["containers"][0]["env"]}


def test_no_ca_for_the_issuer_by_default(tmp_path: Path) -> None:
    objects = render("cairn", CAIRN_FULL, tmp_path)
    api = next(o for o in objects if o["kind"] == "Deployment" and o["metadata"]["name"] == "rel-api")
    assert "SSL_CERT_FILE" not in env_of(objects, "rel-api") and "volumes" not in api["spec"]["template"]["spec"]

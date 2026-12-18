"""The CA file of PostgreSQL (database.caBundle) reaches every pod that connects, next to the other CA bundles."""

from pathlib import Path
from typing import Any

from test_keycloak_deploy import CAIRN_FULL, render

DB_CA = {"configMap": "pg-ca", "key": "root.crt"}
PODS = ("rel-api", "rel-worker", "rel-migrate", "rel-demo-data")


def pod_of(objects: list[dict[str, Any]], name: str) -> dict[str, Any]:
    (found,) = [o for o in objects if o["kind"] in {"Deployment", "Job"} and o["metadata"]["name"] == name]
    spec: dict[str, Any] = found["spec"]["template"]["spec"]
    return spec


def test_the_database_ca_is_mounted_in_every_pod_that_connects(tmp_path: Path) -> None:
    objects = render(
        "cairn", {**CAIRN_FULL, "database": {"secretName": "db", "secretKey": "k", "caBundle": DB_CA}}, tmp_path
    )
    for name in PODS:
        pod = pod_of(objects, name)
        assert {"name": "database-ca", "configMap": {"name": "pg-ca"}} in pod["volumes"], name
        mounts = {m["name"]: m for m in pod["containers"][0]["volumeMounts"]}
        assert mounts["database-ca"]["mountPath"] == "/etc/cairn/db-ca" and mounts["database-ca"]["readOnly"], name


def test_the_database_ca_works_with_the_other_two_bundles(tmp_path: Path) -> None:
    values = {
        **CAIRN_FULL,
        "database": {"secretName": "db", "secretKey": "k", "caBundle": DB_CA},
        "auth": {**CAIRN_FULL["auth"], "caBundle": {"configMap": "sso-ca", "key": "ca.pem"}},
    }
    objects = render("cairn", values, tmp_path)
    for name, others in (("rel-api", {"oidc-ca-bundle"}), ("rel-worker", {"webhook-secrets", "ca-bundle"})):
        pod = pod_of(objects, name)
        volumes = [v["name"] for v in pod["volumes"]]
        mounts = [m["name"] for m in pod["containers"][0]["volumeMounts"]]
        assert set(volumes) == others | {"database-ca"} == set(mounts), name
        assert len(set(m["mountPath"] for m in pod["containers"][0]["volumeMounts"])) == len(mounts), name


def test_no_database_ca_by_default(tmp_path: Path) -> None:
    objects = render("cairn", CAIRN_FULL, tmp_path)
    for name in PODS:
        pod = pod_of(objects, name)
        assert "database-ca" not in {v["name"] for v in pod.get("volumes", [])}, name
        assert "database-ca" not in {m["name"] for m in pod["containers"][0].get("volumeMounts", [])}, name

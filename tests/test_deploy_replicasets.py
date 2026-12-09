"""The sandbox namespace allows 30 ReplicaSets: deploys keep few and prune empty ones."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEPLOYMENTS = [
    "deploy/helm/cairn/templates/deployment.yaml",
    "deploy/helm/cairn/templates/worker-deployment.yaml",
    "deploy/helm/cairn-dev-postgres/templates/deployment.yaml",
    "deploy/helm/cairn-keycloak/templates/deployment.yaml",
]


def test_every_deployment_keeps_few_old_replicasets() -> None:
    for path in DEPLOYMENTS:
        text = (ROOT / path).read_text()
        assert "\n  revisionHistoryLimit: 2\n" in text, path


def test_the_openshift_deploy_prunes_empty_replicasets_before_the_first_helm_upgrade() -> None:
    script = (ROOT / "deploy/targets/openshift/deploy").read_text()
    prune = script.index('cd_prune_replicasets "$ns"')
    assert prune < script.index("helm upgrade")
    lib = (ROOT / "deploy/cd/lib.sh").read_text()
    body = lib[lib.index("cd_prune_replicasets() {") :]
    body = body[: body.index("\n}\n")]
    assert "@.spec.replicas==0" in body
    assert '"Deployment"' in body
    assert "return 0" in body

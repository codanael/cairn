"""A deploy restarts the throwaway PostgreSQL only when its own files change, not on every commit."""

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy" / "targets" / "openshift" / "deploy"


def test_the_dev_postgres_image_is_tagged_by_its_files_not_by_the_commit() -> None:
    script = DEPLOY.read_text(encoding="utf-8")
    assert "cairn-dev-postgres:$version" not in script
    assert 'db_image="$OPENSHIFT_REGISTRY/$ns/cairn-dev-postgres:$db_tag"' in script
    # Both PostgreSQL releases (Cairn's and Keycloak's) use the same stable tag.
    assert script.count('--set-string "image=$pull_registry/$ns/cairn-dev-postgres:$db_tag"') == 2
    # The image is built only when the tag is not in the cluster registry yet.
    check = script.index("imagestreamtags/cairn-dev-postgres:$db_tag")
    assert check < script.index('cd_build_push "$engine" deploy/dev-postgres/Dockerfile "$db_image"')


def test_the_dev_postgres_tag_is_stable_and_follows_its_files(tmp_path: Path) -> None:
    line = next(x for x in DEPLOY.read_text(encoding="utf-8").splitlines() if x.strip().startswith("db_tag="))
    command = line.strip().removeprefix('db_tag="$(').removesuffix(')"')

    def tag(root: Path) -> str:
        out = subprocess.run(  # noqa: S603 (fixed shell, the command comes from the deploy script)
            ["bash", "-c", command],
            env={"CD_ROOT": str(root), "PATH": "/usr/bin:/bin"},
            capture_output=True,
            text=True,
            check=True,
        )
        return out.stdout.strip()

    files = tmp_path / "deploy" / "dev-postgres"
    files.mkdir(parents=True)
    (files / "Dockerfile").write_text("FROM x\n")
    (files / "entrypoint.py").write_text("print()\n")
    first = tag(tmp_path)
    assert len(first) == 12
    assert tag(tmp_path) == first
    (files / "entrypoint.py").write_text("print(1)\n")
    assert tag(tmp_path) != first

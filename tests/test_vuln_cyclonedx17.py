"""CycloneDX 1.7 SBOMs (roadmap phase 9, step 1, migration 0091).

- 1.7 is read by the reader and the database; 1.3 is still refused; Python and SQL list the same versions.
- A component with `isExternal: true` is not installed software: it and its nested components give no item (but a
  nested one with its own `isExternal` that is not `true` stays), and the number left out is kept. Only in 1.7.
- `versionRange` is never read as a version.
- Licences that mix names and expressions in one list are all read.
- A small SBOM made by Trivy 0.77.0 loads.
- A list loaded before the migration is kept.
"""

# ruff: noqa: E402, F401, F811  (runtime imports come after the guard; fixtures are imported from the sibling test)

import json
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn import migrate
from cairn.vuln import sbom
from cairn.vuln.sbom import SbomError, read_sbom
from test_auth import Api, as_dict, run
from test_recon_match import new_ci, new_org, scalar
from test_vuln_software import ACTOR, bom, comp, database, open_mode, software, upload

# Made from the SBOM Trivy 0.77.0 wrote for the Keycloak image
# quay.io/keycloak/keycloak@sha256:95de2c5998d1992acdaea863aa4c71054cce7ee2e07db80936c8785564308c4e (the image of
# deploy/targets/openshift/deploy): the operating system, 59 Maven components and 4 rpm packages (bash, glibc, libgcc,
# ncurses-libs) with the `dependencies` of the main component and of the rpm packages, with the Trivy properties (file
# paths, layer digests) and the tool's local image name removed.
TRIVY = Path(__file__).parent / "data" / "vuln" / "trivy-keycloak-cyclonedx17.json"


def test_python_and_the_database_list_the_same_versions(database: str) -> None:
    with psycopg.connect(database) as conn:
        row = conn.execute(b"select vuln.sbom_versions(), vuln.sbom_versions_text()").fetchone()
    assert row is not None
    assert tuple(row[0]) == sbom._VERSIONS and row[1] == sbom.versions_text()


def test_a_1_7_file_is_read_and_1_3_is_refused() -> None:
    assert read_sbom(json.dumps(bom([], "1.7")).encode())["specVersion"] == "1.7"
    with pytest.raises(SbomError, match=r"1\.4, 1\.5, 1\.6 and 1\.7"):
        read_sbom(json.dumps(bom([], "1.3")).encode())


def test_external_components_ranges_and_mixed_licences(database: str) -> None:
    doc = bom(
        [
            comp("kept", "pkg:npm/kept@1.0.0", "1.0.0", licenses=[
                {"license": {"id": "MIT"}}, {"license": {"name": "Acme Terms"}},
                {"expression": "GPL-2.0-only OR BSD-3-Clause"},
            ]),
            comp("platform", "pkg:npm/platform@9.0.0", "9.0.0", isExternal=True,
                 components=[
                     comp("inside-platform", "pkg:npm/inside@1.0.0", "1.0.0"),
                     comp("own-false", "pkg:npm/ownfalse@1.0.0", "1.0.0", isExternal=False),
                     comp("own-string", "pkg:npm/ownstring@1.0.0", "1.0.0", isExternal="true"),
                     comp("deep", "pkg:npm/deep@1.0.0", "1.0.0",
                          components=[comp("deeper", "pkg:npm/deeper@1.0.0", "1.0.0")]),
                 ]),
            comp("ext-range", "pkg:npm/extrange", None, isExternal=True, versionRange="vers:npm/>=1.0.0|<2.0.0"),
            # Not valid: versionRange is for an external component only. Still listed, without a version.
            comp("ranged", "pkg:npm/ranged", None, versionRange="vers:npm/>=1.0.0|<2.0.0"),
        ],
        "1.7",
    )  # fmt: skip

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        app = await new_ci(api, "application", "shop", org)
        loaded = await upload(api, app, doc)
        # Left out: platform, inside-platform, deep, deeper, ext-range (own-false and own-string stay listed).
        assert loaded["spec_version"] == "1.7" and loaded["item_count"] == 4 and loaded["external_count"] == 5
        listed = await software(api, app)
        assert as_dict(listed["lists"][0])["external_count"] == 5  # type: ignore[index]
        items = {as_dict(i)["name"]: as_dict(i) for i in listed["items"]}  # type: ignore[union-attr]
        assert set(items) == {"kept", "ranged", "ownfalse", "ownstring"}
        assert items["ranged"]["version"] is None
        assert sorted(items["kept"]["licences"]) == ["Acme Terms", "GPL-2.0-only OR BSD-3-Clause", "MIT"]  # type: ignore[arg-type]

    run(open_mode(database), scenario)


def test_isexternal_is_read_in_1_7_only(database: str) -> None:
    doc = bom([comp("lib", "pkg:npm/lib@1.0.0", "1.0.0", isExternal=True)], "1.6")

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        app = await new_ci(api, "application", "shop", org)
        loaded = await upload(api, app, doc)
        assert loaded["item_count"] == 1 and loaded["external_count"] == 0

    run(open_mode(database), scenario)


def test_a_trivy_1_7_sbom_loads(database: str) -> None:
    doc = json.loads(TRIVY.read_text())

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Retail")
        app = await new_ci(api, "application", "keycloak", org)
        loaded = await upload(api, app, doc)
        assert loaded["spec_version"] == "1.7" and loaded["item_count"] == 65 and loaded["external_count"] == 0
        assert loaded["unidentified_count"] == 2 and loaded["identified_count"] == 63
        items = {as_dict(i)["name"]: as_dict(i) for i in (await software(api, app))["items"]}  # type: ignore[union-attr]
        assert items["jandex"]["direct"] is True  # the main component depends on it
        assert items["bash"]["direct"] is False and "rpm" in str(items["bash"]["purl"])  # a system package

    run(open_mode(database), scenario)


def test_a_list_loaded_before_the_migration_is_kept(postgres: Postgres, tmp_path: Path) -> None:
    before = tmp_path / "before"
    before.mkdir()
    for f in migrate.MIGRATIONS_DIR.glob("*.sql"):
        if not f.name.startswith("0091_"):
            (before / f.name).write_text(f.read_text())
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(b'create database "vuln_cdx17_old"')
    url = f"{base}&dbname=vuln_cdx17_old"
    assert migrate.migrate(url, before)
    old = bom([comp("old", "pkg:npm/old@1.0.0", "1.0.0")], "1.6")

    async def load(api: Api) -> None:
        org = await new_org(api, "Retail")
        app = await new_ci(api, "application", "shop", org)
        assert (await upload(api, app, old))["item_count"] == 1

    run(open_mode(url), load)
    assert len(migrate.migrate(url)) == 1  # only 0091 is left
    with psycopg.connect(url) as conn:
        row = conn.execute(b"select count(*), min(spec_version) from vuln.software_list").fetchone()
    assert row == (1, "1.6")

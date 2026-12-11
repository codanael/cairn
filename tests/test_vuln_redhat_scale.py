"""Scale of the Red Hat loader (phase 5 step 8, ADR 0046): a first import of generated CSAF VEX documents.

Red Hat publishes some tens of thousands of documents; most name a few packages, some (the kernel) hundreds of
binary rpms in many products. By default this test imports 400 generated documents of a heavy shape (40 rpm names in
3 products of RHEL 8 and 9 and one EUS product, 2 architectures, so 480 fixed products each) and holds the time
extrapolated to 50,000 such documents to 60 minutes; `CAIRN_VULN_REDHAT_SCALE` sets the number of documents.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import json
import os
import time
import zipfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg

from cairn import migrate
from cairn.vuln import feeds, mirror
from test_recon_match import scalar
from test_vuln_feeds import do_import

# Timed against limits: under pytest-xdist the scale tests share one worker, so they never compete with each other.
pytestmark = pytest.mark.xdist_group("scale")

DOCS = int(os.environ.get("CAIRN_VULN_REDHAT_SCALE", "400"))
TARGET = 50_000
LIMIT = 60 * 60  # seconds for TARGET documents
NAMES = 40
PRODUCTS = [("BaseOS-9.4.0.Z.MAIN", "cpe:/o:redhat:enterprise_linux:9::baseos", "el9_4"),
            ("BaseOS-8.10.0.Z.MAIN", "cpe:/o:redhat:enterprise_linux:8::baseos", "el8_10"),
            ("BaseOS-9.2.0.Z.EUS", "cpe:/o:redhat:rhel_eus:9.2::baseos", "el9_2")]  # fmt: skip


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"vuln_redhat_scale_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    with psycopg.connect(url) as conn:
        conn.execute(b"update vuln.feed set enabled = true where code = 'redhat-vex'")
    yield url


def document(n: int) -> dict[str, object]:
    cve = f"CVE-2098-{n:05d}"
    platforms = [{"category": "product_name", "name": p, "product": {
        "name": p, "product_id": p, "product_identification_helper": {"cpe": cpe}}}
        for p, cpe, _ in PRODUCTS]  # fmt: skip
    components, relationships, fixed = [], [], []
    for k in range(NAMES):
        for platform, _, release in PRODUCTS:
            for arch in ("src", "x86_64"):
                pid = f"pkg{k}-1:{n % 7}.{k}.1-{n}.{release}.{arch}"
                purl = f"pkg:rpm/redhat/pkg{k}@{n % 7}.{k}.1-{n}.{release}?arch={arch}&epoch=1"
                components.append({"category": "product_version", "name": pid, "product": {
                    "name": pid, "product_id": pid, "product_identification_helper": {"purl": purl}}})  # fmt: skip
                relationships.append({"category": "default_component_of",
                                      "full_product_name": {"name": pid, "product_id": f"{platform}:{pid}"},
                                      "product_reference": pid, "relates_to_product_reference": platform})  # fmt: skip
                fixed.append(f"{platform}:{pid}")
    return {
        "document": {"tracking": {"id": cve, "current_release_date": "2026-12-01T00:00:00+00:00"},
                     "title": f"generated {n}", "aggregate_severity": {"text": "Moderate"}},
        "product_tree": {"branches": [{"category": "vendor", "name": "Red Hat", "branches": [
            {"category": "product_family", "name": "RHEL", "branches": platforms},
            {"category": "architecture", "name": "all", "branches": components}]}],
            "relationships": relationships},
        "vulnerabilities": [{"cve": cve, "product_status": {"fixed": fixed}, "remediations": [{
            "category": "vendor_fix", "url": f"https://access.redhat.com/errata/RHSA-2098:{n}", "product_ids": fixed}],
            "scores": [{"cvss_v3": {"vectorString": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N"}}]}],
    }  # fmt: skip


def test_a_first_import_of_heavy_documents_stays_within_the_limit(database: str, tmp_path: Path) -> None:
    folder = tmp_path / "redhat-vex"
    folder.mkdir()
    with zipfile.ZipFile(folder / "rh-full.zip", "w", zipfile.ZIP_DEFLATED) as out:
        for n in range(DOCS):
            out.writestr(f"cve-2098-{n:05d}.json", json.dumps(document(n)))
    mirror.index(folder, "2026-12-10T06:00:00Z")
    started = time.monotonic()
    found = do_import(database, feeds.FolderMirror(tmp_path), "redhat-vex")
    took = time.monotonic() - started
    assert found["state"] == "done" and found["new"] == DOCS and found["failed"] == 0, found
    # rhel-8 and rhel-9 are loaded, the EUS stream is not: 2 statements per name and document.
    assert scalar(database, "select count(*) from vuln.affected where feed = 'redhat-vex'") == DOCS * NAMES * 2
    assert scalar(database, "select count(*) from vuln.patch_fix") == DOCS * NAMES * 2
    per_doc = took / DOCS
    print(f"\nRed Hat: {DOCS} documents in {took:.1f} s; {TARGET} would take about {per_doc * TARGET / 60:.0f} min")
    assert per_doc * TARGET < LIMIT, f"{per_doc * TARGET:.0f} s for {TARGET} documents"

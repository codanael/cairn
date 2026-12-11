"""The first import of NVD at the scale of the design (phase 5 step 6, ADR 0044): a full set of 300,000 CVE records in
150 pages of 2,000, with 7 CPE ranges each (2.1 million ranges), is imported from a folder mirror within the time and
memory limits. Then the same import again reads no file, and a package of the estate with a CPE product is matched.

The full size takes minutes (ADR 0044), too long for every check run: by default the test imports 10 pages of the same
shape (20,000 records) and holds the time of the full size, extrapolated per record, to the limit. Set
`CAIRN_VULN_NVD_SCALE` to 300000 for the full size. The pages are generated without random values.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import json
import os
import resource
import time
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg
from psycopg_pool import AsyncConnectionPool

from cairn import migrate
from cairn.config import Settings
from cairn.jobs import store as jobs_store
from cairn.telemetry import Telemetry
from cairn.vuln import feeds, mirror
from cairn.vuln.jobs import import_feed

# Timed against limits: under pytest-xdist the scale tests share one worker, so they never compete with each other.
pytestmark = pytest.mark.xdist_group("scale")

FULL = 300_000
RECORDS = int(os.environ.get("CAIRN_VULN_NVD_SCALE") or 20_000)
PAGE = 2000
# Seconds for the first import of the full size (extrapolated from RECORDS). Generous: a developer machine with
# PostgreSQL 16 takes about 8 minutes for 300,000 records.
LIMIT_FULL_SECONDS = 1800.0
# Growth of the peak memory of this process during the import (one page and one batch at a time).
LIMIT_MEMORY = 1024**3


def cve(n: int) -> dict[str, object]:
    product = f"product-{n % 20_000}"
    criteria = f"cpe:2.3:a:vendor-{n % 2_000}:{product}:*:*:*:*:*:*:*:*"
    matches = [{"vulnerable": True, "criteria": criteria, "versionStartIncluding": f"{r}.0",
                "versionEndExcluding": f"{r}.{n % 9 + 1}"} for r in range(6)]  # fmt: skip
    matches.append({"vulnerable": True, "criteria": f"cpe:2.3:a:vendor-{n % 2_000}:{product}:9.{n % 7}:*:*:*:*:*:*:*"})
    matches.append({"vulnerable": False, "criteria": "cpe:2.3:o:linux:linux_kernel:-:*:*:*:*:*:*:*"})
    return {"cve": {
        "id": f"CVE-{2000 + n // 100_000}-{n % 100_000:05d}", "published": "2024-01-01T00:00:00.000",
        "lastModified": "2026-12-01T00:00:00.000", "vulnStatus": "Analyzed",
        "descriptions": [{"lang": "en", "value": f"A generated record {n} of the scale test of the NVD loader. " * 3}],
        "metrics": {"cvssMetricV31": [{"source": "nvd@nist.gov", "type": "Primary", "cvssData": {
            "version": "3.1", "vectorString": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H", "baseScore": 9.8}}]},
        "configurations": [{"nodes": [{"operator": "OR", "negate": False, "cpeMatch": matches}]}],
        "references": [{"url": f"https://example.test/advisory/{n}", "tags": ["Vendor Advisory"]}],
    }}  # fmt: skip


def write_pages(folder: Path) -> None:
    folder.mkdir(parents=True)
    for page, start in enumerate(range(0, RECORDS, PAGE), start=1):
        records = [cve(n) for n in range(start, min(start + PAGE, RECORDS))]
        body = {"resultsPerPage": PAGE, "startIndex": start, "totalResults": RECORDS, "vulnerabilities": records}
        (folder / f"nvd-full-20261210T060000Z-{page:05d}.json.gz").write_bytes(
            feeds.gzip_bytes(json.dumps(body).encode())
        )
    mirror.index(folder, "2026-12-10T06:00:00Z")


async def run_import(url: str, root: Path) -> dict[str, object]:
    telemetry = Telemetry.create(Settings(database_url=url))
    try:
        async with AsyncConnectionPool(url, min_size=1, max_size=2, open=False) as pool:
            return await import_feed(jobs_store.Db(pool, telemetry).fetch, feeds.FolderMirror(root), "nvd", None)
    finally:
        telemetry.shutdown()


def test_the_first_import_of_a_full_size_set_stays_within_the_limits(postgres: Postgres, tmp_path: Path) -> None:
    name = f"vuln_nvd_scale_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    with psycopg.connect(url) as conn:
        conn.execute(b"update vuln.feed set enabled = true where code = 'nvd'")
        # A package of the estate with the CPE product of some records, in a version that some ranges hold.
        conn.execute(b"""
            insert into vuln.package (ecosystem, namespace, name, purl_base, scheme)
            values ('cpe', 'vendor-7', 'product-7', 'pkg:cpe/vendor-7/product-7', 'generic')""")  # fmt: skip
        conn.execute(b"""insert into vuln.package_version (package_id, version, key_rev)
                         select id, '3.0.5', 0 from vuln.package where purl_base = 'pkg:cpe/vendor-7/product-7'""")
    root = tmp_path / "mirror"
    write_pages(root / "nvd")

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    start = time.perf_counter()
    found = asyncio.run(run_import(url, root))
    seconds = time.perf_counter() - start
    grown = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024 - peak
    assert found["state"] == "done" and found["new"] == RECORDS and found["failed"] == 0, found
    assert seconds * FULL / RECORDS < LIMIT_FULL_SECONDS, (seconds, RECORDS)
    assert grown < LIMIT_MEMORY, grown
    with psycopg.connect(url) as conn:
        counts = conn.execute(b"""
            select (select count(*) from vuln.vulnerability), (select count(*) from vuln.affected where feed = 'nvd'),
                   (select count(*) from vuln.affected_range r where not r.readable)""").fetchone()  # fmt: skip
    assert counts == (RECORDS, RECORDS, 0)

    again = asyncio.run(run_import(url, root))
    assert again["state"] == "done" and again["files_applied"] == 0

    with psycopg.connect(url) as conn:
        conn.execute(b"select vuln.start_match()")
        result = conn.execute(b"select vuln.run_match(false)").fetchone()
        assert result is not None
        matched = conn.execute(
            b"""select count(*), bool_or(exact) from vuln.version_match where feed = 'nvd'"""
        ).fetchone()
    # product-7 is named by the records 7, 20,007, ...: each has the range 3.0 to before 3.x (x from 1 to 9).
    assert matched is not None and matched[0] >= 1 and matched[1] is False, matched

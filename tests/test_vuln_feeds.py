"""Vulnerability feeds, step 3: the feed framework, the mirror job, OSV, KEV and EPSS (roadmap 5.2, part 1, ADR 0039,
migration 0044).

- An import from a folder of sample files creates vulnerabilities, aliases and ranges; the same import again writes
  nothing.
- A changed advisory replaces its ranges; a withdrawn one is marked.
- An OSV advisory with a CVE alias joins the CVE row.
- KEV sets the dates; EPSS writes only changed scores.
- A killed import goes on from the next file.
- The import makes no call outside the mirror (a test checks the hosts); the mirror job calls only the public feeds
  and the mirror.
- Feed files are never trusted: a document that cannot be read is counted and reported, and the import goes on.
- `GET /feeds`, `GET /feeds/imports` (every role) and `PATCH /feeds/{code}` (administrators).

The sample files of tests/data/vuln are small, hand-made files in the real formats (OSV JSON, the CISA KEV JSON file,
the EPSS CSV file), with the manifests of `python -m cairn.vuln.mirror index`.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import gzip
import hashlib
import http.server
import io
import json
import shutil
import socket
import threading
import time
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg
from psycopg_pool import AsyncConnectionPool

from cairn import migrate
from cairn.config import Settings
from cairn.jobs import store as jobs_store
from cairn.telemetry import Telemetry
from cairn.vuln import feeds, mirror
from cairn.vuln.jobs import import_feed
from test_auth import Api, FakeIssuer, TestKey, as_dict, oidc, run
from test_recon_match import process, refused, scalar, user

DATA = Path(__file__).parent / "data" / "vuln"
LOG4SHELL = "CVE-2021-44228"
GHSA_LOG4SHELL = "GHSA-jfh8-c2jp-5v3q"


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("vuln-feeds-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"vuln_feeds_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


def rows(url: str, sql: str, *params: object) -> list[tuple[object, ...]]:
    with psycopg.connect(url) as conn:
        return conn.execute(sql.encode(), params).fetchall()


async def _import(url: str, source: feeds.Mirror, code: str, job_id: int | None = None) -> dict[str, object]:
    telemetry = Telemetry.create(Settings(database_url=url))
    try:
        async with AsyncConnectionPool(url, min_size=1, max_size=2, open=False) as pool:
            db = jobs_store.Db(pool, telemetry)
            return await import_feed(db.fetch, source, code, job_id)
    finally:
        telemetry.shutdown()


def do_import(url: str, source: feeds.Mirror, code: str, job_id: int | None = None) -> dict[str, object]:
    return asyncio.run(_import(url, source, code, job_id))


def import_all(url: str, root: Path = DATA) -> dict[str, dict[str, object]]:
    found = feeds.FolderMirror(root)
    return {code: do_import(url, found, code) for code in ("osv-maven", "osv-pypi", "osv-npm", "kev", "epss")}


def copy_data(tmp: Path) -> Path:
    root = tmp / "mirror"
    shutil.copytree(DATA, root)
    return root


def write_doc(root: Path, feed: str, name: str, doc: object) -> None:
    (root / feed / name).write_bytes(json.dumps(doc).encode() if not isinstance(doc, bytes) else doc)
    mirror.index(root / feed, "2026-12-11T06:00:00Z")


def ranges(url: str, code: str, name: str) -> set[tuple[object, ...]]:
    return set(rows(url, """
        select r.introduced, r.fixed, r.last_affected, r.readable
        from vuln.affected_range r join vuln.affected a on a.id = r.affected_id
        join vuln.vulnerability v on v.id = a.vuln_id
        where v.code = %s and a.name = %s""", code, name))  # fmt: skip


def snapshot(url: str) -> list[tuple[object, ...]]:
    """The row versions of every feed table: equal snapshots mean nothing was written."""
    return rows(url, """
        select 'v', count(*), coalesce(sum(xmin::text::bigint), 0) from vuln.vulnerability
        union all select 'd', count(*), coalesce(sum(xmin::text::bigint), 0) from vuln.feed_doc
        union all select 'a', count(*), coalesce(sum(xmin::text::bigint), 0) from vuln.affected
        union all select 'r', count(*), coalesce(sum(xmin::text::bigint), 0) from vuln.affected_range
        union all select 'l', count(*), coalesce(sum(xmin::text::bigint), 0) from vuln.vuln_alias
        union all select 'e', count(*), coalesce(sum(xmin::text::bigint), 0) from vuln.epss""")  # fmt: skip


# --- AC1: an import from a folder; the same import again writes nothing ---------------------------------------------


def test_ac1_an_import_from_sample_files_creates_vulnerabilities_aliases_and_ranges(database: str) -> None:
    results = import_all(database)
    assert all(r["state"] == "done" for r in results.values()), results
    assert results["osv-maven"]["new"] == 2 and results["osv-maven"]["failed"] == 0
    assert results["kev"]["new"] == 2 and results["epss"]["new"] == 4

    codes = {r[0] for r in rows(database, "select code from vuln.vulnerability")}
    assert {LOG4SHELL, "CVE-2021-45046", "CVE-2023-32681", "CVE-2020-8203"} <= codes
    assert GHSA_LOG4SHELL not in codes  # the advisory joined the CVE row
    aliases = set(rows(database, "select a.alias, v.code from vuln.vuln_alias a join vuln.vulnerability v"
                                 " on v.id = a.vuln_id"))  # fmt: skip
    assert {(GHSA_LOG4SHELL, LOG4SHELL), ("PYSEC-2023-74", "CVE-2023-32681")} <= aliases

    log4j = ranges(database, LOG4SHELL, "log4j-core")
    assert log4j == {
        ("2.13.0", "2.15.0", None, True),
        ("2.0-beta9", "2.3.1", None, True),
        ("2.4", "2.12.2", None, True),
    }
    assert ranges(database, "CVE-2021-45046", "log4j-core") >= {(None, "2.12.2", None, True)}  # introduced 0
    # Package identity in the normal form of vuln.parse_purl, also when OSV gives no purl.
    packages = set(rows(database, "select ecosystem, namespace, name from vuln.affected"))
    assert {("maven", "org.apache.logging.log4j", "log4j-core"), ("maven", "org.ops4j.pax.logging",
            "pax-logging-log4j2"), ("pypi", "", "requests"), ("npm", "", "lodash"),
            ("npm", "@example", "lodash-fork")} <= packages  # fmt: skip
    assert ranges(database, "CVE-2020-8203", "lodash-fork") == {(None, None, "1.2.0", True)}
    # A range with a "versions" list too gives its range only.
    assert ranges(database, "CVE-2023-32681", "requests") == {("2.3.0", "2.31.0", None, True)}
    # The keys order the versions: 2.14.1 is in [2.13.0, 2.15.0), 2.17.1 is not.
    inside = rows(database, """
        select v, exists (select 1 from vuln.affected_range r join vuln.affected a on a.id = r.affected_id
                          join vuln.vulnerability x on x.id = a.vuln_id
                          where x.code = %s and a.name = 'log4j-core'
                            and (r.introduced_key is null or vuln.version_key('maven', v) >= r.introduced_key)
                            and (r.fixed_key is null or vuln.version_key('maven', v) < r.fixed_key))
        from unnest(array['2.14.1', '2.17.1', '2.3', '2.12.1']) v""", LOG4SHELL)  # fmt: skip
    assert dict(rows_as_pairs(inside)) == {"2.14.1": True, "2.17.1": False, "2.3": True, "2.12.1": True}

    record = rows(database, "select severity, cvss_vector, summary, published, links -> 0 ->> 'url', record_feed,"
                            " kev_added::text, kev_due::text, kev_ransomware from vuln.vulnerability where code = %s",
                  LOG4SHELL)[0]  # fmt: skip
    assert (
        record[0] == "critical"
        and str(record[1]).startswith("CVSS:3.1/")
        and record[2] == "Remote code injection in Log4j"
    )
    assert record[4] == "https://nvd.nist.gov/vuln/detail/CVE-2021-44228" and record[5] == "osv-maven"
    assert record[6:] == ("2021-12-10", "2021-12-24", True)
    assert rows(database, "select score, percentile, as_of::text from vuln.epss where code = %s", LOG4SHELL) == [
        (0.94358, 0.99956, "2026-12-09")
    ]
    feed = rows(database, "select last_success_at is not null, data_date from vuln.feed where code = 'osv-maven'")[0]
    assert feed[0] is True and feed[1] is not None


def rows_as_pairs(found: list[tuple[object, ...]]) -> list[tuple[object, object]]:
    return [(r[0], r[1]) for r in found]


def test_ac1_the_same_import_again_writes_nothing(database: str) -> None:
    import_all(database)
    before = snapshot(database)
    again = import_all(database)
    assert all(r["state"] == "done" and r["files_applied"] == 0 for r in again.values()), again
    assert snapshot(database) == before
    # Even when the files are read again (applied files forgotten), no document is written: same hashes.
    with psycopg.connect(database) as conn:
        conn.execute(b"delete from vuln.feed_file")
    third = import_all(database)
    assert third["osv-maven"]["unchanged"] == 2 and third["osv-maven"]["new"] == 0
    assert third["kev"]["unchanged"] == 2 and third["epss"]["unchanged"] == 4 and third["epss"]["changed"] == 0
    assert snapshot(database) == before


# --- AC2: a changed advisory replaces its ranges; a withdrawn one is marked -----------------------------------------


def test_ac2_a_changed_advisory_replaces_its_ranges_and_a_withdrawn_one_is_marked(
    database: str, tmp_path: Path
) -> None:
    root = copy_data(tmp_path)
    do_import(database, feeds.FolderMirror(root), "osv-maven")  # no KEV: a KEV entry keeps a CVE alive
    doc = json.loads((DATA / "osv-maven" / f"{GHSA_LOG4SHELL}.json").read_text())
    doc["modified"] = "2026-12-11T00:00:00Z"
    doc["affected"][0]["ranges"] = [{"type": "ECOSYSTEM", "events": [{"introduced": "2.0"}, {"fixed": "2.17.0"}]}]
    write_doc(root, "osv-maven", f"{GHSA_LOG4SHELL}.json", doc)
    found = do_import(database, feeds.FolderMirror(root), "osv-maven")
    assert found["changed"] == 1 and found["new"] == 0 and found["files_applied"] == 1
    assert ranges(database, LOG4SHELL, "log4j-core") == {("2.0", "2.17.0", None, True)}

    # An older version of the advisory does not come back.
    old = json.loads((DATA / "osv-maven" / f"{GHSA_LOG4SHELL}.json").read_text())
    old["summary"] = "an older copy"
    write_doc(root, "osv-maven", f"{GHSA_LOG4SHELL}.json", old)
    assert do_import(database, feeds.FolderMirror(root), "osv-maven")["unchanged"] == 1
    assert ranges(database, LOG4SHELL, "log4j-core") == {("2.0", "2.17.0", None, True)}

    gone = json.loads((DATA / "osv-maven" / "GHSA-7rjr-3q55-vv33.json").read_text())
    gone["modified"] = "2026-12-12T00:00:00Z"
    gone["withdrawn"] = "2026-12-12T00:00:00Z"
    write_doc(root, "osv-maven", "GHSA-7rjr-3q55-vv33.json", gone)
    found = do_import(database, feeds.FolderMirror(root), "osv-maven")
    assert found["withdrawn"] == 1
    assert scalar(database, "select withdrawn from vuln.vulnerability where code = 'CVE-2021-45046'") is True
    assert ranges(database, "CVE-2021-45046", "log4j-core") == set()
    assert scalar(database, "select withdrawn from vuln.feed_doc where doc_key = 'GHSA-7rjr-3q55-vv33'") is True
    assert scalar(database, "select withdrawn from vuln.vulnerability where code = %s", LOG4SHELL) is False

    # Taken back again by the feed: no longer withdrawn.
    gone.pop("withdrawn")
    gone["modified"] = "2026-12-13T00:00:00Z"
    write_doc(root, "osv-maven", "GHSA-7rjr-3q55-vv33.json", gone)
    do_import(database, feeds.FolderMirror(root), "osv-maven")
    assert scalar(database, "select withdrawn from vuln.vulnerability where code = 'CVE-2021-45046'") is False
    assert ranges(database, "CVE-2021-45046", "log4j-core") != set()
    # A CVE that KEV lists is not withdrawn when its advisory is.
    do_import(database, feeds.FolderMirror(root), "kev")
    gone["modified"] = "2026-12-14T00:00:00Z"
    gone["withdrawn"] = "2026-12-14T00:00:00Z"
    write_doc(root, "osv-maven", "GHSA-7rjr-3q55-vv33.json", gone)
    do_import(database, feeds.FolderMirror(root), "osv-maven")
    assert scalar(database, "select withdrawn from vuln.vulnerability where code = 'CVE-2021-45046'") is False


# --- AC3: an OSV advisory with a CVE alias joins the CVE row --------------------------------------------------------


def test_ac3_an_advisory_with_a_cve_alias_joins_the_cve_row(database: str, tmp_path: Path) -> None:
    root = copy_data(tmp_path)
    # KEV first: the CVE row exists before any advisory names it.
    do_import(database, feeds.FolderMirror(root), "kev")
    cve_id = scalar(database, "select id from vuln.vulnerability where code = %s", LOG4SHELL)
    do_import(database, feeds.FolderMirror(root), "osv-maven")
    assert scalar(database, "select id from vuln.vulnerability where code = %s", LOG4SHELL) == cve_id
    assert scalar(database, "select vuln_id from vuln.vuln_alias where alias = %s", GHSA_LOG4SHELL) == cve_id
    assert scalar(database, "select count(*) from vuln.vulnerability where code like 'GHSA-%%'") == 0
    # OSV now writes the record; KEV keeps its dates.
    assert (
        scalar(database, "select summary from vuln.vulnerability where id = %s", cve_id)
        == "Remote code injection in Log4j"
    )
    assert scalar(database, "select kev_added::text from vuln.vulnerability where id = %s", cve_id) == "2021-12-10"
    # An advisory with no CVE keeps its own id; an id in lower case is read as a CVE id.
    write_doc(root, "osv-pypi", "GHSA-xxxx-yyyy-zzzz.json", {
        "id": "GHSA-xxxx-yyyy-zzzz", "modified": "2026-01-01T00:00:00Z", "aliases": [],
        "affected": [{"package": {"ecosystem": "PyPI", "name": "Some_Package"},
                      "ranges": [{"type": "ECOSYSTEM",
                                  "events": [{"introduced": "0"}, {"fixed": "1.0"}]}]}]})  # fmt: skip
    write_doc(
        root,
        "osv-pypi",
        "PYSEC-2026-1.json",
        {"id": "PYSEC-2026-1", "modified": "2026-01-01T00:00:00Z", "aliases": ["cve-2026-0001"], "affected": []},
    )
    do_import(database, feeds.FolderMirror(root), "osv-pypi")
    assert ranges(database, "GHSA-xxxx-yyyy-zzzz", "some-package") == {(None, "1.0", None, True)}
    assert scalar(database, "select count(*) from vuln.vulnerability where code = 'CVE-2026-0001'") == 1


# --- AC4: KEV dates and EPSS scores -----------------------------------------------------------------------------------


def test_ac4_kev_sets_the_dates_and_a_cve_that_leaves_the_list_loses_them(database: str, tmp_path: Path) -> None:
    root = copy_data(tmp_path)
    found = do_import(database, feeds.FolderMirror(root), "kev")
    assert found["new"] == 2
    assert rows(database, "select kev_added::text, kev_due::text, kev_ransomware from vuln.vulnerability"
                          " where code = 'CVE-2021-45046'") == [("2023-05-01", "2023-05-22", False)]  # fmt: skip
    kev = json.loads((DATA / "kev" / "known_exploited_vulnerabilities.json").read_text())
    kev["vulnerabilities"] = [kev["vulnerabilities"][0] | {"dueDate": "2021-12-31"}]
    write_doc(root, "kev", "known_exploited_vulnerabilities.json", kev)
    found = do_import(database, feeds.FolderMirror(root), "kev")
    assert found["changed"] == 1 and found["withdrawn"] == 1
    assert rows(database, "select kev_added, kev_due, kev_ransomware from vuln.vulnerability"
                          " where code = 'CVE-2021-45046'") == [(None, None, None)]  # fmt: skip
    assert scalar(database, "select kev_due::text from vuln.vulnerability where code = %s", LOG4SHELL) == "2021-12-31"
    # A file with no entry that can be read clears nothing.
    write_doc(root, "kev", "known_exploited_vulnerabilities.json", {"vulnerabilities": [{"cveID": "nope"}]})
    found = do_import(database, feeds.FolderMirror(root), "kev")
    assert found["failed"] == 1 and found["withdrawn"] == 0
    assert scalar(database, "select kev_added::text from vuln.vulnerability where code = %s", LOG4SHELL) == "2021-12-10"


def test_ac4_epss_writes_only_the_scores_that_changed(database: str, tmp_path: Path) -> None:
    root = copy_data(tmp_path)
    do_import(database, feeds.FolderMirror(root), "epss")
    before = dict(rows_as_pairs(rows(database, "select code, xmin::text from vuln.epss")))
    # The next day: one score changed, one CVE is new, the file is gzip.
    text = (DATA / "epss" / "epss_scores-2026-12-09.csv").read_text()
    text = text.replace("2026-12-09", "2026-12-10").replace("CVE-2020-8203,0.01434", "CVE-2020-8203,0.02000")
    text += "CVE-2026-0002,0.5,0.9\n"
    (root / "epss" / "epss_scores-2026-12-09.csv").unlink()
    write_doc(root, "epss", "epss_scores-2026-12-10.csv.gz", gzip.compress(text.encode()))
    found = do_import(database, feeds.FolderMirror(root), "epss")
    assert (found["new"], found["changed"], found["unchanged"]) == (1, 1, 3)
    after = dict(rows_as_pairs(rows(database, "select code, xmin::text from vuln.epss")))
    changed = {code for code in before if before[code] != after[code]}
    assert changed == {"CVE-2020-8203"}
    assert rows(database, "select score, as_of::text from vuln.epss where code = 'CVE-2020-8203'") == [
        (0.02, "2026-12-10")
    ]
    assert rows(database, "select as_of::text from vuln.epss where code = %s", LOG4SHELL) == [("2026-12-09",)]


# --- AC5: a killed import goes on from the next file ---------------------------------------------------------------


class Killed(BaseException):
    """The worker stops (as a pod that is killed): nothing after it runs."""


class KillOn:
    """A mirror that stops the process when a file is asked for."""

    def __init__(self, inner: feeds.Mirror, path: str) -> None:
        self.inner, self.path = inner, path
        self.asked: list[str] = []

    def get(self, folder: str, path: str, limit: int) -> bytes:
        self.asked.append(path)
        if path == self.path:
            raise Killed()
        return self.inner.get(folder, path, limit)


def test_ac5_a_killed_import_goes_on_from_the_next_file(database: str) -> None:
    source = feeds.FolderMirror(DATA)
    killer = KillOn(source, f"{GHSA_LOG4SHELL}.json")  # the second file of the manifest
    with pytest.raises(Killed):
        do_import(database, killer, "osv-maven", job_id=7)
    assert rows(database, "select state, files_applied, docs_new from vuln.feed_import") == [("running", 1, 1)]
    # Another import while it seems alive is refused; the same job, taken back by a worker, goes on.
    assert do_import(database, source, "osv-maven", job_id=8) == {"state": "busy"}
    again = KillOn(source, "GHSA-7rjr-3q55-vv33.json")
    found = do_import(database, again, "osv-maven", job_id=7)
    assert "GHSA-7rjr-3q55-vv33.json" not in again.asked  # the first file is not read again
    assert found["state"] == "done" and found["files_applied"] == 1 and found["new"] == 1
    assert rows(database, "select state, error is not null from vuln.feed_import order by id") == [
        ("failed", True),
        ("done", False),
    ]
    assert scalar(database, "select count(*) from vuln.feed_file where feed = 'osv-maven'") == 2
    # An import with no sign of life for 30 minutes is closed by the next one, whatever its job.
    with pytest.raises(Killed):
        do_import(database, KillOn(source, feeds.MANIFEST), "kev", job_id=9)
    with psycopg.connect(database) as conn:
        conn.execute(
            b"update vuln.feed_import set heartbeat_at = now() - interval '31 minutes' where state = 'running'"
        )
    assert do_import(database, source, "kev", job_id=10)["state"] == "done"


# --- AC6: the import calls only the mirror; the mirror job only the feeds and the mirror ------------------------------


class Recorder:
    """Records the hosts of every outgoing connection (socket.create_connection, as urllib uses)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.hosts: list[str] = []
        real = socket.create_connection

        def connect(address: tuple[str, int], *args: object, **kwargs: object) -> socket.socket:
            self.hosts.append(str(address[0]))
            return real(address, *args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(socket, "create_connection", connect)


class Files(http.server.BaseHTTPRequestHandler):
    """A small HTTP repository: GET, PUT and DELETE of files in memory; `/moved/...` answers a redirect."""

    store: dict[str, bytes] = {}
    seen: list[tuple[str, str, str | None]] = []

    def _record(self) -> None:
        self.seen.append((self.command, self.path, self.headers.get("Authorization")))

    def do_GET(self) -> None:  # noqa: N802 (the name http.server calls)
        self._record()
        if self.path.startswith("/moved/"):
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.2:1/elsewhere")
            self.end_headers()
            return
        data = self.store.get(self.path)
        if data is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_PUT(self) -> None:  # noqa: N802
        self._record()
        size = int(self.headers.get("Content-Length") or 0)
        self.store[self.path] = self.rfile.read(size)
        self.send_response(201)
        self.end_headers()

    def do_DELETE(self) -> None:  # noqa: N802
        self._record()
        found = self.store.pop(self.path, None)
        self.send_response(204 if found is not None else 404)
        self.end_headers()

    def log_message(self, *args: object) -> None:
        pass


def serve(handler: type[Files]) -> tuple[str, Callable[[], None]]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def stop() -> None:
        server.shutdown()
        server.server_close()

    return f"http://127.0.0.1:{server.server_address[1]}", stop


def repository() -> type[Files]:
    return type("Repo", (Files,), {"store": {}, "seen": []})


def test_ac6_an_import_from_an_http_mirror_calls_only_the_mirror(
    database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = repository()
    for path in DATA.rglob("*"):
        if path.is_file():
            repo.store[f"/cairn-feeds/{path.relative_to(DATA).as_posix()}"] = path.read_bytes()
    url, stop = serve(repo)
    try:
        source = feeds.open_mirror(f"{url}/cairn-feeds", "vuln-mirror", environ={"CAIRN_SECRET_VULN_MIRROR": "t0k3n"})
        recorder = Recorder(monkeypatch)
        found = {c: do_import(database, source, c) for c in ("osv-maven", "kev", "epss")}
    finally:
        stop()
    assert all(r["state"] == "done" for r in found.values()), found
    assert recorder.hosts and set(recorder.hosts) == {"127.0.0.1"}
    assert {s[2] for s in repo.seen} == {"Bearer t0k3n"} and {s[0] for s in repo.seen} == {"GET"}
    assert scalar(database, "select count(*) from vuln.vulnerability") == 2


def test_the_http_client_refuses_other_hosts_redirects_and_large_answers() -> None:
    repo = repository()
    repo.store["/big"] = b"x" * 2000
    url, stop = serve(repo)
    try:
        client = feeds.Http(["127.0.0.1"], token="secret", token_host="127.0.0.1")  # noqa: S106 (a test token)
        with pytest.raises(feeds.FeedError, match="not one Cairn may call"):
            client.get("https://example.org/x", 100)
        with pytest.raises(feeds.FeedError, match="answered 302"):
            client.get(f"{url}/moved/file", 100)
        with pytest.raises(feeds.FeedError, match="larger than 100 bytes"):
            client.get(f"{url}/big", 100)
        assert client.get(f"{url}/none", 100) is None
        assert ("GET", "/elsewhere", None) not in [(s[0], s[1], s[2]) for s in repo.seen]
        # The token goes only to its host.
        other = feeds.Http(["127.0.0.1"], token="secret", token_host="mirror.example")  # noqa: S106
        assert other.get(f"{url}/big", 5000) == b"x" * 2000
        assert repo.seen[-1][2] is None
    finally:
        stop()
    with pytest.raises(ValueError, match="https"):
        feeds.open_mirror("http://mirror.example/feeds")
    with pytest.raises(ValueError, match="absolute folder"):
        feeds.open_mirror("relative/folder")


def _all_zip(docs: dict[str, object]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, doc in docs.items():
            archive.writestr(name, json.dumps(doc))
    return buffer.getvalue()


def test_ac6_the_mirror_job_calls_only_the_feeds_and_the_mirror(database: str, monkeypatch: pytest.MonkeyPatch) -> None:
    upstream = repository()
    osv = {p.name: json.loads(p.read_text()) for p in (DATA / "osv-maven").glob("GHSA-*.json")}
    osv["MAL-2026-1.json"] = {"id": "MAL-2026-1", "modified": "2026-01-01T00:00:00Z"}
    upstream.store["/osv/Maven/all.zip"] = _all_zip(osv)
    upstream.store["/kev.json"] = (DATA / "kev" / "known_exploited_vulnerabilities.json").read_bytes()
    upstream.store["/epss.csv.gz"] = gzip.compress((DATA / "epss" / "epss_scores-2026-12-09.csv").read_bytes())
    target = repository()
    up_url, stop_up = serve(upstream)
    target_url, stop_target = serve(target)
    env = {
        "CAIRN_VULN_MIRROR": f"{target_url}/repo", "CAIRN_VULN_MIRROR_SECRET": "mirror-writer",
        "CAIRN_SECRET_MIRROR_WRITER": "w-token", "CAIRN_VULN_OSV_URL": f"{up_url}/osv",
        "CAIRN_VULN_KEV_URL": f"{up_url}/kev.json", "CAIRN_VULN_EPSS_URL": f"{up_url}/epss.csv.gz",
    }  # fmt: skip
    try:
        recorder = Recorder(monkeypatch)
        assert mirror.main(["--feeds", "osv-maven,kev,epss"], env) == 0
        first = len([s for s in target.seen if s[0] == "PUT"])
        assert mirror.main(["--feeds", "osv-maven,kev,epss"], env) == 0  # nothing changed: only the manifests again
        second = [s for s in target.seen if s[0] == "PUT"][first:]
        assert {s[1].rsplit("/", 1)[-1] for s in second} == {feeds.MANIFEST}
        # The files are read by Cairn's import, through the same repository.
        source = feeds.open_mirror(f"{target_url}/repo")
        found = {c: do_import(database, source, c) for c in ("osv-maven", "kev", "epss")}
    finally:
        stop_up()
        stop_target()
    assert set(recorder.hosts) == {"127.0.0.1"}
    assert all(s[2] == "Bearer w-token" for s in target.seen if s[0] == "PUT")
    assert all(s[2] is None for s in upstream.seen)  # the token of the mirror never goes to a feed
    assert all(r["state"] == "done" for r in found.values()), found
    assert found["osv-maven"]["new"] == 2  # the malware entry is left out
    assert scalar(database, "select count(*) from vuln.feed_doc where doc_key like 'MAL-%%'") == 0
    assert scalar(database, "select kev_added::text from vuln.vulnerability where code = %s", LOG4SHELL) == "2021-12-10"
    assert scalar(database, "select data_date::date::text from vuln.feed where code = 'epss'") == "2026-12-09"


def test_the_mirror_job_writes_a_folder_and_deletes_retired_files_one_run_later(tmp_path: Path) -> None:
    target = mirror.FolderTarget(tmp_path)
    mirror.publish(target, "kev", [("kev-a.json", b"{}")], "2026-12-01")
    mirror.publish(target, "kev", [("kev-b.json", b"{ }")], "2026-12-02")
    assert (tmp_path / "kev" / "kev-a.json").exists()  # an import may still read the previous manifest
    manifest = feeds.read_manifest((tmp_path / "kev" / feeds.MANIFEST).read_bytes())
    assert [f.path for f in manifest.files] == ["kev-b.json"] and manifest.retired == ("kev-a.json",)
    mirror.publish(target, "kev", [("kev-c.json", b"{  }")], "2026-12-03")
    assert not (tmp_path / "kev" / "kev-a.json").exists() and (tmp_path / "kev" / "kev-b.json").exists()


def test_osv_buckets_keep_their_bytes_when_their_documents_do_not_change(tmp_path: Path) -> None:
    docs = {f"GHSA-{i:04d}.json": {"id": f"GHSA-{i:04d}", "modified": "2026-01-01T00:00:00Z"} for i in range(40)}
    first = tmp_path / "a.zip"
    first.write_bytes(_all_zip(dict(reversed(list(docs.items())))))
    docs["GHSA-0001.json"] = {"id": "GHSA-0001", "modified": "2026-02-01T00:00:00Z"}
    second = tmp_path / "b.zip"
    second.write_bytes(_all_zip(docs))
    one = dict(mirror.osv_files(first))
    two = dict(mirror.osv_files(second))
    assert len(set(one) ^ set(two)) == 2  # only the bucket of GHSA-0001 has a new name
    assert sum(len(zipfile.ZipFile(io.BytesIO(d)).namelist()) for d in two.values()) == 40


# --- Feed files are never trusted -----------------------------------------------------------------------------------


def test_bad_documents_are_counted_and_reported_and_the_import_goes_on(database: str, tmp_path: Path) -> None:
    root = copy_data(tmp_path)
    good = json.loads((DATA / "osv-maven" / f"{GHSA_LOG4SHELL}.json").read_text())
    deep: object = "x"
    for _ in range(200):
        deep = [deep]
    archive = _all_zip({
        "GHSA-good.json": good | {"id": "GHSA-good-0001", "aliases": []},
        "no-id.json": {"modified": "2026-01-01T00:00:00Z"},
        "bad-time.json": {"id": "GHSA-bad-time", "modified": "yesterday"},
        "list.json": [1, 2],
        "deep.json": {"id": "GHSA-deep", "modified": "2026-01-01T00:00:00Z", "x": deep},
        "odd-types.json": {"id": "GHSA-odd", "modified": "2026-01-01T00:00:00Z", "aliases": "CVE-2026-9",
                           "affected": [{"package": "maven"}, {"package": {"ecosystem": "Maven", "name": "a:b"},
                                         "ranges": {"type": "ECOSYSTEM"}}, 7], "summary": 12,
                           "references": [{"url": "javascript:alert(1)"}], "unknown_field": {"x": 1}},
    })  # fmt: skip
    buffer = io.BytesIO(archive)
    with zipfile.ZipFile(buffer, "a") as z:
        z.writestr("broken.json", b"{not json")
        z.writestr("nul.json", b'{"id": "GHSA-nul", "modified": "2026-01-01T00:00:00Z", "summary": "a\\u0000b"}')
    write_doc(root, "osv-maven", "osv-00-0000000000000000.zip", buffer.getvalue())
    write_doc(root, "osv-maven", "not-osv.txt", b"hello")
    found = do_import(database, feeds.FolderMirror(root), "osv-maven")
    imported = rows(database, "select problems from vuln.feed_import order by id desc limit 1")[0][0]
    assert found["state"] == "done" and found["new"] == 4 and found["failed"] == 7, imported
    keys = {p["key"] for p in imported}  # type: ignore[union-attr]
    assert {"broken", "nul", "deep", "GHSA-bad-time", "not-osv.txt"} <= keys
    assert all(isinstance(p["problem"], str) and p["problem"] for p in imported)  # type: ignore[union-attr]
    # The odd document loads what it can: one package, no range, no link.
    assert rows(database, "select a.name, (select count(*) from vuln.affected_range r where r.affected_id = a.id)"
                          " from vuln.affected a where a.doc_key = 'GHSA-odd'") == [("b", 0)]  # fmt: skip
    assert rows(database, "select summary, links from vuln.vulnerability where code = 'GHSA-odd'") == [(None, [])]


def test_a_batch_the_database_refuses_is_loaded_document_by_document(database: str, tmp_path: Path) -> None:
    root = copy_data(tmp_path)
    good = json.loads((DATA / "osv-maven" / f"{GHSA_LOG4SHELL}.json").read_text())
    # An id the database cannot hold (the check of feed_doc.doc_key takes 200 characters, the reader 100): every
    # loader statement reads it as no id. A summary longer than 4,000 characters is cut, never refused.
    long = good | {"id": "GHSA-long", "aliases": [], "summary": "y" * 9000}
    write_doc(root, "osv-maven", "osv-01-0000000000000000.zip", _all_zip({"a.json": good, "b.json": long}))
    with psycopg.connect(database) as conn:  # a guard that refuses one document, as a broken value would
        conn.execute(b"""
            create function vuln.test_refuse() returns trigger language plpgsql as $$
            begin
                if new.code = 'GHSA-long' then raise exception 'refused' using errcode = '22023'; end if;
                return new;
            end $$;
            create trigger test_refuse before insert on vuln.vulnerability
            for each row execute function vuln.test_refuse();""")  # fmt: skip
    found = do_import(database, feeds.FolderMirror(root), "osv-maven")
    assert found["state"] == "done" and found["failed"] == 1 and found["new"] >= 2, found
    problems = rows(database, "select problems from vuln.feed_import order by id desc limit 1")[0][0]
    assert {"key": "GHSA-long", "problem": "refused"} in problems  # type: ignore[operator]
    assert scalar(database, "select count(*) from vuln.feed_doc where doc_key = 'GHSA-jfh8-c2jp-5v3q'") == 1


def test_a_file_that_is_not_the_one_of_the_manifest_fails_the_import_and_is_read_again_later(
    database: str, tmp_path: Path
) -> None:
    root = copy_data(tmp_path)
    (root / "kev" / "known_exploited_vulnerabilities.json").write_bytes(b'{"vulnerabilities": []}')
    found = do_import(database, feeds.FolderMirror(root), "kev")
    assert found["state"] == "failed"
    error = scalar(database, "select error from vuln.feed_import order by id desc limit 1")
    assert "not the one its manifest names" in str(error)
    assert scalar(database, "select last_success_at from vuln.feed where code = 'kev'") is None
    shutil.copy(DATA / "kev" / "known_exploited_vulnerabilities.json", root / "kev")
    assert do_import(database, feeds.FolderMirror(root), "kev")["new"] == 2
    # A missing manifest fails too, with a plain message.
    shutil.rmtree(root / "epss")
    assert do_import(database, feeds.FolderMirror(root), "epss")["state"] == "failed"
    assert "no file epss/manifest.json" in str(
        scalar(database, "select error from vuln.feed_import order by id desc limit 1")
    )


def test_the_readers_check_size_depth_and_text() -> None:
    with pytest.raises(ValueError, match="levels deep"):
        feeds.parse_json(b"[" * 100 + b"]" * 100)
    for raw in (b'{"a": NaN}', b'{"a": 1e999}', b"\xff\xfe", b'"\\ud800"', b'"a\\u0000"'):
        with pytest.raises(ValueError):
            feeds.parse_json(raw)
    assert feeds.parse_json(b'\xef\xbb\xbf{"a": [1, "b"]}') == {"a": [1, "b"]}
    # Manifests: names without folders, sha256, sizes.
    for files in ([{"path": "../x", "sha256": "0" * 64, "size": 1}], [{"path": "a/b", "sha256": "0" * 64, "size": 1}],
                  [{"path": "a", "sha256": "xyz", "size": 1}], [{"path": "a", "sha256": "0" * 64, "size": -1}],
                  [{"path": "a", "sha256": "0" * 64, "size": 1}] * 2):  # fmt: skip
        with pytest.raises(feeds.FeedError):
            feeds.read_manifest(json.dumps({"cairn_feed_mirror": 1, "files": files}).encode())
    with pytest.raises(feeds.FeedError, match="Cairn mirror"):
        feeds.read_manifest(b'{"files": []}')
    with pytest.raises(ValueError):
        feeds.FolderMirror(DATA).get("..", "etc", 10)
    # A zip bomb is cut at the limits; a document over the limit is a Bad.
    big = _all_zip({"big.json": {"id": "x", "pad": "a" * (feeds.MAX_DOC + 10)}})
    assert [type(d).__name__ for d in feeds.osv_documents("x.zip", big)] == ["Bad"]
    with pytest.raises(ValueError, match="more than"):
        feeds.gunzip(gzip.compress(b"0" * 5000), 1000)
    with pytest.raises(ValueError):
        feeds.gunzip(b"\x1f\x8bnot gzip", 1000)
    as_of, lines = feeds.epss_rows("e.csv", b"#model_version:v1,score_date:2026-12-09T00:00:00+0000\n"
                                            b"cve,epss,percentile\nCVE-2026-1234,0.5,0.5\nnot-a-cve,1,1\n"
                                            b"CVE-2026-1235,nan,0.1\nCVE-2026-1236,2,0.1\n")  # fmt: skip
    found = list(lines)
    assert str(as_of) == "2026-12-09"
    assert found[0] == feeds.EpssRow("CVE-2026-1234", 0.5, 0.5)
    assert [type(f).__name__ for f in found[1:]] == ["Bad", "Bad", "Bad"]
    _, header = feeds.epss_rows("e.csv", b"a,b,c\n")
    assert [type(f).__name__ for f in header] == ["Bad"]


# --- Jobs, API and who reads ------------------------------------------------------------------------------------------


def test_the_job_imports_every_feed_that_is_on_and_the_daily_check_notes_stale_feeds(
    database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    with psycopg.connect(database) as conn:
        conn.execute(b"insert into jobs.job (kind, payload, created_by) values ('vuln.feed_import', '{}', 'test')")
    monkeypatch.delenv("CAIRN_VULN_MIRROR", raising=False)
    assert asyncio.run(process(database)) == 1
    assert scalar(database, "select result from jobs.job where kind = 'vuln.feed_import'") == {
        "mirror": "not set (CAIRN_VULN_MIRROR)"
    }
    monkeypatch.setenv("CAIRN_VULN_MIRROR", str(DATA))
    with psycopg.connect(database) as conn:
        conn.execute(b"update vuln.feed set enabled = false where code = 'epss'")
        conn.execute(b"insert into jobs.job (kind, payload, created_by) values ('vuln.feed_import', '{}', 'test')")
        conn.execute(b"insert into jobs.job (kind, payload, created_by) values ('vuln.check_feeds', '{}', 'test')")
    assert asyncio.run(process(database)) == 2
    result = scalar(database, "select result from jobs.job where kind = 'vuln.feed_import' order by id desc limit 1")
    assert set(as_dict(as_dict(result)["feeds"])) == {"osv-maven", "osv-pypi", "osv-npm", "kev"}
    assert scalar(database, "select count(*) from vuln.feed_import where feed = 'epss'") == 0
    checked = as_dict(scalar(database, "select result from jobs.job where kind = 'vuln.check_feeds'"))
    assert checked == {"stale": 0, "feeds": []}  # osv-go and epss are off
    with psycopg.connect(database) as conn:
        conn.execute(b"update vuln.feed set last_success_at = now() - interval '3 days' where code = 'kev'")
    assert scalar(database, "select vuln.check_feeds(48)") == {"stale": 1, "feeds": ["kev"]}
    assert scalar(database, "select count(*) from jobs.job_schedule where kind in ('vuln.feed_import',"
                            " 'vuln.check_feeds') and enabled") == 2  # fmt: skip


def test_the_feeds_page_reads_for_every_role_and_only_an_administrator_turns_a_feed_off(
    database: str, key: TestKey
) -> None:
    import_all(database)
    reader = user(key, "rita", "rssi")
    owner = user(key, "alma", "product-owner")
    admin = user(key, "ada", "admin")

    async def scenario(api: Api) -> None:
        reply = await api("GET", "/feeds", token=reader)
        assert reply.status == 200, reply.body
        listed = {as_dict(f)["code"]: as_dict(f) for f in reply.body}  # type: ignore[union-attr]
        kev = listed["kev"]
        assert kev["enabled"] is True and kev["documents"] == 2 and kev["data_date"] is not None
        assert as_dict(kev["last_import"])["state"] == "done" and as_dict(kev["last_import"])["new"] == 2
        assert listed["epss"]["documents"] == 4 and listed["osv-go"]["last_import"] is None
        imports = await api("GET", "/feeds/imports?feed=osv-maven&limit=5", token=owner)
        assert imports.status == 200 and [as_dict(i)["feed"] for i in imports.body] == ["osv-maven"]  # type: ignore[union-attr]
        refused(await api("GET", "/feeds/imports?feed=Not%20a%20code", token=owner), 422)
        refused(await api("PATCH", "/feeds/kev", body={"enabled": False}, token=owner), 403, "administrator")
        refused(await api("PATCH", "/feeds/kev", body={"enabled": False, "x": 1}, token=admin), 422)
        refused(await api("PATCH", "/feeds/nope", body={"enabled": False}, token=admin), 404)
        off = await api("PATCH", "/feeds/kev", body={"enabled": False}, token=admin)
        assert off.status == 200 and as_dict(off.body)["enabled"] is False and as_dict(off.body)["updated_by"] == "ada"

    run(oidc(database), scenario, FakeIssuer([key]))
    assert scalar(database, "select enabled from vuln.feed where code = 'kev'") is False
    with psycopg.connect(database) as conn:  # the database refuses a caller who is not an administrator too
        conn.execute(b"select cmdb.begin_change('alma', 'x', gen_random_uuid(), null, 'api', null, %s)",
                     (["product-owner"],))  # fmt: skip
        with pytest.raises(psycopg.Error) as refusal:
            conn.execute(b"select vuln.set_feed('kev', true)")
        assert refusal.value.sqlstate == "CMD03"


def test_feed_tables_are_readable_by_a_scoped_caller_and_written_by_nobody_but_the_owner(database: str) -> None:
    found = rows(database, """
        select c.relname, has_table_privilege('cairn_scoped', c.oid, 'select'),
               has_table_privilege('cairn_scoped', c.oid, 'insert')
               or has_table_privilege('cairn_scoped', c.oid, 'update')
               or has_table_privilege('cairn_scoped', c.oid, 'delete'), c.relrowsecurity
        from pg_class c join pg_namespace n on n.oid = c.relnamespace
        where n.nspname = 'vuln' and c.relkind = 'r'
          and c.relname in ('feed', 'feed_import', 'feed_file', 'feed_doc', 'vulnerability', 'vuln_alias', 'epss',
                            'affected', 'affected_range')""")  # fmt: skip
    assert len(found) == 9 and all(r[1] is True and r[2] is False and r[3] is True for r in found), found
    assert rows(database, "select p.proname from pg_proc p join pg_namespace n on n.oid = p.pronamespace"
                          " where n.nspname = 'vuln' and p.prosecdef") == []  # fmt: skip
    assert hashlib.sha256(b"").hexdigest() == feeds.sha256(b"")

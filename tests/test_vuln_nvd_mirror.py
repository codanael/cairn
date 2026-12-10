"""The NVD part of the mirror job (phase 5 step 6, ADR 0044): no database needed.

- A full set of pages of the NVD API 2.0 is written to the mirror (pages of at most 2,000 CVEs, gzip), then each run
  asks only for the CVEs modified since the last run (from 15 minutes before it) and adds that window to the end of
  the manifest; an empty window writes no file. After 30 days, or with `--nvd-full`, a full set replaces them all.
- The job waits between calls as NVD asks (6 seconds, 0.6 with an API key), tries a call that fails again, and sends
  the API key (read by its secret name) only to the host of the API.
- A run that fails deletes the pages it wrote; the manifest stays the one of the last run.
- The files are read by the import as the API gave them.
"""

import gzip
import http.server
import json
import urllib.parse
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from cairn.vuln import feeds, mirror
from test_vuln_feeds import Recorder, serve

START = datetime(2026, 12, 10, 6, 0, tzinfo=UTC)


def record(n: int, modified: str = "2026-12-01T00:00:00.000") -> dict[str, object]:
    return {"cve": {"id": f"CVE-2099-{n:04d}", "lastModified": modified, "vulnStatus": "Analyzed",
                    "descriptions": [{"lang": "en", "value": f"test {n}"}]}}  # fmt: skip


class Nvd(http.server.BaseHTTPRequestHandler):
    """A small NVD API: the pages of `records` (or of `window` when a window is asked), `fail` answers 503 first."""

    records: list[dict[str, object]] = []
    window: list[dict[str, object]] = []
    fail = 0
    seen: list[tuple[dict[str, str], str | None]] = []

    def do_GET(self) -> None:  # noqa: N802 (the name http.server calls)
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
        type(self).seen.append((query, self.headers.get("apiKey")))
        if type(self).fail > 0:
            type(self).fail -= 1
            self.send_response(503)
            self.end_headers()
            return
        found = self.window if "lastModStartDate" in query else self.records
        start, size = int(query["startIndex"]), int(query["resultsPerPage"])
        body = json.dumps({"resultsPerPage": size, "startIndex": start, "totalResults": len(found),
                           "vulnerabilities": found[start:start + size]}).encode()  # fmt: skip
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def nvd(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[type[Nvd], str]]:
    handler = type("Api", (Nvd,), {"records": [record(n) for n in range(5)], "window": [], "fail": 0, "seen": []})
    monkeypatch.setattr(mirror, "NVD_PAGE", 2)
    url, stop = serve(handler)  # type: ignore[arg-type]
    try:
        yield handler, f"{url}/rest/json/cves/2.0"
    finally:
        stop()


def manifest(root: Path) -> feeds.Manifest:
    return feeds.read_manifest((root / "nvd" / feeds.MANIFEST).read_bytes())


def cves(root: Path, ref: feeds.FileRef) -> list[str]:
    data = (root / "nvd" / ref.path).read_bytes()
    found = [d for d in feeds.nvd_documents(ref.path, data) if not isinstance(d, feeds.Bad)]
    return [str(d[0]["id"]) for d in found]


def test_a_full_set_then_windows_with_the_pauses_and_the_key_of_nvd(
    nvd: tuple[type[Nvd], str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    api, url = nvd
    target = mirror.FolderTarget(tmp_path)
    up = mirror.Upstream.from_env({"CAIRN_VULN_NVD_URL": url, "CAIRN_VULN_NVD_SECRET": "nvd-api",
                                   "CAIRN_SECRET_NVD_API": "k3y-123"})  # fmt: skip
    assert "k3y" not in repr(up)
    sleeps: list[float] = []
    recorder = Recorder(monkeypatch)
    assert mirror.mirror_nvd(target, up, now=START, sleep=sleeps.append) == 3
    first = manifest(tmp_path)
    assert [f.path.split("-")[1] for f in first.files] == ["full", "full", "full"]
    assert [cves(tmp_path, f) for f in first.files] == [
        ["CVE-2099-0000", "CVE-2099-0001"],
        ["CVE-2099-0002", "CVE-2099-0003"],
        ["CVE-2099-0004"],
    ]
    assert first.data_date == "2026-12-10T06:00:00Z"
    assert gzip.decompress((tmp_path / "nvd" / first.files[0].path).read_bytes()).startswith(b'{"resultsPerPage"')
    assert [q.get("startIndex") for q, _ in api.seen] == ["0", "2", "4"]
    assert {k for _, k in api.seen} == {"k3y-123"} and sleeps == [0.6, 0.6]
    assert set(recorder.hosts) == {"127.0.0.1"}

    # Two hours later: only the window since the last run (15 minutes before it); one changed CVE.
    api.window = [record(1, "2026-12-10T07:00:00.000")]
    api.seen.clear()
    assert mirror.mirror_nvd(target, up, now=START + timedelta(hours=2), sleep=sleeps.append) == 1
    second = manifest(tmp_path)
    assert second.files[:3] == first.files and second.files[3].path.startswith("nvd-mod-20261210T080000Z-00001-")
    assert cves(tmp_path, second.files[3]) == ["CVE-2099-0001"]
    query = api.seen[0][0]
    assert query["lastModStartDate"] == "2026-12-10T05:45:00.000+00:00"
    assert query["lastModEndDate"] == "2026-12-10T08:00:00.000+00:00"
    assert second.data_date == "2026-12-10T08:00:00Z"

    # An empty window writes no file, only the manifest with its new date.
    api.window = []
    assert mirror.mirror_nvd(target, up, now=START + timedelta(hours=4), sleep=sleeps.append) == 0
    third = manifest(tmp_path)
    assert third.files == second.files and third.data_date == "2026-12-10T10:00:00Z"

    # After 30 days, a full set again replaces the windows (deleted one run later).
    api.records = [record(n, "2026-12-20T00:00:00.000") for n in range(3)]
    assert mirror.mirror_nvd(target, up, now=START + timedelta(days=31), sleep=sleeps.append) == 2
    fourth = manifest(tmp_path)
    assert [f.path.split("-")[1] for f in fourth.files] == ["full", "full"]
    assert set(fourth.retired) == {f.path for f in third.files}


def test_without_a_key_the_job_waits_6_seconds_and_tries_a_failed_call_again(
    nvd: tuple[type[Nvd], str], tmp_path: Path
) -> None:
    api, url = nvd
    api.fail = 2
    sleeps: list[float] = []
    up = mirror.Upstream.from_env({"CAIRN_VULN_NVD_URL": url})
    assert mirror.mirror_nvd(mirror.FolderTarget(tmp_path), up, now=START, sleep=sleeps.append) == 3
    assert {k for _, k in api.seen} == {None}
    # Two failures (30 then 60 seconds more), then a pause of 6 seconds before each other call.
    assert sleeps == [30.0, 6.0, 60.0, 6.0, 6.0, 6.0]
    assert len(api.seen) == 5


def test_a_run_that_fails_deletes_its_pages_and_keeps_the_last_manifest(
    nvd: tuple[type[Nvd], str], tmp_path: Path
) -> None:
    api, url = nvd
    up = mirror.Upstream.from_env({"CAIRN_VULN_NVD_URL": url})
    target = mirror.FolderTarget(tmp_path)
    mirror.mirror_nvd(target, up, now=START, sleep=lambda _: None)
    before = manifest(tmp_path)
    files = sorted(p.name for p in (tmp_path / "nvd").iterdir())

    # The second page of a forced full set fails every time: the first page written is deleted again.
    calls = {"n": 0}
    real = feeds.Http.get

    def flaky(self: feeds.Http, target_url: str, limit: int, sink: object = None,
              headers: object = None) -> bytes | None:  # fmt: skip
        calls["n"] += 1
        if "startIndex=2" in target_url:
            raise feeds.FeedError("nvd answered 503")
        return real(self, target_url, limit, None, headers)  # type: ignore[arg-type]

    api.records = [record(n, "2026-12-11T00:00:00.000") for n in range(5)]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(feeds.Http, "get", flaky)
        with pytest.raises(feeds.FeedError, match="503"):
            mirror.mirror_nvd(target, up, full=True, now=START + timedelta(hours=2), sleep=lambda _: None)
    assert manifest(tmp_path) == before
    assert sorted(p.name for p in (tmp_path / "nvd").iterdir()) == files
    assert calls["n"] == 1 + mirror.NVD_TRIES


def test_answers_that_are_not_pages_and_bad_settings_are_refused(nvd: tuple[type[Nvd], str], tmp_path: Path) -> None:
    with pytest.raises(feeds.FeedError, match="not a page of CVEs"):
        mirror._nvd_counts(b'{"totalResults": "many"}')
    with pytest.raises(feeds.FeedError, match="out of bounds"):
        mirror._nvd_counts(b'{"totalResults": -1, "vulnerabilities": []}')
    with pytest.raises(ValueError, match="NVD API key"):
        mirror.Upstream.from_env({"CAIRN_VULN_NVD_SECRET": "nvd-api", "CAIRN_SECRET_NVD_API": "a key"})
    with pytest.raises(KeyError, match="nvd-api"):
        mirror.Upstream.from_env({"CAIRN_VULN_NVD_SECRET": "nvd-api", "CAIRN_SECRETS_DIR": str(tmp_path)})
    with pytest.raises(ValueError, match="no query"):
        mirror.Upstream.from_env({"CAIRN_VULN_NVD_URL": "https://nvd.example/api?x=1"})
    # The key goes only to the host of the API: the client of the other feeds does not even call it.
    up = mirror.Upstream.from_env({"CAIRN_VULN_NVD_URL": "https://nvd.example/api", "CAIRN_VULN_NVD_SECRET": "k",
                                   "CAIRN_SECRET_K": "secret-key"})  # fmt: skip
    assert "nvd.example" not in up.client().hosts and up.nvd_client().hosts == frozenset({"nvd.example"})
    assert "nvd" in mirror.DEFAULT_FEEDS

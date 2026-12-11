"""The mirror job (ADR 0006, ADR 0039): `python -m cairn.vuln.mirror`. Standard library only.

It is the only part of Cairn with outbound access: it runs as its own CronJob, from the same image, with the proxy of
the environment. It downloads the public feeds and writes them to the mirror in the layout Cairn reads
(`cairn.vuln.feeds`): one folder per feed, files of bounded size, a `manifest.json` written last. Cairn's pods read only
the mirror.

    python -m cairn.vuln.mirror [--feeds osv-maven,osv-pypi,osv-npm,kev,epss,nvd,redhat-vex] [--with-malware]
                                [--nvd-full] [--redhat-full]
    python -m cairn.vuln.mirror index FOLDER [--data-date 2026-12-10T06:00:00Z]

Settings (environment):

- `CAIRN_VULN_MIRROR`: where to write: an https address of an HTTP repository (a generic Artifactory repository:
  plain PUT, GET and DELETE) or an absolute folder. `CAIRN_VULN_MIRROR_SECRET`: the name of the secret that holds the
  token of the repository (as for sources: `CAIRN_SECRET_<NAME>` or a file in `CAIRN_SECRETS_DIR`). The token goes
  only to the host of the mirror. `CAIRN_VULN_MIRROR_CA_FILE`: the CA file of the mirror (optional).
- `CAIRN_VULN_OSV_URL` (default https://osv-vulnerabilities.storage.googleapis.com), `CAIRN_VULN_KEV_URL`,
  `CAIRN_VULN_EPSS_URL`, `CAIRN_VULN_NVD_URL` (default https://services.nvd.nist.gov/rest/json/cves/2.0),
  `CAIRN_VULN_REDHAT_URL` (default https://security.access.redhat.com/data/csaf/v2/vex): where the public feeds are
  (an internal cache may stand in for them).
- `CAIRN_VULN_NVD_SECRET`: the name of the secret that holds the NVD API key (optional, as for the mirror). The key
  goes only to the host of the NVD API, in the header `apiKey`; with it the job may call NVD ten times as often.

The job calls only the hosts of these addresses. A feed whose download fails is reported and the other feeds go on; the
exit code is 1 when one failed.

- OSV: the `all.zip` of each ecosystem is cut into at most 256 zips by the sha256 of the document name, written in a
  fixed order with fixed times, so that a zip whose documents did not change keeps its bytes and its name
  (`osv-<bucket>-<sha256 prefix>.zip`): the import only reads the zips that changed. Malware entries (`MAL-`) are left
  out unless `--with-malware`.
- KEV: the JSON file of CISA, as it is (`kev-<sha256 prefix>.json`).
- EPSS: the daily CSV file of FIRST, gzip, as it is (`epss-<day>-<sha256 prefix>.csv.gz`).
- NVD: the pages of the NVD API 2.0 (2,000 CVEs each), gzip, as they are: first a full set
  (`nvd-full-<time>-<page>-<sha256 prefix>.json.gz`), then at each run the CVEs modified since the last run, from 15
  minutes before it (`nvd-mod-...`), added to the end of the manifest. A full set again replaces them all after 30 days,
  after 1,000 windows, when the last run is more than 120 days old (the longest window of the API), or with
  `--nvd-full`. The job waits between two calls as NVD asks (6 seconds, 0.6 with an API key) and tries a call that
  fails again up to 5 times, waiting longer each time. A run that fails deletes the pages it wrote: the manifest stays
  the one of the last run.
- Red Hat CSAF VEX (folder `redhat-vex`), as Red Hat publishes it at `CAIRN_VULN_REDHAT_URL`: `archive_latest.txt`
  names the latest archive of every document (`csaf_vex_<day>.tar.zst`); `changes.csv` and `deletions.csv` list the
  documents (`<year>/cve-<id>.json`) changed or deleted, with their time. First a full set: the archive is read as a
  stream, one document at a time, and cut into at most 256 zips by the sha256 of the document name
  (`rh-full-<time>-<bucket>-<sha256 prefix>.zip`), then the documents changed or deleted since the day before the
  archive are added. Then at each run, the documents changed or deleted since the last run (from 15 minutes before
  it), fetched one by one into zips (`rh-mod-<time>-<n>-<sha256 prefix>.zip`) added to the end of the manifest; a
  deleted document is written as `{"cairn_deleted": {"id": "CVE-...", "time": "..."}}`, which the import reads as
  withdrawn. A document larger than `feeds.MAX_REDHAT_DOC` is left out (logged), in the archive as in the changes. A
  full set again replaces them all after 30 days, after 1,000 runs, when more than 20,000 documents changed since the
  last run, or with `--redhat-full`. A run that fails deletes the files it wrote.

Files that left the manifest are deleted one run later (the manifest lists them as `retired`), so an import that read
the previous manifest still finds its files. `index` writes the manifest of a folder filled by hand.
"""

import argparse
import csv
import io
import json
import logging
import os
import re
import sys
import tarfile
import tempfile
import time
import urllib.parse
import zipfile
import zlib
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Protocol

from cairn.vuln import feeds

log = logging.getLogger("cairn.vuln.mirror")

OSV_URL = "https://osv-vulnerabilities.storage.googleapis.com"
KEV_URL = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
EPSS_URL = "https://epss.empiricalsecurity.com/epss_scores-current.csv.gz"
OSV_ECOSYSTEMS = {"osv-maven": "Maven", "osv-pypi": "PyPI", "osv-npm": "npm", "osv-go": "Go"}
DEFAULT_FEEDS = ("osv-maven", "osv-pypi", "osv-npm", "kev", "epss", "nvd", "redhat-vex")
NVD_URL = "https://services.nvd.nist.gov/rest/json/cves/2.0"
NVD_PAGE = 2000  # CVEs per page: the most the API gives
NVD_WINDOW = timedelta(days=120)  # the longest "last modified" window the API takes
NVD_MARGIN = timedelta(minutes=15)  # a window starts this long before the start of the last run
NVD_FULL_AFTER = timedelta(days=30)  # a full set again after this long: it catches what a window could miss
NVD_MAX_WINDOWS = 1000  # windows in the manifest before a full set again
NVD_PAUSE = 6.0  # seconds between two calls without an API key (NVD: at most 5 calls in 30 seconds)
NVD_PAUSE_WITH_KEY = 0.6  # with an API key (50 calls in 30 seconds)
NVD_TRIES = 5  # calls of one page before the run fails
NVD_RETRY_WAIT = 30.0  # seconds before the second call of a page; then twice as long each time
NVD_MAX_TOTAL = 2_000_000  # CVEs one answer may announce
NVD_MAX_PAGES = 9_999
_NVD_FILE_TIME = "%Y%m%dT%H%M%SZ"
REDHAT_URL = "https://security.access.redhat.com/data/csaf/v2/vex"
REDHAT_FOLDER = "redhat-vex"
REDHAT_MARGIN = timedelta(minutes=15)  # a run reads the changes from this long before the start of the last run
REDHAT_FULL_AFTER = timedelta(days=30)  # a full set again after this long
REDHAT_MAX_WINDOWS = 1000  # runs of changes in the manifest before a full set again
REDHAT_MAX_CHANGES = 20_000  # documents fetched one by one in a run; more changed: a full set
REDHAT_MAX_ARCHIVE = 8 * 1024**3  # bytes of the archive of every document (tar.zst)
REDHAT_MAX_UNPACKED = 64 * 1024**3  # bytes of all its documents
REDHAT_MAX_LIST = 256 * 1024**2  # bytes of changes.csv or deletions.csv
REDHAT_ZIP_DOCS = 96 * 1024**2  # bytes of documents (unpacked) in one zip of changes
_REDHAT_ARCHIVE = re.compile(r"^csaf_vex_([0-9]{4}-[0-9]{2}-[0-9]{2})\.tar\.zst$")
_REDHAT_DOC = re.compile(r"^([0-9]{4})/(cve-[0-9]{4}-[0-9]{4,19})\.json$")
_REDHAT_MEMBER = re.compile(r"(?:^|/)[0-9]{4}/(cve-[0-9]{4}-[0-9]{4,19})\.json$")
MAX_ALL_ZIP = 4 * 1024**3  # bytes of one all.zip of OSV
MAX_ALL_UNPACKED = 16 * 1024**3  # bytes of all the documents of one all.zip (a zip bomb stops here)
BUCKETS = 256
_ZIP_TIME = (1980, 1, 1, 0, 0, 0)


class Target(Protocol):
    """Where the mirror is written."""

    def read(self, folder: str, path: str) -> bytes | None: ...

    def write(self, folder: str, path: str, data: bytes) -> None: ...

    def delete(self, folder: str, path: str) -> None: ...


class FolderTarget:
    """A mirror in a folder. A file is written to a temporary name, then renamed: a reader never sees half of it."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()

    def _file(self, folder: str, path: str) -> Path:
        return self.root / feeds.check_folder(folder) / feeds.check_path(path)

    def read(self, folder: str, path: str) -> bytes | None:
        try:
            with self._file(folder, path).open("rb") as handle:
                return handle.read(feeds.MAX_MANIFEST + 1)
        except FileNotFoundError:
            return None

    def write(self, folder: str, path: str, data: bytes) -> None:
        target = self._file(folder, path)
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(f".{target.name}.part")
        part.unlink(missing_ok=True)  # a link left there is removed, not followed
        with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644), "wb") as handle:
            handle.write(data)
        part.replace(target)

    def delete(self, folder: str, path: str) -> None:
        self._file(folder, path).unlink(missing_ok=True)


class HttpTarget:
    """A mirror in an HTTP repository: GET, PUT (with the header `X-Checksum-Sha256`, which Artifactory checks) and
    DELETE at `base_url/folder/path`, with the token, to its host only."""

    def __init__(self, base_url: str, token: str | None, ca_file: str | None = None) -> None:
        parts = urllib.parse.urlsplit(base_url)
        if parts.username or parts.password or parts.query or parts.fragment or not parts.hostname:
            raise ValueError("the address of the mirror has no user, query or fragment")
        self.base = base_url.rstrip("/")
        self.http = feeds.Http([parts.hostname], token=token, token_host=parts.hostname, ca_file=ca_file, timeout=600)

    def _url(self, folder: str, path: str) -> str:
        return f"{self.base}/{feeds.check_folder(folder)}/{feeds.check_path(path)}"

    def read(self, folder: str, path: str) -> bytes | None:
        return self.http.get(self._url(folder, path), feeds.MAX_MANIFEST)

    def write(self, folder: str, path: str, data: bytes) -> None:
        head = {"Content-Type": "application/octet-stream", "X-Checksum-Sha256": sha256(data).hexdigest()}
        self.http.send("PUT", self._url(folder, path), data, head)

    def delete(self, folder: str, path: str) -> None:
        self.http.send("DELETE", self._url(folder, path))


def open_target(location: str, environ: Mapping[str, str]) -> FolderTarget | HttpTarget:
    """The target of `CAIRN_VULN_MIRROR`: an https address (http on this machine, for tests), else a folder."""
    if location.startswith(("https://", "http://")):
        if location.startswith("http://") and not feeds.loopback(urllib.parse.urlsplit(location).hostname):
            raise ValueError("the address of the mirror is an https address (http only on this machine, for tests)")
        secret = environ.get("CAIRN_VULN_MIRROR_SECRET") or None
        token = feeds.read_secret(secret, environ) if secret else None
        return HttpTarget(location, token, environ.get("CAIRN_VULN_MIRROR_CA_FILE") or None)
    if not os.path.isabs(location):
        raise ValueError("CAIRN_VULN_MIRROR is an https address or an absolute folder")
    return FolderTarget(location)


@dataclass(frozen=True)
class Upstream:
    """The addresses of the public feeds, and the client that may call only their hosts (OSV, KEV and EPSS; NVD has a
    client of its own, `nvd_client`, the only one that gets the NVD API key)."""

    osv: str
    kev: str
    epss: str
    nvd: str = NVD_URL
    nvd_key: str | None = field(default=None, repr=False)
    redhat: str = REDHAT_URL

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> Upstream:
        secret = environ.get("CAIRN_VULN_NVD_SECRET") or None
        key = feeds.read_secret(secret, environ) if secret else None
        if key is not None and (not key or any(not 0x21 <= ord(c) <= 0x7E for c in key)):
            raise ValueError("the NVD API key holds a space, a line end or a sign a header cannot hold")
        found = cls(environ.get("CAIRN_VULN_OSV_URL") or OSV_URL, environ.get("CAIRN_VULN_KEV_URL") or KEV_URL,
                    environ.get("CAIRN_VULN_EPSS_URL") or EPSS_URL, environ.get("CAIRN_VULN_NVD_URL") or NVD_URL,
                    key, environ.get("CAIRN_VULN_REDHAT_URL") or REDHAT_URL)  # fmt: skip
        for url in (found.osv, found.kev, found.epss, found.nvd, found.redhat):
            parts = urllib.parse.urlsplit(url)
            if not parts.hostname or parts.username or parts.password:
                raise ValueError("an address of a public feed has no host, or holds a user")
        if urllib.parse.urlsplit(found.nvd).query or urllib.parse.urlsplit(found.nvd).fragment:
            raise ValueError("the address of the NVD API has no query or fragment")
        if urllib.parse.urlsplit(found.redhat).query or urllib.parse.urlsplit(found.redhat).fragment:
            raise ValueError("the address of the Red Hat security data has no query or fragment")
        return found

    def nvd_client(self) -> feeds.Http:
        return feeds.Http([urllib.parse.urlsplit(self.nvd).hostname or ""], proxy=True, timeout=600)

    def redhat_client(self) -> feeds.Http:
        return feeds.Http([urllib.parse.urlsplit(self.redhat).hostname or ""], proxy=True, timeout=3600)

    def client(self) -> feeds.Http:
        hosts = {urllib.parse.urlsplit(u).hostname or "" for u in (self.osv, self.kev, self.epss)}
        return feeds.Http(sorted(hosts), proxy=True, timeout=1800)


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _old_manifest(target: Target, folder: str) -> feeds.Manifest | None:
    """The manifest the mirror holds for `folder`; None when there is none, or it cannot be read (it is written
    again)."""
    raw = target.read(folder, feeds.MANIFEST)
    if raw is None:
        return None
    try:
        return feeds.read_manifest(raw)
    except feeds.FeedError:
        return None


def _finish(target: Target, folder: str, refs: Sequence[feeds.FileRef], data_date: str | None,
            old: feeds.Manifest | None) -> None:  # fmt: skip
    """Write the manifest of `refs`, then delete the files retired by the previous run (those it left out are retired
    by this one)."""
    names = {r.path for r in refs}
    retired = tuple(sorted({f.path for f in old.files} - names)) if old else ()
    manifest = feeds.Manifest(data_date, tuple(refs), retired)
    target.write(folder, feeds.MANIFEST, feeds.json_bytes(manifest.as_json(folder)))
    for path in old.retired if old else ():
        if path not in names:
            target.delete(folder, path)


def publish(target: Target, folder: str, files: Sequence[tuple[str, bytes]], data_date: str | None) -> int:
    """Write the files that the mirror does not hold yet, then the manifest, then delete the files retired by the
    previous run. Returns the number of files written."""
    old = _old_manifest(target, folder)
    held = {(f.path, f.sha256) for f in old.files} if old else set()
    refs: list[feeds.FileRef] = []
    written = 0
    for name, data in files:
        if len(data) > feeds.MAX_FILE:
            raise feeds.FeedError(f"the file {folder}/{name} is larger than {feeds.MAX_FILE} bytes")
        ref = feeds.FileRef(feeds.check_path(name), sha256(data).hexdigest(), len(data))
        if (ref.path, ref.sha256) not in held:
            target.write(folder, ref.path, data)
            written += 1
        refs.append(ref)
    _finish(target, folder, refs, data_date, old)
    return written


def osv_files(all_zip: Path, with_malware: bool = False) -> list[tuple[str, bytes]]:
    """The `all.zip` of an OSV ecosystem cut into at most BUCKETS zips by the sha256 of the document name. Each zip
    holds its documents in name order with fixed times, so the same documents give the same bytes."""
    try:
        source = zipfile.ZipFile(all_zip)
        members = [i for i in source.infolist() if not i.is_dir() and i.filename.endswith(".json")]
    except (zipfile.BadZipFile, OSError) as exc:
        raise feeds.FeedError(f"the OSV archive cannot be read ({type(exc).__name__})") from None
    if len(members) > feeds.MAX_MEMBERS * BUCKETS:
        raise feeds.FeedError("the OSV archive has too many documents")
    buckets: dict[str, list[zipfile.ZipInfo]] = {}
    for info in sorted(members, key=lambda i: i.filename):
        name = info.filename.rsplit("/", 1)[-1]
        if not with_malware and name.startswith("MAL-"):
            continue
        if info.file_size > feeds.MAX_DOC:
            log.warning("OSV document left out: too large", extra={"document": name[:100]})
            continue
        buckets.setdefault(sha256(name.encode()).hexdigest()[:2], []).append(info)
    files: list[tuple[str, bytes]] = []
    unpacked = 0
    with source, tempfile.TemporaryDirectory() as work:
        for bucket, infos in sorted(buckets.items()):
            path = Path(work) / f"{bucket}.zip"
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as out:
                for info in infos:
                    try:
                        with source.open(info) as member:
                            data = member.read(feeds.MAX_DOC + 1)
                    except (zipfile.BadZipFile, ValueError, OSError, EOFError, zlib.error, NotImplementedError,
                            RuntimeError):  # fmt: skip
                        log.warning("OSV document left out: cannot be read", extra={"document": info.filename[:100]})
                        continue
                    if len(data) > feeds.MAX_DOC:
                        continue
                    unpacked += len(data)
                    if unpacked > MAX_ALL_UNPACKED:
                        raise feeds.FeedError(f"the OSV archive unpacks to more than {MAX_ALL_UNPACKED} bytes")
                    entry = zipfile.ZipInfo(info.filename.rsplit("/", 1)[-1], _ZIP_TIME)
                    entry.compress_type = zipfile.ZIP_DEFLATED
                    entry.external_attr = 0o644 << 16
                    out.writestr(entry, data)
            data = path.read_bytes()
            files.append((f"osv-{bucket}-{sha256(data).hexdigest()[:16]}.zip", data))
    return files


def mirror_osv(http: feeds.Http, target: Target, code: str, base: str, with_malware: bool) -> int:
    url = f"{base.rstrip('/')}/{urllib.parse.quote(OSV_ECOSYSTEMS[code])}/all.zip"
    with tempfile.NamedTemporaryFile(suffix=".zip") as download:
        if http.get(url, MAX_ALL_ZIP, download) is None:
            raise feeds.FeedError(f"{code}: the archive of OSV is not there (404)")
        download.flush()
        files = osv_files(Path(download.name), with_malware)
    return publish(target, code, files, _now())


def mirror_kev(http: feeds.Http, target: Target, url: str) -> int:
    data = http.get(url, feeds.MAX_FILE)
    if data is None:
        raise feeds.FeedError("kev: the file of CISA is not there (404)")
    doc = feeds.kev_document("kev", data)
    if isinstance(doc, feeds.Bad):
        raise feeds.FeedError(f"kev: {doc.problem}")
    released = doc.get("dateReleased")
    data_date = released[:10] if isinstance(released, str) and len(released) >= 10 else _now()
    return publish(target, "kev", [(f"kev-{sha256(data).hexdigest()[:16]}.json", data)], data_date)


def mirror_epss(http: feeds.Http, target: Target, url: str) -> int:
    data = http.get(url, feeds.MAX_FILE)
    if data is None:
        raise feeds.FeedError("epss: the file of FIRST is not there (404)")
    if data[:2] != b"\x1f\x8b":
        data = feeds.gzip_bytes(data)
    as_of, rows = feeds.epss_rows("epss.csv.gz", data)
    first = next(rows, None)
    if first is None or (isinstance(first, feeds.Bad) and first.key == "epss.csv.gz"):
        raise feeds.FeedError("epss: the file of FIRST cannot be read")
    day = as_of.isoformat() if as_of else _now()[:10]
    return publish(target, "epss", [(f"epss-{day}-{sha256(data).hexdigest()[:16]}.csv.gz", data)], day)


class _NvdCalls:
    """The calls of one run to the NVD API: a pause before each call but the first, as NVD asks, and a call that fails
    (the API answers 403, 429 or 503 when it is busy) tried again, waiting longer each time."""

    def __init__(self, http: feeds.Http, upstream: Upstream, sleep: Callable[[float], None]) -> None:
        self.http = http
        self.url = upstream.nvd
        self.headers = {"Accept": "application/json"} | ({"apiKey": upstream.nvd_key} if upstream.nvd_key else {})
        self.pause = NVD_PAUSE_WITH_KEY if upstream.nvd_key else NVD_PAUSE
        self.sleep = sleep
        self.calls = 0

    def page(self, params: Mapping[str, str], start: int) -> tuple[bytes, int, int]:
        """One page: its bytes, how many CVEs it holds and how many the query has in all."""
        url = f"{self.url}?{urllib.parse.urlencode({**params, 'resultsPerPage': NVD_PAGE, 'startIndex': start})}"
        wait = NVD_RETRY_WAIT
        for attempt in range(1, NVD_TRIES + 1):
            if self.calls:
                self.sleep(self.pause)
            self.calls += 1
            try:
                data = self.http.get(url, feeds.MAX_FILE, headers=self.headers)
                if data is None:
                    raise feeds.FeedError("nvd: the API is not there (404)")
                return (data, *_nvd_counts(data))
            except feeds.FeedError as exc:
                if attempt == NVD_TRIES or "404" in str(exc):
                    raise
                log.warning("NVD call failed; tried again", extra={"attempt": attempt, "error": str(exc)})
                self.sleep(wait)
                wait *= 2
        raise feeds.FeedError("nvd: no answer")  # not reached


def _nvd_counts(data: bytes) -> tuple[int, int]:
    """How many CVEs a page of the API holds, and how many its query has in all; a FeedError when it is not a page."""
    try:
        page = feeds.parse_json(data)
    except ValueError as exc:
        raise feeds.FeedError(f"nvd: an answer of the API cannot be read: {exc}") from None
    found = page.get("vulnerabilities") if isinstance(page, dict) else None
    total = page.get("totalResults") if isinstance(page, dict) else None
    if not isinstance(found, list) or not isinstance(total, int) or isinstance(total, bool):
        raise feeds.FeedError("nvd: an answer of the API is not a page of CVEs")
    if not 0 <= total <= NVD_MAX_TOTAL or len(found) > NVD_PAGE:
        raise feeds.FeedError("nvd: an answer of the API gives counts out of bounds")
    return len(found), total


def _nvd_pages(calls: _NvdCalls, params: Mapping[str, str]) -> Iterator[tuple[bytes, int]]:
    """The pages of a query, in order, with the number of CVEs of each."""
    start = 0
    for _ in range(NVD_MAX_PAGES):
        data, count, total = calls.page(params, start)
        yield data, count
        start += count
        if count == 0 or start >= total:
            return
    raise feeds.FeedError(f"nvd: the query has more than {NVD_MAX_PAGES} pages")


def _parse_time(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        found = datetime.fromisoformat(text)
    except ValueError:
        return None
    return found if found.tzinfo else found.replace(tzinfo=UTC)


def _nvd_full_time(manifest: feeds.Manifest | None) -> datetime | None:
    """The time of the full set a manifest starts with (from the name of its first file)."""
    first = manifest.files[0].path if manifest and manifest.files else ""
    if not first.startswith("nvd-full-"):
        return None
    try:
        return datetime.strptime(first.split("-")[2], _NVD_FILE_TIME).replace(tzinfo=UTC)
    except ValueError, IndexError:
        return None


def _nvd_time(when: datetime) -> str:
    """A time as the NVD API takes it: `2026-12-10T06:00:00.000+00:00`."""
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000+00:00")


def mirror_nvd(target: Target, upstream: Upstream, full: bool = False, now: datetime | None = None,
               sleep: Callable[[float], None] = time.sleep) -> int:  # fmt: skip
    """Mirror NVD: a full set of pages, or the window of CVEs modified since the last run (module text). Returns the
    number of files written."""
    started = (now or datetime.now(UTC)).astimezone(UTC).replace(microsecond=0)
    old = _old_manifest(target, "nvd")
    last = _parse_time(old.data_date) if old else None
    full_at = _nvd_full_time(old)
    windows = sum(1 for f in old.files if f.path.startswith("nvd-mod-")) if old else 0
    kind: str = "full"
    params: dict[str, str] = {}
    keep: tuple[feeds.FileRef, ...] = ()
    if (old is not None and last is not None and full_at is not None and not full
            and started - full_at <= NVD_FULL_AFTER and windows < NVD_MAX_WINDOWS
            and started - (last - NVD_MARGIN) <= NVD_WINDOW and last <= started):  # fmt: skip
        kind, keep = "mod", old.files
        params = {"lastModStartDate": _nvd_time(last - NVD_MARGIN), "lastModEndDate": _nvd_time(started)}
    stamp = started.strftime(_NVD_FILE_TIME)
    held = {(f.path, f.sha256) for f in old.files} if old else set()
    refs: list[feeds.FileRef] = []
    written: list[str] = []
    calls = _NvdCalls(upstream.nvd_client(), upstream, sleep)
    try:
        for number, (page, count) in enumerate(_nvd_pages(calls, params), start=1):
            if count == 0:
                continue  # an empty window writes no file
            data = feeds.gzip_bytes(page)
            name = f"nvd-{kind}-{stamp}-{number:05d}-{sha256(data).hexdigest()[:16]}.json.gz"
            ref = feeds.FileRef(name, sha256(data).hexdigest(), len(data))
            if (ref.path, ref.sha256) not in held:
                target.write("nvd", name, data)
                written.append(name)
            refs.append(ref)
        if kind == "full" and not refs:
            raise feeds.FeedError("nvd: the API gave no CVE for a full set")
    except BaseException:
        for name in written:  # the manifest stays the one of the last run: its files only
            try:
                target.delete("nvd", name)
            except feeds.FeedError, OSError:
                log.warning("NVD page of a failed run not deleted", extra={"file": name})
        raise
    _finish(target, "nvd", [*keep, *refs], started.strftime("%Y-%m-%dT%H:%M:%SZ"), old)
    log.info("NVD mirrored", extra={"set": kind, "pages": len(refs), "calls": calls.calls})
    return len(written)


@dataclass(frozen=True)
class _RedHatChange:
    """A document of Red Hat changed (`deleted` false) or deleted at `when`; `path` is `<year>/cve-<id>.json`."""

    when: datetime
    path: str
    deleted: bool


def _redhat_list(http: feeds.Http, base: str, name: str, since: datetime, deleted: bool) -> list[_RedHatChange]:
    """The documents of `changes.csv` or `deletions.csv` (lines `"<year>/cve-<id>.json","<time>"`) at or after
    `since`. A line that cannot be read is left out. `deletions.csv` may be missing (404); `changes.csv` may not."""
    data = http.get(f"{base}/{name}", REDHAT_MAX_LIST)
    if data is None:
        if deleted:
            return []
        raise feeds.FeedError(f"redhat: {name} is not there (404)")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise feeds.FeedError(f"redhat: {name} is not UTF-8 text") from None
    found: list[_RedHatChange] = []
    for row in csv.reader(io.StringIO(text, newline="")):
        if len(row) < 2 or not _REDHAT_DOC.match(row[0].strip()):
            continue
        when = _parse_time(row[1].strip()[:40])
        if when is not None and when >= since:
            found.append(_RedHatChange(when, row[0].strip(), deleted))
    return found


def _redhat_changes(http: feeds.Http, base: str, since: datetime) -> list[_RedHatChange]:
    """The documents changed or deleted since `since`, oldest first (a document deleted then added again ends added)."""
    changes = _redhat_list(http, base, "changes.csv", since, False)
    changes += _redhat_list(http, base, "deletions.csv", since, True)
    return sorted(changes, key=lambda c: (c.when, c.deleted is False, c.path))


def _zip_entry(name: str) -> zipfile.ZipInfo:
    entry = zipfile.ZipInfo(name, _ZIP_TIME)
    entry.compress_type = zipfile.ZIP_DEFLATED
    entry.external_attr = 0o644 << 16
    return entry


def _redhat_archive(http: feeds.Http, base: str) -> tuple[str, datetime]:
    """The name of the latest archive (`archive_latest.txt`) and its day."""
    data = http.get(f"{base}/archive_latest.txt", 4096)
    if data is None:
        raise feeds.FeedError("redhat: archive_latest.txt is not there (404)")
    name = data.decode("ascii", "replace").strip()
    found = _REDHAT_ARCHIVE.match(name)
    day = _parse_time(found[1]) if found else None
    if found is None or day is None:
        raise feeds.FeedError("redhat: archive_latest.txt does not name an archive csaf_vex_<day>.tar.zst")
    return name, day


def _redhat_full_set(http: feeds.Http, base: str, name: str, target: Target, stamp: str,
                     written: list[str]) -> list[feeds.FileRef]:  # fmt: skip
    """The archive `name` cut into at most BUCKETS zips by the sha256 of the document name, read as a stream, one
    document at a time; each zip is written to the mirror (its name in `written`)."""
    # Imported here: a Python built without zstd still mirrors the other feeds.
    from compression import zstd  # noqa: PLC0415

    refs: list[feeds.FileRef] = []
    with tempfile.TemporaryDirectory() as work:
        download = Path(work) / "archive.tar.zst"
        with download.open("wb") as sink:
            if http.get(f"{base}/{name}", REDHAT_MAX_ARCHIVE, sink) is None:
                raise feeds.FeedError(f"redhat: the archive {name} is not there (404)")
        zips: dict[str, zipfile.ZipFile] = {}
        unpacked = 0
        try:
            with zstd.open(download, "rb") as raw, tarfile.open(fileobj=raw, mode="r|") as archive:
                for member in archive:
                    if not member.isfile():
                        continue
                    # Every file counts, read or not: the stream unpacks the members it skips too.
                    unpacked += member.size
                    if unpacked > REDHAT_MAX_UNPACKED:
                        raise feeds.FeedError(f"redhat: the archive unpacks to more than {REDHAT_MAX_UNPACKED} bytes")
                    found = _REDHAT_MEMBER.search(member.name)
                    if found is None:
                        continue
                    if member.size > feeds.MAX_REDHAT_DOC:
                        log.warning("Red Hat document left out: too large", extra={"document": found[1]})
                        continue
                    handle = archive.extractfile(member)
                    if handle is None:
                        continue
                    data = handle.read(feeds.MAX_REDHAT_DOC + 1)
                    member_name = f"{found[1]}.json"
                    bucket = sha256(member_name.encode()).hexdigest()[:2]
                    if bucket not in zips:
                        zips[bucket] = zipfile.ZipFile(Path(work) / f"{bucket}.zip", "w", zipfile.ZIP_DEFLATED)
                    zips[bucket].writestr(_zip_entry(member_name), data)
        except (tarfile.TarError, zstd.ZstdError, EOFError, OSError) as exc:
            raise feeds.FeedError(f"redhat: the archive cannot be read ({type(exc).__name__})") from None
        finally:
            for out in zips.values():
                out.close()
        for bucket in sorted(zips):
            data = (Path(work) / f"{bucket}.zip").read_bytes()
            if len(data) > feeds.MAX_FILE:
                raise feeds.FeedError(f"redhat: the zip of bucket {bucket} is larger than {feeds.MAX_FILE} bytes")
            path = f"rh-full-{stamp}-{bucket}-{sha256(data).hexdigest()[:16]}.zip"
            target.write(REDHAT_FOLDER, path, data)
            written.append(path)
            refs.append(feeds.FileRef(path, sha256(data).hexdigest(), len(data)))
    return refs


def _redhat_window(http: feeds.Http, base: str, changes: Sequence[_RedHatChange], target: Target, stamp: str,
                   written: list[str]) -> list[feeds.FileRef]:  # fmt: skip
    """The documents changed or deleted, fetched one by one, in zips of at most REDHAT_ZIP_DOCS bytes of documents, in
    the order of `changes`; each zip is written to the mirror (its name in `written`)."""
    refs: list[feeds.FileRef] = []
    buffer = io.BytesIO()
    out = zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED)
    size = 0
    count = 0

    def flush() -> None:
        nonlocal buffer, out, size, count
        out.close()
        if count:
            data = buffer.getvalue()
            if len(data) > feeds.MAX_FILE:
                raise feeds.FeedError(f"redhat: a zip of changes is larger than {feeds.MAX_FILE} bytes")
            path = f"rh-mod-{stamp}-{len(refs) + 1:05d}-{sha256(data).hexdigest()[:16]}.zip"
            target.write(REDHAT_FOLDER, path, data)
            written.append(path)
            refs.append(feeds.FileRef(path, sha256(data).hexdigest(), len(data)))
        buffer = io.BytesIO()
        out = zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED)
        size = count = 0

    for change in changes:
        found = _REDHAT_DOC.match(change.path)
        if found is None:
            continue
        cve = found[2].upper()
        if change.deleted:
            name = f"{found[2]}-deleted.json"
            data = json.dumps({"cairn_deleted": {"id": cve, "time": change.when.isoformat()}}).encode()
        else:
            name = f"{found[2]}.json"
            try:
                fetched = http.get(f"{base}/{change.path}", feeds.MAX_REDHAT_DOC)
            except feeds.TooLarge:  # left out, as in a full set: one document must not stop the feed
                log.warning("Red Hat document left out: too large", extra={"document": found[2]})
                continue
            if fetched is None:  # deleted since the list was read: the next run sees it in deletions.csv
                log.warning("Red Hat document not there", extra={"document": found[2]})
                continue
            data = fetched
        if count and size + len(data) > REDHAT_ZIP_DOCS:
            flush()
        out.writestr(_zip_entry(name), data)
        size += len(data)
        count += 1
    flush()
    return refs


def _redhat_full_time(manifest: feeds.Manifest | None) -> datetime | None:
    """The time of the full set a manifest starts with (from the name of its first file)."""
    first = manifest.files[0].path if manifest and manifest.files else ""
    if not first.startswith("rh-full-"):
        return None
    try:
        return datetime.strptime(first.split("-")[2], _NVD_FILE_TIME).replace(tzinfo=UTC)
    except ValueError, IndexError:
        return None


def mirror_redhat(target: Target, upstream: Upstream, full: bool = False, now: datetime | None = None) -> int:
    """Mirror the Red Hat CSAF VEX documents: a full set from the archive, or the documents changed or deleted since
    the last run (module text). Returns the number of files written."""
    started = (now or datetime.now(UTC)).astimezone(UTC).replace(microsecond=0)
    base = upstream.redhat.rstrip("/")
    http = upstream.redhat_client()
    old = _old_manifest(target, REDHAT_FOLDER)
    last = _parse_time(old.data_date) if old else None
    full_at = _redhat_full_time(old)
    windows = sum(1 for f in old.files if f.path.startswith("rh-mod-")) if old else 0
    changes: list[_RedHatChange] = []
    if (old is None or last is None or full_at is None or full or started - full_at > REDHAT_FULL_AFTER
            or windows >= REDHAT_MAX_WINDOWS or last > started):  # fmt: skip
        full = True
    else:
        changes = _redhat_changes(http, base, last - REDHAT_MARGIN)
        if len(changes) > REDHAT_MAX_CHANGES:
            full = True
    stamp = started.strftime(_NVD_FILE_TIME)
    written: list[str] = []
    refs: list[feeds.FileRef] = []
    try:
        if full:
            name, day = _redhat_archive(http, base)
            refs += _redhat_full_set(http, base, name, target, stamp, written)
            if not refs:
                raise feeds.FeedError("redhat: the archive holds no document")
            changes = _redhat_changes(http, base, day - timedelta(days=1))
            if len(changes) > REDHAT_MAX_CHANGES:
                raise feeds.FeedError(f"redhat: more than {REDHAT_MAX_CHANGES} documents changed after the archive")
        refs += _redhat_window(http, base, changes, target, stamp, written)
    except BaseException:
        for path in written:  # the manifest stays the one of the last run: its files only
            try:
                target.delete(REDHAT_FOLDER, path)
            except feeds.FeedError, OSError:
                log.warning("Red Hat file of a failed run not deleted", extra={"file": path})
        raise
    keep = () if full or old is None else old.files
    _finish(target, REDHAT_FOLDER, [*keep, *refs], started.strftime("%Y-%m-%dT%H:%M:%SZ"), old)
    log.info("Red Hat mirrored", extra={"set": "full" if full else "changes", "files": len(refs),
                                        "documents": len(changes)})  # fmt: skip
    return len(written)


def run(codes: Sequence[str], target: Target, upstream: Upstream, with_malware: bool = False,
        nvd_full: bool = False, redhat_full: bool = False) -> dict[str, str]:  # fmt: skip
    """Mirror the feeds `codes`; returns `ok` or the error of each."""
    http = upstream.client()
    results: dict[str, str] = {}
    for code in codes:
        try:
            if code in OSV_ECOSYSTEMS:
                written = mirror_osv(http, target, code, upstream.osv, with_malware)
            elif code == "kev":
                written = mirror_kev(http, target, upstream.kev)
            elif code == "epss":
                written = mirror_epss(http, target, upstream.epss)
            elif code == "nvd":
                written = mirror_nvd(target, upstream, nvd_full)
            elif code == REDHAT_FOLDER:
                written = mirror_redhat(target, upstream, redhat_full)
            else:
                raise feeds.FeedError(f"{code}: the mirror job does not know this feed")
        except (feeds.FeedError, ValueError) as exc:
            results[code] = str(exc)
            log.error("feed not mirrored", extra={"feed": code, "error": str(exc)})
            continue
        except Exception as exc:  # noqa: BLE001 (one feed that fails does not stop the others)
            results[code] = f"{code}: the feed could not be mirrored ({type(exc).__name__})"
            log.exception("feed not mirrored", extra={"feed": code})
            continue
        results[code] = "ok"
        log.info("feed mirrored", extra={"feed": code, "files_written": written})
    return results


def index(folder: Path, data_date: str | None) -> feeds.Manifest:
    """Write the manifest of a feed folder filled by hand: every file but the manifest, in name order."""
    refs = []
    for path in sorted(folder.iterdir()):
        if path.name == feeds.MANIFEST or path.name.startswith(".") or path.is_symlink() or not path.is_file():
            continue  # a link is not listed: the import does not follow links
        data = path.read_bytes()
        refs.append(feeds.FileRef(feeds.check_path(path.name), sha256(data).hexdigest(), len(data)))
    manifest = feeds.Manifest(data_date or _now(), tuple(refs))
    (folder / feeds.MANIFEST).write_bytes(feeds.json_bytes(manifest.as_json(folder.name)))
    return manifest


def main(argv: Sequence[str] | None = None, environ: Mapping[str, str] | None = None) -> int:
    env = os.environ if environ is None else environ
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", stream=sys.stderr)
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["index"]:
        parser = argparse.ArgumentParser(prog="python -m cairn.vuln.mirror index")
        parser.add_argument("folder", type=Path)
        parser.add_argument("--data-date")
        found = parser.parse_args(args[1:])
        if found.data_date is not None and not feeds.valid_date(found.data_date):
            print("--data-date is a date or a time with its zone (2026-12-10T06:00:00Z)", file=sys.stderr)
            return 2
        try:
            manifest = index(found.folder, found.data_date)
        except (ValueError, OSError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        print(f"{len(manifest.files)} files listed in {found.folder / feeds.MANIFEST}")
        return 0
    parser = argparse.ArgumentParser(prog="python -m cairn.vuln.mirror")
    parser.add_argument("--feeds", default=",".join(DEFAULT_FEEDS))
    parser.add_argument("--with-malware", action="store_true")
    parser.add_argument("--nvd-full", action="store_true", help="fetch a full set of NVD again")
    parser.add_argument("--redhat-full", action="store_true", help="fetch a full set of Red Hat again")
    found = parser.parse_args(args)
    location = env.get("CAIRN_VULN_MIRROR", "").strip()
    if not location:
        print("CAIRN_VULN_MIRROR is not set: give the address or the folder of the mirror", file=sys.stderr)
        return 2
    try:
        target = open_target(location, env)
        upstream = Upstream.from_env(env)
    except (ValueError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    codes = [c.strip() for c in found.feeds.split(",") if c.strip()]
    results = run(codes, target, upstream, found.with_malware, found.nvd_full, found.redhat_full)
    return 0 if all(v == "ok" for v in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())

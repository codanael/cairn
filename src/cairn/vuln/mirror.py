"""The mirror job (ADR 0006, ADR 0039): `python -m cairn.vuln.mirror`. Standard library only.

It is the only part of Cairn with outbound access: it runs as its own CronJob, from the same image, with the proxy of
the environment. It downloads the public feeds and writes them to the mirror in the layout Cairn reads
(`cairn.vuln.feeds`): one folder per feed, files of bounded size, a `manifest.json` written last. Cairn's pods read only
the mirror.

    python -m cairn.vuln.mirror [--feeds osv-maven,osv-pypi,osv-npm,kev,epss] [--with-malware]
    python -m cairn.vuln.mirror index FOLDER [--data-date 2026-12-10T06:00:00Z]

Settings (environment):

- `CAIRN_VULN_MIRROR`: where to write: an https address of an HTTP repository (a generic Artifactory repository:
  plain PUT, GET and DELETE) or an absolute folder. `CAIRN_VULN_MIRROR_SECRET`: the name of the secret that holds the
  token of the repository (as for sources: `CAIRN_SECRET_<NAME>` or a file in `CAIRN_SECRETS_DIR`). The token goes
  only to the host of the mirror. `CAIRN_VULN_MIRROR_CA_FILE`: the CA file of the mirror (optional).
- `CAIRN_VULN_OSV_URL` (default https://osv-vulnerabilities.storage.googleapis.com), `CAIRN_VULN_KEV_URL`,
  `CAIRN_VULN_EPSS_URL`: where the public feeds are (an internal cache may stand in for them).

The job calls only the hosts of these addresses. A feed whose download fails is reported and the other feeds go on; the
exit code is 1 when one failed.

- OSV: the `all.zip` of each ecosystem is cut into at most 256 zips by the sha256 of the document name, written in a
  fixed order with fixed times, so that a zip whose documents did not change keeps its bytes and its name
  (`osv-<bucket>-<sha256 prefix>.zip`): the import only reads the zips that changed. Malware entries (`MAL-`) are left
  out unless `--with-malware`.
- KEV: the JSON file of CISA, as it is (`kev-<sha256 prefix>.json`).
- EPSS: the daily CSV file of FIRST, gzip, as it is (`epss-<day>-<sha256 prefix>.csv.gz`).

Files that left the manifest are deleted one run later (the manifest lists them as `retired`), so an import that read
the previous manifest still finds its files. `index` writes the manifest of a folder filled by hand.
"""

import argparse
import logging
import os
import sys
import tempfile
import urllib.parse
import zipfile
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Protocol

from cairn.vuln import feeds

log = logging.getLogger("cairn.vuln.mirror")

OSV_URL = "https://osv-vulnerabilities.storage.googleapis.com"
KEV_URL = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
EPSS_URL = "https://epss.empiricalsecurity.com/epss_scores-current.csv.gz"
OSV_ECOSYSTEMS = {"osv-maven": "Maven", "osv-pypi": "PyPI", "osv-npm": "npm", "osv-go": "Go"}
DEFAULT_FEEDS = ("osv-maven", "osv-pypi", "osv-npm", "kev", "epss")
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
    """The addresses of the public feeds, and the client that may call only their hosts."""

    osv: str
    kev: str
    epss: str

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> Upstream:
        found = cls(environ.get("CAIRN_VULN_OSV_URL") or OSV_URL, environ.get("CAIRN_VULN_KEV_URL") or KEV_URL,
                    environ.get("CAIRN_VULN_EPSS_URL") or EPSS_URL)  # fmt: skip
        for url in (found.osv, found.kev, found.epss):
            parts = urllib.parse.urlsplit(url)
            if not parts.hostname or parts.username or parts.password:
                raise ValueError("an address of a public feed has no host, or holds a user")
        return found

    def client(self) -> feeds.Http:
        hosts = {urllib.parse.urlsplit(u).hostname or "" for u in (self.osv, self.kev, self.epss)}
        return feeds.Http(sorted(hosts), proxy=True, timeout=1800)


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def publish(target: Target, folder: str, files: Sequence[tuple[str, bytes]], data_date: str | None) -> int:
    """Write the files that the mirror does not hold yet, then the manifest, then delete the files retired by the
    previous run. Returns the number of files written."""
    old: feeds.Manifest | None = None
    raw = target.read(folder, feeds.MANIFEST)
    if raw is not None:
        try:
            old = feeds.read_manifest(raw)
        except feeds.FeedError:
            old = None  # a broken manifest is written again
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
    names = {r.path for r in refs}
    retired = tuple(sorted({f.path for f in old.files} - names)) if old else ()
    manifest = feeds.Manifest(data_date, tuple(refs), retired)
    target.write(folder, feeds.MANIFEST, feeds.json_bytes(manifest.as_json(folder)))
    for path in old.retired if old else ():
        if path not in names:
            target.delete(folder, path)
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


def run(codes: Sequence[str], target: Target, upstream: Upstream, with_malware: bool = False) -> dict[str, str]:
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
    results = run(codes, target, upstream, found.with_malware)
    return 0 if all(v == "ok" for v in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())

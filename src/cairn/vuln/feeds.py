"""The feed mirror (ADR 0039): its layout, how Cairn reads it, and the readers of the feed files. Standard library
only, so that the mirror job (`python -m cairn.vuln.mirror`) uses it too.

The mirror has one folder per feed (`osv-maven/`, `kev/`, `epss/`), each with a `manifest.json`:

    {"cairn_feed_mirror": 1, "feed": "osv-maven", "data_date": "2026-12-10T06:00:00Z",
     "files": [{"path": "osv-3f-0123456789abcdef.zip", "sha256": "...", "size": 123}], "retired": []}

An import applies the files of the manifest that it has not applied yet, in the order given. Files are of bounded size
(`MAX_FILE`). OSV files are one OSV document (`.json`) or a zip of OSV documents (`.zip`, as the `all.zip` of OSV); the
KEV file is the JSON file of CISA; EPSS files are the CSV files of FIRST (`.csv` or `.csv.gz`); NVD files are pages of
the NVD API 2.0, or files of its yearly feeds (`{"vulnerabilities": [{"cve": ...}]}`, `.json` or `.json.gz`).
Red Hat files are one CSAF VEX document (`.json`) or a zip of them (`.zip`).

Nothing read here is trusted: every file and document has a size limit, JSON has a depth limit and no text the database
cannot store, a zip is read member by member with limits, and a document that cannot be read becomes a `Bad` (counted
and reported by the import) instead of an error. Only the mirror's own failures (it cannot be reached, a file is not
the one the manifest names) raise `FeedError`.

The mirror is a folder, or an HTTP repository (a generic Artifactory repository) read with plain HTTPS GET: TLS checked,
no redirect followed, no proxy, the token (named by a secret) sent only to the host of the mirror, and every call
limited in size and time. No other host is ever called.
"""

import csv
import gzip
import hashlib
import io
import ipaddress
import json
import math
import os
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import IO, Protocol

MANIFEST = "manifest.json"
MIRROR_FORMAT = 1
MAX_MANIFEST = 4 * 1024**2  # bytes of a manifest
MAX_FILES = 10_000  # files listed in one manifest
MAX_FILE = 128 * 1024**2  # bytes of one file of the mirror, as stored
MAX_DOC = 8 * 1024**2  # bytes of one OSV document
MAX_REDHAT_DOC = 32 * 1024**2  # bytes of one Red Hat CSAF VEX document (the largest, of the kernel: a few MiB)
MAX_MEMBERS = 200_000  # documents of one zip
MAX_UNPACKED = 1024**3  # bytes of all the documents of one zip
MAX_EPSS_UNPACKED = 256 * 1024**2  # bytes of one unpacked EPSS file, held in memory (the real one: about 15 MiB)
MAX_KEV_ENTRIES = 100_000
MAX_NVD_UNPACKED = 128 * 1024**2  # bytes of one unpacked NVD file, held in memory (a page of 2,000 CVEs: about 10 MiB)
MAX_NVD_ENTRIES = 50_000  # CVE records of one NVD file
MAX_DEPTH = 64  # levels of JSON
MAX_TEXT = 1024**2  # characters of one JSON text
BATCH_DOCS = 2000  # documents in one batch sent to the database
BATCH_BYTES = 16 * 1024**2  # bytes of JSON in one batch
EPSS_BATCH = 10_000  # EPSS rows in one batch
MAX_PROBLEMS = 50  # problems a batch reports at most (the import keeps 50 in all)

_PATH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$")
_FOLDER = re.compile(r"^[a-z0-9][a-z0-9._-]{0,99}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
_CVE = re.compile(r"^CVE-[0-9]{4}-[0-9]{4,19}$", re.IGNORECASE)
_SCORE_DATE = re.compile(r"score_date:([0-9]{4}-[0-9]{2}-[0-9]{2})")
_SECRET_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,199}$")
SECRETS_DIR = "/var/run/secrets/cairn"


class FeedError(RuntimeError):
    """The mirror failed: it cannot be reached, a file is missing or too large, or is not the file its manifest names.
    The message names the file, never a token or a part of an answer."""


class TooLarge(FeedError):
    """An answer of Http.get is larger than its limit."""


@dataclass(frozen=True)
class Bad:
    """A document that cannot be read: its key (an id, a file, a line) and why, in words."""

    key: str | None
    problem: str

    def as_json(self) -> dict[str, str | None]:
        return {"key": self.key, "problem": self.problem}


# --- JSON that is not trusted ----------------------------------------------------------------------------------------


def _finite(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("not a finite number")
    return value


def _no_constant(text: str) -> object:
    raise ValueError(f"{text} is not JSON")


def _check_text(text: str) -> None:
    if len(text) > MAX_TEXT:
        raise ValueError("a text is longer than 1 MiB")
    if "\x00" in text:
        raise ValueError("a text holds a NUL character")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("a text holds a character that is not valid Unicode") from None


def parse_json(raw: bytes) -> object:
    """A JSON value of a feed: UTF-8, no NaN or infinity, at most MAX_DEPTH levels, no text longer than MAX_TEXT, no
    NUL or lone surrogate. Raises ValueError with a plain message (never a part of the value)."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("not UTF-8 text") from None
    try:
        value: object = json.loads(text, parse_float=_finite, parse_constant=_no_constant)
    except RecursionError:
        raise ValueError(f"nested more than {MAX_DEPTH} levels deep") from None
    except ValueError:
        raise ValueError("not JSON") from None
    stack: list[tuple[object, int]] = [(value, 1)]
    while stack:
        node, depth = stack.pop()
        if depth > MAX_DEPTH:
            raise ValueError(f"nested more than {MAX_DEPTH} levels deep")
        if isinstance(node, str):
            _check_text(node)
        elif isinstance(node, dict):
            for k, v in node.items():
                _check_text(str(k))
                stack.append((v, depth + 1))
        elif isinstance(node, list):
            stack.extend((v, depth + 1) for v in node)
    return value


# --- The manifest ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class FileRef:
    path: str
    sha256: str
    size: int


@dataclass(frozen=True)
class Manifest:
    data_date: str | None
    files: tuple[FileRef, ...]
    retired: tuple[str, ...] = ()

    def as_json(self, feed: str) -> dict[str, object]:
        return {
            "cairn_feed_mirror": MIRROR_FORMAT,
            "feed": feed,
            "data_date": self.data_date,
            "files": [{"path": f.path, "sha256": f.sha256, "size": f.size} for f in self.files],
            "retired": list(self.retired),
        }


def check_path(path: str) -> str:
    """A file name of the mirror: letters, digits, `.`, `_` and `-`, no folder. A ValueError otherwise."""
    if not _PATH.match(path) or ".." in path:
        raise ValueError("a file name of the mirror holds a sign that is not allowed")
    return path


def check_folder(folder: str) -> str:
    """The folder of a feed: lower-case letters, digits, `.`, `_` and `-`."""
    if not _FOLDER.match(folder) or ".." in folder:
        raise ValueError("the folder of a feed holds a sign that is not allowed")
    return folder


_DATE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}(T[0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]{1,9})?)?(Z|[+-][0-9]{2}:[0-9]{2}))?$"
)


def valid_date(text: str) -> bool:
    """A data date of a manifest: a day or an RFC 3339 time, that exists (no 2026-13-45 nor 25:00, which the
    database would refuse)."""
    if not _DATE.match(text):
        return False
    try:
        datetime.fromisoformat(text)
    except ValueError:
        return False
    return True


def read_manifest(raw: bytes) -> Manifest:
    """The manifest of a feed folder, checked. A FeedError says what is wrong with it."""
    try:
        doc = parse_json(raw)
    except ValueError as exc:
        raise FeedError(f"the manifest of the feed cannot be read: {exc}") from None
    if not isinstance(doc, dict) or doc.get("cairn_feed_mirror") != MIRROR_FORMAT:
        raise FeedError(f"the manifest of the feed is not a manifest of a Cairn mirror (version {MIRROR_FORMAT})")
    files = doc.get("files")
    if not isinstance(files, list) or len(files) > MAX_FILES:
        raise FeedError(f"the manifest of the feed lists no files, or more than {MAX_FILES}")
    refs: list[FileRef] = []
    seen: set[str] = set()
    for item in files:
        path = item.get("path") if isinstance(item, dict) else None
        sha = item.get("sha256") if isinstance(item, dict) else None
        size = item.get("size") if isinstance(item, dict) else None
        if not isinstance(path, str) or not _PATH.match(path) or ".." in path or path == MANIFEST:
            raise FeedError("the manifest of the feed names a file that is not allowed")
        if not isinstance(sha, str) or not _SHA.match(sha):
            raise FeedError(f"the manifest of the feed gives no sha256 for {path}")
        if not isinstance(size, int) or isinstance(size, bool) or not 0 <= size <= MAX_FILE:
            raise FeedError(f"the manifest of the feed gives no size, or a size over {MAX_FILE} bytes, for {path}")
        if path in seen:
            raise FeedError(f"the manifest of the feed names {path} twice")
        seen.add(path)
        refs.append(FileRef(path, sha, size))
    data_date = doc.get("data_date")
    if not isinstance(data_date, str) or not valid_date(data_date):
        data_date = None
    retired = doc.get("retired")
    kept = tuple(r for r in retired if isinstance(r, str) and _PATH.match(r)) if isinstance(retired, list) else ()
    return Manifest(data_date, tuple(refs), kept[:MAX_FILES])


# --- Reading the mirror ----------------------------------------------------------------------------------------------


class Mirror(Protocol):
    """Where the feeds are: `get` returns the bytes of a file of a feed folder, at most `limit` bytes."""

    def get(self, folder: str, path: str, limit: int) -> bytes: ...


class FolderMirror:
    """A mirror in a folder (a mounted volume, or the sample files of the tests)."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()

    def get(self, folder: str, path: str, limit: int) -> bytes:
        file = self.root / check_folder(folder) / check_path(path)
        try:
            # A link in the mirror is not followed: the import reads only the files of the mirror.
            with os.fdopen(os.open(file, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)), "rb") as handle:
                data = handle.read(limit + 1)
        except OSError:
            raise FeedError(f"the mirror has no file {folder}/{path}") from None
        if len(data) > limit:
            raise FeedError(f"the file {folder}/{path} of the mirror is larger than {limit} bytes")
        return data


def loopback(host: str | None) -> bool:
    if host == "localhost":
        return True
    try:
        return host is not None and ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an answer, never followed: the token goes only to the host it was given for."""

    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


class Http:
    """HTTP calls to a fixed set of hosts, with the standard library.

    https only (http only on this machine, for tests); TLS checked (with `ca_file` when given); a redirect is an error;
    no proxy unless `proxy` (then the proxy of the environment, for the public feeds of the mirror job). A host that
    is not in `hosts` is refused before any connection. The bearer `token` goes only to `token_host`. A call ends
    within `timeout` seconds and reads at most its limit of bytes.
    """

    def __init__(
        self,
        hosts: Sequence[str],
        *,
        token: str | None = None,
        token_host: str | None = None,
        ca_file: str | None = None,
        proxy: bool = False,
        timeout: float = 120,
    ) -> None:
        if token is not None and (not token or any(not 0x21 <= ord(c) <= 0x7E for c in token)):
            raise ValueError("the token of the mirror holds a space, a line end or a sign a header cannot hold")
        self.hosts = frozenset(h.lower() for h in hosts)
        self.token = token
        self.token_host = token_host.lower() if token_host else None
        self.timeout = timeout
        context = ssl.create_default_context(cafile=ca_file)
        handlers: list[urllib.request.BaseHandler] = [urllib.request.HTTPSHandler(context=context), NoRedirect()]
        if not proxy:
            handlers.append(urllib.request.ProxyHandler({}))
        self._opener = urllib.request.build_opener(*handlers)

    def _request(self, method: str, url: str, data: bytes | None = None,
                 headers: Mapping[str, str] | None = None) -> urllib.request.Request:  # fmt: skip
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or "").lower()
        if host not in self.hosts:
            raise FeedError(f"the host {host or '(none)'} is not one Cairn may call")
        if parts.scheme != "https" and not (parts.scheme == "http" and loopback(host)):
            raise FeedError(f"{host} is called with https only")
        head = {"Accept": "*/*", "User-Agent": "cairn-feed-mirror"} | dict(headers or {})
        if self.token and host == self.token_host:
            head["Authorization"] = f"Bearer {self.token}"
        return urllib.request.Request(url, data=data, headers=head, method=method)  # noqa: S310 (checked above)

    def get(self, url: str, limit: int, sink: IO[bytes] | None = None,
            headers: Mapping[str, str] | None = None) -> bytes | None:  # fmt: skip
        """The body of a GET, at most `limit` bytes (into `sink` when given: then b""); None on 404."""
        where = _where(url)
        request = self._request("GET", url, headers=headers)
        deadline = time.monotonic() + self.timeout
        try:
            with self._opener.open(request, timeout=self.timeout) as reply:
                if reply.status != 200:
                    raise FeedError(f"{where} answered {reply.status}")
                size = reply.headers.get("Content-Length")
                if size is not None and size.isdigit() and int(size) > limit:
                    raise TooLarge(f"{where} is larger than {limit} bytes")
                chunks: list[bytes] = []
                total = 0
                while chunk := reply.read1(1024**2):
                    total += len(chunk)
                    if total > limit:
                        raise TooLarge(f"{where} is larger than {limit} bytes")
                    if time.monotonic() > deadline:
                        raise FeedError(f"{where} did not answer within {self.timeout:g} seconds")
                    if sink is not None:
                        sink.write(chunk)
                    else:
                        chunks.append(chunk)
                return b"".join(chunks)
        except urllib.error.HTTPError as exc:
            exc.close()  # the body of a refusal is not read
            if exc.code == 404:
                return None
            raise FeedError(f"{where} answered {exc.code}") from None
        except (urllib.error.URLError, OSError) as exc:
            raise FeedError(f"{where} cannot be reached ({type(exc).__name__})") from None

    def send(self, method: str, url: str, data: bytes | None = None, headers: Mapping[str, str] | None = None) -> int:
        """A PUT or DELETE; returns the status (2xx, or 404 for a DELETE), raises FeedError for anything else."""
        where = _where(url)
        request = self._request(method, url, data, headers)
        try:
            with self._opener.open(request, timeout=self.timeout) as reply:
                reply.read1(64 * 1024)
                return int(reply.status)
        except urllib.error.HTTPError as exc:
            exc.close()
            if method == "DELETE" and exc.code == 404:
                return 404
            raise FeedError(f"{method} {where} answered {exc.code}") from None
        except (urllib.error.URLError, OSError) as exc:
            raise FeedError(f"{method} {where} failed ({type(exc).__name__})") from None


def _where(url: str) -> str:
    """A URL without its query, for messages."""
    parts = urllib.parse.urlsplit(url)
    return f"{parts.scheme}://{parts.hostname}{parts.path}"


class HttpMirror:
    """A mirror in an HTTP repository (a generic Artifactory repository), read with GET at `base_url/folder/path`."""

    def __init__(self, base_url: str, token: str | None = None, ca_file: str | None = None,
                 timeout: float = 300) -> None:  # fmt: skip
        parts = urllib.parse.urlsplit(base_url)
        if parts.username or parts.password or parts.query or parts.fragment or not parts.hostname:
            raise ValueError("the address of the mirror has no user, query or fragment")
        self.base = base_url.rstrip("/")
        self.host = parts.hostname
        self.http = Http([self.host], token=token, token_host=self.host, ca_file=ca_file, timeout=timeout)

    def get(self, folder: str, path: str, limit: int) -> bytes:
        url = f"{self.base}/{check_folder(folder)}/{check_path(path)}"
        data = self.http.get(url, limit)
        if data is None:
            raise FeedError(f"the mirror has no file {folder}/{path}")
        return data


def read_secret(name: str, environ: Mapping[str, str] | None = None) -> str:
    """The secret `name`: the variable `CAIRN_SECRET_<NAME>` (upper case, every other sign as `_`), else the file
    `<name>` in `CAIRN_SECRETS_DIR` (default /var/run/secrets/cairn), as for sources. A KeyError names the secret, never
    its value."""
    env = os.environ if environ is None else environ
    if not _SECRET_NAME.match(name):
        raise KeyError(f"bad secret name {name!r}")
    variable = "CAIRN_SECRET_" + re.sub(r"[^A-Z0-9]", "_", name.upper())
    value = env.get(variable)
    if value:
        return value
    path = Path(env.get("CAIRN_SECRETS_DIR") or SECRETS_DIR) / name
    try:
        return path.read_text(encoding="utf-8").removesuffix("\n").removesuffix("\r")
    except OSError:
        raise KeyError(f"the secret {name} is not set: no variable {variable} and no file {path}") from None


def open_mirror(location: str, secret: str | None = None, ca_file: str | None = None,
                environ: Mapping[str, str] | None = None) -> FolderMirror | HttpMirror:  # fmt: skip
    """The mirror at `location`: an https address (http on this machine), else an absolute folder."""
    if location.startswith(("https://", "http://")):
        parts = urllib.parse.urlsplit(location)
        if parts.scheme == "http" and not loopback(parts.hostname):
            raise ValueError("the address of the mirror is an https address (http only on this machine, for tests)")
        token = read_secret(secret, environ) if secret else None
        return HttpMirror(location, token, ca_file)
    if not os.path.isabs(location):
        raise ValueError("the mirror is an https address or an absolute folder")
    return FolderMirror(location)


def mirror_from_env(environ: Mapping[str, str] | None = None) -> FolderMirror | HttpMirror | None:
    """The mirror of the settings `CAIRN_VULN_MIRROR` (address or folder), `CAIRN_VULN_MIRROR_SECRET` (the name of the
    secret that holds its token, optional) and `CAIRN_VULN_MIRROR_CA_FILE` (optional). None when it is not set."""
    env = os.environ if environ is None else environ
    location = env.get("CAIRN_VULN_MIRROR", "").strip()
    if not location:
        return None
    return open_mirror(location, env.get("CAIRN_VULN_MIRROR_SECRET") or None,
                       env.get("CAIRN_VULN_MIRROR_CA_FILE") or None, env)  # fmt: skip


def fetch_file(mirror: Mirror, folder: str, ref: FileRef) -> bytes:
    """A file of a feed folder, checked against its manifest (size and sha256)."""
    data = mirror.get(folder, ref.path, min(ref.size, MAX_FILE))
    if len(data) != ref.size or hashlib.sha256(data).hexdigest() != ref.sha256:
        raise FeedError(f"the file {folder}/{ref.path} is not the one its manifest names (size or sha256)")
    return data


# --- Readers of the feed files ---------------------------------------------------------------------------------------


def _doc_key(doc: object) -> str | None:
    found = doc.get("id") if isinstance(doc, dict) else None
    if found is None and isinstance(doc, dict):  # a CSAF document: its tracking id
        head = doc.get("document")
        tracking = head.get("tracking") if isinstance(head, dict) else None
        found = tracking.get("id") if isinstance(tracking, dict) else None
    return found[:200] if isinstance(found, str) else None


def osv_documents(name: str, data: bytes, max_doc: int = MAX_DOC,
                  what: str = "OSV documents") -> Iterator[tuple[dict[str, object], int] | Bad]:  # fmt: skip
    """The OSV documents of a file of the mirror, each with its size in bytes: one (`.json`), or the members of a zip
    (`.zip`, members `*.json`). A document that cannot be read is a Bad."""
    if name.endswith(".json"):
        yield _osv_doc(name, data, max_doc)
        return
    if not name.endswith(".zip"):
        yield Bad(name, f"the file is not a .json or .zip file of {what}")
        return
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        members = archive.infolist()
    except zipfile.BadZipFile, ValueError, OSError:
        yield Bad(name, "the file is not a zip archive that can be read")
        return
    unpacked = 0
    count = 0
    for info in members:
        if info.is_dir() or not info.filename.endswith(".json"):
            continue
        count += 1
        if count > MAX_MEMBERS:
            yield Bad(name, f"the archive has more than {MAX_MEMBERS} documents: the rest is left out")
            return
        key = info.filename.rsplit("/", 1)[-1][:-5][:200] or None
        if info.file_size > max_doc:
            yield Bad(key, f"the document is larger than {max_doc} bytes")
            continue
        try:
            with archive.open(info) as member:
                raw = member.read(max_doc + 1)
        except zipfile.BadZipFile, ValueError, OSError, EOFError, zlib.error, NotImplementedError, RuntimeError:
            yield Bad(key, "the document cannot be read from the archive")
            continue
        if len(raw) > max_doc:
            yield Bad(key, f"the document is larger than {max_doc} bytes")
            continue
        unpacked += len(raw)
        if unpacked > MAX_UNPACKED:
            yield Bad(name, f"the archive unpacks to more than {MAX_UNPACKED} bytes: the rest is left out")
            return
        yield _osv_doc(key or name, raw, max_doc)


def _osv_doc(key: str, raw: bytes, max_doc: int = MAX_DOC) -> tuple[dict[str, object], int] | Bad:
    if len(raw) > max_doc:
        return Bad(key, f"the document is larger than {max_doc} bytes")
    try:
        doc = parse_json(raw)
    except ValueError as exc:
        return Bad(key, f"the document cannot be read: {exc}")
    if not isinstance(doc, dict):
        return Bad(key, "the document is not a JSON object")
    return doc, len(raw)


def redhat_documents(name: str, data: bytes) -> Iterator[tuple[dict[str, object], int] | Bad]:
    """The Red Hat CSAF VEX documents of a file of the mirror (one `.json`, or a zip of them), each with its size in
    bytes, at most MAX_REDHAT_DOC each. The mirror job writes a file that Red Hat deleted as the document
    `{"cairn_deleted": {"id": "CVE-...", "time": "..."}}`. A document that cannot be read is a Bad."""
    return osv_documents(name, data, MAX_REDHAT_DOC, "Red Hat CSAF VEX documents")


def kev_document(name: str, data: bytes) -> dict[str, object] | Bad:
    """The CISA KEV file: a JSON object with a list `vulnerabilities` (at most MAX_KEV_ENTRIES); else a Bad."""
    try:
        doc = parse_json(data)
    except ValueError as exc:
        return Bad(name, f"the file cannot be read: {exc}")
    if not isinstance(doc, dict) or not isinstance(doc.get("vulnerabilities"), list):
        return Bad(name, "the file is not a list of known exploited vulnerabilities")
    entries = doc["vulnerabilities"]
    if isinstance(entries, list) and len(entries) > MAX_KEV_ENTRIES:
        return Bad(name, f"the file has more than {MAX_KEV_ENTRIES} entries")
    return doc


def nvd_documents(name: str, data: bytes) -> Iterator[tuple[dict[str, object], int] | Bad]:
    """The CVE records of an NVD file (a page of the API 2.0, or a yearly feed file: `{"vulnerabilities": [{"cve":
    {...}}]}`, `.json` or `.json.gz`), each the `cve` object with its size in bytes. A record that is not an object is
    a Bad; a file that cannot be read gives one Bad."""
    try:
        raw = gunzip(data, MAX_NVD_UNPACKED) if name.endswith(".gz") or data[:2] == b"\x1f\x8b" else data
        if len(raw) > MAX_NVD_UNPACKED:
            raise ValueError(f"the file is larger than {MAX_NVD_UNPACKED} bytes")
        doc = parse_json(raw)
    except ValueError as exc:
        yield Bad(name, f"the file cannot be read: {exc}")
        return
    del raw  # the documents are read from `doc` now
    entries = doc.get("vulnerabilities") if isinstance(doc, dict) else None
    if not isinstance(entries, list):
        yield Bad(name, "the file is not a list of NVD records (`vulnerabilities`)")
        return
    if len(entries) > MAX_NVD_ENTRIES:
        yield Bad(name, f"the file has more than {MAX_NVD_ENTRIES} records: the rest is left out")
    for number, entry in enumerate(entries[:MAX_NVD_ENTRIES], start=1):
        cve = entry.get("cve") if isinstance(entry, dict) else None
        if not isinstance(cve, dict):
            yield Bad(f"{name}: record {number}", "the record has no `cve` object")
            continue
        size = len(json.dumps(cve, ensure_ascii=False, separators=(",", ":")).encode())
        if size > MAX_DOC:
            yield Bad(_doc_key(cve) or f"{name}: record {number}", f"the record is larger than {MAX_DOC} bytes")
            continue
        yield cve, size


def gunzip(data: bytes, limit: int) -> bytes:
    """The bytes of a gzip file (every member), at most `limit`; a ValueError when it cannot be read or is larger."""
    out = bytearray()
    rest = data
    while rest:
        unpack = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            chunk = unpack.decompress(rest, limit + 1 - len(out))
            out += chunk
            while unpack.unconsumed_tail and len(out) <= limit:
                out += unpack.decompress(unpack.unconsumed_tail, limit + 1 - len(out))
        except zlib.error:
            raise ValueError("the file is not a gzip file that can be read") from None
        if len(out) > limit:
            raise ValueError(f"the file unpacks to more than {limit} bytes")
        if not unpack.eof:
            raise ValueError("the gzip file is cut short")
        rest = unpack.unused_data
    return bytes(out)


@dataclass(frozen=True)
class EpssRow:
    code: str
    score: float
    percentile: float


def epss_rows(name: str, data: bytes) -> tuple[date | None, Iterator[EpssRow | Bad]]:
    """The day of the scores (from the first comment line, `#model_version:...,score_date:2026-12-09T...`) and the
    rows `cve,epss,percentile` of an EPSS file (`.csv`, or `.csv.gz`). A row that cannot be read is a Bad (its line);
    a file that cannot be read gives one Bad."""
    try:
        raw = gunzip(data, MAX_EPSS_UNPACKED) if name.endswith(".gz") or data[:2] == b"\x1f\x8b" else data
        text = raw.decode("utf-8-sig")
    except (ValueError, UnicodeDecodeError) as exc:
        problem = str(exc) if isinstance(exc, ValueError) and not isinstance(exc, UnicodeDecodeError) else "not UTF-8"
        return None, iter([Bad(name, f"the file cannot be read: {problem}")])
    lines = io.StringIO(text, newline="")
    first = lines.readline()
    as_of: date | None = None
    if first.startswith("#"):
        found = _SCORE_DATE.search(first[:1000])
        if found:
            try:
                as_of = date.fromisoformat(found[1])
            except ValueError:
                as_of = None
        header_line = lines.readline()
    else:
        header_line = first
    header = [h.strip().lower() for h in header_line.strip().split(",")]
    if header[:3] != ["cve", "epss", "percentile"]:
        return as_of, iter([Bad(name, "the file has no header `cve,epss,percentile`")])
    return as_of, _epss_lines(lines)


def _epss_lines(lines: io.StringIO) -> Iterator[EpssRow | Bad]:
    number = 2
    for row in csv.reader(lines):
        number += 1
        if not row or (len(row) == 1 and not row[0].strip()):
            continue
        where = f"line {number}"
        if len(row) < 3 or len(row[0]) > 30 or not _CVE.match(row[0].strip()):
            yield Bad(where, "the line has no CVE id that can be read")
            continue
        try:
            score, percentile = float(row[1]), float(row[2])
        except ValueError:
            yield Bad(row[0].strip().upper(), "the score or the percentile is not a number")
            continue
        if not (0 <= score <= 1 and 0 <= percentile <= 1):
            yield Bad(row[0].strip().upper(), "the score or the percentile is not a number from 0 to 1")
            continue
        yield EpssRow(row[0].strip().upper(), score, percentile)


def batches(docs: Iterator[tuple[dict[str, object], int] | Bad]) -> Iterator[tuple[list[dict[str, object]], list[Bad]]]:
    """Documents in batches of at most BATCH_DOCS documents and BATCH_BYTES bytes, with the Bad ones met since the last
    batch."""
    batch: list[dict[str, object]] = []
    bad: list[Bad] = []
    size = 0
    for item in docs:
        if isinstance(item, Bad):
            bad.append(item)
            continue
        doc, length = item
        if batch and (len(batch) >= BATCH_DOCS or size + length > BATCH_BYTES):
            yield batch, bad
            batch, bad, size = [], [], 0
        batch.append(doc)
        size += length
    if batch or bad:
        yield batch, bad


def doc_key(doc: object) -> str | None:
    """The id of a document, for a problem report."""
    return _doc_key(doc)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def gzip_bytes(data: bytes) -> bytes:
    """A gzip file of `data` that is the same for the same data (no time and no name in its header)."""
    return gzip.compress(data, mtime=0)


def json_bytes(value: object) -> bytes:
    """A manifest as it is written: JSON, indented, ending with a line end."""
    return json.dumps(value, indent=2, ensure_ascii=False).encode() + b"\n"

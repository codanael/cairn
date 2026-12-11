"""The Red Hat part of the mirror job (phase 5 step 8, ADR 0046): no database needed.

- A full set: the archive named by `archive_latest.txt` is read as a stream and cut into zips by the hash of the
  document name; the documents changed or deleted after the archive (from `changes.csv` and `deletions.csv`) are added.
- Then each run fetches only the documents changed or deleted since the last run (from 15 minutes before it) and adds
  them to the end of the manifest; a deleted document becomes `{"cairn_deleted": ...}`; nothing changed, no file.
- Too many changes, 30 days, or `--redhat-full`: a full set again.
- The job calls only the host of the Red Hat address; a run that fails deletes the files it wrote.
- The files are read by the import as Red Hat documents.
"""

import http.server
import io
import json
import tarfile
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from cairn.vuln import feeds, mirror
from test_vuln_feeds import Recorder, serve

START = datetime(2026, 12, 10, 6, 0, tzinfo=UTC)
BASE = "/data/csaf/v2/vex"


def vex(cve: str, when: str) -> bytes:
    return json.dumps({"document": {"tracking": {"id": cve, "current_release_date": when}}}).encode()


def archive(docs: dict[str, bytes]) -> bytes:
    """A tar.zst archive as Red Hat publishes it: `<year>/cve-<id>.json` (and an index that is not a document)."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:zst") as tar:
        for name, data in [*docs.items(), ("index.txt", b"list")]:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


class RedHat(http.server.BaseHTTPRequestHandler):
    """A small Red Hat security data site: files in memory under BASE; `seen` lists the paths asked."""

    files: dict[str, bytes] = {}
    seen: list[str] = []

    def do_GET(self) -> None:  # noqa: N802 (the name http.server calls)
        type(self).seen.append(self.path)
        body = self.files.get(self.path.removeprefix(BASE + "/"))
        if body is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def site() -> Iterator[tuple[type[RedHat], mirror.Upstream]]:
    docs = {f"2026/cve-2026-{n:04d}.json": vex(f"CVE-2026-{n:04d}", "2026-12-01T00:00:00+00:00") for n in range(6)}
    handler = type("Site", (RedHat,), {"seen": [], "files": {
        "archive_latest.txt": b"csaf_vex_2026-12-09.tar.zst\n",
        "csaf_vex_2026-12-09.tar.zst": archive(docs),
        "changes.csv": b'"2026/cve-2026-0001.json","2026-12-09T12:00:00+00:00"\n'
                       b'"2026/cve-2026-0002.json","2026-12-01T00:00:00+00:00"\n'
                       b'"../etc/passwd","2026-12-09T12:00:00+00:00"\n',
        "deletions.csv": b"",
        "2026/cve-2026-0001.json": vex("CVE-2026-0001", "2026-12-09T12:00:00+00:00"),
    }})  # fmt: skip
    url, stop = serve(handler)  # type: ignore[arg-type]
    try:
        yield handler, mirror.Upstream.from_env({"CAIRN_VULN_REDHAT_URL": f"{url}{BASE}"})
    finally:
        stop()


def manifest(root: Path) -> feeds.Manifest:
    return feeds.read_manifest((root / "redhat-vex" / feeds.MANIFEST).read_bytes())


def documents(root: Path, ref: feeds.FileRef) -> list[tuple[str, str]]:
    found = feeds.redhat_documents(ref.path, (root / "redhat-vex" / ref.path).read_bytes())
    docs = [d[0] for d in found if not isinstance(d, feeds.Bad)]
    return [(str(feeds.doc_key(d) or json.dumps(d)), json.dumps(d)) for d in docs]


def test_a_full_set_from_the_archive_then_the_changes_of_each_run(
    site: tuple[type[RedHat], mirror.Upstream], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    api, up = site
    target = mirror.FolderTarget(tmp_path)
    recorder = Recorder(monkeypatch)
    written = mirror.mirror_redhat(target, up, now=START)
    first = manifest(tmp_path)
    full = [f for f in first.files if f.path.startswith("rh-full-20261210T060000Z-")]
    changes = [f for f in first.files if f.path.startswith("rh-mod-20261210T060000Z-00001-")]
    assert written == len(first.files) == len(full) + 1 and len(changes) == 1
    assert sorted(k for f in full for k, _ in documents(tmp_path, f)) == [f"CVE-2026-{n:04d}" for n in range(6)]
    # The change after the archive (the day before it, too) is added; an older one and a bad path are not.
    assert [k for k, _ in documents(tmp_path, changes[0])] == ["CVE-2026-0001"]
    assert first.data_date == "2026-12-10T06:00:00Z"
    assert set(recorder.hosts) == {"127.0.0.1"}
    assert f"{BASE}/2026/cve-2026-0002.json" not in api.seen

    # Two hours later: only what changed or was deleted since the last run (15 minutes before it).
    newer = b'"2026/cve-2026-0003.json","2026-12-10T07:00:00+00:00"\n'
    newer += b'"2026/cve-2026-0001.json","2026-12-10T05:50:00+00:00"\n'
    api.files["changes.csv"] = newer + api.files["changes.csv"]
    api.files["deletions.csv"] = b'"2026/cve-2026-0004.json","2026-12-10T07:30:00+00:00"\n'
    api.files["2026/cve-2026-0003.json"] = vex("CVE-2026-0003", "2026-12-10T07:00:00+00:00")
    api.seen.clear()
    assert mirror.mirror_redhat(target, up, now=START + timedelta(hours=2)) == 1
    second = manifest(tmp_path)
    assert second.files[: len(first.files)] == first.files and len(second.files) == len(first.files) + 1
    window = documents(tmp_path, second.files[-1])
    assert [k for k, _ in window] == ["CVE-2026-0001", "CVE-2026-0003", '{"cairn_deleted": {"id": "CVE-2026-0004", '
                                      '"time": "2026-12-10T07:30:00+00:00"}}']  # fmt: skip
    assert not any("archive" in p or "csaf_vex" in p for p in api.seen)

    # Nothing changed: no file, a new date.
    api.files["changes.csv"] = b""
    api.files["deletions.csv"] = b""
    assert mirror.mirror_redhat(target, up, now=START + timedelta(hours=4)) == 0
    third = manifest(tmp_path)
    assert third.files == second.files and third.data_date == "2026-12-10T10:00:00Z"

    # After 30 days a full set again: the old files are retired.
    mirror.mirror_redhat(target, up, now=START + timedelta(days=31))
    fourth = manifest(tmp_path)
    assert fourth.files[0].path.startswith("rh-full-20270110T060000Z-")
    assert set(fourth.retired) == {f.path for f in third.files}


def test_too_many_changes_or_the_option_give_a_full_set(
    site: tuple[type[RedHat], mirror.Upstream], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    api, up = site
    target = mirror.FolderTarget(tmp_path)
    mirror.mirror_redhat(target, up, now=START)
    api.files["changes.csv"] = b"".join(
        f'"2026/cve-2026-{n:04d}.json","2026-12-10T07:00:00+00:00"\n'.encode() for n in range(3)
    )
    monkeypatch.setattr(mirror, "REDHAT_MAX_CHANGES", 2)
    api.seen.clear()
    with pytest.raises(feeds.FeedError, match="more than 2 documents changed after the archive"):
        mirror.mirror_redhat(target, up, now=START + timedelta(hours=2))
    assert f"{BASE}/csaf_vex_2026-12-09.tar.zst" in api.seen  # it tried a full set
    monkeypatch.setattr(mirror, "REDHAT_MAX_CHANGES", 20)
    mirror.mirror_redhat(target, up, full=True, now=START + timedelta(hours=3))
    assert manifest(tmp_path).files[0].path.startswith("rh-full-20261210T090000Z-")


def test_a_run_that_fails_deletes_its_files_and_keeps_the_last_manifest(
    site: tuple[type[RedHat], mirror.Upstream], tmp_path: Path
) -> None:
    api, up = site
    target = mirror.FolderTarget(tmp_path)
    mirror.mirror_redhat(target, up, now=START)
    before = manifest(tmp_path)
    files = sorted(p.name for p in (tmp_path / "redhat-vex").iterdir())
    # A full set whose changes.csv is gone: the zips of the archive already written are deleted again.
    del api.files["changes.csv"]
    with pytest.raises(feeds.FeedError, match=r"changes.csv is not there"):
        mirror.mirror_redhat(target, up, full=True, now=START + timedelta(hours=2))
    assert manifest(tmp_path) == before
    assert sorted(p.name for p in (tmp_path / "redhat-vex").iterdir()) == files


def test_bad_archives_and_addresses_are_refused(site: tuple[type[RedHat], mirror.Upstream], tmp_path: Path) -> None:
    api, up = site
    target = mirror.FolderTarget(tmp_path)
    api.files["archive_latest.txt"] = b"../../secret.tar.zst"
    with pytest.raises(feeds.FeedError, match="does not name an archive"):
        mirror.mirror_redhat(target, up, now=START)
    api.files["archive_latest.txt"] = b"csaf_vex_2026-12-09.tar.zst"
    api.files["csaf_vex_2026-12-09.tar.zst"] = b"not zstd at all"
    with pytest.raises(feeds.FeedError, match="the archive cannot be read"):
        mirror.mirror_redhat(target, up, now=START)
    assert not (tmp_path / "redhat-vex" / feeds.MANIFEST).exists()
    with pytest.raises(ValueError, match="no query"):
        mirror.Upstream.from_env({"CAIRN_VULN_REDHAT_URL": "https://rh.example/vex?x=1"})
    other = mirror.Upstream.from_env({"CAIRN_VULN_REDHAT_URL": "https://rh.example/vex"})
    assert other.redhat_client().hosts == frozenset({"rh.example"}) and "rh.example" not in other.client().hosts
    assert "redhat-vex" in mirror.DEFAULT_FEEDS
    # A zip of documents with one that is too large: it is a Bad, the others are read.
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as out:
        out.writestr("cve-2026-0001.json", vex("CVE-2026-0001", "2026-12-01T00:00:00+00:00"))
        out.writestr("cve-2026-0002.json", b" " * (feeds.MAX_REDHAT_DOC + 1))
    found = list(feeds.redhat_documents("x.zip", buffer.getvalue()))
    assert [type(f).__name__ for f in found] == ["tuple", "Bad"]


def test_member_names_large_documents_and_skipped_members_are_bounded(
    site: tuple[type[RedHat], mirror.Upstream], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    api, up = site
    target = mirror.FolderTarget(tmp_path)
    small = vex("CVE-2026-0009", "2026-12-01T00:00:00+00:00")
    # Member names that climb out or are absolute give only the CVE name of the zip member; a document too large is
    # left out; a member that is not a document is not written.
    api.files["csaf_vex_2026-12-09.tar.zst"] = archive({
        "../../etc/2026/cve-2026-0007.json": vex("CVE-2026-0007", "2026-12-01T00:00:00+00:00"),
        "/abs/2026/cve-2026-0008.json": vex("CVE-2026-0008", "2026-12-01T00:00:00+00:00"),
        "2026/cve-2026-0009.json": small,
        "2026/cve-2026-0010.json": b" " * (len(small) + 100),
    })  # fmt: skip
    monkeypatch.setattr(feeds, "MAX_REDHAT_DOC", len(small) + 50)
    # In the changes, a document too large is left out too: the run goes on.
    api.files["changes.csv"] = (b'"2026/cve-2026-0001.json","2026-12-09T12:00:00+00:00"\n'
                                b'"2026/cve-2026-0011.json","2026-12-09T12:00:00+00:00"\n')  # fmt: skip
    api.files["2026/cve-2026-0011.json"] = b" " * (len(small) + 100)
    mirror.mirror_redhat(target, up, now=START)
    found = manifest(tmp_path)
    names = sorted(
        info.filename for ref in found.files for info in zipfile.ZipFile(tmp_path / "redhat-vex" / ref.path).infolist()
    )
    assert names == ["cve-2026-0001.json", "cve-2026-0007.json", "cve-2026-0008.json", "cve-2026-0009.json"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["redhat-vex"]
    # Members that are not documents count towards the unpacked limit: a bomb of other files stops the run.
    api.files["csaf_vex_2026-12-09.tar.zst"] = archive(
        {"2026/padding.bin": b"\0" * 4096, "2026/cve-2026-0009.json": small}
    )
    monkeypatch.setattr(mirror, "REDHAT_MAX_UNPACKED", 4000)
    with pytest.raises(feeds.FeedError, match="unpacks to more than 4000 bytes"):
        mirror.mirror_redhat(target, up, full=True, now=START + timedelta(hours=1))
    assert manifest(tmp_path) == found

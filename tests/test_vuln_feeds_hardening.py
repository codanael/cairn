"""Vulnerability feeds, step 3, review fixes (ADR 0039, migration 0044): what the import and the mirror job do with
files they cannot trust.

- A manifest whose data date does not exist (2026-13-45) is read with no date; the import does not stop on it.
- An import that stops on an unexpected error is closed as failed, not left running.
- The mirror job leaves out an OSV document it cannot unpack, and a feed that fails does not stop the others.
- A link in a folder mirror is not followed, and `index` does not list it.
- An OSV `limit` event ends its range.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import io
import json
import os
import zipfile
from pathlib import Path

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

from cairn.vuln import feeds, mirror
from test_vuln_feeds import copy_data, database, do_import, rows  # noqa: F401  (database is a fixture)


def test_a_manifest_date_that_does_not_exist_is_ignored_and_the_import_ends_well(
    database: str,  # noqa: F811
    tmp_path: Path,
) -> None:
    for bad in ("2026-13-45", "2026-02-30T06:00:00Z", "2026-12-10T25:00Z"):
        assert not feeds.valid_date(bad)
    assert feeds.valid_date("2026-12-10T06:00:00.123456789Z") and feeds.valid_date("2026-12-10")
    root = copy_data(tmp_path)
    manifest = json.loads((root / "kev" / feeds.MANIFEST).read_text())
    manifest["data_date"] = "2026-13-45"
    (root / "kev" / feeds.MANIFEST).write_text(json.dumps(manifest))
    assert feeds.read_manifest((root / "kev" / feeds.MANIFEST).read_bytes()).data_date is None
    done = do_import(database, feeds.FolderMirror(root), "kev")
    assert done["state"] == "done" and done["new"] == 2, done


class _Broken:
    """A mirror whose files raise an error that is not a FeedError."""

    def __init__(self, inner: feeds.Mirror) -> None:
        self.inner = inner

    def get(self, folder: str, path: str, limit: int) -> bytes:
        if path == feeds.MANIFEST:
            return self.inner.get(folder, path, limit)
        raise LookupError("unexpected")


def test_an_import_that_stops_on_an_unexpected_error_is_closed_as_failed(
    database: str,  # noqa: F811
    tmp_path: Path,
) -> None:
    root = copy_data(tmp_path)
    with pytest.raises(LookupError):
        do_import(database, _Broken(feeds.FolderMirror(root)), "kev")
    assert rows(database, "select state, error from vuln.feed_import where feed = 'kev'") == [
        ("failed", "the import stopped: LookupError")
    ]
    assert do_import(database, feeds.FolderMirror(root), "kev")["state"] == "done"


def _osv_zip(docs: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in docs.items():
            z.writestr(name, data)
    return buf.getvalue()


def test_the_mirror_job_leaves_out_a_document_it_cannot_unpack(tmp_path: Path) -> None:
    good = json.dumps({"id": "GHSA-2", "modified": "2026-01-01T00:00:00Z"}).encode()
    data = bytearray(_osv_zip({"x/GHSA-1.json": b'{"id": "GHSA-1"}' * 100, "x/GHSA-2.json": good}))
    at = data.find(b"GHSA-1.json") + len("GHSA-1.json") + 5  # the deflated bytes of GHSA-1: its CRC fails
    data[at] ^= 0xFF
    all_zip = tmp_path / "all.zip"
    all_zip.write_bytes(bytes(data))
    files = mirror.osv_files(all_zip)
    names = [n for _, d in files for n in zipfile.ZipFile(io.BytesIO(d)).namelist()]
    assert names == ["GHSA-2.json"]


class _Upstream(mirror.Upstream):
    def client(self) -> feeds.Http:
        return feeds.Http(["osv.invalid"])


def test_a_feed_that_fails_in_an_unexpected_way_does_not_stop_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def broken(*args: object) -> int:
        calls.append("osv")
        raise zipfile.LargeZipFile("unexpected")

    def kev(*args: object) -> int:
        calls.append("kev")
        return 1

    monkeypatch.setattr(mirror, "mirror_osv", broken)
    monkeypatch.setattr(mirror, "mirror_kev", kev)
    up = _Upstream("https://osv.invalid", "https://osv.invalid/kev", "https://osv.invalid/epss")
    results = mirror.run(["osv-pypi", "kev"], mirror.FolderTarget(tmp_path), up)
    assert calls == ["osv", "kev"]
    assert results["kev"] == "ok" and "LargeZipFile" in results["osv-pypi"]


@pytest.mark.skipif(not hasattr(os, "O_NOFOLLOW"), reason="no O_NOFOLLOW here")
def test_a_link_in_a_folder_mirror_is_not_followed(tmp_path: Path) -> None:
    secret = tmp_path / "secret.json"
    secret.write_text('{"vulnerabilities": []}')
    folder = tmp_path / "mirror" / "kev"
    folder.mkdir(parents=True)
    (folder / "kev-link.json").symlink_to(secret)
    (folder / "kev-real.json").write_text('{"vulnerabilities": []}')
    listed = mirror.index(folder, "2026-12-10")
    assert [f.path for f in listed.files] == ["kev-real.json"]
    with pytest.raises(feeds.FeedError):
        feeds.FolderMirror(tmp_path / "mirror").get("kev", "kev-link.json", 1000)
    assert feeds.FolderMirror(tmp_path / "mirror").get("kev", "kev-real.json", 1000) == b'{"vulnerabilities": []}'
    # The writer of the mirror job does not write through a link left at its temporary name.
    (folder / ".kev-new.json.part").symlink_to(secret)
    mirror.FolderTarget(tmp_path / "mirror").write("kev", "kev-new.json", b"new")
    assert secret.read_text() == '{"vulnerabilities": []}' and (folder / "kev-new.json").read_bytes() == b"new"


def test_an_osv_limit_event_ends_its_range(database: str) -> None:  # noqa: F811
    capped = {"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"limit": "5.0"}, {"introduced": "6.0"}]}
    star = {"type": "ECOSYSTEM", "events": [{"introduced": "1.0"}, {"fixed": "1.5"}, {"limit": "*"}]}
    entry = {"package": {"ecosystem": "PyPI", "name": "foo"}, "ranges": [capped, star]}
    found = rows(database, "select introduced, fixed, last_affected from vuln.osv_ranges(%s::jsonb, 'pep440')",
                 json.dumps(entry))  # fmt: skip
    assert found == [(None, "5.0", None), ("1.0", "1.5", None)]

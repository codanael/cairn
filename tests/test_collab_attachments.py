"""Phase 7, step 2: files on an item (roadmap 7.1, section 2.2 of the phase 7 design, ADR 0068, migration 0080).

- A 10 MiB file goes up and comes back with the same SHA-256; one byte more gives 413 (with and without a length).
- A download is always a file: `attachment` with `filename*`, `nosniff`, `default-src 'none'; sandbox`, CORP
  `same-origin`, `private, no-store`. An HTML file comes back so, typed `text/plain`; the client's type is ignored.
- Programs and scripts (MZ, ELF, Mach-O, `#!`) are refused (422), by the API and by the database.
- A reader with a read grant lists and downloads, but gets 403 on upload and removal.
- The 51st file of an item is refused, by the API and by the database; a removed file frees its place.
- A removed file is no longer listed nor downloaded; the job `collab.purge` deletes its bytes after 30 days, its row
  stays. Files are in the delete preview and in collab.history.
- Unit B cannot list, download or remove a file of unit A (404); with read isolation off and the write check on, a
  writer of unit B cannot add nor remove one on an item of unit A (403).
- The log of API calls keeps the upload and the download, never the content.
- The peak memory of an upload stays under 4 times the file.

The estate is the one of tests/test_tenancy_rls.py. The scan hook is in tests/test_collab_scan.py.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import hashlib
import json
import os
import tracemalloc
import uuid
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import quote

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool"):
        pytest.importorskip(_module)

import psycopg
from fastapi import FastAPI
from starlette.types import Message

from cairn.app import create_app
from cairn.collab import sniff
from cairn.config import ConfigError, Settings
from cairn.jobs.registry import REGISTRY
from test_auth import Answer, Api, FakeIssuer, TestKey, as_dict, call, oidc
from test_tenancy_rls import Estate, _new_database, build, token

ADMIN = {"X-Actor": "olga", "X-Change-Reason": "collab files test"}
MIB = 1024 * 1024
CANARY = b"alphafilecontent"
ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def key() -> TestKey:
    return TestKey.make("collab-files-key-1")


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    yield _new_database(postgres, "collab_files")


def ok(reply: Answer, code: int = 200) -> dict[str, object]:
    assert reply.status == code, (reply.status, reply.body)
    return as_dict(reply.body)


@dataclass(frozen=True)
class Raw:
    """An answer with its raw body (a file is not JSON)."""

    status: int
    headers: dict[str, str]
    body: bytes

    def json(self) -> dict[str, object]:
        return as_dict(json.loads(self.body))


Send = Callable[..., Awaitable[Raw]]


async def send(
    app: FastAPI,
    method: str,
    path: str,
    *,
    token: str | None = None,
    body: bytes = b"",
    chunk: int = 64 * 1024,
    declare_length: bool = True,
    content_type: str = "application/octet-stream",
    headers: dict[str, str] | None = None,
) -> Raw:
    """One call with a raw body, sent in slices of `chunk` bytes (as a server reads a large upload)."""
    head = [(b"content-type", content_type.encode())]
    if declare_length:
        head.append((b"content-length", str(len(body)).encode()))
    if token is not None:
        head.append((b"authorization", f"Bearer {token}".encode()))
    head += [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    path, _, query = path.partition("?")
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "scheme": "http",
        "query_string": query.encode(),
        "headers": head,
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 80),
        "app": app,
    }
    view = memoryview(body)
    at = 0
    sent: list[Message] = []

    async def receive() -> Message:
        nonlocal at
        part = bytes(view[at : at + chunk])
        at += len(part)
        return {"type": "http.request", "body": part, "more_body": at < len(view)}

    async def reply(message: Message) -> None:
        sent.append(message)

    await app(scope, receive, reply)
    start = next(m for m in sent if m["type"] == "http.response.start")
    data = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    found = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in start["headers"]}
    return Raw(int(start["status"]), found, data)


def run_files[T](
    settings: Settings, scenario: Callable[[Api, Send], Awaitable[T]], issuer: FakeIssuer | None = None
) -> T:
    """Like test_auth.run, with a second way to call: `raw` sends bytes and gives the raw answer."""
    app = create_app(settings, None, http_get=(issuer or FakeIssuer([])).get)

    async def go() -> T:
        async with app.router.lifespan_context(app):

            async def api(method: str, path: str, **kwargs: object) -> Answer:
                return await call(app, method, path, **kwargs)  # type: ignore[arg-type]

            async def raw(method: str, path: str, **kwargs: object) -> Raw:
                return await send(app, method, path, **kwargs)  # type: ignore[arg-type]

            return await scenario(api, raw)

    return asyncio.run(go())


def scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
    return None if row is None else row[0]


def upload_path(ci: str, name: str) -> str:
    return f"/cis/{ci}/attachments?name={quote(name, safe='')}"


def _rita(url: str, e: Estate) -> None:
    """Rita (rssi, read-only) with a read grant on Alpha Retail."""

    async def scenario(api: Api, _raw: Send) -> None:
        rita = ok(
            await api(
                "POST",
                "/people",
                body={"name": "Rita Reader", "organization_id": e.retail, "keycloak_subject": "sub-rita"},
                headers=ADMIN,
            ),
            201,
        )
        body = {"organization_id": e.retail, "level": "read", "party_id": rita["id"]}
        ok(await api("POST", "/grants", body=body, headers=ADMIN), 201)

    run_files(Settings(database_url=url), scenario)


# --- Without a database ----------------------------------------------------------------------------------------------


def test_the_type_comes_from_the_first_bytes() -> None:
    assert sniff.media_type(b"%PDF-1.7\n...") == "application/pdf"
    assert sniff.media_type(b"\x89PNG\r\n\x1a\n\x00\x00") == "image/png"
    assert sniff.media_type(b"\xff\xd8\xff\xe0\x00\x10JFIF") == "image/jpeg"
    assert sniff.media_type(b"GIF89a\x01\x00") == "image/gif"
    assert sniff.media_type(b"PK\x03\x04\x14\x00") == "application/zip"
    assert sniff.media_type("<html><script>alert(1)</script></html> été".encode()) == "text/plain"
    assert sniff.media_type(b"<svg onload='x'/>") == "text/plain"
    assert sniff.media_type(b"text with a \x00 NUL") == "application/octet-stream"
    assert sniff.media_type(b"\xc3\x28 broken UTF-8") == "application/octet-stream"
    # A character cut between two slices of the check is still valid text.
    text = ("a" * (64 * 1024 - 1) + "é" * 10).encode()
    assert sniff.media_type(text) == "text/plain"
    assert sniff.media_type(bytearray(text)) == "text/plain"
    for program in (b"MZ\x90\x00", b"\x7fELF\x02\x01", b"#!/bin/sh\n", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe"):
        assert sniff.is_executable(program), program
    assert not sniff.is_executable(b"%PDF-") and not sniff.is_executable(b"M")


def test_the_limit_of_a_file_may_only_be_lowered() -> None:
    env = {"CAIRN_DATABASE_URL": "postgresql://db/cairn"}
    assert Settings.from_env(env).attachment_max_bytes == 10 * MIB
    assert Settings.from_env({**env, "CAIRN_ATTACHMENT_MAX_BYTES": "1000"}).attachment_max_bytes == 1000
    with pytest.raises(ConfigError, match="CAIRN_ATTACHMENT_MAX_BYTES"):
        Settings.from_env({**env, "CAIRN_ATTACHMENT_MAX_BYTES": str(10 * MIB + 1)})
    with pytest.raises(ConfigError, match="CAIRN_CLAMD_ADDRESS"):
        Settings.from_env({**env, "CAIRN_CLAMD_ADDRESS": "clamav"})
    found = Settings.from_env({**env, "CAIRN_CLAMD_ADDRESS": "clamav.cairn.svc:3310"})
    assert found.clamd_address == "clamav.cairn.svc:3310" and found.clamd_timeout_ms == 30_000


def test_the_job_is_registered_and_the_upload_is_for_writers_only() -> None:
    import cairn.collab.jobs  # noqa: F401  (registers the job kind collab.purge)
    from cairn.jobs import worker

    assert "collab.purge" in REGISTRY.kinds() and "cairn.collab.jobs" in worker.HANDLER_MODULES
    doc = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))
    post = doc["paths"]["/cis/{ci_id}/attachments"]["post"]
    assert "x-cairn-notes" not in post and "application/octet-stream" in post["requestBody"]["content"]
    assert "x-cairn-notes" not in doc["paths"]["/attachments/{attachment_id}"]["delete"]
    assert [p["name"] for p in doc["paths"]["/attachments/content"]["get"]["parameters"]] == ["id"]


# --- With a database -------------------------------------------------------------------------------------------------


def test_a_10_mib_file_comes_back_the_same_and_one_byte_more_is_413(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")
    big = os.urandom(10 * MIB)

    async def scenario(api: Api, raw: Send) -> None:
        added = (await raw("POST", upload_path(e.alpha_app, "disk image.bin"), token=alma, body=big)).json()
        assert added["size_bytes"] == 10 * MIB and added["sha256"] == hashlib.sha256(big).hexdigest()
        assert added["media_type"] == "application/octet-stream" and added["scan_state"] == "not_scanned"
        assert added["created_by"] == "alma" and added["file_name"] == "disk image.bin"
        back = await raw("GET", f"/attachments/content?id={added['id']}", token=alma)
        assert back.status == 200 and hashlib.sha256(back.body).hexdigest() == added["sha256"]
        assert back.headers["content-disposition"] == "attachment; filename*=UTF-8''disk%20image.bin"
        listed = ok(await api("GET", f"/cis/{e.alpha_app}/attachments", token=alma))
        assert listed["max_files"] == 50 and listed["max_bytes"] == 10 * MIB
        assert [as_dict(x)["id"] for x in listed["items"]] == [added["id"]]  # type: ignore[attr-defined]

        over = big + b"x"
        for declared in (True, False):
            reply = await raw(
                "POST", upload_path(e.alpha_app, "big.bin"), token=alma, body=over, declare_length=declared
            )
            assert reply.status == 413, (declared, reply.status, reply.body[:200])
        # Under a lower limit of the deployment, the same file is refused too (see run_files with replace below).

    run_files(oidc(database), scenario, FakeIssuer([key]))
    assert scalar(database, "select count(*) from collab.attachment") == 1
    assert scalar(database, "select octet_length(data) from collab.attachment_blob") == 10 * MIB
    assert scalar(database, "select attstorage from pg_attribute where attrelid = 'collab.attachment_blob'::regclass "
                            "and attname = 'data'") == "e"  # fmt: skip

    async def lower(api: Api, raw: Send) -> None:
        reply = await raw("POST", upload_path(e.alpha_app, "small.bin"), token=alma, body=b"y" * 1001)
        assert reply.status == 413
        assert (await raw("POST", upload_path(e.alpha_app, "small.txt"), token=alma, body=b"y" * 1000)).status == 201

    run_files(replace(oidc(database), attachment_max_bytes=1000), lower, FakeIssuer([key]))


def test_an_html_file_comes_back_as_an_attachment_that_cannot_run(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")
    page = b"<html><body><script>alert(document.cookie)</script></body></html>"

    async def scenario(api: Api, raw: Send) -> None:
        added = (
            await raw(
                "POST", upload_path(e.alpha_app, "évier <x>.html"), token=alma, body=page, content_type="text/html"
            )
        ).json()
        assert added["media_type"] == "text/plain" and added["file_name"] == "évier <x>.html"
        back = await raw("GET", f"/attachments/content?id={added['id']}", token=alma)
        assert back.status == 200 and back.body == page
        assert back.headers["content-disposition"] == "attachment; filename*=UTF-8''%C3%A9vier%20%3Cx%3E.html"
        assert back.headers["content-type"].startswith("text/plain")
        assert back.headers["x-content-type-options"] == "nosniff"
        assert back.headers["content-security-policy"] == "default-src 'none'; sandbox"
        assert back.headers["cross-origin-resource-policy"] == "same-origin"
        assert back.headers["cache-control"] == "private, no-store"
        png = (await raw("POST", upload_path(e.alpha_app, "a.png"), token=alma, body=b"\x89PNG\r\n\x1a\nxx")).json()
        img = await raw("GET", f"/attachments/content?id={png['id']}", token=alma)
        assert img.headers["content-type"] == "image/png" and img.headers["content-disposition"].startswith(
            "attachment;"
        )
        # The type stored is ours: a client type on a PDF is ignored, and a stored row with another type is sent as
        # application/octet-stream only if it is not in our list (the database refuses others anyway).
        pdf = (
            await raw(
                "POST", upload_path(e.alpha_app, "r.pdf"), token=alma, body=b"%PDF-1.4 x", content_type="text/html"
            )
        ).json()
        assert pdf["media_type"] == "application/pdf"

    run_files(oidc(database), scenario, FakeIssuer([key]))


def test_programs_bad_names_and_empty_files_are_refused(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")

    async def scenario(api: Api, raw: Send) -> None:
        for program in (b"\x7fELF\x02\x01\x01\x00" + b"\x00" * 64, b"MZ\x90\x00rest", b"#!/bin/sh\nrm -rf /\n",
                        b"\xcf\xfa\xed\xfe\x07\x00"):  # fmt: skip
            reply = await raw("POST", upload_path(e.alpha_app, "tool.pdf"), token=alma, body=program)
            assert reply.status == 422 and "programs and scripts" in reply.json()["detail"], reply.body  # type: ignore[operator]
        for name in ("../etc/passwd", "a\\b", "gnp\u202e.exe", "tab\there", " ", "..", "x" * 256):
            reply = await raw("POST", upload_path(e.alpha_app, name), token=alma, body=b"hello")
            assert reply.status == 422, (name, reply.status)
        assert (await raw("POST", upload_path(e.alpha_app, "empty.txt"), token=alma, body=b"")).status == 422
        listed = ok(await api("GET", f"/cis/{e.alpha_app}/attachments", token=alma))
        assert listed["items"] == []

    run_files(oidc(database), scenario, FakeIssuer([key]))
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('olga', 'direct')")
        for name, data in (("elf", b"\x7fELF\x02"), ("ok/../x", b"hi"), ("bom\ufeff", b"hi")):
            with pytest.raises(psycopg.Error) as caught, conn.transaction():
                conn.execute(
                    b"select collab.add_attachment(%s, %s, 'text/plain', 'not_scanned', %s, %s)",
                    (e.alpha_app, name, hashlib.sha256(data).hexdigest(), data),
                )
            assert caught.value.sqlstate in ("CMD01", "23514"), (name, caught.value)
        # The SHA-256 and the size are checked against the bytes.
        with pytest.raises(psycopg.Error) as caught, conn.transaction():
            conn.execute(
                b"select collab.add_attachment(%s, 'a.txt', 'text/plain', 'not_scanned', %s, 'hi')",
                (e.alpha_app, "0" * 64),
            )
        assert caught.value.sqlstate == "CMD01" and "changed on the way" in str(caught.value)
        # A file holds at most 10 MiB, also in the database; a type outside our list is refused.
        with pytest.raises(psycopg.Error), conn.transaction():
            data = b"z" * (10 * MIB + 1)
            conn.execute(
                b"select collab.add_attachment(%s, 'a.bin', 'application/octet-stream', 'not_scanned', %s, %s)",
                (e.alpha_app, hashlib.sha256(data).hexdigest(), data),
            )
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute(
                b"select collab.add_attachment(%s, 'a.htm', 'text/html', 'not_scanned', %s, 'hi')",
                (e.alpha_app, hashlib.sha256(b"hi").hexdigest()),
            )
        # The bytes never change, and are added with their file only.
        row = conn.execute(
            b"select collab.add_attachment(%s, 'a.txt', 'text/plain', 'clean', %s, 'hi')",
            (e.alpha_app, hashlib.sha256(b"hi").hexdigest()),
        ).fetchone()
        assert row is not None
        with pytest.raises(psycopg.Error) as caught, conn.transaction():
            conn.execute(b"update collab.attachment_blob set data = 'ho'")
        assert caught.value.sqlstate == "CMD01"
        conn.commit()
        conn.execute(b"select cmdb.begin_change('olga', 'again')")
        with pytest.raises(psycopg.Error) as caught, conn.transaction():
            conn.execute(b"delete from collab.attachment_blob")
            conn.execute(b"insert into collab.attachment_blob values (%s, 'hi')", (row[0]["id"],))
        assert caught.value.sqlstate == "CMD01"
        with pytest.raises(psycopg.Error), conn.transaction():
            conn.execute(b"update collab.attachment set file_name = 'b.txt'")
        with pytest.raises(psycopg.Error), conn.transaction():
            conn.execute(b"delete from collab.attachment")


def test_a_reader_lists_and_downloads_but_cannot_add_or_remove(database: str, key: TestKey) -> None:
    e = build(database)
    _rita(database, e)
    alma = token(key, "alma", "product-owner")
    rita = token(key, "rita", "rssi")

    async def scenario(api: Api, raw: Send) -> None:
        added = (await raw("POST", upload_path(e.alpha_app, "plan.txt"), token=alma, body=b"the plan")).json()
        refused = await raw("POST", upload_path(e.alpha_app, "mine.txt"), token=rita, body=b"from a reader")
        assert refused.status == 403, refused.body
        assert (await api("DELETE", f"/attachments/{added['id']}", token=rita)).status == 403
        listed = ok(await api("GET", f"/cis/{e.alpha_app}/attachments", token=rita))
        assert [as_dict(x)["file_name"] for x in listed["items"]] == ["plan.txt"]  # type: ignore[attr-defined]
        back = await raw("GET", f"/attachments/content?id={added['id']}", token=rita)
        assert back.status == 200 and back.body == b"the plan"

    run_files(oidc(database), scenario, FakeIssuer([key]))
    assert scalar(database, "select count(*) from collab.attachment") == 1


def test_the_51st_file_of_an_item_is_refused(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")
    with psycopg.connect(database) as conn:
        conn.execute(b"select cmdb.begin_change('seed', 'many files')")
        for n in range(49):
            data = f"file {n}".encode()
            conn.execute(
                b"select collab.add_attachment(%s, %s, 'text/plain', 'not_scanned', %s, %s)",
                (e.alpha_app, f"f{n}.txt", hashlib.sha256(data).hexdigest(), data),
            )

    async def scenario(api: Api, raw: Send) -> None:
        fiftieth = await raw("POST", upload_path(e.alpha_app, "f49.txt"), token=alma, body=b"fifty")
        assert fiftieth.status == 201, fiftieth.body
        refused = await raw("POST", upload_path(e.alpha_app, "f50.txt"), token=alma, body=b"fifty one")
        assert refused.status == 422 and "at most 50 files" in refused.json()["detail"]  # type: ignore[operator]
        # Another item has its own 50.
        assert (await raw("POST", upload_path(e.alpha_app2, "f.txt"), token=alma, body=b"x")).status == 201
        # A removed file frees its place.
        assert (await api("DELETE", f"/attachments/{fiftieth.json()['id']}", token=alma)).status == 204
        again = await raw("POST", upload_path(e.alpha_app, "f50.txt"), token=alma, body=b"fifty one")
        assert again.status == 201, again.body

    run_files(oidc(database), scenario, FakeIssuer([key]))
    assert scalar(database, "select count(*) from collab.attachment where ci_id = %s and removed_at is null",
                  e.alpha_app) == 50  # fmt: skip


def test_a_removed_file_goes_away_and_its_bytes_are_purged_after_30_days(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")
    ids: dict[str, str] = {}

    async def scenario(api: Api, raw: Send) -> None:
        for name in ("old.txt", "recent.txt", "kept.txt"):
            ids[name] = str((await raw("POST", upload_path(e.alpha_app, name), token=alma, body=CANARY)).json()["id"])
        preview = ok(await api("GET", f"/cis/{e.alpha_app}/delete-preview", token=alma))
        assert {"code": "files", "label": "Files", "count": 3} in preview["effects"]  # type: ignore[operator]
        for name in ("old.txt", "recent.txt"):
            assert (await api("DELETE", f"/attachments/{ids[name]}", token=alma)).status == 204
        assert (await api("DELETE", f"/attachments/{ids['old.txt']}", token=alma)).status == 404
        assert (await raw("GET", f"/attachments/content?id={ids['old.txt']}", token=alma)).status == 404
        listed = ok(await api("GET", f"/cis/{e.alpha_app}/attachments", token=alma))
        assert [as_dict(x)["file_name"] for x in listed["items"]] == ["kept.txt"]  # type: ignore[attr-defined]

    run_files(oidc(database), scenario, FakeIssuer([key]))
    with psycopg.connect(database) as conn:
        history = conn.execute(
            b"select ref, op, actor from collab.history where kind = 'attachment' order by id"
        ).fetchall()
        assert [(r[1], r[2]) for r in history] == [("insert", "alma")] * 3 + [("delete", "alma")] * 2
        assert conn.execute(
            b"select removed_by from collab.attachment where id = %s", (ids["old.txt"],)
        ).fetchone() == ("alma",)
        conn.execute(b"alter table collab.attachment disable trigger user")
        conn.execute(b"update collab.attachment set removed_at = now() - interval '31 days' where id = %s",
                     (ids["old.txt"],))  # fmt: skip
        conn.execute(b"alter table collab.attachment enable trigger user")
        conn.commit()
        schedule = conn.execute(
            b"select kind, payload, cron from jobs.job_schedule where name = 'collab_purge'"
        ).fetchone()
    assert schedule == ("collab.purge", {"days": 30}, "45 3 * * *")
    assert scalar(database, "select collab.purge(30)") == {"purged": 1}
    assert scalar(database, "select collab.purge(30)") == {"purged": 0}
    left = scalar(database, "select array_agg(a.id::text order by a.file_name) from collab.attachment a "
                            "join collab.attachment_blob b on b.attachment_id = a.id")  # fmt: skip
    assert left == [ids["kept.txt"], ids["recent.txt"]]
    assert scalar(database, "select count(*) from collab.attachment") == 3  # the rows stay, as history


def test_the_purge_job_runs_through_its_handler(database: str) -> None:
    import cairn.collab.jobs as jobs

    class Ctx:
        def __init__(self) -> None:
            import logging

            self.log = logging.getLogger("test")

        async def fetch(self, name: str, sql: str, params: dict[str, object]) -> object:
            async with await psycopg.AsyncConnection.connect(database) as conn:
                row = await (await conn.execute(sql.encode(), params)).fetchone()
                return None if row is None else row[0]

    assert asyncio.run(jobs.purge(Ctx(), {"days": 30})) == {"purged": 0}  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="days"):
        asyncio.run(jobs.purge(Ctx(), {"days": 0}))  # type: ignore[arg-type]


def test_the_log_of_api_calls_keeps_the_upload_and_the_download_never_the_content(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")

    async def scenario(api: Api, raw: Send) -> None:
        added = (await raw("POST", upload_path(e.alpha_app, "secret.txt"), token=alma, body=CANARY)).json()
        assert (await raw("GET", f"/attachments/content?id={added['id']}", token=alma)).status == 200
        assert (await api("GET", f"/cis/{e.alpha_app}/attachments", token=alma)).status == 200

    run_files(oidc(database), scenario, FakeIssuer([key]))
    with psycopg.connect(database) as conn:
        rows = conn.execute(
            b"select method, route, status, to_jsonb(c)::text from audit.api_call c order by id"
        ).fetchall()
    calls = [(r[0], r[1], r[2]) for r in rows]
    assert ("POST", "/cis/{ci_id}/attachments", 201) in calls
    assert ("GET", "/attachments/content", 200) in calls
    assert ("GET", "/cis/{ci_id}/attachments", 200) not in calls  # a list is a plain read
    assert not any(CANARY.decode() in r[3] or "secret.txt" in r[3] for r in rows)


def test_the_log_of_a_download_names_the_file_and_its_item(database: str, key: TestKey) -> None:
    # Review of step 2: the id is in the query string, which the log never keeps, so a download was logged with no file
    # and no item. The handler now adds both ids (`refer_in_api_log`), and the filter on an item finds the download.
    e = build(database)
    alma = token(key, "alma", "product-owner")
    missing = uuid.uuid4()
    added: dict[str, str] = {}

    async def scenario(api: Api, raw: Send) -> None:
        added.update((await raw("POST", upload_path(e.alpha_app, "secret.txt"), token=alma, body=CANARY)).json())
        assert (await raw("GET", f"/attachments/content?id={added['id']}", token=alma)).status == 200
        assert (await raw("GET", f"/attachments/content?id={missing}", token=alma)).status == 404

    run_files(oidc(database), scenario, FakeIssuer([key]))
    with psycopg.connect(database) as conn:
        rows = conn.execute(
            b"select status, path_params from audit.api_call where route = '/attachments/content' order by id"
        ).fetchall()
        by_item = conn.execute(
            b"select count(*) from audit.api_call c where route = '/attachments/content'"
            b" and c.path_params ? 'ci_id' and lower(c.path_params ->> 'ci_id') = lower(%s::text)",
            (str(e.alpha_app),),
        ).fetchone()
    assert rows == [
        (200, {"attachment_id": added["id"], "ci_id": str(e.alpha_app)}),
        (404, {"attachment_id": str(missing)}),  # no row read: no item, and nothing of another unit
    ]
    assert by_item == (1,)


def test_unit_b_cannot_list_download_or_remove_a_file_of_unit_a(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")
    zelda = token(key, "zelda", "product-owner")

    async def scenario(api: Api, raw: Send) -> None:
        added = (await raw("POST", upload_path(e.alpha_app, "alpha.txt"), token=alma, body=CANARY)).json()
        theirs = (await raw("POST", upload_path(e.zeta_app, "zeta.txt"), token=zelda, body=b"zeta")).json()
        for method, path in (
            ("GET", f"/cis/{e.alpha_app}/attachments"),
            ("GET", f"/attachments/content?id={added['id']}"),
            ("DELETE", f"/attachments/{added['id']}"),
        ):
            reply = await raw(method, path, token=zelda)
            assert reply.status == 404, (method, path, reply.status)
            assert CANARY not in reply.body and b"alpha" not in reply.body
        upload = await raw("POST", upload_path(e.alpha_app, "from-b.txt"), token=zelda, body=b"b")
        assert upload.status == 404, upload.body
        assert (await raw("GET", f"/attachments/content?id={theirs['id']}", token=alma)).status == 404
        back = await raw("GET", f"/attachments/content?id={added['id']}", token=alma)
        assert back.status == 200 and back.body == CANARY

    run_files(oidc(database), scenario, FakeIssuer([key]))
    with psycopg.connect(database) as conn:
        conn.execute(
            b"select cmdb.begin_change('alma', null, null, null, 'api', 'sub-alma', %s::text[])", (["product-owner"],)
        )
        assert conn.execute(b"select count(*) from collab.attachment_blob").fetchone() == (1,)
        assert conn.execute(b"select collab.attachments_json(%s)", (e.zeta_app,)).fetchone() == (None,)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute(b"delete from collab.attachment_blob")


def test_with_read_isolation_off_a_writer_of_unit_b_cannot_change_the_files_of_unit_a(
    database: str, key: TestKey
) -> None:
    e = build(database, isolated=False)
    alma = token(key, "alma", "product-owner")
    zelda = token(key, "zelda", "product-owner")

    async def setup(api: Api, _raw: Send) -> None:
        ok(await api("PUT", "/write-scope", body={"checked": True}, headers=ADMIN))

    run_files(Settings(database_url=database), setup)
    _rita(database, e)
    rita = token(key, "rita", "rssi")

    async def scenario(api: Api, raw: Send) -> None:
        added = (await raw("POST", upload_path(e.alpha_app, "alpha.txt"), token=alma, body=b"a")).json()
        # Every unit reads every item: zelda sees and downloads the file of unit A...
        assert (await raw("GET", f"/attachments/content?id={added['id']}", token=zelda)).status == 200
        # ...but neither adds nor removes there.
        refused = await raw("POST", upload_path(e.alpha_app, "from-b.txt"), token=zelda, body=b"b")
        assert refused.status == 403, refused.body
        assert (await api("DELETE", f"/attachments/{added['id']}", token=zelda)).status == 403
        assert (await raw("POST", upload_path(e.zeta_app, "zeta.txt"), token=zelda, body=b"z")).status == 201
        # A reader with a read grant on unit A adds no file there either (files stay with writers).
        reader = await raw("POST", upload_path(e.alpha_app, "rita.txt"), token=rita, body=b"r")
        assert reader.status == 403, reader.body

    run_files(oidc(database), scenario, FakeIssuer([key]))
    assert scalar(database, "select count(*) from collab.attachment where removed_at is null") == 2


def test_the_peak_memory_of_an_upload_stays_under_4_times_the_file(database: str, key: TestKey) -> None:
    e = build(database)
    alma = token(key, "alma", "product-owner")
    size = 8 * MIB
    data = os.urandom(size)
    # tracemalloc counts the memory of Python objects only: not the buffers of libpq nor of the C side of psycopg.
    # A check on the memory of the process (RSS) was left out on purpose: Linux gives only its peak over the whole
    # life of the process (ru_maxrss, VmHWM), which earlier tests set, so it cannot measure one upload and would be
    # flaky. The bytes of a file are Python objects (body, bytes for the query), so this still sees the copies.

    async def scenario(api: Api, raw: Send) -> int:
        warm = await raw("POST", upload_path(e.alpha_app, "warm.bin"), token=alma, body=b"warm up")
        assert warm.status == 201
        tracemalloc.start()
        try:
            before, _ = tracemalloc.get_traced_memory()
            reply = await raw("POST", upload_path(e.alpha_app, "big.bin"), token=alma, body=data)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        assert reply.status == 201, reply.body[:200]
        return peak - before

    used = run_files(oidc(database), scenario, FakeIssuer([key]))
    assert used < 4 * size, f"an upload of {size:,} bytes took {used:,} bytes at its peak"

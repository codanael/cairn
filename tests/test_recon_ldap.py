"""Reconciliation, step 10: the LDAP connector (roadmap 4.5, part 2, ADR 0040).

The test directory is the mock server of ldap3 (`MOCK_SYNC`): no network, a real bind with a password and real paged
searches. TLS and StartTLS are checked against a small TLS server on this machine.

- The connector reads people, teams and memberships (`member`, `uniqueMember`, `memberUid`), keyed by `entryUUID` or
  `objectGUID`, in pages; a manager is the key of the manager's person record; a disabled Active Directory account is
  inactive.
- As the job `recon.collect`: people, teams and memberships are created through the party module; a person removed
  from the directory is deactivated after the grace of the source, never deleted.
- A team that holds a grant keeps its members: the change is a record error (owner question 7).
- No personal data (name, user name, email, DN, password) in logs, spans or job results.
- TLS is checked (CA file and host name), for ldaps:// and StartTLS; no referral is followed.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import asyncio
import json
import logging
import shutil
import socket
import ssl
import subprocess
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from conftest import Postgres, in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "psycopg_pool", "ldap3"):
        pytest.importorskip(_module)

import ldap3  # type: ignore[import-untyped]
import psycopg
from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from psycopg_pool import AsyncConnectionPool

import cairn.recon.jobs  # noqa: F401  (registers the job kinds of the recon module)
from cairn import migrate
from cairn.config import Settings
from cairn.jobs import worker
from cairn.jobs.api import REGISTRY
from cairn.recon import collect, ldap
from cairn.recon.sdk import Config, Record
from cairn.telemetry import Telemetry
from test_auth import Api, as_dict, run
from test_recon_match import new_org, ok

ACTOR = {"X-Actor": "ada", "X-Change-Reason": "recon ldap test"}
BIND_DN = "cn=cairn-reader,ou=services,dc=example,dc=org"
PASSWORD = "bind-pw-canary-51c2"  # noqa: S105 (a made-up password)


def uid(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


def person(n: int, user: str, name: str, unit: str = "staff", **extra: object) -> tuple[str, dict[str, object]]:
    attrs: dict[str, object] = {"objectClass": ["top", "person", "inetOrgPerson"], "uid": user, "cn": name,
                                "sn": name.split()[-1], "mail": f"{user}@example.org", "entryUUID": uid(n).upper(),
                                **extra}  # fmt: skip
    return f"uid={user},ou={unit},ou=people,dc=example,dc=org", attrs


ALICE = person(1, "aable", "Alice Able", "health", departmentNumber="Cardiology")
BOB = person(2, "bboss", "Bob Boss")
CAROL = person(3, "ccole", "Carol Cole", manager="UID=bboss, OU=Staff,ou=people,dc=example,dc=org")
NOKEY = ("uid=nokey,ou=staff,ou=people,dc=example,dc=org",
         {"objectClass": ["inetOrgPerson"], "uid": "nokey", "cn": "No Key", "sn": "Key"})  # fmt: skip
OPS = ("cn=ops,ou=groups,dc=example,dc=org",
       {"objectClass": ["groupOfNames"], "cn": "Ops", "entryUUID": uid(101),
        "member": [ALICE[0], BOB[0], "cn=dev,ou=groups,dc=example,dc=org", "uid=ghost,dc=example,dc=org"]})  # fmt: skip
DEV = ("cn=dev,ou=groups,dc=example,dc=org",
       {"objectClass": ["groupOfUniqueNames"], "cn": "Dev", "entryUUID": uid(102),
        "uniqueMember": [f"{CAROL[0]}#'0101'B"]})  # fmt: skip
POSIX = ("cn=unix,ou=groups,dc=example,dc=org",
         {"objectClass": ["posixGroup"], "cn": "Unix", "entryUUID": uid(103),
          "memberUid": ["AABLE", "nobody"]})  # fmt: skip
PERSONAL = ("Alice", "Able", "aable", "bboss", "Carol", "example.org", "Cardiology", "uid=", PASSWORD)


def directory() -> dict[str, dict[str, object]]:
    return dict([ALICE, BOB, CAROL, NOKEY, OPS, DEV, POSIX])


SETTINGS: dict[str, object] = {"url": "ldaps://dir.example.org", "base_dn": "dc=example,dc=org", "bind_dn": BIND_DN,
                               "page_size": 2}  # fmt: skip


def mock(entries: dict[str, dict[str, object]], searches: list[str] | None = None) -> Callable[..., Any]:
    """A connection factory: the real `make_connection` with ldap3's mock server, filled with `entries`."""

    def make(settings: ldap.Settings, password: str | None) -> Any:
        conn = ldap.make_connection(settings, password, strategy=ldap3.MOCK_SYNC)
        conn.strategy.add_entry(BIND_DN, {"objectClass": ["person"], "sn": "reader", "userPassword": PASSWORD})
        for dn, attrs in entries.items():
            conn.strategy.add_entry(dn, attrs)
        if searches is not None:
            search = conn.search

            def counted(*args: object, **kwargs: object) -> object:
                searches.append(str(args[1]))
                return search(*args, **kwargs)

            conn.search = counted
        return conn

    return make


def collect_records(entries: dict[str, dict[str, object]], searches: list[str] | None = None,
                    **extra: object) -> list[Record]:  # fmt: skip
    config = Config(source="dir", settings={**SETTINGS, **extra}, secret=PASSWORD)
    return list(ldap.LdapConnector(mock(entries, searches)).collect(config))


def by_key(records: list[Record]) -> dict[tuple[str, str], Record]:
    return {(r.type, r.key): r for r in records}


# --- The connector against the mock directory, without a database -----------------------------------------------------


def test_the_connector_reads_people_teams_and_memberships_in_pages(caplog: pytest.LogCaptureFixture) -> None:
    searches: list[str] = []
    with caplog.at_level(logging.DEBUG):
        records = collect_records(directory(), searches)
    found = by_key(records)
    assert ldap.LdapConnector.record_types == ("person", "team", "membership")
    assert ldap.LdapConnector.mapping == ()

    # The key is the entryUUID, in lower case; the payload uses the party field names.
    assert found[("person", uid(1))].payload == {
        "name": "Alice Able", "username": "aable", "email": "aable@example.org", "department": "Cardiology",
        "ou": "people/health",
    }  # fmt: skip
    # The manager is the key of the manager's person record (DNs compared without case and spaces).
    assert found[("person", uid(3))].payload["manager"] == uid(2)
    assert "active" not in found[("person", uid(2))].payload
    # An entry without a key is left out.
    assert {k for t, k in found if t == "person"} == {uid(1), uid(2), uid(3)}

    assert found[("team", uid(101))].payload == {"name": "Ops", "ou": "groups"}
    members = {k for t, k in found if t == "membership"}
    # member (a nested group and an unknown DN are left out), uniqueMember (with a bit string), memberUid (any case).
    assert members == {f"{uid(101)}/{uid(1)}", f"{uid(101)}/{uid(2)}", f"{uid(102)}/{uid(3)}",
                       f"{uid(103)}/{uid(1)}"}  # fmt: skip
    assert found[("membership", f"{uid(101)}/{uid(1)}")].payload == {"team": uid(101), "person": uid(1),
                                                                     "role": "member"}  # fmt: skip
    # People before teams, teams before their memberships.
    types = [r.type for r in records]
    assert types.index("team") > max(i for i, t in enumerate(types) if t == "person")

    # Paged searches: 4 people in pages of 2 is 2 or 3 calls; the 3 groups as many.
    assert len([s for s in searches if "inetOrgPerson" in s]) >= 2
    # The log holds counts only.
    logged = " ".join(r.getMessage() + json.dumps(r.__dict__, default=str) for r in caplog.records)
    assert "ldap directory read" in logged
    for word in PERSONAL:
        assert word not in logged, word


def test_active_directory_keys_by_object_guid_and_a_disabled_account_is_inactive() -> None:
    guids = [uuid.uuid4() for _ in range(3)]
    entries: dict[str, dict[str, object]] = {
        "CN=Dana Doe,OU=Staff,DC=corp,DC=example": {
            "objectClass": ["user"], "objectCategory": "person", "sAMAccountName": "ddoe", "displayName": "Dana Doe",
            "cn": "Dana Doe", "mail": "ddoe@corp.example", "department": "Finance",
            "objectGUID": guids[0].bytes_le, "userAccountControl": "512"},
        "CN=Eve Ex,OU=Staff,DC=corp,DC=example": {
            "objectClass": ["user"], "objectCategory": "person", "sAMAccountName": "eex", "cn": "Eve Ex",
            "objectGUID": guids[1].bytes_le, "userAccountControl": "514",
            "manager": "CN=Dana Doe,OU=Staff,DC=corp,DC=example"},
        "CN=Finance,OU=Groups,DC=corp,DC=example": {
            "objectClass": ["group"], "cn": "Finance", "objectGUID": guids[2].bytes_le,
            "member": ["CN=Dana Doe,OU=Staff,DC=corp,DC=example", "CN=Eve Ex,OU=Staff,DC=corp,DC=example"]},
    }  # fmt: skip
    found = by_key(collect_records(entries, base_dn="DC=corp,DC=example", directory_type="active_directory"))
    dana, eve = str(guids[0]), str(guids[1])
    assert found[("person", dana)].payload == {"name": "Dana Doe", "username": "ddoe", "email": "ddoe@corp.example",
                                               "department": "Finance", "ou": "Staff", "active": True}  # fmt: skip
    assert found[("person", eve)].payload["active"] is False
    assert found[("person", eve)].payload["name"] == "Eve Ex"  # no displayName: the cn
    assert found[("person", eve)].payload["manager"] == dana
    assert {k for t, k in found if t == "membership"} == {f"{guids[2]}/{dana}", f"{guids[2]}/{eve}"}


def test_attributes_and_filters_come_from_the_settings() -> None:
    entries = directory()
    found = by_key(collect_records(entries, attributes={"name": "sn", "email": "uid"},
                                   people_filter="(uid=aable)", teams_base="ou=groups,dc=example,dc=org"))  # fmt: skip
    assert {k for t, k in found if t == "person"} == {uid(1)}
    assert found[("person", uid(1))].payload["name"] == "Able"
    assert found[("person", uid(1))].payload["email"] == "aable"


def test_a_wrong_password_fails_the_collect_and_names_no_data() -> None:
    config = Config(source="dir", settings=SETTINGS, secret="wrong")  # noqa: S106 (a made-up password)
    with pytest.raises(ldap.LdapError) as failed:
        list(ldap.LdapConnector(mock(directory())).collect(config))
    assert str(failed.value) == "could not bind to the directory (invalidCredentials)"
    with pytest.raises(ValueError, match="secret_name"):
        list(ldap.LdapConnector(mock(directory())).collect(Config(source="dir", settings=SETTINGS)))
    no_bind = {k: v for k, v in SETTINGS.items() if k != "bind_dn"}
    with pytest.raises(ValueError, match="bind_dn") as missing:
        list(ldap.LdapConnector(mock(directory())).collect(Config(source="dir", settings=no_bind, secret=PASSWORD)))
    assert PASSWORD not in str(missing.value)


def test_settings_are_checked() -> None:
    read = ldap.Settings.read
    good = read({"url": "ldaps://dir.example.org", "base_dn": "dc=example,dc=org"})
    assert (good.host, good.port, good.use_ssl, good.start_tls) == ("dir.example.org", 636, True, False)
    plain = read({"url": "ldap://dir.example.org", "base_dn": "dc=example,dc=org"})
    assert (plain.port, plain.use_ssl, plain.start_tls) == (389, False, True)  # StartTLS by default
    assert read({"url": "ldap://127.0.0.1:3890", "base_dn": "dc=x", "start_tls": False}).tls is False
    assert read({"url": "ldaps://ad.corp", "base_dn": "dc=corp", "directory_type": "active_directory"}).key_attribute \
        == "objectGUID"  # fmt: skip
    base = {"url": "ldaps://dir.example.org", "base_dn": "dc=example,dc=org"}
    for bad in ({"base_dn": "dc=x"}, {"url": "https://dir.example.org", "base_dn": "dc=x"},
                {"url": "ldaps://dir.example.org"}, {**base, "base_dn": "not a dn"},
                {**base, "url": "ldap://dir.example.org", "start_tls": False},
                {**base, "url": "ldap://localhost.evil.example", "start_tls": False},
                {**base, "start_tls": True}, {**base, "url": "ldaps://u:p@dir.example.org"},
                {**base, "url": "ldaps://dir.example.org/dc=example,dc=org"},
                {**base, "key_attribute": "cn"}, {**base, "directory_type": "novell"},
                {**base, "attributes": {"name": "cn)(x"}}, {**base, "attributes": {"password": "userPassword"}},
                {**base, "people_filter": "uid=x"}, {**base, "page_size": 0}, {**base, "timeout": "60"}):  # fmt: skip
        with pytest.raises(ValueError, match="setting"):
            read(bad)


def test_the_connection_checks_tls_and_follows_no_referral() -> None:
    settings = ldap.Settings.read({**SETTINGS, "ca_file": None})
    conn = ldap.make_connection(settings, PASSWORD, strategy=ldap3.MOCK_SYNC)
    assert conn.auto_referrals is False and conn.read_only is True
    assert isinstance(conn.server.tls, ldap.CheckedTls)
    context = conn.server.tls.context()
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname is True
    assert PASSWORD not in repr(conn.server.tls)


def test_the_connector_is_registered_for_the_worker() -> None:
    assert "cairn.recon.ldap" in collect.CONNECTOR_MODULES
    assert isinstance(collect.find_connector("ldap"), ldap.LdapConnector)


def test_keys_and_dns() -> None:
    entry = ldap.Entry("cn=x", {"entryuuid": [uid(7).upper().encode()], "objectguid": [b"short"]})
    assert ldap.entry_key(entry, "entryUUID") == uid(7)
    assert ldap.entry_key(entry, "objectGUID") is None
    assert ldap.norm_dn("UID=A , OU=B,dc=Ex") == ldap.norm_dn("uid=a,ou=b,DC=ex")
    assert ldap.ou_path("cn=x,ou=nurses,ou=health,dc=ex") == "health/nurses"
    assert ldap.ou_path("cn=x,dc=ex") is None


# --- TLS against a small server on this machine -----------------------------------------------------------------------


def certificate(tmp_path: Path, name: str, san: str) -> tuple[Path, Path]:
    if shutil.which("openssl") is None:
        if in_project_image():
            pytest.fail("openssl is missing from the check image")
        pytest.skip("openssl not found")
    cert, key = tmp_path / f"{name}.pem", tmp_path / f"{name}.key"
    subprocess.run(  # noqa: S603 (a fixed command)
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", f"/CN={name}",
         "-addext", f"subjectAltName={san}", "-keyout", str(key), "-out", str(cert)],
        check=True, capture_output=True,
    )  # fmt: skip
    return cert, key


START_TLS = b"1.3.6.1.4.1.1466.20037"


class TlsServer:
    """Answers one connection: TLS from the start (ldaps), or a StartTLS answer then TLS. It records whether the TLS
    handshake was done, then closes (the bind of the client fails after it)."""

    def __init__(self, cert: Path, key: Path, start_tls: bool) -> None:
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(cert, key)
        self.start_tls = start_tls
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.handshake = False
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self) -> None:
        conn, _ = self.sock.accept()
        conn.settimeout(5)
        try:
            if self.start_tls:
                data = conn.recv(4096)
                off = 2 + (data[1] & 0x7F if data[1] & 0x80 else 0)
                message_id = data[off : off + 2 + data[off + 1]]
                body = b"\x0a\x01\x00\x04\x00\x04\x00" + bytes([0x8A, len(START_TLS)]) + START_TLS
                op = bytes([0x78, len(body)]) + body
                conn.sendall(bytes([0x30, len(message_id) + len(op)]) + message_id + op)
            with self.context.wrap_socket(conn, server_side=True) as tls:
                self.handshake = True
                tls.recv(4096)
        except OSError, ssl.SSLError, IndexError:
            pass
        finally:
            conn.close()

    def close(self) -> None:
        self.thread.join(5)
        self.sock.close()


def connect_to(url: str, ca: Path | None) -> str:
    """Collect from `url`; the message of the LdapError (the server closes after TLS, so it always fails)."""
    settings = {**SETTINGS, "url": url, "ca_file": str(ca) if ca else None, "timeout": 5}
    with pytest.raises(ldap.LdapError) as failed:
        list(ldap.LdapConnector().collect(Config(source="dir", settings=settings, secret=PASSWORD)))
    assert PASSWORD not in str(failed.value)
    return str(failed.value)


@pytest.mark.parametrize("start_tls", [False, True], ids=["ldaps", "starttls"])
def test_tls_is_checked_with_the_ca_file_and_the_host_name(tmp_path: Path, start_tls: bool) -> None:
    good, good_key = certificate(tmp_path, "good", "IP:127.0.0.1")
    other, other_key = certificate(tmp_path, "other", "DNS:other.example")
    scheme = "ldap" if start_tls else "ldaps"
    step = "start TLS with" if start_tls else "connect to"

    # The CA certificates of the system do not know the certificate: no handshake, nothing sent.
    srv = TlsServer(good, good_key, start_tls)
    assert connect_to(f"{scheme}://127.0.0.1:{srv.port}", None).startswith(f"could not {step} the directory")
    srv.close()
    assert not srv.handshake

    # A certificate of the CA file, but for another host name: refused too.
    srv = TlsServer(other, other_key, start_tls)
    assert connect_to(f"{scheme}://127.0.0.1:{srv.port}", other).startswith(f"could not {step} the directory")
    srv.close()
    assert not srv.handshake

    # The CA file and the host name fit: TLS is up, and the bind is the next step.
    srv = TlsServer(good, good_key, start_tls)
    assert connect_to(f"{scheme}://127.0.0.1:{srv.port}", good).startswith("could not bind to the directory")
    srv.close()
    assert srv.handshake


# --- With the database: the job recon.collect ----------------------------------------------------------------------


@pytest.fixture
def database(postgres: Postgres) -> Iterator[str]:
    name = f"recon_ldap_{time.monotonic_ns()}"
    base = f"postgresql://?host={postgres.socket_dir}"
    with psycopg.connect(f"{base}&dbname=postgres", autocommit=True) as conn:
        conn.execute(f'create database "{name}"'.encode())
    url = f"{base}&dbname={name}"
    assert migrate.migrate(url)
    yield url


@pytest.fixture
def entries(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, dict[str, object]]]:
    """The test directory of the worker's `ldap` connector; change it between runs."""
    monkeypatch.setenv("CAIRN_SECRET_LDAP_BIND", PASSWORD)
    found = directory()
    collect.register_connector("ldap", lambda: ldap.LdapConnector(mock(found)))  # before the built-in one
    yield found
    collect.unregister_connector("ldap")


def rows(url: str, sql: str, *params: object) -> list[tuple[object, ...]]:
    with psycopg.connect(url) as conn:
        return conn.execute(sql.encode(), params).fetchall()


class Seen:
    """Every span and log record of the workers of a test."""

    def __init__(self) -> None:
        self.spans = InMemorySpanExporter()
        self.logs = InMemoryLogRecordExporter()

    def text(self) -> str:
        spans = [json.dumps({"name": s.name, "attrs": dict(s.attributes or {}),
                             "events": [dict(e.attributes or {}) for e in s.events]}, default=str)
                 for s in self.spans.get_finished_spans()]  # fmt: skip
        logs = [json.dumps({"body": r.log_record.body, "attrs": dict(r.log_record.attributes or {})}, default=str)
                for r in self.logs.get_finished_logs()]  # fmt: skip
        return "\n".join(spans + logs)


async def process(url: str, seen: Seen) -> None:
    """Run the queued jobs with a worker whose spans and logs go to `seen`."""
    telemetry = Telemetry.create(Settings(database_url=url, log_level="DEBUG"), span_exporters=[seen.spans],
                                 log_exporters=[seen.logs])  # fmt: skip
    try:
        async with AsyncConnectionPool(url, min_size=1, max_size=4, open=False) as pool:
            w = worker.Worker(pool, telemetry, REGISTRY, "recon-ldap-test-worker")
            while await w.run_once():
                pass
    finally:
        telemetry.shutdown()


async def collect_and_apply(api: Api, url: str, seen: Seen) -> dict[str, object]:
    """Run the job recon.collect of the source dir, approve the run when it waits, and apply it; return the run."""
    with psycopg.connect(url) as conn:
        conn.execute(b"insert into jobs.job (kind, payload, created_by, max_attempts) "
                     b"values ('recon.collect', '{\"source\": \"dir\"}', 'test', 1)")  # fmt: skip
    await process(url, seen)
    result = rows(url, "select result, error from jobs.job where kind = 'recon.collect' order by id desc limit 1")[0]
    assert isinstance(result[0], dict) and result[0]["state"] == "loaded", result
    rid = int(result[0]["run_id"])
    await process(url, seen)
    found = as_dict(ok(await api("GET", f"/sync-runs?run_id={rid}"))["items"][0])  # type: ignore[index]
    if found["state"] == "planned":
        ok(await api("POST", f"/sync-runs/approve?run_id={rid}", headers=ACTOR))
        await process(url, seen)
        found = as_dict(ok(await api("GET", f"/sync-runs?run_id={rid}"))["items"][0])  # type: ignore[index]
    return found


async def ldap_source(api: Api, org: str, **extra: object) -> None:
    config = {"settings": SETTINGS, "secret_name": "ldap-bind"}
    body = {"code": "dir", "label": "Directory", "kind": "connector", "connector": "ldap", "organization_id": org,
            "config": config, "subject": "sub-dir", "stop_missing_pct": None, "stop_min_records_pct": None,
            **extra}  # fmt: skip
    ok(await api("POST", "/sources", body=body, headers=ACTOR), 201)


PEOPLE = """
select p.name, p.username, p.email, p.external_id, p.active, m.name
from party.party p left join party.party m on m.id = p.manager_id
where p.kind = 'person' order by p.name
"""
MEMBERS = """
select t.name, p.name from party.team_member m join party.party t on t.id = m.team_id
join party.party p on p.id = m.person_id order by 1, 2
"""


def test_ac_people_teams_and_memberships_are_created_and_a_removed_person_is_deactivated_after_the_grace(
    database: str, entries: dict[str, dict[str, object]], capsys: pytest.CaptureFixture[str]
) -> None:
    seen = Seen()

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Directory Org")
        await ldap_source(api, org, missing_grace_runs=2)

        done = await collect_and_apply(api, database, seen)
        assert done["state"] == "done", done
        counts = as_dict(done["counts"])
        assert counts["party_created"] == 10 and counts["party_error"] == 0, counts  # 3 people, 3 teams, 4 members
        assert rows(database, PEOPLE) == [
            ("Alice Able", "aable", "aable@example.org", uid(1), True, None),
            ("Bob Boss", "bboss", "bboss@example.org", uid(2), True, None),
            ("Carol Cole", "ccole", "ccole@example.org", uid(3), True, "Bob Boss"),
        ]
        assert rows(database, "select name, external_id, parent_id::text from party.party where kind = 'team' "
                              "order by name") == [("Dev", uid(102), org), ("Ops", uid(101), org),
                                                   ("Unix", uid(103), org)]  # fmt: skip
        assert rows(database, MEMBERS) == [("Dev", "Carol Cole"), ("Ops", "Alice Able"), ("Ops", "Bob Boss"),
                                           ("Unix", "Alice Able")]  # fmt: skip
        # Through the party triggers: history with the change set of the source.
        history = rows(
            database,
            "select distinct c.origin, c.actor from party.history h "
            "join cmdb.change_set c on c.id = h.change_set_id "
            "where h.entity_id in (select id from party.party where kind <> 'organization')",
        )
        assert history == [("sync", "source:dir")]  # fmt: skip

        # Bob leaves the directory (and so the group Ops). Run 2: the grace of the source (2 runs) is not over.
        del entries[BOB[0]]
        done = await collect_and_apply(api, database, seen)
        assert done["state"] == "done", done
        assert rows(database, "select active from party.party where external_id = %s", uid(2)) == [(True,)]
        assert ("Ops", "Bob Boss") in rows(database, MEMBERS)

        # Run 3: Bob is deactivated, never deleted; his membership is removed, Carol keeps her manager.
        done = await collect_and_apply(api, database, seen)
        assert done["state"] == "done", done
        counts = as_dict(done["counts"])
        assert counts["party_deactivated"] == 1 and counts["party_removed"] == 1, counts
        assert rows(database, PEOPLE)[1] == ("Bob Boss", "bboss", "bboss@example.org", uid(2), False, None)
        assert ("Ops", "Bob Boss") not in rows(database, MEMBERS)
        assert rows(database, "select status from recon.source_record where external_key = %s", uid(2)) == [("gone",)]

        # No personal data in job results, job errors, spans or logs; the results hold numbers.
        jobs = rows(database, "select kind, result, error from jobs.job")
        collected = [as_dict(r[1]) for r in jobs if r[0] == "recon.collect"]
        assert collected[0]["records"] == {"person": 3, "team": 3, "membership": 4}
        everything = json.dumps(jobs, default=str) + seen.text() + capsys.readouterr().err
        assert "recon.collect" in seen.text()
        for word in PERSONAL:
            assert word not in everything, word

    run(Settings(database_url=database), scenario)


def test_q7_a_team_that_holds_a_grant_keeps_its_members_and_the_change_is_a_record_error(
    database: str, entries: dict[str, dict[str, object]]
) -> None:
    seen = Seen()

    async def scenario(api: Api) -> None:
        org = await new_org(api, "Directory Org")
        await ldap_source(api, org, missing_grace_runs=1)
        ok(await api("POST", "/grants", body={"subject": "sub-dir", "organization_id": org, "level": "write"},
                     headers=ACTOR), 201)  # fmt: skip
        assert (await collect_and_apply(api, database, seen))["state"] == "done"
        ops = rows(database, "select id::text from party.party where external_id = %s", uid(101))[0][0]
        ok(await api("POST", "/grants", body={"party_id": ops, "organization_id": org, "level": "write"},
                     headers=ACTOR), 201)  # fmt: skip
        ok(await api("PUT", "/write-scope", body={"checked": True}, headers=ACTOR))

        # Carol joins Ops (a team with a grant) and Unix (a team without one).
        ops_attrs, unix_attrs = entries[OPS[0]], entries[POSIX[0]]
        entries[OPS[0]] = {**ops_attrs, "member": [*ops_attrs["member"], CAROL[0]]}  # type: ignore[list-item]
        entries[POSIX[0]] = {**unix_attrs, "memberUid": ["aable", "ccole"]}
        done = await collect_and_apply(api, database, seen)
        assert done["state"] == "done", done
        assert rows(database, "select status, message from recon.source_record where external_key = %s",
                    f"{uid(101)}/{uid(3)}") == [
            ("error", "only an administrator can change the members of a team with access grants")]  # fmt: skip
        members = rows(database, MEMBERS)
        assert ("Ops", "Carol Cole") not in members and ("Unix", "Carol Cole") in members

    run(Settings(database_url=database), scenario)


def test_the_job_fails_with_the_kind_of_error_only(database: str, entries: dict[str, dict[str, object]],
                                                   monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    monkeypatch.setenv("CAIRN_SECRET_LDAP_BIND", "wrong-pw")
    seen = Seen()

    async def scenario(api: Api) -> None:
        await ldap_source(api, await new_org(api, "Directory Org"))
        with psycopg.connect(database) as conn:
            conn.execute(b"insert into jobs.job (kind, payload, created_by, max_attempts) "
                         b"values ('recon.collect', '{\"source\": \"dir\"}', 'test', 1)")  # fmt: skip
        await process(database, seen)
        assert rows(database, "select state, error from jobs.job where kind = 'recon.collect'") == [
            ("failed", "RuntimeError: the connector ldap failed (LdapError)")]  # fmt: skip
        assert rows(database, "select state from recon.run") == [("cancelled",)]  # aborted: nothing is applied
        assert "wrong-pw" not in seen.text() and BIND_DN not in seen.text()

    del entries
    run(Settings(database_url=database), scenario)


def test_collect_needs_no_event_loop() -> None:
    # The worker runs a connector in a thread (asyncio.to_thread): it must not need one of its own.
    records = asyncio.run(asyncio.to_thread(collect_records, directory()))
    assert len(records) == 10


def test_a_connector_registered_by_name_comes_before_the_built_in_one() -> None:
    collect.register_connector("ldap", ListLike)
    try:
        assert isinstance(collect.find_connector("ldap"), ListLike)
    finally:
        collect.unregister_connector("ldap")
    assert isinstance(collect.find_connector("ldap"), ldap.LdapConnector)


class ListLike(ldap.LdapConnector):
    """A connector of a test, in the place of the built-in one."""


def test_a_failed_bind_closes_the_connection() -> None:
    made: list[Any] = []

    def make(settings: ldap.Settings, password: str | None) -> Any:
        conn = mock(directory())(settings, password)
        made.append(conn)
        return conn

    config = Config(source="dir", settings=SETTINGS, secret="wrong")  # noqa: S106 (a made-up password)
    with pytest.raises(ldap.LdapError, match="invalidCredentials"):
        list(ldap.LdapConnector(make).collect(config))
    assert len(made) == 1 and made[0].closed

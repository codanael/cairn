"""The LDAP connector (roadmap 4.5, part 2, ADR 0040): people, teams and memberships from a directory.

People and teams are not items (ADR 0015): the records go to the party module (`party.sync_parties`, ADR 0035), which
writes them with its own rules and history. The connector only reads the directory.

- `person`: an entry of the people filter. Key: its `entryUUID` (OpenLDAP and most directories) or `objectGUID`
  (Active Directory), a value that never changes, also when the entry is renamed or moved.
- `team`: an entry of the teams filter (a group), keyed the same way.
- `membership`: a person in a team (`member`, `uniqueMember` or `memberUid` of the group), keyed
  `<team key>/<person key>`. A disabled Active Directory account has none.

The connection: `ldaps://` (TLS from the start) or `ldap://` with StartTLS (on by default). TLS is always checked: the
certificate must be signed by the CA file of the setting `ca_file` (else the CA certificates of the system) and name
the host. Plain LDAP is only allowed to a loopback address (tests). Referrals are never followed, so the bind password
goes only to the host of `url`. The bind password is the secret of the source (by its name, never in the settings).
Searches use the simple paged results control (RFC 2696). Every list is read before the first record goes: a failing
search aborts the run.

Only counts are logged. A name, a DN, an address or a value of the directory is never logged, and never in the text of
an error: the job shows the kind of error only, and spans name the SQL calls, not the records.
"""

import contextlib
import ipaddress
import logging
import re
import ssl
import urllib.parse
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, cast

import ldap3  # type: ignore[import-untyped]
from ldap3.core.exceptions import LDAPException  # type: ignore[import-untyped]

from cairn.recon.collect import register_builtin
from cairn.recon.sdk import Config, Record

log = logging.getLogger("cairn.recon.ldap")

NAME = "ldap"
RECORD_TYPES = ("person", "team", "membership")
DEFAULT_PAGE = 500
MAX_PAGE = 5000
MAX_ENTRIES = 1_000_000  # entries of one search; more fails the run
_ATTRIBUTE = re.compile(r"^[A-Za-z][A-Za-z0-9-]{0,63}$")

DirectoryType = Literal["openldap", "active_directory"]


@dataclass(frozen=True)
class Defaults:
    """What a kind of directory uses unless the settings say otherwise."""

    key_attribute: str
    people_filter: str
    teams_filter: str
    attributes: Mapping[str, str]


DEFAULTS: Mapping[str, Defaults] = {
    "openldap": Defaults(
        key_attribute="entryUUID",
        people_filter="(objectClass=inetOrgPerson)",
        teams_filter="(|(objectClass=groupOfNames)(objectClass=groupOfUniqueNames)(objectClass=posixGroup))",
        attributes={"name": "cn", "username": "uid", "email": "mail", "department": "departmentNumber",
                    "manager": "manager", "team_name": "cn"},
    ),
    "active_directory": Defaults(
        key_attribute="objectGUID",
        people_filter="(&(objectCategory=person)(objectClass=user))",
        teams_filter="(objectClass=group)",
        attributes={"name": "displayName", "username": "sAMAccountName", "email": "mail",
                    "department": "department", "manager": "manager", "team_name": "cn"},
    ),
}  # fmt: skip
KEY_ATTRIBUTES = ("entryUUID", "objectGUID")
MAPPED = ("name", "username", "email", "department", "manager", "team_name")
_MEMBER_DN = ("member", "uniqueMember")
_AD_DISABLED = 0x2  # userAccountControl: ACCOUNTDISABLE


class LdapError(RuntimeError):
    """The directory refused a call or gave an answer the connector cannot use. The message names the step and the
    LDAP result (`invalidCredentials`), never a DN, a name or the password."""


# --- Settings --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Settings:
    """The settings of a source of this connector (`source_config.settings`). The bind password is the secret."""

    host: str
    port: int
    use_ssl: bool
    start_tls: bool
    base_dn: str
    directory_type: DirectoryType = "openldap"
    bind_dn: str | None = None
    ca_file: str | None = None
    people_base: str | None = None
    people_filter: str | None = None
    teams_base: str | None = None
    teams_filter: str | None = None
    key_attribute: str = "entryUUID"
    attributes: Mapping[str, str] = field(default_factory=dict)
    page_size: int = DEFAULT_PAGE
    timeout: float = 60

    @property
    def tls(self) -> bool:
        return self.use_ssl or self.start_tls

    def attribute(self, name: str) -> str:
        """The directory attribute of a party field (`name`, `username`, ...)."""
        return self.attributes.get(name) or DEFAULTS[self.directory_type].attributes[name]

    @classmethod
    def read(cls, settings: Mapping[str, object]) -> Settings:
        """The settings, checked; a ValueError names the setting, never a value."""
        url = settings.get("url")
        if not isinstance(url, str) or not url:
            raise ValueError("the setting `url` (the address of the directory, ldaps://host) is missing")
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("ldap", "ldaps"):
            raise ValueError("the setting `url` is an ldaps:// or ldap:// address")
        try:
            port = parts.port
        except ValueError:
            raise ValueError("the setting `url` has a bad port") from None
        if (parts.username or parts.password or parts.query or parts.fragment or parts.path not in ("", "/")
                or not parts.hostname):  # fmt: skip
            raise ValueError("the setting `url` is the address of the directory: no user, DN, query or fragment")
        use_ssl = parts.scheme == "ldaps"
        start_tls = settings.get("start_tls", not use_ssl)
        if not isinstance(start_tls, bool):
            raise ValueError("the setting `start_tls` is true or false")
        if use_ssl and start_tls:
            raise ValueError("the setting `start_tls` is for an ldap:// address: ldaps:// uses TLS from the start")
        if not use_ssl and not start_tls and not _loopback(parts.hostname):
            raise ValueError("the setting `start_tls` is false only for a directory on this machine (tests)")
        kind = settings.get("directory_type", "openldap")
        if kind not in DEFAULTS:
            raise ValueError("the setting `directory_type` is `openldap` or `active_directory`")
        kind = cast("DirectoryType", kind)
        base_dn = _dn(settings, "base_dn")
        if base_dn is None:
            raise ValueError("the setting `base_dn` (where people and teams are) is missing")
        key = _text(settings, "key_attribute") or DEFAULTS[kind].key_attribute
        if key not in KEY_ATTRIBUTES:
            raise ValueError("the setting `key_attribute` is `entryUUID` or `objectGUID`")
        attributes = settings.get("attributes", {})
        if not isinstance(attributes, dict) or not all(
            k in MAPPED and isinstance(v, str) and _ATTRIBUTE.match(v) for k, v in attributes.items()
        ):
            raise ValueError(f"the setting `attributes` maps fields ({', '.join(MAPPED)}) to attribute names")
        page = settings.get("page_size", DEFAULT_PAGE)
        if not isinstance(page, int) or isinstance(page, bool) or not 1 <= page <= MAX_PAGE:
            raise ValueError(f"the setting `page_size` is a whole number from 1 to {MAX_PAGE}")
        timeout = settings.get("timeout", 60)
        if not isinstance(timeout, int | float) or isinstance(timeout, bool) or not 1 <= timeout <= 600:
            raise ValueError("the setting `timeout` is a number of seconds from 1 to 600")
        return cls(
            host=parts.hostname, port=port or (636 if use_ssl else 389), use_ssl=use_ssl, start_tls=start_tls,
            base_dn=base_dn, directory_type=kind, bind_dn=_dn(settings, "bind_dn"), ca_file=_text(settings, "ca_file"),
            people_base=_dn(settings, "people_base"), people_filter=_filter(settings, "people_filter"),
            teams_base=_dn(settings, "teams_base"), teams_filter=_filter(settings, "teams_filter"),
            key_attribute=key, attributes=dict(cast("dict[str, str]", attributes)), page_size=page,
            timeout=float(timeout),
        )  # fmt: skip


def _text(settings: Mapping[str, object], key: str) -> str | None:
    value = settings.get(key)
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError(f"the setting `{key}` is a text")
    return value


def _dn(settings: Mapping[str, object], key: str) -> str | None:
    value = _text(settings, key)
    if value is not None and rdns(value) is None:
        raise ValueError(f"the setting `{key}` is not a valid DN")
    return value


def _filter(settings: Mapping[str, object], key: str) -> str | None:
    value = _text(settings, key)
    if value is not None and not (value.startswith("(") and value.endswith(")") and value.count("(") ==
                                  value.count(")")):  # fmt: skip
        raise ValueError(f"the setting `{key}` is an LDAP filter in parentheses")
    return value


def _loopback(host: str | None) -> bool:
    if host == "localhost":
        return True
    try:
        return host is not None and ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# --- The connection --------------------------------------------------------------------------------------------------


class CheckedTls(ldap3.Tls):  # type: ignore[misc]
    """TLS of ldap3 with the checks of the standard library: the certificate chain (the CA file, else the CA
    certificates of the system) and the host name, with SNI. ldap3 2.9 turns the host name check of the SSL context off
    and checks it itself with an old copy of `match_hostname`; here the SSL context does it."""

    def __init__(self, ca_file: str | None) -> None:
        super().__init__(validate=ssl.CERT_REQUIRED)
        self._ca_file = ca_file

    def context(self) -> ssl.SSLContext:
        context = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=self._ca_file)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        return context  # check_hostname True, CERT_REQUIRED

    def wrap_socket(self, connection: Any, do_handshake: bool = False) -> None:
        connection.socket = self.context().wrap_socket(
            connection.socket, server_side=False, do_handshake_on_connect=do_handshake,
            server_hostname=connection.server.host,
        )  # fmt: skip


def make_connection(settings: Settings, password: str | None, strategy: str = ldap3.SYNC) -> Any:
    """A connection to the directory, not open yet: TLS checked (`CheckedTls`), no schema read, no referral followed,
    read only, timeouts of the setting `timeout`. `strategy` is ldap3's client strategy (tests use `MOCK_SYNC`)."""
    if settings.bind_dn and not password:
        raise ValueError("the ldap connector needs the bind password of `bind_dn`: name its secret in `secret_name`")
    if password and not settings.bind_dn:
        raise ValueError("the setting `bind_dn` is missing: the secret of the source is the password of `bind_dn`")
    server = ldap3.Server(
        settings.host, port=settings.port, use_ssl=settings.use_ssl,
        tls=CheckedTls(settings.ca_file) if settings.tls else None,
        get_info=ldap3.NONE, connect_timeout=settings.timeout, allowed_referral_hosts=[],
    )  # fmt: skip
    return ldap3.Connection(
        server, user=settings.bind_dn, password=password, client_strategy=strategy, auto_bind=ldap3.AUTO_BIND_NONE,
        authentication=ldap3.SIMPLE if settings.bind_dn else ldap3.ANONYMOUS, read_only=True, auto_referrals=False,
        auto_range=True, raise_exceptions=True, receive_timeout=max(1, int(settings.timeout)),
        return_empty_attributes=False,
    )  # fmt: skip


def _result(exc: LDAPException) -> str:
    """The LDAP result of an error (`invalidCredentials`), or the kind of error: never its text (it may hold a DN)."""
    description = getattr(exc, "description", None)
    return description if isinstance(description, str) and re.fullmatch(r"[A-Za-z]+", description) else (
        type(exc).__name__)  # fmt: skip


def connect(connection: Any, settings: Settings) -> None:
    """Open the connection, start TLS on an ldap:// address (StartTLS), and bind."""
    step = "connect to"
    try:
        connection.open()
        if settings.start_tls:
            step = "start TLS with"
            connection.start_tls()
        step = "bind to"
        connection.bind()
    except LDAPException as exc:
        raise LdapError(f"could not {step} the directory ({_result(exc)})") from None


# --- Reading entries -------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Entry:
    """One entry: its DN and its attributes (lower-case names, raw values)."""

    dn: str
    attrs: Mapping[str, Sequence[bytes]]

    def values(self, name: str) -> list[str]:
        out = []
        for raw in self.attrs.get(name.lower(), ()):
            try:
                text = raw.decode("utf-8").strip()
            except UnicodeDecodeError:
                continue
            if text:
                out.append(text)
        return out

    def first(self, name: str) -> str | None:
        found = self.values(name)
        return found[0] if found else None


def search(connection: Any, base: str, query: str, attributes: Sequence[str], page: int) -> list[Entry]:
    """Every entry under `base` that fits `query`, in pages of `page` (simple paged results, RFC 2696)."""
    entries: list[Entry] = []
    try:
        found = connection.extend.standard.paged_search(
            base, query, search_scope=ldap3.SUBTREE, attributes=list(attributes), paged_size=page, generator=True
        )
        for item in found:
            if not isinstance(item, dict) or item.get("type") != "searchResEntry":
                continue  # a referral (never followed) or another answer
            raw = item.get("raw_attributes") or {}
            attrs = {str(k).lower(): [v for v in vals if isinstance(v, bytes)]
                     for k, vals in raw.items() if isinstance(vals, list)}  # fmt: skip
            entries.append(Entry(str(item.get("dn") or ""), attrs))
            if len(entries) > MAX_ENTRIES:
                raise LdapError(f"a search of the directory gives more than {MAX_ENTRIES} entries")
    except LDAPException as exc:
        raise LdapError(f"the directory refused a search ({_result(exc)})") from None
    return entries


def rdns(dn: str) -> list[tuple[str, str]] | None:
    """The parts of a DN, (attribute, value), first the entry, last the root; None when it is not a DN. A comma escaped
    with a backslash stays in its value; spaces around the parts do not count."""
    parts: list[tuple[str, str]] = []
    for part in re.split(r"(?<!\\),", dn):
        attribute, sep, value = part.partition("=")
        if not sep or not _ATTRIBUTE.match(attribute.strip()) or not value.strip():
            return None
        parts.append((attribute.strip(), value.strip()))
    return parts


def norm_dn(dn: str) -> str:
    """A DN to compare: attribute names and values in lower case, no spaces around them."""
    parts = rdns(dn)
    if parts is None:
        return dn.strip().lower()
    return ",".join(f"{a.lower()}={v.lower()}" for a, v in parts)


def ou_path(dn: str) -> str | None:
    """The organizational units of a DN, from the top down (`ou=nurses,ou=health,dc=ex` gives `health/nurses`)."""
    units = [v for a, v in rdns(dn) or [] if a.lower() == "ou"]
    return "/".join(reversed(units)) or None


def entry_key(entry: Entry, attribute: str) -> str | None:
    """The key of an entry: its entryUUID (text) or objectGUID (16 bytes, little-endian fields) as a UUID in lower
    case; None when the entry has none."""
    raw = entry.attrs.get(attribute.lower(), [])
    if not raw:
        return None
    try:
        if attribute == "objectGUID" and len(raw[0]) == 16:
            return str(uuid.UUID(bytes_le=raw[0]))
        return str(uuid.UUID(raw[0].decode("ascii").strip()))
    except ValueError:
        return None


# --- The connector ---------------------------------------------------------------------------------------------------


class LdapConnector:
    """Reads the people and teams of one directory. The secret of the source is the password of `bind_dn`."""

    name = NAME
    record_types: Sequence[str] = RECORD_TYPES
    mapping: Sequence[Mapping[str, object]] = ()  # people records use the party field names, not a mapping

    def __init__(self, connection: Callable[[Settings, str | None], Any] = make_connection) -> None:
        self._connection = connection

    def collect(self, config: Config) -> Iterator[Record]:
        settings = Settings.read(config.settings)
        conn = self._connection(settings, config.secret)
        try:
            connect(conn, settings)
            people, teams = read_directory(conn, settings)
        finally:
            # Also after a failed StartTLS or bind: the socket is closed. The records are read (or the run fails
            # anyway); a failing unbind changes nothing.
            with contextlib.suppress(LDAPException, OSError):
                conn.unbind()
        yield from records(people, teams, settings)


def read_directory(connection: Any, settings: Settings) -> tuple[list[Entry], list[Entry]]:
    """The people and the teams. Both are read before the first record goes."""
    kind = DEFAULTS[settings.directory_type]
    key = settings.key_attribute
    person_attrs = {key, *(settings.attribute(f) for f in ("name", "username", "email", "department", "manager"))}
    if settings.directory_type == "active_directory":
        person_attrs |= {"cn", "userAccountControl"}
    people = search(connection, settings.people_base or settings.base_dn, settings.people_filter or kind.people_filter,
                    sorted(person_attrs), settings.page_size)  # fmt: skip
    team_attrs = {key, settings.attribute("team_name"), *_MEMBER_DN, "memberUid"}
    teams = search(connection, settings.teams_base or settings.base_dn, settings.teams_filter or kind.teams_filter,
                   sorted(team_attrs), settings.page_size)  # fmt: skip
    return people, teams


def records(people: Sequence[Entry], teams: Sequence[Entry], settings: Settings) -> Iterator[Record]:
    """The records of the people, the teams and the memberships. An entry without a key is left out (counted)."""
    key_attr = settings.key_attribute
    by_dn: dict[str, str] = {}
    by_username: dict[str, str] = {}
    keyed: list[tuple[str, Entry]] = []
    seen: set[str] = set()
    skipped = 0
    for entry in people:
        key = entry_key(entry, key_attr)
        if key is None or key in seen:
            skipped += 1
            continue
        seen.add(key)
        keyed.append((key, entry))
        by_dn[norm_dn(entry.dn)] = key
        username = entry.first(settings.attribute("username"))
        if username:
            by_username.setdefault(username.lower(), key)

    disabled: set[str] = set()
    for key, entry in keyed:
        payload: dict[str, object] = {
            "name": entry.first(settings.attribute("name")) or entry.first("cn"),
            "username": entry.first(settings.attribute("username")),
            "email": entry.first(settings.attribute("email")),
            "department": entry.first(settings.attribute("department")),
            "ou": ou_path(entry.dn),
        }
        manager = entry.first(settings.attribute("manager"))
        if manager is not None:
            payload["manager"] = by_dn.get(norm_dn(manager))
        if settings.directory_type == "active_directory":
            flags = entry.first("userAccountControl")
            if flags is not None and flags.isdigit():
                payload["active"] = not int(flags) & _AD_DISABLED
                if not payload["active"]:
                    disabled.add(key)
        yield Record("person", key, {k: v for k, v in payload.items() if v is not None})

    members = 0
    team_keys: set[str] = set()
    for entry in teams:
        key = entry_key(entry, key_attr)
        if key is None or key in team_keys:
            skipped += 1
            continue
        team_keys.add(key)
        team = {"name": entry.first(settings.attribute("team_name")), "ou": ou_path(entry.dn)}
        yield Record("team", key, {k: v for k, v in team.items() if v is not None})
        persons: set[str] = set()
        for attr in _MEMBER_DN:
            for dn in entry.values(attr):
                found = by_dn.get(norm_dn(_strip_uid(dn)))
                if found is not None:
                    persons.add(found)  # a member that is a group or out of the people filter is left out
        for uid in entry.values("memberUid"):
            found = by_username.get(uid.lower())
            if found is not None:
                persons.add(found)
        for person in sorted(persons - disabled):
            members += 1
            yield Record("membership", f"{key}/{person}", {"team": key, "person": person, "role": "member"})
    log.info("ldap directory read", extra={"people": len(keyed), "teams": len(team_keys), "memberships": members,
                                           "skipped": skipped})  # fmt: skip


def _strip_uid(dn: str) -> str:
    """A `uniqueMember` value may end with a bit string (`#'0101'B`)."""
    return re.sub(r"#'[01]*'B$", "", dn)


register_builtin(NAME, LdapConnector)

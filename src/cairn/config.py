"""Service configuration, read from environment variables only (twelve-factor).

The OpenTelemetry exporter reads its own standard variables (`OTEL_EXPORTER_OTLP_ENDPOINT`,
`OTEL_SERVICE_NAME`, `OTEL_RESOURCE_ATTRIBUTES`, ...); this class holds the Cairn ones.
"""

import ipaddress
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, get_args
from urllib.parse import urlsplit

from cairn import net

_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}

AuthMode = Literal["oidc", "open"]
AUTH_MODES: tuple[str, ...] = get_args(AuthMode)

SmtpTls = Literal["starttls", "tls", "none"]
SMTP_TLS: tuple[str, ...] = get_args(SmtpTls)
_ADDRESS = re.compile(r"^[^@\s<>()\[\],;:\\\"]+@[^@\s<>()\[\],;:\\\"]+$")


class ConfigError(ValueError):
    """The environment does not describe a valid configuration."""


def _positive_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a whole number") from None
    if value < 1:
        raise ConfigError(f"{name} must be at least 1")
    return value


def _list(env: Mapping[str, str], name: str) -> tuple[str, ...]:
    """A list setting: entries separated by commas or spaces."""
    return tuple(p for p in env.get(name, "").replace(",", " ").split() if p)


def _ports(env: Mapping[str, str]) -> tuple[int, ...]:
    try:
        return tuple(sorted(net.parse_ports(env.get("CAIRN_WEBHOOK_ALLOWED_PORTS", ""))))
    except ValueError as exc:
        raise ConfigError(f"CAIRN_WEBHOOK_ALLOWED_PORTS: {exc}") from None


def _loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_issuer_url(url: str) -> None:
    """An OIDC issuer must be an https URL; plain http is allowed only on this machine (tests, local development)."""
    parts = urlsplit(url)
    if not parts.hostname or parts.query or parts.fragment:
        raise ConfigError("CAIRN_OIDC_ISSUER must be an absolute URL without query or fragment")
    if parts.scheme != "https" and not (parts.scheme == "http" and _loopback(parts.hostname)):
        raise ConfigError("CAIRN_OIDC_ISSUER must use https")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ConfigError("CAIRN_OIDC_ISSUER may not hold a user name or a password")


ATTACHMENT_MAX_BYTES = 10 * 1024 * 1024
"""The largest file of an item: the database refuses more (migration 0080), so the setting may only lower it."""


def clamd_host_port(address: str) -> tuple[str, int]:
    """The host and port of `CAIRN_CLAMD_ADDRESS`: `host:port`, or `[v6 address]:port`."""
    host, sep, port = address.strip().rpartition(":")
    host = host[1:-1] if host.startswith("[") and host.endswith("]") else host
    if not sep or not host or not port.isdigit() or not 1 <= int(port) <= 65535 or any(c in host for c in "/[] "):
        raise ConfigError("CAIRN_CLAMD_ADDRESS must be host:port (for example clamav.cairn.svc:3310)")
    return host, int(port)


def check_public_url(url: str) -> None:
    """`CAIRN_PUBLIC_URL`: the address people and tools reach Cairn at, for the links of a webhook call."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.fragment:
        raise ConfigError("CAIRN_PUBLIC_URL must be an http or https URL without query or fragment")
    if parts.username is not None or parts.password is not None:
        raise ConfigError("CAIRN_PUBLIC_URL may not hold a user name or a password")


def check_smtp(host: str, port: int, tls: str, sender: str | None) -> None:
    """The SMTP settings of the email channel (ADR 0074): TLS `starttls` or `tls` (`none` only for a server on this
    machine), a port, and a plain sender address (no name, no line end: it goes into a header)."""
    if not host or any(c.isspace() for c in host) or "/" in host:
        raise ConfigError("CAIRN_SMTP_HOST must be a host name or an address")
    if not 1 <= port <= 65535:
        raise ConfigError("CAIRN_SMTP_PORT must be from 1 to 65535")
    if tls not in SMTP_TLS:
        raise ConfigError(f"CAIRN_SMTP_TLS must be one of {list(SMTP_TLS)}")
    if tls == "none" and not _loopback(host):
        raise ConfigError("CAIRN_SMTP_TLS none is only for a server on this machine (localhost): use starttls or tls")
    if not sender:
        raise ConfigError("CAIRN_SMTP_FROM is required when CAIRN_SMTP_HOST is set (the sender address of the mails)")
    if len(sender) > 254 or not _ADDRESS.match(sender):
        raise ConfigError("CAIRN_SMTP_FROM must be a plain email address, such as cairn@corp.example")


@dataclass(frozen=True)
class Settings:
    """Everything the service needs to run. Immutable once read.

    Built directly (tests), authentication defaults to `open`. The server entry point (`cairn.main`) reads the
    environment with `require_auth_mode=True`, so a deployment must choose `oidc` or `open` itself (ADR 0011).
    """

    database_url: str
    log_level: str = "INFO"
    otlp_endpoint: str | None = None
    service_name: str = "cairn-api"
    ready_timeout_seconds: float = 0.8
    db_pool_min_size: int = 1
    db_pool_max_size: int = 10
    ui_dir: str | None = None
    auth_mode: AuthMode = "open"
    oidc_issuer: str | None = None
    oidc_audience: str | None = None
    oidc_client_id: str | None = None
    api_log_buffer: int = 10_000  # calls waiting to be written to the log of API calls; more are dropped and counted
    search_timeout_ms: int = 10_000  # time limit of the statement of a search (ADR 0052); longer is cancelled: 503
    export_timeout_ms: int = 60_000  # time limit of the statement of an export (ADR 0054); longer is cancelled: 503
    dashboard_timeout_ms: int = 15_000  # time limit of the numbers of a dashboard (ADR 0059); longer is cancelled: 503
    attachment_max_bytes: int = ATTACHMENT_MAX_BYTES  # the largest file of an item (ADR 0068): 10 MiB at most
    clamd_address: str | None = None  # host:port of a ClamAV daemon: files are scanned before they are stored
    clamd_timeout_ms: int = 30_000  # time limit of one scan; a scanner that is slower or down refuses the file (503)
    # Webhooks (ADR 0071): where a call may go. No allowed host (the default): webhooks are off.
    webhook_allowed_hosts: tuple[str, ...] = ()  # names, suffixes (.corp.example) and networks (CIDR)
    webhook_denied_nets: tuple[str, ...] = ()  # networks never called, such as the service network of the cluster
    webhook_allowed_ports: tuple[int, ...] = (443, 8443)
    ca_bundle: str | None = None  # a PEM file of more certificate authorities (the internal one), for outbound TLS
    public_url: str | None = None  # the address of Cairn, for the links {api, ui} of a webhook call and of a mail
    # Email (ADR 0074): the SMTP server of the deployer. No host (the default): the email channel is off.
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_tls: SmtpTls = "starttls"  # starttls or tls; none only for a server on this machine
    smtp_user: str | None = None  # with a user, the password is the secret named smtp-password
    smtp_from: str | None = None  # the sender address of the mails

    @property
    def email_on(self) -> bool:
        """True when the deployer set an SMTP server: the email channel is on."""
        return self.smtp_host is not None

    @property
    def outbound_guard(self) -> net.Guard:
        """The guard of the calls out of Cairn (cairn.net), from these settings."""
        return net.Guard.build(
            self.webhook_allowed_hosts,
            self.webhook_denied_nets,
            self.webhook_allowed_ports,
            self.database_url,
            self.ca_bundle,
        )

    def __post_init__(self) -> None:
        if self.auth_mode not in AUTH_MODES:
            raise ConfigError(f"CAIRN_AUTH_MODE must be one of {list(AUTH_MODES)}")
        if self.auth_mode == "oidc":
            if not self.oidc_issuer:
                raise ConfigError("CAIRN_OIDC_ISSUER is required when CAIRN_AUTH_MODE is oidc")
            if not self.oidc_audience:
                raise ConfigError("CAIRN_OIDC_AUDIENCE is required when CAIRN_AUTH_MODE is oidc")
            check_issuer_url(self.oidc_issuer)
        if not 1 <= self.attachment_max_bytes <= ATTACHMENT_MAX_BYTES:
            raise ConfigError(f"CAIRN_ATTACHMENT_MAX_BYTES must be from 1 to {ATTACHMENT_MAX_BYTES} (10 MiB)")
        if self.clamd_address is not None:
            clamd_host_port(self.clamd_address)
        for name, check in (
            ("CAIRN_WEBHOOK_ALLOWED_HOSTS", lambda: net.parse_allowed_hosts(self.webhook_allowed_hosts)),
            ("CAIRN_WEBHOOK_DENIED_NETS", lambda: net.parse_networks(self.webhook_denied_nets)),
            ("CAIRN_WEBHOOK_ALLOWED_PORTS", lambda: net.parse_ports(self.webhook_allowed_ports)),
        ):
            try:
                check()
            except ValueError as exc:
                raise ConfigError(f"{name}: {exc}") from None
        if self.public_url is not None:
            check_public_url(self.public_url)
        if self.smtp_host is not None:
            check_smtp(self.smtp_host, self.smtp_port, self.smtp_tls, self.smtp_from)

    @property
    def ui_client_id(self) -> str | None:
        """The OIDC client the web UI signs in with: `CAIRN_OIDC_CLIENT_ID`, else the audience."""
        return self.oidc_client_id or self.oidc_audience

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None, *, require_auth_mode: bool = False) -> Settings:
        """Build settings from `env` (default: the process environment).

        With `require_auth_mode` (the API server), `CAIRN_AUTH_MODE` must be set. Without it (the migrate command,
        the worker, tests), a missing `CAIRN_AUTH_MODE` means `open`: these never serve HTTP requests.
        """
        e = os.environ if env is None else env
        url = e.get("CAIRN_DATABASE_URL", "").strip()
        if not url:
            raise ConfigError("CAIRN_DATABASE_URL is required (a PostgreSQL connection URI)")
        level = e.get("CAIRN_LOG_LEVEL", "INFO").strip().upper()
        if level not in _LOG_LEVELS:
            raise ConfigError(f"CAIRN_LOG_LEVEL must be one of {sorted(_LOG_LEVELS)}")
        pool_min = _positive_int(e, "CAIRN_DB_POOL_MIN", 1)
        pool_max = _positive_int(e, "CAIRN_DB_POOL_MAX", 10)
        api_log_buffer = _positive_int(e, "CAIRN_API_LOG_BUFFER", 10_000)
        search_timeout_ms = _positive_int(e, "CAIRN_SEARCH_TIMEOUT_MS", 10_000)
        export_timeout_ms = _positive_int(e, "CAIRN_EXPORT_TIMEOUT_MS", 60_000)
        dashboard_timeout_ms = _positive_int(e, "CAIRN_DASHBOARD_TIMEOUT_MS", 15_000)
        attachment_max_bytes = _positive_int(e, "CAIRN_ATTACHMENT_MAX_BYTES", ATTACHMENT_MAX_BYTES)
        clamd_timeout_ms = _positive_int(e, "CAIRN_CLAMD_TIMEOUT_MS", 30_000)
        smtp_port = _positive_int(e, "CAIRN_SMTP_PORT", 587)
        smtp_tls = e.get("CAIRN_SMTP_TLS", "").strip().lower() or "starttls"
        if smtp_tls not in SMTP_TLS:
            raise ConfigError(f"CAIRN_SMTP_TLS must be one of {list(SMTP_TLS)}")
        if pool_min > pool_max:
            raise ConfigError("CAIRN_DB_POOL_MIN must not exceed CAIRN_DB_POOL_MAX")
        mode = e.get("CAIRN_AUTH_MODE", "").strip().lower()
        if not mode:
            if require_auth_mode:
                raise ConfigError("CAIRN_AUTH_MODE is required: oidc (sign-in with Keycloak) or open (no sign-in)")
            mode = "open"
        if mode not in AUTH_MODES:
            raise ConfigError(f"CAIRN_AUTH_MODE must be one of {list(AUTH_MODES)}")
        return cls(
            database_url=url,
            db_pool_min_size=pool_min,
            db_pool_max_size=pool_max,
            log_level=level,
            otlp_endpoint=e.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip() or None,
            service_name=e.get("OTEL_SERVICE_NAME", "").strip() or "cairn-api",
            ui_dir=e.get("CAIRN_UI_DIR", "").strip() or None,
            auth_mode="oidc" if mode == "oidc" else "open",
            oidc_issuer=e.get("CAIRN_OIDC_ISSUER", "").strip() or None,
            oidc_audience=e.get("CAIRN_OIDC_AUDIENCE", "").strip() or None,
            oidc_client_id=e.get("CAIRN_OIDC_CLIENT_ID", "").strip() or None,
            api_log_buffer=api_log_buffer,
            search_timeout_ms=search_timeout_ms,
            export_timeout_ms=export_timeout_ms,
            dashboard_timeout_ms=dashboard_timeout_ms,
            attachment_max_bytes=attachment_max_bytes,
            clamd_address=e.get("CAIRN_CLAMD_ADDRESS", "").strip() or None,
            clamd_timeout_ms=clamd_timeout_ms,
            webhook_allowed_hosts=_list(e, "CAIRN_WEBHOOK_ALLOWED_HOSTS"),
            webhook_denied_nets=_list(e, "CAIRN_WEBHOOK_DENIED_NETS"),
            webhook_allowed_ports=_ports(e),
            ca_bundle=e.get("CAIRN_CA_BUNDLE", "").strip() or None,
            public_url=(e.get("CAIRN_PUBLIC_URL", "").strip().rstrip("/") or None),
            smtp_host=e.get("CAIRN_SMTP_HOST", "").strip() or None,
            smtp_port=smtp_port,
            smtp_tls="tls" if smtp_tls == "tls" else "none" if smtp_tls == "none" else "starttls",
            smtp_user=e.get("CAIRN_SMTP_USER", "").strip() or None,
            smtp_from=e.get("CAIRN_SMTP_FROM", "").strip() or None,
        )

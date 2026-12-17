"""Service configuration, read from environment variables only (twelve-factor).

The OpenTelemetry exporter reads its own standard variables (`OTEL_EXPORTER_OTLP_ENDPOINT`,
`OTEL_SERVICE_NAME`, `OTEL_RESOURCE_ATTRIBUTES`, ...); this class holds the Cairn ones.
"""

import ipaddress
import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, get_args
from urllib.parse import urlsplit

_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}

AuthMode = Literal["oidc", "open"]
AUTH_MODES: tuple[str, ...] = get_args(AuthMode)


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


ATTACHMENT_MAX_BYTES = 10 * 1024 * 1024
"""The largest file of an item: the database refuses more (migration 0080), so the setting may only lower it."""


def clamd_host_port(address: str) -> tuple[str, int]:
    """The host and port of `CAIRN_CLAMD_ADDRESS`: `host:port`, or `[v6 address]:port`."""
    host, sep, port = address.strip().rpartition(":")
    host = host[1:-1] if host.startswith("[") and host.endswith("]") else host
    if not sep or not host or not port.isdigit() or not 1 <= int(port) <= 65535 or any(c in host for c in "/[] "):
        raise ConfigError("CAIRN_CLAMD_ADDRESS must be host:port (for example clamav.cairn.svc:3310)")
    return host, int(port)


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
        )

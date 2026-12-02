"""Service configuration, read from environment variables only (twelve-factor).

The OpenTelemetry exporter reads its own standard variables (`OTEL_EXPORTER_OTLP_ENDPOINT`,
`OTEL_SERVICE_NAME`, `OTEL_RESOURCE_ATTRIBUTES`, ...); this class holds the Cairn ones.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass

_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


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


@dataclass(frozen=True)
class Settings:
    """Everything the service needs to run. Immutable once read."""

    database_url: str
    log_level: str = "INFO"
    otlp_endpoint: str | None = None
    service_name: str = "cairn-api"
    ready_timeout_seconds: float = 0.8
    db_pool_min_size: int = 1
    db_pool_max_size: int = 10
    ui_dir: str | None = None

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        """Build settings from `env` (default: the process environment)."""
        e = os.environ if env is None else env
        url = e.get("CAIRN_DATABASE_URL", "").strip()
        if not url:
            raise ConfigError("CAIRN_DATABASE_URL is required (a PostgreSQL connection URI)")
        level = e.get("CAIRN_LOG_LEVEL", "INFO").strip().upper()
        if level not in _LOG_LEVELS:
            raise ConfigError(f"CAIRN_LOG_LEVEL must be one of {sorted(_LOG_LEVELS)}")
        pool_min = _positive_int(e, "CAIRN_DB_POOL_MIN", 1)
        pool_max = _positive_int(e, "CAIRN_DB_POOL_MAX", 10)
        if pool_min > pool_max:
            raise ConfigError("CAIRN_DB_POOL_MIN must not exceed CAIRN_DB_POOL_MAX")
        return cls(
            database_url=url,
            db_pool_min_size=pool_min,
            db_pool_max_size=pool_max,
            log_level=level,
            otlp_endpoint=e.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip() or None,
            service_name=e.get("OTEL_SERVICE_NAME", "").strip() or "cairn-api",
            ui_dir=e.get("CAIRN_UI_DIR", "").strip() or None,
        )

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


@dataclass(frozen=True)
class Settings:
    """Everything the service needs to run. Immutable once read."""

    database_url: str
    log_level: str = "INFO"
    otlp_endpoint: str | None = None
    service_name: str = "cairn-api"
    ready_timeout_seconds: float = 0.8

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
        return cls(
            database_url=url,
            log_level=level,
            otlp_endpoint=e.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip() or None,
            service_name=e.get("OTEL_SERVICE_NAME", "").strip() or "cairn-api",
        )

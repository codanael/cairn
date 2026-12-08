"""Entry point of the API server: `uvicorn --factory cairn.main:create_app` (see the Dockerfile).

Unlike `cairn.app.create_app()`, it refuses to start unless the environment chooses the sign-in mode
(`CAIRN_AUTH_MODE=oidc` with `CAIRN_OIDC_ISSUER` and `CAIRN_OIDC_AUDIENCE`, or `CAIRN_AUTH_MODE=open`), so a
deployment cannot run without sign-in by mistake (ADR 0011).
"""

import logging
import sys

from fastapi import FastAPI

from cairn import app
from cairn.config import ConfigError, Settings
from cairn.telemetry import LOGGER_NAME, JsonFormatter

log = logging.getLogger(f"{LOGGER_NAME}.main")


def create_app() -> FastAPI:
    """The app with settings read from the environment now; exits with status 2 on a bad configuration."""
    try:
        settings = Settings.from_env(require_auth_mode=True)
    except ConfigError as exc:
        # No settings, so no telemetry yet: still log one JSON line, as the migrate command does.
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(JsonFormatter())
        log.addHandler(handler)
        log.propagate = False
        log.error("%s", exc)
        raise SystemExit(2) from None
    return app.create_app(settings)


__all__ = ["create_app"]

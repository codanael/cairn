"""The Cairn API application factory."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Depends, FastAPI, Request, Response, status
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel

from cairn import db
from cairn.audit.api import ApiLog, ApiLogMiddleware
from cairn.audit.api import router as audit_router
from cairn.auth.api import (
    AUTH_RESPONSES,
    SIGN_IN_RESPONSES,
    Authenticator,
    HttpGet,
    authenticate,
    public_router,
    sign_in,
)
from cairn.auth.api import router as auth_router
from cairn.auth.keys import urllib_get
from cairn.cmdb.api import router as cmdb_router
from cairn.collab.api import router as collab_router
from cairn.config import Settings
from cairn.jobs.api import router as jobs_router
from cairn.notify.api import router as notify_router
from cairn.observability import ObservabilityMiddleware
from cairn.party.api import router as party_router
from cairn.recon.api import router as recon_router
from cairn.reporting.api import router as reporting_router
from cairn.telemetry import LOGGER_NAME, Telemetry
from cairn.ui import router as ui_router
from cairn.vuln.api import router as vuln_router

log = logging.getLogger(f"{LOGGER_NAME}.auth")


class Health(BaseModel):
    """Body of `/healthz` and `/readyz`."""

    status: Literal["ok", "unavailable"]


def create_app(
    settings: Settings | None = None, telemetry: Telemetry | None = None, *, http_get: HttpGet = urllib_get
) -> FastAPI:
    """Build the app. Without arguments, settings come from the environment when the server starts.

    Creating the app needs no environment and no database, so the OpenAPI document can be generated anywhere.
    `http_get` reads the issuer's discovery document and keys; tests give an in-process one.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = settings or Settings.from_env()
        owned = telemetry is None
        app.state.telemetry = telemetry or Telemetry.create(app.state.settings)
        if app.state.settings.auth_mode == "oidc":
            app.state.authenticator = Authenticator(app.state.settings, http_get)
            log.info("sign-in is on", extra={"auth_mode": "oidc"})
        else:
            log.warning(
                "SIGN-IN IS OFF (CAIRN_AUTH_MODE=open): anyone who reaches the API can read and change every item. "
                "Use it only for tests, local development or a demo without real data",
                extra={"auth_mode": "open"},
            )
        # One pool per process, opened without waiting: the API starts (and /healthz answers) even if PostgreSQL
        # is down, and /readyz says so. No state besides the pool lives in the process.
        try:
            async with AsyncConnectionPool(
                app.state.settings.database_url,
                min_size=app.state.settings.db_pool_min_size,
                max_size=app.state.settings.db_pool_max_size,
                open=False,
                kwargs={"connect_timeout": 5},
            ) as pool:
                app.state.pool = pool
                # The log of API calls is written by one background task, after the responses (ADR 0014).
                app.state.api_log = ApiLog(pool, app.state.telemetry, capacity=app.state.settings.api_log_buffer)
                app.state.api_log.start()
                try:
                    yield
                finally:
                    await app.state.api_log.stop()
        finally:
            if owned:
                app.state.telemetry.shutdown()

    app = FastAPI(
        title="Cairn API",
        version="0.0.0",
        summary="On-premises CMDB",
        lifespan=lifespan,
        docs_url=None,  # the Swagger UI and ReDoc pages load assets from a public CDN: not allowed on-prem
        redoc_url=None,
    )

    # Added first, so it runs inside the span of ObservabilityMiddleware and the log of API calls has the trace id.
    app.add_middleware(ApiLogMiddleware)
    app.add_middleware(ObservabilityMiddleware)
    # Every router with data is behind the one authentication dependency, which also checks the roles. `/me` needs
    # a sign-in but no role, so the UI can show "no access". Public: the probes below, `/config` (the UI reads it
    # before sign-in) and the web UI files (they hold no data).
    for protected in (
        cmdb_router,
        party_router,
        recon_router,
        vuln_router,
        reporting_router,
        collab_router,
        notify_router,
        jobs_router,
        audit_router,
    ):
        app.include_router(protected, dependencies=[Depends(authenticate)], responses=AUTH_RESPONSES)
    app.include_router(auth_router, dependencies=[Depends(sign_in)], responses=SIGN_IN_RESPONSES)
    app.include_router(public_router)
    app.include_router(ui_router)

    @app.get("/healthz", summary="Liveness", operation_id="healthz", response_model=Health)
    async def healthz() -> Health:
        """200 while the process is alive. Never touches PostgreSQL."""
        return Health(status="ok")

    @app.get(
        "/readyz",
        summary="Readiness",
        operation_id="readyz",
        response_model=Health,
        responses={503: {"model": Health, "description": "PostgreSQL does not answer"}},
    )
    async def readyz(request: Request, response: Response) -> Health:
        """200 only if PostgreSQL answers within a second, 503 otherwise."""
        cfg: Settings = request.app.state.settings
        tracer = request.app.state.telemetry.tracer_provider.get_tracer("cairn.db")
        if await db.ping(cfg.database_url, cfg.ready_timeout_seconds, tracer):
            return Health(status="ok")
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return Health(status="unavailable")

    return app

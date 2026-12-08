"""The Cairn API application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, Request, Response, status
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel

from cairn import db
from cairn.cmdb.api import router as cmdb_router
from cairn.config import Settings
from cairn.jobs.api import router as jobs_router
from cairn.observability import ObservabilityMiddleware
from cairn.telemetry import Telemetry
from cairn.ui import router as ui_router


class Health(BaseModel):
    """Body of `/healthz` and `/readyz`."""

    status: Literal["ok", "unavailable"]


def create_app(settings: Settings | None = None, telemetry: Telemetry | None = None) -> FastAPI:
    """Build the app. Without arguments, settings come from the environment when the server starts.

    Creating the app needs no environment and no database, so the OpenAPI document can be generated anywhere.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = settings or Settings.from_env()
        owned = telemetry is None
        app.state.telemetry = telemetry or Telemetry.create(app.state.settings)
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
                yield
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

    app.add_middleware(ObservabilityMiddleware)
    app.include_router(cmdb_router)
    app.include_router(jobs_router)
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

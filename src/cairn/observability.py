"""ASGI middleware: one server span, request metrics and one structured log line per HTTP request."""

import logging
import time

from opentelemetry.propagate import extract
from opentelemetry.trace import SpanKind, Status, StatusCode
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from cairn.telemetry import LOGGER_NAME, Telemetry

log = logging.getLogger(f"{LOGGER_NAME}.http")


class _Instruments:
    """The tracer and metric instruments of one `Telemetry`."""

    def __init__(self, telemetry: Telemetry) -> None:
        self.tracer = telemetry.tracer_provider.get_tracer("cairn.http")
        meter = telemetry.meter_provider.get_meter("cairn.http")
        self.duration = meter.create_histogram(
            "http.server.request.duration", unit="s", description="Duration of HTTP server requests"
        )
        self.active = meter.create_up_down_counter(
            "http.server.active_requests", unit="{request}", description="In-flight HTTP server requests"
        )


class ObservabilityMiddleware:
    """Instrument every HTTP request; the span is current while the app runs, so logs carry its trace id.

    The telemetry is read from `app.state.telemetry`, set by the lifespan: the middleware stack is built
    before the lifespan runs, so nothing can be captured at construction.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._instruments: _Instruments | None = None
        self._source: Telemetry | None = None

    def _for(self, telemetry: Telemetry) -> _Instruments:
        if self._instruments is None or self._source is not telemetry:
            self._instruments, self._source = _Instruments(telemetry), telemetry
        return self._instruments

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        ins = self._for(scope["app"].state.telemetry)
        method: str = scope["method"]
        path: str = scope["path"]
        status = 500
        # W3C `traceparent`/`tracestate` of the caller, so this span joins the caller's trace.
        carrier = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        parent = extract(carrier)
        start = time.perf_counter()
        ins.active.add(1, {"http.request.method": method})

        async def send_wrapper(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
            await send(message)

        with ins.tracer.start_as_current_span(method, kind=SpanKind.SERVER, context=parent) as span:
            span.set_attribute("http.request.method", method)
            span.set_attribute("url.path", path)
            try:
                await self.app(scope, receive, send_wrapper)
            except Exception:
                span.set_status(Status(StatusCode.ERROR))
                log.exception("unhandled error", extra={"http_method": method, "http_path": path})
                raise
            finally:
                elapsed = time.perf_counter() - start
                # Only a matched route template is a bounded label; an unmatched path (404) must not
                # become a span name or a metric attribute, or URL scans would create endless series.
                template: str | None = getattr(scope.get("route"), "path", None)
                span.set_attribute("http.response.status_code", status)
                if template is not None:
                    span.update_name(f"{method} {template}")
                    span.set_attribute("http.route", template)
                if status >= 500:
                    span.set_status(Status(StatusCode.ERROR))
                attrs: dict[str, str | int] = {"http.request.method": method, "http.response.status_code": status}
                if template is not None:
                    attrs["http.route"] = template
                ins.duration.record(elapsed, attrs)
                ins.active.add(-1, {"http.request.method": method})
                log.info(
                    "request served",
                    extra={"http_method": method, "http_path": path, "http_status": status, "duration_s": elapsed},
                )

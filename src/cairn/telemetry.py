"""OpenTelemetry wiring: traces, metrics and logs, exported over OTLP/HTTP.

Providers are built per `Telemetry` instance (never installed globally), so tests can inject in-memory
exporters and several apps can coexist in one process. Without `OTEL_EXPORTER_OTLP_ENDPOINT` nothing is
exported, but JSON logs with the trace id still go to stderr.
"""

import json
import logging
import sys
import warnings
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import BatchLogRecordProcessor, LogRecordExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader, PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter

from cairn.config import Settings

with warnings.catch_warnings():  # the handler still imports opentelemetry._logs, deprecated since 1.46
    warnings.simplefilter("ignore", DeprecationWarning)
    from opentelemetry.instrumentation.logging.handler import LoggingHandler

LOGGER_NAME = "cairn"
_STD_ATTRS = set(vars(logging.makeLogRecord({}))) | {"message", "asctime", "taskName"}


class JsonFormatter(logging.Formatter):
    """One JSON object per line, carrying the id of the current trace and span."""

    def format(self, record: logging.LogRecord) -> str:
        ctx = trace.get_current_span().get_span_context()
        doc: dict[str, object] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if ctx.is_valid:
            doc["trace_id"] = format(ctx.trace_id, "032x")
            doc["span_id"] = format(ctx.span_id, "016x")
        doc.update({k: v for k, v in vars(record).items() if k not in _STD_ATTRS})
        if record.exc_info:
            doc["exception"] = self.formatException(record.exc_info)
        return json.dumps(doc, default=str)


@dataclass
class Telemetry:
    """The three OpenTelemetry providers of one service instance."""

    tracer_provider: TracerProvider
    meter_provider: MeterProvider
    logger_provider: LoggerProvider
    _handlers: list[logging.Handler] = field(default_factory=list)

    @classmethod
    def create(
        cls,
        settings: Settings,
        *,
        span_exporters: Sequence[SpanExporter] = (),
        metric_readers: Sequence[MetricReader] = (),
        log_exporters: Sequence[LogRecordExporter] = (),
    ) -> Telemetry:
        """Wire providers; add the OTLP exporters when an endpoint is configured; configure the `cairn` logger."""
        resource = Resource.create({"service.name": settings.service_name})
        tracer_provider = TracerProvider(resource=resource)
        readers = list(metric_readers)
        logger_provider = LoggerProvider(resource=resource)
        spans = list(span_exporters)
        logs = list(log_exporters)
        if settings.otlp_endpoint:  # the exporters read OTEL_EXPORTER_OTLP_* themselves
            spans.append(OTLPSpanExporter())
            readers.append(PeriodicExportingMetricReader(OTLPMetricExporter()))
            logs.append(OTLPLogExporter())
        for span_exporter in spans:
            tracer_provider.add_span_processor(BatchSpanProcessor(span_exporter))
        for log_exporter in logs:
            logger_provider.add_log_record_processor(BatchLogRecordProcessor(log_exporter))
        meter_provider = MeterProvider(resource=resource, metric_readers=readers)

        stderr = logging.StreamHandler(sys.stderr)
        stderr.setFormatter(JsonFormatter())
        otel = LoggingHandler(logger_provider=logger_provider)
        telemetry = cls(tracer_provider, meter_provider, logger_provider, [stderr, otel])
        logger = logging.getLogger(LOGGER_NAME)
        logger.setLevel(settings.log_level)
        logger.propagate = False
        for handler in telemetry._handlers:
            logger.addHandler(handler)
        return telemetry

    def shutdown(self) -> None:
        """Flush and stop every provider; detach the log handlers."""
        logger = logging.getLogger(LOGGER_NAME)
        for handler in self._handlers:
            logger.removeHandler(handler)
        self.tracer_provider.shutdown()
        self.meter_provider.shutdown()
        self.logger_provider.shutdown()

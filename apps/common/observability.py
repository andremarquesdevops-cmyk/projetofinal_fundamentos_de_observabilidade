"""Setup de logs, métricas e traces, usado pelos 3 serviços."""
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone

from flask import Flask, Response, g, request
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.flask import FlaskInstrumentor
from opentelemetry.instrumentation.requests import RequestsInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, Counter, Histogram, generate_latest
from prometheus_client.openmetrics.exposition import CONTENT_TYPE_LATEST as OPENMETRICS_TYPE
from prometheus_client.openmetrics.exposition import generate_latest as generate_openmetrics

SERVICE_NAME = os.getenv("OTEL_SERVICE_NAME", "cafeteria")
IGNORED_PATHS = {"/metrics", "/health"}

# loki reconhece "warn", não "warning"
LEVELS = {
    logging.DEBUG: "debug",
    logging.INFO: "info",
    logging.WARNING: "warn",
    logging.ERROR: "error",
    logging.CRITICAL: "critical",
}

HTTP_REQUESTS = Counter("http_requests_total", "Total de requisições HTTP", ["method", "route", "status"])
HTTP_DURATION = Histogram(
    "http_request_duration_seconds",
    "Duração das requisições HTTP",
    ["method", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2.5, 5),
)


class JsonFormatter(logging.Formatter):
    RESERVED = set(vars(logging.LogRecord("", 0, "", 0, "", (), None))) | {"message"}

    def format(self, record):
        data = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": LEVELS.get(record.levelno, record.levelname.lower()),
            "service": SERVICE_NAME,
            "logger": record.name,
            "msg": record.getMessage(),
        }

        ctx = trace.get_current_span().get_span_context()
        if ctx.is_valid:
            data["trace_id"] = format(ctx.trace_id, "032x")
            data["span_id"] = format(ctx.span_id, "016x")

        for k, v in record.__dict__.items():
            if k not in self.RESERVED and not k.startswith("_"):
                data[k] = v

        if record.exc_info:
            data["exception"] = self.formatException(record.exc_info)

        # sem espaço depois do ":" pra bater com a regex do derivedFields
        return json.dumps(data, separators=(",", ":"), ensure_ascii=False, default=str)


def setup_logging():
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())
    logging.getLogger("gunicorn.access").disabled = True
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    return logging.getLogger(SERVICE_NAME)


def setup_tracing():
    resource = Resource.create({
        "service.name": SERVICE_NAME,
        "service.namespace": "cafeteria",
        "service.version": os.getenv("APP_VERSION", "1.0.0"),
        "deployment.environment": os.getenv("DEPLOY_ENV", "local"),
    })
    provider = TracerProvider(resource=resource)
    # endpoint vem de OTEL_EXPORTER_OTLP_ENDPOINT
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    # injeta o traceparent nas chamadas entre os serviços
    RequestsInstrumentor().instrument()


def trace_exemplar():
    ctx = trace.get_current_span().get_span_context()
    if ctx.is_valid and ctx.trace_flags.sampled:
        return {"trace_id": format(ctx.trace_id, "032x")}
    return None


def init_observability(app: Flask):
    logger = setup_logging()
    setup_tracing()
    FlaskInstrumentor().instrument_app(app, excluded_urls="metrics,health")
    access_log = logging.getLogger("http.access")

    @app.before_request
    def start_timer():
        g.start = time.perf_counter()

    @app.after_request
    def record_request(response):
        if request.path in IGNORED_PATHS:
            return response

        elapsed = time.perf_counter() - g.get("start", time.perf_counter())
        # template da rota, não o path (evita uma série por id)
        route = request.url_rule.rule if request.url_rule else "desconhecida"
        status = response.status_code
        exemplar = trace_exemplar()

        HTTP_REQUESTS.labels(request.method, route, str(status)).inc(exemplar=exemplar)
        HTTP_DURATION.labels(request.method, route).observe(elapsed, exemplar=exemplar)

        if status >= 500:
            level = logging.ERROR
        elif status >= 400:
            level = logging.WARNING
        else:
            level = logging.INFO

        access_log.log(level, f"{request.method} {request.path} -> {status}", extra={
            "http_method": request.method,
            "http_route": route,
            "http_path": request.path,
            "http_status": status,
            "duration_ms": round(elapsed * 1000, 2),
        })
        return response

    @app.get("/metrics")
    def metrics():
        # exemplars só saem no formato openmetrics
        if "application/openmetrics-text" in request.headers.get("Accept", ""):
            return Response(generate_openmetrics(REGISTRY), mimetype=OPENMETRICS_TYPE)
        return Response(generate_latest(), mimetype=CONTENT_TYPE_LATEST)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    logger.info("app iniciada", extra={"otlp_endpoint": os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")})
    return logger


def tracer():
    return trace.get_tracer(SERVICE_NAME)

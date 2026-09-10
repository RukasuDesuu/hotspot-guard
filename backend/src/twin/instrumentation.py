"""Minimal observability wiring required from Fase 1 on (plano §8).

Structured JSON logs plus a Prometheus `/metrics` endpoint, so that a
failure always leaves a trace to reason about before it is fixed.
"""

import json
import logging
import os
import time
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

# Fields already present on every LogRecord; anything else attached to a
# record is treated as caller-supplied structured context.
_STANDARD_LOGRECORD_KEYS = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {
    "message",
    "asctime",
}


class JsonFormatter(logging.Formatter):
    """Render a LogRecord as a single-line JSON object."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        # Merge structured context passed via `logger.info(..., extra={...})`.
        for key, value in record.__dict__.items():
            if key not in _STANDARD_LOGRECORD_KEYS:
                payload[key] = value
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging() -> None:
    """Send the root logger through the JSON formatter once.

    Level comes from ``TWIN_LOG_LEVEL`` (default ``INFO``); setting it to
    ``DEBUG`` is the flag that plano §8 asks for.
    """
    level_name = os.getenv("TWIN_LOG_LEVEL", "INFO").upper()
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(getattr(logging, level_name, logging.INFO))


REQUESTS = Counter(
    "twin_requests_total",
    "HTTP requests served by the backend.",
    ["method", "path", "status"],
)
REQUEST_LATENCY = Histogram(
    "twin_request_latency_seconds",
    "Wall-clock time spent handling a request.",
    ["method", "path"],
)
RESIDUAL_OIL = Gauge("twin_residual_oil", "Latest top-oil residual (plant - twin) [K].")
RESIDUAL_HS = Gauge("twin_residual_hs", "Latest hot-spot residual (plant - twin) [K].")
LIFE_CONSUMED = Gauge("twin_life_consumed_hours", "Accumulated insulation life consumed [h].")

_request_log = logging.getLogger("twin.request")


def install_instrumentation(app: FastAPI) -> None:
    """Attach the request middleware and the ``GET /metrics`` route."""

    @app.middleware("http")
    async def _instrument(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        start = time.perf_counter()
        response = await call_next(request)
        duration = time.perf_counter() - start
        # `route.path` keeps the templated form (no path params leaking as labels);
        # fall back to the raw path for unmatched requests.
        route = request.scope.get("route")
        path = getattr(route, "path", request.url.path)
        REQUESTS.labels(request.method, path, str(response.status_code)).inc()
        REQUEST_LATENCY.labels(request.method, path).observe(duration)
        _request_log.info(
            "request",
            extra={
                "method": request.method,
                "path": path,
                "status": response.status_code,
                "duration_ms": round(duration * 1000, 3),
            },
        )
        return response

    @app.get("/metrics")
    def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

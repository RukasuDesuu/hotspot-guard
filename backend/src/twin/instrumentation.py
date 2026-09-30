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


# uvicorn ships its own handlers and sets ``propagate = False``, so without
# this its access/error lines would stay plain text in the middle of the JSON
# stream and half of stdout would be unparseable for whoever ingests it.
_UVICORN_LOGGERS = ("uvicorn", "uvicorn.access", "uvicorn.error")


def configure_logging() -> None:
    """Send the root logger through the JSON formatter once.

    Level comes from ``TWIN_LOG_LEVEL`` (default ``INFO``); setting it to
    ``DEBUG`` is the flag that plano §8 asks for. An unknown value warns and
    falls back to ``INFO``: silently degrading the debug flag to INFO is the
    costliest failure mode for an observability module — you turn it on to
    investigate something, see no DEBUG lines, and blame the code instead of
    the typo. Crashing the whole backend over a misspelled env var would be
    worse, hence warn-and-continue rather than letting ``setLevel`` raise.
    """
    requested = os.getenv("TWIN_LOG_LEVEL", "INFO").upper()
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    known_levels = logging.getLevelNamesMapping()
    root.setLevel(known_levels.get(requested, logging.INFO))
    for name in _UVICORN_LOGGERS:
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers = []
        uvicorn_logger.propagate = True
    if requested not in known_levels:
        logging.getLogger(__name__).warning(
            "unknown_log_level",
            extra={"requested": requested, "using": "INFO", "env": "TWIN_LOG_LEVEL"},
        )


REQUESTS = Counter(
    "twin_requests_total",
    "HTTP requests served by the backend.",
    ["method", "path", "status"],
)
REQUEST_LATENCY = Histogram(
    "twin_request_latency_seconds",
    "Wall-clock time spent handling a request.",
    ["method", "path"],
    # Gate 1 -> 2 is a median round-trip under 200 ms, which falls in the gap
    # between the 0.1 and 0.25 default buckets — those cannot tell 110 ms from
    # 240 ms. Densify around the target so this histogram can answer the gate.
    buckets=(0.01, 0.025, 0.05, 0.1, 0.15, 0.2, 0.3, 0.5, 1.0, 2.5, float("inf")),
)
# Exported at 0.0 until Fase 2 feeds them. A gauge reading 0.0 is *not*
# distinguishable from "residual is zero, no fault" — do not alarm on these
# three before Fase 2 (noted in CHANGELOG.md for whoever builds the panels).
RESIDUAL_OIL = Gauge("twin_residual_oil", "Latest top-oil residual (plant - twin) [K].")
RESIDUAL_HS = Gauge("twin_residual_hs", "Latest hot-spot residual (plant - twin) [K].")
LIFE_CONSUMED = Gauge("twin_life_consumed_hours", "Accumulated insulation life consumed [h].")

_request_log = logging.getLogger("twin.request")


# Label used when no route matched. The raw path of an unmatched request is
# caller-controlled, so using it would mint a new time series per 404 and grow
# the registry without bound in a long-lived process.
UNMATCHED_PATH = "<unmatched>"


def _label_path(request: Request) -> str:
    """Metric/log label for a request: templated route path, or a fixed stand-in.

    Only readable after the route has been resolved downstream, hence the reads
    of ``request.scope`` below happen after ``call_next``.
    """
    route = request.scope.get("route")
    return str(getattr(route, "path", UNMATCHED_PATH))


def install_instrumentation(app: FastAPI) -> None:
    """Attach the request middleware and the ``GET /metrics`` route."""

    @app.middleware("http")
    async def _instrument(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        start = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            # Starlette's ServerErrorMiddleware sits *outside* this one, so an
            # unhandled exception turns into a 500 only after it has passed
            # through here. Without this branch the one failure that most needs
            # a trace would leave neither a metric nor a log line (plano §8).
            duration = time.perf_counter() - start
            path = _label_path(request)
            REQUESTS.labels(request.method, path, "500").inc()
            REQUEST_LATENCY.labels(request.method, path).observe(duration)
            _request_log.error(
                "request_failed",
                exc_info=True,
                extra={
                    "method": request.method,
                    "path": path,
                    "status": 500,
                    "duration_ms": round(duration * 1000, 3),
                },
            )
            raise
        duration = time.perf_counter() - start
        path = _label_path(request)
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

    # Operational endpoint, not part of the versioned /twin/* contract, so it
    # stays out of the schema that tarefa 1.6 froze.
    @app.get("/metrics", include_in_schema=False)
    def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

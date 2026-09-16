import json
import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from prometheus_client import CONTENT_TYPE_LATEST

from twin.api import app
from twin.instrumentation import UNMATCHED_PATH, JsonFormatter, install_instrumentation

client = TestClient(app)

METRIC_NAMES = [
    "twin_requests_total",
    "twin_request_latency_seconds",
    "twin_residual_oil",
    "twin_residual_hs",
    "twin_life_consumed_hours",
]


def test_json_formatter_emits_parseable_json_with_core_fields() -> None:
    record = logging.LogRecord(
        name="twin.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="hello",
        args=(),
        exc_info=None,
    )
    payload = json.loads(JsonFormatter().format(record))
    assert payload["level"] == "INFO"
    assert payload["logger"] == "twin.test"
    assert payload["msg"] == "hello"
    assert "ts" in payload


def test_json_formatter_includes_extra_fields() -> None:
    record = logging.LogRecord(
        name="twin.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="request",
        args=(),
        exc_info=None,
    )
    record.path = "/twin/step"
    record.duration_ms = 4.2
    payload = json.loads(JsonFormatter().format(record))
    assert payload["path"] == "/twin/step"
    assert payload["duration_ms"] == 4.2


def test_metrics_endpoint_serves_prometheus_text() -> None:
    response = client.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(CONTENT_TYPE_LATEST.split(";")[0])
    for name in METRIC_NAMES:
        assert name in response.text


def test_requests_are_counted_by_method_path_and_status() -> None:
    client.get("/health")
    body = client.get("/metrics").text
    assert 'twin_requests_total{method="GET",path="/health",status="200"}' in body


def test_life_and_residual_gauges_are_exported_at_zero() -> None:
    # INFRA-1 only provides the instruments; Fase 2 feeds them real values.
    body = client.get("/metrics").text
    assert "twin_life_consumed_hours 0.0" in body
    assert "twin_residual_oil 0.0" in body


def test_request_middleware_logs_one_info_record(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="twin.request"):
        client.get("/health")
    records = [r for r in caplog.records if r.name == "twin.request"]
    assert len(records) == 1
    assert records[0].levelno == logging.INFO
    assert records[0].path == "/health"  # type: ignore[attr-defined]


def _app_with_failing_route() -> FastAPI:
    """A minimal instrumented app whose only route raises."""
    failing = FastAPI()
    install_instrumentation(failing)

    @failing.get("/boom")
    def boom() -> None:
        raise RuntimeError("boom")

    return failing


def test_unhandled_exception_is_logged_and_counted(caplog: pytest.LogCaptureFixture) -> None:
    # The 500 path is the one instrumentation exists for: it must not be the
    # one that goes unrecorded (plano §8).
    boom_client = TestClient(_app_with_failing_route(), raise_server_exceptions=False)
    with caplog.at_level(logging.ERROR, logger="twin.request"):
        response = boom_client.get("/boom")
    assert response.status_code == 500
    records = [r for r in caplog.records if r.name == "twin.request"]
    assert len(records) == 1
    assert records[0].levelno == logging.ERROR
    assert records[0].status == 500  # type: ignore[attr-defined]
    assert records[0].exc_info is not None  # traceback lands in the JSON `exc` field
    body = client.get("/metrics").text
    assert 'twin_requests_total{method="GET",path="/boom",status="500"}' in body


def test_unmatched_paths_collapse_into_a_single_label() -> None:
    # Unbounded label cardinality is a memory leak in a long-lived process.
    for i in range(3):
        assert client.get(f"/nope/{i}").status_code == 404
    body = client.get("/metrics").text
    assert f'twin_requests_total{{method="GET",path="{UNMATCHED_PATH}",status="404"}} 3.0' in body
    assert "/nope/0" not in body

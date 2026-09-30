import json
import logging
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from prometheus_client import CONTENT_TYPE_LATEST

from twin.api import app
from twin.instrumentation import (
    _UVICORN_LOGGERS,
    UNMATCHED_PATH,
    JsonFormatter,
    configure_logging,
    install_instrumentation,
)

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


@pytest.fixture
def isolated_logging() -> Iterator[None]:
    """Restore global logging state around tests that call configure_logging().

    configure_logging() rewires the root logger and the uvicorn loggers by
    design; without this, whichever test ran last would dictate the logging
    setup for the rest of the session.
    """
    root = logging.getLogger()
    saved = [(root, root.handlers[:], root.level, root.propagate)] + [
        (logger, logger.handlers[:], logger.level, logger.propagate)
        for logger in (logging.getLogger(name) for name in _UVICORN_LOGGERS)
    ]
    try:
        yield
    finally:
        for logger, handlers, level, propagate in saved:
            logger.handlers = handlers
            logger.level = level
            logger.propagate = propagate


def test_unknown_log_level_warns_and_falls_back_to_info(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], isolated_logging: None
) -> None:
    # A typo must not silently degrade the debug flag to INFO. Asserted on the
    # real stream rather than via caplog: configure_logging() replaces the root
    # handlers, which is exactly the handler caplog installs.
    monkeypatch.setenv("TWIN_LOG_LEVEL", "TRACE")
    configure_logging()
    assert logging.getLogger().level == logging.INFO
    warnings = [
        json.loads(line)
        for line in capsys.readouterr().err.splitlines()
        if "unknown_log_level" in line
    ]
    assert len(warnings) == 1
    assert warnings[0]["level"] == "WARNING"
    assert warnings[0]["requested"] == "TRACE"
    assert warnings[0]["using"] == "INFO"


def test_known_log_level_is_applied_without_warning(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], isolated_logging: None
) -> None:
    monkeypatch.setenv("TWIN_LOG_LEVEL", "debug")
    configure_logging()
    assert logging.getLogger().level == logging.DEBUG
    assert "unknown_log_level" not in capsys.readouterr().err


def test_uvicorn_loggers_propagate_to_the_json_root(
    monkeypatch: pytest.MonkeyPatch, isolated_logging: None
) -> None:
    # Otherwise uvicorn's access log stays plain text in the middle of the JSON.
    monkeypatch.setenv("TWIN_LOG_LEVEL", "INFO")
    for name in _UVICORN_LOGGERS:
        logging.getLogger(name).handlers = [logging.StreamHandler()]
        logging.getLogger(name).propagate = False
    configure_logging()
    for name in _UVICORN_LOGGERS:
        assert logging.getLogger(name).handlers == []
        assert logging.getLogger(name).propagate is True


def test_latency_buckets_resolve_the_gate_threshold() -> None:
    # Gate 1 -> 2 is a median under 200 ms: the default buckets jump 0.1 -> 0.25
    # and cannot answer it.
    body = client.get("/metrics").text
    assert 'twin_request_latency_seconds_bucket{le="0.2",' in body
    assert 'twin_request_latency_seconds_bucket{le="0.15",' in body


def test_metrics_is_absent_from_the_openapi_contract() -> None:
    # /metrics is operational; the frozen schema is the /twin/* contract only.
    assert "/metrics" not in client.get("/openapi.json").json()["paths"]

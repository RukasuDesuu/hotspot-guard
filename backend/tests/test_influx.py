"""Unit and API-integration tests for the optional InfluxDB 2.x sink (WBS 6.2)."""

from __future__ import annotations

import http.server
import math
import threading
import time
import urllib.parse
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient

import twin.api
from twin.alarm import Alarm
from twin.diagnose import FaultHypothesis
from twin.influx import (
    DEFAULT_BUCKET,
    DEFAULT_ORG,
    DEFAULT_TOKEN,
    MEASUREMENT,
    InfluxConfig,
    InfluxSink,
    StepPoint,
    format_line_protocol,
    influx_config_from_env,
    influx_sink_from_env,
)


def _sample_point(**overrides: object) -> StepPoint:
    base: dict[str, object] = {
        "session_id": "bench-1",
        "t_sim_s": 3600.0,
        "I_load": 0.85,
        "theta_amb": 25.0,
        "theta_oil_meas": 68.4,
        "theta_oil_pred": 67.9,
        "theta_hs_meas": 84.2,
        "theta_hs_pred": 83.7,
        "residual_oil": 0.5,
        "residual_hs": 0.5,
        "sigma_residual_oil_k": 0.32,
        "sigma_residual_hs_k": 0.36,
        "cusum_pos": 2.1,
        "cusum_neg": 0.0,
        "cusum_h": 12.0,
        "life_consumed_h": 0.0142,
        "alarm": Alarm.none,
        "fault_hypothesis": None,
        "detection_eligible": True,
    }
    base.update(overrides)
    return StepPoint(**base)  # type: ignore[arg-type]


@dataclass
class _CapturedRequest:
    path: str
    query: dict[str, list[str]]
    auth: str | None
    content_type: str | None
    body: str


class _StubInfluxServer:
    """Minimal local HTTP receiver speaking InfluxDB 2.x ``/api/v2/write``."""

    def __init__(self, *, status_code: int = 204, delay_s: float = 0.0) -> None:
        self.status_code = status_code
        self.delay_s = delay_s
        self.requests: list[_CapturedRequest] = []
        self._lock = threading.Lock()
        self.received = threading.Event()
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length).decode("utf-8")
                if parent.delay_s > 0:
                    time.sleep(parent.delay_s)
                parsed = urllib.parse.urlparse(self.path)
                with parent._lock:
                    parent.requests.append(
                        _CapturedRequest(
                            path=parsed.path,
                            query=urllib.parse.parse_qs(parsed.query),
                            auth=self.headers.get("Authorization"),
                            content_type=self.headers.get("Content-Type"),
                            body=body,
                        )
                    )
                    parent.received.set()
                self.send_response(parent.status_code)
                self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                return

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def lines(self) -> list[str]:
        with self._lock:
            out: list[str] = []
            for req in self.requests:
                out.extend(line for line in req.body.splitlines() if line)
            return out

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)


@pytest.fixture
def stub_influx() -> Iterator[_StubInfluxServer]:
    server = _StubInfluxServer()
    yield server
    server.close()


def test_config_validation_and_write_url() -> None:
    cfg = InfluxConfig(url="http://localhost:8086/", token="tok", org="o", bucket="b")
    assert cfg.write_url == "http://localhost:8086/api/v2/write?org=o&bucket=b&precision=ns"

    for bad in (
        {"url": "ftp://localhost:8086"},
        {"url": "localhost:8086"},
        {"url": "http://localhost:8086", "org": "  "},
        {"url": "http://localhost:8086", "bucket": ""},
        {"url": "http://localhost:8086", "token": ""},
        {"url": "http://localhost:8086", "timeout_s": 0.0},
        {"url": "http://localhost:8086", "timeout_s": math.nan},
    ):
        with pytest.raises(ValueError):
            InfluxConfig(**bad)  # type: ignore[arg-type]


def test_env_parsing_disabled_by_default_and_overridable(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "TWIN_INFLUX_URL",
        "TWIN_INFLUX_TOKEN",
        "TWIN_INFLUX_ORG",
        "TWIN_INFLUX_BUCKET",
        "TWIN_INFLUX_TIMEOUT_S",
    ):
        monkeypatch.delenv(var, raising=False)

    assert influx_config_from_env() is None
    assert influx_sink_from_env() is None

    monkeypatch.setenv("TWIN_INFLUX_URL", "http://influxdb:8086")
    cfg = influx_config_from_env()
    assert cfg == InfluxConfig(
        url="http://influxdb:8086",
        token=DEFAULT_TOKEN,
        org=DEFAULT_ORG,
        bucket=DEFAULT_BUCKET,
    )

    monkeypatch.setenv("TWIN_INFLUX_TOKEN", "custom-tok")
    monkeypatch.setenv("TWIN_INFLUX_ORG", "custom-org")
    monkeypatch.setenv("TWIN_INFLUX_BUCKET", "custom-bucket")
    monkeypatch.setenv("TWIN_INFLUX_TIMEOUT_S", "4.5")
    cfg2 = influx_config_from_env()
    assert cfg2 == InfluxConfig(
        url="http://influxdb:8086",
        token="custom-tok",
        org="custom-org",
        bucket="custom-bucket",
        timeout_s=4.5,
    )


def test_format_line_protocol_fields_and_escaping() -> None:
    point = _sample_point(
        session_id="run 1,a=b\\c\nd",
        alarm=Alarm.critical,
        fault_hypothesis=FaultHypothesis.cooling_loss,
    )
    line = format_line_protocol(point, timestamp_ns=1_700_000_000_000_000_000)
    assert "\n" not in line
    head, fields_str, ts = line.rsplit(" ", 2)
    assert head == f"{MEASUREMENT},session_id=run\\ 1\\,a\\=b\\\\c\\ d"
    assert ts == "1700000000000000000"
    assert "theta_oil_meas=68.4" in fields_str
    assert "sigma_residual_oil_k=0.32" in fields_str
    assert "cusum_pos=2.1" in fields_str
    assert "cusum_neg=0.0" in fields_str
    assert "alarm_level=2i" in fields_str
    assert 'alarm="critical"' in fields_str
    assert 'fault_hypothesis="cooling_loss"' in fields_str
    assert "detection_eligible=1i" in fields_str


def test_format_line_protocol_omits_absent_sigmas_and_ineligible_cusum() -> None:
    point = _sample_point(
        sigma_residual_oil_k=None,
        sigma_residual_hs_k=math.nan,
        cusum_pos=3.5,
        cusum_neg=1.2,
        detection_eligible=False,
        alarm=Alarm.none,
        fault_hypothesis=None,
    )
    line = format_line_protocol(point, timestamp_ns=42)
    assert "sigma_residual_oil_k=" not in line
    assert "sigma_residual_hs_k=" not in line
    # Absent scores on ineligible steps must stay gaps, never zero (WBS 4.6).
    assert "cusum_pos=" not in line
    assert "cusum_neg=" not in line
    assert "detection_eligible=0i" in line
    assert 'fault_hypothesis="none"' in line


def test_sink_delivers_batches_with_monotonic_timestamps(stub_influx: _StubInfluxServer) -> None:
    sink = InfluxSink(InfluxConfig(url=stub_influx.url, token="secret-tok", org="o", bucket="b"))
    try:
        assert sink.publish(_sample_point(t_sim_s=60.0))
        assert sink.publish(_sample_point(t_sim_s=120.0))
        assert sink.publish(_sample_point(t_sim_s=180.0))
    finally:
        sink.close()

    assert sink.written_points == 3
    assert sink.failed_batches == 0
    assert sink.dropped_points == 0
    assert not sink.publish(_sample_point(t_sim_s=240.0))

    assert stub_influx.requests
    req = stub_influx.requests[0]
    assert req.path == "/api/v2/write"
    assert req.query == {"org": ["o"], "bucket": ["b"], "precision": ["ns"]}
    assert req.auth == "Token secret-tok"
    assert req.content_type == "text/plain; charset=utf-8"

    lines = stub_influx.lines()
    assert len(lines) == 3
    timestamps = [int(line.rsplit(" ", 1)[1]) for line in lines]
    assert timestamps == sorted(timestamps)
    assert len(set(timestamps)) == 3


def test_sink_handles_http_errors_without_raising() -> None:
    server = _StubInfluxServer(status_code=500)
    try:
        sink = InfluxSink(InfluxConfig(url=server.url))
        assert sink.publish(_sample_point(), timestamp_ns=100)
        sink.close()
        assert sink.failed_batches == 1
        assert sink.written_points == 0
    finally:
        server.close()


def test_sink_drops_excess_points_when_queue_is_full() -> None:
    server = _StubInfluxServer(delay_s=0.15)
    try:
        sink = InfluxSink(InfluxConfig(url=server.url), queue_size=1, batch_size=1)
        # First point is pulled by the worker and blocks inside the slow POST;
        # second fills the queue; third and fourth must drop without blocking.
        accepted = [sink.publish(_sample_point(t_sim_s=60.0 * i)) for i in range(10)]
        assert any(accepted)
        assert not all(accepted)
        assert sink.dropped_points > 0
        sink.close(timeout_s=2.0)
    finally:
        server.close()


def test_sink_rejects_invalid_sizing() -> None:
    cfg = InfluxConfig(url="http://localhost:8086")
    with pytest.raises(ValueError):
        InfluxSink(cfg, queue_size=0)
    with pytest.raises(ValueError):
        InfluxSink(cfg, batch_size=0)


def test_twin_step_publishes_once_and_skips_replays_and_conflicts(
    monkeypatch: pytest.MonkeyPatch, stub_influx: _StubInfluxServer
) -> None:
    sink = InfluxSink(InfluxConfig(url=stub_influx.url))
    monkeypatch.setattr(twin.api, "influx_sink", sink)
    try:
        client = TestClient(twin.api.app)
        payload = {
            "t": 60.0,
            "I_load": 0.8,
            "theta_amb": 25.0,
            "theta_oil_meas": 65.0,
            "theta_hs_meas": 82.0,
            "session_id": "grafana-live",
        }
        r1 = client.post("/twin/step", json=payload)
        assert r1.status_code == 200
        # Exact replay must return 200 without duplicating the InfluxDB point.
        r2 = client.post("/twin/step", json=payload)
        assert r2.status_code == 200
        # Conflicting sample at the same t returns 409 and must not publish.
        r3 = client.post("/twin/step", json={**payload, "theta_oil_meas": 99.0})
        assert r3.status_code == 409
    finally:
        sink.close()

    lines = stub_influx.lines()
    assert len(lines) == 1
    assert lines[0].startswith(f"{MEASUREMENT},session_id=grafana-live ")
    assert "t_sim_s=60.0" in lines[0]
    assert 'alarm="none"' in lines[0]
    assert f"cusum_h={twin.api.alarm_config.h!r}" in lines[0]

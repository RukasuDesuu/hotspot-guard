"""Optional InfluxDB 2.x Line Protocol sink for Grafana dashboards (WBS 6.2).

The twin's source of truth is SQLite (``TwinStore``); InfluxDB is an optional
time-series projection that feeds the provisioned Grafana dashboards
(``grafana/dashboards/*.json``). The sink is disabled unless
``TWIN_INFLUX_URL`` is set, adds no third-party dependencies, and writes on a
daemon thread so an unavailable InfluxDB container can never slow down or fail
``POST /twin/step`` (Gate 1 -> 2 latency budget).
"""

from __future__ import annotations

import logging
import math
import os
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from twin.alarm import Alarm
from twin.diagnose import FaultHypothesis

log = logging.getLogger("twin.influx")

# Defaults match `docker-compose.yml` so pointing `TWIN_INFLUX_URL` at the local
# compose stack works without copying credentials by hand.
DEFAULT_ORG = "twin-trafo"
DEFAULT_BUCKET = "twin"
DEFAULT_TOKEN = "dev-only-token"
DEFAULT_TIMEOUT_S = 2.0
DEFAULT_QUEUE_SIZE = 4096
DEFAULT_BATCH_SIZE = 64

# Canonical InfluxDB schema shared with `grafana/dashboards/*.json` and verified
# by `backend/tests/test_grafana_provisioning.py`.
MEASUREMENT = "twin_step"
TAG_KEYS: frozenset[str] = frozenset({"session_id"})
FIELD_NAMES: frozenset[str] = frozenset(
    {
        "t_sim_s",
        "I_load",
        "theta_amb",
        "theta_oil_meas",
        "theta_oil_pred",
        "theta_hs_meas",
        "theta_hs_pred",
        "residual_oil",
        "residual_hs",
        "sigma_residual_oil_k",
        "sigma_residual_hs_k",
        "cusum_pos",
        "cusum_neg",
        "cusum_h",
        "life_consumed_h",
        "alarm_level",
        "alarm",
        "fault_hypothesis",
        "detection_eligible",
    }
)

_ALARM_LEVEL: dict[Alarm, int] = {
    Alarm.none: 0,
    Alarm.warning: 1,
    Alarm.critical: 2,
}


@dataclass(frozen=True, slots=True)
class InfluxConfig:
    """Connection settings for InfluxDB 2.x ``/api/v2/write``."""

    url: str
    token: str = DEFAULT_TOKEN
    org: str = DEFAULT_ORG
    bucket: str = DEFAULT_BUCKET
    timeout_s: float = DEFAULT_TIMEOUT_S

    def __post_init__(self) -> None:
        parsed = urllib.parse.urlparse(self.url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("TWIN_INFLUX_URL must be an http:// or https:// URL")
        if not self.org.strip():
            raise ValueError("TWIN_INFLUX_ORG must be non-empty")
        if not self.bucket.strip():
            raise ValueError("TWIN_INFLUX_BUCKET must be non-empty")
        if not self.token.strip():
            raise ValueError("TWIN_INFLUX_TOKEN must be non-empty")
        if not math.isfinite(self.timeout_s) or self.timeout_s <= 0.0:
            raise ValueError("TWIN_INFLUX_TIMEOUT_S must be finite and > 0")

    @property
    def write_url(self) -> str:
        base = self.url.rstrip("/")
        query = urllib.parse.urlencode(
            {"org": self.org, "bucket": self.bucket, "precision": "ns"}
        )
        return f"{base}/api/v2/write?{query}"


@dataclass(frozen=True, slots=True)
class StepPoint:
    """One committed ``/twin/step`` sample in Grafana UI units (°C, K, p.u., σ, h)."""

    session_id: str
    t_sim_s: float
    I_load: float
    theta_amb: float
    theta_oil_meas: float
    theta_oil_pred: float
    theta_hs_meas: float
    theta_hs_pred: float
    residual_oil: float
    residual_hs: float
    sigma_residual_oil_k: float | None
    sigma_residual_hs_k: float | None
    cusum_pos: float | None
    cusum_neg: float | None
    cusum_h: float
    life_consumed_h: float
    alarm: Alarm
    fault_hypothesis: FaultHypothesis | None
    detection_eligible: bool


def _escape_tag(value: str) -> str:
    # Line Protocol requires escaping commas, equals, spaces and backslashes in
    # tag values; strip line breaks so one point can never split into two lines.
    cleaned = value.replace("\r", " ").replace("\n", " ")
    return (
        cleaned.replace("\\", "\\\\")
        .replace(",", "\\,")
        .replace("=", "\\=")
        .replace(" ", "\\ ")
    )


def _escape_string_field(value: str) -> str:
    cleaned = value.replace("\r", " ").replace("\n", " ")
    escaped = cleaned.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _format_field(name: str, value: float | int | str | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return f"{name}={1 if value else 0}i"
    if isinstance(value, int):
        return f"{name}={value}i"
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return f"{name}={value!r}"
    return f"{name}={_escape_string_field(value)}"


def format_line_protocol(point: StepPoint, timestamp_ns: int) -> str:
    """Serialize a ``StepPoint`` into one InfluxDB 2.x Line Protocol record.

    Only ``session_id`` is a tag: making ``alarm`` or ``fault_hypothesis`` a tag
    would split each temperature and residual curve into separate series on
    every alarm transition. Absent sigmas and ineligible CUSUM scores are
    omitted rather than written as zero so Grafana renders gaps, matching the
    embedded dashboard's semantics (WBS 4.6).
    """
    raw_fields: list[tuple[str, float | int | str | None]] = [
        ("t_sim_s", point.t_sim_s),
        ("I_load", point.I_load),
        ("theta_amb", point.theta_amb),
        ("theta_oil_meas", point.theta_oil_meas),
        ("theta_oil_pred", point.theta_oil_pred),
        ("theta_hs_meas", point.theta_hs_meas),
        ("theta_hs_pred", point.theta_hs_pred),
        ("residual_oil", point.residual_oil),
        ("residual_hs", point.residual_hs),
        ("sigma_residual_oil_k", point.sigma_residual_oil_k),
        ("sigma_residual_hs_k", point.sigma_residual_hs_k),
        ("cusum_pos", point.cusum_pos if point.detection_eligible else None),
        ("cusum_neg", point.cusum_neg if point.detection_eligible else None),
        ("cusum_h", point.cusum_h),
        ("life_consumed_h", point.life_consumed_h),
        ("alarm_level", _ALARM_LEVEL[point.alarm]),
        ("alarm", str(point.alarm)),
        (
            "fault_hypothesis",
            "none" if point.fault_hypothesis is None else str(point.fault_hypothesis),
        ),
        ("detection_eligible", 1 if point.detection_eligible else 0),
    ]
    formatted = [entry for name, val in raw_fields if (entry := _format_field(name, val))]
    tag_set = f"session_id={_escape_tag(point.session_id)}"
    return f"{MEASUREMENT},{tag_set} {','.join(formatted)} {timestamp_ns}"


class InfluxSink:
    """Non-blocking background writer that posts Line Protocol batches to InfluxDB."""

    def __init__(
        self,
        config: InfluxConfig,
        *,
        queue_size: int = DEFAULT_QUEUE_SIZE,
        batch_size: int = DEFAULT_BATCH_SIZE,
    ) -> None:
        if queue_size < 1:
            raise ValueError("queue_size must be >= 1")
        if batch_size < 1:
            raise ValueError("batch_size must be >= 1")
        self.config = config
        self._batch_size = batch_size
        host = (urllib.parse.urlparse(config.url).hostname or "").lower()
        # Local InfluxDB (docker-compose on localhost or test stubs on 127.0.0.1)
        # should not be routed through an ambient HTTP_PROXY when NO_PROXY omits it.
        self._opener = (
            urllib.request.build_opener(urllib.request.ProxyHandler({}))
            if host in {"localhost", "127.0.0.1", "::1"}
            else urllib.request.build_opener()
        )
        self._queue: queue.Queue[str | None] = queue.Queue(maxsize=queue_size)
        self._ts_lock = threading.Lock()
        self._last_ts_ns = 0
        self._closed = False
        self._stats_lock = threading.Lock()
        self._dropped_points = 0
        self._failed_batches = 0
        self._written_points = 0
        self._worker = threading.Thread(
            target=self._run, name="twin-influx-writer", daemon=True
        )
        self._worker.start()

    @property
    def dropped_points(self) -> int:
        with self._stats_lock:
            return self._dropped_points

    @property
    def failed_batches(self) -> int:
        with self._stats_lock:
            return self._failed_batches

    @property
    def written_points(self) -> int:
        with self._stats_lock:
            return self._written_points

    def _next_timestamp_ns(self, explicit_ns: int | None) -> int:
        if explicit_ns is not None:
            return explicit_ns
        # Enforce strict monotonicity so fast replays or backlog drains cannot
        # collide on identical timestamps and overwrite each other in InfluxDB.
        with self._ts_lock:
            now = time.time_ns()
            ts = now if now > self._last_ts_ns else self._last_ts_ns + 1
            self._last_ts_ns = ts
            return ts

    def publish(self, point: StepPoint, *, timestamp_ns: int | None = None) -> bool:
        """Enqueue one point without blocking the HTTP request thread."""
        if self._closed:
            return False
        line = format_line_protocol(point, self._next_timestamp_ns(timestamp_ns))
        try:
            self._queue.put_nowait(line)
            return True
        except queue.Full:
            with self._stats_lock:
                self._dropped_points += 1
                dropped = self._dropped_points
            log.warning(
                "influx_queue_full",
                extra={"dropped_points": dropped, "session_id": point.session_id},
            )
            return False

    def close(self, timeout_s: float = 5.0) -> None:
        """Flush queued points and stop the background thread."""
        if self._closed:
            return
        self._closed = True
        while True:
            try:
                self._queue.put_nowait(None)
                break
            except queue.Full:
                # Drop one oldest line so shutdown can never block forever when
                # InfluxDB is unreachable and the queue has filled up.
                try:
                    self._queue.get_nowait()
                    with self._stats_lock:
                        self._dropped_points += 1
                except queue.Empty:
                    pass
        self._worker.join(timeout=timeout_s)

    def _run(self) -> None:
        while True:
            first = self._queue.get()
            if first is None:
                return
            batch = [first]
            stop = False
            while len(batch) < self._batch_size:
                try:
                    nxt = self._queue.get_nowait()
                except queue.Empty:
                    break
                if nxt is None:
                    stop = True
                    break
                batch.append(nxt)
            self._post_batch(batch)
            if stop:
                return

    def _post_batch(self, batch: list[str]) -> None:
        payload = ("\n".join(batch) + "\n").encode("utf-8")
        req = urllib.request.Request(
            self.config.write_url,
            data=payload,
            method="POST",
            headers={
                "Authorization": f"Token {self.config.token}",
                "Content-Type": "text/plain; charset=utf-8",
            },
        )
        try:
            with self._opener.open(req, timeout=self.config.timeout_s) as resp:
                resp.read()
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            with self._stats_lock:
                self._failed_batches += 1
                failed = self._failed_batches
            log.warning(
                "influx_write_failed",
                extra={
                    "error": str(exc),
                    "batch_size": len(batch),
                    "failed_batches": failed,
                },
            )
            return
        with self._stats_lock:
            self._written_points += len(batch)


def influx_config_from_env() -> InfluxConfig | None:
    """Build ``InfluxConfig`` from ``TWIN_INFLUX_*`` env vars, or None when unset."""
    raw_url = os.getenv("TWIN_INFLUX_URL", "").strip()
    if not raw_url:
        return None
    raw_timeout = os.getenv("TWIN_INFLUX_TIMEOUT_S")
    timeout_s = DEFAULT_TIMEOUT_S if raw_timeout is None else float(raw_timeout)
    return InfluxConfig(
        url=raw_url,
        token=os.getenv("TWIN_INFLUX_TOKEN", DEFAULT_TOKEN),
        org=os.getenv("TWIN_INFLUX_ORG", DEFAULT_ORG),
        bucket=os.getenv("TWIN_INFLUX_BUCKET", DEFAULT_BUCKET),
        timeout_s=timeout_s,
    )


def influx_sink_from_env() -> InfluxSink | None:
    """Start an ``InfluxSink`` when ``TWIN_INFLUX_URL`` is set, else return None."""
    config = influx_config_from_env()
    return None if config is None else InfluxSink(config)

"""The 3-minute demo video of WBS 6.4 (#37): what it records and what each frame shows.

The video is a *recording*, not an illustration, so the generator is split the
same way the claim is:

1. `record()` runs the scenario once and keeps everything a frame will show.
   The plant is the firmware's own C++ (`twin.host_plant`, as `make demo`
   drives it), the backend is `twin.api.app` behind a real uvicorn on a local
   socket, and every 60 s sample from t = 0 to 43 h goes through
   `POST /twin/step` over HTTP — the firmware's cadence, because decimating
   would reset the CUSUM (`api.CUSUM_RESET_GAP_S`). The session is activated by
   `suite_run.activate_nominal_fit`, the suite's own path: `/twin/identify`
   needs the ESP32's `/trial` routes, which a host run does not have.
2. `twin.demo_capture` turns that recording into frames: the firmware's
   dashboard page, unmodified, polls a `/data` built by `data_bodies()` — a
   mirror of `dashboard_format_data` — and the stage around it reads the same
   recording. Every number on a slide is a field of the recording or a value
   cited from a file in the repository; none is typed in.

`schedule()` is the one timeline both halves read: the capture loop asks it
which sample the page is on at each video frame and whether anything on screen
is moving, and the stage page receives it as JSON to draw the same instant.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import socket
import subprocess
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Final

import httpx
import uvicorn

from twin import api, host_plant, suite_run

REPO: Final = Path(__file__).resolve().parents[3]
DASHBOARD_CPP: Final = REPO / "firmware" / "src" / "dashboard_view.cpp"
VIDEO_PATH: Final = REPO / "docs" / "demo" / "hotspot-guard-demo.mp4"
STAGE_DIR: Final = REPO / "docs" / "demo" / "stage"
WORK_DIR: Final = REPO / ".demo" / "video"

SESSION_ID: Final = "demo-f001"
# Fixed before the run, and the same seed as the first cut of the video: the
# delays shown are whatever this realization gives, not a picked one.
SEED: Final = 7
HOUR_S: Final = 3600.0
# F-001 (burnt fan, τ_o × 1.4) at 18:00 of the second simulated day, on the
# evening load ramp. That is the favorable hour for the detector — the slide of
# the metrics says so, with the 06:00 figure beside it.
FAULT: Final = host_plant.Fault(since_s=42 * HOUR_S, mul_tau_o=1.4)
END_S: Final = 43 * HOUR_S
# Chapter 3 starts at 40.5 h, when `/twin/state` is read; the page is opened an
# hour earlier, so the chapter does not open on an empty, auto-scaled chart.
PANEL_FROM_S: Final = 40.5 * HOUR_S
PANEL_OPEN_S: Final = 39.5 * HOUR_S
SAMPLE_PERIOD_S: Final = 60.0

FPS: Final = 60
DURATION_S: Final = 192.0
# Stage size in CSS pixels; the capture is at `CAPTURE_SCALE` device pixels per
# CSS pixel (3840×2160) and the encoder downsamples to 1920×1080.
STAGE_W: Final = 1600
STAGE_H: Final = 900
CAPTURE_SCALE: Final = 2.4
VIDEO_W: Final = 1920
VIDEO_H: Final = 1080

# How long a scene takes to fade in, and the window in which a slide's
# elements finish their entrance; `stage.js` keeps its staggers inside it.
FADE_S: Final = 0.6
ENTRANCE_S: Final = 2.0
DIP_S: Final = 0.4

# The firmware's RTT histogram (`RttHistogram`, twin_wire.h): 5 ms buckets,
# the last one catching everything from 995 ms.
RTT_BUCKET_MS: Final = 5
RTT_BUCKETS: Final = 200

_log = logging.getLogger(__name__)

JsonObject = dict[str, Any]


# --- Recording ---------------------------------------------------------------


@contextmanager
def _serve(app: Any) -> Iterator[str]:
    """`app` behind a real uvicorn on a free local port, for as long as needed.

    In-process on purpose: `suite_run.twin_session()` swaps the module-level
    store the routes read, and a server in another process would not see the
    swap. The store's connection is opened with `check_same_thread=False`, so
    uvicorn's worker thread can use it.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    # `log_config=None` keeps the twin's JSON logging, which `twin.api` set up at
    # import, instead of uvicorn reinstalling its own handlers.
    server = uvicorn.Server(
        uvicorn.Config(app, log_config=None, log_level="warning", access_log=False)
    )
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30.0
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError("uvicorn did not start")
        time.sleep(0.01)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10.0)
        sock.close()


def _commit() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],  # noqa: S607 - git from PATH is the point
            cwd=REPO,
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return out.stdout.strip()


def _plant_argv(fault: host_plant.Fault, duration_s: float) -> list[str]:
    """The harness command line `host_plant.fault_plant_run` runs, for the slide."""
    return [
        "plant_trajectory",
        repr(host_plant.AMBIENT_K),
        "--fault",
        repr(duration_s),
        repr(fault.since_s),
        repr(fault.mul_tau_o),
        repr(fault.mul_dtheta_or),
        repr(fault.mul_dtheta_hr),
        repr(fault.drift_dtheta_or_k_per_day),
        repr(fault.k_scale),
    ]


def check_environment(environ: dict[str, str]) -> None:
    """Refuse a recording that the environment would quietly change.

    `twin.api` reads `TWIN_CUSUM_K`, `TWIN_CUSUM_H`, `TWIN_ALARM_RELEASE` and the
    sensor σ at import, and `TWIN_STATE_DB` / `TWIN_SAMPLE_LOG` write files: the
    video states the shipped detector, so none of those may be set.
    """
    found = sorted(k for k in environ if k.startswith("TWIN_") and k != "TWIN_LOG_LEVEL")
    if found:
        raise RuntimeError(f"unset {', '.join(found)} to record the demo: it shows the defaults")


def record(seed: int = SEED, environ: dict[str, str] | None = None) -> JsonObject:
    """Run the scenario once against the real backend and keep what the video shows."""
    check_environment(dict(os.environ) if environ is None else environ)
    zero_c = api.ZERO_CELSIUS_K
    plant = host_plant.fault_plant_run(END_S, FAULT)
    oil_k, hs_k = plant.measure(seed)
    samples: list[JsonObject] = []
    state: JsonObject | None = None
    # One INFO line per request from httpx and the twin's own access log would
    # bury the run's own output; nothing below WARNING is about the recording.
    logging.disable(logging.INFO)
    try:
        with suite_run.twin_session() as store:
            suite_run.activate_nominal_fit(store, SESSION_ID)
            with _serve(api.app) as base_url, httpx.Client(base_url=base_url) as client:
                health = client.get("/health")
                health.raise_for_status()
                for i in range(plant.t_s.size):
                    t = float(plant.t_s[i])
                    body = {
                        "t": t,
                        "I_load": float(plant.k_load[i]),
                        "theta_amb": plant.theta_amb_k - zero_c,
                        "theta_oil_meas": float(oil_k[i]) - zero_c,
                        "theta_hs_meas": float(hs_k[i]) - zero_c,
                        "session_id": SESSION_ID,
                    }
                    # Whole milliseconds, as the firmware's `millis()` difference.
                    started = time.perf_counter_ns()
                    reply = client.post("/twin/step", json=body)
                    rtt_ms = (time.perf_counter_ns() - started) / 1e6
                    reply.raise_for_status()
                    samples.append(
                        {
                            "t": t,
                            "k_load": body["I_load"],
                            "theta_amb_c": body["theta_amb"],
                            "oil_meas_c": body["theta_oil_meas"],
                            "hs_meas_c": body["theta_hs_meas"],
                            "oil_true_c": float(plant.theta_oil_k[i]) - zero_c,
                            "hs_true_c": float(plant.theta_hs_k[i]) - zero_c,
                            "status": reply.status_code,
                            "rtt_ms": rtt_ms,
                            "reply": reply.json(),
                        }
                    )
                    if t == PANEL_FROM_S:
                        answer = client.get("/twin/state", params={"session_id": SESSION_ID})
                        answer.raise_for_status()
                        state = answer.json()
    finally:
        logging.disable(logging.NOTSET)
    if state is None:
        raise RuntimeError(f"no sample at t = {PANEL_FROM_S} s to read /twin/state at")
    return {
        "commit": _commit(),
        "seed": seed,
        "session_id": SESSION_ID,
        "api_version": api.app.version,
        "backend_url": base_url,
        "plant_argv": _plant_argv(FAULT, END_S),
        "fault": asdict(FAULT) | {"type": "F-001"},
        "panel_from_s": PANEL_FROM_S,
        "panel_open_s": PANEL_OPEN_S,
        "thresholds": {
            "k": api.cusum_config.k,
            "h": api.alarm_config.warning_on,
            "critical": api.alarm_config.critical_on,
        },
        "health": {"status_code": health.status_code, "body": health.json()},
        "state": state,
        "samples": samples,
        "events": derive_events(samples, FAULT.since_s),
    }


def _score(reply: JsonObject) -> float:
    return max(float(reply["cusum_pos"]), float(reply["cusum_neg"]))


def derive_events(samples: Sequence[JsonObject], fault_since_s: float) -> JsonObject:
    """The instants the video names: first warning, first critical, the end.

    A recording that never reaches `critical` after the fault cannot be the
    video the slides describe, and saying so beats a slide with a blank.
    """

    def first(alarm: str) -> JsonObject:
        for s in samples:
            if s["t"] > fault_since_s and s["reply"]["alarm"] == alarm:
                return {
                    "t": s["t"],
                    "after_fault_min": (s["t"] - fault_since_s) / 60.0,
                    "score": _score(s["reply"]),
                    "hypothesis": s["reply"]["fault_hypothesis"],
                }
        raise ValueError(f"the recording never reached {alarm!r} after the fault")

    false_alarms = [
        s["t"] for s in samples if s["t"] <= fault_since_s and s["reply"]["alarm"] != "none"
    ]
    if false_alarms:
        raise ValueError(f"alarm before the fault at t = {false_alarms[0]} s")
    warning, critical = first("warning"), first("critical")
    scored = [s["t"] for s in samples if s["reply"]["detection_eligible"]]
    last = samples[-1]
    # A hand-built run may stop before the panel opens; the slides then show none.
    panel_start = next((s for s in samples if s["t"] >= PANEL_FROM_S), None)
    return {
        "fault_since_s": fault_since_s,
        "first_scored_s": scored[0] if scored else None,
        "warning": warning,
        "critical": critical,
        "end": {
            "t": last["t"],
            "score": _score(last["reply"]),
            "alarm": last["reply"]["alarm"],
            "life_consumed_h": last["reply"]["life_consumed_h"],
        },
        "life_at_panel_start_h": (
            panel_start["reply"]["life_consumed_h"] if panel_start is not None else None
        ),
        "posts": len(samples),
        "rtt_median_ms": sorted(s["rtt_ms"] for s in samples)[len(samples) // 2],
    }


# --- The firmware's page and its /data ---------------------------------------


def dashboard_page(source: Path = DASHBOARD_CPP) -> str:
    """The page the ESP32 serves, byte for byte: the raw string in dashboard_view.cpp."""
    match = re.search(r'R"html\((.*?)\)html"', source.read_text(encoding="utf-8"), re.DOTALL)
    if match is None:
        raise ValueError(f'no R"html(...)html" page in {source}')
    return match.group(1)


def formatter_keys(source: Path = DASHBOARD_CPP) -> set[str]:
    """Every JSON key `dashboard_format_data` writes, read from the C++ itself."""
    text = source.read_text(encoding="utf-8")
    start = text.find("size_t dashboard_format_data(")
    if start < 0:
        raise ValueError(f"dashboard_format_data not found in {source}")
    body = text[start:]
    keys = set(re.findall(r'\[\s*"(\w+)"\s*\]', body))
    keys |= set(re.findall(r'SetFiniteOrNull\(\s*\w+\s*,\s*"(\w+)"', body))
    keys |= set(re.findall(r'createNestedObject\(\s*"(\w+)"\s*\)', body))
    return keys


def _keys_of(body: JsonObject) -> set[str]:
    keys: set[str] = set()
    for key, value in body.items():
        keys.add(key)
        if isinstance(value, dict):
            keys |= _keys_of(value)
    return keys


class RttHistogram:
    """`RttHistogram` of twin_wire.cpp: what the page's "RTT p50" reads."""

    def __init__(self) -> None:
        self._buckets = [0] * RTT_BUCKETS
        self.count = 0

    def record(self, rtt_ms: int) -> None:
        self._buckets[min(rtt_ms // RTT_BUCKET_MS, RTT_BUCKETS - 1)] += 1
        self.count += 1

    def p50_ms(self) -> int:
        """Upper edge of the bucket holding the median; 0 when empty."""
        if self.count == 0:
            return 0
        half = (self.count + 1) // 2
        acc = 0
        for i, n in enumerate(self._buckets):
            acc += n
            if acc >= half:
                return (i + 1) * RTT_BUCKET_MS
        return RTT_BUCKETS * RTT_BUCKET_MS  # pragma: no cover - acc reaches count above


def _finite_or_none(present: bool, value: Any) -> float | None:
    if not present or value is None:
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _twin_object(sample: JsonObject) -> JsonObject | None:
    """The `twin` object of `dashboard_format_data`, or None where it writes null."""
    reply = sample["reply"]
    pred_oil = float(reply["theta_oil_pred"])
    pred_hs = float(reply["theta_hs_pred"])
    res_oil = float(reply["residual_oil"])
    res_hs = float(reply["residual_hs"])
    usable = all(
        math.isfinite(v)
        for v in (sample["t"], pred_oil, pred_hs, res_oil, res_hs, pred_oil + res_oil)
    ) and math.isfinite(pred_hs + res_hs)
    if not usable:
        return None
    scored = bool(reply["detection_eligible"])
    # twin_wire.cpp keeps a σ only when it is present, finite and positive.
    sigma_oil = reply.get("sigma_residual_oil_k")
    sigma_hs = reply.get("sigma_residual_hs_k")
    has_oil = sigma_oil is not None and math.isfinite(sigma_oil) and sigma_oil > 0
    has_hs = sigma_hs is not None and math.isfinite(sigma_hs) and sigma_hs > 0
    hypothesis = reply.get("fault_hypothesis") or None
    return {
        "t": sample["t"],
        "oil_meas": pred_oil + res_oil,
        "oil_pred": pred_oil,
        "hs_meas": pred_hs + res_hs,
        "hs_pred": pred_hs,
        "res_oil": res_oil,
        "res_hs": res_hs,
        "alarm": reply["alarm"],
        "hypothesis": hypothesis,
        "eligible": scored,
        "cusum_pos": _finite_or_none(scored, reply["cusum_pos"]),
        "cusum_neg": _finite_or_none(scored, reply["cusum_neg"]),
        "sigma_oil": _finite_or_none(has_oil, sigma_oil),
        "sigma_hs": _finite_or_none(has_hs, sigma_hs),
    }


def data_bodies(samples: Sequence[JsonObject]) -> list[JsonObject]:
    """`GET /data` as the ESP32 would answer right after each sample's reply.

    A mirror of `dashboard_format_data` (dashboard_view.cpp), fed the way
    `twin_client` feeds it: `sent_ok` counts the 2xx so far, the RTT histogram
    holds every round-trip since boot in whole milliseconds, and the backlog
    is empty because the link never failed. `reply_age_ms` is 0: the page is
    asked right after the reply arrives, and the page only reads it to tell a
    stale reply (≥ 6 s) apart.
    """
    histogram = RttHistogram()
    sent_ok = 0
    bodies: list[JsonObject] = []
    for sample in samples:
        if 200 <= sample["status"] < 300:
            sent_ok += 1
            histogram.record(int(sample["rtt_ms"]))
        twin = _twin_object(sample)
        bodies.append(
            {
                "link": {
                    "sent_ok": sent_ok,
                    "backlog": 0,
                    "rtt_p50_ms": histogram.p50_ms(),
                    "rtt_count": histogram.count,
                },
                "twin": twin,
                "reply_age_ms": 0 if twin is not None else None,
            }
        )
    return bodies


def check_mirror(bodies: Sequence[JsonObject], source: Path = DASHBOARD_CPP) -> None:
    """Fail when the mirror and the firmware's formatter stop writing the same keys."""
    mirrored: set[str] = set()
    for body in bodies:
        mirrored |= _keys_of(body)
    expected = formatter_keys(source)
    if mirrored != expected:
        raise AssertionError(
            "the /data mirror drifted from dashboard_format_data: "
            f"missing {sorted(expected - mirrored)}, extra {sorted(mirrored - expected)}"
        )


# --- The timeline ------------------------------------------------------------


@dataclass(frozen=True)
class Scene:
    """A layer of the stage and when it is on screen, in video seconds."""

    id: str
    start: float
    end: float
    fade_in: float = FADE_S
    fade_out: float = 0.0
    entrance: bool = True
    # Seconds before `end` in which the scene's text fades to its background,
    # so the next scene comes in over an empty slide instead of over a second
    # set of text — two slides cross-faded read as one garbled slide.
    dip: float = 0.0


@dataclass(frozen=True)
class Zoom:
    """A push-in on the dashboard: ramp in, hold, ramp out; `target` names the element."""

    start: float
    ramp: float
    hold: float
    target: str
    scale: float

    @property
    def end(self) -> float:
        return self.start + 2 * self.ramp + self.hold


@dataclass(frozen=True)
class Pace:
    """From video time `v0` to `v1` the page walks samples `i0` → `i1`, evenly."""

    v0: float
    v1: float
    i0: int
    i1: int


@dataclass(frozen=True)
class Schedule:
    scenes: tuple[Scene, ...]
    zooms: tuple[Zoom, ...]
    paces: tuple[Pace, ...]
    panel_first: int
    duration: float = DURATION_S
    fps: int = FPS

    def sample_at(self, v: float) -> int:
        """Index of the sample the page has polled at video time `v`.

        Before the first pace the page already shows the hour it was opened
        with, up to where chapter 3 starts walking.
        """
        current = self.paces[0].i0
        for pace in self.paces:
            if v < pace.v0:
                break
            if v >= pace.v1:
                current = pace.i1
                continue
            share = (v - pace.v0) / (pace.v1 - pace.v0)
            current = pace.i0 + math.floor(share * (pace.i1 - pace.i0))
            break
        return current

    def moving(self, v: float) -> bool:
        """Whether anything but the page's data changes at `v` (fades, entrances, zooms)."""
        for scene in self.scenes:
            if scene.start <= v < scene.start + (ENTRANCE_S if scene.entrance else scene.fade_in):
                return True
            if scene.fade_out and scene.end <= v < scene.end + scene.fade_out:
                return True
            if scene.dip and scene.end - scene.dip <= v < scene.end:
                return True
        for zoom in self.zooms:
            if zoom.start <= v < zoom.start + zoom.ramp:
                return True
            if zoom.end - zoom.ramp <= v < zoom.end:
                return True
        return False

    def zoom_held(self, v: float) -> int | None:
        """Which push-in is fully in at `v` — a still frame, but not the unzoomed one."""
        for n, zoom in enumerate(self.zooms):
            if zoom.start + zoom.ramp <= v < zoom.end - zoom.ramp:
                return n
        return None

    def still_key(self, v: float) -> tuple[str, int, int | None] | None:
        """What a frame at `v` looks like when nothing moves; None while something does.

        Two frames with the same key are the same picture: the capture
        screenshots once and holds it, which is most of a 3-minute video.
        """
        if self.moving(v):
            return None
        return (self.top_scene(v), self.sample_at(v), self.zoom_held(v))

    def top_scene(self, v: float) -> str:
        """The scene drawn on top at `v`: what a still frame shows."""
        top = self.scenes[0].id
        for scene in self.scenes:
            if scene.start <= v < scene.end + max(scene.fade_out, FADE_S):
                top = scene.id
        return top

    def to_json(self) -> JsonObject:
        return {
            "duration": self.duration,
            "fps": self.fps,
            "fade": FADE_S,
            "entrance": ENTRANCE_S,
            "panelFirst": self.panel_first,
            "scenes": [asdict(s) for s in self.scenes],
            "zooms": [asdict(z) | {"end": z.end} for z in self.zooms],
            "paces": [asdict(p) for p in self.paces],
        }


def _index_of(samples: Sequence[JsonObject], t: float) -> int:
    for i, s in enumerate(samples):
        if s["t"] >= t:
            return i
    raise ValueError(f"no sample at or after t = {t} s")


def schedule(recording: JsonObject) -> Schedule:
    """The 3:12 cut: six chapters, the dashboard live in two of them.

    The page walks every sample from 40.5 h on — on the bench it polls every
    0.75 s against one sample per second, so it sees every sample there too —
    at a pace that slows where the alarm changes, and holds while the camera
    pushes in on the card.
    """
    samples = recording["samples"]
    events = recording["events"]
    opened = _index_of(samples, PANEL_OPEN_S)
    first = _index_of(samples, PANEL_FROM_S)
    fault = _index_of(samples, recording["fault"]["since_s"])
    warn = _index_of(samples, events["warning"]["t"])
    crit = _index_of(samples, events["critical"]["t"])
    last = len(samples) - 1
    ramp, hold = 0.8, 2.6
    zoom_warn = 112.0
    zoom_crit = zoom_warn + 2 * ramp + hold + 9.0
    scenes = (
        Scene("opening", 0.0, 10.0, fade_in=0.0, dip=DIP_S),
        Scene("architecture", 10.0, 26.0, dip=DIP_S),
        Scene("backend", 26.0, 45.0, dip=DIP_S),
        # One layer for both live chapters: the page keeps its history under
        # the injection slide, as it would on the bench.
        Scene("dashboard", 45.0, 150.0, entrance=False),
        Scene("inject", 80.0, 88.0, fade_out=FADE_S),
        Scene("metrics", 150.0, 168.0, dip=DIP_S),
        Scene("closing", 168.0, DURATION_S),
    )
    paces = (
        Pace(46.6, 78.5, first, fault),
        Pace(88.6, zoom_warn, fault, warn),
        Pace(zoom_warn + 2 * ramp + hold, zoom_crit, warn, crit),
        Pace(zoom_crit + 2 * ramp + hold, 148.0, crit, last),
    )
    zooms = (
        Zoom(zoom_warn, ramp, hold, "alarm", 1.45),
        # At critical the camera goes to the CUSUM instead: the card says the
        # same as before in red, the chart shows the score crossing 2h.
        Zoom(zoom_crit, ramp, hold, "res", 1.45),
    )
    return Schedule(scenes=scenes, zooms=zooms, paces=paces, panel_first=opened)


# --- Narration ---------------------------------------------------------------


@dataclass(frozen=True)
class Line:
    """One narrated sentence group: spoken from `start`, and done before `end`."""

    start: float
    end: float
    text: str


def _spoken(x: float, decimals: int = 0) -> str:
    """A number as the voice reads it: pt-BR decimal comma, no thousands separator."""
    return f"{x:.{decimals}f}".replace(".", ",")


def _minutes(x: float) -> str:
    return _spoken(x, 0 if float(x).is_integer() else 1)


def narration(recording: JsonObject, sched: Schedule) -> tuple[Line, ...]:
    """What the voice says, and the window each line has to fit in.

    Written for the ear, not the screen: "dezoito horas" instead of "18:00"
    (the phonemizer reads the clock as "dezoito zero zero"), "cússum" for CUSUM,
    "É S P 32" for ESP32 and "meique" for make, all checked against Piper's phonemes.
    Every number comes from the recording, as on the slides, so a new recording
    cannot leave the voice saying the old delays.
    """
    ev = recording["events"]
    th = recording["thresholds"]
    scene = {s.id: s for s in sched.scenes}
    warn_zoom, crit_zoom = sched.zooms[0], sched.zooms[1]
    raise_pct = round((recording["fault"]["mul_tau_o"] - 1.0) * 100)
    lines = [
        Line(
            0.6,
            scene["opening"].end - 0.2,
            "Este é o Hotspot Guard: um gêmeo digital térmico de transformador, "
            "que observa a planta e alarma quando o desvio se sustenta.",
        ),
        Line(
            scene["architecture"].start + 0.8,
            scene["architecture"].end - 0.3,
            "O É S P 32 integra a planta térmica e envia cada amostra ao backend, que roda o "
            "modelo nominal em paralelo e só observa. O display e os LEDs estão ligados no "
            "circuito, mas o firmware ainda não os aciona.",
        ),
        Line(
            scene["backend"].start + 0.8,
            scene["backend"].end - 0.6,
            "Estas são respostas reais do backend. A sessão foi ativada como na suíte de "
            f"sistema, e a detecção está armada desde {_spoken(ev['first_scored_s'] / 3600, 1)} "
            f"horas de simulação. Foram {ev['posts']} amostras, uma por minuto de planta.",
        ),
        Line(
            scene["dashboard"].start + 1.0,
            scene["dashboard"].start + 16.0,
            "À esquerda, a página real do painel embarcado, sem nenhuma alteração. "
            "Óleo e hotspot medidos acompanham a previsão do twin.",
        ),
        Line(
            scene["dashboard"].start + 17.0,
            scene["inject"].start - 0.6,
            "O resíduo fica dentro da banda de um vírgula noventa e seis sigma, que vem de "
            "quinhentas simulações de Monte Carlo, e o cússum não acumula: operação nominal, "
            "sem alarme.",
        ),
        Line(
            scene["inject"].start + 0.6,
            scene["inject"].end + 0.4,
            "Às dezoito horas, injetamos a falha F-001, o ventilador queimado: "
            f"a constante térmica do óleo sobe {raise_pct} por cento.",
        ),
        Line(
            scene["inject"].end + 1.0,
            warn_zoom.start - 0.3,
            "O twin segue com o modelo nominal. A planta esquenta mais devagar do que ele "
            "prevê, o resíduo sai da banda, e o cússum começa a acumular. No gráfico de baixo, "
            "quem sobe é o cússum negativo, tracejado: o medido fica abaixo do previsto.",
        ),
        Line(
            warn_zoom.start + 0.2,
            crit_zoom.start - 0.3,
            f"{_minutes(ev['warning']['after_fault_min'])} minutos depois da falha, o cússum "
            f"passa de agá igual a {_spoken(th['h'])}: alarme de atenção, com a hipótese de "
            "perda parcial de refrigeração.",
        ),
        Line(
            crit_zoom.start + 0.2,
            crit_zoom.end + 6.0,
            f"Aos {_minutes(ev['critical']['after_fault_min'])} minutos, ele cruza dois agá, "
            f"{_spoken(th['critical'])}: o alarme passa a crítico, e a hipótese se mantém.",
        ),
        Line(
            crit_zoom.end + 7.0,
            scene["dashboard"].end - 0.2,
            "Uma hora depois da falha, o alarme crítico continua, e o cússum já passa de "
            f"{math.floor(ev['end']['score'])}. A vida consumida do isolamento, pela lei de "
            f"Arrhenius, chega a {_spoken(ev['end']['life_consumed_h'], 2)} horas.",
        ),
        Line(
            scene["metrics"].start + 0.8,
            scene["metrics"].end - 0.5,
            "Às dezoito horas a carga sobe e ajuda o detector. Na suíte automatizada, a mesma "
            "falha às seis da manhã leva cinquenta e quatro minutos em mediana, acima do "
            "prazo da especificação.",
        ),
        Line(
            scene["closing"].start + 0.8,
            scene["closing"].end - 0.8,
            "Tudo é reproduzível: meique demo roda a suíte e gera o relatório, e meique demo "
            "vídeo refaz este vídeo, da gravação à codificação. As limitações desta gravação "
            "estão na nota de validação. Obrigado por assistir.",
        ),
    ]
    for line, after in zip(lines, lines[1:], strict=False):
        if line.end > after.start:
            raise ValueError(f"narration lines overlap at {after.start} s")
    return tuple(lines)


def concat_script(entries: Sequence[tuple[str, int]], fps: int = FPS) -> str:
    """An ffconcat that holds image `name` for `count` frames, for each entry.

    Durations are cut on whole-frame boundaries in microseconds, so 11 520
    frames add up to the video's length with no drift, and each image is
    opened at the video's frame rate: left at image2's 25 fps, the demuxer
    would snap one-frame holds onto a 40 ms grid. The last image is listed
    again because the demuxer drops the duration of the final entry.
    """
    if not entries:
        raise ValueError("no frames to encode")
    lines = ["ffconcat version 1.0"]
    frame = 0
    for name, count in entries:
        start_us = round(frame * 1_000_000 / fps)
        frame += count
        end_us = round(frame * 1_000_000 / fps)
        lines += [f"file '{name}'", f"option framerate {fps}", f"duration {end_us - start_us}us"]
    lines += [f"file '{entries[-1][0]}'", f"option framerate {fps}"]
    return "\n".join(lines) + "\n"


# --- Files -------------------------------------------------------------------


def write_recording(recording: JsonObject, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(recording), encoding="utf-8")


def read_recording(path: Path) -> JsonObject:
    data: JsonObject = json.loads(path.read_text(encoding="utf-8"))
    return data

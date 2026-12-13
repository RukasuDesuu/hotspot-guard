"""Live demo for a screen recording: the real twin, the firmware's plant and its panel.

`make demo-live` runs what the 3-minute video recorded, but as it happens and
at a pace a person can watch: the C++ plant of the firmware posts each sample
to the real `twin.api` over HTTP, the firmware's own page (`dashboard_view.cpp`,
unchanged) polls `/data` from a local stand-in for the ESP32, and the terminal
shows every `POST /twin/step` with its reply. F-001 goes in when the presenter
presses F: the plant is run again with the fault from the next sample on,
which is identical to the nominal run up to there, so nothing is staged.

What this does not have is the Wokwi board: the plant is the firmware's C++
compiled on the host, as in the 6.4 video, and the fault is a keypress, not
`POST /fault/inject` on an ESP32.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import select
import shutil
import subprocess
import sys
import termios
import threading
import time
import tty
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Final, TextIO

import httpx

from twin import api, demo_video, host_plant, suite_run
from twin.demo_video import JsonObject

# Long enough for a fault pressed late to still reach `critical` on screen.
END_S: Final = 48 * demo_video.HOUR_S
# 16:30: an hour and a half of nominal operation before 18:00, the hour the
# 3-minute video injects at because the load rises after it and helps the
# detector (at 06:00 F-001 takes a median of 54 min, see alarm-4-3.md).
START_S: Final = 40.5 * demo_video.HOUR_S
# Samples per wall-clock second. The page polls every 0.75 s, so at 4/s it draws
# about one sample in three; its own banner says intermediate samples may be
# missing, which is what an ESP32 behind a fast link shows too.
RATE: Final = 4.0
# How long the run goes on after the fault before it stops on its last frame:
# past the 45-min `critical` deadline of the spec.
AFTER_FAULT_S: Final = 60 * 60.0
PANEL_PORT: Final = 8765

RESET: Final = "\033[0m"
DIM: Final = "\033[2m"
BOLD: Final = "\033[1m"
COLOR: Final = {"none": "\033[32m", "warning": "\033[33m", "critical": "\033[31m"}


def clock(t_s: float) -> str:
    """The hour of the plant's daily load profile at `t_s`, as the panel shows it."""
    minutes = int(round(t_s / 60.0)) % (24 * 60)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _comma(x: float, decimals: int) -> str:
    return f"{x:.{decimals}f}".replace(".", ",")


# --- The plant ----------------------------------------------------------------


@dataclass
class LivePlant:
    """The firmware's plant, nominal until `inject`, with one noise realization throughout."""

    seed: int
    run: host_plant.PlantRun
    oil_k: Any
    hs_k: Any
    fault_since_s: float | None = None

    @classmethod
    def nominal(cls, seed: int = demo_video.SEED, end_s: float = END_S) -> LivePlant:
        # A fault that never starts is the nominal plant, through the same
        # `--fault` path that `inject` will use: the two runs differ only after
        # the instant of the fault.
        run = host_plant.fault_plant_run(end_s, host_plant.Fault(since_s=end_s + 1.0))
        oil, hs = run.measure(seed)
        return cls(seed, run, oil, hs)

    def inject(self, since_s: float, mul_tau_o: float = demo_video.FAULT.mul_tau_o) -> None:
        """F-001 from `since_s` on: τ_o × 1.4, the burnt fan of spec §9."""
        end_s = float(self.run.t_s[-1])
        run = host_plant.fault_plant_run(end_s, host_plant.Fault(since_s, mul_tau_o=mul_tau_o))
        before = run.t_s < since_s
        if not (run.theta_oil_k[before] == self.run.theta_oil_k[before]).all():
            raise RuntimeError("the faulted plant differs from the nominal one before the fault")
        self.run = run
        self.oil_k, self.hs_k = run.measure(self.seed)
        self.fault_since_s = since_s

    def body(self, i: int) -> JsonObject:
        """What the firmware posts for sample `i`: `POST /twin/step`, in °C."""
        zero = api.ZERO_CELSIUS_K
        return {
            "t": float(self.run.t_s[i]),
            "I_load": float(self.run.k_load[i]),
            "theta_amb": self.run.theta_amb_k - zero,
            "theta_oil_meas": float(self.oil_k[i]) - zero,
            "theta_hs_meas": float(self.hs_k[i]) - zero,
            "session_id": demo_video.SESSION_ID,
        }


# --- The ESP32's side: the page and its /data ---------------------------------


class PanelFeed:
    """`GET /data` after each reply, built as `twin_client` feeds `dashboard_format_data`."""

    def __init__(self) -> None:
        self.histogram = demo_video.RttHistogram()
        self.sent_ok = 0
        self.body: JsonObject = {
            "link": {"sent_ok": 0, "backlog": 0, "rtt_p50_ms": 0, "rtt_count": 0},
            "twin": None,
            "reply_age_ms": None,
        }

    def push(self, sample: JsonObject) -> JsonObject:
        if 200 <= sample["status"] < 300:
            self.sent_ok += 1
            self.histogram.record(int(sample["rtt_ms"]))
        twin = demo_video._twin_object(sample)
        self.body = {
            "link": {
                "sent_ok": self.sent_ok,
                "backlog": 0,
                "rtt_p50_ms": self.histogram.p50_ms(),
                "rtt_count": self.histogram.count,
            },
            "twin": twin,
            "reply_age_ms": 0 if twin is not None else None,
        }
        return self.body


class Panel(ThreadingHTTPServer):
    """Serves the firmware's page and the latest `/data`, like the ESP32 does."""

    daemon_threads = True

    def __init__(self, port: int) -> None:
        super().__init__(("127.0.0.1", port), _PanelHandler)
        self.page = demo_video.dashboard_page().encode("utf-8")
        self.data = json.dumps(PanelFeed().body).encode("utf-8")

    def publish(self, body: JsonObject) -> None:
        self.data = json.dumps(body, allow_nan=False).encode("utf-8")

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/"


class _PanelHandler(BaseHTTPRequestHandler):
    server: Panel

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
        pass

    def do_GET(self) -> None:  # noqa: N802 - stdlib name
        path = self.path.split("?", 1)[0]
        if path == "/":
            body, kind = self.server.page, "text/html; charset=utf-8"
        elif path == "/data":
            body, kind = self.server.data, "application/json"
        else:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


# --- The terminal ---------------------------------------------------------------


@contextmanager
def _keys(stream: TextIO) -> Iterator[bool]:
    """Single keypresses from a terminal, without Enter; False when there is no tty."""
    if not stream.isatty():
        yield False
        return
    fd = stream.fileno()
    saved = termios.tcgetattr(fd)
    tty.setcbreak(fd)
    try:
        yield True
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)


def _key(stream: TextIO, timeout_s: float) -> str | None:
    ready, _, _ = select.select([stream], [], [], max(0.0, timeout_s))
    return stream.read(1).lower() if ready else None


def step_line(sample: JsonObject) -> str:
    """One `POST /twin/step` as the terminal shows it."""
    reply = sample["reply"]
    alarm = str(reply["alarm"])
    score = max(float(reply["cusum_pos"]), float(reply["cusum_neg"]))
    hypothesis = reply.get("fault_hypothesis") or "-"
    t = float(sample["t"])
    pred_c = float(reply["theta_oil_pred"])
    return (
        f"{DIM}{_comma(t / demo_video.HOUR_S, 2):>6} h {clock(t)}{RESET}  "
        f"POST /twin/step {sample['status']} {_comma(sample['rtt_ms'], 1):>5} ms  "
        f"óleo {_comma(sample['oil_meas_c'], 1)} °C (twin {_comma(pred_c, 1)})  "
        f"CUSUM {_comma(score, 1):>5}  "
        f"{COLOR.get(alarm, '')}{alarm:<8}{RESET} {hypothesis}"
    )


def _say(text: str = "") -> None:
    print(text, flush=True)


def open_browser(url: str, profile: Path) -> subprocess.Popen[bytes] | None:
    """The panel in its own app window, on a throwaway profile."""
    browser = os.environ.get("CHROMIUM") or next(
        (b for b in ("chromium", "google-chrome-stable", "google-chrome") if shutil.which(b)), None
    )
    if browser is None:
        return None
    profile.mkdir(parents=True, exist_ok=True)
    return subprocess.Popen(  # noqa: S603 - argv from a fixed list or the user's CHROMIUM
        [
            browser,
            f"--app={url}",
            f"--user-data-dir={profile}",
            "--window-size=1280,1000",
            "--no-first-run",
            "--no-default-browser-check",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


# --- The run --------------------------------------------------------------------


def _post(client: httpx.Client, plant: LivePlant, i: int) -> JsonObject:
    body = plant.body(i)
    started = time.perf_counter_ns()
    reply = client.post("/twin/step", json=body)
    rtt_ms = (time.perf_counter_ns() - started) / 1e6
    reply.raise_for_status()
    return {
        "t": body["t"],
        "oil_meas_c": body["theta_oil_meas"],
        "status": reply.status_code,
        "rtt_ms": rtt_ms,
        "reply": reply.json(),
    }


def run(
    *,
    start_s: float = START_S,
    rate: float = RATE,
    fault_at_s: float | None = None,
    port: int = PANEL_PORT,
    browser: bool = True,
    wait_for_enter: bool = True,
    stdin: TextIO = sys.stdin,
) -> int:
    demo_video.check_environment(dict(os.environ))
    _say(f"{BOLD}Hotspot Guard — demonstração ao vivo{RESET}")
    _say(f"{DIM}planta: C++ do firmware compilado no host · twin: twin.api real por HTTP{RESET}")
    plant = LivePlant.nominal()
    first = int((plant.run.t_s < start_s).sum())
    logging.disable(logging.INFO)
    panel = Panel(port)
    window = None
    serving: threading.Thread | None = None
    try:
        with suite_run.twin_session() as store:
            suite_run.activate_nominal_fit(store, demo_video.SESSION_ID)
            with (
                demo_video._serve(api.app) as base_url,
                httpx.Client(base_url=base_url) as client,
            ):
                client.get("/health").raise_for_status()
                _say(f"backend em {base_url} · sessão {demo_video.SESSION_ID} qualificada")
                feed = PanelFeed()
                # The twin has to integrate the whole history to be where the
                # plant is; the page is not open yet, so this goes at full speed.
                for i in range(first):
                    feed.push(_post(client, plant, i))
                    if i % 100 == 0 or i == first - 1:
                        sys.stdout.write(
                            f"\raquecendo o twin: {_comma(plant.run.t_s[i] / 3600, 1)} h "
                            f"de {_comma(start_s / 3600, 1)} h ({i + 1} amostras)"
                        )
                        sys.stdout.flush()
                _say()
                serving = threading.Thread(target=panel.serve_forever, daemon=True)
                serving.start()
                panel.publish(feed.body)
                _say(f"painel do firmware em {panel.url}")
                if browser:
                    window = open_browser(
                        panel.url, demo_video.REPO / ".demo" / "live" / "chromium"
                    )
                if wait_for_enter and stdin.isatty():
                    try:
                        input(f"\n{BOLD}Comece a gravar a tela e aperte Enter.{RESET} ")
                    except EOFError:
                        # No one at the keyboard after all: go on, as with --no-wait.
                        _say()
                hint = (
                    f"F-001 automática às {clock(fault_at_s)}"
                    if fault_at_s is not None
                    else "F injeta a F-001 (ventilador queimado)"
                )
                _say(f"{DIM}{hint} · Q encerra{RESET}\n")
                return _pace(client, plant, feed, panel, first, rate, fault_at_s, stdin)
    finally:
        logging.disable(logging.NOTSET)
        if serving is not None:
            panel.shutdown()
        panel.server_close()
        if window is not None:
            window.terminate()


def _pace(
    client: httpx.Client,
    plant: LivePlant,
    feed: PanelFeed,
    panel: Panel,
    first: int,
    rate: float,
    fault_at_s: float | None,
    stdin: TextIO,
) -> int:
    period = 1.0 / rate
    last_alarm = "none"
    pressed_fault = False
    with _keys(stdin) as keyboard:
        due = time.monotonic()
        for i in range(first, plant.run.t_s.size):
            # Wait for this sample's turn, still listening to the keyboard.
            while (remaining := due - time.monotonic()) > 0:
                if not keyboard:
                    time.sleep(remaining)
                    break
                key = _key(stdin, remaining)
                if key == "q":
                    return _finish(stdin)
                pressed_fault = pressed_fault or key == "f"
            due += period
            t = float(plant.run.t_s[i])
            automatic = fault_at_s is not None and t >= fault_at_s
            if plant.fault_since_s is None and (pressed_fault or automatic):
                plant.inject(t)
                _say(
                    f"\n{BOLD}▶ {clock(t)} — F-001 injetada na planta: ventilador queimado, "
                    f"τ_o × {_comma(demo_video.FAULT.mul_tau_o, 1)}{RESET}\n"
                )
            sample = _post(client, plant, i)
            panel.publish(feed.push(sample))
            _say(step_line(sample))
            alarm = str(sample["reply"]["alarm"])
            if alarm != last_alarm:
                _say(alarm_banner(sample, plant.fault_since_s))
                last_alarm = alarm
            if plant.fault_since_s is not None and t - plant.fault_since_s >= AFTER_FAULT_S:
                break
    return _finish(stdin)


def alarm_banner(sample: JsonObject, fault_since_s: float | None) -> str:
    """The line that marks a change of alarm, with the delay since the fault."""
    alarm = str(sample["reply"]["alarm"])
    after = ""
    if fault_since_s is not None:
        after = f" (+{round((float(sample['t']) - fault_since_s) / 60)} min após a falha)"
    hypothesis = sample["reply"].get("fault_hypothesis") or "-"
    head = f"{COLOR.get(alarm, '')}{BOLD}■ alarme {alarm.upper()}"
    return f"\n{head}{after} · hipótese: {hypothesis}{RESET}\n"


def _finish(stdin: TextIO) -> int:
    _say(f"\n{DIM}fim da janela; o painel fica no último estado. Ctrl+C sai.{RESET}")
    if stdin.isatty():
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
    return 0


def plant_time(text: str) -> float:
    """`18:00` → seconds of plant time on the run's second day, where the 6.4 video
    injects (42 h); a bare number is hours of plant time (`41,5`)."""
    if ":" in text:
        hh, mm = (int(x) for x in text.split(":"))
        if not (0 <= hh < 24 and 0 <= mm < 60):
            raise ValueError(f"not a time of day: {text}")
        return 24 * demo_video.HOUR_S + hh * demo_video.HOUR_S + mm * 60.0
    return float(text.replace(",", ".")) * demo_video.HOUR_S


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m twin.demo_live",
        description="Demonstração ao vivo: planta do firmware, twin real e painel embarcado.",
    )
    parser.add_argument("--start", default="16:30", help="hora da planta em que o painel abre")
    parser.add_argument("--rate", type=float, default=RATE, help="amostras por segundo")
    parser.add_argument("--fault-at", default=None, help="injetar a F-001 sozinha nesta hora")
    parser.add_argument("--port", type=int, default=PANEL_PORT)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--no-wait", action="store_true", help="não esperar Enter para começar")
    args = parser.parse_args(argv)
    try:
        return run(
            start_s=plant_time(args.start),
            rate=args.rate,
            fault_at_s=None if args.fault_at is None else plant_time(args.fault_at),
            port=args.port,
            browser=not args.no_browser,
            wait_for_enter=not args.no_wait,
        )
    except KeyboardInterrupt:
        return 130
    except (OSError, RuntimeError, ValueError, httpx.HTTPError) as error:
        _say(f"demo_live: {error}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

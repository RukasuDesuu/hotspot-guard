"""Frames and MP4 of the demo video (WBS 6.4), from a `twin.demo_video` recording.

A local server plays the ESP32's part — the firmware's page at `/` and its
`/data` — next to the stage page that frames it, and headless Chromium is
driven over the DevTools protocol, one video frame at a time:

* The page is the firmware's, unmodified. What the capture owns is its clock:
  an init script holds the 750 ms timer the page's poll loop sleeps on
  (`dashboard_view.cpp`, `setTimeout(r, PERIOD)`) and releases it once per
  recorded sample, so each tick is one real `poll()` — fetch, card, charts —
  and the frame after it is deterministic. Nothing else in the page changes.
* Chart.js is the page's own 4.4.1, answered from the npm tarball (pinned by
  its integrity) instead of the CDN, the same substitution
  `firmware/tools/panel_latency.mjs` makes.
* A frame is screenshot only when `Schedule.still_key` says the picture
  changed; the rest of the video holds the previous image. ffmpeg then scales
  the 3840×2160 captures down to 1080p and encodes at a constant 60 fps.

Needs Chromium (or Chrome) and ffmpeg with libx264 on the machine; neither is
a Python dependency, so this half of the generator is not run in CI.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import wave
from collections.abc import Callable, Coroutine, Sequence
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Final

import httpx
from websockets.asyncio.client import ClientConnection, connect

from twin import demo_video
from twin.demo_video import JsonObject, Schedule

CHART_JS_TARBALL: Final = "https://registry.npmjs.org/chart.js/-/chart.js-4.4.1.tgz"
# `dist.integrity` of chart.js@4.4.1 on the npm registry.
CHART_JS_INTEGRITY: Final = (
    "sha512-"
    "C74QN1bxwV1v2PEujhmKjOZ7iUM4w6BWs23Md/6aOZZSlwMzeCIDGuZay++rBgChYru7/+QFeoQW0fQoP534Dg=="
)
CHART_JS_MEMBER: Final = "package/dist/chart.umd.js"
CHART_JS_CDN: Final = "*cdn.jsdelivr.net/npm/chart.js@4.4.1/*"
METRICS_DIR: Final = demo_video.REPO / "docs" / "validation" / "metrics-5-3"

# The page's poll period (`PERIOD` in dashboard_view.cpp). The shim holds only
# a timer of exactly this length, and only in the page's own document.
POLL_PERIOD_MS: Final = 750
CLOCK_SHIM: Final = """
(() => {
  if (location.pathname !== '/') return;
  const realSetTimeout = window.setTimeout.bind(window);
  let held = null, waiting = null;
  window.setTimeout = function (fn, ms, ...args) {
    if (ms === PERIOD) {
      held = () => fn(...args);
      if (waiting) { const w = waiting; waiting = null; w(); }
      return 0;
    }
    return realSetTimeout(fn, ms, ...args);
  };
  window.__demoReady = () => new Promise(r => { if (held) r(); else waiting = r; });
  window.__demoTick = () => { const go = held; held = null; go(); return window.__demoReady(); };
})();
""".replace("PERIOD", str(POLL_PERIOD_MS))

SETTLE_JS: Final = (
    "new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))"
)

ProgressFn = Callable[[str], None]
Handler = Callable[[JsonObject], Coroutine[Any, Any, None]]


def _say(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


# --- Chart.js ----------------------------------------------------------------


def chart_js(cache_dir: Path) -> bytes:
    """The page's Chart.js build, from a tarball checked against npm's integrity."""
    tarball = cache_dir / "chart.js-4.4.1.tgz"
    if not tarball.exists():
        cache_dir.mkdir(parents=True, exist_ok=True)
        response = httpx.get(CHART_JS_TARBALL, follow_redirects=True, timeout=60.0)
        response.raise_for_status()
        tarball.write_bytes(response.content)
    data = tarball.read_bytes()
    digest = "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()
    if digest != CHART_JS_INTEGRITY:
        tarball.unlink()
        raise RuntimeError(f"{tarball.name} does not match npm's integrity; deleted, run again")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        member = archive.extractfile(CHART_JS_MEMBER)
        if member is None:
            raise RuntimeError(f"{CHART_JS_MEMBER} missing from {tarball.name}")
        return member.read()


# --- The ESP32's side, played by a local server -------------------------------


class Harness(ThreadingHTTPServer):
    """Serves the firmware page, its `/data` for `current`, and the stage."""

    daemon_threads = True

    def __init__(self, recording: JsonObject, schedule: Schedule) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.page = demo_video.dashboard_page().encode("utf-8")
        bodies = demo_video.data_bodies(recording["samples"])
        demo_video.check_mirror(bodies)
        # allow_nan=False: a NaN would be a literal JSON.parse refuses, which the
        # firmware's formatter rules out too.
        self.bodies = [json.dumps(body, allow_nan=False).encode("utf-8") for body in bodies]
        self.recording = json.dumps(recording).encode("utf-8")
        self.schedule = json.dumps(schedule.to_json()).encode("utf-8")
        self.current = schedule.panel_first
        self.polls = 0

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"


_TYPES: Final = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css",
    ".js": "text/javascript",
    ".png": "image/png",
}


class _Handler(BaseHTTPRequestHandler):
    server: Harness

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
        pass

    def _send(self, body: bytes, content_type: str) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - stdlib name
        path = self.path.split("?", 1)[0]
        if path == "/":
            self._send(self.server.page, "text/html; charset=utf-8")
        elif path == "/data":
            self.server.polls += 1
            self._send(self.server.bodies[self.server.current], "application/json")
        elif path == "/recording.json":
            self._send(self.server.recording, "application/json")
        elif path == "/schedule.json":
            self._send(self.server.schedule, "application/json")
        elif path.startswith("/stage/") or path.startswith("/metrics/"):
            root = demo_video.STAGE_DIR if path.startswith("/stage/") else METRICS_DIR
            name = path.split("/", 2)[2]
            file = (root / name).resolve()
            if file.parent != root.resolve() or not file.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            self._send(file.read_bytes(), _TYPES.get(file.suffix, "application/octet-stream"))
        else:
            self.send_error(HTTPStatus.NOT_FOUND)


# --- DevTools protocol ---------------------------------------------------------


class CdpError(RuntimeError):
    pass


class Cdp:
    """The few DevTools calls the capture needs, over one browser websocket."""

    def __init__(self, ws: ClientConnection) -> None:
        self._ws = ws
        self._next = 0
        self._pending: dict[int, asyncio.Future[JsonObject]] = {}
        self._handlers: dict[str, Handler] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._reader = asyncio.create_task(self._read())
        self.session = ""
        self.errors: list[str] = []

    async def _read(self) -> None:
        async for raw in self._ws:
            message = json.loads(raw)
            if "id" in message:
                future = self._pending.pop(message["id"], None)
                if future is None or future.done():
                    continue
                if "error" in message:
                    future.set_exception(CdpError(str(message["error"])))
                else:
                    future.set_result(message.get("result", {}))
            elif (handler := self._handlers.get(message.get("method", ""))) is not None:
                task = asyncio.create_task(handler(message.get("params", {})))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)

    def on(self, method: str, handler: Handler) -> None:
        self._handlers[method] = handler

    async def send(
        self, method: str, params: JsonObject | None = None, *, browser: bool = False
    ) -> JsonObject:
        self._next += 1
        message: JsonObject = {"id": self._next, "method": method, "params": params or {}}
        if not browser:
            message["sessionId"] = self.session
        future: asyncio.Future[JsonObject] = asyncio.get_running_loop().create_future()
        self._pending[self._next] = future
        await self._ws.send(json.dumps(message))
        return await asyncio.wait_for(future, timeout=120.0)

    async def evaluate(self, expression: str) -> Any:
        result = await self.send(
            "Runtime.evaluate",
            {"expression": expression, "awaitPromise": True, "returnByValue": True},
        )
        if "exceptionDetails" in result:
            details = result["exceptionDetails"]
            text = details.get("exception", {}).get("description") or details.get("text")
            raise CdpError(f"{expression[:60]}…: {text}")
        return result.get("result", {}).get("value")

    async def close(self) -> None:
        self._reader.cancel()
        await self._ws.close()


def find_chromium() -> str:
    explicit = os.environ.get("CHROMIUM")
    if explicit:
        return explicit
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        found = shutil.which(name)
        if found:
            return found
    raise RuntimeError("Chromium not found: install it or set CHROMIUM")


class Browser:
    """Headless Chromium with a DevTools websocket, for the length of a capture."""

    def __init__(self, executable: str) -> None:
        self._profile = tempfile.TemporaryDirectory(prefix="demo-chromium-")
        self.proc = subprocess.Popen(  # noqa: S603 - fixed argv
            [
                executable,
                "--headless",
                "--remote-debugging-port=0",
                f"--user-data-dir={self._profile.name}",
                "--no-first-run",
                "--no-default-browser-check",
                "--hide-scrollbars",
                "--mute-audio",
                "--force-color-profile=srgb",
                "--lang=pt-BR",
                "--disable-background-timer-throttling",
                "--disable-renderer-backgrounding",
                "--disable-backgrounding-occluded-windows",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.ws_url = self._devtools_url()
        # Keep draining stderr, or a chatty browser blocks on a full pipe.
        threading.Thread(target=self._drain, daemon=True).start()

    def _devtools_url(self) -> str:
        assert self.proc.stderr is not None
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            line = self.proc.stderr.readline()
            if not line and self.proc.poll() is not None:
                break
            match = re.search(r"DevTools listening on (ws://\S+)", line)
            if match:
                return match.group(1)
        self.close()
        raise RuntimeError("Chromium did not open a DevTools port")

    def _drain(self) -> None:
        assert self.proc.stderr is not None
        for _ in self.proc.stderr:
            pass

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self._profile.cleanup()


# --- Capture -----------------------------------------------------------------


async def _open_stage(cdp: Cdp, harness: Harness, script: bytes) -> JsonObject:
    target = await cdp.send("Target.createTarget", {"url": "about:blank"}, browser=True)
    attached = await cdp.send(
        "Target.attachToTarget", {"targetId": target["targetId"], "flatten": True}, browser=True
    )
    cdp.session = attached["sessionId"]
    loaded = asyncio.Event()

    async def on_load(_: JsonObject) -> None:
        loaded.set()

    async def on_paused(params: JsonObject) -> None:
        if "chart.js@4.4.1" in params["request"]["url"]:
            await cdp.send(
                "Fetch.fulfillRequest",
                {
                    "requestId": params["requestId"],
                    "responseCode": 200,
                    "responseHeaders": [
                        {"name": "Content-Type", "value": "text/javascript; charset=utf-8"}
                    ],
                    "body": base64.b64encode(script).decode(),
                },
            )
        else:
            await cdp.send(
                "Fetch.failRequest", {"requestId": params["requestId"], "errorReason": "Failed"}
            )

    async def on_exception(params: JsonObject) -> None:
        details = params.get("exceptionDetails", {})
        cdp.errors.append(
            details.get("exception", {}).get("description") or details.get("text", "?")
        )

    cdp.on("Runtime.exceptionThrown", on_exception)
    cdp.on("Page.loadEventFired", on_load)
    cdp.on("Fetch.requestPaused", on_paused)
    await cdp.send("Page.enable")
    await cdp.send("Runtime.enable")
    # Chart.js formats its ticks with the browser locale: "40,5", as on the bench.
    await cdp.send("Emulation.setLocaleOverride", {"locale": "pt-BR"})
    await cdp.send(
        "Emulation.setDeviceMetricsOverride",
        {
            "width": demo_video.STAGE_W,
            "height": demo_video.STAGE_H,
            "deviceScaleFactor": demo_video.CAPTURE_SCALE,
            "mobile": False,
        },
    )
    await cdp.send(
        "Emulation.setEmulatedMedia",
        {"features": [{"name": "prefers-color-scheme", "value": "dark"}]},
    )
    await cdp.send("Page.addScriptToEvaluateOnNewDocument", {"source": CLOCK_SHIM})
    await cdp.send("Fetch.enable", {"patterns": [{"urlPattern": CHART_JS_CDN}]})
    await cdp.send("Page.navigate", {"url": f"{harness.url}/stage/index.html"})
    await asyncio.wait_for(loaded.wait(), timeout=60.0)
    info: JsonObject = await asyncio.wait_for(cdp.evaluate("stage.init()"), timeout=60.0)
    _raise_page_errors(cdp)
    return info


def _raise_page_errors(cdp: Cdp) -> None:
    if cdp.errors:
        raise CdpError(f"the page threw: {cdp.errors[0]}")


async def _screenshot(cdp: Cdp, path: Path) -> None:
    await cdp.evaluate(SETTLE_JS)
    shot = await cdp.send(
        "Page.captureScreenshot",
        {"format": "png", "optimizeForSpeed": True, "captureBeyondViewport": False},
    )
    path.write_bytes(base64.b64decode(shot["data"]))


async def capture(
    recording: JsonObject,
    schedule: Schedule,
    frames_dir: Path,
    *,
    chromium: str,
    cache_dir: Path,
    at: float | None = None,
    say: ProgressFn = _say,
) -> list[tuple[Path, int]]:
    """Screenshot every distinct frame; return (image, how many video frames it lasts).

    With `at`, walk the page to that instant and screenshot only it — the way to
    look at one frame without capturing the whole video.
    """
    script = chart_js(cache_dir)
    frames_dir.mkdir(parents=True, exist_ok=True)
    if at is None:
        for old in frames_dir.glob("f*.png"):
            old.unlink()
    harness = Harness(recording, schedule)
    server = threading.Thread(target=harness.serve_forever, daemon=True)
    server.start()
    browser = Browser(chromium)
    entries: list[tuple[Path, int]] = []
    try:
        # No size cap (a 4K PNG in base64 is several MiB) and no keepalive ping,
        # which the DevTools socket does not reliably answer.
        async with connect(browser.ws_url, max_size=None, ping_interval=None) as ws:
            cdp = Cdp(ws)
            info = await _open_stage(cdp, harness, script)
            say(f"stage ready: panel scale {info['scale']:.3f}, column {info['columnWidth']} px")
            total = round(schedule.duration * schedule.fps)
            last = total if at is None else round(at * schedule.fps) + 1
            ticked = schedule.panel_first
            previous: object = object()
            started = time.monotonic()
            for f in range(last):
                v = f / schedule.fps
                index = schedule.sample_at(v)
                while ticked < index:
                    ticked += 1
                    harness.current = ticked
                    await cdp.evaluate(
                        "document.getElementById('panel').contentWindow.__demoTick()"
                    )
                    _raise_page_errors(cdp)
                if at is not None and f != last - 1:
                    continue
                key = schedule.still_key(v)
                if key is not None and key == previous and entries:
                    path, count = entries[-1]
                    entries[-1] = (path, count + 1)
                    continue
                previous = key if key is not None else object()
                await cdp.evaluate(f"stage.frame({v!r}, {json.dumps(index)})")
                path = frames_dir / (f"f{f:05d}.png" if at is None else f"at-{at:07.2f}.png")
                await _screenshot(cdp, path)
                entries.append((path, 1))
                if len(entries) % 50 == 0:
                    say(
                        f"  {f / schedule.fps:6.1f} s · {len(entries)} distinct frames · "
                        f"{time.monotonic() - started:5.0f} s elapsed"
                    )
            await cdp.close()
    finally:
        browser.close()
        harness.shutdown()
        harness.server_close()
    if harness.polls != ticked - schedule.panel_first + 1:
        raise RuntimeError(
            f"the page polled {harness.polls} times for {ticked - schedule.panel_first + 1} samples"
        )
    return entries


# --- Encode ------------------------------------------------------------------


def encode(
    concat: Path,
    out: Path,
    *,
    ffmpeg: str,
    duration: float,
    crf: int,
    tune: str | None,
    x264_params: str,
    preset: str,
    excerpt: tuple[float, float] | None = None,
    narration: Path | None = None,
) -> None:
    """Scale the captures to 1080p (bt709, limited range) and encode H.264 High at 60 fps.

    With `narration`, the voice track goes in as AAC, loudness-normalized to the
    -16 LUFS that speech on the web is usually mastered at.
    """
    audio = (
        [
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-af",
            "loudnorm=I=-16:TP=-1.5:LRA=11",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-ar",
            "48000",
        ]
        if narration is not None
        else ["-an"]
    )
    scale = (
        f"scale={demo_video.VIDEO_W}:{demo_video.VIDEO_H}"
        ":flags=lanczos+accurate_rnd+full_chroma_int"
        ":out_color_matrix=bt709:out_range=tv,format=yuv420p"
        # The encoder takes the color tags from the frames, and scale sets only
        # the matrix and range; without this, primaries and transfer go out as
        # "unknown" and players guess.
        ",setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
    )
    frames = round(duration * demo_video.FPS)
    if excerpt:
        window = ["-ss", f"{excerpt[0]}", "-t", f"{excerpt[1] - excerpt[0]}"]
    else:
        window = ["-frames:v", str(frames)]
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(  # noqa: S603 - fixed argv
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-stats",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat),
            *(["-i", str(narration)] if narration is not None else []),
            "-vf",
            f"{scale},fps={demo_video.FPS}",
            *window,
            "-c:v",
            "libx264",
            "-preset",
            preset,
            *(["-tune", tune] if tune else []),
            "-crf",
            str(crf),
            "-x264-params",
            x264_params,
            "-profile:v",
            "high",
            "-level:v",
            "4.2",
            "-colorspace",
            "bt709",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-color_range",
            "tv",
            "-movflags",
            "+faststart",
            *audio,
            str(out),
        ],
        check=True,
    )


# --- Narration -------------------------------------------------------------------

# Piper, the offline neural TTS, pinned with the pt-BR voice it reads: the voice
# is part of what `make demo-video` reproduces, so neither may drift.
PIPER_PACKAGE: Final = "piper-tts==1.9.1"
VOICE: Final = "pt_BR-faber-medium"
VOICE_BASE_URL: Final = (
    "https://huggingface.co/rhasspy/piper-voices/resolve/"
    "787e2bde51f316fdd6727dbe37b765f37c766413/pt/pt_BR/faber/medium"
)
VOICE_SHA256: Final = {
    f"{VOICE}.onnx": "75e913eb463db0b6ac7ddf68d3e4c9ac19ace36dc3b710a81039b448352b8ffc",
    f"{VOICE}.onnx.json": "6b6801319e5a70aa4d75c63343515f55d1cd671ecd1ac511586bc16216812261",
}
# Slightly faster than the voice's own pace: 1.0 reads ~2.3 words a second,
# slow next to slides that change every few seconds.
LENGTH_SCALE: Final = 0.92


def piper_command() -> list[str]:
    """`PIPER` from the environment, or Piper run through uv at the pinned version."""
    explicit = os.environ.get("PIPER")
    if explicit:
        return shlex.split(explicit)
    return ["uv", "tool", "run", "--from", PIPER_PACKAGE, "piper"]


def voice_model(cache_dir: Path) -> Path:
    """The pinned voice, downloaded once and checked against its sha256."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    for name, digest in VOICE_SHA256.items():
        path = cache_dir / name
        if not path.exists():
            response = httpx.get(f"{VOICE_BASE_URL}/{name}", follow_redirects=True, timeout=300.0)
            response.raise_for_status()
            path.write_bytes(response.content)
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            path.unlink()
            raise RuntimeError(f"{name} does not match its pinned sha256; deleted, run again")
    return cache_dir / f"{VOICE}.onnx"


def _read_wav(path: Path) -> tuple[int, bytes]:
    with wave.open(str(path), "rb") as wav:
        if wav.getnchannels() != 1 or wav.getsampwidth() != 2:
            raise RuntimeError(f"{path.name}: expected 16-bit mono")
        return wav.getframerate(), wav.readframes(wav.getnframes())


# A recorded voice is read as `fala01` … `falaNN` in any format ffmpeg opens,
# one file per narration line, numbered from 1 in the order of the script.
RECORDED_RATE: Final = 48000
# The edges are cut where the level first and last rises above this: a home
# microphone's floor sits around -47 dBFS, so the cut has to be above it or the
# room tone would count as speech and eat the window.
TRIM_THRESHOLD_DB: Final = -40
# High-pass below the voice to drop desk rumble and USB hum, then a gentle FFT
# denoise against that floor: loudnorm raises the whole clip by ~20 dB, so a
# floor left in would come up with it.
RECORDED_CLEANUP: Final = (
    "highpass=f=80,afftdn=nf=-47,"
    f"silenceremove=start_periods=1:start_threshold={TRIM_THRESHOLD_DB}dB:start_silence=0.05,"
    "areverse,"
    f"silenceremove=start_periods=1:start_threshold={TRIM_THRESHOLD_DB}dB:start_silence=0.05,"
    "areverse"
)


# The script the takes were read from, one line per take. A take says the
# numbers of the recording it was read for; Piper re-reads them from each new
# recording, a person cannot, so a script that moved is a reason to re-record.
RECORDED_SCRIPT: Final = "falas.txt"


def check_recorded_script(voice_dir: Path, lines: Sequence[demo_video.Line]) -> None:
    """Refuse takes read from a script other than the one this recording narrates."""
    read = (voice_dir / RECORDED_SCRIPT).read_text(encoding="utf-8").splitlines()
    wanted = [line.text for line in lines]
    if len(read) != len(wanted):
        raise RuntimeError(f"{RECORDED_SCRIPT} has {len(read)} lines, the script has {len(wanted)}")
    for n, (was, now) in enumerate(zip(read, wanted, strict=True)):
        if was != now:
            raise RuntimeError(
                f"fala{n + 1:02d} was read as {was!r}, the script now says {now!r}: record it again"
            )


def recorded_clip(voice_dir: Path, n: int) -> Path:
    """The recording of line `n` (from 0), whatever its extension; exactly one is allowed."""
    found = sorted(voice_dir.glob(f"fala{n + 1:02d}.*"))
    if len(found) != 1:
        raise RuntimeError(f"expected one fala{n + 1:02d}.* in {voice_dir}, found {len(found)}")
    return found[0]


def _speak(
    line: demo_video.Line,
    n: int,
    clip: Path,
    model: Path | None,
    voice_dir: Path | None,
    ffmpeg: str,
) -> None:
    if voice_dir is not None:
        subprocess.run(  # noqa: S603 - fixed argv
            [
                ffmpeg,
                "-v",
                "error",
                "-y",
                "-i",
                str(recorded_clip(voice_dir, n)),
                "-af",
                RECORDED_CLEANUP,
                "-ac",
                "1",
                "-ar",
                str(RECORDED_RATE),
                "-c:a",
                "pcm_s16le",
                str(clip),
            ],
            check=True,
            capture_output=True,
        )
        return
    assert model is not None
    subprocess.run(  # noqa: S603 - fixed argv
        [*piper_command(), "-m", str(model), "--length-scale", str(LENGTH_SCALE), "-f", str(clip)],
        input=line.text,
        text=True,
        check=True,
        capture_output=True,
    )


def narrate(
    lines: Sequence[demo_video.Line],
    work_dir: Path,
    *,
    cache_dir: Path,
    duration: float = demo_video.DURATION_S,
    voice_dir: Path | None = None,
    ffmpeg: str = "ffmpeg",
    say: ProgressFn = _say,
) -> Path:
    """Speak each line and lay them on one track as long as the video.

    The lines are Piper's by default, or, with `voice_dir`, a person's own
    recordings of the same script, cleaned and trimmed. A line that runs past
    its window is an error, not a squeeze: speeding the voice up to fit would
    make that one sentence sound wrong, so the text or the take has to change.
    """
    if voice_dir is not None:
        check_recorded_script(voice_dir, lines)
    model = None if voice_dir is not None else voice_model(cache_dir)
    clips_dir = work_dir / "narration"
    clips_dir.mkdir(parents=True, exist_ok=True)
    rate: int | None = None
    track = bytearray()
    transcript: list[str] = []
    for n, line in enumerate(lines):
        clip = clips_dir / f"line{n:02d}.wav"
        _speak(line, n, clip, model, voice_dir, ffmpeg)
        clip_rate, pcm = _read_wav(clip)
        rate = rate or clip_rate
        if clip_rate != rate:
            raise RuntimeError(f"{clip.name}: sample rate {clip_rate}, expected {rate}")
        spoken = len(pcm) / 2 / rate
        slack = line.end - line.start - spoken
        say(f"  {line.start:6.1f} s  {spoken:5.1f} s of {line.end - line.start:5.1f} s")
        if slack < 0:
            raise RuntimeError(
                f"line at {line.start} s runs {-slack:.1f} s past its window: {line.text!r}"
            )
        offset = round(line.start * rate) * 2
        if len(track) < offset:
            track.extend(bytes(offset - len(track)))
        track[offset : offset + len(pcm)] = pcm
        transcript.append(f"[{line.start:6.1f} s] {line.text}")
    assert rate is not None
    total = round(duration * rate) * 2
    track.extend(bytes(max(0, total - len(track))))
    out = work_dir / "narration.wav"
    with wave.open(str(out), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(bytes(track[:total]))
    (work_dir / "narration.txt").write_text("\n".join(transcript) + "\n", encoding="utf-8")
    return out


# --- Command line --------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m twin.demo_capture",
        description="Grava o cenário do vídeo demo (WBS 6.4), captura os quadros e gera o MP4.",
    )
    parser.add_argument(
        "step",
        choices=["record", "capture", "narrate", "encode", "all"],
        nargs="?",
        default="all",
    )
    parser.add_argument("--work-dir", type=Path, default=demo_video.WORK_DIR)
    parser.add_argument("--out", type=Path, default=demo_video.VIDEO_PATH)
    parser.add_argument("--at", type=float, help="capturar só o quadro deste instante (s) e parar")
    parser.add_argument(
        "--excerpt", help="codificar só o trecho INÍCIO:FIM (s), para comparar ajustes"
    )
    parser.add_argument("--chromium", default=None)
    parser.add_argument("--ffmpeg", default=os.environ.get("FFMPEG", "ffmpeg"))
    parser.add_argument("--crf", type=int, default=16)
    # No -tune: `animation` raises deblocking and blurs small text, and
    # `stillimage` rings around it. aq-mode 3 leans bits toward dark flat areas,
    # which is most of this stage; a light negative deblock keeps glyph edges.
    parser.add_argument("--tune", default=None)
    parser.add_argument("--x264-params", default="aq-mode=3:deblock=-1,-1:keyint=600:min-keyint=60")
    parser.add_argument("--preset", default="veryslow")
    parser.add_argument("--no-narration", action="store_true", help="codificar sem a trilha de voz")
    parser.add_argument(
        "--voice-dir",
        type=Path,
        default=None,
        help="narrar com as gravações fala01..fala12 desta pasta em vez do Piper",
    )
    args = parser.parse_args(argv)

    work: Path = args.work_dir
    recording_path = work / "recording.json"
    frames_dir = work / "frames"
    entries_path = frames_dir / "entries.json"
    try:
        if args.step in ("record", "all"):
            started = time.monotonic()
            recording = demo_video.record()
            demo_video.write_recording(recording, recording_path)
            ev = recording["events"]
            warn, crit = ev["warning"], ev["critical"]
            _say(
                f"recorded {ev['posts']} samples in {time.monotonic() - started:.0f} s: "
                f"warning +{warn['after_fault_min']:g} min (CUSUM {warn['score']:.2f}), "
                f"critical +{crit['after_fault_min']:g} min (CUSUM {crit['score']:.2f}), "
                f"life {ev['end']['life_consumed_h']:.3f} h -> {recording_path}"
            )
        if args.step in ("capture", "all"):
            recording = demo_video.read_recording(recording_path)
            schedule = demo_video.schedule(recording)
            started = time.monotonic()
            entries = asyncio.run(
                capture(
                    recording,
                    schedule,
                    frames_dir,
                    chromium=args.chromium or find_chromium(),
                    cache_dir=work / "cache",
                    at=args.at,
                )
            )
            if args.at is not None:
                _say(f"frame at {args.at} s -> {entries[-1][0]}")
                return 0
            entries_path.write_text(json.dumps([[p.name, n] for p, n in entries]), encoding="utf-8")
            _say(f"captured {len(entries)} distinct frames in {time.monotonic() - started:.0f} s")
        narration = work / "narration.wav"
        if args.step in ("narrate", "all") and not args.no_narration:
            recording = demo_video.read_recording(recording_path)
            lines = demo_video.narration(recording, demo_video.schedule(recording))
            started = time.monotonic()
            narrate(
                lines,
                work,
                cache_dir=work / "cache",
                voice_dir=args.voice_dir,
                ffmpeg=args.ffmpeg,
            )
            _say(
                f"narrated {len(lines)} lines in {time.monotonic() - started:.0f} s -> {narration}"
            )
        if args.step in ("encode", "capture", "all"):
            entries = [
                (frames_dir / name, n) for name, n in json.loads(entries_path.read_text("utf-8"))
            ]
            concat = frames_dir / "frames.ffconcat"
            concat.write_text(
                demo_video.concat_script([(p.name, n) for p, n in entries]), encoding="utf-8"
            )
            excerpt = None
            if args.excerpt:
                start, end = (float(x) for x in args.excerpt.split(":"))
                excerpt = (start, end)
            started = time.monotonic()
            encode(
                concat,
                args.out,
                ffmpeg=args.ffmpeg,
                duration=demo_video.DURATION_S,
                crf=args.crf,
                tune=args.tune,
                x264_params=args.x264_params,
                preset=args.preset,
                excerpt=excerpt,
                narration=None if args.no_narration or not narration.exists() else narration,
            )
            size = args.out.stat().st_size
            _say(
                f"encoded {args.out} ({size / 2**20:.2f} MiB) in {time.monotonic() - started:.0f} s"
            )
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as error:
        _say(f"render_demo: {error}")
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

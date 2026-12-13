"""The 3-minute demo video (WBS 6.4, #37): the artifact, and the generator behind it.

The README promises a working link to the published video, so the first tests
keep the link, the MP4 and its validation note in sync: a rename, a broken
file or a lower-resolution re-encode fails CI at once.

The rest covers `twin.demo_video`, the half of the generator that decides what
the video shows: the `/data` mirror of the firmware's formatter, the RTT
histogram the page reads, the events the slides quote and the timeline both the
capture and the stage read. The browser half (`twin.demo_capture`) needs
Chromium and ffmpeg; here only its HTTP harness runs, and the whole path is the
`slow` test at the end.
"""

from __future__ import annotations

import json
import shutil
import struct
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Final

import pytest

from twin import demo_capture, demo_video
from twin.demo_video import JsonObject

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
README: Final = REPO_ROOT / "README.md"
VIDEO_REL: Final = "docs/demo/hotspot-guard-demo.mp4"
VIDEO_PATH: Final = REPO_ROOT / VIDEO_REL
VALIDATION_DOC: Final = REPO_ROOT / "docs" / "validation" / "demo-6-4.md"
VOICE_DIR: Final = REPO_ROOT / "docs" / "demo" / "voice"

# 1080p60 for 3 min. The bound keeps a re-encode from growing the clone without
# anyone deciding it should: the measured size is in demo-6-4.md.
MAX_VIDEO_BYTES: Final = 32 * 1024 * 1024


# --- The artifact -------------------------------------------------------------


def test_readme_links_to_the_demo_video_and_validation_note() -> None:
    text = README.read_text(encoding="utf-8")
    assert VIDEO_REL in text
    assert "docs/validation/demo-6-4.md" in text


def _boxes(data: bytes, start: int, end: int) -> list[tuple[bytes, int, int]]:
    """(type, payload start, box end) of the ISO-BMFF boxes in data[start:end]."""
    boxes = []
    at = start
    while at + 8 <= end:
        size, kind = struct.unpack(">I4s", data[at : at + 8])
        header = 8
        if size == 1:
            size = struct.unpack(">Q", data[at + 8 : at + 16])[0]
            header = 16
        elif size == 0:
            size = end - at
        boxes.append((kind, at + header, at + size))
        at += size
    return boxes


def _video_size(data: bytes) -> tuple[int, int]:
    """Width and height of the first track with a picture, from its `tkhd`."""
    moov = next(b for b in _boxes(data, 0, len(data)) if b[0] == b"moov")
    for kind, start, end in _boxes(data, moov[1], moov[2]):
        if kind != b"trak":
            continue
        tkhd = next(b for b in _boxes(data, start, end) if b[0] == b"tkhd")
        version = data[tkhd[1]]
        # Width and height are the last 8 bytes, both 16.16 fixed point.
        width, height = struct.unpack(">II", data[tkhd[2] - 8 : tkhd[2]])
        assert version in (0, 1)
        if width:
            return width >> 16, height >> 16
    raise AssertionError("no video track in the MP4")


def _handlers(data: bytes) -> list[bytes]:
    """The handler type (`vide`, `soun`, …) of every track, from trak/mdia/hdlr."""
    moov = next(b for b in _boxes(data, 0, len(data)) if b[0] == b"moov")
    kinds = []
    for kind, start, end in _boxes(data, moov[1], moov[2]):
        if kind != b"trak":
            continue
        mdia = next(b for b in _boxes(data, start, end) if b[0] == b"mdia")
        hdlr = next(b for b in _boxes(data, mdia[1], mdia[2]) if b[0] == b"hdlr")
        # version/flags (4), pre_defined (4), then the handler type.
        kinds.append(data[hdlr[1] + 8 : hdlr[1] + 12])
    return kinds


def test_demo_video_is_narrated() -> None:
    assert sorted(_handlers(VIDEO_PATH.read_bytes())) == [b"soun", b"vide"]


def test_demo_video_is_a_1080p_mp4_bounded_in_size_and_ready_to_stream() -> None:
    assert VIDEO_PATH.is_file(), f"missing demo video at {VIDEO_PATH}"
    size = VIDEO_PATH.stat().st_size
    assert 100_000 < size <= MAX_VIDEO_BYTES, f"unexpected demo video size: {size} bytes"
    data = VIDEO_PATH.read_bytes()
    # ISO Base Media File Format (MP4) always starts with a size + 'ftyp' box.
    assert data[4:8] == b"ftyp", f"invalid MP4 header: {data[:16]!r}"
    order = [kind for kind, _, _ in _boxes(data, 0, len(data))]
    # +faststart: the index comes before the media, so a browser plays it as it loads.
    assert order.index(b"moov") < order.index(b"mdat")
    assert _video_size(data) == (demo_video.VIDEO_W, demo_video.VIDEO_H)


def test_demo_validation_note_exists_and_references_the_video() -> None:
    assert VALIDATION_DOC.is_file()
    content = VALIDATION_DOC.read_text(encoding="utf-8")
    assert "hotspot-guard-demo.mp4" in content
    assert "F-001" in content
    assert "make demo-video" in content


# --- A recording, built by hand -------------------------------------------------


def _reply(
    alarm: str = "none",
    *,
    eligible: bool = True,
    hypothesis: str | None = None,
    sigma: float | None = 0.3,
    cusum: float = 0.5,
    life: float = 1.0,
) -> JsonObject:
    return {
        "theta_oil_pred": 60.0,
        "theta_hs_pred": 80.0,
        "residual_oil": -0.25,
        "residual_hs": 0.5,
        "cusum_pos": cusum,
        "cusum_neg": cusum / 2,
        "alarm": alarm,
        "fault_hypothesis": hypothesis,
        "life_consumed_h": life,
        "detection_eligible": eligible,
        "sigma_residual_oil_k": sigma,
        "sigma_residual_hs_k": sigma,
    }


def _sample(t: float, reply: JsonObject, *, status: int = 200, rtt_ms: float = 2.4) -> JsonObject:
    return {
        "t": t,
        "k_load": 0.9,
        "theta_amb_c": 25.0,
        "oil_meas_c": 59.75,
        "hs_meas_c": 80.5,
        "oil_true_c": 59.8,
        "hs_true_c": 80.4,
        "status": status,
        "rtt_ms": rtt_ms,
        "reply": reply,
    }


WARN_S: Final = demo_video.FAULT.since_s + 22 * 60
CRIT_S: Final = demo_video.FAULT.since_s + 29 * 60


def _scenario_samples() -> list[JsonObject]:
    """One sample a minute from 0 to 43 h, warning at +22 min and critical at +29."""
    samples = []
    n = round(demo_video.END_S / demo_video.SAMPLE_PERIOD_S) + 1
    for i in range(n):
        t = i * demo_video.SAMPLE_PERIOD_S
        alarm = "critical" if t >= CRIT_S else "warning" if t >= WARN_S else "none"
        hypothesis = "cooling_loss" if alarm != "none" else None
        score = 25.0 if alarm == "critical" else 12.5 if alarm == "warning" else 0.5
        reply = _reply(alarm, hypothesis=hypothesis, cusum=score, life=t / 50_000)
        samples.append(_sample(t, reply))
    return samples


@pytest.fixture(scope="module")
def recording() -> JsonObject:
    samples = _scenario_samples()
    return {
        "commit": "abc1234",
        "seed": demo_video.SEED,
        "session_id": demo_video.SESSION_ID,
        "api_version": "0.0.0",
        "backend_url": "http://127.0.0.1:1",
        "plant_argv": ["plant_trajectory"],
        "fault": {"since_s": demo_video.FAULT.since_s, "mul_tau_o": 1.4, "type": "F-001"},
        "panel_from_s": demo_video.PANEL_FROM_S,
        "panel_open_s": demo_video.PANEL_OPEN_S,
        "thresholds": {"k": 0.5, "h": 12.0, "critical": 24.0},
        "health": {"status_code": 200, "body": {"status": "ok"}},
        "state": {"params": {}},
        "samples": samples,
        "events": demo_video.derive_events(samples, demo_video.FAULT.since_s),
    }


# --- Events -----------------------------------------------------------------------


def test_events_name_the_first_warning_and_critical_after_the_fault(recording: JsonObject) -> None:
    events = recording["events"]
    assert events["warning"]["t"] == WARN_S
    assert events["warning"]["after_fault_min"] == pytest.approx(22.0)
    assert events["warning"]["hypothesis"] == "cooling_loss"
    assert events["critical"]["after_fault_min"] == pytest.approx(29.0)
    assert events["critical"]["score"] == pytest.approx(25.0)
    assert events["end"]["t"] == demo_video.END_S
    assert events["posts"] == len(recording["samples"])


def test_a_recording_without_critical_cannot_be_the_video() -> None:
    samples = [_sample(t, _reply("warning" if t > 100 else "none")) for t in (0.0, 60.0, 120.0)]
    with pytest.raises(ValueError, match="critical"):
        demo_video.derive_events(samples, 60.0)


def test_an_alarm_before_the_fault_is_refused_not_shown() -> None:
    samples = [_sample(0.0, _reply("warning")), _sample(60.0, _reply("critical"))]
    with pytest.raises(ValueError, match="before the fault"):
        demo_video.derive_events(samples, 30.0)


def test_the_environment_cannot_quietly_change_the_detector_on_screen() -> None:
    with pytest.raises(RuntimeError, match="TWIN_CUSUM_H"):
        demo_video.check_environment({"TWIN_CUSUM_H": "5", "PATH": "/bin"})
    demo_video.check_environment({"TWIN_LOG_LEVEL": "WARNING", "PATH": "/bin"})


# --- The firmware's page and its /data --------------------------------------------


def test_the_page_is_extracted_from_the_firmware_byte_for_byte() -> None:
    page = demo_video.dashboard_page()
    source = demo_video.DASHBOARD_CPP.read_text(encoding="utf-8")
    assert page.startswith("<!doctype html>")
    assert page.rstrip().endswith("</html>")
    assert f'R"html({page})html"' in source
    assert "fetch('/data'" in page


def test_the_mirror_writes_exactly_the_keys_of_the_firmware_formatter(
    recording: JsonObject,
) -> None:
    demo_video.check_mirror(demo_video.data_bodies(recording["samples"]))


def test_a_drifted_formatter_is_caught(tmp_path: Path) -> None:
    source = demo_video.DASHBOARD_CPP.read_text(encoding="utf-8")
    drifted = tmp_path / "dashboard_view.cpp"
    drifted.write_text(source.replace('twin["res_hs"]', 'twin["res_hotspot"]'), encoding="utf-8")
    bodies = demo_video.data_bodies([_sample(0.0, _reply())])
    with pytest.raises(AssertionError, match="res_hotspot"):
        demo_video.check_mirror(bodies, drifted)


def test_data_reads_like_the_esp32_answer_for_the_same_reply() -> None:
    samples = [
        _sample(0.0, _reply(eligible=False, sigma=None, hypothesis="")),
        _sample(60.0, _reply("warning", hypothesis="cooling_loss", sigma=0.0), rtt_ms=7.9),
        _sample(120.0, _reply(), status=500),
    ]
    first, second, third = demo_video.data_bodies(samples)
    twin = first["twin"]
    # Measured is predicted plus residual, as dashboard_format_data writes it.
    assert twin["oil_meas"] == pytest.approx(59.75)
    assert twin["hs_meas"] == pytest.approx(80.5)
    # An unscored step has no accumulators, a missing σ no band, "" no hypothesis.
    assert twin["cusum_pos"] is None and twin["cusum_neg"] is None
    assert twin["sigma_oil"] is None and twin["hypothesis"] is None
    assert first["reply_age_ms"] == 0
    assert second["twin"]["hypothesis"] == "cooling_loss"
    assert second["twin"]["cusum_pos"] == pytest.approx(0.5)
    assert second["twin"]["sigma_hs"] is None  # σ ≤ 0 is not a band either
    # sent_ok and the histogram count 2xx only.
    assert [b["link"]["sent_ok"] for b in (first, second, third)] == [1, 2, 2]
    assert third["link"]["rtt_count"] == 2
    assert second["link"]["rtt_p50_ms"] == 5


def test_rtt_p50_is_the_upper_edge_of_the_median_bucket_as_in_twin_wire() -> None:
    histogram = demo_video.RttHistogram()
    assert histogram.p50_ms() == 0
    for rtt in (2, 7, 12):
        histogram.record(rtt)
    assert histogram.p50_ms() == 10
    slow = demo_video.RttHistogram()
    slow.record(5_000)
    assert slow.p50_ms() == demo_video.RTT_BUCKETS * demo_video.RTT_BUCKET_MS


# --- The timeline -----------------------------------------------------------------


def test_the_page_walks_every_sample_forward_and_ends_on_the_last(recording: JsonObject) -> None:
    sched = demo_video.schedule(recording)
    frames = round(sched.duration * sched.fps)
    indices = [sched.sample_at(f / sched.fps) for f in range(frames)]
    assert all(a <= b for a, b in zip(indices, indices[1:], strict=False))
    samples = recording["samples"]
    assert samples[sched.panel_first]["t"] == demo_video.PANEL_OPEN_S
    assert samples[indices[0]]["t"] == demo_video.PANEL_FROM_S
    assert indices[-1] == len(samples) - 1


def test_each_push_in_starts_on_the_sample_that_changed_the_alarm(recording: JsonObject) -> None:
    sched = demo_video.schedule(recording)
    samples = recording["samples"]
    shown = [samples[sched.sample_at(z.start)]["t"] for z in sched.zooms]
    assert shown == [WARN_S, CRIT_S]
    for zoom in sched.zooms:
        # The page holds while the camera is in: one sample for the whole push-in.
        assert sched.sample_at(zoom.start) == sched.sample_at(zoom.end - 1e-6)
        assert sched.zoom_held(zoom.start + zoom.ramp + zoom.hold / 2) is not None


def test_a_still_key_exists_only_when_nothing_on_screen_moves(recording: JsonObject) -> None:
    sched = demo_video.schedule(recording)
    opening, architecture = sched.scenes[0], sched.scenes[1]
    assert sched.still_key(opening.start + 0.5) is None  # entrance
    assert sched.still_key(opening.end - opening.dip / 2) is None  # text leaving
    assert sched.still_key(architecture.start + 0.3) is None  # fade-in
    held = sched.still_key(architecture.start + demo_video.ENTRANCE_S + 1.0)
    assert held is not None and held[0] == "architecture"
    zoom = sched.zooms[0]
    in_zoom = sched.still_key(zoom.start + zoom.ramp + 0.1)
    before = sched.still_key(zoom.start - 0.01)
    assert in_zoom is not None and before is not None and in_zoom != before


def test_the_stage_receives_the_same_timeline(recording: JsonObject) -> None:
    payload = demo_video.schedule(recording).to_json()
    assert json.loads(json.dumps(payload)) == payload
    assert {s["id"] for s in payload["scenes"]} == {
        "opening",
        "architecture",
        "backend",
        "dashboard",
        "inject",
        "metrics",
        "closing",
    }
    stage = (demo_video.STAGE_DIR / "index.html").read_text(encoding="utf-8")
    for scene in payload["scenes"]:
        assert f'id="{scene["id"]}"' in stage


def test_narration_fits_its_scenes_and_reads_the_recording(recording: JsonObject) -> None:
    sched = demo_video.schedule(recording)
    lines = demo_video.narration(recording, sched)
    assert lines[0].start >= 0 and lines[-1].end <= sched.duration
    for line, after in zip(lines, lines[1:], strict=False):
        assert line.start < line.end <= after.start
    spoken = " ".join(line.text for line in lines)
    # The delays the voice says are the recording's, not a fixed script.
    assert "22 minutos depois da falha" in spoken
    assert "Aos 29 minutos" in spoken
    # Written for the ear: the phonemizer reads "18:00" as "dezoito zero zero".
    assert "18:00" not in spoken and "CUSUM" not in spoken
    # Each zoom is narrated while it happens.
    for zoom in sched.zooms:
        assert any(line.start <= zoom.start + 0.5 < line.end for line in lines)


def test_concat_durations_land_on_whole_frames_and_add_up() -> None:
    entries = [("a.png", 1), ("b.png", 59), ("c.png", 11_460)]
    script = demo_video.concat_script(entries, 60)
    durations = [
        int(line.split()[1][:-2]) for line in script.splitlines() if line.startswith("duration")
    ]
    assert sum(durations) == 192_000_000
    assert durations[0] == 16_667
    assert script.count("option framerate 60") == len(entries) + 1
    assert script.rstrip().splitlines()[-2] == "file 'c.png'"
    with pytest.raises(ValueError):
        demo_video.concat_script([], 60)


# --- The capture's HTTP side --------------------------------------------------------


def _get(url: str) -> tuple[int, bytes]:
    try:
        with urllib.request.urlopen(url, timeout=10) as response:  # noqa: S310 - local harness
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, b""


def test_the_harness_serves_the_page_its_data_and_the_stage_only(recording: JsonObject) -> None:
    import threading

    sched = demo_video.schedule(recording)
    harness = demo_capture.Harness(recording, sched)
    thread = threading.Thread(target=harness.serve_forever, daemon=True)
    thread.start()
    try:
        status, page = _get(f"{harness.url}/")
        assert status == 200 and page.decode() == demo_video.dashboard_page()
        status, body = _get(f"{harness.url}/data")
        data: dict[str, Any] = json.loads(body)
        assert data["twin"]["t"] == demo_video.PANEL_OPEN_S
        harness.current = sched.panel_first + 1
        _, body = _get(f"{harness.url}/data")
        assert json.loads(body)["twin"]["t"] == demo_video.PANEL_OPEN_S + 60
        assert harness.polls == 2
        assert _get(f"{harness.url}/stage/index.html")[0] == 200
        assert _get(f"{harness.url}/metrics/roc.png")[0] == 200
        assert _get(f"{harness.url}/stage/../../README.md")[0] == 404
        assert _get(f"{harness.url}/nothing")[0] == 404
    finally:
        harness.shutdown()
        harness.server_close()


def test_a_voice_model_that_is_not_the_pinned_one_is_refused(tmp_path: Path) -> None:
    model = tmp_path / f"{demo_capture.VOICE}.onnx"
    model.write_bytes(b"not the voice")
    with pytest.raises(RuntimeError, match="sha256"):
        demo_capture.voice_model(tmp_path)
    assert not model.exists()


def test_the_published_voice_has_one_take_per_line_of_the_script(recording: JsonObject) -> None:
    # `make demo-video` narrates from these takes: a line added to the script
    # without a take, or a stray take, would fail only after a 7-minute capture.
    lines = demo_video.narration(recording, demo_video.schedule(recording))
    for n in range(len(lines)):
        assert demo_capture.recorded_clip(VOICE_DIR, n).suffix == ".flac"
    assert len(list(VOICE_DIR.glob("fala*.flac"))) == len(lines)
    script = (VOICE_DIR / demo_capture.RECORDED_SCRIPT).read_text("utf-8").splitlines()
    assert len(script) == len(lines)


def test_takes_read_from_another_script_are_refused(tmp_path: Path, recording: JsonObject) -> None:
    lines = demo_video.narration(recording, demo_video.schedule(recording))
    script = tmp_path / demo_capture.RECORDED_SCRIPT
    script.write_text("".join(line.text + "\n" for line in lines), encoding="utf-8")
    demo_capture.check_recorded_script(tmp_path, lines)
    # A new recording that moved the warning: the voice would say the old delay.
    moved = [
        lines[0],
        *(demo_video.Line(x.start, x.end, x.text.replace("22", "23")) for x in lines[1:]),
    ]
    with pytest.raises(RuntimeError, match="record it again"):
        demo_capture.check_recorded_script(tmp_path, moved)
    with pytest.raises(RuntimeError, match="the script has 1"):
        demo_capture.check_recorded_script(tmp_path, lines[:1])


def test_a_recorded_line_is_found_by_number_whatever_its_format(tmp_path: Path) -> None:
    (tmp_path / "fala01.m4a").write_bytes(b"")
    (tmp_path / "fala02.wav").write_bytes(b"")
    (tmp_path / "fala02.flac").write_bytes(b"")
    assert demo_capture.recorded_clip(tmp_path, 0).name == "fala01.m4a"
    # Two takes of one line: which one goes in is the person's call, not a glob's.
    with pytest.raises(RuntimeError, match="found 2"):
        demo_capture.recorded_clip(tmp_path, 1)
    with pytest.raises(RuntimeError, match="found 0"):
        demo_capture.recorded_clip(tmp_path, 2)


def _take(ffmpeg: str, path: Path, speech_s: float) -> None:
    """A 'recording': 0.5 s of room tone, a tone for `speech_s`, 0.5 s of room tone."""
    demo_capture.subprocess.run(
        [
            ffmpeg, "-v", "error", "-y",
            "-f", "lavfi", "-i", "anoisesrc=a=0.002:d=0.5:r=48000",
            "-f", "lavfi", "-i", f"sine=f=220:d={speech_s}:r=48000",
            "-f", "lavfi", "-i", "anoisesrc=a=0.002:d=0.5:r=48000",
            "-filter_complex", "[0][1][2]concat=n=3:v=0:a=1",
            "-ac", "1", str(path),
        ],
        check=True,
    )  # fmt: skip


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_recorded_takes_are_trimmed_placed_and_held_to_their_window(tmp_path: Path) -> None:
    voice, work = tmp_path / "voz", tmp_path / "work"
    voice.mkdir()
    _take("ffmpeg", voice / "fala01.wav", 1.0)
    _take("ffmpeg", voice / "fala02.wav", 1.0)
    lines = (demo_video.Line(0.5, 1.8, "um"), demo_video.Line(2.0, 3.5, "dois"))
    (voice / demo_capture.RECORDED_SCRIPT).write_text("um\ndois\n", encoding="utf-8")
    # Untrimmed, each take is 2 s and would not fit a 1.3 s window.
    out = demo_capture.narrate(
        lines, work, cache_dir=tmp_path, duration=4.0, voice_dir=voice, say=lambda _: None
    )
    rate, pcm = demo_capture._read_wav(out)
    assert rate == demo_capture.RECORDED_RATE
    assert len(pcm) == 4 * rate * 2
    samples = struct.unpack(f"<{len(pcm) // 2}h", pcm)
    loud = [i / rate for i, s in enumerate(samples) if abs(s) > 3000]
    # The tone starts where its line does, give or take the trim's margin.
    assert abs(loud[0] - 0.5) < 0.1
    assert any(2.0 <= t < 2.1 for t in loud)
    # A take longer than its window is refused, not sped up.
    _take("ffmpeg", voice / "fala02.wav", 2.0)
    with pytest.raises(RuntimeError, match="past its window"):
        demo_capture.narrate(
            lines, work, cache_dir=tmp_path, duration=4.0, voice_dir=voice, say=lambda _: None
        )


def test_a_chart_js_tarball_that_is_not_npm_s_is_refused(tmp_path: Path) -> None:
    (tmp_path / "chart.js-4.4.1.tgz").write_bytes(b"not the tarball")
    with pytest.raises(RuntimeError, match="integrity"):
        demo_capture.chart_js(tmp_path)
    assert not (tmp_path / "chart.js-4.4.1.tgz").exists()


# --- The whole path ------------------------------------------------------------------


@pytest.mark.slow
@pytest.mark.skipif(
    shutil.which("ffmpeg") is None
    or not any(
        shutil.which(n)
        for n in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable")
    ),
    reason="needs Chromium and ffmpeg",
)
def test_record_and_capture_one_frame_of_the_alarm(tmp_path: Path) -> None:
    """The real path: C++ plant, uvicorn, every POST, the page in Chromium."""
    assert demo_capture.main(["record", "--work-dir", str(tmp_path)]) == 0
    recording = demo_video.read_recording(tmp_path / "recording.json")
    events = recording["events"]
    assert events["posts"] == round(demo_video.END_S / demo_video.SAMPLE_PERIOD_S) + 1
    # The video's claim, kept honest: F-001 at 18:00 alarms inside the 45 min of spec §9.
    assert 0 < events["warning"]["after_fault_min"] < events["critical"]["after_fault_min"] <= 45
    sched = demo_video.schedule(recording)
    at = sched.zooms[0].start + sched.zooms[0].ramp + 0.5
    assert demo_capture.main(["capture", "--work-dir", str(tmp_path), "--at", str(at)]) == 0
    frame = next((tmp_path / "frames").glob("at-*.png"))
    assert frame.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

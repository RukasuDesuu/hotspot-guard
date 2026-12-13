"""The live demo (`make demo-live`): what the screen recording shows has to be real.

The plant is the firmware's C++ compiled on the host, so these need a C++
compiler; the whole run, warm-up included, is the `slow` test at the end.
"""

from __future__ import annotations

import io
import json
import re
import shutil
import urllib.request

import pytest

from twin import demo_live, demo_video

needs_cxx = pytest.mark.skipif(
    shutil.which("c++") is None and shutil.which("g++") is None, reason="needs a C++ compiler"
)
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def test_clock_is_the_hour_of_the_daily_profile() -> None:
    assert demo_live.clock(42 * demo_video.HOUR_S) == "18:00"
    assert demo_live.clock(40.5 * demo_video.HOUR_S) == "16:30"
    assert demo_live.clock(48 * demo_video.HOUR_S) == "00:00"


def test_times_of_day_land_on_the_day_the_video_injects() -> None:
    # 18:00 is 42 h, where the 6.4 video injects F-001.
    assert demo_live.plant_time("18:00") == 42 * demo_video.HOUR_S
    assert demo_live.plant_time("16:30") == demo_live.START_S
    assert demo_live.plant_time("41,5") == 41.5 * demo_video.HOUR_S
    with pytest.raises(ValueError, match="time of day"):
        demo_live.plant_time("25:00")


def _sample(alarm: str = "none", status: int = 200, rtt_ms: float = 3.0) -> demo_video.JsonObject:
    return {
        "t": 42.5 * demo_video.HOUR_S,
        "oil_meas_c": 62.4,
        "status": status,
        "rtt_ms": rtt_ms,
        "reply": {
            "theta_oil_pred": 61.9,
            "theta_hs_pred": 83.0,
            "residual_oil": 0.5,
            "residual_hs": 0.3,
            "detection_eligible": True,
            "cusum_pos": 0.4,
            "cusum_neg": 26.4,
            "sigma_residual_oil_k": 0.3,
            "sigma_residual_hs_k": 0.3,
            "alarm": alarm,
            "fault_hypothesis": "cooling_loss" if alarm != "none" else None,
        },
    }


def test_the_panel_feed_answers_what_the_video_mirror_answers() -> None:
    samples = [_sample(rtt_ms=2.0), _sample("warning", rtt_ms=9.0), _sample("critical", 503)]
    feed = demo_live.PanelFeed()
    live = [feed.push(s) for s in samples]
    assert live == demo_video.data_bodies(samples)
    demo_video.check_mirror(live)


def test_a_step_line_shows_the_reply_in_celsius() -> None:
    line = ANSI.sub("", demo_live.step_line(_sample("critical")))
    assert "18:30" in line and "POST /twin/step 200" in line
    # The prediction is °C already; the first draft printed it as −210 °C.
    assert "óleo 62,4 °C (twin 61,9)" in line
    assert "CUSUM  26,4" in line and "critical" in line and "cooling_loss" in line


def test_the_alarm_banner_counts_from_the_fault() -> None:
    banner = ANSI.sub("", demo_live.alarm_banner(_sample("warning"), 42 * demo_video.HOUR_S))
    assert "WARNING (+30 min após a falha)" in banner and "cooling_loss" in banner
    assert "após a falha" not in demo_live.alarm_banner(_sample("warning"), None)


@needs_cxx
def test_injecting_changes_the_plant_only_from_the_fault_on() -> None:
    plant = demo_live.LivePlant.nominal()
    before = plant.body(100), plant.body(2600)
    since = float(plant.run.t_s[2520])
    plant.inject(since)
    assert plant.fault_since_s == since
    # Same plant and same noise up to the fault: nothing on screen jumps.
    assert plant.body(100) == before[0]
    # τ_o × 1.4: with the load rising after 18:00, the oil now lags behind.
    assert plant.body(2600)["theta_oil_meas"] < before[1]["theta_oil_meas"]


@needs_cxx
@pytest.mark.slow
def test_a_live_run_alarms_and_serves_the_firmware_page(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for key in [k for k in __import__("os").environ if k.startswith("TWIN_")]:
        monkeypatch.delenv(key)
    served: dict[str, bytes] = {}
    publish = demo_live.Panel.publish

    def spy(self: demo_live.Panel, body: demo_video.JsonObject) -> None:
        publish(self, body)
        if not served:
            with urllib.request.urlopen(self.url) as page:  # noqa: S310 - local
                served["page"] = page.read()
        with urllib.request.urlopen(self.url + "data") as data:  # noqa: S310 - local
            served["data"] = data.read()

    monkeypatch.setattr(demo_live.Panel, "publish", spy)
    code = demo_live.run(
        start_s=41.9 * demo_video.HOUR_S,
        rate=1000.0,
        fault_at_s=42 * demo_video.HOUR_S,
        port=0,
        browser=False,
        wait_for_enter=False,
        stdin=io.StringIO(),
    )
    assert code == 0
    out = ANSI.sub("", capsys.readouterr().out)
    assert "18:00 — F-001 injetada" in out
    assert "alarme WARNING" in out and "alarme CRITICAL" in out
    assert served["page"].decode("utf-8") == demo_video.dashboard_page()
    assert json.loads(served["data"])["twin"]["alarm"] == "critical"

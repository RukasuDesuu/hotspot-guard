"""Software-in-the-loop half of tarefa 1.7: 3600 samples through the real
endpoint into the real Parquet log, judged by the real link_report.

This does not replace the Wokwi run (wokwi/run_gate_1_2.sh) — it cannot see
WiFi, the firmware's retry path or real timing, so drift and round-trip are not
asserted here. It pins the backend half: nothing the endpoint accepts is lost
between the request and the Parquet file.
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import twin.api
from twin.link_report import TIME_COMPRESSION, load
from twin.storage import SampleLog

N = 3600


def test_3600_samples_reach_parquet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "samples.parquet"
    monkeypatch.setattr(twin.api, "sample_log", SampleLog(path))
    # Context manager runs the lifespan, so shutdown flushes the last batch.
    with TestClient(twin.api.app) as client:
        for k in range(N):
            body = {
                "t": k * TIME_COMPRESSION,
                "I_load": 0.8,
                "theta_amb": 25.0,
                "theta_oil_meas": 68.4,
                "theta_hs_meas": 84.2,
            }
            assert client.post("/twin/step", json=body).status_code == 200
    report = load(path, expected=N)
    assert (report.received, report.missing, report.longest_run) == (N, 0, N)

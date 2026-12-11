"""Per-run PDF report and GET /report/latest (tarefa 6.1)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import twin.api
from twin import report_gen
from twin.model import NOMINAL
from twin.report_gen import Provenance, ReportError, read_log
from twin.storage import Sample, TwinState, TwinStore
from twin.suite_run import activate_nominal_fit

client = TestClient(twin.api.app)

SAMPLE = Sample(
    t=60.0, I_load=0.8, theta_amb=298.15, theta_oil_meas=341.55, theta_hs_meas=357.35
)


def _log_lines() -> list[dict[str, Any]]:
    """A minimal but realistic log: the shapes `twin.suite_run` writes."""
    return [
        {
            "event": "suite_start",
            "driver": "host",
            "scenarios": ["F-001", "N-001"],
            "warmup_s": 86400.0,
            "base_seed": 5200,
            "seeds_cap": 2,
            "jobs": 2,
        },
        {
            "event": "scenario",
            "id": "F-001",
            "name": "Ventilador queimado",
            "passed": False,
            "seeds_run": 2,
            "seeds_required": 20,
            "simulated_days": 2.0,
            "window_s": [86400.0, 172800.0],
            "injected_at_s": 108000.0,
            "baseline_life_h": 2.5,
            "wall_s": 7.1,
            "seeds": [
                {"seed": 5200, "first_alarm_s": 111240.0, "life_consumed_h": 2.57},
                {"seed": 5201, "first_alarm_s": 111360.0, "life_consumed_h": 2.57},
            ],
        },
        {
            "event": "criterion",
            "id": "F-001",
            "kind": "detection_delay",
            "passed": False,
            "detail": "warning in 54 min at worst against 45 min",
            "measured": {"max_delay_s": 3240.0, "seeds_missed": 0, "unused": None},
        },
        {
            "event": "metrics",
            "directory": "",
            "files": [],
            "h": 12.0,
            "tpr_window": 0.0,
            "fpr_window": 0.0,
            "nominal_runs": 2,
            "nominal_days": 2.0,
            "unmeasured_auc": [],
            "note": "",
            "scenarios": [
                {
                    "id": "F-001",
                    "exposure_s": 2700.0,
                    "auc": 0.945,
                    "auc_unbounded": 1.0,
                    "tpr_window": 0.0,
                    "fpr_window": 0.0,
                    "delay_median_s": 3150.0,
                    "delay_worst_s": 3240.0,
                    "positives": 2,
                    "negatives": 64,
                    "negatives_from": "blocks",
                }
            ],
        },
        {
            "event": "suite",
            "passed": False,
            "scenarios": 2,
            "failed": ["F-001"],
            "simulated_days": 4.0,
            "wall_s": 14.8,
        },
    ]


def _write_log(path: Path, lines: list[dict[str, Any]] | None = None) -> Path:
    body = "\n".join(json.dumps(line) for line in (_log_lines() if lines is None else lines))
    path.write_text(body + "\n", encoding="utf-8")
    return path


def test_read_log_copies_the_verdict_instead_of_recomputing_it(tmp_path: Path) -> None:
    run = read_log(_write_log(tmp_path / "run.jsonl"))
    assert run.driver == "host" and run.passed is False and run.failed == ("F-001",)
    assert run.complete and run.base_seed == 5200 and run.seeds_cap == 2
    scenario = run.scenarios[0]
    assert scenario.id == "F-001" and not scenario.passed
    assert scenario.seeds_run == 2 and scenario.seeds_required == 20
    assert scenario.life_consumed_h == (2.57, 2.57)
    # The criterion's verdict is the log's, not one this module derived.
    assert [(c.kind, c.passed) for c in scenario.criteria] == [("detection_delay", False)]


def test_read_log_accepts_a_run_that_was_killed_halfway(tmp_path: Path) -> None:
    """The nightly job can lose a run mid-scenario; the report still comes out."""
    lines = _log_lines()[:3]
    run = read_log(_write_log(tmp_path / "partial.jsonl", lines))
    assert not run.complete and run.passed is None and run.metrics is None
    assert len(run.scenarios) == 1


def test_read_log_rejects_a_corrupted_line(tmp_path: Path) -> None:
    path = tmp_path / "bad.jsonl"
    path.write_text('{"event": "suite_start"}\nnot json\n', encoding="utf-8")
    with pytest.raises(ReportError, match="not JSON"):
        read_log(path)


def test_read_log_rejects_a_log_with_no_run_in_it(tmp_path: Path) -> None:
    path = tmp_path / "empty.jsonl"
    path.write_text('{"event": "suite_start"}\n', encoding="utf-8")
    with pytest.raises(ReportError, match="no scenario"):
        read_log(path)


def test_read_log_keeps_an_error_run(tmp_path: Path) -> None:
    lines = [{"event": "suite_start", "driver": "host"}, {"event": "suite_error", "error": "boom"}]
    run = read_log(_write_log(tmp_path / "error.jsonl", lines))
    assert run.error == "boom" and not run.complete and run.scenarios == ()


def test_pdf_carries_the_four_things_the_dod_names(tmp_path: Path) -> None:
    """Params + IC, test results, ROC, life and the commit hash, in one file."""
    log = _write_log(tmp_path / "run.jsonl")
    out = tmp_path / "report.pdf"
    written = report_gen.build(log, out=out, html_too=True)
    assert written[0] == out and out.read_bytes()[:5] == b"%PDF-"
    html = (tmp_path / "report.html").read_text(encoding="utf-8")
    # The report states what it has and names what it does not: no --db here,
    # so the parameters section has to say so instead of printing the nameplate.
    assert "activate_nominal_fit" in html
    assert "F-001" in html and "detection_delay" in html
    assert "0.945" in html and "Vida útil consumida" in html
    assert "Gate 5 → 6" in html


def test_report_does_not_declare_a_gate_passed(tmp_path: Path) -> None:
    """Measuring a gate is a PR of its own (CONTRIBUTING.md), never a side effect."""
    log = _write_log(tmp_path / "run.jsonl")
    report_gen.build(log, out=tmp_path / "r.pdf", html_too=True)
    html = (tmp_path / "r.html").read_text(encoding="utf-8")
    assert "não o veredito do gate" in html


def test_report_reads_params_and_life_from_a_store(tmp_path: Path) -> None:
    db = tmp_path / "twin.db"
    with TwinStore(db) as store:
        store.commit(
            "default",
            SAMPLE,
            TwinState(t=60.0, theta_oil=340.0, delta_theta_hs=16.0, life_consumed_s=3600.0),
            None,
        )
    snapshot = report_gen.twin_snapshot(db, "default")
    # A store with no identification is reported as unidentified, not as a fit.
    assert snapshot.status == "unidentified" and not snapshot.identified
    assert snapshot.params == NOMINAL and snapshot.life_consumed_h == 1.0
    log = _write_log(tmp_path / "run.jsonl")
    report_gen.build(log, out=tmp_path / "r.pdf", db=db, html_too=True)
    html = (tmp_path / "r.html").read_text(encoding="utf-8")
    assert "sem intervalos" in html and str(db) in html


def test_a_stand_in_activation_is_not_reported_as_an_identification(tmp_path: Path) -> None:
    """`activate_nominal_fit` writes unit intervals over a zero covariance.

    It goes through the shipped activation path, so the session reads
    `qualified` with intervals; calling that an identified transformer in a
    report would hand the reader four parameters nobody fitted.
    """
    db = tmp_path / "suite.db"
    with TwinStore(db) as store:
        activate_nominal_fit(store, session="default")
    snapshot = report_gen.twin_snapshot(db, "default")
    assert snapshot.status == "qualified" and snapshot.confidence_95 is not None
    assert not snapshot.has_covariance and not snapshot.identified
    report_gen.build(
        _write_log(tmp_path / "run.jsonl"), out=tmp_path / "r.pdf", db=db, html_too=True
    )
    assert "covariância zero" in (tmp_path / "r.html").read_text(encoding="utf-8")


def test_life_figure_is_300_dpi_and_skipped_when_no_life_was_reported(tmp_path: Path) -> None:
    run = read_log(_write_log(tmp_path / "run.jsonl"))
    path = report_gen.life_figure(run, tmp_path)
    assert path is not None and path.name == report_gen.LIFE_PNG
    # 300 dpi is what the article's figure folder asks for; read it back from
    # the PNG's own pHYs chunk (pixels per metre) instead of trusting the call.
    data = path.read_bytes()
    offset = data.index(b"pHYs") + 4
    ppm = int.from_bytes(data[offset : offset + 4], "big")
    assert round(ppm * 0.0254) == report_gen.PNG_DPI
    # A scenario that reported no seed (a run killed before its first one)
    # gets no figure rather than an empty pair of axes.
    lines = [dict(line) for line in _log_lines()]
    for line in lines:
        if line["event"] == "scenario":
            line["seeds"] = []
    empty = read_log(_write_log(tmp_path / "x.jsonl", lines))
    assert report_gen.life_figure(empty, tmp_path / "none") is None


def test_default_name_separates_two_runs_of_the_same_checkout() -> None:
    from datetime import UTC, datetime

    when = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
    first = Provenance(commit="0" * 40, dirty=False, generated_at=when, api_version="")
    second = Provenance(
        commit="0" * 40,
        dirty=True,
        generated_at=datetime(2026, 12, 11, 9, 1, tzinfo=UTC),
        api_version="",
    )
    assert report_gen.default_name(first) == "report-000000000000-20261211T090000Z.pdf"
    assert report_gen.default_name(first) != report_gen.default_name(second)
    assert "dirty" in report_gen.default_name(second)


def test_cli_writes_the_report_and_names_it_after_the_commit(tmp_path: Path) -> None:
    log = _write_log(tmp_path / "run.jsonl")
    out = tmp_path / "reports"
    assert report_gen.main([str(log), "--out", str(out)]) == 0
    written = list(out.glob("report-*.pdf"))
    assert len(written) == 1 and written[0].read_bytes()[:5] == b"%PDF-"


def test_cli_returns_2_on_a_log_it_cannot_read(tmp_path: Path) -> None:
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{]\n", encoding="utf-8")
    assert report_gen.main([str(bad), "--out", str(tmp_path / "r.pdf")]) == 2


# --- GET /report/latest ------------------------------------------------------


def test_report_latest_404s_before_any_report(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(twin.api, "report_dir", None)
    response = client.get("/report/latest")
    assert response.status_code == 404
    assert "report_gen.py" in response.json()["detail"]


def test_report_latest_serves_the_newest_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(twin.api, "report_dir", tmp_path)
    older = tmp_path / "report-aaa.pdf"
    older.write_bytes(b"%PDF-1.7 older")
    newer = tmp_path / "report-bbb.pdf"
    newer.write_bytes(b"%PDF-1.7 newer")
    # Newest by mtime, not by name: a file copied out of a CI artifact keeps
    # the name it was given and still has to win.
    import os

    os.utime(older, (1_000_000, 1_000_000))
    os.utime(newer, (2_000_000, 2_000_000))
    response = client.get("/report/latest")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.content == b"%PDF-1.7 newer"


def test_report_latest_ignores_files_that_are_not_reports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(twin.api, "report_dir", tmp_path)
    (tmp_path / "run.jsonl").write_text("{}\n", encoding="utf-8")
    (tmp_path / "roc.png").write_bytes(b"\x89PNG")
    assert client.get("/report/latest").status_code == 404
    (tmp_path / "report.html").write_text("<html></html>", encoding="utf-8")
    response = client.get("/report/latest")
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/html")


def test_report_dir_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TWIN_REPORT_DIR", raising=False)
    assert twin.api.report_dir_from_env() is None
    monkeypatch.setenv("TWIN_REPORT_DIR", "/tmp/reports")
    assert twin.api.report_dir_from_env() == Path("/tmp/reports")


def test_openapi_declares_the_route_and_its_404() -> None:
    schema = client.get("/openapi.json").json()
    responses = schema["paths"]["/report/latest"]["get"]["responses"]
    assert set(responses) >= {"200", "404"}
    assert "application/pdf" in responses["200"]["content"]


def test_the_report_shows_when_the_fault_went_in_and_when_each_seed_alarmed(
    tmp_path: Path,
) -> None:
    """The two numbers the delay criterion is a difference of."""
    report_gen.build(_write_log(tmp_path / "run.jsonl"), out=tmp_path / "r.pdf", html_too=True)
    html = (tmp_path / "r.html").read_text(encoding="utf-8")
    assert "injeção em t = 30.0 h" in html
    assert "1º alarme 30.9–30.9 h em 2/2 sementes" in html


def test_the_name_and_the_header_carry_the_same_reading(tmp_path: Path) -> None:
    """One `Provenance` per report: a second `git` call could disagree with the first."""
    stamp = report_gen.provenance()
    out = tmp_path / report_gen.default_name(stamp)
    report_gen.build(
        _write_log(tmp_path / "run.jsonl"), out=out, stamp=stamp, html_too=True
    )
    html = out.with_suffix(".html").read_text(encoding="utf-8")
    assert f"{stamp.generated_at:%Y-%m-%d %H:%M}" in html
    assert stamp.generated_at.strftime("%Y%m%dT%H%M%SZ") in out.name

from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from twin.link_report import (
    TIME_COMPRESSION,
    RttEvidence,
    analyze,
    format_report,
    main,
    rtt_from_serial,
)

NS = 1_000_000_000
SERIAL = Path("serial.log")
GOOD_RTT = RttEvidence(source=SERIAL, p50_ms=40.0, count=3540)


def clean_run(n: int, wall_period_s: float = 1.0) -> tuple[list[float], list[int]]:
    t = [k * TIME_COMPRESSION for k in range(n)]
    received = [int(k * wall_period_s * NS) for k in range(n)]
    return t, received


def write_parquet(path: Path, n: int = 3600) -> Path:
    t, rx = clean_run(n)
    pq.write_table(pa.table({"received_at_ns": rx, "t": t}), path)
    return path


def test_clean_run_passes() -> None:
    r = analyze(*clean_run(3600), expected=3600, rtt=GOOD_RTT)
    assert (r.missing, r.duplicates, r.longest_run) == (0, 0, 3600)
    assert r.drift == pytest.approx(0.0)
    assert r.passed
    report = format_report(r)
    assert "Gate 1 -> 2     PASS" in report
    assert "40 ms over 3540 round-trips" in report


def test_gap_is_counted_and_fails() -> None:
    t, rx = clean_run(3600)
    del t[1000:1003], rx[1000:1003]
    r = analyze(t, rx, expected=3500, rtt=GOOD_RTT)
    assert r.missing == 3
    assert not r.passed


def test_short_run_fails() -> None:
    assert not analyze(*clean_run(100), expected=3600, rtt=GOOD_RTT).passed


def test_retry_duplicates_are_reported_not_failed() -> None:
    t, rx = clean_run(3600)
    t.insert(10, t[10])
    rx.insert(11, rx[10] + 600_000_000)
    r = analyze(t, rx, expected=3600, rtt=GOOD_RTT)
    assert r.duplicates == 1 and r.missing == 0 and r.passed
    assert r.t_regressions == 0
    assert "duplicates from retries: 1" in format_report(r)


def test_plant_reboot_is_reported_as_reboot_not_retries() -> None:
    # Reboot depois de 100 amostras: o `t` recomeça em 0 (reprodução do review).
    t1, rx1 = clean_run(100)
    t2, rx2 = clean_run(3620)
    t = t1 + t2
    rx = rx1 + [rx1[-1] + NS + x for x in rx2]
    r = analyze(t, rx, expected=3600, rtt=GOOD_RTT)
    assert r.t_regressions == 1
    assert not r.passed
    report = format_report(r)
    assert "plant reboot?" in report
    assert "duplicates from retries" not in report


def test_slow_plant_is_drift() -> None:
    # 2 % slow: each 1 s tick takes 1.02 s of wall clock.
    r = analyze(*clean_run(3600, wall_period_s=1.02), expected=3600, rtt=GOOD_RTT)
    assert r.drift == pytest.approx(0.02, rel=1e-3)
    assert not r.passed


def test_backlog_after_outage_is_not_drift() -> None:
    # What the FIFO of #59 actually produces: a 60 s outage starting at sample
    # 1000. Nothing arrives while the link is down; when it returns at the wall
    # second sample 1060 is produced, the backlog 1000..1059 drains *in order*
    # ahead of 1060, ~10 ms apart, and the live stream resumes behind it.
    t, rx = clean_run(3600)
    back = rx[1060]
    for k in range(1000, 1061):
        rx[k] = back + (k - 1000) * 10_000_000
    assert rx == sorted(rx)  # FIFO: arrival order == plant-time order
    r = analyze(t, rx, expected=3600, rtt=GOOD_RTT)
    assert r.missing == 0
    assert r.drift is not None and abs(r.drift) < 1e-3
    assert r.passed


def test_rtt_over_limit_fails(tmp_path: Path) -> None:
    serial = tmp_path / "serial.log"
    serial.write_text(
        "twin: submitted=60 ok=60 rtt_p50=35 ms rtt_n=60\n"
        "twin: submitted=3600 ok=3600 rtt_p50=250 ms rtt_n=3540\n"
    )
    rtt = rtt_from_serial(serial)
    assert (rtt.p50_ms, rtt.count) == (250.0, 3540)
    assert not analyze(*clean_run(3600), expected=3600, rtt=rtt).passed


def test_serial_without_rtt_line_fails(tmp_path: Path) -> None:
    # Review do #60: Wokwi caiu antes do 1º log horário. Antes isto dava PASS.
    serial = tmp_path / "serial.log"
    serial.write_text("plant: IEC 60076-7 ONAN/ONAF\n")
    r = analyze(*clean_run(3600), expected=3600, rtt=rtt_from_serial(serial))
    assert not r.passed
    report = format_report(r)
    assert f"MISSING: no rtt_p50 line in {serial}" in report
    assert "pass --serial" not in report
    assert "Gate 1 -> 2     FAIL" in report


def test_rtt_over_too_few_samples_fails() -> None:
    # A good-looking median over 40 of 3600 round-trips (the rest in bad_reply,
    # say) does not show the link meets the gate.
    rtt = RttEvidence(source=SERIAL, p50_ms=40.0, count=40)
    r = analyze(*clean_run(3600), expected=3600, rtt=rtt)
    assert not r.passed
    assert "too few: need >= 3240" in format_report(r)


def test_without_serial_verdict_is_not_a_gate_verdict() -> None:
    r = analyze(*clean_run(3600), expected=3600)
    assert r.passed
    assert "NOT a Gate verdict" in format_report(r)


def test_cli_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = write_parquet(tmp_path / "s.parquet")
    serial = tmp_path / "serial.log"
    serial.write_text("twin: ok=3600 rtt_p50=40 ms rtt_n=3540\n")
    assert main([str(path), "--serial", str(serial)]) == 0
    assert "Gate 1 -> 2     PASS\n" in capsys.readouterr().out
    assert main([str(path), "--expected", "4000", "--serial", str(serial)]) == 1


def test_cli_serial_without_rtt_exits_nonzero(tmp_path: Path) -> None:
    # Reprodução exata do review: Parquet limpo + serial sem linha `twin:`.
    path = write_parquet(tmp_path / "s.parquet")
    serial = tmp_path / "serial.log"
    serial.write_text("")
    assert main([str(path), "--serial", str(serial)]) == 1

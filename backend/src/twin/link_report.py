"""Gate 1 -> 2 verdict from the backend's Parquet sample log (tarefa 1.7).

Usage::

    python -m twin.link_report samples.parquet [--expected 3600] [--serial serial.log]

Checks, from plano §3 Fase 1 and issue #7:

* **0 amostras perdidas** — the plant posts one sample per wall second and each
  sample advances plant time by ``kPlantTimeCompression`` = 60 s, so the run is
  complete iff the distinct ``t`` values form an unbroken 60 s grid of at least
  ``--expected`` points.
* **Drift temporal < 1 %** — wall time spanned on the server vs the wall time
  the plant claims to have spanned (Δt_sim / 60). Measured between the first and
  last sample *received in order*, so a backlog drained after an outage does
  not count as drift: it is a delivery delay, and the loss check covers it.
* **Round-trip mediano < 200 ms** — round-trip is only observable on the
  client, so it is read from the firmware's hourly serial log line
  (``rtt_p50=<ms> ms rtt_n=<count>``). With ``--serial``, a log with no such
  line FAILS — an unmeasured criterion must never read as a pass — and so does
  a median computed over fewer than ``RTT_MIN_COVERAGE`` of the expected
  samples. Without ``--serial`` only loss and drift are judged, and the verdict
  says it is not a Gate verdict.

Interpreting a drift failure on Wokwi: the firmware paces itself with
``millis()``, which in the simulator is *simulated* time, while the backend
stamps samples with host wall-clock time. If the headless simulation runs
below 100 % real-time speed, drift fails with nothing wrong in the firmware.
Check the simulation speed ``wokwi-cli`` reports before blaming the plant loop.

Duplicates are expected and harmless: a retry after a 500 ms timeout re-posts
a sample the server may already have stored. They are reported, not failed.
The firmware drains its buffer in FIFO order, so in arrival order ``t`` only
ever repeats (retry) or advances. A drop of more than one sample period means
plant time restarted — an ESP32 reboot — and the repeated ``t`` values it
produces are reported as such, not as retries.
"""

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import pyarrow.parquet as pq

# Mirrors firmware/src/plant.h: 1 s wall = 60 s plant time.
TIME_COMPRESSION = 60.0
SAMPLE_PERIOD_SIM_S = TIME_COMPRESSION  # one sample per 1 s wall tick
DRIFT_LIMIT = 0.01
RTT_LIMIT_MS = 200.0
# The firmware logs its cumulative histogram once per 60 wall seconds, so the
# last line of a 3600-sample run covers ~3540 of them; 90 % leaves room for
# that and for boot-time WiFi association, but rejects a median taken over a
# handful of round-trips (e.g. most replies landing in bad_reply).
RTT_MIN_COVERAGE = 0.9
# Plant time is a sum of 1.0 s RK4 steps in double, exact far beyond any run.
_T_TOLERANCE_S = 1e-6

_RTT_RE = re.compile(r"rtt_p50=(\d+) ms rtt_n=(\d+)")


@dataclass(frozen=True)
class RttEvidence:
    """What the serial log says about round-trip, or why it says nothing."""

    source: Path | None  # None: --serial not given, RTT not judged
    p50_ms: float | None = None  # None with a source: no rtt_p50 line in the log
    count: int = 0


@dataclass(frozen=True)
class LinkReport:
    received: int
    unique: int
    duplicates: int
    missing: int
    longest_run: int
    drift: float | None
    rtt: RttEvidence
    expected: int
    t_regressions: int = 0

    @property
    def rtt_judged(self) -> bool:
        return self.rtt.source is not None

    @property
    def rtt_ok(self) -> bool:
        if not self.rtt_judged:
            return True  # Not part of this verdict; format_report says so.
        return (
            self.rtt.p50_ms is not None
            and self.rtt.p50_ms < RTT_LIMIT_MS
            and self.rtt.count >= RTT_MIN_COVERAGE * self.expected
        )

    @property
    def passed(self) -> bool:
        drift_ok = self.drift is not None and abs(self.drift) < DRIFT_LIMIT
        return self.missing == 0 and self.longest_run >= self.expected and drift_ok and self.rtt_ok


def analyze(
    t: list[float],
    received_at_ns: list[int],
    expected: int,
    rtt: RttEvidence = RttEvidence(source=None),  # noqa: B008 - frozen, immutable default
) -> LinkReport:
    unique_t = sorted(set(t))
    steps = [
        round((b - a) / SAMPLE_PERIOD_SIM_S) for a, b in zip(unique_t, unique_t[1:], strict=False)
    ]
    missing = sum(max(step - 1, 0) for step in steps)

    longest = current = 1 if unique_t else 0
    for step in steps:
        current = current + 1 if step == 1 else 1
        longest = max(longest, current)

    return LinkReport(
        received=len(t),
        unique=len(unique_t),
        duplicates=len(t) - len(unique_t),
        missing=missing,
        longest_run=longest,
        drift=_drift(t, received_at_ns),
        rtt=rtt,
        expected=expected,
        t_regressions=_t_regressions(t, received_at_ns),
    )


def _t_regressions(t: list[float], received_at_ns: list[int]) -> int:
    # A retry repeats the previous `t`; stepping back more than one period
    # only happens when the plant restarts from zero.
    order = sorted(range(len(t)), key=lambda i: received_at_ns[i])
    return sum(
        1 for a, b in zip(order, order[1:], strict=False) if t[b] < t[a] - SAMPLE_PERIOD_SIM_S
    )


def _drift(t: list[float], received_at_ns: list[int]) -> float | None:
    # Arrival order, keeping only samples that advanced plant time: retries and
    # backlog arrive late and would read as the plant running slow.
    order = sorted(range(len(t)), key=lambda i: received_at_ns[i])
    in_order: list[int] = []
    for i in order:
        if not in_order or t[i] > t[in_order[-1]] + _T_TOLERANCE_S:
            in_order.append(i)
    if len(in_order) < 2:
        return None
    first, last = in_order[0], in_order[-1]
    wall_s = (received_at_ns[last] - received_at_ns[first]) / 1e9
    claimed_wall_s = (t[last] - t[first]) / TIME_COMPRESSION
    return (wall_s - claimed_wall_s) / claimed_wall_s


def rtt_from_serial(path: Path) -> RttEvidence:
    """Last ``rtt_p50``/``rtt_n`` pair the firmware logged (cumulative since boot)."""
    matches = _RTT_RE.findall(path.read_text(errors="replace"))
    if not matches:
        return RttEvidence(source=path)
    p50, count = matches[-1]
    return RttEvidence(source=path, p50_ms=float(p50), count=int(count))


def load(path: Path, expected: int, serial: Path | None = None) -> LinkReport:
    table = pq.read_table(path, columns=["t", "received_at_ns"])
    rtt = rtt_from_serial(serial) if serial is not None else RttEvidence(source=None)
    return analyze(
        table.column("t").to_pylist(), table.column("received_at_ns").to_pylist(), expected, rtt
    )


def format_report(r: LinkReport) -> str:
    drift = "n/a" if r.drift is None else f"{r.drift * 100:+.3f} %"
    if not r.rtt_judged:
        rtt = "not judged (pass --serial)"
    elif r.rtt.p50_ms is None:
        rtt = f"MISSING: no rtt_p50 line in {r.rtt.source}"
    else:
        need = RTT_MIN_COVERAGE * r.expected
        coverage = "" if r.rtt.count >= need else f", too few: need >= {need:.0f}"
        rtt = f"{r.rtt.p50_ms:.0f} ms over {r.rtt.count} round-trips{coverage}"
    if r.passed and not r.rtt_judged:
        verdict = "PASS on loss/drift only - NOT a Gate verdict (round-trip not judged)"
    else:
        verdict = "PASS" if r.passed else "FAIL"
    if r.t_regressions:
        dup_cause = f"repeated t: {r.duplicates}; t regressed {r.t_regressions}x - plant reboot?"
    else:
        dup_cause = f"duplicates from retries: {r.duplicates}"
    lines = [
        f"received        {r.received}",
        f"unique samples  {r.unique}  ({dup_cause})",
        f"missing         {r.missing}",
        f"longest run     {r.longest_run}  (need >= {r.expected})",
        f"temporal drift  {drift}  (limit ±{DRIFT_LIMIT * 100:.0f} %)",
        f"rtt median      {rtt}  (limit < {RTT_LIMIT_MS:.0f} ms)",
        f"Gate 1 -> 2     {verdict}",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("parquet", type=Path)
    parser.add_argument("--expected", type=int, default=3600)
    parser.add_argument("--serial", type=Path, default=None)
    args = parser.parse_args(argv)
    report = load(args.parquet, args.expected, args.serial)
    print(format_report(report))
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())

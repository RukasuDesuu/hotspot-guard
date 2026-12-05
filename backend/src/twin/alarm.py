"""Alarm state machine over the CUSUM scores (WBS 4.3, spec §8).

The detector of 4.2 produces evidence; this module turns it into the three
states the panel and the test suite read. Entry thresholds are the spec's:
`warning` at h, `critical` at 2h, on the larger of the four accumulators.

Two things are not in the spec and are measured, not chosen —
`docs/validation/alarm-4-3.md` keeps the data:

* **h.** The locked default of 5.0 produces ~247 false alarm episodes per
  30 simulated days on a healthy plant, because the four accumulators at 60 s
  give Page's ARL₀ ~176 samples at k = 0.5. Spec §12 asks for fewer than one
  per simulated month, which is h = 12 (0.27 per 30 days). The default moved
  there; `TWIN_CUSUM_H` still overrides it.
* **The release threshold.** Without it the state machine re-enters `warning`
  on every sample that crosses h back and forth. The accumulator decays by k
  per quiet sample, so the implicit band is `2k` — two quiet samples before the
  alarm clears, the cheapest band that cannot be undone by one sample of noise.
  It is computed from the configured `k`, not from the locked 0.5, so the two
  samples hold whatever `TWIN_CUSUM_K` says. The band also has to stay below h,
  so where `2k` would reach it — a small `TWIN_CUSUM_H`, a large
  `TWIN_CUSUM_K` — the default falls back to `h / 2` and the band is worth
  fewer samples: a default that refuses a configuration the detector accepts
  would turn it into a crash at import. Below that — any `2k` that is itself a
  band, which is to say strictly below `h` — the two samples are kept, because
  they are what the band promises and the cap is only there to keep it a band.
  `AlarmConfig` reports what it got, and `quiet_samples` says how many samples
  the band is actually worth.

The two kinds of threshold compare differently, and the difference is the whole
reason the band is stated in quiet samples:

* **Entry** is inclusive, as spec §8 writes the bands: `h <= warning`, `2h <=
  critical`.
* **Release** is exclusive: the state holds while the score is *above*
  `threshold - release`. After exactly `release / k` quiet samples the score has
  decayed to that value and the alarm clears, so a band of 2k is two quiet
  samples and not three. An inclusive release would hold one sample longer than
  the band says.
"""

import math
import os
from dataclasses import dataclass
from enum import StrEnum

# Quiet samples of decay the implicit band is worth (see module docstring). The
# band itself is this times `k`, so the promise holds for any configured `k`.
DEFAULT_QUIET_SAMPLES = 2


class Alarm(StrEnum):
    """Alarm state (spec §8): `none` < h ≤ `warning` < 2h ≤ `critical`."""

    none = "none"
    warning = "warning"
    critical = "critical"


@dataclass(frozen=True, slots=True)
class AlarmConfig:
    """Thresholds of the state machine. `h` is the detector's, so they cannot drift apart."""

    h: float
    release: float = float(DEFAULT_QUIET_SAMPLES) * 0.5

    def __post_init__(self) -> None:
        if not math.isfinite(self.h) or self.h <= 0.0:
            raise ValueError("TWIN_CUSUM_H must be finite and > 0")
        if not math.isfinite(self.release) or self.release < 0.0:
            raise ValueError("TWIN_ALARM_RELEASE must be finite and >= 0")
        # A release of h or more puts the exit threshold at or below zero, where
        # no score can ever fall: the alarm would latch for the rest of the
        # session and stop reporting anything about the plant.
        if self.release >= self.h:
            raise ValueError("TWIN_ALARM_RELEASE must be < TWIN_CUSUM_H")

    @property
    def warning_on(self) -> float:
        return self.h

    @property
    def critical_on(self) -> float:
        return 2.0 * self.h

    @property
    def warning_off(self) -> float:
        return self.h - self.release

    @property
    def critical_off(self) -> float:
        return 2.0 * self.h - self.release

    def quiet_samples(self, k: float) -> float:
        """Quiet samples of decay the band is worth at this `k`. Infinite at k = 0."""
        return math.inf if k == 0.0 else self.release / k


def default_release(h: float, k: float) -> float:
    """The implicit band: `DEFAULT_QUIET_SAMPLES` of decay, or `h / 2` if that reaches `h`.

    The quiet samples are the promise, so `2k` is kept whenever it is a band at
    all — anything strictly below `h`. Capping it at `h / 2` unconditionally
    would silently buy fewer samples than the promise in the whole range
    `h / 2 <= 2k < h`, where nothing is wrong with the band.

    `k = 0` means no deadband in the detector, so the accumulators never decay
    and no number of quiet samples releases anything; `h / 2` is all that is
    left to go on.
    """
    if k <= 0.0:
        return h / 2.0
    band = DEFAULT_QUIET_SAMPLES * k
    return band if band < h else h / 2.0


def alarm_config_from_env(h: float, k: float) -> AlarmConfig:
    """Read the release threshold from the environment; `h` and `k` come from the detector."""
    name = "TWIN_ALARM_RELEASE"
    raw = os.getenv(name)
    if raw is None:
        # Only the implicit band bends to h. A band given explicitly is still
        # validated against it, so a wrong value is reported, not silently
        # shrunk to something the operator did not ask for.
        return AlarmConfig(h=h, release=default_release(h, k))
    try:
        release = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number") from exc
    return AlarmConfig(h=h, release=release)


def next_alarm(previous: Alarm, score: float | None, config: AlarmConfig) -> Alarm:
    """The state after one step, given the larger accumulator.

    `score` is None for a step the detector did not score — trial, settling
    grace, missing band, or an accumulator out of range. Those carry no
    evidence, so the alarm clears rather than freezing at its last value: a
    `warning` held through 12 h of settling grace would be read as a live
    fault by whoever is looking at the panel.

    Entry is inclusive and release exclusive (see the module docstring), so
    `release / k` quiet samples clear the alarm — no more and no less.
    """
    if score is None:
        return Alarm.none
    if score >= config.critical_on:
        return Alarm.critical
    if previous is Alarm.critical and score > config.critical_off:
        return Alarm.critical
    if score >= config.warning_on:
        return Alarm.warning
    if previous is not Alarm.none and score > config.warning_off:
        return Alarm.warning
    return Alarm.none

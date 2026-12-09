"""The firmware's plant, reachable from Python.

Lives in `src` rather than in `tests` because the system suite needs it too:
`twin.suite_run`'s host driver feeds the twin exactly this trajectory (tarefa
5.2). Nothing the API serves imports it, and importing it does read the
firmware sources — it is a harness over the C++ in `firmware/`, not part of the
twin, and it needs that checkout next to the backend.

The plant lives in the firmware (`firmware/src/plant.cpp`, `load_profile.cpp`,
driven by `main.cpp`) and the twin lives in `twin.model`. Tarefa 2.6 — the one
that closes Gate 2 → 3 — has to put the two side by side and show that with the
same parameters on both sides the residual is nothing but sensor noise. That
only means something if the plant side really is the C++ the ESP32 runs, so
nothing here reimplements it:

* the **trajectory** comes from `firmware/tools/plant_trajectory.cpp`, a host
  program that links `plant.cpp`, `load_profile.cpp`, and `trial_signal.cpp`
  and walks the loop of `main.cpp`. It is compiled here, on demand, with the same stub for
  `<Arduino.h>` that `pio test -e native` uses. An earlier version of this file
  integrated the twin's own vector field in Python instead: the gate passed,
  but it compared two integrators of the *backend's* model, so a plant
  parameter drifting away from the twin's — `tau_o_s` from 9000 to 4500, say —
  left every test green (caught in review of #70).
* the **load profile** is the committed `kProfile` table, read through the C++,
  so `k_load` on the wire is the float32 the firmware would actually send.
* the **ambient** and the **nominal parameters** are parsed out of the firmware
  sources rather than restated, so that a change there shows up as a failure
  here instead of silently making the two sides disagree.
* the **sensors** are `np.random.default_rng(seed).normal`, not a port of the
  firmware's PCG32 + Box–Muller. The DoD of 2.6 asks for seeds explicit through
  `default_rng`, and what has to agree between host and ESP32 is the
  distribution, not the bit pattern (`firmware/test/test_sensors` covers the
  PRNG itself).
"""

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from tempfile import mkdtemp
from typing import Final

import numpy as np
import numpy.typing as npt

FloatArray = npt.NDArray[np.float64]

_FIRMWARE: Final = Path(__file__).resolve().parents[3] / "firmware"
_PLANT_H: Final = _FIRMWARE / "src" / "plant.h"
_MAIN_CPP: Final = _FIRMWARE / "src" / "main.cpp"
_HARNESS: Final = _FIRMWARE / "tools" / "plant_trajectory.cpp"

# sensors::kDefaultSigmaK (spec §5).
SENSOR_SIGMA_K: Final = 0.3


def _firmware_constant(path: Path, name: str) -> float:
    """The value of a `constexpr double`-ish constant in a firmware header."""
    match = re.search(rf"\b{name}\s*=\s*(-?[\d.eE+-]+)", path.read_text(encoding="utf-8"))
    if match is None:  # pragma: no cover - a renamed constant is a broken checkout
        raise AssertionError(f"{name} not found in {path}")
    return float(match.group(1))


# firmware/src/main.cpp: ambient is fixed until there is a profile for it.
AMBIENT_K: Final = _firmware_constant(_MAIN_CPP, "kAmbientK")
# firmware/src/plant.h: RK4 step and ticks per sample (60x time compression).
PLANT_DT_S: Final = _firmware_constant(_PLANT_H, "kPlantDtS")
SAMPLE_PERIOD_S: Final = PLANT_DT_S * _firmware_constant(_PLANT_H, "kPlantTimeCompression")


def firmware_plant_params() -> dict[str, float]:
    """`kPlantNominal` as a dict keyed by the field names in `plant.h`.

    The initializer is positional with the field name in a trailing comment,
    which is what this reads; a field added without its comment raises instead
    of silently shifting the mapping.
    """
    text = _PLANT_H.read_text(encoding="utf-8")
    match = re.search(r"kPlantNominal\s*=\s*\{(.*?)\};", text, re.DOTALL)
    if match is None:  # pragma: no cover - as above
        raise AssertionError(f"kPlantNominal not found in {_PLANT_H}")
    fields = re.findall(r"(-?[\d.eE+-]+)\s*,\s*//\s*(\w+)", match.group(1))
    values = {name: float(value) for value, name in fields}
    if len(values) != len(re.findall(r"-?[\d.eE+-]+\s*,", match.group(1))):
        raise AssertionError(f"every value in kPlantNominal needs its field name: {fields}")
    return values


@lru_cache(maxsize=1)
def _plant_binary() -> Path:
    """Compile the host harness once per test session."""
    compiler = os.environ.get("CXX") or shutil.which("c++") or shutil.which("g++")
    if compiler is None:
        # Deliberately not a skip: a Gate 2 → 3 run that cannot reach the C++
        # plant has not measured the gate, and a green skip would say it did.
        raise AssertionError(
            "no C++ compiler found (set CXX) — the Gate 2 -> 3 test needs the firmware plant"
        )
    out = Path(mkdtemp(prefix="plant-host-")) / "plant_trajectory"
    subprocess.run(  # noqa: S603 - fixed argv, no shell
        [
            compiler,
            "-std=gnu++17",
            "-O2",
            "-I",
            str(_FIRMWARE / "src"),
            "-I",
            str(_FIRMWARE / "test" / "native_stubs"),
            str(_HARNESS),
            str(_FIRMWARE / "src" / "plant.cpp"),
            str(_FIRMWARE / "src" / "load_profile.cpp"),
            str(_FIRMWARE / "src" / "trial_signal.cpp"),
            str(_FIRMWARE / "src" / "sensors.cpp"),
            "-o",
            str(out),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return out


@dataclass(frozen=True)
class PlantRun:
    """What the plant would post: one row per sample, temperatures in kelvin.

    `theta_oil_k` / `theta_hs_k` are the *true* states, before the sensors. The
    measurement is `measure()`, so one trajectory can be read by as many noise
    realizations as a test needs — which is what 100 seeds over a simulated day
    asks for.
    """

    t_s: FloatArray
    k_load: FloatArray
    theta_oil_k: FloatArray
    theta_hs_k: FloatArray
    theta_amb_k: float

    def measure(
        self,
        seed: int,
        sigma_k: float = SENSOR_SIGMA_K,
        bias_k: float = 0.0,
        bias_oil_k: float = 0.0,
        bias_hs_k: float = 0.0,
        bias_since_s: float = 0.0,
    ) -> tuple[FloatArray, FloatArray]:
        """Sensor readings for one seed: truth + N(0, σ²) + bias, per channel.

        One independent stream per channel, as `sensors::SensorArray` keeps one
        PRNG stream per channel, so the oil and hot-spot residuals are
        independent — which is what lets a test treat them as two samples.

        `bias_k` is the same offset on both channels; `bias_oil_k` and
        `bias_hs_k` add to one channel only, which is the fault F-004 injects
        (a drifting sensor, not a hotter transformer). `bias_since_s` is when
        the per-channel bias starts, so that a sensor can drift in the middle
        of a session that was healthy until then — a bias present from `t = 0`
        is a different measurement, because the window the diagnosis reads has
        no healthy samples in it.
        """
        rng = np.random.default_rng(seed)
        started = (self.t_s >= bias_since_s).astype(np.float64)
        oil = self.theta_oil_k + rng.normal(0.0, sigma_k, self.t_s.size) + bias_k
        hs = self.theta_hs_k + rng.normal(0.0, sigma_k, self.t_s.size) + bias_k
        return oil + bias_oil_k * started, hs + bias_hs_k * started


@dataclass(frozen=True)
class Fault:
    """One injectable fault of spec §9, as the host harness takes it.

    The multipliers act on `kPlantNominal` from `since_s` on, the drift adds to
    Δθ_or at a rate per simulated day, and `k_scale` multiplies the load the
    plant draws *and* reports. F-001 is `Fault(t, mul_tau_o=1.4)`, F-002
    `Fault(t, mul_dtheta_or=1.15)`, F-003
    `Fault(0, drift_dtheta_or_k_per_day=0.02)` and F-005 `Fault(t, k_scale=1.3)`;
    F-004 is not here, because a sensor bias never reaches the plant's ODE —
    it is an argument of `PlantRun.measure`.
    """

    since_s: float
    mul_tau_o: float = 1.0
    mul_dtheta_or: float = 1.0
    mul_dtheta_hr: float = 1.0
    drift_dtheta_or_k_per_day: float = 0.0
    k_scale: float = 1.0


def fault_plant_run(duration_s: float, fault: Fault, theta_amb_k: float = AMBIENT_K) -> PlantRun:
    """Run the firmware's plant with a fault injected at `fault.since_s`."""
    return _run_plant(
        theta_amb_k,
        "--fault",
        repr(duration_s),
        repr(fault.since_s),
        repr(fault.mul_tau_o),
        repr(fault.mul_dtheta_or),
        repr(fault.mul_dtheta_hr),
        repr(fault.drift_dtheta_or_k_per_day),
        repr(fault.k_scale),
    )


def plant_run(duration_s: float, theta_amb_k: float = AMBIENT_K) -> PlantRun:
    """Run the firmware's plant for `duration_s` of simulated time.

    Row 0 is the initial condition at t = 0 (equilibrium for K(0), what
    `plant_reset` leaves behind and what `main.cpp` submits before its first
    integration step), then one row per 60 s sample.
    """
    return _run_plant(theta_amb_k, repr(duration_s))


def identification_plant_run(tau_o_s: float) -> PlantRun:
    """Run the full firmware trial with an off-nominal oil time constant."""
    return _run_plant(AMBIENT_K, "--trial", repr(tau_o_s))


def _run_plant(theta_amb_k: float, *args: str) -> PlantRun:
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [str(_plant_binary()), repr(theta_amb_k), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    rows = np.array(
        [[float(field) for field in line.split(",")] for line in result.stdout.splitlines()],
        dtype=np.float64,
    )
    return PlantRun(
        t_s=rows[:, 0],
        k_load=rows[:, 1],
        theta_oil_k=rows[:, 2],
        theta_hs_k=rows[:, 3],
        theta_amb_k=theta_amb_k,
    )

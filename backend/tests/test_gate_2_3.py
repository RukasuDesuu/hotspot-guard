"""Gate 2 → 3: with the same parameters on both sides, the residual is noise.

Tarefa 2.6. The gate (plano §3, Fase 2) asks for a residual whose mean is
|μ| < 0.1 K and whose spread is compatible with the injected noise by a
Kolmogorov–Smirnov test at p > 0.05, over 100 runs with different seeds.

The plant comes from `twin.host_plant`, which compiles and runs the firmware's own
`plant.cpp` and `load_profile.cpp` on the host: the trajectory the gate judges
is the C++ the ESP32 runs, not a Python transcription of it. The twin is the one
`POST /twin/step` runs, called through `twin.api._advance` so that 100 runs over
a simulated day fit in CI without 144 000 HTTP round trips.
`test_the_endpoint_gives_the_same_residual` is what keeps that shortcut honest.

On the statistics of "100 runs com p > 0.05": a KS test at α = 0.05 rejects a
*correct* null 5 % of the time by construction, so demanding p > 0.05 from
every one of 200 runs (100 seeds × 2 channels) would be a test designed to
fail — about 10 of them are expected to reject even when the residual is
exactly the noise that was injected. Read the way it must be read, the
criterion is about the rate: the number of rejections has to be what the test
level predicts (`test_rejections_are_consistent_with_the_test_level`), and the
p-values themselves have to be uniform on (0, 1), which is a strictly stronger
statement than any single p-value clearing a threshold
(`test_p_values_are_uniform`). Both are deterministic here, because the seeds
are fixed.
"""

from dataclasses import fields
from typing import Any, Final

import numpy as np
import pytest
from fastapi.testclient import TestClient
from scipy import stats

import twin.api
from twin.host_plant import (
    SENSOR_SIGMA_K,
    FloatArray,
    PlantRun,
    firmware_plant_params,
    plant_run,
)
from twin.model import NOMINAL, TwinParams
from twin.storage import Sample

client = TestClient(twin.api.app)
ZERO_C: Final = 273.15

# One simulated day: the whole ONS profile, valley and 19 h peak included.
RUN_DURATION_S: Final = 86400.0
SEEDS: Final = tuple(range(100))

# Gate 2 → 3.
MEAN_LIMIT_K: Final = 0.1
KS_ALPHA: Final = 0.05

# How many of the 200 KS tests may reject at α = 0.05 before the rate itself is
# evidence against the null. X ~ Binomial(200, 0.05) has mean 10 and
# sd 3.1; P(X > 22) = 1.9e-4, so a run that trips this is a real defect and
# not the unlucky tail. Measured with the seeds below: 11.
MAX_KS_REJECTIONS: Final = 22


@pytest.fixture(scope="module")
def run() -> PlantRun:
    return plant_run(RUN_DURATION_S)


def _twin_predictions(run: PlantRun, oil_meas: FloatArray, hs_meas: FloatArray) -> FloatArray:
    """The twin's [θ_oil, θ_hs] prediction for each sample, shape (2, n).

    `twin.api._advance` is the private half of `POST /twin/step`: the session
    loop around it is HTTP, the sample log and the SQLite store, none of which
    changes a prediction.
    """
    out = np.empty((2, run.t_s.size), dtype=np.float64)
    prev: tuple[Sample, Any] | None = None
    for i in range(run.t_s.size):
        sample = Sample(
            t=float(run.t_s[i]),
            I_load=float(run.k_load[i]),
            theta_amb=run.theta_amb_k,
            theta_oil_meas=float(oil_meas[i]),
            theta_hs_meas=float(hs_meas[i]),
        )
        state = twin.api._advance(prev, sample)
        out[0, i] = state.theta_oil
        out[1, i] = state.theta_oil + state.delta_theta_hs
        prev = (sample, state)
    return out


def _residuals(run: PlantRun, seed: int, **noise: float) -> FloatArray:
    """Residual (measured − predicted) per channel for one seed, shape (2, n)."""
    oil_meas, hs_meas = run.measure(seed, **noise)
    pred = _twin_predictions(run, oil_meas, hs_meas)
    return np.vstack([oil_meas - pred[0], hs_meas - pred[1]])


@pytest.fixture(scope="module")
def residual_runs(run: PlantRun) -> FloatArray:
    """Residuals for every seed and channel, shape (len(SEEDS), 2, n).

    The twin never reads a measurement (`test_twin_prediction_ignores_the_
    measurement` asserts it), so its trajectory is the same for every seed and
    is integrated once: each seed is then that trajectory against its own
    sensor realization. 100 LSODA passes over a day would otherwise be minutes
    of CI for an identical answer.
    """
    zero_noise = np.zeros(run.t_s.size, dtype=np.float64)
    pred = _twin_predictions(run, zero_noise, zero_noise)
    bias = np.vstack([run.theta_oil_k - pred[0], run.theta_hs_k - pred[1]])
    return np.array([bias + np.vstack(run.measure(seed)) - _truth(run) for seed in SEEDS])


def _truth(run: PlantRun) -> FloatArray:
    return np.vstack([run.theta_oil_k, run.theta_hs_k])


def _ks_p_values(residual_runs: FloatArray) -> FloatArray:
    # The null is fully specified — N(0, σ²) with the σ the sensors injected —
    # so no parameter is estimated from the sample and the KS p-value needs no
    # Lilliefors correction.
    return np.array(
        [
            stats.kstest(residual / SENSOR_SIGMA_K, "norm").pvalue
            for one_run in residual_runs
            for residual in one_run
        ]
    )


# --- the two sides have to be the same transformer ----------------------------


def test_firmware_and_twin_share_the_nominal_parameters() -> None:
    """The gate's premise, checked where it is written down.

    "Mesmos parâmetros dos dois lados" is a claim about two files that nothing
    links: `kPlantNominal` in `firmware/src/plant.h` and `TwinParams` here. The
    trajectory tests below would also fail on a divergence — that is the point
    of running the real C++ — but they would fail as a residual of several
    kelvin, with nothing pointing at which parameter moved.
    """
    plant = firmware_plant_params()
    assert set(plant) == {f.name for f in fields(TwinParams)}
    for name, value in plant.items():
        assert value == pytest.approx(getattr(NOMINAL, name)), (
            f"{name}: plant has {value}, twin has {getattr(NOMINAL, name)}"
        )


# --- the premise: same model, same input, no feedback -------------------------


def test_twin_prediction_ignores_the_measurement(run: PlantRun) -> None:
    # Spec §2: the twin only observes, it is not in the control loop. Two
    # different sensor realizations must give bit-identical predictions —
    # otherwise the residual would be noise minus a function of itself, and
    # neither the gate's statistics nor the CUSUM of Fase 4 would mean what
    # they claim.
    first = _twin_predictions(run, *run.measure(0))
    second = _twin_predictions(run, *run.measure(1))
    assert np.array_equal(first, second)


def test_noiseless_residual_is_far_below_the_gate_budget(run: PlantRun) -> None:
    # With the sensors silenced, every K of the plant's day is also the K the
    # twin integrates, so what is left is the difference between RK4 at 1 s and
    # LSODA over the 60 s interval with K at the midpoint. It has to be small
    # compared to the 0.1 K the gate allows for the *mean*, or the gate would
    # be measuring discretization instead of noise.
    zero = np.zeros(run.t_s.size, dtype=np.float64)
    pred = _twin_predictions(run, zero, zero)
    worst = float(np.abs(_truth(run) - pred).max())
    assert worst < 0.01


def test_the_endpoint_gives_the_same_residual(run: PlantRun) -> None:
    # The shortcut of calling `_advance` directly is only legitimate while the
    # endpoint agrees. One hour of the run through the real HTTP path.
    oil_meas, hs_meas = run.measure(0)
    hour = slice(0, 61)
    pred = _twin_predictions(run, oil_meas, hs_meas)
    for i in range(*hour.indices(run.t_s.size)):
        body = client.post(
            "/twin/step",
            json={
                "t": float(run.t_s[i]),
                "I_load": float(run.k_load[i]),
                "theta_amb": run.theta_amb_k - ZERO_C,
                "theta_oil_meas": float(oil_meas[i]) - ZERO_C,
                "theta_hs_meas": float(hs_meas[i]) - ZERO_C,
            },
        )
        assert body.status_code == 200, body.text
        reply = body.json()
        assert reply["residual_oil"] == pytest.approx(oil_meas[i] - pred[0, i], abs=1e-9)
        assert reply["residual_hs"] == pytest.approx(hs_meas[i] - pred[1, i], abs=1e-9)


# --- the gate ----------------------------------------------------------------


@pytest.mark.parametrize("seed", SEEDS)
def test_run_residual_mean_is_within_the_gate_budget(residual_runs: FloatArray, seed: int) -> None:
    """One case per seed, as the DoD of 2.6 asks: 100 runs have to pass.

    Only |μ| is judged run by run. The KS criterion cannot be: at α = 0.05 it
    is *meant* to reject one run in twenty, so it is judged over the sweep, in
    `test_rejections_are_consistent_with_the_test_level` and
    `test_p_values_are_uniform`.
    """
    means = np.abs(residual_runs[SEEDS.index(seed)].mean(axis=1))
    assert means.max() < MEAN_LIMIT_K, f"|mu| = {means.max():.4f} K on seed {seed}"


def test_rejections_are_consistent_with_the_test_level(residual_runs: FloatArray) -> None:
    p_values = _ks_p_values(residual_runs)
    rejections = int((p_values <= KS_ALPHA).sum())
    assert rejections <= MAX_KS_REJECTIONS, (
        f"{rejections} of {p_values.size} KS tests reject at {KS_ALPHA}; "
        f"about {KS_ALPHA * p_values.size:.0f} are expected"
    )


def test_p_values_are_uniform(residual_runs: FloatArray) -> None:
    # If the residual were anything but the injected noise — a bias, a start-up
    # transient, a σ off by a few percent — the p-values would pile up near 0
    # instead of spreading evenly, and this is what catches it. It is the same
    # KS statistic the gate names, applied one level up.
    p_values = _ks_p_values(residual_runs)
    assert stats.kstest(p_values, "uniform").pvalue > KS_ALPHA


def test_spread_matches_the_injected_noise(residual_runs: FloatArray) -> None:
    # Pooled over every seed and channel: ~290 000 samples, so the estimate is
    # tight enough that a 1 % error in σ would show.
    assert float(residual_runs.std(ddof=1)) == pytest.approx(SENSOR_SIGMA_K, rel=0.01)


# --- the gate has to be able to fail -----------------------------------------


def test_a_biased_sensor_fails_the_gate(run: PlantRun) -> None:
    # F-004 injects +2 K on the hot-spot; one σ of bias is already far more
    # than the gate tolerates, and a criterion that passed it would be worth
    # nothing in Fase 5.
    residual = _residuals(run, seed=0, bias_k=SENSOR_SIGMA_K)
    assert np.abs(residual.mean(axis=1)).min() > MEAN_LIMIT_K
    for channel in residual:
        assert stats.kstest(channel / SENSOR_SIGMA_K, "norm").pvalue < KS_ALPHA


def test_the_wrong_sigma_fails_the_distribution_test(run: PlantRun) -> None:
    # The mean survives a σ that is wrong — noise of any width averages to zero
    # — which is exactly why the gate asks for the KS test on top of |μ|.
    residual = _residuals(run, seed=0, sigma_k=1.5 * SENSOR_SIGMA_K)
    assert np.abs(residual.mean(axis=1)).max() < MEAN_LIMIT_K
    for channel in residual:
        assert stats.kstest(channel / SENSOR_SIGMA_K, "norm").pvalue < KS_ALPHA


# --- the start-up transient the firmware had to stop producing ---------------


def test_dropping_the_initial_condition_sample_fails_the_gate(run: PlantRun) -> None:
    """Why `main.cpp` submits the sample at t = 0 before integrating.

    Without it the session's first sample is t = 60 s carrying K(60), and the
    twin — which initializes at the equilibrium for the K it is first given —
    assumes the plant was in equilibrium at K(60) when it was in equilibrium at
    K(0). On the daily profile that is ~1e-3 p.u. of load, but ∂θ_h/∂K ≈ 73
    K/p.u., so the hot-spot residual starts at about +0.1 K and decays with
    τ_o. The mean over a day survives it; the KS test does not, which is the
    whole point of asking for both.
    """
    late = PlantRun(
        t_s=run.t_s[1:],
        k_load=run.k_load[1:],
        theta_oil_k=run.theta_oil_k[1:],
        theta_hs_k=run.theta_hs_k[1:],
        theta_amb_k=run.theta_amb_k,
    )
    zero = np.zeros(late.t_s.size, dtype=np.float64)
    transient = _truth(late) - _twin_predictions(late, zero, zero)
    assert transient[1, 0] == pytest.approx(0.1, abs=0.02)

    p_values = _ks_p_values(
        np.array([transient + np.vstack(late.measure(seed)) - _truth(late) for seed in SEEDS[:20]])
    )
    assert stats.kstest(p_values, "uniform").pvalue < KS_ALPHA

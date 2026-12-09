"""Gate 3 → 4, simultaneous confidence contract defined separately in PR #85.

Recovery means all four simultaneous 95% intervals contain the truth in at
least 19/20 runs. Seeds and physical protocol stay fixed; the original joint
coverage of the marginal intervals is reported separately, never discarded.
"""

import json
import platform
import subprocess
from dataclasses import asdict, replace
from pathlib import Path
from time import perf_counter
from typing import Any

import numpy as np
import pytest
import scipy

from twin.host_plant import AMBIENT_K, _plant_binary
from twin.identification_trial import window_from_samples
from twin.identify import THERMAL_PARAMETER_NAMES, fit, qualify
from twin.model import NOMINAL, FloatArray, TwinParams
from twin.storage import Sample

TRUTH = TwinParams(tau_o_s=9720.0, tau_w_s=394.8, dtheta_or_k=57.2, dtheta_hr_k=21.85)
SEEDS = tuple(range(20))


def measured_trial(seed: int, params: TwinParams = TRUTH) -> FloatArray:
    result = subprocess.run(
        [
            str(_plant_binary()),
            str(AMBIENT_K),
            "--trial",
            *(str(getattr(params, name)) for name in THERMAL_PARAMETER_NAMES),
            str(seed),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return np.array([[float(v) for v in row.split(",")] for row in result.stdout.splitlines()])


def test_firmware_trial_exports_all_four_off_nominal_parameters_and_sensor_seed() -> None:
    result = subprocess.run(
        [str(_plant_binary()), str(AMBIENT_K), "--trial", "9720", "394.8", "57.2", "21.85", "0"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert len(result.stdout.splitlines()) == 2461


def test_oracle_uses_the_complete_embedded_trial_and_real_sensor_streams() -> None:
    rows = measured_trial(0)
    assert rows.shape == (2461, 8)
    np.testing.assert_array_equal(rows[:, 0], np.arange(0.0, 147601.0, 60.0))
    np.testing.assert_array_equal(rows[:1050, 1], np.float32(0.3))
    np.testing.assert_array_equal(rows[1050:2100, 1], 1.0)
    assert set(rows[2100:-1, 1]) == {float(np.float32(0.85)), float(np.float32(1.15))}
    bits = rows[2100:-1, 1].reshape(72, 5)
    np.testing.assert_array_equal(bits, np.repeat(bits[:, :1], 5, axis=1))
    np.testing.assert_array_equal(rows[1:, 6], rows[:-1, 1])
    np.testing.assert_array_equal(rows[:, 7], AMBIENT_K)
    np.testing.assert_array_equal(rows, measured_trial(0))
    other_seed = measured_trial(1)
    np.testing.assert_array_equal(rows[:, :4], other_seed[:, :4])
    assert not np.array_equal(rows[:, 4:6], other_seed[:, 4:6])
    noise = rows[:, 4:6] - rows[:, 2:4]
    assert np.all(noise[0] != 0.0)
    assert np.all(np.abs(noise.mean(axis=0)) < 0.03)
    np.testing.assert_allclose(noise.std(axis=0), 0.3, atol=0.02)


@pytest.mark.parametrize("name", THERMAL_PARAMETER_NAMES)
def test_oracle_really_applies_each_thermal_parameter(name: str) -> None:
    off_nominal = measured_trial(0)
    at_plate = measured_trial(0, replace(TRUTH, **{name: getattr(NOMINAL, name)}))
    assert np.max(np.abs(off_nominal[:, 2:4] - at_plate[:, 2:4])) > 0.1


@pytest.mark.parametrize(
    ("index", "value"),
    [(i, value) for i in range(4) for value in ("0", "nan", "bad")]
    + [(4, value) for value in ("-1", "", "bad", "18446744073709551616")],
)
def test_oracle_refuses_invalid_parameters_instead_of_emitting_a_false_trial(
    index: int,
    value: str,
) -> None:
    args = ["9720", "394.8", "57.2", "21.85", "0"]
    args[index] = value
    result = subprocess.run(
        [str(_plant_binary()), str(AMBIENT_K), "--trial", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert result.stdout == ""


@pytest.fixture(scope="module")
def evidence(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    root = Path(__file__).resolve().parents[2]
    report: dict[str, Any] = {
        "commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=root, text=True
        ).strip(),
        "tracked_changes": bool(
            subprocess.check_output(
                ["git", "status", "--porcelain", "--untracked-files=no"],
                cwd=root,
                text=True,
            ).strip()
        ),
        "numpy": np.__version__,
        "scipy": scipy.__version__,
        "python": platform.python_version(),
        "protocol": {
            "truth": asdict(TRUTH),
            "sensor_seeds": SEEDS,
            "signal_seed": 0xACE1,
            "sensor_rng": "firmware PCG32/Box-Muller",
            "sigma_k": 0.3,
            "bias_k": 0.0,
            "dt_s": 1.0,
            "sample_period_s": 60.0,
            "window_s": [0.0, 147600.0],
            "n_samples": 2461,
            "minimum_joint_recoveries": 19,
            "condition_jtj_exclusive_limit": 1e8,
            "confidence_method": "bonferroni",
            "confidence_family_size": 4,
            "confidence_joint_level": 0.95,
            "statistical_contract_pr": 85,
        },
        "runs": [],
    }
    path = tmp_path_factory.getbasetemp() / "gate-3-4.json"
    truth = np.array([getattr(TRUTH, n) for n in THERMAL_PARAMETER_NAMES])
    for seed in SEEDS:
        run: dict[str, Any] = {"seed": seed, "recovered": False, "failure": None}
        started = perf_counter()
        try:
            rows = measured_trial(seed)
            samples = [
                Sample(
                    t=r[0],
                    I_load=r[1],
                    theta_amb=r[7],
                    theta_oil_meas=r[4],
                    theta_hs_meas=r[5],
                    I_load_before=r[6],
                )
                for r in rows
            ]
            window = window_from_samples(samples, 0.0, 147600.0)
            fit_started = perf_counter()
            fitted = fit(window)
            run["fit_elapsed_s"] = perf_counter() - fit_started
            estimate = np.array([getattr(fitted.params, n) for n in THERMAL_PARAMETER_NAMES])
            lower, upper = estimate - fitted.ci95_half_width, estimate + fitted.ci95_half_width
            joint_half = fitted.simultaneous_ci95_half_width
            joint_lower, joint_upper = estimate - joint_half, estimate + joint_half
            if (
                not np.isfinite([estimate, lower, upper, joint_lower, joint_upper]).all()
                or not np.all(lower < upper)
                or not np.all(joint_lower < joint_upper)
            ):
                raise ValueError("fit must return finite estimates and ordered CI")
            covered = (lower <= truth) & (truth <= upper)
            joint_covered = (joint_lower <= truth) & (truth <= joint_upper)
            qualification = qualify(fitted.params)
            run.update(
                estimate=asdict(fitted.params),
                ci95=np.column_stack([lower, upper]).tolist(),
                ci95_simultaneous=np.column_stack([joint_lower, joint_upper]).tolist(),
                covered=covered.tolist(),
                simultaneous_covered=joint_covered.tolist(),
                marginal_joint_recovered=bool(covered.all()),
                recovered=bool(joint_covered.all()),
                rms_k=fitted.rms_k,
                condition_jtj=fitted.condition_number,
                condition_jtj_recomputed=float(np.linalg.cond(fitted.jacobian.T @ fitted.jacobian)),
                qualification=asdict(qualification),
                nfev=fitted.nfev,
                initial_state_k=fitted.initial_state_k.tolist(),
            )
            if not joint_covered.all():
                run["failure"] = "truth outside simultaneous CI: " + ", ".join(
                    n
                    for n, hit in zip(THERMAL_PARAMETER_NAMES, joint_covered, strict=True)
                    if not hit
                )
            if qualification.status != "qualified":
                run["failure"] = f"{run['failure'] or ''}; qualification rejected"
        except (RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            run["failure"] = f"{type(exc).__name__}: {exc}"
        run["elapsed_s"] = perf_counter() - started
        report["runs"].append(run)
        # Persist each seed before assertions so a failed gate retains its evidence.
        path.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        print(f"Gate 3->4 seed={seed}: {json.dumps(run, allow_nan=False)}", flush=True)
    report["joint_recoveries"] = sum(r["recovered"] for r in report["runs"])
    report["marginal_joint_recoveries"] = sum(
        r.get("marginal_joint_recovered", False) for r in report["runs"]
    )
    report["marginal_recoveries"] = dict(
        zip(
            THERMAL_PARAMETER_NAMES,
            np.sum([r.get("covered", [False] * 4) for r in report["runs"]], axis=0).tolist(),
            strict=True,
        )
    )
    path.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"Gate 3->4 evidence: {path}", flush=True)
    return report


@pytest.mark.slow
@pytest.mark.parametrize("seed", SEEDS)
def test_each_seed_converges_with_finite_ci_and_qualifies(
    evidence: dict[str, Any],
    seed: int,
) -> None:
    run = evidence["runs"][seed]
    assert "estimate" in run, run
    for key in ("ci95", "ci95_simultaneous"):
        ci = np.array(run[key])
        assert np.isfinite(ci).all() and np.all(ci[:, 0] < ci[:, 1]), run
    assert run["condition_jtj"] < 1e8, run
    assert run["condition_jtj"] == pytest.approx(run["condition_jtj_recomputed"]), run
    assert run["qualification"]["status"] == "qualified", run


@pytest.mark.slow
def test_joint_recovery_reaches_95_percent_of_twenty_fixed_seeds(evidence: dict[str, Any]) -> None:
    assert [r["seed"] for r in evidence["runs"]] == list(SEEDS)
    assert evidence["joint_recoveries"] >= 19, evidence

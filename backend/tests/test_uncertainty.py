import numpy as np
import pytest

from twin import model
from twin.uncertainty import Ensemble, checked_covariance, observation_sigmas_from_env


def test_ensemble_is_seeded_and_keeps_correlated_parameter_draws() -> None:
    covariance = np.diag([10_000.0, 100.0, 1.0, 1.0])
    covariance[2, 3] = covariance[3, 2] = 0.85
    first = Ensemble.start(model.NOMINAL, covariance, 17, 1.0, 298.15, None)
    second = Ensemble.start(model.NOMINAL, covariance, 17, 1.0, 298.15, None)
    assert first is not None and second is not None
    assert first.parameters.shape == (4, 500)
    np.testing.assert_array_equal(first.parameters, second.parameters)
    assert np.corrcoef(first.parameters[2:4])[0, 1] == pytest.approx(0.85, abs=0.05)


@pytest.mark.parametrize("duration", [60.0, 1e5])
def test_stacked_lsoda_matches_scalar_members(duration: float) -> None:
    initial = (335.0, 18.0)
    ensemble = Ensemble.start(
        model.NOMINAL, np.diag([400.0**2, 20.0**2, 1.0, 1.0]), 12, 1.0, 298.15, initial
    )
    assert ensemble is not None
    next_state = ensemble.advance(model.NOMINAL, [(0.4, 300.0, duration)])
    for i in (0, 10, 499):
        params = model.TwinParams(*ensemble.parameters[:, i])
        expected = model.step(np.array(initial), params, 0.4, 300.0, duration)
        np.testing.assert_allclose(next_state.temperatures[:, i], expected, rtol=0, atol=1e-5)
    oil, gradient = next_state.temperatures
    assert next_state.sigmas((0.3, 0.7)) == pytest.approx(
        (np.hypot(np.std(oil, ddof=1), 0.3), np.hypot(np.std(oil + gradient, ddof=1), 0.7))
    )


def test_zero_covariance_and_zero_sensor_noise_keep_a_positive_denominator() -> None:
    ensemble = Ensemble.start(model.NOMINAL, np.zeros((4, 4)), 0, 1.0, 298.15, None)
    assert ensemble is not None
    assert ensemble.sigmas((0.0, 0.0)) == (1e-6, 1e-6)
    np.testing.assert_array_equal(ensemble.temperatures[:, 0], [353.15, 23.0])


@pytest.mark.parametrize(
    "covariance",
    [np.eye(3), np.full((4, 4), np.inf), np.triu(np.ones((4, 4))), np.diag([-1.0, 1, 1, 1])],
)
def test_covariance_validation_rejects_invalid_fits(covariance: model.FloatArray) -> None:
    with pytest.raises(ValueError, match="covariance"):
        checked_covariance(covariance)


def test_sampling_returns_unavailable_when_the_bounded_ensemble_cannot_be_formed() -> None:
    assert Ensemble.start(model.NOMINAL, np.eye(4) * 1e20, 17, 1.0, 298.15, None) is None


def test_roundoff_in_covariance_is_tolerated_but_not_propagated() -> None:
    covariance = np.diag([1.0, 1.0, 1.0, -1e-14])
    assert checked_covariance(covariance)[3, 3] == 0.0


def test_sensor_noise_is_configured_by_channel(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TWIN_SENSOR_SIGMA_OIL_K", "0")
    monkeypatch.setenv("TWIN_SENSOR_SIGMA_HS_K", "0.7")
    assert observation_sigmas_from_env() == (0.0, 0.7)

    monkeypatch.setenv("TWIN_SENSOR_SIGMA_HS_K", "nan")
    with pytest.raises(ValueError, match="finite"):
        observation_sigmas_from_env()


def test_large_identical_temperatures_have_no_parametric_dispersion() -> None:
    ensemble = Ensemble.start(model.NOMINAL, np.eye(4), 0, 1.0, 1e180, None)
    assert ensemble is not None
    assert ensemble.sigmas((0.3, 0.7)) == (0.3, 0.7)


def test_repeated_lsoda_steps_release_their_workspace() -> None:
    import gc
    import tracemalloc

    ensemble = Ensemble.start(model.NOMINAL, np.eye(4), 0, 1.0, 298.15, None)
    assert ensemble is not None
    intervals = [(0.4, 298.15, 60.0)]
    ensemble.advance(model.NOMINAL, intervals)
    gc.collect()
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        for _ in range(40):
            ensemble.advance(model.NOMINAL, intervals)
        gc.collect()
        retained = tracemalloc.get_traced_memory()[0] - before
    finally:
        tracemalloc.stop()
    # SciPy #26373 retains about 128 KiB of workspace per ensemble solve.
    assert retained < 512 * 1024

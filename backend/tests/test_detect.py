import pytest

from twin.detect import CusumConfig, CusumState, cusum_config_from_env


def test_page_sequence_tracks_both_signs_independently() -> None:
    state = CusumState()
    config = CusumConfig()
    for z, pos, neg in zip(
        [0, 1, 1, 0, -2, -2], [0, 0.5, 1, 0.5, 0, 0], [0, 0, 0, 0, 1.5, 3], strict=True
    ):
        state = state.advance(z, -z, config.k)
        assert state == CusumState(pos, neg, neg, pos)
        assert state.positive == state.negative == max(pos, neg)


def test_deadband_and_exact_threshold_keep_unclipped_scores() -> None:
    config = CusumConfig()
    state = CusumState()
    for z in (0.49, -0.49, config.k, -config.k):
        state = state.advance(z, -z, config.k)
        assert state == CusumState()
    state = state.advance(config.h + config.k, 0.0, config.k)
    assert state.positive == config.h == 12.0
    assert state.advance(1.5, 0.0, config.k).positive == 13.0


def test_env_overrides_k_and_h(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TWIN_CUSUM_K", raising=False)
    monkeypatch.delenv("TWIN_CUSUM_H", raising=False)
    assert cusum_config_from_env() == CusumConfig(0.5, 12.0)
    monkeypatch.setenv("TWIN_CUSUM_K", "0")
    monkeypatch.setenv("TWIN_CUSUM_H", "2.5")
    assert cusum_config_from_env() == CusumConfig(0.0, 2.5)


@pytest.mark.parametrize(
    ("name", "bad"),
    [("K", "-1"), ("K", "nan"), ("K", "text"), ("H", "0"), ("H", "-1"), ("H", "inf")],
)
def test_env_rejects_invalid_settings(monkeypatch: pytest.MonkeyPatch, name: str, bad: str) -> None:
    monkeypatch.setenv(f"TWIN_CUSUM_{name}", bad)
    with pytest.raises(ValueError, match=f"TWIN_CUSUM_{name}"):
        cusum_config_from_env()

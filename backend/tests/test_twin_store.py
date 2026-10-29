import sqlite3
import threading
from dataclasses import replace
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from twin.storage import STEP_SCHEMA, OutOfOrderSample, Sample, TwinState, TwinStore

SAMPLE = Sample(t=60.0, I_load=0.8, theta_amb=298.15, theta_oil_meas=341.55, theta_hs_meas=357.35)
STATE = TwinState(t=60.0, theta_oil=341.0, delta_theta_hs=15.7, life_consumed_s=12.5)


def _step(k: int) -> tuple[Sample, TwinState]:
    t = 60.0 * k
    return replace(SAMPLE, t=t), replace(STATE, t=t, life_consumed_s=float(k))


def test_unknown_session_has_no_state(tmp_path: Path) -> None:
    with TwinStore(tmp_path / "twin.db") as store:
        assert store.load("plant-a") is None


def test_reopening_the_file_resumes_exactly(tmp_path: Path) -> None:
    path = tmp_path / "twin.db"
    with TwinStore(path) as store:
        for k in range(1, 4):
            store.commit("plant-a", *_step(k))
    # A new store on the same file is what a backend restart sees.
    with TwinStore(path) as store:
        assert store.load("plant-a") == _step(3)[1]


def test_sessions_are_independent(tmp_path: Path) -> None:
    with TwinStore(tmp_path / "twin.db") as store:
        store.commit("plant-a", *_step(1))
        store.commit("plant-b", *_step(5))
        a, b = store.load("plant-a"), store.load("plant-b")
    assert a is not None and b is not None
    assert (a.t, b.t) == (60.0, 300.0)


@pytest.mark.parametrize("t", [120.0, 60.0])
def test_non_increasing_t_is_refused_and_leaves_state_untouched(tmp_path: Path, t: float) -> None:
    with TwinStore(tmp_path / "twin.db") as store:
        store.commit("plant-a", *_step(2))
        sample, state = _step(1)
        with pytest.raises(OutOfOrderSample):
            store.commit("plant-a", replace(sample, t=t), replace(state, t=t))
        assert store.load("plant-a") == _step(2)[1]
        assert store.step_count("plant-a") == 1


def test_sample_and_state_must_share_t(tmp_path: Path) -> None:
    with TwinStore(tmp_path / "twin.db") as store, pytest.raises(ValueError):
        store.commit("plant-a", SAMPLE, replace(STATE, t=SAMPLE.t + 1.0))


def test_failed_commit_writes_neither_step_nor_state(tmp_path: Path) -> None:
    with TwinStore(tmp_path / "twin.db") as store:
        store.commit("plant-a", *_step(1))
        # SQLite binds NaN as NULL, so a NaN in the sample violates NOT NULL on
        # the step insert, after the state upsert already ran: the rollback must
        # take the new state back out.
        sample, state = _step(2)
        with pytest.raises(sqlite3.IntegrityError):
            store.commit("plant-a", replace(sample, theta_oil_meas=float("nan")), state)
        assert store.load("plant-a") == _step(1)[1]
        assert store.step_count("plant-a") == 1


def test_parquet_dump_has_every_step_of_every_session(tmp_path: Path) -> None:
    out = tmp_path / "dump" / "steps.parquet"
    with TwinStore(tmp_path / "twin.db") as store:
        for k in range(1, 4):
            store.commit("plant-a", *_step(k))
        store.commit("plant-b", *_step(1))
        assert store.dump_parquet(out) == 4
    table = pq.read_table(out)
    assert table.schema.equals(STEP_SCHEMA)
    rows = table.to_pylist()
    assert [(r["session_id"], r["t"]) for r in rows] == [
        ("plant-a", 60.0),
        ("plant-a", 120.0),
        ("plant-a", 180.0),
        ("plant-b", 60.0),
    ]
    assert rows[0]["theta_oil_meas"] == SAMPLE.theta_oil_meas
    assert rows[2]["life_consumed_s"] == 3.0
    assert not out.with_suffix(".parquet.tmp").exists()


def test_parquet_dump_of_empty_store(tmp_path: Path) -> None:
    out = tmp_path / "steps.parquet"
    with TwinStore(tmp_path / "twin.db") as store:
        assert store.dump_parquet(out) == 0
    assert pq.read_table(out).num_rows == 0


def test_concurrent_commits_lose_nothing(tmp_path: Path) -> None:
    store = TwinStore(tmp_path / "twin.db")

    def worker(session: str) -> None:
        for k in range(1, 101):
            store.commit(session, *_step(k))

    threads = [threading.Thread(target=worker, args=(f"plant-{n}",)) for n in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert [store.step_count(f"plant-{n}") for n in range(4)] == [100] * 4
    store.close()

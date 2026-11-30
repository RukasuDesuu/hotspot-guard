import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pyarrow.parquet as pq
import pytest

import twin.storage
from twin.detect import CusumState
from twin.model import NOMINAL
from twin.storage import (
    STEP_SCHEMA,
    CusumStep,
    Sample,
    StaleState,
    StoreBusy,
    TwinState,
    TwinStore,
    twin_store_from_env,
)

SAMPLE = Sample(t=60.0, I_load=0.8, theta_amb=298.15, theta_oil_meas=341.55, theta_hs_meas=357.35)
STATE = TwinState(t=60.0, theta_oil=341.0, delta_theta_hs=15.7, life_consumed_s=12.5)


def _step(k: int) -> tuple[Sample, TwinState]:
    t = 60.0 * k
    return replace(SAMPLE, t=t), replace(STATE, t=t, life_consumed_s=float(k))


def _commit(store: TwinStore, session_id: str, k: int) -> None:
    # What a well-behaved caller does: integrate from the state it just loaded.
    prev = store.load(session_id)
    store.commit(session_id, *_step(k), None if prev is None else prev.t)


def test_unknown_session_has_no_state(tmp_path: Path) -> None:
    with TwinStore(tmp_path / "twin.db") as store:
        assert store.load("plant-a") is None


def test_reopening_the_file_resumes_exactly(tmp_path: Path) -> None:
    path = tmp_path / "twin.db"
    with TwinStore(path) as store:
        for k in range(1, 4):
            _commit(store, "plant-a", k)
    # A new store on the same file is what a backend restart sees.
    with TwinStore(path) as store:
        assert store.load("plant-a") == _step(3)[1]


def test_sessions_are_independent(tmp_path: Path) -> None:
    with TwinStore(tmp_path / "twin.db") as store:
        _commit(store, "plant-a", 1)
        _commit(store, "plant-b", 5)
        a, b = store.load("plant-a"), store.load("plant-b")
    assert a is not None and b is not None
    assert (a.t, b.t) == (60.0, 300.0)


def test_commit_from_a_stale_state_is_refused(tmp_path: Path) -> None:
    # Two stores on one file are two backend processes. Both load t=60; A
    # commits t=120 first, so B's t=90, integrated from t=60, must not land.
    path = tmp_path / "twin.db"
    with TwinStore(path) as a, TwinStore(path) as b:
        _commit(a, "plant-a", 1)
        a.commit("plant-a", *_step(2), 60.0)
        sample, state = _step(1)
        with pytest.raises(StaleState):
            b.commit("plant-a", replace(sample, t=90.0), replace(state, t=90.0), 60.0)
        # A first sample is stale too once the session has one.
        with pytest.raises(StaleState):
            b.commit("plant-a", *_step(3), None)
        assert b.load("plant-a") == _step(2)[1]
        assert b.step_count("plant-a") == 2


def test_racing_commits_on_one_session_lose_and_duplicate_nothing(tmp_path: Path) -> None:
    # The invariant /twin/step relies on: of commits integrated from the same
    # state, exactly one lands and the others get StaleState. The barriers make
    # every round a real race: all threads load the same state, then commit.
    n_threads, n_rounds = 4, 60
    loaded, loaded_all = threading.Barrier(n_threads), threading.Barrier(n_threads)
    refused: list[Exception] = []
    with TwinStore(tmp_path / "twin.db") as store:

        def worker() -> None:
            for _ in range(n_rounds):
                loaded.wait()
                prev = store.load("plant-a")
                loaded_all.wait()
                k = 1 if prev is None else round(prev.t / 60.0) + 1
                try:
                    store.commit("plant-a", *_step(k), None if prev is None else prev.t)
                except Exception as e:  # noqa: BLE001 - asserted to be StaleState below
                    refused.append(e)

        threads = [threading.Thread(target=worker) for _ in range(n_threads)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        assert store.step_count("plant-a") == n_rounds
        assert store.load("plant-a") == _step(n_rounds)[1]
        store.dump_parquet(tmp_path / "steps.parquet")
    # Each step logged once, in order, each from its predecessor's state.
    steps = pq.read_table(tmp_path / "steps.parquet").to_pydict()
    assert steps["t"] == [60.0 * k for k in range(1, n_rounds + 1)]
    assert steps["life_consumed_s"] == [float(k) for k in range(1, n_rounds + 1)]
    assert len(refused) == (n_threads - 1) * n_rounds
    assert all(type(e) is StaleState for e in refused)


def test_commit_fails_fast_and_typed_while_another_connection_writes(tmp_path: Path) -> None:
    # A second writer on the file (another backend process) holding the lock
    # past twin_client's 500 ms must cost a quick, retryable refusal, not a
    # 5 s stall ending in a bare OperationalError.
    path = tmp_path / "twin.db"
    with TwinStore(path) as store, closing(sqlite3.connect(path)) as other:
        _commit(store, "plant-a", 1)
        other.execute("BEGIN IMMEDIATE")
        start = time.monotonic()
        with pytest.raises(StoreBusy):
            store.commit("plant-a", *_step(2), 60.0)
        assert time.monotonic() - start < 0.5
        other.rollback()
        assert store.load("plant-a") == _step(1)[1]
    assert issubclass(StoreBusy, StaleState)


def test_stale_state_is_not_a_value_error() -> None:
    # An `except ValueError` for the replayable refusal must not also catch
    # the caller-bug ValueErrors below.
    assert not issubclass(StaleState, ValueError)


@pytest.mark.parametrize(
    ("sample_t", "state_t", "prev_t"),
    [
        (60.0, 61.0, None),  # sample and state disagree on t
        (60.0, 60.0, 60.0),  # does not advance
        (60.0, 60.0, 120.0),  # runs backwards
    ],
)
def test_inconsistent_commit_is_a_caller_bug(
    tmp_path: Path, sample_t: float, state_t: float, prev_t: float | None
) -> None:
    with TwinStore(tmp_path / "twin.db") as store, pytest.raises(ValueError):
        store.commit("plant-a", replace(SAMPLE, t=sample_t), replace(STATE, t=state_t), prev_t)


def test_reset_lets_a_rebooted_plant_start_over(tmp_path: Path) -> None:
    with TwinStore(tmp_path / "twin.db") as store:
        for k in range(1, 4):
            _commit(store, "plant-a", k)
        _commit(store, "plant-b", 1)
        store.reset("plant-a")
        assert store.load("plant-a") is None
        assert store.step_count("plant-a") == 0
        # The reboot posts t=60 again: the (session_id, t) key must be free.
        _commit(store, "plant-a", 1)
        assert store.load("plant-a") == _step(1)[1]
        assert store.step_count("plant-b") == 1


def test_failed_commit_writes_neither_step_nor_state(tmp_path: Path) -> None:
    with TwinStore(tmp_path / "twin.db") as store:
        _commit(store, "plant-a", 1)
        # SQLite binds NaN as NULL, so a NaN in the sample violates NOT NULL on
        # the step insert, after the state upsert already ran: the rollback must
        # take the new state back out.
        sample, state = _step(2)
        with pytest.raises(sqlite3.IntegrityError):
            store.commit("plant-a", replace(sample, theta_oil_meas=float("nan")), state, 60.0)
        assert store.load("plant-a") == _step(1)[1]
        assert store.step_count("plant-a") == 1


def test_parquet_dump_has_every_step_of_every_session(tmp_path: Path) -> None:
    out = tmp_path / "dump" / "steps.parquet"
    with TwinStore(tmp_path / "twin.db") as store:
        for k in range(1, 4):
            _commit(store, "plant-a", k)
        _commit(store, "plant-b", 1)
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


def test_parquet_dump_streams_in_row_groups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(twin.storage, "DUMP_BATCH_ROWS", 2)
    out = tmp_path / "steps.parquet"
    with TwinStore(tmp_path / "twin.db") as store:
        for k in range(1, 6):
            _commit(store, "plant-a", k)
        assert store.dump_parquet(out) == 5
    meta = pq.ParquetFile(out).metadata
    assert (meta.num_row_groups, meta.num_rows) == (3, 5)
    assert pq.read_table(out).column("t").to_pylist() == [60.0 * k for k in range(1, 6)]


def test_parquet_dump_does_not_take_the_store_lock(tmp_path: Path) -> None:
    # A dump of a live run must not stall the /twin/step commits behind it.
    with TwinStore(tmp_path / "twin.db") as store:
        _commit(store, "plant-a", 1)
        out = tmp_path / "steps.parquet"
        with store._lock:
            dumper = threading.Thread(target=store.dump_parquet, args=(out,))
            dumper.start()
            dumper.join(timeout=5.0)
            assert not dumper.is_alive()
        assert out.exists()


def test_parquet_dump_of_empty_store(tmp_path: Path) -> None:
    out = tmp_path / "steps.parquet"
    with TwinStore(tmp_path / "twin.db") as store:
        assert store.dump_parquet(out) == 0
    assert pq.read_table(out).num_rows == 0


def test_concurrent_commits_lose_nothing(tmp_path: Path) -> None:
    store = TwinStore(tmp_path / "twin.db")

    def worker(session: str) -> None:
        for k in range(1, 101):
            _commit(store, session, k)

    threads = [threading.Thread(target=worker, args=(f"plant-{n}",)) for n in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert [store.step_count(f"plant-{n}") for n in range(4)] == [100] * 4
    store.close()


def test_load_step_returns_the_logged_sample_and_state(tmp_path: Path) -> None:
    with TwinStore(tmp_path / "twin.db") as store:
        for k in range(1, 4):
            _commit(store, "plant-a", k)
        assert store.load_step("plant-a", 120.0) == _step(2)
        assert store.load_step("plant-a", 90.0) is None
        assert store.load_step("plant-b", 120.0) is None


def test_env_selects_file_or_memory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TWIN_STATE_DB", raising=False)
    # Run from an empty directory, so a relative file sqlite3 might create for
    # ":memory:" would show up in it.
    monkeypatch.chdir(tmp_path)
    with twin_store_from_env() as store:
        _commit(store, "plant-a", 1)
        assert store.load("plant-a") == _step(1)[1]
    assert not list(tmp_path.iterdir())
    path = tmp_path / "sub" / "twin.db"
    monkeypatch.setenv("TWIN_STATE_DB", str(path))
    with twin_store_from_env() as store:
        _commit(store, "plant-a", 1)
    assert path.exists()


# --- identification trials (tarefa 3.5) ---------------------------------------

LEASE_NS = 60_000_000_000


def test_steps_between_returns_the_closed_window_in_order(tmp_path: Path) -> None:
    with TwinStore(tmp_path / "twin.db") as store:
        for k in range(1, 6):
            _commit(store, "plant-a", k)
        _commit(store, "plant-b", 3)
        window = store.steps_between("plant-a", 120.0, 240.0)
    assert [s.t for s in window] == [120.0, 180.0, 240.0]
    assert window[0] == _step(2)[0]


def test_one_active_trial_per_session_across_processes(tmp_path: Path) -> None:
    path = tmp_path / "twin.db"
    # Two stores on one file stand for two backend processes.
    with TwinStore(path) as first, TwinStore(path) as second:
        trial_id, stale = first.begin_trial("plant-a", 7, 1_000, LEASE_NS)
        assert stale is None
        with pytest.raises(twin.storage.TrialConflict) as excinfo:
            second.begin_trial("plant-a", 9, 2_000, LEASE_NS)
        assert excinfo.value.trial_id == trial_id
        # Another session is independent.
        other, _ = second.begin_trial("plant-b", 9, 2_000, LEASE_NS)
        assert other != trial_id
        # A finished trial frees the session.
        first.update_trial(trial_id, status="failed", reason="plant_busy")
        third, stale = second.begin_trial("plant-a", 9, 3_000, LEASE_NS)
        assert third > other and stale is None


def test_a_trial_without_heartbeat_is_taken_over(tmp_path: Path) -> None:
    with TwinStore(tmp_path / "twin.db") as store:
        old, _ = store.begin_trial("plant-a", 7, 0, LEASE_NS)
        store.update_trial(old, heartbeat_ns=10)
        with pytest.raises(twin.storage.TrialConflict):
            store.begin_trial("plant-a", 7, LEASE_NS, LEASE_NS)
        new, stale = store.begin_trial("plant-a", 7, LEASE_NS + 10, LEASE_NS)
        assert stale is not None and stale.trial_id == old
        record = store.load_trial(old)
        assert record is not None
        assert (record.status, record.reason) == ("interrupted", "orchestrator_lost")
        current = store.load_trial(new)
        assert current is not None and current.status == "starting"


def test_update_trial_refuses_unknown_columns_statuses_and_ids(tmp_path: Path) -> None:
    with TwinStore(tmp_path / "twin.db") as store:
        trial_id, _ = store.begin_trial("plant-a", 7, 0, LEASE_NS)
        with pytest.raises(ValueError, match="session_id"):
            store.update_trial(trial_id, session_id="plant-b")
        with pytest.raises(ValueError, match="status"):
            store.update_trial(trial_id, status="almost")
        with pytest.raises(KeyError):
            store.update_trial(trial_id + 1, status="failed")
        store.update_trial(trial_id)  # nothing to write is not an error
        store.update_trial(trial_id, **{**_fit_values(9100.0), "condition_jtj": 3e6})
        record = store.load_trial(trial_id)
    assert record is not None
    assert (record.status, record.tau_o_s, record.condition_jtj) == ("succeeded", 9100.0, 3e6)
    assert record.session_id == "plant-a" and record.seed == 7


def test_begin_trial_reports_a_busy_writer(tmp_path: Path) -> None:
    path = tmp_path / "twin.db"
    with TwinStore(path) as store, closing(sqlite3.connect(path)) as other:
        other.execute("BEGIN IMMEDIATE")
        with pytest.raises(StoreBusy):
            store.begin_trial("plant-a", 7, 0, LEASE_NS)
        other.rollback()


def _fitted_trial(store: TwinStore, session: str, *, tau_o_s: float = 9500.0) -> int:
    trial_id, _ = store.begin_trial(session, 7, time.time_ns(), LEASE_NS)
    store.update_trial(trial_id, **_fit_values(tau_o_s))
    return trial_id


def _fit_values(tau_o_s: float = 9500.0) -> dict[str, float | str]:
    return {
        "status": "succeeded",
        "tau_o_s": tau_o_s,
        "tau_w_s": 420.0,
        "dtheta_or_k": 55.0,
        "dtheta_hr_k": 23.0,
        "ci95_tau_o_s": 50.0,
        "ci95_tau_w_s": 2.0,
        "ci95_dtheta_or_k": 0.2,
        "ci95_dtheta_hr_k": 0.1,
        "rms_k": 0.3,
        "condition_jtj": 1e6,
    }


def test_qualification_survives_restart_and_preserves_active_model_and_life(tmp_path: Path) -> None:
    path = tmp_path / "qualified.db"
    with TwinStore(path) as store:
        _commit(store, "plant-a", 1)
        before = store.load("plant-a")
        accepted = _fitted_trial(store, "plant-a")
        active = store.load_model("plant-a")
        assert active.status == "qualified" and active.detection_eligible
        assert active.params.tau_o_s == 9500.0
        assert active.confidence_95 == (50.0, 2.0, 0.2, 0.1)
        rejected = _fitted_trial(store, "plant-a", tau_o_s=11000.0)
        assert store.load("plant-a") == before
    with TwinStore(path) as store:
        saved = store.load_model("plant-a")
        assert saved.status == "rejected" and not saved.detection_eligible
        assert saved.params == active.params and saved.confidence_95 == active.confidence_95
        assert saved.candidate is not None and saved.candidate.trial_id == rejected
        assert saved.candidate.tau_o_s == 11000.0
        assert saved.revision > active.revision
        assert store.load_model("plant-b").status == "unidentified"
        assert store.load("plant-a") == before
        assert store.load_trial(accepted) is not None
        _fitted_trial(store, "plant-a", tau_o_s=9700.0)
        assert store.load_model("plant-a").params.tau_o_s == 9700.0
        assert store.load_model("plant-a").detection_eligible


def test_new_trial_invalidates_detection_and_old_results_cannot_overwrite_it(
    tmp_path: Path,
) -> None:
    with TwinStore(tmp_path / "race.db") as store:
        _fitted_trial(store, "plant-a")
        old, _ = store.begin_trial("plant-a", 7, 0, LEASE_NS)
        assert not store.load_model("plant-a").detection_eligible
        new, _ = store.begin_trial("plant-a", 9, LEASE_NS + 1, LEASE_NS)
        store.update_trial(new, **_fit_values(9700.0))
        current = store.load_model("plant-a")
        with pytest.raises(StaleState):
            store.update_trial(old, **_fit_values(9600.0))
        assert store.load_model("plant-a") == current
        old_record = store.load_trial(old)
        assert old_record is not None and old_record.status == "interrupted"


def test_step_computed_before_activation_cannot_commit_after_it(tmp_path: Path) -> None:
    with (
        TwinStore(tmp_path / "step-race.db") as first,
        TwinStore(tmp_path / "step-race.db") as other,
    ):
        _commit(first, "plant-a", 1)
        revision = first.load_model("plant-a").revision
        _fitted_trial(other, "plant-a")
        with pytest.raises(StaleState):
            first.commit("plant-a", *_step(2), 60.0, expected_revision=revision)
        assert first.step_count("plant-a") == 1


@pytest.mark.parametrize("bad_width", [float("nan"), float("inf"), -1.0])
def test_invalid_confidence_does_not_activate_or_finish_trial(
    tmp_path: Path, bad_width: float
) -> None:
    with TwinStore(tmp_path / "invalid.db") as store:
        trial, _ = store.begin_trial("plant-a", 7, 0, LEASE_NS)
        values = {**_fit_values(), "ci95_tau_o_s": bad_width}
        with pytest.raises(ValueError):
            store.update_trial(trial, **values)
        assert store.load_model("plant-a").status == "unidentified"
        record = store.load_trial(trial)
        assert record is not None and record.status == "starting"


def test_reset_forgets_qualification_and_invalidates_old_model_revision(tmp_path: Path) -> None:
    with TwinStore(tmp_path / "reset.db") as store:
        _commit(store, "plant-a", 1)
        _fitted_trial(store, "plant-a")
        before = store.load_model("plant-a")
        store.reset("plant-a")
        after = store.load_model("plant-a")
        assert after.status == "unidentified" and not after.detection_eligible
        assert after.params.tau_o_s == 9000.0 and after.candidate is None
        assert after.revision > before.revision


def test_api_08_migration_keeps_completed_fit_unqualified_and_preserves_history(
    tmp_path: Path,
) -> None:
    path = tmp_path / "api08.db"
    with TwinStore(path) as store:
        _commit(store, "plant-a", 1)
        trial = _fitted_trial(store, "plant-a")
        state, record = store.load("plant-a"), store.load_trial(trial)
    # The state, steps and trials schemas are unchanged from API 0.8;
    # only the new 0.9 model table must be absent before migration.
    with sqlite3.connect(path) as conn:
        conn.execute("DROP TABLE twin_model")
    for _ in range(2):
        with TwinStore(path) as store:
            saved = store.load_model("plant-a")
            assert saved.status == "unidentified" and not saved.detection_eligible
            assert saved.params == NOMINAL
            assert saved.confidence_95 is None and saved.candidate is None
            assert store.load("plant-a") == state
            assert store.load_trial(trial) == record
            assert store.step_count("plant-a") == 1


def test_detection_data_is_committed_and_invalidated_across_connections(tmp_path: Path) -> None:
    path = tmp_path / "shared.db"
    session = "plant-a"
    cusum = CusumStep(60.0, 0.5, CusumState(oil_pos=1.5, hs_neg=0.5))
    with TwinStore(path) as a, TwinStore(path) as b:
        _fitted_trial(a, session)
        revision = b.load_model(session).revision
        a.commit(
            session,
            *_step(1),
            None,
            expected_revision=revision,
            uncertainty=(b"current", (0.5, 0.7)),
            cusum=cusum,
        )
        with pytest.raises(StaleState):
            b.commit(
                session,
                *_step(2),
                None,
                expected_revision=revision,
                uncertainty=(b"stale", (1.0, 1.0)),
                cusum=cusum,
            )
        assert b.load_ensemble(session, revision, 60.0) == b"current"
        assert b.load_sigmas(session, 120.0) is None
        assert b.load_sigmas(session, 60.0, revision) == (0.5, 0.7)
        assert b.load_cusum(session, 60.0, revision) == cusum
        assert b.load_cusum(session, 120.0, revision) is None

        b.begin_trial(session, 9, time.time_ns(), LEASE_NS)
        with pytest.raises(StaleState):
            a.commit(
                session,
                *_step(2),
                60.0,
                expected_revision=revision,
                uncertainty=(b"stale", (1.0, 1.0)),
                cusum=cusum,
            )
        assert a.load_ensemble(session, revision, 60.0) is None
        assert a.load_sigmas(session, 60.0, revision) is None
        assert a.load_sigmas(session, 60.0) == (0.5, 0.7)
        assert a.load_cusum(session, 60.0, a.load_model(session).revision) is None
        assert a.load_cusum(session, 120.0, revision) is None
        a.reset(session)
        assert b.load_sigmas(session, 60.0) is None
        assert b.load_cusum(session, 60.0, revision) is None

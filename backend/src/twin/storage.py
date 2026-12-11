"""Backend persistence: the Gate 1 -> 2 sample log and the twin state store.

``SampleLog`` (tarefa 1.7) is the Parquet log of every sample the plant posts.
The gate asks for "log Parquet gerado no backend com todas as amostras": the
dump is what proves, offline, that 3600 consecutive samples arrived with no
gap. It records what came over the wire plus the server receive time, which is
what `twin.link_report` needs to measure loss and temporal drift. Rows are kept
in memory and the whole file is rewritten on each flush. At one sample per
second a 24 h-simulated run is 1440 rows and the Gate run 3600 — rewriting a
few hundred KB is cheaper than the bookkeeping of appending row groups, and an
atomic rename means a crash never leaves a half-written file.

``TwinStore`` (tarefa 2.2) keeps the twin's accumulated state per
``session_id`` in a single SQLite file (plano §1), so a backend restart resumes
the integration and the consumed life instead of starting a session over.
"""

import json
import logging
import math
import os
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, astuple, dataclass, fields
from pathlib import Path
from types import TracebackType
from typing import Literal, Self

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from twin.alarm import Alarm, AlarmConfig
from twin.detect import CusumState
from twin.diagnose import LONG_SPAN_S, FaultHypothesis, ResidualWindow
from twin.identify import THERMAL_PARAMETER_NAMES, qualify
from twin.model import NOMINAL, TwinParams
from twin.uncertainty import Sigmas, checked_covariance

log = logging.getLogger("twin.qualification")

SCHEMA = pa.schema(
    [
        # Wall clock at the moment the request was validated, in ns since the
        # epoch. Drift is plant-time span vs this span, so it must be monotone
        # enough over an hour; time.time_ns() is, absent an NTP step.
        ("received_at_ns", pa.int64()),
        ("t", pa.float64()),
        ("I_load", pa.float64()),
        ("theta_amb", pa.float64()),
        ("theta_oil_meas", pa.float64()),
        ("theta_hs_meas", pa.float64()),
        ("I_load_before", pa.float64()),
    ]
)

# Flush often enough that killing the backend mid-run loses at most a minute of
# wall clock, rarely enough that a 3600-sample run rewrites the file 60 times.
DEFAULT_FLUSH_EVERY = 60


class SampleLog:
    """Thread-safe in-memory sample buffer flushed to a single Parquet file."""

    def __init__(self, path: Path, flush_every: int = DEFAULT_FLUSH_EVERY) -> None:
        if flush_every < 1:
            raise ValueError("flush_every must be >= 1")
        self.path = path
        self._flush_every = flush_every
        self._columns: dict[str, list[float | int | None]] = {name: [] for name in SCHEMA.names}
        self._unflushed = 0
        # FastAPI runs sync endpoints in a threadpool, so two samples can be
        # appended concurrently (a firmware retry overlapping the original).
        self._lock = threading.Lock()

    def __len__(self) -> int:
        with self._lock:
            return len(self._columns["t"])

    def append(
        self,
        *,
        t: float,
        I_load: float,  # noqa: N803 - mirrors the wire field name
        theta_amb: float,
        theta_oil_meas: float,
        theta_hs_meas: float,
        I_load_before: float | None = None,
    ) -> None:
        row: dict[str, float | int | None] = {
            "received_at_ns": time.time_ns(),
            "t": t,
            "I_load": I_load,
            "theta_amb": theta_amb,
            "theta_oil_meas": theta_oil_meas,
            "theta_hs_meas": theta_hs_meas,
            "I_load_before": I_load_before,
        }
        with self._lock:
            for name, value in row.items():
                self._columns[name].append(value)
            self._unflushed += 1
            if self._unflushed >= self._flush_every:
                self._write_locked()

    def flush(self) -> None:
        with self._lock:
            self._write_locked()

    def _write_locked(self) -> None:
        _write_parquet_atomically(pa.Table.from_pydict(self._columns, schema=SCHEMA), self.path)
        self._unflushed = 0


def _write_parquet_atomically(table: pa.Table, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    pq.write_table(table, tmp)
    os.replace(tmp, path)


def sample_log_from_env() -> SampleLog | None:
    """Build the log from ``TWIN_SAMPLE_LOG`` (a .parquet path), or None if unset.

    Off by default: the unit tests and a casual ``uvicorn`` run should not
    leave Parquet files behind. The Gate run sets it explicitly.
    """
    path = os.getenv("TWIN_SAMPLE_LOG")
    return SampleLog(Path(path)) if path else None


@dataclass(frozen=True, slots=True)
class Sample:
    """One plant sample in SI: ``t`` [s], ``I_load`` [p.u.], temperatures [K]."""

    t: float
    I_load: float
    theta_amb: float
    theta_oil_meas: float
    theta_hs_meas: float
    I_load_before: float | None = None


@dataclass(frozen=True, slots=True)
class TwinState:
    """What the twin carries from one step to the next, in SI.

    ``theta_oil`` and ``delta_theta_hs`` are the two states of the IEC 60076-7
    ODE (spec §4); the hot-spot is their sum, so it is not stored. Life is kept
    in seconds and converted to the wire's ``life_consumed_h`` at the API.
    """

    t: float
    theta_oil: float
    delta_theta_hs: float
    life_consumed_s: float


class StaleState(Exception):
    """The session is no longer at the state the new one was integrated from.

    Not a ValueError on purpose: it is the one refusal a caller is expected to
    handle (replay or re-integrate), and an ``except ValueError`` aimed at it
    must not also swallow the ValueErrors that flag a caller bug.
    """


class StoreBusy(StaleState):
    """Another connection held the write lock past ``WRITE_LOCK_TIMEOUT_S``.

    A ``StaleState`` because the cure is the same: resend, and integrate from
    wherever the session is by then. Left as a bare ``OperationalError`` it
    would surface as a 500 that twin_client has no reason to expect is safe.
    """


_SAMPLE_COLUMNS = [f.name for f in fields(Sample)]
# `t` is shared: the state committed with a sample is the state at that sample.
_STATE_COLUMNS = [f.name for f in fields(TwinState)]
_STEP_COLUMNS = ["session_id", *_SAMPLE_COLUMNS, *_STATE_COLUMNS[1:]]

STEP_SCHEMA = pa.schema(
    [("session_id", pa.string()), *((name, pa.float64()) for name in _STEP_COLUMNS[1:])]
)


def _real_columns(names: list[str]) -> str:
    return ", ".join(
        f"{name} REAL" + ("" if name == "I_load_before" else " NOT NULL") for name in names
    )


_STEPS_DDL = f"""
CREATE TABLE IF NOT EXISTS steps (
    session_id TEXT NOT NULL, {_real_columns(_STEP_COLUMNS[1:])},
    PRIMARY KEY (session_id, t)
);
"""

# One row per POST /twin/identify (tarefa 3.5). AUTOINCREMENT, not the plain
# rowid: the id is the trial_id the plant is told, and a recycled id would let
# the plant take a new request for a retry of a trial that already finished.
# begin_trial also floors new ids at the wall clock (see there).
_TRIALS_DDL = """
CREATE TABLE IF NOT EXISTS trials (
    trial_id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    seed INTEGER NOT NULL,
    status TEXT NOT NULL,
    reason TEXT,
    detail TEXT,
    t_start_s REAL,
    t_end_s REAL,
    n_samples INTEGER,
    tau_o_s REAL, tau_w_s REAL, dtheta_or_k REAL, dtheta_hr_k REAL,
    ci95_tau_o_s REAL, ci95_tau_w_s REAL, ci95_dtheta_or_k REAL, ci95_dtheta_hr_k REAL,
    rms_k REAL,
    condition_jtj REAL,
    created_ns INTEGER NOT NULL,
    heartbeat_ns INTEGER NOT NULL,
    covariance_json TEXT
);
-- The exclusion has to hold across processes sharing the file, which no
-- in-process lock can see: this index is what refuses a second active trial.
CREATE UNIQUE INDEX IF NOT EXISTS one_active_trial_per_session
    ON trials (session_id) WHERE status IN ('starting', 'running', 'collecting', 'fitting');
"""

_DDL = f"""
CREATE TABLE IF NOT EXISTS twin_state (
    session_id TEXT PRIMARY KEY, {_real_columns(_STATE_COLUMNS)}
);
{_STEPS_DDL}
{_TRIALS_DDL}
CREATE TABLE IF NOT EXISTS twin_model (
    session_id TEXT PRIMARY KEY,
    revision INTEGER NOT NULL,
    status TEXT NOT NULL,
    active_trial_id INTEGER,
    candidate_trial_id INTEGER
);
CREATE TABLE IF NOT EXISTS twin_ensemble (
    session_id TEXT PRIMARY KEY,
    revision INTEGER NOT NULL,
    t REAL NOT NULL,
    members BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS step_sigmas (
    session_id TEXT NOT NULL,
    t REAL NOT NULL,
    revision INTEGER NOT NULL,
    oil_k REAL NOT NULL,
    hs_k REAL NOT NULL,
    PRIMARY KEY (session_id, t)
);
CREATE TABLE IF NOT EXISTS step_cusum (
    session_id TEXT NOT NULL,
    t REAL NOT NULL,
    revision INTEGER NOT NULL,
    first_t REAL NOT NULL,
    oil_pos REAL, oil_neg REAL, hs_pos REAL, hs_neg REAL,
    k REAL,
    alarm TEXT, alarm_h REAL, alarm_release REAL,
    sigma_oil REAL, sigma_hs REAL,
    hypothesis TEXT, rise_t REAL, episode_t REAL, alarmed_t REAL,
    PRIMARY KEY (session_id, t)
);
"""

ACTIVE_TRIAL_STATUSES = ("starting", "running", "collecting", "fitting")
FINAL_TRIAL_STATUSES = ("succeeded", "failed", "interrupted")
_TRIAL_STATUSES = frozenset(ACTIVE_TRIAL_STATUSES + FINAL_TRIAL_STATUSES)


@dataclass(frozen=True, slots=True)
class TrialRecord:
    """One identification run as persisted; result columns stay None until it succeeds."""

    trial_id: int
    session_id: str
    seed: int
    status: str
    reason: str | None
    detail: str | None
    t_start_s: float | None
    t_end_s: float | None
    n_samples: int | None
    tau_o_s: float | None
    tau_w_s: float | None
    dtheta_or_k: float | None
    dtheta_hr_k: float | None
    ci95_tau_o_s: float | None
    ci95_tau_w_s: float | None
    ci95_dtheta_or_k: float | None
    ci95_dtheta_hr_k: float | None
    rms_k: float | None
    condition_jtj: float | None
    created_ns: int
    heartbeat_ns: int
    covariance_json: str | None = None


def trial_parameters(trial: TrialRecord) -> tuple[TwinParams, tuple[float, ...]]:
    """Read a complete finite fit; incomplete/interrupted records cannot qualify."""
    values = []
    for name in (*THERMAL_PARAMETER_NAMES, *(f"ci95_{n}" for n in THERMAL_PARAMETER_NAMES)):
        value = getattr(trial, name)
        if value is None or not math.isfinite(value):
            raise ValueError(f"trial {trial.trial_id} has no finite {name}")
        values.append(float(value))
    if any(v < 0 for v in values[4:]):
        raise ValueError("confidence half widths must be non-negative")
    return TwinParams(*values[:4]), tuple(values[4:])


@dataclass(frozen=True)
class SessionModel:
    revision: int = 0
    status: Literal["unidentified", "qualified", "rejected"] = "unidentified"
    params: TwinParams = NOMINAL
    confidence_95: tuple[float, ...] | None = None
    candidate: TrialRecord | None = None
    covariance: tuple[tuple[float, ...], ...] | None = None
    uncertainty_seed: int = 0
    # The trial whose parameters are active, when there is one. `candidate` is
    # the *latest* trial, which during a re-identification is a different row:
    # a report that read the fit's RMS off `candidate` printed the new
    # candidate's numbers beside the old active parameters (review of #116).
    active: TrialRecord | None = None

    @property
    def detection_eligible(self) -> bool:
        return self.status == "qualified"


_TRIAL_COLUMNS = [f.name for f in fields(TrialRecord)]
# What update_trial may write: the identity columns and created_ns never change.
_TRIAL_UPDATABLE = frozenset(_TRIAL_COLUMNS) - {"trial_id", "session_id", "seed", "created_ns"}
TrialValue = str | int | float | None


@dataclass(frozen=True, slots=True)
class CusumStep:
    """Settling origin and scores for one step. Legacy rows have no recorded k."""

    settling_since: float
    k: float | None
    scores: CusumState | None
    alarm: Alarm | None = None
    alarm_h: float | None = None
    alarm_release: float | None = None
    observation_sigmas: Sigmas | None = None
    # The hypothesis of 4.4 as it was reported at this step. Unlike the alarm
    # it carries no threshold of its own: the decision tree's constants are
    # calibrated together and not configurable (see twin.diagnose), so a
    # replay can only ever be asked to repeat what it answered.
    hypothesis: FaultHypothesis | None = None
    # Where the two windows of 4.4 begin, carried forward from step to step
    # instead of being searched for: `rise_since` is the last step whose score
    # fell or sat at zero and `episode_since` the last one whose alarm was
    # `none`. Both are O(1) to keep and exact however long the episode runs,
    # which a bounded backward scan is not — an episode of F-001 stays alarmed
    # for 30 h, so a scan would have to reach past the day the aging branch
    # compares against. A gap that discards the accumulators discards these
    # too: the run of evidence they date did not survive it.
    rise_since: float | None = None
    episode_since: float | None = None
    # The `t` of the last alarmed step, which `diagnose.episode_origin` needs
    # to tell a quiet night inside one episode from the end of it.
    last_alarmed: float | None = None

    def scores_for(self, k: float, observation_sigmas: Sigmas) -> CusumState | None:
        """The scores, but only under the `k` and the sensor sigmas that produced them.

        `z = residual / sigma_r`, and `sigma_r` is built from the configured
        sensor sigmas, so changing them changes what every stored accumulator
        counted. Carrying the evidence across that would mix two different
        normalizations in one sum, and the alarm riding on it would be held up
        by samples measured on another scale.
        """
        if self.k != k or self.observation_sigmas != observation_sigmas:
            return None
        return self.scores

    def alarm_for(self, config: AlarmConfig) -> Alarm | None:
        """The persisted alarm, but only under the thresholds that produced it.

        An alarm recorded against another h or release says nothing about the
        current ones — the hysteresis it carries was measured against a band
        that no longer exists — so the state machine restarts from `none`
        instead. The accumulators survive that restart, so a score still above
        h re-enters the alarm on the very next step.
        """
        if self.alarm_h != config.h or self.alarm_release != config.release:
            return None
        return self.alarm


@dataclass(frozen=True, slots=True)
class RecordedStep:
    """One step as the twin answered it, read back from the log (WBS 5.2).

    `scored` is the response's `detection_eligible`: with it false the `alarm`
    is `none` because nothing was measured, not because the plant was healthy.
    """

    t: float
    I_load: float
    life_consumed_s: float
    alarm: Alarm
    hypothesis: FaultHypothesis | None
    scored: bool
    # Largest of the four accumulators, the statistic the alarm thresholds
    # (`CusumState.score`); 0.0 on a step that was not scored. The ROC of 5.3
    # sweeps it, which is why the log has to give it back and not only `alarm`.
    score: float = 0.0


class TrialConflict(Exception):
    """The session already has an active trial whose orchestrator is still alive."""

    def __init__(self, trial_id: int) -> None:
        super().__init__(f"trial {trial_id} is still active")
        self.trial_id = trial_id


# sqlite3's name for a database that lives only as long as the connection.
MEMORY = ":memory:"


# How long a commit waits for another connection's write lock. Well under
# twin_client's 500 ms per attempt: past that the firmware has already given up
# and resent, so waiting longer only ties up a threadpool thread. sqlite3's
# default is 5 s. A commit itself takes well under a millisecond.
WRITE_LOCK_TIMEOUT_S = 0.2

# Rows per Parquet row group in dump_parquet: under 10 MB of Python objects
# per batch, however long the log.
DUMP_BATCH_ROWS = 16_384


class TwinStore:
    """Twin state per ``session_id`` plus the step log, in one SQLite file.

    Each commit writes the step row and the new state in one transaction, so
    after a crash the state is always the one the last logged step produced:
    the restart resumes exactly where the log ends, never one step off.
    """

    def __init__(self, path: Path | str, *, read_only: bool = False) -> None:
        """Open the store at `path`, creating and migrating it unless read-only.

        `read_only` is how a recording is *judged*: the suite's `recorded`
        driver and the report of 6.1 read a run somebody else wrote, and
        opening it the normal way created the file when the path had a typo,
        switched it to WAL and ran migrations over the evidence (reviews of
        #111 and #116). A read-only store refuses a path that does not exist,
        connects with SQLite's own `mode=ro`, and runs no DDL — so a database
        older than the current schema raises instead of being rewritten.
        """
        self._read_only = read_only
        if read_only:
            if path == MEMORY or not Path(path).is_file():
                raise FileNotFoundError(f"{path}: no such twin store to read")
            self._path = path
            self._conn = sqlite3.connect(
                f"file:{Path(path).as_posix()}?mode=ro",
                uri=True,
                check_same_thread=False,
                timeout=WRITE_LOCK_TIMEOUT_S,
            )
            self._lock = threading.RLock()
            return
        if path != MEMORY:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._path = path
        # One connection shared by FastAPI's threadpool, serialized by the lock;
        # at 1 sample/s per plant there is nothing to gain from a pool.
        self._conn = sqlite3.connect(path, check_same_thread=False, timeout=WRITE_LOCK_TIMEOUT_S)
        self._lock = threading.RLock()
        # WAL lets a reader on its own connection (a notebook, dump_parquet)
        # read a live run without blocking the backend's writes.
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_DDL)
        # Databases written before API 0.7 carry only the daily (linear)
        # profile. Serialize migrations across processes, preserving all rows.
        with self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            trial_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(trials)")}
            if "covariance_json" not in trial_columns:
                self._conn.execute("ALTER TABLE trials ADD COLUMN covariance_json TEXT")
            cusum_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(step_cusum)")}
            if "k" not in cusum_columns:
                self._conn.execute("ALTER TABLE step_cusum ADD COLUMN k REAL")
            # API 0.13: the alarm state of 4.3, with the thresholds that produced
            # it. Rows written before it keep NULL and are read as "no alarm
            # state recorded", which restarts the state machine from `none`.
            # API 0.13: the sensor sigmas the scores were normalized by. A row
            # written before them keeps NULL, which no configuration matches, so
            # the evidence is re-earned instead of being read under a `z` that
            # may have meant something else.
            # API 0.14 adds the hypothesis of 4.4 next to the alarm that
            # carries it. Rows written before it keep NULL, which is what a
            # step with no hypothesis reports anyway.
            for column in (
                "alarm TEXT",
                "alarm_h REAL",
                "alarm_release REAL",
                "sigma_oil REAL",
                "sigma_hs REAL",
                "hypothesis TEXT",
                "rise_t REAL",
                "episode_t REAL",
                "alarmed_t REAL",
            ):
                if column.split()[0] not in cusum_columns:
                    self._conn.execute(f"ALTER TABLE step_cusum ADD COLUMN {column}")
            if "alarmed_t" not in cusum_columns:
                self._backfill_episode_dates()
            columns = {row[1]: row for row in self._conn.execute("PRAGMA table_info(steps)")}
            if "I_load_before" not in columns:
                self._conn.execute("ALTER TABLE steps ADD COLUMN I_load_before REAL")
            elif columns["I_load_before"][3]:
                # Earlier candidates of 0.7 used NOT NULL DEFAULT -1. SQLite
                # needs a table rebuild to relax that constraint. All changes
                # stay in this transaction; the state table is not rewritten.
                self._conn.execute("ALTER TABLE steps RENAME TO steps_with_sentinel")
                self._conn.execute(_STEPS_DDL)
                selected = ", ".join(
                    "NULLIF(I_load_before, -1.0)" if name == "I_load_before" else name
                    for name in _STEP_COLUMNS
                )
                self._conn.execute(
                    f"INSERT INTO steps ({', '.join(_STEP_COLUMNS)})"
                    f" SELECT {selected} FROM steps_with_sentinel"
                )
                self._conn.execute("DROP TABLE steps_with_sentinel")

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def read_snapshot(self) -> Iterator[None]:
        """Keep related reads on one SQLite snapshot across worker processes."""
        with self._lock, self._conn:
            self._conn.execute("BEGIN")
            yield

    def load(self, session_id: str) -> TwinState | None:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {', '.join(_STATE_COLUMNS)} FROM twin_state WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return None if row is None else TwinState(*row)

    def load_step(self, session_id: str, t: float) -> tuple[Sample, TwinState] | None:
        """The sample logged at ``t`` and the state it produced, if any."""
        n = len(_SAMPLE_COLUMNS)
        with self._lock:
            row = self._conn.execute(
                f"SELECT {', '.join(_STEP_COLUMNS[1:])} FROM steps WHERE session_id = ? AND t = ?",
                (session_id, t),
            ).fetchone()
        if row is None:
            return None
        return Sample(*row[:n]), TwinState(row[0], *row[n:])

    def load_ensemble(self, session_id: str, revision: int, t: float) -> bytes | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT members FROM twin_ensemble WHERE session_id = ? AND revision = ? AND t = ?",
                (session_id, revision, t),
            ).fetchone()
        return None if row is None else bytes(row[0])

    def load_sigmas(self, session_id: str, t: float, revision: int | None = None) -> Sigmas | None:
        """An exact replay, or the result at t restricted to the current model revision."""
        with self._lock:
            row = self._conn.execute(
                "SELECT s.oil_k, s.hs_k FROM step_sigmas s"
                " JOIN twin_model m ON s.session_id = m.session_id"
                " WHERE s.session_id = ? AND s.t = ?"
                " AND (? IS NULL OR (s.revision = ? AND m.revision = ?))",
                (session_id, t, revision, revision, revision),
            ).fetchone()
        return None if row is None else (float(row[0]), float(row[1]))

    def _backfill_episode_dates(self) -> None:
        """Date the open episode of every session from its own alarm history.

        Run once, when `alarmed_t` is added. Only the latest row of each
        session is read by the next step, so only it is filled: with the last
        alarmed `t` of its revision and, where no origin was carried yet, with
        the origin `diagnose.episode_origin` would have carried — the last quiet
        step that came a full `LONG_SPAN_S` after the alarm before it. Left
        NULL, a database upgraded overnight between two alarms of one fault
        would read "never alarmed" and split the episode (review of #96). A
        NULL `alarm` is a row from before 0.13, which never alarmed.
        """
        self._conn.execute(
            "UPDATE step_cusum AS r SET"
            " alarmed_t = (SELECT max(a.t) FROM step_cusum a"
            "  WHERE a.session_id = r.session_id AND a.revision = r.revision"
            "  AND a.t <= r.t AND coalesce(a.alarm, 'none') <> 'none'),"
            " episode_t = coalesce(r.episode_t, (SELECT max(q.t) FROM step_cusum q"
            "  WHERE q.session_id = r.session_id AND q.revision = r.revision"
            "  AND q.t <= r.t AND coalesce(q.alarm, 'none') = 'none'"
            "  AND NOT EXISTS (SELECT 1 FROM step_cusum a"
            "   WHERE a.session_id = q.session_id AND a.revision = q.revision"
            "   AND coalesce(a.alarm, 'none') <> 'none'"
            "   AND a.t < q.t AND a.t > q.t - ?)))"
            " WHERE r.t = (SELECT max(t) FROM step_cusum m WHERE m.session_id = r.session_id)",
            (LONG_SPAN_S,),
        )

    def load_cusum(self, session_id: str, t: float, revision: int) -> CusumStep | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT first_t, k, oil_pos, oil_neg, hs_pos, hs_neg,"
                " alarm, alarm_h, alarm_release, sigma_oil, sigma_hs,"
                " hypothesis, rise_t, episode_t, alarmed_t FROM step_cusum"
                " WHERE session_id = ? AND t = ? AND revision = ?",
                (session_id, t, revision),
            ).fetchone()
        if row is None:
            return None
        sigmas = None if row[9] is None or row[10] is None else (float(row[9]), float(row[10]))
        return CusumStep(
            row[0],
            row[1],
            None if row[2] is None else CusumState(*row[2:6]),
            None if row[6] is None else Alarm(row[6]),
            row[7],
            row[8],
            sigmas,
            None if row[11] is None else FaultHypothesis(row[11]),
            row[12],
            row[13],
            row[14],
        )

    def reported_alarm(self, session_id: str, t: float) -> Alarm | None:
        """The alarm recorded at ``t``, regardless of the revision that produced it.

        ``load_cusum`` filters by revision, which is right for evidence: scores
        from a superseded fit must not advance the current one. The transition
        log needs the opposite, because what it has to close is the alarm the
        API last *answered* — and a trial starting, or a new model activating,
        is precisely when the answer drops to ``none`` while the previous row
        belongs to the revision before it.
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT alarm FROM step_cusum WHERE session_id = ? AND t = ?",
                (session_id, t),
            ).fetchone()
        return None if row is None or row[0] is None else Alarm(row[0])

    def legacy_cusum_origin(
        self, session_id: str, revision: int, max_gap_s: float, first_t: float | None
    ) -> float | None:
        """Recover settling time from committed telemetry written before gap tracking."""
        with self._lock:
            (t,) = self._conn.execute(
                "SELECT max(t) FROM ("
                " SELECT t, lag(t) OVER (ORDER BY t) AS prev_t FROM steps"
                " WHERE session_id = ? AND t >= coalesce(?, ("
                " SELECT min(t) FROM step_sigmas WHERE session_id = ? AND revision = ?"
                " ))"
                ") WHERE prev_t IS NULL OR t - prev_t > ?",
                (session_id, first_t, session_id, revision, max_gap_s),
            ).fetchone()
        return None if t is None else float(t)

    def residual_window(
        self, session_id: str, revision: int, after_t: float, until_t: float
    ) -> ResidualWindow:
        """Sums of the residuals of the committed steps in (after_t, until_t].

        Normalized by each step's own band and in kelvin, because the
        classifier reads significance on one scale and asymmetry on the other.

        Sums and a count rather than the rows: a day-long window is 1,440
        samples and the classifier only reads their mean, so SQLite adds them
        up and nothing crosses into Python per sample. Residuals are recomputed
        from the stored measurement and prediction instead of being stored a
        second time, and the join on `step_sigmas` is what restricts the window
        to the steps that have a band — a step with no sigma has no normalized
        residual, so it is absent, not zero.

        The join on `step_cusum` restricts it further, to the steps the detector
        actually scored. A band is recorded from the first step after
        activation, but the detector only scores once the settling grace is
        over, so without this the window read the grace too: an F-002 injected
        at 11 h, inside a 12 h 30 min grace, put its own residual in the day
        *before* its alarm episode and read `aging` in 20 of 20 seeds (found in
        review of #96). What the classifier compares is evidence the detector
        saw, nothing it was told to ignore.
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT count(*),"
                " coalesce(sum((s.theta_oil_meas - s.theta_oil) / g.oil_k), 0.0),"
                " coalesce(sum((s.theta_hs_meas - s.theta_oil - s.delta_theta_hs) / g.hs_k), 0.0),"
                " coalesce(sum(s.theta_oil_meas - s.theta_oil), 0.0),"
                " coalesce(sum(s.theta_hs_meas - s.theta_oil - s.delta_theta_hs), 0.0)"
                " FROM steps s JOIN step_sigmas g ON g.session_id = s.session_id AND g.t = s.t"
                " JOIN step_cusum c ON c.session_id = s.session_id AND c.t = s.t"
                " AND c.revision = g.revision"
                " WHERE s.session_id = ? AND g.revision = ? AND s.t > ? AND s.t <= ?"
                " AND c.oil_pos IS NOT NULL",
                (session_id, revision, after_t, until_t),
            ).fetchone()
        return ResidualWindow(
            int(row[0]), float(row[1]), float(row[2]), float(row[3]), float(row[4])
        )

    def peak_load(self, session_id: str, after_t: float, until_t: float) -> float | None:
        """The largest K the plant reported in (after_t, until_t], or None if empty."""
        with self._lock:
            (peak,) = self._conn.execute(
                "SELECT max(I_load) FROM steps WHERE session_id = ? AND t > ? AND t <= ?",
                (session_id, after_t, until_t),
            ).fetchone()
        return None if peak is None else float(peak)

    def commit(
        self,
        session_id: str,
        sample: Sample,
        state: TwinState,
        prev_t: float | None,
        *,
        expected_revision: int | None = None,
        uncertainty: tuple[bytes, Sigmas | None] | None = None,
        cusum: CusumStep | None = None,
    ) -> None:
        """Log ``sample`` and make ``state`` the session's current state.

        ``prev_t`` is the ``t`` of the state ``state`` was integrated from, None
        for a session's first sample. If the session has moved since (a retry
        overlapping its original, two backlog samples in flight, a second
        process on the file), ``StaleState`` is raised: writing anyway would
        drop the other commit's interval, or log one computed from the wrong
        starting state, life consumed included.
        """
        if (uncertainty is not None or cusum is not None) and expected_revision is None:
            raise ValueError("uncertainty and CUSUM require an expected model revision")
        if uncertainty is not None:
            sigmas = uncertainty[1]
            if sigmas is not None and any(not math.isfinite(s) or s <= 0.0 for s in sigmas):
                raise ValueError("residual sigmas must be finite and positive")
        if sample.t != state.t:
            raise ValueError(f"sample t={sample.t} != state t={state.t}")
        if prev_t is not None and sample.t <= prev_t:
            raise ValueError(f"t={sample.t} does not advance from prev_t={prev_t}")
        with self._lock, self._conn:
            # The lock only covers this process. IMMEDIATE takes SQLite's write
            # lock before the read, so no other connection can commit between
            # the check and the writes; sqlite3's implicit BEGIN would come
            # only at the first INSERT, after the check.
            self._begin_immediate(session_id)
            if expected_revision is not None:
                row = self._conn.execute(
                    "SELECT revision FROM twin_model WHERE session_id = ?", (session_id,)
                ).fetchone()
                revision = 0 if row is None else row[0]
                if revision != expected_revision:
                    raise StaleState(f"session {session_id!r} model revision changed")
            row = self._conn.execute(
                "SELECT t FROM twin_state WHERE session_id = ?", (session_id,)
            ).fetchone()
            last = None if row is None else row[0]
            if last != prev_t:
                raise StaleState(f"session {session_id!r} is at t={last}, not t={prev_t}")
            updates = ", ".join(f"{name} = excluded.{name}" for name in _STATE_COLUMNS)
            self._conn.execute(
                f"INSERT INTO twin_state (session_id, {', '.join(_STATE_COLUMNS)})"
                f" VALUES (?{', ?' * len(_STATE_COLUMNS)})"
                f" ON CONFLICT (session_id) DO UPDATE SET {updates}",
                (session_id, *astuple(state)),
            )
            self._conn.execute(
                f"INSERT INTO steps ({', '.join(_STEP_COLUMNS)})"
                f" VALUES (?{', ?' * (len(_STEP_COLUMNS) - 1)})",
                (session_id, *astuple(sample), *astuple(state)[1:]),
            )
            if uncertainty is not None:
                members, sigmas = uncertainty
                self._conn.execute(
                    "INSERT INTO twin_ensemble VALUES (?, ?, ?, ?)"
                    " ON CONFLICT (session_id) DO UPDATE SET"
                    " revision = excluded.revision, t = excluded.t, members = excluded.members",
                    (session_id, expected_revision, state.t, members),
                )
                if sigmas is not None:
                    self._conn.execute(
                        "INSERT INTO step_sigmas VALUES (?, ?, ?, ?, ?)",
                        (session_id, state.t, expected_revision, *sigmas),
                    )
            if cusum is not None:
                values = (None,) * 4 if cusum.scores is None else astuple(cusum.scores)
                self._conn.execute(
                    "INSERT INTO step_cusum"
                    " (session_id, t, revision, first_t, oil_pos, oil_neg, hs_pos, hs_neg, k,"
                    " alarm, alarm_h, alarm_release, sigma_oil, sigma_hs,"
                    " hypothesis, rise_t, episode_t, alarmed_t)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        session_id,
                        state.t,
                        expected_revision,
                        cusum.settling_since,
                        *values,
                        cusum.k,
                        None if cusum.alarm is None else str(cusum.alarm),
                        cusum.alarm_h,
                        cusum.alarm_release,
                        *(
                            (None, None)
                            if cusum.observation_sigmas is None
                            else cusum.observation_sigmas
                        ),
                        None if cusum.hypothesis is None else str(cusum.hypothesis),
                        cusum.rise_since,
                        cusum.episode_since,
                        cusum.last_alarmed,
                    ),
                )

    def reset(self, session_id: str) -> None:
        """Forget the session: its state and its step log.

        The way out for a plant that rebooted under the same ``session_id``:
        ``plant_reset`` zeroes ``t``, so without this every later sample is
        behind the session and is refused. The step log goes too because the
        rebooted plant posts the same ``t`` values again, and ``steps`` is
        keyed on ``(session_id, t)``; ``dump_parquet`` first if the old run
        matters. When to reset is the endpoint's policy, not the store's.
        """
        with self._lock, self._conn:
            self._begin_immediate(session_id)
            self._conn.execute("DELETE FROM twin_state WHERE session_id = ?", (session_id,))
            self._conn.execute("DELETE FROM steps WHERE session_id = ?", (session_id,))
            self._conn.execute("DELETE FROM step_sigmas WHERE session_id = ?", (session_id,))
            self._conn.execute("DELETE FROM step_cusum WHERE session_id = ?", (session_id,))
            self._conn.execute("DELETE FROM twin_ensemble WHERE session_id = ?", (session_id,))
            self._conn.execute(
                "UPDATE twin_model SET revision = revision + 1, status = 'unidentified',"
                " active_trial_id = NULL, candidate_trial_id = NULL WHERE session_id = ?",
                (session_id,),
            )

    def steps_between(self, session_id: str, t_first: float, t_last: float) -> list[Sample]:
        """Logged samples with ``t_first <= t <= t_last``, ordered by ``t``.

        Under the store's lock, unlike ``dump_parquet``: the in-memory store has
        no file for a second connection, and a trial window is ~2500 rows read
        off the primary-key index in milliseconds, far under the 500 ms a
        concurrent /twin/step may wait.
        """
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {', '.join(_SAMPLE_COLUMNS)} FROM steps"
                " WHERE session_id = ? AND t >= ? AND t <= ? ORDER BY t",
                (session_id, t_first, t_last),
            ).fetchall()
        return [Sample(*row) for row in rows]

    def recorded_episode(self, session_id: str) -> list[RecordedStep]:
        """What the twin answered for every step of a session, ordered by ``t``.

        The system suite judges a run from what the twin *reported*, not from a
        second computation of it (WBS 5.2), and that is the join below: the
        sample's own load and the consumed life from ``steps``, the alarm and
        the hypothesis from ``step_cusum``. A step with no ``step_cusum`` row,
        or one whose accumulators are NULL, was not scored — the detector had
        no band or was inside its settling grace — which is the
        ``detection_eligible`` of the response, and it is why a rate over
        scored time cannot be read off the step count alone.

        A whole run at once, under the store's lock like ``steps_between``: the
        longest scenario of spec §9 is 30 days, which is 43,200 rows off the
        primary-key index. A caller streaming a month of several sessions
        should use ``dump_parquet`` instead.
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT s.t, s.I_load, s.life_consumed_s, c.alarm, c.hypothesis,"
                " c.oil_pos IS NOT NULL,"
                " max(c.oil_pos, c.oil_neg, c.hs_pos, c.hs_neg) FROM steps s"
                " LEFT JOIN step_cusum c ON c.session_id = s.session_id AND c.t = s.t"
                " WHERE s.session_id = ? ORDER BY s.t",
                (session_id,),
            ).fetchall()
        return [
            RecordedStep(
                t=row[0],
                I_load=row[1],
                life_consumed_s=row[2],
                alarm=Alarm.none if row[3] is None else Alarm(row[3]),
                hypothesis=None if row[4] is None else FaultHypothesis(row[4]),
                scored=bool(row[5]),
                score=0.0 if row[6] is None else row[6],
            )
            for row in rows
        ]

    def begin_trial(
        self, session_id: str, seed: int, now_ns: int, lease_ns: int
    ) -> tuple[int, TrialRecord | None]:
        """Register a new active trial; return its id and the stale one it replaced.

        An active trial whose heartbeat is older than ``lease_ns`` belongs to an
        orchestrator that died (a backend restart mid-trial): it is marked
        ``interrupted`` and handed back so the caller can cancel it on the
        plant. A live one raises ``TrialConflict``. The check and the insert
        share one IMMEDIATE transaction, so two processes cannot both find the
        session free.
        """
        with self._lock, self._conn:
            self._begin_immediate(session_id)
            row = self._conn.execute(
                f"SELECT {', '.join(_TRIAL_COLUMNS)} FROM trials WHERE session_id = ?"
                f" AND status IN ({', '.join('?' * len(ACTIVE_TRIAL_STATUSES))})",
                (session_id, *ACTIVE_TRIAL_STATUSES),
            ).fetchone()
            stale = None if row is None else TrialRecord(*row)
            if stale is not None:
                if now_ns - stale.heartbeat_ns < lease_ns:
                    raise TrialConflict(stale.trial_id)
                self._conn.execute(
                    "UPDATE trials SET status = 'interrupted', reason = 'orchestrator_lost',"
                    " detail = ?, heartbeat_ns = ? WHERE trial_id = ?",
                    (
                        f"no heartbeat since {stale.heartbeat_ns} ns; replaced by a new request",
                        now_ns,
                        stale.trial_id,
                    ),
                )
            # Ids start from the wall clock in seconds, not at 1: an in-memory
            # store (or a fresh file) after a restart must not hand out an id
            # the plant may still be running, which it would take for a retry.
            # Still a uint32 for the firmware until 2106.
            (last,) = self._conn.execute("SELECT COALESCE(MAX(trial_id), 0) FROM trials").fetchone()
            cur = self._conn.execute(
                "INSERT INTO trials"
                " (trial_id, session_id, seed, status, created_ns, heartbeat_ns)"
                " VALUES (?, ?, ?, 'starting', ?, ?)",
                (max(int(last) + 1, now_ns // 1_000_000_000), session_id, seed, now_ns, now_ns),
            )
            trial_id = cur.lastrowid
            self._conn.execute("DELETE FROM twin_ensemble WHERE session_id = ?", (session_id,))
            self._conn.execute(
                "INSERT INTO twin_model (session_id, revision, status, candidate_trial_id)"
                " VALUES (?, 1, 'unidentified', ?) ON CONFLICT(session_id) DO UPDATE SET"
                " revision = revision + 1, status = 'unidentified',"
                " candidate_trial_id = excluded.candidate_trial_id",
                (session_id, trial_id),
            )
        if trial_id is None:  # pragma: no cover - sqlite3 always sets it after INSERT
            raise RuntimeError("SQLite returned no id for the new trial")
        return trial_id, stale

    def update_trial(self, trial_id: int, **values: TrialValue) -> int | None:
        """Overwrite the given columns of a trial row (status, times, results)."""
        unknown = set(values) - _TRIAL_UPDATABLE
        if unknown:
            raise ValueError(f"not updatable trial columns: {sorted(unknown)}")
        if "status" in values and values["status"] not in _TRIAL_STATUSES:
            raise ValueError(f"unknown trial status {values['status']!r}")
        if not values:
            return None
        covariance_json = values.get("covariance_json")
        if covariance_json is not None:
            if not isinstance(covariance_json, str):
                raise ValueError("covariance must be encoded as JSON")
            covariance = checked_covariance(np.asarray(json.loads(covariance_json), dtype=float))
            values["covariance_json"] = json.dumps(covariance.tolist(), allow_nan=False)
        assignments = ", ".join(f"{name} = ?" for name in values)
        revision = None
        with self._lock, self._conn:
            # Explicit, so a writer in another process surfaces as StoreBusy
            # (which the orchestrator handles) instead of a bare
            # OperationalError at the UPDATE.
            self._begin_immediate(f"trial {trial_id}")
            row = self._conn.execute(
                f"SELECT {', '.join(_TRIAL_COLUMNS)} FROM trials WHERE trial_id = ?", (trial_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"trial {trial_id} does not exist")
            previous = TrialRecord(*row)
            if previous.status not in ACTIVE_TRIAL_STATUSES:
                raise StaleState(f"trial {trial_id} is already {previous.status}")
            cur = self._conn.execute(
                f"UPDATE trials SET {assignments} WHERE trial_id = ?", (*values.values(), trial_id)
            )
            if values.get("status") == "succeeded":
                row = self._conn.execute(
                    f"SELECT {', '.join(_TRIAL_COLUMNS)} FROM trials WHERE trial_id = ?",
                    (trial_id,),
                ).fetchone()
                params, _ = trial_parameters(TrialRecord(*row))
                decision = qualify(params)
                changed = self._conn.execute(
                    "UPDATE twin_model SET revision = revision + 1, status = ?,"
                    " active_trial_id = CASE WHEN ? = 'qualified' THEN ? ELSE active_trial_id END"
                    " WHERE session_id = ? AND candidate_trial_id = ?",
                    (decision.status, decision.status, trial_id, previous.session_id, trial_id),
                )
                if changed.rowcount != 1:
                    raise StaleState(f"trial {trial_id} no longer owns the session model")
                (revision,) = self._conn.execute(
                    "SELECT revision FROM twin_model WHERE session_id = ?", (previous.session_id,)
                ).fetchone()
        if cur.rowcount != 1:
            raise KeyError(f"trial {trial_id} does not exist")
        if values.get("status") == "succeeded" and decision.status == "rejected":
            log.warning(
                "twin qualification rejected",
                extra={
                    "session_id": previous.session_id,
                    "trial_id": trial_id,
                    "revision": revision,
                    "rejected_parameters": [asdict(p) for p in decision.rejected_parameters],
                },
            )
        return revision

    def load_model(self, session_id: str) -> SessionModel:
        # One SELECT gives a consistent view even if another process activates
        # a model while this request reads its parameters and confidence.
        with self._lock:
            row = self._conn.execute(
                "SELECT m.revision, m.status, "
                + ", ".join(f"a.{c}" for c in _TRIAL_COLUMNS)
                + ", "
                + ", ".join(f"c.{c}" for c in _TRIAL_COLUMNS)
                + " FROM twin_model m LEFT JOIN trials a ON a.trial_id = m.active_trial_id"
                " LEFT JOIN trials c ON c.trial_id = m.candidate_trial_id WHERE m.session_id = ?",
                (session_id,),
            ).fetchone()
        if row is None:
            return SessionModel()
        n = len(_TRIAL_COLUMNS)
        active = None if row[2] is None else TrialRecord(*row[2 : 2 + n])
        candidate = None if row[2 + n] is None else TrialRecord(*row[2 + n :])
        params, confidence = (NOMINAL, None) if active is None else trial_parameters(active)
        covariance: tuple[tuple[float, ...], ...] | None = (
            None
            if active is None or active.covariance_json is None
            else tuple(tuple(row) for row in json.loads(active.covariance_json))
        )
        return SessionModel(
            row[0],
            row[1],
            params,
            confidence,
            candidate,
            covariance,
            0 if active is None else active.seed,
            active,
        )

    def load_trial(self, trial_id: int) -> TrialRecord | None:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {', '.join(_TRIAL_COLUMNS)} FROM trials WHERE trial_id = ?", (trial_id,)
            ).fetchone()
        return None if row is None else TrialRecord(*row)

    def _begin_immediate(self, session_id: str) -> None:
        # In WAL this BEGIN is the only statement of a write transaction that
        # waits on another connection: once it holds the lock, nothing else
        # does. The low byte is the primary code; extended BUSY_* codes count.
        try:
            self._conn.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as e:
            if e.sqlite_errorcode & 0xFF == sqlite3.SQLITE_BUSY:
                raise StoreBusy(f"session {session_id!r}: write lock busy") from e
            raise

    def step_count(self, session_id: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) FROM steps WHERE session_id = ?", (session_id,)
            ).fetchone()
        return int(row[0])

    def dump_parquet(self, path: Path) -> int:
        """Write every logged step, all sessions, to ``path``; return the row count.

        Reads on a read-only connection of its own and streams one row group
        per batch: a week of steps is ~10^6 rows, and fetching them all under
        the store's lock would stall every /twin/step past the firmware's
        500 ms timeout for the whole dump.
        """
        if self._path == MEMORY:
            raise ValueError("an in-memory store has no file for a second connection to read")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        n = 0
        uri = f"{Path(self._path).resolve().as_uri()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            # ORDER BY the primary key walks its index: no sort, no full load.
            cur = conn.execute(
                f"SELECT {', '.join(_STEP_COLUMNS)} FROM steps ORDER BY session_id, t"
            )
            with pq.ParquetWriter(tmp, STEP_SCHEMA) as writer:
                while rows := cur.fetchmany(DUMP_BATCH_ROWS):
                    columns = dict(
                        zip(_STEP_COLUMNS, map(list, zip(*rows, strict=True)), strict=True)
                    )
                    writer.write_table(pa.Table.from_pydict(columns, schema=STEP_SCHEMA))
                    n += len(rows)
        os.replace(tmp, path)
        return n


def twin_store_from_env() -> TwinStore:
    """Open the store at ``TWIN_STATE_DB``, or an in-memory one if unset.

    In memory by default for the same reason ``TWIN_SAMPLE_LOG`` is off by
    default: tests and a casual ``uvicorn`` run should not leave files behind.
    The twin still works then, it just starts every session over on restart.
    """
    return TwinStore(os.getenv("TWIN_STATE_DB", MEMORY))

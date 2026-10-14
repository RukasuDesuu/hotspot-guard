"""Parquet log of every sample the plant posts (Gate 1 -> 2, tarefa 1.7).

The gate asks for "log Parquet gerado no backend com todas as amostras": the
dump is what proves, offline, that 3600 consecutive samples arrived with no
gap. It records what came over the wire plus the server receive time, which is
what `twin.link_report` needs to measure loss and temporal drift.

Rows are kept in memory and the whole file is rewritten on each flush. At one
sample per second a 24 h-simulated run is 1440 rows and the Gate run 3600 —
rewriting a few hundred KB is cheaper than the bookkeeping of appending row
groups, and an atomic rename means a crash never leaves a half-written file.
"""

import os
import threading
import time
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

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
        self._columns: dict[str, list[float | int]] = {name: [] for name in SCHEMA.names}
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
    ) -> None:
        row: dict[str, float | int] = {
            "received_at_ns": time.time_ns(),
            "t": t,
            "I_load": I_load,
            "theta_amb": theta_amb,
            "theta_oil_meas": theta_oil_meas,
            "theta_hs_meas": theta_hs_meas,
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
        table = pa.Table.from_pydict(self._columns, schema=SCHEMA)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        pq.write_table(table, tmp)
        os.replace(tmp, self.path)
        self._unflushed = 0


def sample_log_from_env() -> SampleLog | None:
    """Build the log from ``TWIN_SAMPLE_LOG`` (a .parquet path), or None if unset.

    Off by default: the unit tests and a casual ``uvicorn`` run should not
    leave Parquet files behind. The Gate run sets it explicitly.
    """
    path = os.getenv("TWIN_SAMPLE_LOG")
    return SampleLog(Path(path)) if path else None

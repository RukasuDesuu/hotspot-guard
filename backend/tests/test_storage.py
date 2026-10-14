import threading
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from twin.storage import SCHEMA, SampleLog, sample_log_from_env

ROW = {"t": 60.0, "I_load": 0.8, "theta_amb": 25.0, "theta_oil_meas": 68.4, "theta_hs_meas": 84.2}


def test_flushes_every_n_rows_and_on_demand(tmp_path: Path) -> None:
    path = tmp_path / "s.parquet"
    log = SampleLog(path, flush_every=3)
    log.append(**ROW)
    log.append(**ROW)
    assert not path.exists()
    log.append(**ROW)
    assert pq.read_table(path).num_rows == 3
    log.append(**ROW)
    log.flush()
    table = pq.read_table(path)
    assert table.num_rows == 4
    assert table.schema.equals(SCHEMA)
    assert not path.with_suffix(".parquet.tmp").exists()


def test_concurrent_appends_lose_nothing(tmp_path: Path) -> None:
    log = SampleLog(tmp_path / "s.parquet", flush_every=7)

    def worker(base: int) -> None:
        for i in range(250):
            log.append(**{**ROW, "t": float(base * 1000 + i)})

    threads = [threading.Thread(target=worker, args=(k,)) for k in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    log.flush()
    t = pq.read_table(log.path).column("t").to_pylist()
    assert len(t) == len(set(t)) == 1000


def test_rejects_non_positive_flush_every(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        SampleLog(tmp_path / "s.parquet", flush_every=0)


def test_env_toggle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TWIN_SAMPLE_LOG", raising=False)
    assert sample_log_from_env() is None
    monkeypatch.setenv("TWIN_SAMPLE_LOG", str(tmp_path / "x.parquet"))
    log = sample_log_from_env()
    assert log is not None and log.path == tmp_path / "x.parquet"

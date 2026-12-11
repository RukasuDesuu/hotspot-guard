from collections.abc import Iterator

import pytest

import twin.api
from twin.storage import MEMORY, TwinStore


@pytest.fixture(autouse=True)
def fresh_twin_store(monkeypatch: pytest.MonkeyPatch) -> Iterator[TwinStore]:
    # The twin is stateful per session now: without a fresh store, every test
    # posting the same `t` would replay (or conflict with) another test's step.
    store = TwinStore(MEMORY)
    monkeypatch.setattr(twin.api, "store", store)
    # Keep tests isolated from any TWIN_INFLUX_URL set in the developer's shell.
    monkeypatch.setattr(twin.api, "influx_sink", None)
    yield store
    store.close()

#!/usr/bin/env python3
"""Entry point of the system suite (WBS 5.2). The runner itself is `twin.suite_run`.

The plan (§2, §3 "Fase 5") names `suite/run_suite.py`, so that is what this is;
the code lives in `backend/src/twin/suite_run.py` for the same reason the
scenario schema of 5.1 lives in `backend/src/twin/scenario.py` — only `backend/`
is reached by ruff, `mypy --strict` and pytest in CI, and a runner outside them
would be the one unchecked Python in the repository.

Usage, from the repository root and with the backend's environment (the twin
itself is imported, so `fastapi`, `scipy` and `pyyaml` have to be there):

    uv run --project backend python suite/run_suite.py --log run.jsonl
    uv run --project backend python suite/run_suite.py --scenario F-001 --seeds 2
    uv run --project backend python suite/run_suite.py \
        --driver recorded --scenario F-001 --db wokwi/.wokwi/state.db

Also needs a C++ compiler: the plant is the firmware's own, compiled on demand.
Exit code 0 only if every scenario met every metric; 1 if one did not; 2 if the
suite could not be run. Run `--help` for the rest.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend" / "src"))

from twin.suite_run import main  # noqa: E402 - the path above is what makes it importable

if __name__ == "__main__":
    raise SystemExit(main())

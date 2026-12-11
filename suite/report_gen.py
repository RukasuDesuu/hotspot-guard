#!/usr/bin/env python3
"""Entry point of the per-run PDF report (WBS 6.1). The code is `twin.report_gen`.

The plan (§2, §3 "Fase 6") names `suite/report_gen.py`, so that is what this
is; the code lives in `backend/src/twin/report_gen.py` for the same reason the
runner of 5.2 does — only `backend/` is reached by ruff, `mypy --strict` and
pytest in CI, and a generator outside them would be unchecked Python.

Usage, from the repository root and with the backend's environment:

    uv run --project backend python suite/report_gen.py run.jsonl
    uv run --project backend python suite/report_gen.py run.jsonl \\
        --metrics-dir metrics/ --db twin.db --out suite/reports/

Exit code 0 when the report was written, 2 when it could not be. Run `--help`
for the rest.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend" / "src"))

from twin.report_gen import main  # noqa: E402 - the path above is what makes it importable

if __name__ == "__main__":
    raise SystemExit(main())

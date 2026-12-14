"""O `make demo` do Gate 6 e o README que leva até ele (tarefa 6.3).

O README promete comandos; o Makefile os implementa. Os dois envelhecem em
ritmos diferentes — a lição que a revisão do #98 registrou sobre o artigo —, e
um README que manda rodar um alvo que não existe mais é a primeira coisa que
um avaliador externo encontra. Daí estes testes.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

import pytest

_REPO: Final = Path(__file__).resolve().parents[2]
MAKEFILE: Final = (_REPO / "Makefile").read_text(encoding="utf-8")
README: Final = (_REPO / "README.md").read_text(encoding="utf-8")


def _targets() -> set[str]:
    return set(re.findall(r"^([a-z][a-z-]*):", MAKEFILE, flags=re.MULTILINE))


def _body(target: str) -> str:
    """The recipe of one target: its lines until the next one starts."""
    match = re.search(rf"^{target}:.*?$(.*?)(?=^[a-z][a-z-]*:|\Z)", MAKEFILE, re.MULTILINE | re.S)
    assert match is not None, f"no target {target}"
    return match.group(1)


def test_the_makefile_has_the_targets_the_gate_and_the_dod_name() -> None:
    assert {"demo", "setup", "test", "lint", "clean"} <= _targets()
    # `make` alone must list, never run an 11-minute suite by surprise.
    assert ".DEFAULT_GOAL := help" in MAKEFILE


@pytest.mark.parametrize("command", ["make demo", "make demo-quick", "make serve"])
def test_every_make_command_the_readme_promises_exists(command: str) -> None:
    assert command in README, f"README no longer mentions {command}"
    assert command.removeprefix("make ") in _targets()


def test_every_target_the_readme_mentions_anywhere_exists() -> None:
    """Extracted from the README, not a list of three.

    The hand-written list covered `demo`, `demo-quick` and `serve`, so renaming
    `firmware`, `report`, `tools` or `help` broke nothing (review of #117).
    """
    mentioned = set(re.findall(r"`make ([a-z-]+)`", README)) | set(
        re.findall(r"^make ([a-z-]+)", README, re.MULTILINE)
    )
    assert mentioned, "the README stopped naming any target"
    missing = sorted(mentioned - _targets())
    assert not missing, f"README promises targets the Makefile does not have: {missing}"


def test_demo_gives_the_raw_verdict_and_says_what_fails() -> None:
    """The demo does not judge against the baseline — that is a gate PR's call.

    Tolerating a measured failure changes what "a green suite" means in the
    Gate 6 → done, and `CONTRIBUTING.md` wants that in the PR that measures the
    gate (review of #117). So the target prints the two known failures and the
    issue that tracks them *while it runs*, and still shows the real verdict.
    `make suite` is where the ratchet lives.
    """
    demo = _body("demo")
    assert "--known-failures" not in demo
    assert "#94" in demo and "F-001" in demo and "F-005" in demo
    # Exit 1 is the expected verdict today and must not fail the target; exit 2
    # ("the run did not happen") still must.
    assert "[ $$? -eq 1 ]" in demo


def test_demo_produces_the_report_of_the_run_it_just_made() -> None:
    demo = _body("demo")
    assert "run_suite.py" in demo and "report_gen.py" in demo
    assert "--metrics-dir" in demo, "sem métricas o relatório sai sem ROC nem atraso"


def test_suite_target_is_the_regression_ratchet() -> None:
    """The baseline has to be reachable from the Makefile, and `demo` is not it."""
    suite = _body("suite")
    assert "--known-failures suite/known-failures.yaml" in suite
    assert "mkdir -p" in suite, "a fresh clone has no .demo/ to write the log into"


def test_the_readme_does_not_claim_a_gate_nobody_measured() -> None:
    """Measuring a gate is a PR of its own (CONTRIBUTING.md)."""
    status = README.split("Documentação completa", 1)[0]
    assert "Gate 3 → 4" in status
    assert "Gate 4 → 5 e o Gate 5 → 6 ainda" in status

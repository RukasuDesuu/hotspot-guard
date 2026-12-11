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


def test_demo_judges_the_run_against_the_baseline_and_not_against_nothing() -> None:
    """Without `--known-failures` the demo of a correct checkout exits 1 today.

    The suite fails in two measured criteria open on the #94 (F-001's median
    delay, F-005 never alarming), so a `make demo` that judged against
    "nothing failed" would tell an external evaluator the repository is broken.
    """
    demo = _body("demo")
    assert "--known-failures suite/known-failures.yaml" in demo
    # And it has to say so while it runs, not only in the README.
    assert "known-failures.yaml" in demo and "#94" in demo


def test_demo_produces_the_report_of_the_run_it_just_made() -> None:
    demo = _body("demo")
    assert "run_suite.py" in demo and "report_gen.py" in demo
    assert "--metrics-dir" in demo, "sem métricas o relatório sai sem ROC nem atraso"


def test_suite_target_keeps_the_unbaselined_verdict_available() -> None:
    """The ratchet must not be the only way to run the suite."""
    assert "--known-failures" not in _body("suite")


def test_the_readme_does_not_claim_a_gate_nobody_measured() -> None:
    """Measuring a gate is a PR of its own (CONTRIBUTING.md)."""
    status = README.split("Documentação completa", 1)[0]
    assert "Gate 3 → 4" in status
    assert "Gate 4 → 5 e o Gate 5 → 6 ainda" in status

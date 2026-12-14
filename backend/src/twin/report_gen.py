"""Self-contained PDF report of one suite run (WBS 6.1, entregável da spec §10).

Reads what a run left behind and renders it; it simulates nothing and judges
nothing. The inputs are the structured JSONL log of `twin.suite_run`, the
figures of `twin.metrics` (5.3) and, optionally, a twin store to read the
active parameters and the accumulated life from. Everything the report states
is traceable to one of those three plus the commit hash, and a number no input
carries is printed as absent with the reason, the rule `twin.criteria` and
`twin.metrics` already follow.

Three things this report deliberately does **not** do:

* **It does not pronounce on a gate.** It prints the AUC per scenario and the
  Gate 5 → 6 bar beside it, but the verdict on a gate is measured in a PR of
  its own (`CONTRIBUTING.md`); a report that declared a gate passed would be a
  second, unreviewed rule for the same question — the defect #79 already
  records once.
* **It does not re-derive the verdict.** `passed` per criterion is copied from
  the log, where `twin.criteria` wrote it. Recomputing it here would put two
  implementations of spec §9 in the repository.
* **It does not invent the identification.** A suite run activates the
  nameplate with zero covariance (`suite_run.activate_nominal_fit`), so there
  are no fitted parameters and no intervals to report from it. With `--db` the
  report reads a real session's active model and its 95 % intervals; without
  one it says so, instead of printing the nameplate as if it had been fitted.

Usage, from the repository root and with the backend's environment::

    uv run --project backend python suite/report_gen.py run.jsonl \\
        --metrics-dir metrics/ --out suite/reports/

The output name carries the commit and the run's end, so two runs of the same
checkout do not overwrite each other, and `GET /report/latest` serves the
newest file of the directory.
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import os
import sqlite3
import subprocess
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from typing import Any, Final

from twin.model import NOMINAL, TwinParams
from twin.storage import SessionModel, TwinStore

_REPO: Final = Path(__file__).resolve().parents[3]

# The Gate 5 -> 6 bar of plano §3, printed beside the measured AUC. Not a
# verdict (see the module docstring), a reference line.
GATE_5_6_AUC: Final = 0.95
GATE_5_6_SCENARIOS: Final = ("F-001", "F-002", "F-003", "F-004")

LIFE_PNG: Final = "life.png"
# Same as `twin.metrics.PNG_DPI`: the figures of this report go into the
# article's figure folder, which asks for 300 dpi.
PNG_DPI: Final = 300

# What the four fitted parameters are called and in which unit they are shown.
# SI in the code, converted only here, which is the rule of the plan's table.
_PARAM_LABELS: Final = (
    ("tau_o_s", "τ_o", "s"),
    ("tau_w_s", "τ_w", "s"),
    ("dtheta_or_k", "Δθ_or", "K"),
    ("dtheta_hr_k", "Δθ_hr", "K"),
)

_log = logging.getLogger("twin.report")


class ReportError(Exception):
    """The report could not be built: a log that does not parse, no run in it."""


# --- Reading the log ---------------------------------------------------------
#
# The log is a stream of JSON objects whose shapes `twin.suite_run` owns. Here
# they are read defensively and coerced: a report must still come out of a run
# that was killed halfway (the nightly job of 5.5 relies on the lines being
# independent), so every field is optional and a missing one becomes None
# rather than an exception.


def _map(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _seq(value: object) -> Sequence[Any]:
    return value if isinstance(value, Sequence) and not isinstance(value, str | bytes) else ()


def _str(value: object, default: str = "") -> str:
    return value if isinstance(value, str) else default


def _bool(value: object) -> bool:
    return value is True


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _float(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    return float(value) if isinstance(value, int | float) else None


@dataclass(frozen=True, slots=True)
class Criterion:
    """One criterion of spec §9 as the log recorded it, verdict included."""

    kind: str
    passed: bool
    detail: str
    measured: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class ScenarioRun:
    id: str
    name: str
    passed: bool
    seeds_run: int | None
    seeds_required: int | None
    simulated_days: float | None
    wall_s: float | None
    injected_at_s: float | None
    baseline_life_h: float | None
    criteria: tuple[Criterion, ...]
    # life per seed, from the `seeds` array of the scenario event
    life_consumed_h: tuple[float, ...]
    first_alarm_s: tuple[float | None, ...]


@dataclass(frozen=True, slots=True)
class RunLog:
    """One suite run, as its log describes it."""

    path: Path
    driver: str
    scenarios: tuple[ScenarioRun, ...]
    passed: bool | None
    failed: tuple[str, ...]
    simulated_days: float | None
    wall_s: float | None
    seeds_cap: int | None
    base_seed: int | None
    warmup_s: float | None
    metrics: Mapping[str, Any] | None
    metrics_dir: Path | None
    known_failures: Mapping[str, Any] | None
    error: str | None

    @property
    def complete(self) -> bool:
        """Whether the run reached its own verdict line.

        False for a run that was killed or that exited 2; the report then says
        so rather than presenting a partial run as a finished one.
        """
        return self.passed is not None


def _criteria(events: Iterable[Mapping[str, Any]], scenario_id: str) -> tuple[Criterion, ...]:
    return tuple(
        Criterion(
            kind=_str(event.get("kind"), "?"),
            passed=_bool(event.get("passed")),
            detail=_str(event.get("detail")),
            measured=_map(event.get("measured")),
        )
        for event in events
        if _str(event.get("id")) == scenario_id
    )


def read_log(path: Path) -> RunLog:
    """Parse a `run_suite.py --log` file into one `RunLog`.

    A line that is not JSON is a corrupted log, not a partial one, so it fails
    loudly: the alternative is a report that silently drops a scenario.
    """
    events: list[Mapping[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError as error:
                raise ReportError(f"{path}:{number}: not JSON: {error}") from error
            events.append(_map(parsed))

    by_event: dict[str, list[Mapping[str, Any]]] = {}
    for event in events:
        by_event.setdefault(_str(event.get("event")), []).append(event)
    if not by_event.get("scenario") and not by_event.get("suite_error"):
        raise ReportError(f"{path}: no scenario in this log")

    criteria = by_event.get("criterion", [])
    scenarios = tuple(
        ScenarioRun(
            id=_str(event.get("id"), "?"),
            name=_str(event.get("name")),
            passed=_bool(event.get("passed")),
            seeds_run=_int(event.get("seeds_run")),
            seeds_required=_int(event.get("seeds_required")),
            simulated_days=_float(event.get("simulated_days")),
            wall_s=_float(event.get("wall_s")),
            injected_at_s=_float(event.get("injected_at_s")),
            baseline_life_h=_float(event.get("baseline_life_h")),
            criteria=_criteria(criteria, _str(event.get("id"), "?")),
            life_consumed_h=tuple(
                life
                for seed in _seq(event.get("seeds"))
                if (life := _float(_map(seed).get("life_consumed_h"))) is not None
            ),
            first_alarm_s=tuple(
                _float(_map(seed).get("first_alarm_s")) for seed in _seq(event.get("seeds"))
            ),
        )
        for event in by_event.get("scenario", [])
    )

    start = _map(next(iter(by_event.get("suite_start", [])), {}))
    verdict = _map(next(iter(by_event.get("suite", [])), {}))
    metrics_event = _map(next(iter(by_event.get("metrics", [])), {}))
    error_event = _map(next(iter(by_event.get("suite_error", [])), {}))
    directory = _str(metrics_event.get("directory"))
    return RunLog(
        path=path,
        driver=_str(start.get("driver"), "?"),
        scenarios=scenarios,
        passed=_bool(verdict.get("passed")) if verdict else None,
        failed=tuple(_str(value) for value in _seq(verdict.get("failed"))),
        simulated_days=_float(verdict.get("simulated_days")),
        wall_s=_float(verdict.get("wall_s")),
        seeds_cap=_int(start.get("seeds_cap")),
        base_seed=_int(start.get("base_seed")),
        warmup_s=_float(start.get("warmup_s")),
        metrics=metrics_event or None,
        metrics_dir=Path(directory) if directory else None,
        known_failures=_map(next(iter(by_event.get("known_failures", [])), {})) or None,
        error=_str(error_event.get("error")) or None,
    )


# --- The twin's own state ----------------------------------------------------


@dataclass(frozen=True, slots=True)
class TwinSnapshot:
    """The active model of one session, with its intervals and its life."""

    db: Path
    session_id: str
    revision: int
    status: str
    params: TwinParams
    confidence_95: tuple[float, ...] | None
    # Whether the active model carries a non-zero covariance, which is what
    # tells a real fit from the stand-in one. Not the matrix itself: the
    # report never prints it.
    has_covariance: bool
    life_consumed_h: float | None
    t_s: float | None
    rms_k: float | None
    condition_jtj: float | None
    # A candidate that is not the active fit: a trial still running, or one the
    # ±10 % qualification refused. `None` when the latest trial is the active one.
    pending_candidate: str | None

    @property
    def identified(self) -> bool:
        """Whether the **active** parameters came from a fit, not a stand-in.

        The intervals are not enough: the suite's own activation
        (`suite_run.activate_nominal_fit`) writes the nameplate with unit
        intervals and a **zero** covariance through the shipped activation path,
        so a store it touched would otherwise read here as an identified
        transformer. The covariance is what `J^T J` leaves behind, so it is what
        the question turns on.

        The session's `status` is deliberately *not* part of it: opening a
        re-identification sets it to `unidentified` and a rejected candidate to
        `rejected`, both while the previous fit stays active (`twin.storage`),
        so testing it called a real identified twin a stand-in (review of
        #116). The pending or rejected candidate is reported separately.
        """
        return self.confidence_95 is not None and self.has_covariance


def twin_snapshot(db: Path, session_id: str) -> TwinSnapshot:
    """Read the active parameters, intervals and accumulated life of a session.

    Read-only: the report describes a run somebody else recorded, and opening
    the store the normal way created the file on a typo and ran migrations over
    it (review of #116).
    """
    if not Path(db).is_file():
        raise ReportError(f"{db}: no such twin store")
    with TwinStore(db, read_only=True) as store, store.read_snapshot():
        state = store.load(session_id)
        session_model: SessionModel = store.load_model(session_id)
    candidate = session_model.candidate
    active = session_model.active
    covariance = session_model.covariance
    return TwinSnapshot(
        db=db,
        session_id=session_id,
        revision=session_model.revision,
        status=session_model.status,
        params=session_model.params,
        confidence_95=session_model.confidence_95,
        has_covariance=covariance is not None and any(any(row) for row in covariance),
        life_consumed_h=None if state is None else state.life_consumed_s / 3600.0,
        t_s=None if state is None else state.t,
        # From the *active* trial, which is the fit these parameters came from.
        rms_k=None if active is None else active.rms_k,
        condition_jtj=None if active is None else active.condition_jtj,
        pending_candidate=(
            None
            if candidate is None or (active is not None and candidate.trial_id == active.trial_id)
            else f"{candidate.status} (ensaio {candidate.trial_id})"
        ),
    )


# --- Provenance --------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Provenance:
    """What checkout produced the run, so a number in the PDF can be rerun."""

    commit: str | None
    dirty: bool
    generated_at: datetime
    api_version: str


def git_commit(repo: Path = _REPO) -> tuple[str | None, bool]:
    """The commit of `repo` and whether its tree was dirty.

    `None` when this is not a checkout — a report generated from an artifact
    download has a log but no git, and the DoD's traceability is then the log's
    own, which is better than a hash that describes the wrong tree.
    """
    try:
        commit = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        ).stdout.strip()
        status = subprocess.run(
            # `--untracked-files=no`: the run's own log, metrics and reports land
            # inside the checkout, and counting them made every report `-dirty`
            # (review of #116). What the stamp is about is tracked changes.
            ["git", "-C", str(repo), "status", "--porcelain", "--untracked-files=no"],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None, False
    return (commit or None), bool(status)


def _api_version() -> str:
    # Imported here and not at module scope: the report must be generatable
    # from a log alone, and importing the app pulls the whole twin in.
    from twin.api import app

    return str(app.version)


# --- The life figure ---------------------------------------------------------


def life_figure(run: RunLog, directory: Path) -> Path | None:
    """Consumed life per seed against the nominal baseline of each scenario.

    The "curva de vida útil" of spec §10 for a suite run: the aging law is
    integrated per seed by the twin, so what a run carries is one consumed-life
    figure per seed plus the baseline a healthy plant would have spent over the
    same window. Returns None when no scenario in the log reported life, which
    is the case for a run that failed before its first scenario.
    """
    drawn = [s for s in run.scenarios if s.life_consumed_h]
    if not drawn:
        return None
    import matplotlib

    logging.getLogger("matplotlib").setLevel(logging.WARNING)
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    directory.mkdir(parents=True, exist_ok=True)
    figure, axes = plt.subplots(figsize=(6.5, 4.0))
    for index, scenario in enumerate(drawn):
        axes.scatter(
            [index] * len(scenario.life_consumed_h),
            scenario.life_consumed_h,
            s=18,
            alpha=0.6,
            color="tab:blue",
            label="por semente" if index == 0 else "_nolegend_",
        )
        if scenario.baseline_life_h is not None:
            axes.hlines(
                scenario.baseline_life_h,
                index - 0.3,
                index + 0.3,
                color="tab:red",
                linewidth=1.8,
                label="baseline nominal" if index == 0 else "_nolegend_",
            )
    axes.set_xticks(range(len(drawn)))
    axes.set_xticklabels([f"{s.id}\n{len(s.life_consumed_h)} sementes" for s in drawn], fontsize=8)
    axes.set_ylabel("vida consumida na janela (h)")
    axes.set_title("Vida consumida por semente (vermelho: planta nominal)")
    axes.grid(alpha=0.3, axis="y")
    axes.legend(loc="best", fontsize=8)
    figure.tight_layout()
    path = directory / LIFE_PNG
    figure.savefig(path, dpi=PNG_DPI)
    plt.close(figure)
    return path


# --- Rendering ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Report:
    run: RunLog
    twin: TwinSnapshot | None
    provenance: Provenance
    # (file, caption) and not a bare list: a run without the control scenario
    # has no ROC to show but still has the delay figure, so the caption has to
    # travel with the file instead of being matched by position.
    figures: tuple[tuple[Path, str], ...] = field(default_factory=tuple)


_CSS: Final = """
@page {
  size: A4;
  margin: 18mm 16mm 16mm 16mm;
  @bottom-center {
    content: "página " counter(page) " de " counter(pages);
    font: 8pt "DejaVu Sans", sans-serif;
    color: #555;
  }
}
body { font: 9.5pt "DejaVu Sans", sans-serif; color: #111; }
h1 { font-size: 17pt; margin: 0 0 2mm 0; }
h2 { font-size: 11.5pt; margin: 7mm 0 2mm 0; border-bottom: 0.6pt solid #999;
     padding-bottom: 1mm; }
h3 { font-size: 10pt; margin: 4mm 0 1mm 0; }
p, li { line-height: 1.35; }
.sub { color: #555; font-size: 8.5pt; margin: 0 0 4mm 0; }
table { border-collapse: collapse; width: 100%; margin: 2mm 0 3mm 0;
        font-size: 8.5pt; }
th, td { border: 0.4pt solid #bbb; padding: 1.1mm 1.6mm; text-align: left;
         vertical-align: top; }
th { background: #eee; font-weight: bold; }
td.num { text-align: right; font-variant-numeric: tabular-nums; }
.pass { color: #16600f; font-weight: bold; }
.fail { color: #9d1313; font-weight: bold; }
.absent { color: #777; font-style: italic; }
.note { background: #f4f4f4; border-left: 2pt solid #999; padding: 2mm 3mm;
        font-size: 8.5pt; margin: 3mm 0; }
figure { margin: 3mm 0; page-break-inside: avoid; text-align: center; }
/* Capped so two figures share a page instead of each taking one: at 300 dpi
   the PNGs are ~1950 px wide and would otherwise be scaled to the full
   column and pushed apart by `page-break-inside: avoid`. */
figure img { max-width: 100%; max-height: 105mm; }
figcaption { font-size: 8pt; color: #555; margin-top: 1mm; }
code { font-family: "DejaVu Sans Mono", monospace; font-size: 8.5pt; }
"""


def _verdict(passed: bool) -> str:
    return '<span class="pass">PASSOU</span>' if passed else '<span class="fail">REPROVOU</span>'


def _absent(reason: str) -> str:
    return f'<span class="absent">{escape(reason)}</span>'


def _fmt(value: float | None, digits: int = 3, absent: str = "não medido") -> str:
    return _absent(absent) if value is None else f"{value:.{digits}f}"


def _minutes(seconds: float | None) -> str:
    return _absent("—") if seconds is None else f"{seconds / 60:.0f} min"


def _image(path: Path, caption: str) -> str:
    """One figure, inlined as a data URI.

    Inlined and not linked: the PDF is handed to a reader who has neither the
    metrics directory nor the repository, and a relative path would render as a
    blank box there.
    """
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    return (
        f'<figure><img src="data:image/png;base64,{data}" alt="{escape(caption)}">'
        f"<figcaption>{escape(caption)}</figcaption></figure>"
    )


def _params_table(snapshot: TwinSnapshot | None) -> str:
    if snapshot is None:
        return (
            '<p class="note">Sem <code>--db</code>: esta run não traz o modelo ativo. '
            "Uma run da suíte ativa a placa com covariância zero "
            "(<code>suite_run.activate_nominal_fit</code>), então não há parâmetros "
            "identificados nem intervalos nela — eles vêm de uma sessão real, por "
            "<code>GET /twin/state</code> ou pelo SQLite dessa sessão.</p>"
        )
    half = snapshot.confidence_95
    rows = []
    for index, (attribute, label, unit) in enumerate(_PARAM_LABELS):
        value = float(getattr(snapshot.params, attribute))
        nominal = float(getattr(NOMINAL, attribute))
        interval = _absent("sem covariância")
        if half is not None and index < len(half):
            low, high = value - half[index], value + half[index]
            interval = f"± {half[index]:.4g} → [{low:.4g}, {high:.4g}]"
        deviation = 100.0 * (value - nominal) / nominal if nominal else 0.0
        rows.append(
            f"<tr><td>{escape(label)}</td><td class='num'>{value:.4g}</td>"
            f"<td>{escape(unit)}</td><td>{interval}</td>"
            f"<td class='num'>{deviation:+.1f} %</td></tr>"
        )
    status = escape(snapshot.status)
    pending = (
        ""
        if snapshot.pending_candidate is None
        else (
            " Há uma re-identificação mais recente que não está ativa: "
            f"<code>{escape(snapshot.pending_candidate)}</code> — "
            "os parâmetros abaixo são os do ajuste ativo."
        )
    )
    if snapshot.identified:
        origin = "ajuste por mínimos quadrados (spec §7)"
    elif snapshot.confidence_95 is None:
        origin = "placa, sem intervalos — não houve ajuste nesta sessão"
    else:
        origin = (
            "intervalos presentes mas covariância zero — ativação de stand-in "
            "(<code>suite_run.activate_nominal_fit</code>), não um ajuste"
        )
    return (
        f"<p>Sessão <code>{escape(snapshot.session_id)}</code>, revisão {snapshot.revision}, "
        f"qualificação <code>{status}</code>. Origem: {origin}.{pending} "
        f"Fonte: <code>{escape(str(snapshot.db))}</code>.</p>"
        "<table><tr><th>Parâmetro</th><th>Valor</th><th>Unidade</th>"
        "<th>IC 95 % marginal</th><th>vs. placa</th></tr>" + "".join(rows) + "</table>"
        f"<p>RMS do ajuste: {_fmt(snapshot.rms_k, 4, 'não registrado')} K · "
        f"cond(JᵀJ): {_fmt(snapshot.condition_jtj, 4, 'não registrado')} · "
        f"vida acumulada da sessão: {_fmt(snapshot.life_consumed_h, 4, 'sem estado')} h "
        f"em t = {_fmt(snapshot.t_s, 0, 'sem estado')} s.</p>"
    )


def _timeline(scenario: ScenarioRun) -> str:
    """When the fault went in and when each seed first alarmed, in hours of plant time.

    The two numbers the delay criterion is a difference of. Shown as a range
    over the seeds rather than one per seed: a scenario declares up to 100 of
    them, and the per-seed values are in the metrics CSV of 5.3.
    """
    parts = []
    if scenario.injected_at_s is not None:
        parts.append(f"injeção em t = {scenario.injected_at_s / 3600:.1f} h")
    alarms = [t for t in scenario.first_alarm_s if t is not None]
    if alarms:
        span = (
            f"{min(alarms) / 3600:.1f} h"
            if min(alarms) == max(alarms)
            else f"{min(alarms) / 3600:.1f}–{max(alarms) / 3600:.1f} h"
        )
        parts.append(f"1º alarme {span} em {len(alarms)}/{len(scenario.first_alarm_s)} sementes")
    elif scenario.first_alarm_s:
        parts.append("nenhuma semente alarmou")
    if scenario.wall_s is not None:
        parts.append(f"{scenario.wall_s:.0f} s de parede")
    return " · ".join(parts)


def _criteria_table(run: RunLog) -> str:
    rows = []
    for scenario in run.scenarios:
        seeds = (
            f"{scenario.seeds_run}/{scenario.seeds_required}"
            if scenario.seeds_run is not None and scenario.seeds_required is not None
            else "—"
        )
        timeline = _timeline(scenario)
        rows.append(
            f"<tr><th colspan='4'>{escape(scenario.id)} — {escape(scenario.name)} · "
            f"{_verdict(scenario.passed)} · sementes {escape(seeds)} · "
            f"{_fmt(scenario.simulated_days, 2, '—')} dias simulados"
            + (f"<br>{escape(timeline)}" if timeline else "")
            + "</th></tr>"
        )
        for criterion in scenario.criteria:
            measured = ", ".join(
                f"{escape(str(key))}={escape(str(value))}"
                for key, value in criterion.measured.items()
                if value is not None
            )
            rows.append(
                f"<tr><td></td><td>{escape(criterion.kind)}</td>"
                f"<td>{_verdict(criterion.passed)}</td>"
                f"<td>{escape(criterion.detail)}"
                + (f"<br><code>{measured}</code>" if measured else "")
                + "</td></tr>"
            )
    return (
        "<table><tr><th style='width:4mm'></th><th>Critério</th><th>Veredito</th>"
        "<th>Medido (spec §9)</th></tr>" + "".join(rows) + "</table>"
    )


def _metrics_table(run: RunLog) -> str:
    metrics = run.metrics
    if metrics is None:
        return (
            '<p class="note">A run não foi executada com <code>--metrics-dir</code>: '
            "sem atraso, TPR, FPR nem ROC. As métricas da 5.3 são escritas pelo próprio "
            "runner, e este relatório não as recalcula.</p>"
        )
    rows = []
    for entry in _seq(metrics.get("scenarios")):
        scenario = _map(entry)
        identifier = _str(scenario.get("id"), "?")
        auc = _float(scenario.get("auc"))
        gate = ""
        if identifier in GATE_5_6_SCENARIOS and auc is not None:
            gate = " ✓" if auc > GATE_5_6_AUC else " ✗"
        rows.append(
            f"<tr><td>{escape(identifier)}</td>"
            f"<td class='num'>{_minutes(_float(scenario.get('exposure_s')))}</td>"
            f"<td class='num'>{_fmt(_float(scenario.get('auc')), 3, 'não medida')}{gate}</td>"
            f"<td class='num'>{_fmt(_float(scenario.get('auc_unbounded')), 3, '—')}</td>"
            f"<td class='num'>{_fmt(_float(scenario.get('tpr_window')), 2, '—')}</td>"
            f"<td class='num'>{_fmt(_float(scenario.get('fpr_window')), 4, '—')}</td>"
            f"<td class='num'>{_minutes(_float(scenario.get('delay_median_s')))}</td>"
            f"<td class='num'>{_minutes(_float(scenario.get('delay_worst_s')))}</td>"
            f"<td class='num'>{escape(str(_int(scenario.get('positives')) or 0))}+/"
            f"{escape(str(_int(scenario.get('negatives')) or 0))}−<br>"
            f"<code>{escape(_str(scenario.get('negatives_from'), '—'))}</code></td></tr>"
        )
    unmeasured = [_str(value) for value in _seq(metrics.get("unmeasured_auc"))]
    note = _str(metrics.get("note"))
    tail = []
    if unmeasured:
        tail.append(f"AUC não medida em: {escape(', '.join(unmeasured))}.")
    if note:
        tail.append(escape(note))
    return (
        f"<p>Limiar de alarme em operação: h = {_fmt(_float(metrics.get('h')), 1, '—')}, "
        f"sobre {_fmt(_float(metrics.get('nominal_days')), 0, '—')} dias nominais "
        f"({escape(str(_int(metrics.get('nominal_runs')) or 0))} runs de controle).</p>"
        "<table><tr><th>Cenário</th><th>Janela</th><th>AUC</th><th>AUC s/ prazo</th>"
        "<th>TPR</th><th>FPR</th><th>Atraso mediano</th><th>Pior atraso</th>"
        "<th>Positivos/negativos</th></tr>"
        + "".join(rows)
        + "</table>"
        + (f'<p class="sub">{" ".join(tail)}</p>' if tail else "")
        + f'<p class="note">O ✓/✗ ao lado da AUC compara com a barra do Gate 5 → 6 '
        f"(AUC &gt; {GATE_5_6_AUC:g} em {escape(', '.join(GATE_5_6_SCENARIOS))}). "
        "É uma linha de referência, não o veredito do gate: medir um gate é um PR "
        "próprio (<code>CONTRIBUTING.md</code>).</p>"
    )


def _life_section(run: RunLog) -> str:
    rows = []
    for scenario in run.scenarios:
        if not scenario.life_consumed_h:
            continue
        values = scenario.life_consumed_h
        baseline = scenario.baseline_life_h
        ratio = max(values) / baseline if baseline is not None and baseline > 0.0 else None
        rows.append(
            f"<tr><td>{escape(scenario.id)}</td>"
            f"<td class='num'>{min(values):.4g}</td>"
            f"<td class='num'>{max(values):.4g}</td>"
            f"<td class='num'>{_fmt(baseline, 4, 'sem baseline')}</td>"
            f"<td class='num'>{_fmt(ratio, 2, '—')}</td></tr>"
        )
    if not rows:
        return '<p class="note">Nenhum cenário desta run reportou vida consumida.</p>'
    return (
        "<p>Integral da lei de Arrhenius/Montsinger sobre a janela de cada cenário, "
        "por semente, contra o que a planta nominal gastaria na mesma janela.</p>"
        '<p class="note">A vida é integrada sobre o <em>ponto quente que o twin prediz</em>, '
        "não sobre o medido (<code>twin.api</code>, <code>life.life_increment_s</code>). "
        "Então ela responde ao que o twin enxerga — a carga reportada, e por isso a "
        "sobrecarga da F-005 —, e não a uma falha que só aparece na resposta térmica da "
        "planta: a F-001 gasta exatamente a mesma vida que o controle. Também não depende "
        "do ruído do sensor, o que é por que as sementes de um cenário coincidem.</p>"
        "<table><tr><th>Cenário</th><th>Vida mín. (h)</th><th>Vida máx. (h)</th>"
        "<th>Baseline nominal (h)</th><th>Razão máx./baseline</th></tr>"
        + "".join(rows)
        + "</table>"
    )


def _known_failures_section(run: RunLog) -> str:
    verdict = run.known_failures
    if verdict is None:
        return ""
    tolerated = [_str(v) for v in _seq(verdict.get("tolerated"))]
    regressions = [_str(v) for v in _seq(verdict.get("regressions"))]
    stale = [_str(v) for v in _seq(verdict.get("stale"))]
    items = []
    for label, keys in (
        ("toleradas pelo baseline", tolerated),
        ("regressões (fora do baseline)", regressions),
        ("toleradas que voltaram a passar", stale),
    ):
        if keys:
            items.append(f"<li>{escape(label)}: <code>{escape(', '.join(keys))}</code></li>")
    body = "<ul>" + "".join(items) + "</ul>" if items else "<p>Nada a tolerar.</p>"
    return (
        "<h2>Baseline de falhas conhecidas</h2>"
        f"<p>Comparado com <code>{escape(_str(verdict.get('baseline'), '—'))}</code>: "
        f"{_verdict(_bool(verdict.get('passed')))}.</p>{body}"
    )


def render_html(report: Report) -> str:
    """The report as one self-contained HTML document (the PDF's only source)."""
    run = report.run
    provenance = report.provenance
    commit = provenance.commit or "desconhecido"
    dirty = " (árvore suja)" if provenance.dirty else ""
    header = (
        f"<h1>Relatório de run — gêmeo digital de transformador</h1>"
        f'<p class="sub">Gerado em {provenance.generated_at:%Y-%m-%d %H:%M} UTC · '
        f"commit <code>{escape(commit[:12])}</code>{escape(dirty)} · "
        f"API <code>{escape(provenance.api_version)}</code> · "
        f"log <code>{escape(run.path.name)}</code> · driver "
        f"<code>{escape(run.driver)}</code></p>"
    )
    if run.error is not None:
        summary = (
            f'<p class="note">A run terminou em erro e não chegou a um veredito: '
            f"<code>{escape(run.error)}</code>. O que já havia sido medido está abaixo.</p>"
        )
    elif not run.complete:
        summary = (
            '<p class="note">Este log não tem a linha de veredito da suíte: a run foi '
            "interrompida. Os cenários abaixo são os que terminaram.</p>"
        )
    else:
        summary = (
            f"<p>Veredito da suíte: {_verdict(bool(run.passed))} em "
            f"{len(run.scenarios)} cenários, "
            f"{_fmt(run.simulated_days, 1, '—')} dias simulados em "
            f"{_fmt(run.wall_s, 0, '—')} s de parede."
            + (f" Reprovaram: <code>{escape(', '.join(run.failed))}</code>." if run.failed else "")
            + "</p>"
        )
    figures = "".join(_image(path, caption) for path, caption in report.figures)
    return (
        "<!DOCTYPE html><html lang='pt-BR'><head><meta charset='utf-8'>"
        "<title>Relatório de run — gêmeo digital de transformador</title>"
        f"<style>{_CSS}</style></head><body>"
        f"{header}{summary}"
        "<h2>Parâmetros ativos e intervalos de confiança</h2>"
        f"{_params_table(report.twin)}"
        "<h2>Cenários e critérios (spec §9)</h2>"
        f"{_criteria_table(run)}"
        f"{_known_failures_section(run)}"
        "<h2>Métricas do detector (ROC, TPR, FPR, atraso)</h2>"
        f"{_metrics_table(run)}"
        "<h2>Vida útil consumida</h2>"
        f"{_life_section(run)}"
        + ("<h2>Figuras</h2>" + figures if figures else "")
        + "<h2>Reprodução</h2>"
        "<p>Semente base <code>"
        f"{escape(str(run.base_seed) if run.base_seed is not None else '—')}</code>, "
        f"aquecimento {_fmt(run.warmup_s, 0, '—')} s, "
        "limite de sementes <code>"
        f"{escape(str(run.seeds_cap) if run.seeds_cap is not None else 'nenhum')}</code>. "
        f"Commit <code>{escape(commit)}</code>.</p>"
        "</body></html>"
    )


def write_pdf(html: str, out: Path) -> Path:
    """Render the HTML to `out` with weasyprint."""
    # weasyprint subsets the fonts through fontTools, which logs ~40 INFO lines
    # per render; configure_logging() sends those to the JSON stream the suite
    # and the backend share, where they would bury the run's own events. The
    # same reason `twin.metrics` quiets matplotlib's font scan.
    for name in ("fontTools", "fontTools.subset", "fontTools.ttLib", "weasyprint"):
        logging.getLogger(name).setLevel(logging.WARNING)
    try:
        # weasyprint ships no type stubs; the one call used here is typed by
        # hand at the boundary rather than with a stub package.
        from weasyprint import HTML  # type: ignore[import-untyped]
    except (ImportError, OSError) as error:  # pragma: no cover - environment
        # weasyprint loads pango through ctypes at import time, so a machine
        # without it raises OSError here and not ImportError.
        raise ReportError(f"weasyprint não disponível: {error}") from error
    out.parent.mkdir(parents=True, exist_ok=True)
    # Into a neighbour and then renamed: `GET /report/latest` serves whatever is
    # newest in the directory, and weasyprint writing straight to the final name
    # let a request read a half-rendered PDF (review of #116).
    # base_url anchors nothing today (every image is a data URI), but it keeps
    # a future relative asset resolving beside the output instead of the cwd.
    partial = out.with_name(f".{out.name}.partial")
    try:
        HTML(string=html, base_url=str(out.parent)).write_pdf(target=str(partial))
        os.replace(partial, out)
    finally:
        partial.unlink(missing_ok=True)
    return out


def default_name(provenance: Provenance, suffix: str = ".pdf") -> str:
    """`report-<commit>-<timestamp>.pdf`, unique per checkout and per run."""
    commit = (provenance.commit or "nocommit")[:12]
    dirty = "-dirty" if provenance.dirty else ""
    return f"report-{commit}{dirty}-{provenance.generated_at:%Y%m%dT%H%M%SZ}{suffix}"


def provenance() -> Provenance:
    """The checkout and the moment this report describes.

    Built once per report and threaded through: the timestamp in the file's
    name and the one printed in the PDF are the same reading, and `git` is
    asked once instead of once per caller.
    """
    commit, dirty = git_commit()
    return Provenance(
        commit=commit, dirty=dirty, generated_at=datetime.now(UTC), api_version=_api_version()
    )


def build(
    log: Path,
    *,
    out: Path,
    metrics_dir: Path | None = None,
    db: Path | None = None,
    session_id: str = "default",
    html_too: bool = False,
    stamp: Provenance | None = None,
) -> list[Path]:
    """Build the report for one run; return the files written, PDF first."""
    run = read_log(log)
    directory = metrics_dir if metrics_dir is not None else run.metrics_dir
    figures: list[tuple[Path, str]] = []
    if directory is not None:
        from twin.metrics import DELAY_PNG, ROC_PNG

        # Only the figures *this* run wrote: the files are named after nothing
        # and a directory reused between runs made a report embed the previous
        # run's ROC (review of #116). `run.metrics` is what the log's `metrics`
        # event listed; a run without that event gets no figures.
        produced = {_str(name) for name in _seq((run.metrics or {}).get("files")) if _str(name)}
        figures = [
            (path, caption)
            for name, caption in (
                (ROC_PNG, "ROC do CUSUM por cenário, com o ponto de operação em h"),
                (DELAY_PNG, "Atraso até `warning` por semente, contra o prazo da spec §9"),
            )
            if name in produced and (path := directory / name).is_file()
        ]
        if not figures:
            _log.warning("no 5.3 figures of this run in %s", directory)
    snapshot = None if db is None else twin_snapshot(db, session_id)
    stamp = provenance() if stamp is None else stamp
    # The life figure goes beside the other two when there is a metrics
    # directory, and beside the PDF otherwise: it is produced here, so it has
    # to land somewhere a reader can find again.
    life = life_figure(run, directory if directory is not None else out.parent)
    if life is not None:
        figures.append((life, "Vida consumida por semente contra a baseline nominal"))
    report = Report(run=run, twin=snapshot, provenance=stamp, figures=tuple(figures))
    html = render_html(report)
    written = [write_pdf(html, out)]
    if html_too:
        html_path = out.with_suffix(".html")
        html_path.write_text(html, encoding="utf-8")
        written.append(html_path)
    return written


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="report_gen.py",
        description="Build the per-run PDF report of WBS 6.1 from a suite run's log.",
    )
    parser.add_argument("log", type=Path, help="structured log written by run_suite.py --log")
    parser.add_argument(
        "--out",
        type=Path,
        default=_REPO / "suite" / "reports",
        help=(
            "output file, or a directory to name the file in "
            "(default: suite/reports/, already in .gitignore)"
        ),
    )
    parser.add_argument(
        "--metrics-dir",
        type=Path,
        help="directory of the 5.3 CSV/PNG (default: the one the log recorded)",
    )
    parser.add_argument(
        "--db",
        type=Path,
        help="twin store to read the active parameters, intervals and life from",
    )
    parser.add_argument(
        "--session",
        default="default",
        help="session of --db (default: default)",
    )
    parser.add_argument(
        "--html", action="store_true", help="also write the HTML the PDF was rendered from"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        stamp = provenance()
        out = args.out
        if out.is_dir() or out.suffix == "":
            out = out / default_name(stamp)
        written = build(
            args.log,
            out=out,
            metrics_dir=args.metrics_dir,
            db=args.db,
            session_id=args.session,
            html_too=args.html,
            stamp=stamp,
        )
    except (ReportError, OSError, sqlite3.Error, ValueError, KeyError) as error:
        # Not only `ReportError`: a missing log, a `--db` that is not a store, a
        # broken matplotlib — all of them are "the report could not be built",
        # which is the documented exit code 2 and not a traceback (review of #116).
        print(f"report_gen: {error}", file=sys.stderr)
        return 2
    for path in written:
        print(path)
    return 0


if __name__ == "__main__":  # pragma: no cover - module entry point
    raise SystemExit(main())

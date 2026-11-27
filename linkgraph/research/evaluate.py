"""Walk-forward evaluation of one variant, the variant log, and the primary comparison, E5 against E2 (RESEARCH.md).

An evaluation runs the same universe, target, controls and costs whatever the relationship data, baseline or ablation:
at each monthly formation it scores every security, takes the rank IC of the score with the target and the incremental
rank IC after the benchmark's score (if any) and the controls, and holds the long-short portfolio on the score. Models
are refitted at each formation on the training periods that have exited by then (`spec.TRAIN` only), so nothing is
fitted on a later label. Every evaluation appends one JSON line to a log the caller names, and refuses to run
without one; the line says what was run and what came of it, and Holm's adjustment counts the variants in it.

Choices where RESEARCH.md is silent:
- The primary test uses one side of S, `customers` by default (the firm's customers' returns predicting its own, the
  customer momentum of Cohen and Frazzini 2008). The side is an argument and is logged; the owner should fix it before
  the freeze.
- The incremental IC's sample is the universe firms with both the candidate's and the benchmark's score and every
  control, which is how the Power section counts firms: "at least one linked neighbour in both E2 and E5". It leaves
  out the firms only extracted links reach, where extraction adds coverage; the owner should confirm it too.
- Holm's count is the number of distinct variants in the log: an identical rerun is the same variant, not a new test.
  Every variant counts, the primary comparison and synthetic runs included, so a log should hold one study.
- The stopping rule is applied as written: go needs the test to pass, a base-cost net Sharpe of at least 0.5 and a
  positive mean net return under adverse costs; inconclusive is a positive mean that fails the test; anything else,
  a passed test with too low a Sharpe included, is no-go. Then the Power rule: where the median month has fewer than
  POWER_MINIMUM_FIRMS firms with a neighbour in both E2 and E5, the outcome is inconclusive whatever the stopping rule
  gave. Both outcomes are reported."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Sequence

import numpy as np

from ..core.errors import LinkgraphError
from . import stats
from .baselines import BASELINES, fit_relation_model, own_momentum, sector_momentum, zero
from .calendar import HoldingPeriod, holding_periods
from .features import ADJUSTMENTS, LinkWeight, controls, target, universe
from .periods import delayed, in_training, require_periods_allowed
from .portfolio import Performance, backtest
from .relations import EXPERIMENTS, Study, neighbour_signals, resolved_parameter
from .spec import GO_NET_SHARPE, HORIZON_DAYS, LOOKBACK_DAYS

POWER_MINIMUM_FIRMS = 100           # RESEARCH.md, Power
MINIMUM_TRAINING_PERIODS = 12
NON_GRAPH_ABLATIONS = ("none", "execution_delay")
SYNTHETIC_STATEMENT = "Synthetic data, made up to test the code: not a research result."
SURVIVORSHIP_STATEMENT = ("The panel is not survivorship-free: delisted securities are missing, so the ICs and the "
                          "portfolio returns may be biased.")


@dataclass(frozen=True)
class Variant:
    """What one evaluation runs. `score` picks one of the baseline's scores (B3 and B4: customers or suppliers); None
    takes the first. `weights` names the link weight, `equal` unless B4. `ablation_parameter` None takes the
    ablation's default."""
    experiment: str = "E3"
    baseline: str = "B3"
    score: str | None = None
    horizon: int = HORIZON_DAYS
    lookback: int = LOOKBACK_DAYS
    adjust: str = "market"
    weights: str = "equal"
    ablation: str = "none"
    ablation_parameter: float | None = None
    ridge: float = 0.0

    def resolved(self) -> Variant:
        """The variant with its defaults filled in, as it is logged.

        Raises:
            LinkgraphError: a field is unknown or out of range, or the fields do not fit together.
        """
        if self.experiment not in EXPERIMENTS:
            raise LinkgraphError(f"evaluate: experiment must be one of {EXPERIMENTS}, not {self.experiment!r}")
        if self.baseline not in BASELINES:
            raise LinkgraphError(f"evaluate: baseline must be one of {tuple(BASELINES)}, not {self.baseline!r}")
        score = self.score or BASELINES[self.baseline][0]
        if score not in BASELINES[self.baseline]:
            raise LinkgraphError(f"evaluate: {self.baseline} scores {BASELINES[self.baseline]}, not {score!r}")
        if self.adjust not in ADJUSTMENTS or self.horizon < 1 or self.lookback < 1 or self.ridge < 0:
            raise LinkgraphError(f"evaluate: bad adjust, horizon, lookback or ridge in {self}")
        if (self.baseline == "B4") == (self.weights == "equal"):
            raise LinkgraphError("evaluate: B4, and only B4, names a weight other than equal")
        if self.baseline in ("B0", "B1", "B2") and self.ablation not in NON_GRAPH_ABLATIONS:
            raise LinkgraphError(f"evaluate: {self.baseline} reads no graph, so it takes no {self.ablation} ablation")
        return replace(self, score=score, ablation_parameter=resolved_parameter(self.ablation, self.ablation_parameter))


@dataclass(frozen=True)
class Evaluation:
    """One variant's monthly ICs, their tests and its portfolio, one value per holding period."""
    variant: Variant
    benchmark: Variant | None
    periods: tuple[HoldingPeriod, ...]
    formations: tuple[date, ...]
    last_exit: date
    rank_ic: np.ndarray
    incremental_ic: np.ndarray
    firms: np.ndarray                   # universe firms with the score and a target
    firms_incremental: np.ndarray       # firms in the incremental IC's regression
    firms_both: np.ndarray              # universe firms with the score and the benchmark's; without one, the score
    rank_ic_test: stats.MeanTest
    incremental_test: stats.MeanTest
    base: Performance
    adverse: Performance
    source: str
    survivorship_free: bool
    synthetic: bool
    statements: tuple[str, ...]


def _log_path(log: str | Path | None) -> Path:
    if log is None or not str(log).strip():
        raise LinkgraphError("evaluate: every evaluation is logged; name the variant log file")
    return Path(log)


def _clean(value):
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {key: _clean(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(item) for item in value]
    if isinstance(value, (np.floating, np.integer, np.bool_)):
        return _clean(value.item())
    if isinstance(value, date):
        return value.isoformat()
    return value


def _summary(performance: Performance) -> dict:
    return {"net_sharpe": performance.net_sharpe, "mean_net": performance.mean_net,
            "mean_gross": float(np.mean(performance.gross)), "mean_turnover": performance.mean_turnover,
            "periods_traded": int(performance.traded.sum())}


def _log_line(evaluation: Evaluation, *, spreads: str, start: date | None, end: date | None) -> dict:
    """The record an evaluation appends: what was run, and the result."""
    panel_days = {"first_formation": evaluation.formations[0], "last_exit": evaluation.last_exit,
                  "periods": len(evaluation.periods), "requested_start": start, "requested_end": end}
    run = {"variant": asdict(evaluation.variant),
           "benchmark": asdict(evaluation.benchmark) if evaluation.benchmark else None,
           "dates": panel_days, "panel_source": evaluation.source, "survivorship_free": evaluation.survivorship_free,
           "synthetic": evaluation.synthetic, "spreads": spreads}
    firms = evaluation.firms
    result = {"rank_ic": asdict(evaluation.rank_ic_test), "incremental_ic": asdict(evaluation.incremental_test),
              "portfolio": {"base": _summary(evaluation.base), "adverse": _summary(evaluation.adverse)},
              "firms_per_month": {"mean": float(firms.mean()), "min": int(firms.min()), "max": int(firms.max())},
              "statements": list(evaluation.statements)}
    return _clean({"recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "run": run,
                   "result": result})


def read_log(log: str | Path) -> list[dict]:
    path = _log_path(log)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def variant_count(log: str | Path) -> int:
    """The number of distinct variants the log records."""
    return len({json.dumps(record["run"], sort_keys=True) for record in read_log(log)})


def holm_from_log(p_values: Sequence[float], log: str | Path) -> np.ndarray:
    """Holm-adjusted p-values for the secondary tests, counting every variant in the log as a test.

    Raises:
        LinkgraphError: the log records fewer variants than p-values are given.
    """
    return stats.holm(np.asarray(p_values, dtype=float), variant_count(log))


def _neighbour_scores(study: Study, variant: Variant, formation: int, weight: LinkWeight | None):
    return neighbour_signals(study, variant.experiment, formation, lookback=variant.lookback, adjust=variant.adjust,
                             weight=weight if variant.baseline == "B4" else None, ablation=variant.ablation,
                             parameter=variant.ablation_parameter)


def _scores(study: Study, variant: Variant, every: Sequence[HoldingPeriod], periods: Sequence[HoldingPeriod],
            weight: LinkWeight | None, phase_3: bool) -> tuple[list[np.ndarray], list[str]]:
    panel, size, notes = study.panel, len(study.panel.securities), []
    if variant.baseline in ("B0", "B1", "B2"):
        made = {"B0": zero, "B1": own_momentum,
                "B2": lambda p, f: sector_momentum(p, f, lookback=variant.lookback)}[variant.baseline]
        return [made(panel, period.formation) for period in periods], notes
    if variant.baseline in ("B3", "B4"):
        found = [_neighbour_scores(study, variant, period.formation, weight) for period in periods]
        dropped = sum(item.dropped for item in found)
        if dropped:
            notes.append(f"The edge shuffle dropped {dropped} links it could not place without a self-link or a "
                         f"repeat.")
        return [getattr(item.signal, variant.score) for item in found], notes

    signals, eligible = {}, {}

    def signal_at(period: HoldingPeriod):
        if period.formation not in signals:
            signals[period.formation] = _neighbour_scores(study, variant, period.formation, weight).signal
            eligible[period.formation] = universe(panel, period.formation)
        return signals[period.formation]

    pool = [period for period in every if in_training(panel, period)]
    scores, unfitted = [], 0
    for period in periods:
        training = [q for q in pool if q.exit <= period.formation]
        if len(training) < MINIMUM_TRAINING_PERIODS:
            scores.append(np.full(size, np.nan))
            unfitted += 1
            continue
        model = fit_relation_model(panel, training, [signal_at(q) for q in training],
                                   [eligible[q.formation] for q in training], ridge=variant.ridge, phase_3=phase_3)
        scores.append(model.predict(signal_at(period)))
    if unfitted:
        notes.append(f"B5 had fewer than {MINIMUM_TRAINING_PERIODS} exited training periods, so no prediction, at "
                     f"{unfitted} formations.")
    return scores, notes


def _evaluation(study: Study, variant: Variant, *, benchmark: Variant | None, weight: LinkWeight | None,
                spreads: np.ndarray | None, start: date | None, end: date | None, phase_3: bool) -> Evaluation:
    variant = variant.resolved()
    benchmark = benchmark.resolved() if benchmark is not None else None
    uses_weight = [chosen.baseline == "B4" for chosen in (variant, benchmark) if chosen is not None]
    if any(uses_weight) and weight is None:
        raise LinkgraphError("evaluate: B4 needs the caller's link weight function")
    if weight is not None and not any(uses_weight):
        raise LinkgraphError("evaluate: a link weight is used only by B4")
    if benchmark is not None and (benchmark.horizon != variant.horizon or benchmark.ablation == "execution_delay"):
        raise LinkgraphError("evaluate: the benchmark must share the candidate's holding periods")
    panel = study.panel
    every = holding_periods(panel.dates, variant.horizon)
    if variant.ablation == "execution_delay":
        every = delayed(every, int(variant.ablation_parameter), len(panel.dates))
    periods = tuple(p for p in every if (start is None or panel.dates[p.formation] >= start)
                    and (end is None or panel.dates[p.formation] <= end))
    if not periods:
        raise LinkgraphError(f"evaluate: no holding period formed between {start} and {end}")
    require_periods_allowed(panel, periods, phase_3=phase_3)

    candidate, notes = _scores(study, variant, every, periods, weight, phase_3)
    compared, benchmark_notes = (_scores(study, benchmark, every, periods, weight, phase_3) if benchmark
                                 else (None, []))
    size = len(periods)
    rank_ic, incremental = np.full(size, np.nan), np.full(size, np.nan)
    firms, firms_incremental, firms_both = (np.zeros(size, dtype=int) for _ in range(3))
    universes = []
    for k, period in enumerate(periods):
        eligible, outcome = universe(panel, period.formation), target(panel, period)
        made = controls(panel, period.formation)
        universes.append(eligible)
        score = candidate[k]
        rank_ic[k] = stats.rank_ic(score, outcome, eligible)
        firms[k] = int((eligible & np.isfinite(score) & np.isfinite(outcome)).sum())
        columns = [made.reversal, made.momentum, made.volatility, made.log_market_cap, made.amihud]
        if compared is not None:
            columns.insert(0, compared[k])
            firms_both[k] = int((eligible & np.isfinite(score) & np.isfinite(compared[k])).sum())
        else:
            firms_both[k] = int((eligible & np.isfinite(score)).sum())
        incremental[k], firms_incremental[k] = stats.incremental_rank_ic(outcome, score, np.column_stack(columns),
                                                                         made.industry, eligible)
    base, adverse = backtest(panel, periods, candidate, universes, spreads=spreads, phase_3=phase_3)

    statements = []
    if panel.synthetic:
        statements.append(SYNTHETIC_STATEMENT)
    if not panel.survivorship_free:
        statements.append(SURVIVORSHIP_STATEMENT)
    statements += notes + [f"Benchmark: {note}" for note in benchmark_notes]
    return Evaluation(variant, benchmark, periods, tuple(panel.dates[p.formation] for p in periods),
                      panel.dates[periods[-1].exit], rank_ic, incremental, firms, firms_incremental, firms_both,
                      stats.one_sided_test(rank_ic), stats.one_sided_test(incremental), base, adverse, panel.source,
                      panel.survivorship_free, panel.synthetic, tuple(statements))


def evaluate(study: Study, variant: Variant, *, log: str | Path, benchmark: Variant | None = None,
             weight: LinkWeight | None = None, spreads: np.ndarray | None = None, start: date | None = None,
             end: date | None = None, phase_3: bool = False) -> Evaluation:
    """Run one variant over the holding periods formed from `start` to `end` and append its line to the log.

    `benchmark`, if given, is removed in the incremental IC. `weight` is B4's link weight. `spreads` replaces the
    Corwin-Schultz estimates. `phase_3` is passed to the reserved-period guard as it stands.

    Raises:
        LinkgraphError: no log is named, the variant is malformed, or the reserved-period guard refuses the dates.
            Nothing is logged then.
    """
    path = _log_path(log)
    evaluation = _evaluation(study, variant, benchmark=benchmark, weight=weight, spreads=spreads, start=start, end=end,
                             phase_3=phase_3)
    line = _log_line(evaluation, spreads="corwin_schultz" if spreads is None else "caller", start=start, end=end)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line, sort_keys=True, allow_nan=False) + "\n")
    return evaluation


def stopping_rule(test: stats.MeanTest, net_sharpe_base: float, mean_net_adverse: float) -> str:
    """RESEARCH.md's go, inconclusive or no-go."""
    if test.rejects and net_sharpe_base >= GO_NET_SHARPE and mean_net_adverse > 0:
        return "go"
    if test.mean > 0 and not test.rejects:
        return "inconclusive"
    return "no-go"


@dataclass(frozen=True)
class PrimaryResult:
    """The primary comparison, E5 against E2, as RESEARCH.md states it."""
    mean_incremental_ic: float
    standard_error: float               # Newey-West, NEWEY_WEST_LAGS lags
    t: float
    p_value: float                      # one-sided
    passed: bool
    net_sharpe_base: float
    net_sharpe_adverse: float
    mean_net_base: float
    mean_net_adverse: float
    mean_turnover: float
    firms_per_month: tuple[int, ...]            # universe firms with an E5 signal and a target
    firms_both_per_month: tuple[int, ...]       # universe firms with both an E5 and an E2 signal
    underpowered: bool
    rule_outcome: str                   # the stopping rule alone
    outcome: str                        # after the Power rule
    source: str
    survivorship_free: bool
    synthetic: bool
    statements: tuple[str, ...]
    evaluation: Evaluation


def primary_comparison(study: Study, *, log: str | Path, score: str = "customers", spreads: np.ndarray | None = None,
                       start: date | None = None, end: date | None = None, phase_3: bool = False) -> PrimaryResult:
    """E5 against E2 with equal-weighted neighbour momentum (B3) on the primary horizon and lookback: the incremental
    rank IC of E5's signal after E2's and the controls, its one-sided Newey-West test, the portfolio on E5's signal
    under base and adverse costs, and the outcome. One evaluation, so one log line.

    Raises:
        LinkgraphError: no log is named, a store is missing, or the reserved-period guard refuses the dates.
    """
    evaluation = evaluate(study, Variant("E5", "B3", score), log=log, benchmark=Variant("E2", "B3", score),
                          spreads=spreads, start=start, end=end, phase_3=phase_3)
    test = evaluation.incremental_test
    rule = stopping_rule(test, evaluation.base.net_sharpe, evaluation.adverse.mean_net)
    underpowered = float(np.median(evaluation.firms_both)) < POWER_MINIMUM_FIRMS
    statements = list(evaluation.statements)
    if underpowered:
        median = float(np.median(evaluation.firms_both))
        statements.append(f"Underpowered: the median month has {median:g} firms with a "
                          f"neighbour in both E2 and E5, under {POWER_MINIMUM_FIRMS}, so the outcome can only be "
                          f"inconclusive (RESEARCH.md, Power).")
    return PrimaryResult(test.mean, test.standard_error, test.t, test.p_value, test.rejects,
                         evaluation.base.net_sharpe, evaluation.adverse.net_sharpe, evaluation.base.mean_net,
                         evaluation.adverse.mean_net, evaluation.base.mean_turnover,
                         tuple(int(n) for n in evaluation.firms), tuple(int(n) for n in evaluation.firms_both),
                         underpowered, rule, "inconclusive" if underpowered else rule, evaluation.source,
                         evaluation.survivorship_free, evaluation.synthetic, tuple(statements), evaluation)

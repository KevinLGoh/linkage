"""The secondary questions and negative controls of RESEARCH.md, run once each after the primary test.

    python -m linkgraph.research.industry_secondary --db GRAPH --semantic MODEL@PROMPT

Secondary 6 and the shuffle control ran with the primary (`industry_test primary`); this runs the rest on the same graph,
semantic run and Phase 2 period, and writes them to LOG, which must not exist yet. None of them changes the primary
verdict.

Choices where RESEARCH.md is silent, set before any of these ran:
- Holm's family is seven tests: secondaries 1, 2, 3, 5 and 6, and the two horizons of secondary 4. Secondary 6's p comes
  from the primary's log, so it is not computed again.
- Secondary 2 pools Chips with every other industry that holds a corpus firm and has a signal in some month. It fits
  one constant across them, as the primary does, and its error is clustered by formation month, tested against the t
  distribution with one fewer degree of freedom than there are months.
- Secondary 3 weights each customer by the share of revenue its links disclose (`industry_test.exposure_weight`), over
  the customers that disclose one. A firm whose customers disclose none has no signal that month.
- Secondary 4 keeps the lookback and monthly formation and changes only the target's horizon.
- The links-removed control is the primary regression without S. It is reported as the R² of each model on the same
  months; the primary's t on S already tests the difference. The momentum-only control regresses the target on a
  constant and the industry's own momentum alone, with the primary's error and one-sided test."""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable, Mapping, Sequence

import numpy as np

from ..core.errors import LinkgraphError
from . import industry_test as it
from . import spec
from .sources import BenchmarkReturns
from .stats import t_cdf

SECONDARIES = ("supplier signal", "pooled industries", "exposure weights", "horizon 1", "horizon 5",
               "same-industry links kept", "each customer industry once")
FROM_PRIMARY_LOG = "each customer industry once"
EVIDENCE = it.DATA / "phase2-evidence"
PRIMARY_LOG, LOG = EVIDENCE / "phase2_primary.jsonl", EVIDENCE / "phase2_secondary.jsonl"
SECONDARY_6_QUESTION = "secondary: each customer industry once"


@dataclass(frozen=True)
class PooledTest:
    """The slope on S over every industry-month, with the error clustered by month."""
    question: str
    industries: tuple[str, ...]
    rows: int
    months: int
    test: it.SlopeTest
    reads: tuple[str, str] | None


def pooled_test(series: Sequence[it.Series], *, level: float = spec.SIGNIFICANCE) -> tuple[it.SlopeTest, int]:
    """OLS of the target on a constant, S and the controls over the industry-months of every series where all are defined,
    with the error clustered by formation month (factor G / (G - 1) · (n - 1) / (n - k)), one-sided against t with G - 1
    degrees of freedom. Undefined with no more months than regressors."""
    names = ("constant", "signal", *it.CONTROLS)
    rows = [(day, t, s, c) for one in series for day, t, s, c in zip(one.formations, one.target, one.signal, one.controls)]
    target = np.array([r[1] for r in rows], dtype=float)
    design = np.array([[1.0, r[2], *r[3]] for r in rows], dtype=float).reshape(-1, len(names))
    usable = np.isfinite(target) & np.isfinite(design).all(axis=1)
    days = [r[0] for r, keep in zip(rows, usable) if keep]
    y, x = target[usable], design[usable]
    n, k = x.shape
    groups = sorted(set(days))
    g = len(groups)
    if g <= k or np.linalg.matrix_rank(x) < k:
        return it.SlopeTest(n, math.nan, math.nan, math.nan, max(g - 1, 0), math.nan, False), g
    inverse = np.linalg.inv(x.T @ x)
    beta = inverse @ x.T @ y
    scores = x * (y - x @ beta)[:, None]
    index = {day: i for i, day in enumerate(groups)}
    summed = np.zeros((g, k))
    np.add.at(summed, [index[d] for d in days], scores)
    covariance = inverse @ (summed.T @ summed) @ inverse * g / (g - 1) * (n - 1) / (n - k)
    error = math.sqrt(max(covariance[1, 1], 0.0))
    coefficients = dict(zip(names, map(float, beta)))
    if not error > 0:
        return it.SlopeTest(n, float(beta[1]), error, math.nan, g - 1, math.nan, False, coefficients), g
    t = float(beta[1]) / error
    p_value = 1 - t_cdf(t, g - 1)
    return it.SlopeTest(n, float(beta[1]), error, t, g - 1, p_value, p_value < level, coefficients), g


@dataclass(frozen=True)
class Controls:
    """The links-removed and momentum-only negative controls, on the primary's months."""
    months: int
    r_squared_with_graph: float
    r_squared_without_graph: float
    momentum_alone: it.SlopeTest
    r_squared_momentum_alone: float


def _r_squared(target: np.ndarray, design: np.ndarray) -> float:
    beta, *_ = np.linalg.lstsq(design, target, rcond=None)
    residual = target - design @ beta
    total = target - target.mean()
    return float(1 - residual @ residual / (total @ total))


def negative_controls(series: it.Series) -> Controls:
    """The fits of RESEARCH.md's links-removed and momentum-only controls, on the months the primary used."""
    full = np.column_stack([np.ones(len(series.target)), series.signal, series.controls])
    usable = np.isfinite(series.target) & np.isfinite(full).all(axis=1)
    y, x = series.target[usable], full[usable]
    momentum = it.CONTROLS.index("momentum") + 2
    alone = it.slope_test(y, x[:, momentum], np.empty((len(y), 0)))
    alone = it.SlopeTest(alone.months, alone.slope, alone.standard_error, alone.t, alone.degrees_of_freedom, alone.p_value,
                         alone.rejects, {"constant": alone.coefficients.get("constant", math.nan),
                                         "momentum": alone.coefficients.get("signal", math.nan)})
    return Controls(len(y), _r_squared(y, x), _r_squared(y, np.delete(x, 1, axis=1)), alone,
                    _r_squared(y, x[:, [0, momentum]]))


def holm(p_values: Mapping[str, float]) -> dict[str, float]:
    """Holm's step-down adjustment of each p across all of them. An undefined p is left undefined and not counted."""
    defined = sorted(((p, name) for name, p in p_values.items() if math.isfinite(p)))
    m, out, running = len(defined), {name: math.nan for name in p_values}, 0.0
    for rank, (p, name) in enumerate(defined):
        running = max(running, min(1.0, (m - rank) * p))
        out[name] = running
    return out


FirmsLoader = Callable[..., tuple[it.Firms, str]]


def run(benchmark: BenchmarkReturns, load_firms: FirmsLoader, *, synthetic: bool, graph: str, semantic: str | None,
        secondary_6_p: float, period: tuple[date, date] = spec.PRIMARY_PERIOD,
        statements: Sequence[str] = ()) -> tuple[list, dict[str, float]]:
    """Every secondary but 6 and both remaining controls, in RESEARCH.md's order, then Holm's adjustment across the seven.
    `load_firms(role=..., same_industry=..., exposures=...)` gives the firms and the primary industry's label.

    Raises:
        LinkgraphError: the guard refuses the days a test would read.
    """
    common = dict(synthetic=synthetic, graph=graph, semantic=semantic, period=period, statements=tuple(statements))
    customers, label = load_firms()
    results: list = []
    p_values: dict[str, float] = {FROM_PRIMARY_LOG: secondary_6_p}

    def single(name: str, firms: it.Firms, **options) -> None:
        result = it.primary(benchmark, firms, label, question=f"secondary: {name}", **common, **options)
        results.append(result)
        p_values[name] = result.test.p_value

    single("supplier signal", load_firms(role=it.SUPPLIER)[0])

    industries = sorted({customers.industry[f] for month in customers.neighbours for f in month} | {label},
                        key=lambda l: (l != label, l))
    series = [it.primary_series(benchmark, customers, one, period=period) for one in industries]
    series = [s for s in series if np.isfinite(s.signal).any()]
    reads = [it.days_read(benchmark, s) for s in series if s.formations]
    if reads:
        spec.require_days_allowed((min(r[0] for r in reads), max(r[1] for r in reads)), synthetic=synthetic)
    test, months = pooled_test(series)
    results.append(PooledTest("secondary: pooled industries", tuple(s.industry for s in series), test.months, months, test,
                              (min(r[0] for r in reads).isoformat(), max(r[1] for r in reads).isoformat()) if reads else None))
    p_values["pooled industries"] = test.p_value

    single("exposure weights", load_firms(exposures=True)[0], weighting=it.BY_EXPOSURE)
    for horizon in spec.SECONDARY_HORIZONS:
        single(f"horizon {horizon}", customers, horizon=horizon)
    single("same-industry links kept", load_firms(same_industry=True)[0])

    primary_months = it.primary_series(benchmark, customers, label, period=period)
    spec.require_days_allowed(it.days_read(benchmark, primary_months), synthetic=synthetic)
    results.append(negative_controls(primary_months))
    return results, holm(p_values)


def secondary_6_p_value(primary_log: Path) -> float:
    """Secondary 6's one-sided p, from the primary's log.

    Raises:
        LinkgraphError: the log holds no such entry, or more than one.
    """
    found = [record["result"]["test"]["p_value"] for line in primary_log.read_text(encoding="utf-8").splitlines()
             if (record := json.loads(line)).get("kind") == "Result"
             and record["result"].get("question") == SECONDARY_6_QUESTION]
    if len(found) != 1:
        raise LinkgraphError(f"industry secondary: {primary_log} holds {len(found)} entries for secondary 6, not one")
    return math.nan if found[0] is None else float(found[0])


def refuse_a_second_run(log: Path) -> None:
    """Each run is once, so its log must not exist yet.

    Raises:
        LinkgraphError: the log exists.
    """
    if log.exists():
        raise LinkgraphError(f"{log} exists, so this has already run, and it runs once")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, required=True, help="the graph the primary test ran on, opened read-only")
    parser.add_argument("--semantic", metavar="MODEL@PROMPT", help="the semantic check run the primary used")
    args = parser.parse_args(argv)
    try:
        if not spec.FROZEN:
            raise LinkgraphError("RESEARCH.md is not frozen, so no real return may be read")
        refuse_a_second_run(LOG)
        secondary_6 = secondary_6_p_value(PRIMARY_LOG)
        provenance = it._provenance(args.db)
        definitions = it.read_sic_definitions(it.DATA / "french_49_industries_sic.txt")
        benchmark = it.read_french(it.DATA / "french_factors_daily.csv", it.DATA / "french_49_industries_daily.csv")
        formations = [benchmark.dates[row] for row in it.month_ends(benchmark.dates)
                      if spec.PRIMARY_PERIOD[0] <= benchmark.dates[row] <= spec.PRIMARY_PERIOD[1]]

        def load_firms(role: str = it.CUSTOMER, **options) -> tuple[it.Firms, str]:
            return it.real_firms(args.db, args.semantic, formations, definitions, role, **options)

        results, adjusted = run(benchmark, load_firms, synthetic=False, graph=args.db.name, semantic=args.semantic,
                                secondary_6_p=secondary_6)
    except LinkgraphError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for result in results:
        it.log_result(result, LOG, provenance)
    it.log_result(Holm(tuple(adjusted.items())), LOG, provenance)
    for result in results:
        if isinstance(result, Controls):
            print(f"controls: R² with the graph {result.r_squared_with_graph:.4f}, without {result.r_squared_without_graph:.4f}; "
                  f"momentum alone slope {result.momentum_alone.slope:.4f}, t {result.momentum_alone.t:.2f}, "
                  f"R² {result.r_squared_momentum_alone:.4f}")
        else:
            name = result.question.removeprefix("secondary: ")
            print(f"{name}: {result.test.months} rows, slope {result.test.slope:.4f}, t {result.test.t:.2f}, "
                  f"p {result.test.p_value:.4f}, Holm {adjusted[name]:.4f}")
    print(f"each customer industry once (from the primary's log): Holm {adjusted[FROM_PRIMARY_LOG]:.4f}")
    return 0


@dataclass(frozen=True)
class Holm:
    """Holm's adjusted p for each of the seven secondary tests."""
    adjusted: tuple[tuple[str, float], ...]


if __name__ == "__main__":
    sys.exit(main())

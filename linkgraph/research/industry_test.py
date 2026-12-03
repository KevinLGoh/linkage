"""The primary test of RESEARCH.md: does the customer signal of an industry predict its next return beyond its own past?

    python -m linkgraph.research.industry_test coverage --db GRAPH --semantic MODEL@PROMPT [--out FILE]
    python -m linkgraph.research.industry_test primary --db GRAPH --semantic MODEL@PROMPT --log FILE

`coverage` reads the graph, the SIC codes and the returns file's trading dates, and computes nothing from a return, so
it may run before the freeze. `primary` reads the
French industry returns and is refused by `spec.require_days_allowed` until RESEARCH.md is frozen. It runs once.

The unit is one French industry in one month. At each formation, every corpus registrant is placed in its industry by
its SIC code. Its customers are the registrants at the other end of its `supplies_to` links available by the formation
cutoff, from `links_as_of` and the registrant map of `securities.py`. A customer counts once however many links join the
two, and only if its industry is known and differs from the firm's own. The firm's signal is the equal-weighted mean,
over those customers, of the customer's industry return less the market's over the lookback. S of an industry is the mean
over its firms that have a signal. The supplier signal, a secondary question, swaps the two ends.

The primary measure is the slope on S in an ordinary least squares regression over months, for the primary industry, of
the target on a constant, S and the three controls. Its standard error is Newey and West's (Bartlett kernel, NEWEY_WEST_LAGS
lags) with the factor n / (n - k), and the test is one-sided against the t distribution with n - k degrees of freedom.

Choices where RESEARCH.md is silent:
- "Over its customers' industries" is read as over its customers, so two customers in one industry count twice.
- Momentum over months 12 to 2 is the industry's return less the market's from the close of the month-end 12 months
  before formation to the close of the month-end 1 month before.
- Volatility is the standard deviation (ddof 1) of the industry's daily return over the 60 trading days ending at formation.
- A formation whose target period ends after the primary period is left out, so the Phase 2 test never reads 2024.
- A target period ends at the next formation where that comes before the horizon (`calendar.holding_periods`)."""

from __future__ import annotations

import argparse
import glob
import re
import hashlib
import json
import math
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Mapping, Sequence

import numpy as np

from ..core.errors import LinkgraphError
from . import spec
from .calendar import formation_cutoff, holding_periods, month_ends
from .contracts import LINK_STATUSES, Link, links_as_of
from .industries import Industry, industry_of, read_sic_definitions
from .sources import BenchmarkReturns, read_french
from .stats import t_cdf

PRIMARY_SIC = 3674                  # RESEARCH.md, Primary industry: the industry that holds semiconductors
MOMENTUM_MONTHS = (12, 1)           # from the month-end this many months back to this many
VOLATILITY_DAYS = 60
CONTROLS = ("reversal", "momentum", "volatility")

CUSTOMER, SUPPLIER = "customer", "supplier"
BY_CUSTOMER, BY_INDUSTRY = "customers", "industries"    # primary: each customer counts; secondary: each industry once
BY_EXPOSURE = "exposures"                               # secondary 3: each customer weighted by its disclosed share
SHUFFLE_DRAWS, SHUFFLE_SEED = 99, 0                     # RESEARCH.md, Negative controls


@dataclass(frozen=True)
class Firms:
    """Each formation's corpus registrants with a signal: security id to the industries of its customers (or suppliers)."""
    formations: tuple[date, ...]
    industry: Mapping[str, str]                                 # corpus security id to its industry label
    neighbours: tuple[Mapping[str, tuple[str, ...]], ...]       # per formation
    # Per formation, each neighbour's disclosed weight in the order of `neighbours`, NaN where none; only for BY_EXPOSURE.
    weights: tuple[Mapping[str, tuple[float, ...]], ...] | None = None


_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*%")


def exposure_weight(exposure: str | None) -> float | None:
    """The share of revenue an exposure states, in percent, or None. "more than 10% revenue" counts as 10. A text with no
    number, or one that is not a share of revenue or sales, has no weight: a missing exposure is unknown, not zero."""
    if not exposure or not re.search(r"revenue|sales", exposure, re.IGNORECASE):
        return None
    found = _PERCENT.search(exposure)
    return float(found.group(1)) if found and float(found.group(1)) > 0 else None


def neighbour_industries(links_on: Callable[[date], Iterable[Link]], security_of: Callable[[str, date], str | None],
                         industry_of_security: Mapping[str, str], corpus: Iterable[str], formations: Sequence[date],
                         role: str = CUSTOMER, *, same_industry: bool = False, exposures: bool = False) -> Firms:
    """For each formation, the industries of each corpus registrant's customers (`role` CUSTOMER) or suppliers.

    A neighbour without a registrant, without a known industry, or the same registrant is left out, and so is one in the
    firm's own industry unless `same_industry`. Each neighbour counts once. With `exposures`, each neighbour also carries
    the largest weight its links disclose (`exposure_weight`)."""
    if role not in (CUSTOMER, SUPPLIER):
        raise LinkgraphError(f"industry test: role must be {CUSTOMER} or {SUPPLIER}, not {role!r}")
    corpus_industry = {s: industry_of_security[s] for s in corpus if s in industry_of_security}
    out, weights = [], []
    for day in formations:
        found: dict[str, dict[str, float]] = {}
        for link in links_on(day):
            supplier, customer = security_of(link.source, day), security_of(link.target, day)
            firm, other = (supplier, customer) if role == CUSTOMER else (customer, supplier)
            if firm not in corpus_industry or other is None or other == firm:
                continue
            label = industry_of_security.get(other)
            if label is not None and (same_industry or label != corpus_industry[firm]):
                weight = exposure_weight(link.exposure) if exposures else None
                held = found.setdefault(firm, {}).get(other, math.nan)
                found[firm][other] = weight if weight is not None and not weight <= held else held
        ordered = {firm: sorted(others.items(), key=lambda item: (industry_of_security[item[0]], item[0]))
                   for firm, others in found.items()}
        out.append({firm: tuple(industry_of_security[o] for o, _ in pairs) for firm, pairs in ordered.items()})
        weights.append({firm: tuple(w for _, w in pairs) for firm, pairs in ordered.items()})
    return Firms(tuple(formations), corpus_industry, tuple(out), tuple(weights) if exposures else None)


def _compound(returns: np.ndarray) -> float:
    return float(np.prod(1 + returns) - 1) if np.isfinite(returns).all() else math.nan


@dataclass(frozen=True)
class Series:
    """One industry's monthly rows: the formation dates, the target, S and the controls. NaN where not defined."""
    industry: str
    formations: tuple[date, ...]
    target: np.ndarray
    signal: np.ndarray
    controls: np.ndarray                # [months, len(CONTROLS)]
    firms: np.ndarray                   # firms with a signal, per month


def industry_series(benchmark: BenchmarkReturns, firms: Firms, industry: str, *, weighting: str = BY_CUSTOMER,
                    lookback: int = spec.LOOKBACK_DAYS, horizon: int = spec.HORIZON_DAYS) -> Series:
    """The monthly series of `industry`, at every formation `firms` holds that has a full target period. With
    `weighting` BY_INDUSTRY a firm's signal counts each of its customers' industries once, not each customer. With
    BY_EXPOSURE it weights each customer by its disclosed share, over the customers that disclose one; a firm with none
    has no signal.

    Raises:
        LinkgraphError: the industry or a neighbour's industry has no column in the returns, or a formation is not a
            month-end trading day of the returns.
    """
    if weighting not in (BY_CUSTOMER, BY_INDUSTRY, BY_EXPOSURE):
        raise LinkgraphError(f"industry test: weighting must be {BY_CUSTOMER}, {BY_INDUSTRY} or {BY_EXPOSURE}, "
                             f"not {weighting!r}")
    if weighting == BY_EXPOSURE and firms.weights is None:
        raise LinkgraphError("industry test: exposure weights need firms read with their exposures")
    column = {label: i for i, label in enumerate(benchmark.industries)}
    for label in {industry, *(l for month in firms.neighbours for ls in month.values() for l in ls)}:
        if label not in column:
            raise LinkgraphError(f"industry test: no returns for industry {label!r}")
    dates = benchmark.dates
    ends = month_ends(dates)
    end_of = {dates[row]: k for k, row in enumerate(ends)}
    periods = {p.formation: p for p in holding_periods(dates, horizon)}

    def window(column_index: int, first: int, last: int) -> float:
        if first < 0:
            return math.nan
        return (_compound(benchmark.industry[first:last + 1, column_index])
                - _compound(benchmark.market[first:last + 1]))

    rows = []
    own = column[industry]
    for month, (day, neighbours) in enumerate(zip(firms.formations, firms.neighbours)):
        if day not in end_of:
            raise LinkgraphError(f"industry test: {day} is not a month-end trading day of the returns")
        k = end_of[day]
        f = ends[k]
        period = periods.get(f)
        if period is None:
            continue
        target = window(own, period.entry, period.exit)
        lookback_first = f - lookback + 1
        per_firm = []
        for firm, labels in neighbours.items():
            if firms.industry[firm] != industry or not labels:
                continue
            if weighting == BY_EXPOSURE:
                pairs = [(l, w) for l, w in zip(labels, firms.weights[month][firm]) if math.isfinite(w)]
                if pairs:
                    excess = [window(column[l], lookback_first, f) for l, _ in pairs]
                    per_firm.append(float(np.average(excess, weights=[w for _, w in pairs])))
                continue
            labels = sorted(set(labels)) if weighting == BY_INDUSTRY else labels
            per_firm.append(np.mean([window(column[label], lookback_first, f) for label in labels]))
        signal = float(np.mean(per_firm)) if per_firm else math.nan
        reversal = window(own, lookback_first, f)
        back, near = MOMENTUM_MONTHS
        momentum = window(own, ends[k - back] + 1, ends[k - near]) if k - back >= 0 else math.nan
        recent = benchmark.industry[f - VOLATILITY_DAYS + 1:f + 1, own] if f - VOLATILITY_DAYS + 1 >= 0 else np.array([])
        volatility = float(np.std(recent, ddof=1)) if len(recent) == VOLATILITY_DAYS and np.isfinite(recent).all() else math.nan
        rows.append((day, target, signal, (reversal, momentum, volatility), len(per_firm)))
    return Series(industry, tuple(r[0] for r in rows), np.array([r[1] for r in rows], dtype=float),
                  np.array([r[2] for r in rows], dtype=float), np.array([r[3] for r in rows], dtype=float).reshape(-1, len(CONTROLS)),
                  np.array([r[4] for r in rows], dtype=int))


@dataclass(frozen=True)
class SlopeTest:
    """A one-sided test that the slope on S is above zero."""
    months: int
    slope: float
    standard_error: float
    t: float
    degrees_of_freedom: int
    p_value: float
    rejects: bool
    coefficients: dict[str, float] = field(default_factory=dict)


def slope_test(target: np.ndarray, signal: np.ndarray, controls: np.ndarray, *, lags: int = spec.NEWEY_WEST_LAGS,
               level: float = spec.SIGNIFICANCE) -> SlopeTest:
    """OLS of the target on a constant, the signal and the controls over the months where all are defined, with a
    Newey-West standard error. Months with a gap between them are treated as adjacent. Undefined (NaN, no rejection)
    with no more months than regressors, or a design of less than full rank."""
    names = ("constant", "signal", *CONTROLS)
    design = np.column_stack([np.ones(len(target)), signal, controls])
    usable = np.isfinite(target) & np.isfinite(design).all(axis=1)
    y, x = target[usable], design[usable]
    n, k = x.shape
    if n <= k or np.linalg.matrix_rank(x) < k:
        return SlopeTest(n, math.nan, math.nan, math.nan, max(n - k, 0), math.nan, False)
    inverse = np.linalg.inv(x.T @ x)
    beta = inverse @ x.T @ y
    scores = x * (y - x @ beta)[:, None]
    meat = scores.T @ scores
    for lag in range(1, min(lags, n - 1) + 1):
        weight = 1 - lag / (lags + 1)
        cross = scores[lag:].T @ scores[:-lag]
        meat += weight * (cross + cross.T)
    covariance = inverse @ meat @ inverse * n / (n - k)
    error = math.sqrt(max(covariance[1, 1], 0.0))
    if not error > 0:
        return SlopeTest(n, float(beta[1]), error, math.nan, n - k, math.nan, False, dict(zip(names, map(float, beta))))
    t = float(beta[1]) / error
    p_value = 1 - t_cdf(t, n - k)
    return SlopeTest(n, float(beta[1]), error, t, n - k, p_value, p_value < level, dict(zip(names, map(float, beta))))


def verdict(test: SlopeTest) -> str:
    """RESEARCH.md, Stopping rules: go needs the test to pass; a positive slope that fails it is inconclusive."""
    if test.rejects:
        return "go"
    return "inconclusive" if test.slope > 0 else "no-go"


def days_read(benchmark: BenchmarkReturns, series: Series, *, lookback: int = spec.LOOKBACK_DAYS,
              horizon: int = spec.HORIZON_DAYS) -> tuple[date, date]:
    """The first and last trading day the series reads: the earliest of the lookback, momentum and volatility windows of
    its first formation through the target exit of its last."""
    if not series.formations:
        raise LinkgraphError("industry test: the series has no month")
    dates = benchmark.dates
    ends = month_ends(dates)
    first_row = dates.index(series.formations[0])
    k = ends.index(first_row)
    earliest = min(first_row - max(lookback, VOLATILITY_DAYS) + 1,
                   ends[k - MOMENTUM_MONTHS[0]] + 1 if k >= MOMENTUM_MONTHS[0] else first_row)
    exit_of = {p.formation: p.exit for p in holding_periods(dates, horizon)}
    return dates[max(earliest, 0)], dates[exit_of[dates.index(series.formations[-1])]]


def within(series: Series, benchmark: BenchmarkReturns, period: tuple[date, date],
           horizon: int = spec.HORIZON_DAYS) -> Series:
    """The months formed in `period` whose target period also ends in it."""
    exits = {benchmark.dates[p.formation]: benchmark.dates[p.exit] for p in holding_periods(benchmark.dates, horizon)}
    keep = np.array([period[0] <= day <= period[1] and exits[day] <= period[1] for day in series.formations], dtype=bool)
    return Series(series.industry, tuple(d for d, k in zip(series.formations, keep) if k), series.target[keep],
                  series.signal[keep], series.controls[keep], series.firms[keep])


@dataclass(frozen=True)
class Result:
    question: str
    industry: str
    weighting: str
    first_formation: str | None
    last_formation: str | None
    reads: tuple[str, str] | None
    months_in_period: int
    months_with_signal: int
    test: SlopeTest
    verdict: str
    synthetic: bool
    graph: str
    semantic: str | None
    statements: tuple[str, ...]
    horizon: int = spec.HORIZON_DAYS


def primary(benchmark: BenchmarkReturns, firms: Firms, industry: str, *, synthetic: bool, graph: str,
            semantic: str | None, period: tuple[date, date] = spec.PRIMARY_PERIOD, question: str = "primary",
            weighting: str = BY_CUSTOMER, statements: Sequence[str] = (), horizon: int = spec.HORIZON_DAYS,
            phase_3: bool = False) -> Result:
    """The primary test on `period`, refused for real returns until RESEARCH.md is frozen, and on the Phase 3 period
    unless `phase_3` says this is the final test.

    Raises:
        LinkgraphError: the guard refuses the days the test would read.
    """
    series = primary_series(benchmark, firms, industry, period=period, weighting=weighting, horizon=horizon)
    reads = days_read(benchmark, series, horizon=horizon) if series.formations else None
    if reads is not None:
        spec.require_days_allowed(reads, synthetic=synthetic, phase_3=phase_3)
    test = slope_test(series.target, series.signal, series.controls)
    return Result(question, industry, weighting, series.formations[0].isoformat() if series.formations else None,
                  series.formations[-1].isoformat() if series.formations else None,
                  tuple(d.isoformat() for d in reads) if reads else None, len(series.formations),
                  int(np.isfinite(series.signal).sum()), test, verdict(test), synthetic, graph, semantic, tuple(statements),
                  horizon)


def primary_series(benchmark: BenchmarkReturns, firms: Firms, industry: str, *, period: tuple[date, date],
                   weighting: str = BY_CUSTOMER, horizon: int = spec.HORIZON_DAYS) -> Series:
    """The months of `industry` that the test on `period` uses. It reads returns but is not guarded: callers check
    `days_read` of the result before they use it."""
    return within(industry_series(benchmark, firms, industry, weighting=weighting, horizon=horizon), benchmark, period,
                  horizon)


def shuffled(firms: Firms, rng: np.random.Generator) -> Firms:
    """The firms with the linked industries relabelled by one random permutation over the whole sample, so each firm keeps
    its number of links and each month its pattern, but not which industries its customers are in."""
    pool = sorted({label for month in firms.neighbours for labels in month.values() for label in labels})
    relabel = dict(zip(pool, (pool[i] for i in rng.permutation(len(pool)))))
    return Firms(firms.formations, firms.industry,
                 tuple({firm: tuple(sorted(relabel[l] for l in labels)) for firm, labels in month.items()}
                       for month in firms.neighbours))


@dataclass(frozen=True)
class ShuffleControl:
    """The primary test repeated on shuffled industries. `p_value` is the share of draws, counting the observed one,
    whose t is at least the observed t: (1 + at least) / (1 + draws)."""
    draws: int
    seed: int
    observed_t: float
    t_values: tuple[float, ...]
    p_value: float


def shuffle_control(benchmark: BenchmarkReturns, firms: Firms, industry: str, observed: Result, *, synthetic: bool,
                    period: tuple[date, date] = spec.PRIMARY_PERIOD, draws: int = SHUFFLE_DRAWS,
                    seed: int = SHUFFLE_SEED) -> ShuffleControl:
    """The shuffled-industries negative control of RESEARCH.md, with its fixed draws and seed.

    Raises:
        LinkgraphError: the guard refuses the days the tests would read.
    """
    rng = np.random.default_rng(seed)
    t_values = tuple(primary(benchmark, shuffled(firms, rng), industry, synthetic=synthetic, graph=observed.graph,
                             semantic=observed.semantic, period=period, question="shuffle").test.t for _ in range(draws))
    at_least = sum(t >= observed.test.t for t in t_values if math.isfinite(t))
    return ShuffleControl(draws, seed, observed.test.t, t_values, (1 + at_least) / (1 + draws))


def _finite(value):
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: _finite(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite(v) for v in value]
    return value


def log_result(result, log: Path, provenance: Mapping[str, str] | None = None,
               period: tuple[date, date] = spec.PRIMARY_PERIOD) -> None:
    """Append the result to the variant log, as RESEARCH.md asks of every variant tried, with the horizon it used."""
    record = {"recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "kind": type(result).__name__,
              "result": _finite(asdict(result)),
              "spec": {"frozen": spec.FROZEN, "horizon": getattr(result, "horizon", spec.HORIZON_DAYS),
                       "lookback": spec.LOOKBACK_DAYS, "lags": spec.NEWEY_WEST_LAGS, "level": spec.SIGNIFICANCE,
                       "period": [d.isoformat() for d in period]}, "provenance": dict(provenance or {})}
    with log.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, allow_nan=False) + "\n")


# The real data, from the files the project has pinned. Everything below reads the main checkout's annotation data.

DATA = Path(__file__).resolve().parent / "data"


def sic_of_ciks(submissions: Path) -> dict[str, str]:
    """`cik:` id to SIC code, from the saved SEC submission histories."""
    out = {}
    for path in sorted(glob.glob(str(submissions / "CIK*.json"))):
        history = json.loads(Path(path).read_text(encoding="utf-8"))
        if history.get("sic"):
            out[f"cik:{str(history['cik']).zfill(10)}"] = str(history["sic"])
    return out


def real_firms(db: Path, semantic: str | None, formations: Sequence[date], definitions: Sequence[Industry],
               role: str = CUSTOMER, *, same_industry: bool = False, exposures: bool = False) -> tuple[Firms, str]:
    """The firms of the real graph, and the primary industry's label."""
    from . import securities          # imported here: it reads the annotation files on import of the resolver
    from ..annotation import resolve_semis

    store, registrants = securities.load(db)
    industry = {s: label for s, sic in sic_of_ciks(resolve_semis.NAMES / "submissions").items()
                if (label := industry_of(sic, definitions)) is not None}
    corpus = {securities.security_id(cik) for spans in securities.business_intervals(securities.load_master()).values()
              for cik, _, _ in spans}
    primary_label = industry_of(PRIMARY_SIC, definitions)
    if primary_label is None:
        raise LinkgraphError(f"industry test: SIC {PRIMARY_SIC} is in no industry of the definitions")

    def links_on(day: date) -> tuple[Link, ...]:
        return links_as_of(store, formation_cutoff(day), types=("supplies_to",), statuses=LINK_STATUSES, semantic=semantic)

    return (neighbour_industries(links_on, registrants.security_of, industry, corpus, formations, role,
                                 same_industry=same_industry, exposures=exposures), primary_label)


def _coverage(args: argparse.Namespace) -> int:
    definitions = read_sic_definitions(DATA / "french_49_industries_sic.txt")
    # The French calendar's month-ends are dates only. No return is read here.
    calendar = read_french(DATA / "french_factors_daily.csv", DATA / "french_49_industries_daily.csv").dates
    formations = [calendar[row] for row in month_ends(calendar)
                  if spec.PRIMARY_PERIOD[0] <= calendar[row] <= spec.PHASE_3_TEST[1]]
    summary = {}
    for role in (CUSTOMER, SUPPLIER):
        firms, label = real_firms(args.db, args.semantic, formations, definitions, role)
        in_primary = [{f: ls for f, ls in month.items() if firms.industry[f] == label} for month in firms.neighbours]
        months = [{"formation": d.isoformat(), "firms": len(m), "neighbours": sum(len(v) for v in m.values()),
                   "industries": sorted({l for v in m.values() for l in v})} for d, m in zip(formations, in_primary)]
        phase_2 = [m for m in months if m["formation"] <= spec.PRIMARY_PERIOD[1].isoformat()]
        summary[role] = {"primary_industry": label, "corpus_firms_by_industry": _count(firms.industry.values()),
                         "months": len(phase_2), "months_with_signal": sum(m["firms"] > 0 for m in phase_2),
                         "median_firms": float(np.median([m["firms"] for m in phase_2])),
                         "other_industries_with_firms": sorted({firms.industry[f] for month in firms.neighbours for f in month}
                                                               - {label}), "by_month": months}
        print(f"{role}: primary industry {label}; {summary[role]['months_with_signal']} of {len(phase_2)} Phase 2 "
              f"months have a signal; median {summary[role]['median_firms']} firms a month")
    if args.out:
        args.out.write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return 0


def _count(values: Iterable[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for value in values:
        out[value] = out.get(value, 0) + 1
    return dict(sorted(out.items()))


def _provenance(db: Path) -> dict[str, str]:
    """The commit the run is made from and the graph's digest. A tree with changes to tracked files is refused, so the
    commit names the code that ran.

    Raises:
        LinkgraphError: the tree has uncommitted changes to tracked files.
    """
    root = Path(__file__).resolve().parents[2]
    changed = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"],
                             capture_output=True, text=True, check=True).stdout.strip()
    if changed:
        raise LinkgraphError(f"industry test: the tree has uncommitted changes, so no commit names the code:\n{changed}")
    commit = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True,
                            check=True).stdout.strip()
    return {"commit": commit, "graph_sha256": hashlib.sha256(db.read_bytes()).hexdigest(), "graph": str(db.resolve())}


def _primary(args: argparse.Namespace) -> int:
    if not spec.FROZEN:
        print("error: RESEARCH.md is not frozen, so no real return may be read", file=sys.stderr)
        return 1
    definitions = read_sic_definitions(DATA / "french_49_industries_sic.txt")
    benchmark = read_french(DATA / "french_factors_daily.csv", DATA / "french_49_industries_daily.csv")
    formations = [benchmark.dates[row] for row in month_ends(benchmark.dates)
                  if spec.PRIMARY_PERIOD[0] <= benchmark.dates[row] <= spec.PRIMARY_PERIOD[1]]
    firms, label = real_firms(args.db, args.semantic, formations, definitions)
    provenance = _provenance(args.db)
    statements = ("Industries are today's SIC codes from SEC, placed in the French 49 by the library's definitions.",
                  "The semantic check's model is a present-day one and may know what happened after a filing.",
                  "Firm-level customer-signal results for 2017 to 2020 were seen on 1 December 2026, before the freeze.")
    result = primary(benchmark, firms, label, synthetic=False, graph=args.db.name, semantic=args.semantic,
                     statements=statements)
    log_result(result, args.log, provenance)
    test = result.test
    print(f"primary, {label}: {result.months_with_signal} months, slope {test.slope:.4f}, Newey-West error "
          f"{test.standard_error:.4f}, t {test.t:.2f} on {test.degrees_of_freedom} df, one-sided p {test.p_value:.4f}: "
          f"{result.verdict}")
    # Pre-specified and logged with the primary, but never used to change its verdict.
    by_industry = primary(benchmark, firms, label, synthetic=False, graph=args.db.name, semantic=args.semantic,
                          question="secondary: each customer industry once", weighting=BY_INDUSTRY, statements=statements)
    log_result(by_industry, args.log, provenance)
    print(f"secondary, each industry once: slope {by_industry.test.slope:.4f}, t {by_industry.test.t:.2f}, "
          f"one-sided p {by_industry.test.p_value:.4f} before Holm's adjustment")
    control = shuffle_control(benchmark, firms, label, result, synthetic=False)
    log_result(control, args.log, provenance)
    print(f"negative control, shuffled industries: {control.draws} draws, seed {control.seed}, p {control.p_value:.3f}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("coverage", "primary"):
        command = commands.add_parser(name)
        command.add_argument("--db", type=Path, required=True, help="a built graph, opened read-only")
        command.add_argument("--semantic", metavar="MODEL@PROMPT", help="the semantic check run that filters the links")
    commands.choices["coverage"].add_argument("--out", type=Path, help="write the counts as JSON here")
    commands.choices["primary"].add_argument("--log", type=Path, required=True, help="the variant log to append to")
    args = parser.parse_args(argv)
    try:
        return _coverage(args) if args.command == "coverage" else _primary(args)
    except LinkgraphError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

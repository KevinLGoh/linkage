"""The statistics of RESEARCH.md, in numpy: the monthly rank IC, the incremental rank IC, the one-sided Newey-West
t-test of a mean and Holm's adjustment. Every function takes arrays and reads no panel, so none calls
`spec.require_allowed`; whatever computes the arrays from a panel must.

Choices where RESEARCH.md is silent:
- Spearman's correlation is Pearson's on average ranks, so tied values share a rank.
- The incremental rank IC residualises the candidate signal only, on the benchmark signal, the controls and a dummy for
  every industry present (no separate intercept), by least squares; the target stays as it is. A firm missing any of
  them is left out of that month.
- A month needs MINIMUM_FIRMS firms, and for the incremental IC MINIMUM_FIRMS more firms than the regressors' rank.
  Where the residual is negligible beside the candidate, as when the candidate repeats the benchmark, the month's
  incremental IC is undefined (NaN), never a correlation with rounding noise.
- The Newey-West variance carries the factor n / (n - 1), so at 0 lags it is the plain standard error with ddof=1.
- Months with no value are dropped before the test, so the months either side of a gap are treated as adjacent.
- The t-test has n - 1 degrees of freedom, and its p-value comes from the t distribution, computed here through the
  regularised incomplete beta function."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from ..core.errors import LinkgraphError
from .contracts import INDUSTRY_UNKNOWN
from .spec import NEWEY_WEST_LAGS, SIGNIFICANCE

MINIMUM_FIRMS = 10
NEGLIGIBLE_RESIDUAL = 1e-8          # of the norm of the demeaned candidate


def ranks(values: np.ndarray) -> np.ndarray:
    """Ranks from 1, ties given the mean of the ranks they span. The values must all be finite."""
    _, inverse, counts = np.unique(values, return_inverse=True, return_counts=True)
    ends = np.cumsum(counts)
    return (ends - (counts - 1) / 2.0)[inverse.reshape(-1)]


def pearson(x: np.ndarray, y: np.ndarray) -> float:
    """NaN where either series is constant."""
    dx, dy = x - x.mean(), y - y.mean()
    scale = math.sqrt(float(dx @ dx) * float(dy @ dy))
    return float(dx @ dy) / scale if scale > 0 else math.nan


def rank_ic(signal: np.ndarray, target: np.ndarray, eligible: np.ndarray | None = None) -> float:
    """The Spearman correlation of signal and target over the eligible firms with both. NaN with fewer than
    MINIMUM_FIRMS such firms or a constant signal."""
    usable = np.isfinite(signal) & np.isfinite(target)
    if eligible is not None:
        usable &= eligible
    if usable.sum() < MINIMUM_FIRMS:
        return math.nan
    return pearson(ranks(signal[usable]), ranks(target[usable]))


def incremental_rank_ic(target: np.ndarray, candidate: np.ndarray, regressors: np.ndarray, industry: np.ndarray,
                        eligible: np.ndarray | None = None) -> tuple[float, int]:
    """The Spearman correlation of the target with the residual of the candidate signal after a cross-sectional least
    squares regression on `regressors` ([firms, k], the benchmark signal and the controls) and industry dummies.

    Returns the IC and the number of firms used. The IC is NaN where too few firms remain or the residual is
    negligible."""
    regressors = np.asarray(regressors, dtype=float).reshape(len(candidate), -1)
    usable = (np.isfinite(target) & np.isfinite(candidate) & np.isfinite(regressors).all(axis=1)
              & (industry != INDUSTRY_UNKNOWN))
    if eligible is not None:
        usable &= eligible
    firms = int(usable.sum())
    if firms < MINIMUM_FIRMS:
        return math.nan, firms
    codes = industry[usable]
    dummies = (codes[:, None] == np.unique(codes)[None, :]).astype(float)
    design = np.column_stack([regressors[usable], dummies])
    signal = candidate[usable]
    coefficients, _, rank, _ = np.linalg.lstsq(design, signal, rcond=None)
    if firms - rank < MINIMUM_FIRMS:
        return math.nan, firms
    residual = signal - design @ coefficients
    spread = np.linalg.norm(signal - signal.mean())
    if spread == 0 or np.linalg.norm(residual) <= NEGLIGIBLE_RESIDUAL * spread:
        return math.nan, firms
    return pearson(ranks(residual), ranks(target[usable])), firms


def newey_west_error(values: np.ndarray, lags: int = NEWEY_WEST_LAGS) -> float:
    """The Newey-West (Bartlett kernel) standard error of the mean of a series, NaN values dropped. NaN with fewer than
    two values.

    Raises:
        LinkgraphError: `lags` is negative.
    """
    if lags < 0:
        raise LinkgraphError(f"stats: lags cannot be negative: {lags}")
    x = np.asarray(values, dtype=float)
    x = x[np.isfinite(x)]
    n = len(x)
    if n < 2:
        return math.nan
    if x.min() == x.max():
        return 0.0
    e = x - x.mean()
    variance = float(e @ e) / n
    for lag in range(1, min(lags, n - 1) + 1):
        variance += 2 * (1 - lag / (lags + 1)) * float(e[lag:] @ e[:-lag]) / n
    return math.sqrt(max(variance, 0.0) * n / (n - 1) / n)


def _continued_fraction(a: float, b: float, x: float) -> float:
    tiny, qab, qap, qam = 1e-300, a + b, a + 1, a - 1
    c, d = 1.0, 1 - qab * x / qap
    d = 1 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 1000):
        m2 = 2 * m
        even, odd = m * (b - m) * x / ((qam + m2) * (a + m2)), -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        for numerator in (even, odd):
            d = 1 + numerator * d
            d = 1 / (d if abs(d) > tiny else tiny)
            c = 1 + numerator / c
            c = c if abs(c) > tiny else tiny
            h *= d * c
        if abs(d * c - 1) < 1e-15:
            return h
    raise LinkgraphError("stats: the incomplete beta continued fraction did not converge")


def incomplete_beta(a: float, b: float, x: float, complement: float | None = None) -> float:
    """The regularised incomplete beta function I_x(a, b) (Numerical Recipes, section 6.4). `complement` is 1 - x where
    the caller has it more precisely than the subtraction."""
    y = 1 - x if complement is None else complement
    if x <= 0:
        return 0.0
    if y <= 0:
        return 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(y))
    if x < (a + 1) / (a + b + 2):
        return front * _continued_fraction(a, b, x) / a
    return 1 - front * _continued_fraction(b, a, y) / b


def t_cdf(t: float, df: float) -> float:
    """The cumulative distribution function of Student's t with `df` degrees of freedom."""
    if math.isnan(t):
        return math.nan
    if math.isinf(t):
        return 1.0 if t > 0 else 0.0
    tail = 0.5 * incomplete_beta(df / 2, 0.5, df / (df + t * t), t * t / (df + t * t))
    return 1 - tail if t > 0 else tail


@dataclass(frozen=True)
class MeanTest:
    """A one-sided test that a series' mean is above zero."""
    months: int
    mean: float
    standard_error: float
    t: float
    p_value: float
    rejects: bool


def one_sided_test(values: np.ndarray, *, lags: int = NEWEY_WEST_LAGS, level: float = SIGNIFICANCE) -> MeanTest:
    """t = mean / Newey-West standard error, one-sided p-value from t with n - 1 degrees of freedom. With fewer than two
    values or a zero standard error the test is undefined: t and p are NaN and it does not reject."""
    x = np.asarray(values, dtype=float)
    x = x[np.isfinite(x)]
    mean = float(x.mean()) if len(x) else math.nan
    error = newey_west_error(x, lags)
    if not error > 0:
        return MeanTest(len(x), mean, error, math.nan, math.nan, False)
    t = mean / error
    p_value = 1 - t_cdf(t, len(x) - 1)
    return MeanTest(len(x), mean, error, t, p_value, p_value < level)



def holm(p_values: np.ndarray, count: int) -> np.ndarray:
    """Holm's step-down adjusted p-values, in the order given, for `count` tests in all.

    `count` may exceed the p-values given: the tests not given are taken to rank after them, which is the conservative
    case. A NaN p-value is taken as 1.

    Raises:
        LinkgraphError: `count` is smaller than the number of p-values.
    """
    p = np.where(np.isnan(np.asarray(p_values, dtype=float)), 1.0, np.asarray(p_values, dtype=float))
    if count < len(p):
        raise LinkgraphError(f"stats: Holm's count {count} is below the {len(p)} p-values given")
    order = np.argsort(p, kind="stable")
    stepped = np.maximum.accumulate(np.minimum(1.0, (count - np.arange(len(p))) * p[order]))
    adjusted = np.empty(len(p))
    adjusted[order] = stepped
    return adjusted

"""The baselines of PLAN.md, from simplest up, as one score per security at a formation. A higher score predicts a
higher target; NaN means no prediction.

- B0, zero excess return: zero for every security. Its rank IC is undefined, and it takes no portfolio position.
- B1, own momentum: the firm's own 12-1 month return, the momentum control.
- B2, sector momentum: the lookback return of the firm's industry at formation, net of the market's.
- B3, equal-weighted neighbour momentum: `relations.neighbour_signals`, customers and suppliers as two scores.
- B4, exposure-weighted neighbour momentum: the same with a weight per link from a function the caller supplies. A link
  the function weighs None is left out; no weight is ever invented where the exposure text gives none.
- B5, a relation-specific linear model: the target regressed on the customer and the supplier signals as separate
  regressors, by least squares or ridge, pooled over training firm-months. Fitted on `spec.TRAIN` periods only.

Left out: B6 (XGBoost with graph features) needs a dependency that is not installed; B7 and B8 need news features; B9
(a temporal GNN) belongs to Phase 3.

Choices where PLAN.md is silent: B1 is 12-1 momentum rather than the lookback return, which is the reversal control;
B2 uses the signal's lookback; B5 reads a missing signal as zero, so a firm with only customers is predicted from
them, has no prediction with neither, and has an unpenalised intercept."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

import numpy as np

from ..core.errors import LinkgraphError
from .calendar import HoldingPeriod
from .contracts import INDUSTRY_UNKNOWN, Panel
from .features import NeighbourSignal, controls, target, window_return
from .periods import require_periods_allowed, require_training
from .spec import LOOKBACK_DAYS

BASELINES = {"B0": ("zero",), "B1": ("own",), "B2": ("sector",), "B3": ("customers", "suppliers"),
             "B4": ("customers", "suppliers"), "B5": ("model",)}


def zero(panel: Panel, formation: int) -> np.ndarray:
    return np.zeros(len(panel.securities))


def own_momentum(panel: Panel, formation: int) -> np.ndarray:
    return controls(panel, formation).momentum


def sector_momentum(panel: Panel, formation: int, *, lookback: int = LOOKBACK_DAYS) -> np.ndarray:
    """The industry's return over the lookback ending at the formation close, less the market's; NaN where the
    industry is unknown."""
    first = formation - lookback + 1
    market = window_return(panel.market_return, first, formation)
    industry = window_return(panel.industry_return, first, formation) - market
    code = panel.industry[formation]
    known = code != INDUSTRY_UNKNOWN
    return np.where(known, industry[np.where(known, code, 0)], np.nan)


@dataclass(frozen=True)
class RelationModel:
    """B5's fitted coefficients, and what they were fitted on."""
    intercept: float
    customers: float
    suppliers: float
    observations: int               # firm-months
    periods: int
    ridge: float

    def predict(self, signal: NeighbourSignal) -> np.ndarray:
        """The fitted target; NaN for a firm with neither signal."""
        customers, suppliers = np.nan_to_num(signal.customers), np.nan_to_num(signal.suppliers)
        either = ~np.isnan(signal.customers) | ~np.isnan(signal.suppliers)
        return np.where(either, self.intercept + self.customers * customers + self.suppliers * suppliers, np.nan)


def fit_relation_model(panel: Panel, periods: Sequence[HoldingPeriod], signals: Sequence[NeighbourSignal],
                       universes: Sequence[np.ndarray], *, ridge: float = 0.0, phase_3: bool = False) -> RelationModel:
    """B5 fitted on the eligible firms of each period that have a target and at least one signal. The ridge penalty
    applies to the two slopes, not the intercept.

    Raises:
        LinkgraphError: a period lies outside `spec.TRAIN`, the reserved-period guard refuses one, the ridge is
            negative, or no firm-month is usable.
    """
    require_training(panel, periods)
    require_periods_allowed(panel, periods, phase_3=phase_3)
    if ridge < 0 or not math.isfinite(ridge):
        raise LinkgraphError(f"baselines: the ridge penalty must be finite and at least 0, not {ridge}")
    rows, outcomes = [], []
    for period, signal, eligible in zip(periods, signals, universes, strict=True):
        outcome = target(panel, period)
        either = ~np.isnan(signal.customers) | ~np.isnan(signal.suppliers)
        usable = eligible & either & np.isfinite(outcome)
        rows.append(np.column_stack([np.ones(usable.sum()), np.nan_to_num(signal.customers[usable]),
                                     np.nan_to_num(signal.suppliers[usable])]))
        outcomes.append(outcome[usable])
    design, y = np.vstack(rows) if rows else np.empty((0, 3)), np.concatenate(outcomes) if outcomes else np.empty(0)
    if not len(y):
        raise LinkgraphError("baselines: no firm-month to fit B5 on")
    penalty = ridge * np.diag([0.0, 1.0, 1.0])
    coefficients = np.linalg.lstsq(design.T @ design + penalty, design.T @ y, rcond=None)[0]
    return RelationModel(*(float(c) for c in coefficients), observations=len(y), periods=len(periods), ridge=ridge)

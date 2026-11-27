"""The paper-trading ledger (PLAN.md, Success measures, Gate 3: paper trading with its period and criteria set before it
starts, and results consistent with the backtest).

A JSON Lines file, written only by appending. Each entry holds the SHA-256 of the line before it, so editing, deleting or
reordering an entry breaks the chain. A head file beside the ledger holds the last entry's digest, so entries cut from
the end are seen too, unless the head file was rewritten to match: only a copy of the head kept elsewhere shows that,
and every append returns it.

- The criteria entry comes first and only first: the period length, the measures and their thresholds, the manifest's
  digest, and the backtest they are compared with, read from the manifest's Phase 3 result line. It cannot be changed;
  new criteria are a new ledger.
- A decision entry holds one formation's target weights, long and short, scored by the frozen pipeline from data
  through the formation close, and the time it was recorded. It is refused unless the manifest verifies against the
  study at that moment, and unless it is recorded after the formation close and before the next session's open.
- An outcome entry holds the realised returns of an earlier decision's positions once its holding period has ended.
- `report` compares the outcomes with the backtest by the first entry's criteria, and writes nothing.

Choices where the plan is silent:
- Paper trading starts only after the manifest's final test: that run is the backtest the paper results are held to.
- A decision scores the formation with the same function `evaluate` uses (its private `_scores`), on a panel that ends
  at the formation close, padded with one empty day so that close counts as a month end.
  Its holding period is the one `holding_periods` later gives on the outcome's panel, so a formation that turns out
  not to be the last trading day of its month gets no outcome.
- `next_session_open` skips weekends but not exchange holidays, so near a holiday the deadline is earlier than the
  real open, never later.
- A held security without a holding return in the outcome's panel leaves its leg, and the rest of the leg keeps its
  value weights, as the backtest leaves such a security out before weighting. The quintile cut is not redrawn.
- Costs are the backtest's: Corwin-Schultz spreads at the formation and exit closes, base and adverse cases.
- Each measure compares the mean of the paper periods with the backtest's mean. A measure passes when the paper mean is
  at least the backtest mean less `z` standard errors of a mean of that many periods, and with `two_sided` also at
  most that much above it. The standard deviation of net returns comes from the logged mean and Sharpe ratio; that of
  the rank IC is the logged Newey-West standard error times the square root of its months.
- A real ledger reads the system clock. A clock passed in, as tests do, is accepted only for a synthetic ledger, and no
  entry may be recorded earlier than the one before it."""

from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Callable

import numpy as np

from ..core.errors import LinkgraphError
from ..research import spec, stats
from ..research.calendar import HoldingPeriod, formation_cutoff, holding_periods
from ..research.contracts import INDUSTRY_UNKNOWN, Panel
from ..research.evaluate import Variant, _scores
from ..research.features import target, universe
from ..research.portfolio import (ADVERSE, BASE, PERIODS_PER_YEAR, filled, holding_return, leg_weights, performance,
                                  spread_estimate)
from ..research.relations import Study
from ..store.temporal import next_session_open
from .manifest import phase_3_result, verify_manifest
from .records import canonical, digest_of, parse_stamp, sha256, stamp, utc_now

GENESIS = "0" * 64
KINDS = ("criteria", "decision", "outcome")
STATISTICS = ("mean_net_base", "mean_rank_ic")
CONSISTENT, NOT_CONSISTENT, TOO_FEW = "consistent", "not consistent", "too few periods to say"
SYNTHETIC_STATEMENT = "Synthetic paper trade, made up to test the code: not a research result."
Clock = Callable[[], datetime]


@dataclass(frozen=True)
class Measure:
    statistic: str                  # one of STATISTICS
    z: float                        # standard errors of the paper mean the band allows
    two_sided: bool = False


@dataclass(frozen=True)
class PaperCriteria:
    """Set before paper trading starts, and never changed afterwards."""
    periods: int                    # monthly holding periods the paper trade runs for
    minimum_periods: int            # fewer outcomes than this: too few periods to say
    measures: tuple[Measure, ...]

    def record(self) -> dict:
        """The criteria as the first entry holds them.

        Raises:
            LinkgraphError: a count or measure is out of range.
        """
        if not 1 <= self.minimum_periods <= self.periods or not self.measures:
            raise LinkgraphError(f"ledger: bad period counts or no measures in {self}")
        for measure in self.measures:
            if measure.statistic not in STATISTICS or not (math.isfinite(measure.z) and measure.z >= 0):
                raise LinkgraphError(f"ledger: bad measure {measure}; statistics are {STATISTICS}")
        return json.loads(canonical(asdict(self)))


@dataclass(frozen=True)
class Entry:
    seq: int
    kind: str
    recorded_at: str
    previous: str
    body: dict
    sha256: str


def head_path(ledger: str | Path) -> Path:
    return Path(str(ledger) + ".head")


def _encode(seq: int, kind: str, recorded_at: str, previous: str, body: dict) -> bytes:
    return canonical({"seq": seq, "kind": kind, "recorded_at": recorded_at, "previous": previous, "body": body})


def _read(ledger: str | Path) -> tuple[list[Entry], list[str]]:
    path = Path(ledger)
    if not path.exists():
        return [], [f"no ledger at {path}"]
    data = path.read_bytes()
    entries, problems = [], []
    previous = GENESIS
    for number, raw in enumerate(data.split(b"\n")[:-1], start=1):
        try:
            item = json.loads(raw)
            entry = Entry(item["seq"], item["kind"], item["recorded_at"], item["previous"], item["body"], sha256(raw))
        except (ValueError, KeyError, TypeError):
            return entries, [f"line {number} is not a ledger entry"]
        if _encode(entry.seq, entry.kind, entry.recorded_at, entry.previous, entry.body) != raw:
            problems.append(f"line {number} is not in canonical form")
        if entry.previous != previous:
            problems.append(f"line {number} does not follow the line before it: an entry was edited, removed or moved")
        if entry.seq != number - 1:
            problems.append(f"line {number} holds entry {entry.seq}")
        if entry.kind not in KINDS or (entry.kind == "criteria") != (number == 1):
            problems.append(f"line {number} is a {entry.kind} entry; the criteria entry is the first and only the first")
        if entries and parse_stamp(entry.recorded_at) < parse_stamp(entries[-1].recorded_at):
            problems.append(f"line {number} was recorded before the line above it")
        previous = entry.sha256
        entries.append(entry)
    if data and not data.endswith(b"\n"):
        problems.append("the ledger ends inside a line")
    if not entries:
        problems.append("the ledger is empty")
    return entries, problems


def _consistency(entries: list[Entry]) -> list[str]:
    problems, decided, settled, last = [], {}, set(), None
    for entry in entries:
        if entry.kind == "decision":
            formation = date.fromisoformat(entry.body["formation"])
            if last is not None and formation <= last:
                problems.append(f"entry {entry.seq} decides {formation}, not after {last}")
            decided[entry.seq], last = entry, formation
        elif entry.kind == "outcome":
            seq = entry.body["decision"]
            if seq not in decided or seq in settled:
                problems.append(f"entry {entry.seq} settles decision {seq}, which is missing or already settled")
            settled.add(seq)
    return problems


def ledger_problems(ledger: str | Path, *, head: str | None = None) -> tuple[list[Entry], list[str]]:
    """The entries and every break in the chain, the head file or the order of decisions and outcomes. `head`, a digest
    kept elsewhere, is checked against the last entry too."""
    entries, problems = _read(ledger)
    if not entries:
        return entries, problems
    problems += _consistency(entries)
    try:
        stored = json.loads(head_path(ledger).read_text(encoding="utf-8"))
        if (stored["seq"], stored["sha256"]) != (entries[-1].seq, entries[-1].sha256):
            problems.append("the head file does not name the last entry: entries were cut from the end")
    except (OSError, ValueError, KeyError, TypeError):
        problems.append("the head file is missing or unreadable")
    if head is not None and head != entries[-1].sha256:
        problems.append("the last entry is not the head given")
    return entries, problems


def verify(ledger: str | Path, *, head: str | None = None) -> tuple[Entry, ...]:
    """The entries, if the chain holds.

    Raises:
        LinkgraphError: any problem `ledger_problems` finds; the message lists them.
    """
    entries, problems = ledger_problems(ledger, head=head)
    if problems:
        raise LinkgraphError(f"ledger {ledger} does not verify: " + "; ".join(problems))
    return tuple(entries)


def _write_head(ledger: str | Path, seq: int, digest: str) -> None:
    temporary = Path(str(head_path(ledger)) + ".tmp")
    temporary.write_text(json.dumps({"seq": seq, "sha256": digest}) + "\n", encoding="utf-8")
    os.replace(temporary, head_path(ledger))


def _now(clock: Clock | None, synthetic: bool) -> datetime:
    if clock is None:
        return utc_now()
    if not synthetic:
        raise LinkgraphError("ledger: a real ledger reads the system clock; a clock is passed only in a synthetic one")
    moment = clock()
    stamp(moment)
    return moment


def _append(ledger: str | Path, entries: tuple[Entry, ...], kind: str, body: dict, moment: datetime) -> str:
    if parse_stamp(entries[-1].recorded_at) > moment:
        raise LinkgraphError(f"ledger: {stamp(moment)} is earlier than the last entry's {entries[-1].recorded_at}")
    line = _encode(len(entries), kind, stamp(moment), entries[-1].sha256, body)
    with Path(ledger).open("ab") as handle:
        handle.write(line + b"\n")
    _write_head(ledger, len(entries), sha256(line))
    return sha256(line)


def _reference(result: dict, digest: str) -> dict:
    base, ic = result["result"]["portfolio"]["base"], result["result"]["rank_ic"]
    mean, sharpe = base["mean_net"], base["net_sharpe"]
    net_sd = abs(mean) * math.sqrt(PERIODS_PER_YEAR) / abs(sharpe) if mean is not None and sharpe else None
    ic_sd = ic["standard_error"] * math.sqrt(ic["months"]) if ic["standard_error"] is not None else None
    return {"line_sha256": digest, "periods": result["run"]["dates"]["periods"],
            "mean_net_base": {"mean": mean, "sd": net_sd, "n": result["run"]["dates"]["periods"]},
            "mean_rank_ic": {"mean": ic["mean"], "sd": ic_sd, "n": ic["months"]}}


def _line_sha256(log: str, record: dict) -> str:
    return next(sha256(raw) for raw in Path(log).read_bytes().splitlines() if raw.strip() and json.loads(raw) == record)


def start_ledger(ledger: str | Path, manifest: str | Path, criteria: PaperCriteria, *,
                 clock: Clock | None = None) -> str:
    """Write the criteria entry of a new ledger and return its digest.

    Raises:
        LinkgraphError: the ledger or its head file exists; the manifest does not verify or its final test has not
            run; the criteria are malformed or a measure has no backtest value to compare with.
    """
    if Path(ledger).exists() or head_path(ledger).exists():
        raise LinkgraphError(f"ledger: {ledger} exists; new criteria are a new ledger")
    frozen = verify_manifest(manifest)
    result, _ = phase_3_result(frozen)
    if result is None:
        raise LinkgraphError("ledger: the manifest's final test has not run; paper trading starts after it")
    record, reference = criteria.record(), _reference(result, _line_sha256(frozen.log, result))
    for measure in criteria.measures:
        if reference[measure.statistic]["mean"] is None or reference[measure.statistic]["sd"] is None:
            raise LinkgraphError(f"ledger: the backtest gives no {measure.statistic} and spread to compare with")
    body = {"criteria": record, "criteria_digest": digest_of(record), "manifest_digest": frozen.digest,
            "manifest_path": frozen.path, "synthetic": frozen.synthetic, "variant": frozen.variant,
            "reference": reference, "statements": [SYNTHETIC_STATEMENT] if frozen.synthetic else []}
    moment = _now(clock, frozen.synthetic)
    line = _encode(0, "criteria", stamp(moment), GENESIS, body)
    with Path(ledger).open("xb") as handle:
        handle.write(line + b"\n")
    _write_head(ledger, 0, sha256(line))
    return sha256(line)


def _require_panel(panel: Panel, criteria: Entry) -> None:
    if panel.synthetic != criteria.body["synthetic"]:
        raise LinkgraphError("ledger: the panel is synthetic and the ledger is not, or the other way round")
    if not panel.synthetic and not spec.FROZEN:
        raise LinkgraphError("ledger: RESEARCH.md is not frozen, so a real panel is not read")


def _padded(panel: Panel) -> Panel:
    """The panel with one empty day of the next month after its last, so the last day is a month end, as it is in
    the longer panel a backtest reads. Nothing at a formation reads a later day, so the empty day changes no score."""
    day = panel.dates[-1]
    after = date(day.year + day.month // 12, day.month % 12 + 1, 1)

    def more(values: np.ndarray, fill) -> np.ndarray:
        return np.concatenate([values, np.full((1, *values.shape[1:]), fill, dtype=values.dtype)])

    floats = {name: more(getattr(panel, name), np.nan) for name in
              ("total_return", "open", "close", "high", "low", "volume", "market_cap", "industry_return",
               "market_return")}
    return replace(panel, dates=(*panel.dates, after), industry=more(panel.industry, INDUSTRY_UNKNOWN), **floats)


def target_weights(study: Study, variant: Variant) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[str]]:
    """The score, and the long and short leg weights, at the panel's last day as a formation, with any notes."""
    row = len(study.panel.dates) - 1
    padded = replace(study, panel=_padded(study.panel))
    every = tuple(p for p in holding_periods(padded.panel.dates, variant.horizon) if p.exit <= row)
    scores, notes = _scores(padded, variant, every, (HoldingPeriod(row, row + 1, row + variant.horizon),), None, False)
    eligible = universe(study.panel, row)
    long, short = leg_weights(scores[0], study.panel.market_cap[row], eligible)
    return np.where(eligible, scores[0], np.nan), long, short, notes


def record_decision(ledger: str | Path, manifest: str | Path, study: Study, formation: date, *,
                    clock: Clock | None = None) -> str:
    """Record the frozen pipeline's target weights for the formation and return the new head.

    The study's panel must end at the formation. The entry is refused once the next session has opened.

    Raises:
        LinkgraphError: the ledger or the manifest does not verify, or they differ; the log no longer holds the final
            test the ledger was started on; the panel ends on another day or
            is of the other kind; the formation is not after the last decision, or the planned periods are all
            decided; a real formation is not after the Phase 3 test period; or the clock is outside the formation
            close to the next open.
    """
    entries = verify(ledger)
    criteria = entries[0]
    _require_panel(study.panel, criteria)
    frozen = verify_manifest(manifest, study=study)
    if frozen.digest != criteria.body["manifest_digest"]:
        raise LinkgraphError("ledger: the manifest is not the one the ledger was started under")
    panel = study.panel
    if panel.dates[-1] != formation:
        raise LinkgraphError(f"ledger: the panel ends on {panel.dates[-1]}, not the formation {formation}; a decision "
                             f"reads data through the formation close only")
    decisions = [e for e in entries if e.kind == "decision"]
    if len(decisions) >= criteria.body["criteria"]["periods"]:
        raise LinkgraphError("ledger: every planned period is decided; a longer paper trade is a new ledger")
    if decisions and formation <= date.fromisoformat(decisions[-1].body["formation"]):
        raise LinkgraphError(f"ledger: {formation} is not after the last decision's formation")
    if not panel.synthetic and formation <= spec.PHASE_3_TEST[1]:
        raise LinkgraphError("ledger: paper trading is prospective; a real formation comes after the Phase 3 test")
    result, _ = phase_3_result(frozen)
    if result is None or _line_sha256(frozen.log, result) != criteria.body["reference"]["line_sha256"]:
        raise LinkgraphError("ledger: the log no longer holds the final test the ledger was started on")
    # The final test has run, so the Phase 3 days the features read are no longer reserved.
    spec.require_allowed(panel, panel.dates, phase_3=True)
    variant = Variant(**frozen.variant)
    scores, long, short, notes = target_weights(study, variant)
    close = formation_cutoff(formation)
    opens = next_session_open(close)
    moment = _now(clock, panel.synthetic)
    if moment < close:
        raise LinkgraphError(f"ledger: {stamp(moment)} is before the formation close, {stamp(close)}")
    if moment >= opens:
        raise LinkgraphError(f"ledger: the entry session opened at {stamp(opens)}; a decision recorded at "
                             f"{stamp(moment)} would be a backtest, not a paper trade")
    names = panel.securities

    def weights(leg: np.ndarray) -> dict:
        return {names[j]: float(leg[j]) for j in np.flatnonzero(leg > 0)}

    body = {"formation": formation.isoformat(), "entry_open": stamp(opens), "variant": frozen.variant,
            "long": weights(long), "short": weights(short),
            "scores": {names[j]: float(scores[j]) for j in np.flatnonzero(np.isfinite(scores))},
            "notes": notes, "manifest_digest": frozen.digest, "panel_source": panel.source,
            "synthetic": panel.synthetic, "statements": [SYNTHETIC_STATEMENT] if panel.synthetic else []}
    return _append(ledger, entries, "decision", body, moment)


def _leg(panel: Panel, weights: dict, returns: np.ndarray) -> tuple[np.ndarray, list[str]]:
    leg, dropped = np.zeros(len(panel.securities)), []
    column = {name: j for j, name in enumerate(panel.securities)}
    for name, weight in weights.items():
        j = column.get(name)
        if j is None or not np.isfinite(returns[j]):
            dropped.append(name)
        else:
            leg[j] = weight
    total = leg.sum()
    return (leg / total if total > 0 else leg), dropped


def _plain(value: float) -> float | None:
    return float(value) if math.isfinite(value) else None


def record_outcome(ledger: str | Path, decision: int, panel: Panel, *, clock: Clock | None = None) -> str:
    """Record the realised returns of a decision's positions and return the new head.

    Raises:
        LinkgraphError: the ledger does not verify; the entry is not a decision or already has an outcome; the panel
            is of the other kind or holds no ended holding period formed on the decision's formation; or the clock is
            before that period's last close.
    """
    entries = verify(ledger)
    _require_panel(panel, entries[0])
    found = next((e for e in entries if e.seq == decision and e.kind == "decision"), None)
    if found is None:
        raise LinkgraphError(f"ledger: entry {decision} is not a decision")
    if any(e.kind == "outcome" and e.body["decision"] == decision for e in entries):
        raise LinkgraphError(f"ledger: decision {decision} already has its outcome")
    formation = date.fromisoformat(found.body["formation"])
    horizon = found.body["variant"]["horizon"]
    period = next((p for p in holding_periods(panel.dates, horizon) if panel.dates[p.formation] == formation), None)
    if period is None:
        raise LinkgraphError(f"ledger: the panel holds no ended holding period formed on {formation}")
    moment = _now(clock, panel.synthetic)
    ends = formation_cutoff(panel.dates[period.exit])
    if moment < ends:
        raise LinkgraphError(f"ledger: the holding period ends at {stamp(ends)}; its returns are not known yet")
    returns = holding_return(panel, period)
    (long, dropped_long), (short, dropped_short) = (_leg(panel, found.body[side], returns) for side in ("long", "short"))
    held = (long > 0) | (short > 0)
    entry_spread, exit_spread = (filled(spread_estimate(panel, day), held)[None] for day in (period.formation, period.exit))
    base, adverse = (performance(long[None], short[None], returns[None], entry_spread, exit_spread, [period.days], costs)
                     for costs in (BASE, ADVERSE))
    score = np.full(len(panel.securities), np.nan)
    column = {name: j for j, name in enumerate(panel.securities)}
    for name, value in found.body["scores"].items():
        if name in column:
            score[column[name]] = value
    body = {"decision": decision, "formation": formation.isoformat(), "entry": panel.dates[period.entry].isoformat(),
            "exit": panel.dates[period.exit].isoformat(), "days": period.days, "gross": float(base.gross[0]),
            "net_base": float(base.net[0]), "net_adverse": float(adverse.net[0]),
            "rank_ic": _plain(stats.rank_ic(score, target(panel, period))),
            "dropped": {"long": dropped_long, "short": dropped_short}, "panel_source": panel.source,
            "synthetic": panel.synthetic}
    return _append(ledger, entries, "outcome", body, moment)


@dataclass(frozen=True)
class PaperReport:
    verdict: str                    # CONSISTENT, NOT_CONSISTENT or TOO_FEW
    measures: tuple[dict, ...]
    decisions: int
    outcomes: int
    planned_periods: int
    criteria_digest: str
    manifest_digest: str
    head: str
    synthetic: bool
    statements: tuple[str, ...]


def report(ledger: str | Path, *, head: str | None = None) -> PaperReport:
    """The paper results against the backtest, by the criteria in the ledger's first entry.

    Raises:
        LinkgraphError: the ledger does not verify.
    """
    entries = verify(ledger, head=head)
    first = entries[0].body
    criteria, reference = first["criteria"], first["reference"]
    outcomes = [e.body for e in entries if e.kind == "outcome"]
    series = {"mean_net_base": [o["net_base"] for o in outcomes],
              "mean_rank_ic": [o["rank_ic"] for o in outcomes if o["rank_ic"] is not None]}
    measures, verdicts = [], []
    for measure in criteria["measures"]:
        values, wanted = series[measure["statistic"]], reference[measure["statistic"]]
        n = len(values)
        found = {**measure, "periods": n, "backtest_mean": wanted["mean"], "backtest_sd": wanted["sd"]}
        if n < criteria["minimum_periods"]:
            found.update(paper_mean=float(np.mean(values)) if n else None, passed=None)
            verdicts.append(TOO_FEW)
        else:
            band = measure["z"] * wanted["sd"] / math.sqrt(n)
            mean = float(np.mean(values))
            passed = mean >= wanted["mean"] - band and (not measure["two_sided"] or mean <= wanted["mean"] + band)
            found.update(paper_mean=mean, lower=wanted["mean"] - band,
                         upper=wanted["mean"] + band if measure["two_sided"] else None, passed=passed)
            verdicts.append(CONSISTENT if passed else NOT_CONSISTENT)
        measures.append(found)
    verdict = TOO_FEW if TOO_FEW in verdicts else NOT_CONSISTENT if NOT_CONSISTENT in verdicts else CONSISTENT
    statements = [SYNTHETIC_STATEMENT] if first["synthetic"] else []
    statements.append(f"The chain ends at {entries[-1].sha256}. Entries cut from the end, with the head file rewritten "
                      f"to match, show only against a copy of that digest kept elsewhere.")
    return PaperReport(verdict, tuple(measures), sum(e.kind == "decision" for e in entries), len(outcomes),
                       criteria["periods"], first["criteria_digest"], first["manifest_digest"], entries[-1].sha256,
                       first["synthetic"], tuple(statements))

"""Model selection by a rule written down before any test-period result is seen (PLAN.md, Phased plan: Phase 3 selects
the strongest viable model).

The rule is a `Criteria` record: the metric, the period it is measured on, the tie-break towards the simpler model, and
the minimum breadth. `save_criteria` writes it to a new file with its digest and the time it was saved. `select` takes
the evaluations to choose among and that file, finds each evaluation's line in the variant log, and reads every number
it compares from the log, so what was selected on is what was logged.

Choices where the plan is silent:
- The candidates are B1, B2, B3 and B5, simplest first in PLAN.md's order. B0 predicts nothing. B4 is left out (see
  the package docstring). B1 and B2 read no graph, so their experiment field is not compared with the criteria's.
- A candidate is a line with no benchmark, no ablation and the criteria's horizon, whose days, first formation through
  last exit, lie wholly in the criteria's period. The period is `train` or `phase_2_test`, never `phase_3_test`.
- A candidate needs a logged value of the metric (NaN is logged as null and is never a value), at least
  `minimum_periods` periods behind it (the IC test's months for an IC metric, the periods traded for a portfolio
  metric) and a mean of at least `minimum_firms` universe firms a month with the score and a target.
- Every candidate within `tie_tolerance` of the best value is tied with it, and the simplest tied candidate wins. Two
  equally simple candidates (B3 on customers and on suppliers) are ordered by the canonical JSON of their variants, an
  arbitrary but fixed order.
- The criteria must have been saved before every log line that reads a day of a test period, Phase 2 or 3. Times are
  the ones the records carry; a line logged in the same second as the save counts as after it.
- A log that holds a line reading the Phase 3 period is refused: the final test has run on it, and a selection made
  afterwards could have seen its result."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Sequence

from ..core.errors import LinkgraphError
from ..core.files import file_sha256
from ..research import spec
from ..research.evaluate import Evaluation
from ..research.relations import EXPERIMENTS
from .records import canonical, digest_of, parse_stamp, sha256, stamp, utc_now, write_new

CANDIDATES = ("B1", "B2", "B3", "B5")       # simplest first
GRAPHLESS = ("B1", "B2")
METRICS = {
    "rank_ic.mean": ("rank_ic", "mean"),
    "rank_ic.t": ("rank_ic", "t"),
    "incremental_ic.mean": ("incremental_ic", "mean"),
    "incremental_ic.t": ("incremental_ic", "t"),
    "net_sharpe.base": ("portfolio", "base", "net_sharpe"),
    "net_sharpe.adverse": ("portfolio", "adverse", "net_sharpe"),
    "mean_net.base": ("portfolio", "base", "mean_net"),
    "mean_net.adverse": ("portfolio", "adverse", "mean_net"),
}
PERIODS = {"train": spec.TRAIN, "phase_2_test": spec.PHASE_2_TEST}
MARKER = "phase_3_final"        # the key of the line the final test adds after its result line


@dataclass(frozen=True)
class Criteria:
    """The selection rule, fixed before any test-period result is seen."""
    experiment: str                 # the relationship data every graph candidate uses
    metric: str                     # a key of METRICS; higher is better
    period: str                     # a key of PERIODS
    tie_tolerance: float = 0.0
    minimum_periods: int = 12
    minimum_firms: float = 0.0
    horizon: int = spec.HORIZON_DAYS

    def record(self) -> dict:
        """The criteria as saved, with the period's dates as `spec` gives them today.

        Raises:
            LinkgraphError: a field is unknown or out of range.
        """
        if self.experiment not in EXPERIMENTS or self.metric not in METRICS or self.period not in PERIODS:
            raise LinkgraphError(f"selection: unknown experiment, metric or period in {self}; the period is one of "
                                 f"{tuple(PERIODS)}, never the Phase 3 test")
        numbers = (self.tie_tolerance, self.minimum_firms)
        if not all(math.isfinite(x) and x >= 0 for x in numbers) or self.minimum_periods < 2 or self.horizon < 1:
            raise LinkgraphError(f"selection: bad tolerance, minimum or horizon in {self}")
        start, end = PERIODS[self.period]
        return {**asdict(self), "period_dates": [start.isoformat(), end.isoformat()], "candidates": list(CANDIDATES)}


@dataclass(frozen=True)
class SavedCriteria:
    criteria: Criteria
    digest: str                     # of the criteria record alone, so the same rule has the same digest
    saved_at: str
    path: str
    file_sha256: str


def save_criteria(criteria: Criteria, path: str | Path) -> str:
    """Write the criteria to a new file and return their digest.

    Raises:
        LinkgraphError: the criteria are malformed, or the file exists.
    """
    record = criteria.record()
    digest = digest_of(record)
    write_new(path, json.dumps({"criteria": record, "digest": digest, "saved_at": stamp(utc_now(), "seconds")}, indent=1,
                               sort_keys=True) + "\n")
    return digest


def load_criteria(path: str | Path) -> SavedCriteria:
    """The saved criteria, checked against their digest.

    Raises:
        LinkgraphError: the file does not match its digest, or the period's dates differ from `spec` today.
    """
    saved = json.loads(Path(path).read_text(encoding="utf-8"))
    record = saved["criteria"]
    if digest_of(record) != saved["digest"]:
        raise LinkgraphError(f"selection: {path} does not match its digest; the criteria were edited after saving")
    fields = {key: record[key] for key in Criteria.__dataclass_fields__}
    criteria = Criteria(**fields)
    if criteria.record() != record:
        raise LinkgraphError(f"selection: {path} no longer matches spec's dates or candidates")
    return SavedCriteria(criteria, saved["digest"], saved["saved_at"], str(Path(path).resolve()), file_sha256(path))


@dataclass(frozen=True)
class LogLine:
    number: int                     # from 1
    sha256: str                     # of the line's bytes, without its newline
    record: dict


def log_lines(log: str | Path) -> tuple[LogLine, ...]:
    """Every line of the variant log with its digest; none if the file does not exist."""
    path = Path(log)
    if not path.exists():
        return ()
    found = []
    for number, raw in enumerate(path.read_bytes().splitlines(), start=1):
        if raw.strip():
            found.append(LogLine(number, sha256(raw), json.loads(raw)))
    return tuple(found)


def span(line: LogLine) -> tuple[date, date]:
    """The first formation and last exit of a line: the days its evaluation read."""
    dates = line.record["run"]["dates"]
    return date.fromisoformat(dates["first_formation"]), date.fromisoformat(dates["last_exit"])


def reads(line: LogLine, period: tuple[date, date]) -> bool:
    first, last = span(line)
    return first <= period[1] and last >= period[0]


def _value(record: dict, path: Sequence[str]) -> Any:
    for key in path:
        record = record[key]
    return record


def _plain(value: Any) -> Any:
    """A value as it reads back from JSON, NaN as None."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if hasattr(value, "item"):
        return _plain(value.item())
    return json.loads(json.dumps(value))


def _matches(evaluation: Evaluation, line: LogLine) -> bool:
    run, result = line.record.get("run"), line.record.get("result")
    if result is None or MARKER in line.record:
        return False
    benchmark = asdict(evaluation.benchmark) if evaluation.benchmark else None
    wanted = {"variant": _plain(asdict(evaluation.variant)), "benchmark": _plain(benchmark),
              "panel_source": evaluation.source, "synthetic": evaluation.synthetic,
              "survivorship_free": evaluation.survivorship_free}
    if any(run.get(key) != value for key, value in wanted.items()):
        return False
    dates = run["dates"]
    if (dates["first_formation"], dates["last_exit"], dates["periods"]) != (
            evaluation.formations[0].isoformat(), evaluation.last_exit.isoformat(), len(evaluation.periods)):
        return False
    test, base = evaluation.rank_ic_test, evaluation.base
    return (result["rank_ic"]["mean"], result["rank_ic"]["months"], result["portfolio"]["base"]["mean_net"]) == (
        _plain(test.mean), test.months, _plain(base.mean_net))


@dataclass(frozen=True)
class Candidate:
    variant: dict
    line_sha256: str
    value: float | None
    eligible: bool
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class Selection:
    """The chosen variant and why, with the criteria digest and the log line it was read from."""
    variant: dict
    line_sha256: str
    metric: str
    value: float
    criteria_digest: str
    criteria_saved_at: str
    log: str
    log_lines: int
    synthetic: bool
    panel_source: str
    candidates: tuple[Candidate, ...]
    reasons: tuple[str, ...]
    statements: tuple[str, ...] = field(default=())

    def record(self) -> dict:
        return json.loads(canonical(asdict(self)))


def _simplicity(variant: dict) -> tuple[int, bytes]:
    return CANDIDATES.index(variant["baseline"]), canonical(variant)


def _check(line: LogLine, criteria: Criteria) -> tuple[float | None, list[str]]:
    run, result = line.record["run"], line.record["result"]
    variant, problems = run["variant"], []
    baseline = variant["baseline"]
    if baseline not in CANDIDATES:
        problems.append(f"{baseline} is not a candidate (candidates: {', '.join(CANDIDATES)})")
    if baseline not in GRAPHLESS and variant["experiment"] != criteria.experiment:
        problems.append(f"uses {variant['experiment']}, not the criteria's {criteria.experiment}")
    if run["benchmark"] is not None:
        problems.append("was evaluated against a benchmark")
    if variant["ablation"] != "none":
        problems.append(f"is the {variant['ablation']} ablation, a control rather than a model")
    if variant["horizon"] != criteria.horizon:
        problems.append(f"has horizon {variant['horizon']}, not {criteria.horizon}")
    first, last = span(line)
    start, end = PERIODS[criteria.period]
    if first < start or last > end:
        problems.append(f"reads {first} to {last}, not wholly inside {criteria.period}")
    path = METRICS[criteria.metric]
    value = _value(result, path)
    if value is None:
        problems.append(f"has no logged {criteria.metric}")
    behind = (result[path[0]]["months"] if path[0] != "portfolio"
              else result["portfolio"][path[1]]["periods_traded"])
    if behind < criteria.minimum_periods:
        problems.append(f"has {behind} periods behind its {criteria.metric}, under {criteria.minimum_periods}")
    firms = result["firms_per_month"]["mean"]
    if firms is None or firms < criteria.minimum_firms:
        problems.append(f"has {firms} firms a month, under {criteria.minimum_firms}")
    return value, problems


def select(evaluations: Sequence[Evaluation], criteria: str | Path, *, log: str | Path) -> Selection:
    """The variant the saved criteria choose among the evaluations, read from the variant log.

    Raises:
        LinkgraphError: an evaluation has no line in the log, or lines for it disagree; the candidates mix synthetic
            and real panels or panel sources; the criteria were saved after a test-period line was logged; the log
            reads the Phase 3 period; or no candidate is eligible.
    """
    saved = load_criteria(criteria)
    rule = saved.criteria
    lines = log_lines(log)
    if any(MARKER in line.record or reads(line, spec.PHASE_3_TEST) for line in lines):
        raise LinkgraphError("selection: the log reads the Phase 3 test period; nothing may be selected after it")
    saved_at = parse_stamp(saved.saved_at)
    for line in lines:
        if (reads(line, spec.PHASE_2_TEST) and parse_stamp(line.record["recorded_at"]) < saved_at):
            raise LinkgraphError(f"selection: log line {line.number} read the Phase 2 test period before the criteria "
                                 f"were saved at {saved.saved_at}; the rule was not written down before the result")
    if not evaluations:
        raise LinkgraphError("selection: no evaluations to select among")

    chosen_lines: list[LogLine] = []
    for evaluation in evaluations:
        found = [line for line in lines if _matches(evaluation, line)]
        if not found:
            raise LinkgraphError(f"selection: {evaluation.variant} is not in the log {log}; only logged results count")
        if len({canonical(line.record["result"]) for line in found}) > 1:
            raise LinkgraphError(f"selection: the log holds different results for {evaluation.variant}")
        if all(line.sha256 != found[0].sha256 for line in chosen_lines):
            chosen_lines.append(found[0])
    panels = {(line.record["run"]["synthetic"], line.record["run"]["panel_source"]) for line in chosen_lines}
    if len(panels) > 1:
        raise LinkgraphError(f"selection: the evaluations come from different panels: {sorted(panels)}")
    synthetic, source = panels.pop()

    candidates = []
    for line in chosen_lines:
        value, problems = _check(line, rule)
        candidates.append(Candidate(line.record["run"]["variant"], line.sha256, value, not problems, tuple(problems)))
    eligible = [c for c in candidates if c.eligible]
    if not eligible:
        raise LinkgraphError("selection: no candidate meets the criteria: "
                             + "; ".join(f"{c.variant['baseline']} {'; '.join(c.reasons)}" for c in candidates))
    best = max(c.value for c in eligible)
    tied = [c for c in eligible if c.value >= best - rule.tie_tolerance]
    winner = min(tied, key=lambda c: _simplicity(c.variant))

    def name(c: Candidate) -> str:
        return f"{c.variant['baseline']} ({c.variant['score']})"

    reasons = [f"{name(winner)} has {rule.metric} {winner.value:.6g} on {rule.period}; the best of the "
               f"{len(eligible)} eligible candidates is {best:.6g}."]
    for other in sorted(tied, key=lambda c: _simplicity(c.variant)):
        if other is not winner:
            reasons.append(f"{name(other)} has {other.value:.6g}, within the tolerance {rule.tie_tolerance:g} of the "
                           f"best, and is not simpler, so the simpler model is kept.")
    for other in candidates:
        if not other.eligible:
            reasons.append(f"{name(other)} is not eligible: {'; '.join(other.reasons)}.")
    statements = ["Selected on synthetic data, made up to test the code: not a research result."] if synthetic else []
    return Selection(winner.variant, winner.line_sha256, rule.metric, winner.value, saved.digest, saved.saved_at,
                     str(Path(log).resolve()), len(lines), synthetic, source, tuple(candidates), tuple(reasons),
                     tuple(statements))

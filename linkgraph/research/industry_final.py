"""The Phase 3 final test of RESEARCH.md: the frozen primary test, once, on the reserved 2024 and 2025 months.

    python -m linkgraph.research.industry_final --db GRAPH --semantic MODEL@PROMPT

It runs the primary's code with the primary's settings on the Phase 3 period, and nothing else: no secondary, no control
and no model. It refuses a graph whose digest or a semantic run that differs from the primary's, and a second run: its log
(LOG) must not exist yet. The criterion, set in RESEARCH.md before this runs, is sign agreement with Phase 2: the final test
agrees when its slope on S is above zero, as Phase 2's was. With at most 24 months its t and p are reported but do not
decide it, and agreement cannot turn Phase 2's inconclusive verdict into a go."""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from ..core.errors import LinkgraphError
from . import industry_test as it
from . import spec
from .industry_secondary import refuse_a_second_run

AGREES, DISAGREES, UNDEFINED = "agrees", "disagrees", "undefined"
EVIDENCE = it.DATA / "phase2-evidence"
PRIMARY_LOG, LOG = EVIDENCE / "phase2_primary.jsonl", EVIDENCE / "phase3_final.jsonl"


def agreement(final_slope: float, phase_2_slope: float) -> str:
    """Whether the final slope has the sign of Phase 2's."""
    if not (math.isfinite(final_slope) and math.isfinite(phase_2_slope)) or final_slope == 0 or phase_2_slope == 0:
        return UNDEFINED
    return AGREES if (final_slope > 0) == (phase_2_slope > 0) else DISAGREES


@dataclass(frozen=True)
class FinalVerdict:
    phase_2_slope: float
    final_slope: float
    agreement: str


def primary_record(primary_log: Path) -> dict:
    """The primary's one entry in its log.

    Raises:
        LinkgraphError: the log holds no primary entry, or more than one.
    """
    found = [record for line in primary_log.read_text(encoding="utf-8").splitlines()
             if (record := json.loads(line)).get("kind") == "Result" and record["result"].get("question") == "primary"]
    if len(found) != 1:
        raise LinkgraphError(f"industry final: {primary_log} holds {len(found)} primary entries, not one")
    return found[0]


def check_same_as_primary(record: dict, provenance: dict, semantic: str | None) -> None:
    """Refuse a final run whose graph or semantic run is not the primary's.

    Raises:
        LinkgraphError: the graph's digest or the semantic run differs.
    """
    if record["provenance"].get("graph_sha256") != provenance["graph_sha256"]:
        raise LinkgraphError("industry final: the graph's digest differs from the one the primary ran on")
    if record["result"].get("semantic") != semantic:
        raise LinkgraphError(f"industry final: the semantic run {semantic!r} is not the primary's "
                             f"{record['result'].get('semantic')!r}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, required=True, help="the graph the primary test ran on, opened read-only")
    parser.add_argument("--semantic", metavar="MODEL@PROMPT", help="the semantic check run the primary used")
    args = parser.parse_args(argv)
    try:
        if not spec.FROZEN:
            raise LinkgraphError("RESEARCH.md is not frozen, so no real return may be read")
        refuse_a_second_run(LOG)
        record = primary_record(PRIMARY_LOG)
        provenance = it._provenance(args.db)
        check_same_as_primary(record, provenance, args.semantic)
        definitions = it.read_sic_definitions(it.DATA / "french_49_industries_sic.txt")
        benchmark = it.read_french(it.DATA / "french_factors_daily.csv", it.DATA / "french_49_industries_daily.csv")
        formations = [benchmark.dates[row] for row in it.month_ends(benchmark.dates)
                      if spec.PHASE_3_TEST[0] <= benchmark.dates[row] <= spec.PHASE_3_TEST[1]]
        firms, label = it.real_firms(args.db, args.semantic, formations, definitions)
        result = it.primary(benchmark, firms, label, synthetic=False, graph=args.db.name, semantic=args.semantic,
                            period=spec.PHASE_3_TEST, question="final", statements=tuple(record["result"]["statements"]),
                            phase_3=True)
    except LinkgraphError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    phase_2_slope = record["result"]["test"]["slope"]
    final = FinalVerdict(phase_2_slope, result.test.slope, agreement(result.test.slope, phase_2_slope))
    it.log_result(result, LOG, provenance, period=spec.PHASE_3_TEST)
    it.log_result(final, LOG, provenance, period=spec.PHASE_3_TEST)
    test = result.test
    print(f"final, {label}: {result.months_with_signal} months from {result.first_formation} to {result.last_formation}, "
          f"slope {test.slope:.4f}, Newey-West error {test.standard_error:.4f}, t {test.t:.2f} on "
          f"{test.degrees_of_freedom} df, one-sided p {test.p_value:.4f}; Phase 2's slope {phase_2_slope:.4f}: "
          f"{final.agreement}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

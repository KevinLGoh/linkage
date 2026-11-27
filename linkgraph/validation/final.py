"""The one final test (RESEARCH.md, Test split: the Phase 3 final test on 2024 to 2025, untouched until then).

The selected variant, read from a verified manifest and never from an argument, runs once on the holding periods formed
in `spec.PHASE_3_TEST`, with `phase_3=True`. `evaluate` logs its line, and then a marker line ties that line to the
manifest. Nothing is selected, tuned or refitted on the period: B5 is fitted only on `spec.TRAIN` periods, as everywhere.

A second run is refused: once the log holds anything after the manifest's prefix, the Phase 3 run has happened, or has
started and failed between its two lines, which fails closed. A real panel is refused while `spec.FROZEN` is False,
before anything is read."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..core.errors import LinkgraphError
from ..research import spec
from ..research.evaluate import Evaluation, Variant, evaluate
from ..research.relations import Study
from .manifest import phase_3_marker, phase_3_result, verify_manifest
from .records import sha256
from .selection import log_lines


@dataclass(frozen=True)
class FinalTest:
    evaluation: Evaluation
    manifest_digest: str
    result_sha256: str              # of the evaluation's line in the variant log
    synthetic: bool
    statements: tuple[str, ...]


def final_test(study: Study, manifest: str | Path, *, spreads: np.ndarray | None = None) -> FinalTest:
    """Run the manifest's selected variant once on the Phase 3 test period and log it.

    `spreads` must be given exactly when the selected line was evaluated with the caller's spreads; its digest goes
    into the marker line.

    Raises:
        LinkgraphError: the panel is real and RESEARCH.md is not frozen; the manifest does not verify against this
            study; the log already holds this manifest's Phase 3 run; or the spreads do not match the selection's.
    """
    if not study.panel.synthetic and not spec.FROZEN:
        raise LinkgraphError("final test: RESEARCH.md is not frozen, so a real panel's Phase 3 period stays unseen")
    frozen = verify_manifest(manifest, study=study)
    if phase_3_result(frozen)[0] is not None:
        raise LinkgraphError("final test: the log already holds this manifest's Phase 3 run; it runs once")
    chosen = next(line for line in log_lines(frozen.log) if line.sha256 == frozen.record["selection"]["line_sha256"])
    expected = "corwin_schultz" if spreads is None else "caller"
    if chosen.record["run"]["spreads"] != expected:
        raise LinkgraphError(f"final test: the selection was evaluated with {chosen.record['run']['spreads']} spreads, "
                             f"and this run would use {expected}")
    variant = Variant(**frozen.variant)
    start, end = spec.PHASE_3_TEST
    evaluation = evaluate(study, variant, log=frozen.log, spreads=spreads, start=start, end=end, phase_3=True)
    raw = Path(frozen.log).read_bytes().splitlines()[-1]
    spreads_sha256 = None if spreads is None else sha256(np.ascontiguousarray(spreads, dtype=float).tobytes())
    marker = phase_3_marker(frozen, json.loads(raw), sha256(raw), spreads_sha256)
    with Path(frozen.log).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(marker, sort_keys=True, allow_nan=False) + "\n")
    return FinalTest(evaluation, frozen.digest, sha256(raw), evaluation.synthetic, evaluation.statements)

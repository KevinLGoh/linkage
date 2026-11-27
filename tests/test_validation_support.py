"""Shared set-up for the Phase 3 validation tests: a synthetic market spanning the Phase 2 and Phase 3 test periods, a
small made-up package tree for the manifest to pin, and helpers. It holds no tests. Everything here is made up."""

import tempfile
from dataclasses import replace
from datetime import date
from importlib import metadata
from pathlib import Path

try:
    import numpy as np
except ImportError:      # the research code needs numpy; the rest of the suite does not
    np = None

if np is not None:
    from linkgraph.research.evaluate import Variant, evaluate
    from linkgraph.research.relations import Study
    from linkgraph.research.synthetic import synthetic_market
    from linkgraph.validation.selection import Criteria, save_criteria, select

ENTRIES = ("a.py",)
CANDIDATES = ({"baseline": "B1"}, {"baseline": "B2"}, {}, {"score": "suppliers"}, {"baseline": "B5"})
PHASE_2_END = date(2023, 11, 30)        # the last formation whose exit stays inside the Phase 2 test period
ARRAYS = ("total_return", "open", "close", "high", "low", "volume", "market_cap", "industry", "industry_return",
          "market_return")


def small_tree(folder: Path) -> Path:
    """A made-up package: `a.py` imports `sub/b.py`; `unused.py` is imported by nothing. Its one pin is the numpy
    installed now, so it matches under any interpreter."""
    root = folder / "pkg"
    (root / "sub").mkdir(parents=True)
    (root / "__init__.py").write_text("")
    (root / "a.py").write_text("from .sub import b\nRULESET = 'made_up_v1'\n")
    (root / "sub" / "__init__.py").write_text("")
    (root / "sub" / "b.py").write_text("import json\nMETHOD = 'made_up_method_v1'\n")
    (root / "unused.py").write_text("SCHEMES = ('unused_v1',)\n")
    (root / "requirements-made-up.txt").write_text(f"# made up\nnumpy=={metadata.version('numpy')}\n")
    return root


def phase_market():
    """A synthetic market from July 2022 to May 2026, with the planted customer effect."""
    return synthetic_market(firms=40, links=90, days=1020, seed=3, start=date(2022, 7, 1))


def through(panel, day: date):
    """The panel cut after `day`, as it stood at that day's close."""
    row = panel.dates.index(day)
    return replace(panel, dates=panel.dates[:row + 1], **{name: getattr(panel, name)[:row + 1] for name in ARRAYS})


class Phase3Folder:
    """A temporary folder with a criteria file saved first, then the candidates evaluated on the Phase 2 test period
    into a variant log, then the selection."""

    def __init__(self, study, *, criteria: "Criteria | None" = None, candidates=CANDIDATES, end=PHASE_2_END):
        self.held = tempfile.TemporaryDirectory()
        self.folder = Path(self.held.name)
        self.study = study
        self.tree = small_tree(self.folder)
        self.log = self.folder / "variants.jsonl"
        self.criteria = self.folder / "criteria.json"
        self.digest = save_criteria(criteria or Criteria("E3", "rank_ic.mean", "phase_2_test", minimum_periods=6),
                                    self.criteria)
        self.evaluations = [evaluate(study, Variant(**fields), log=self.log, end=end) for fields in candidates]
        self.selection = select(self.evaluations, self.criteria, log=self.log)
        self.manifest = self.folder / "manifest.json"

    def freeze(self, study=None, name: str = "manifest.json"):
        from linkgraph.validation.manifest import create_manifest
        return create_manifest(self.folder / name, study or self.study, self.selection, criteria=self.criteria,
                               root=self.tree, entries=ENTRIES)

    def close(self):
        self.held.cleanup()


def market_study():
    market = phase_market()
    return market, Study(market.panel, market.securities, extracted=market.store)

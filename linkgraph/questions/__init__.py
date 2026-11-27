"""The evidence half of the plan's question layer: for one filing and a question, the passages and displayed tables that bear on
it, each located by the existing parser's byte spans and checked by the source check before it is returned.

Nothing here writes an answer or a claim, uses a model, or fetches anything `filing.load` does not. A question is routed as
structured or narrative by a small rule on its words (`routing.py`). The calculation half, figures worked out from XBRL facts,
is not written: which of the project's two XBRL readers owns fact identity is undecided (PLAN.md, condition 4), so no fact is
read. Nothing from `linkgraph/structured/` is used, and edgartools' section suggestions, which the plan makes advisory, are left
out of this version entirely."""

from .collect import EVIDENCE_NOTICE, MAX_LIMIT, evidence
from .routing import NARRATIVE, STRUCTURED, classify

__all__ = ["EVIDENCE_NOTICE", "MAX_LIMIT", "NARRATIVE", "STRUCTURED", "classify", "evidence"]

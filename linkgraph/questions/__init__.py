"""The evidence half of the plan's question layer: for one filing and a question, the passages and displayed tables that bear on
it, each located in its document's text stream and checked by the source check before it is returned.

Nothing here writes an answer or a claim, uses a model, or fetches anything `filing.load` does not. A question is routed as
structured or narrative by a small rule on its words (`routing.py`). The calculation half, figures worked out from XBRL facts,
is not written, so no fact is read. A table is shown with the header rows edgartools names, and every word of it is the source
index's."""

from .collect import EVIDENCE_NOTICE, MAX_LIMIT, evidence
from .routing import NARRATIVE, STRUCTURED, classify

__all__ = ["EVIDENCE_NOTICE", "MAX_LIMIT", "NARRATIVE", "STRUCTURED", "classify", "evidence"]

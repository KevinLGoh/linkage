"""Signal research (PLAN.md, Research method; RESEARCH.md): does the point-in-time graph predict returns.

`contracts.py` holds the seams every module here reads through: links as they were knowable at a cutoff, the market data
panel, and the map from a graph node to a tradable security. `spec.py` holds the choices of RESEARCH.md and refuses the
reserved test periods until the specification is frozen. Nothing here fetches anything, and no result may be reported
from a panel without saying whether it holds delisted securities."""

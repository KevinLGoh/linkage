"""Phase 3 (PLAN.md, Phased plan): select the best non-GNN model, freeze the pipeline, run the one final test on the
reserved Phase 3 period, and paper trade prospectively.

`selection.py` writes the selection rule down as a record with a digest and picks a model by it from the variant log.
`manifest.py` pins everything a result depends on and refuses to go on when anything has changed. `final.py` runs the
selected variant once on `spec.PHASE_3_TEST`. `ledger.py` keeps the append-only, hash-chained paper-trading record and
compares it with the backtest by criteria set before it starts.

Graph learning is left out. RESEARCH.md allows the bounded GraphSAGE experiment only if Gate 2 gives a signal that costs
remove, and it is not built, so the candidates are the non-GNN baselines the research code runs. B4 is left out too: its
link weight is a function the caller passes, which no manifest can pin.

Nothing here places orders, talks to a broker or fetches prices; PLAN.md puts live execution out of scope. Outcomes are
computed from a `Panel` the caller supplies later. Everything made from a synthetic panel says so in its own record."""

# Research specification

**Draft, 27 November 2026 · not frozen.** Phase 0 item 11 in [`FEASIBILITY.md`](FEASIBILITY.md). It freezes when the
project owner signs it off, and only after the WRDS checks under item 1 have filled the fields marked **WRDS**. Once
frozen, a change is a new version with its reason, made before any Phase 2 test result is seen.

**Data access changed after this draft:** there is no WRDS, Bloomberg or LSEG access (`FEASIBILITY.md`, item 1). Every
field marked **WRDS** below needs a free or low-cost replacement, and the E2 benchmark must change. The owner chose to build
the graph first and settle these before Phase 2, so this specification stays a draft until then.

Everything here follows [`PLAN.md`](PLAN.md), Research method. Where the plan leaves a choice, this draft proposes one and
says why.

## Primary hypothesis

Automatically extracted customer-supplier links add predictive value for future excess returns beyond conventional links
and established factors.

**Primary comparison: E5 against E2.** Both use the same model, universe, dates, features and costs. They differ only in
the relationship data: E2 has conventional links, and E5 has conventional and extracted links combined.

| Field | Proposed | Why |
| --- | --- | --- |
| E2 benchmark | Compustat Customer Segments, named customers matched to Compustat firms (**WRDS**) | The standard conventional source (Cohen and Frazzini 2008). If unavailable, E2 becomes the rule-extracted links alone, and conclusions are limited to that benchmark. |
| Universe | US common stocks (CRSP share codes 10 and 11) on NYSE, Amex and Nasdaq, price at least $5 and in the top 80% of NYSE market capitalisation at formation, with historical membership | Liquid enough for the cost model; delisted firms stay in |
| Signal | S(i, t): equal-weighted mean of linked firms' excess returns over the lookback, separately for customers and suppliers | The plan's first signal; equal weights in the primary test |
| Links used | Only assertions available by the formation date (`available_at`, `linkgraph/store/`), status active or stale, not ended | Point-in-time graph |
| Target | Next 20-trading-day return minus the value-weighted return of the stock's historical Fama–French 49 industry | Market- and sector-adjusted, as the plan asks; the industry is the one in force at formation (**WRDS**: historical SIC) |
| Primary horizon | 20 trading days | The horizon of the customer-momentum literature, and long enough for costs to matter less |
| Lookback | 20 trading days, ending at formation | Last month's news, as a proxy |
| Formation | Monthly, at the close of the last trading day; entry at the next open; no overlap between holding periods | Non-overlapping periods keep the standard errors simple |
| Primary metric | Mean monthly incremental rank IC: the Spearman correlation of the target with the E5 signal, after removing the E2 signal and the controls by cross-sectional regression | Measures what E5 adds, not what links in general add |
| Primary test | One-sided t-test that the mean incremental rank IC is above zero, Newey–West standard errors with 3 lags, at the 5% level | Monthly ICs can still be autocorrelated |
| Controls | Own 1-month reversal, own 12-1 month momentum, 60-day volatility, log market capitalisation, Amihud illiquidity, industry | The plan's controls |
| Sample | Every month from 2014 to 2025 that has both graph coverage and market data, about 140 months (**WRDS**) | Bounded by the graph: Phase 1 must extract every year, not the three Phase 0 years |
| Test split | Train and develop on 2014–2020, Phase 2 test on 2021–2023, Phase 3 final test on 2024–2025, untouched until then | The plan's two reserved test sets |

## Secondary questions

Reported, never used to rescue a failed primary test. Each secondary test is adjusted with Holm's method across all of
them.

1. E3 against E2: extracted customer-supplier links alone.
2. Graph against no graph: financial factors plus graph features against factors alone, in a matched model.
3. Exposure weights instead of equal weights (B4).
4. Horizons of 1 and 5 trading days.
5. Each relationship type and direction separately (supplier to customer, customer to supplier).

## Portfolio and costs

Long-short quintiles on S within the pilot universe, value-weighted within each leg, rebalanced monthly. Costs: half the
quoted spread from CRSP daily bid and ask at entry and exit (**WRDS**), plus 5 basis points of commission and slippage each
way. An adverse case doubles both. Borrow costs are 50 basis points a year on the short leg in the base case, and 200 in the
adverse case.

## Power

With about 140 monthly periods and a monthly IC standard deviation near 0.10 for a few hundred stocks, the standard error of
the mean IC is about 0.10 / √140 ≈ 0.008. The smallest incremental IC this design detects with 80% power at the 5% level is
then about 0.02. **WRDS**: the number of stocks per month with at least one linked neighbour in both E2 and E5 sets the real
figure. If it is under 100, the pilot is underpowered and Gate 2 can only return inconclusive.

## Stopping rules

- The primary test runs once on the Phase 2 test period. A failed test is not rerun with other settings.
- Every variant tried during development is logged with its result, and counted in the multiple-testing adjustment.
- **Go** needs the primary test to pass, net Sharpe of at least 0.5 under base costs, and positive net returns under adverse
  costs. **Inconclusive** is a positive estimate that fails the test. **No-go** is anything else.

## Bounded graph-learning experiment

Allowed only if Gate 2 gives a signal that costs remove. Budget: 2 weeks of work and $200 of compute. Model: GraphSAGE on the
point-in-time graph, with the same features and target. Success: the net Sharpe ratio rises by at least 0.2 over the best
non-GNN model on the Phase 2 test period. Stop: either budget is spent, or the success criterion is not met on the first
complete run.

## Open before freezing

- [ ] Fields marked **WRDS** filled from the checks under `FEASIBILITY.md` item 1
- [ ] The E2 source confirmed, or the narrower benchmark adopted and the limit stated
- [ ] Extraction precision and recall from the sheets already labelled (`FEASIBILITY.md`), to decide whether E3 and E5 use rules, the LLM or both. No further sheet is labelled (`PLAN.md`, second amendment)
- [ ] Sign-off by the project owner

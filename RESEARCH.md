# Research specification

**Draft, redrafted 28 November 2026 · not frozen.** Phase 0 item 11 in [`FEASIBILITY.md`](FEASIBILITY.md). It freezes when
the project owner signs it off. Once frozen, a change is a new version with its reason, made before any Phase 2 test result
is seen.

**Why it was redrafted.** [`PLAN.md`](PLAN.md)'s third amendment removed the prices of single firms from the project. The
first draft tested whether linked firms predict each other's stock returns, with a universe of stocks, a portfolio and
costs. None of that can be run. This draft tests the graph on the industry returns of the Kenneth French Data Library, the
only returns the project uses. Where the plan leaves a choice, this draft proposes one and says why. No return has been
set against a signal to make it.

## Primary hypothesis

The links of the graph add predictive value for the future return of an industry, beyond the industry's own past return
and the market's.

**Primary comparison: the graph against no graph.** Both sides use the same industries, dates and controls. They differ
only in the customer signal, which one side has and the other does not. The plan's first primary comparison, extracted
links against conventional ones (E5 against E2), cannot be made: there is no conventional dataset, and the rules draw every
link in the graph, so E2, E3 and E5 are one set of links.

| Field | Proposed | Why |
| --- | --- | --- |
| Unit | One Fama–French industry (the library's 49) in one month | The library's returns are by industry; the 49 keep semiconductors apart from other electronics |
| Industry of a firm | The SIC code in the firm's SEC record, placed in the 49 by the library's own SIC definitions | Free, and the only classification on disk. It is today's code, not the code at each date: a known leak, stated in the plan |
| Primary industry | The industry that holds semiconductors (SIC 3674) | 43 of the 53 corpus registrants are in that one SIC code. No other SIC code has more than two |
| Links used | Supply relationships with assertions available by the formation date (`available_at`, `linkgraph/store/`), status active or stale, not ended, whose other end has a known industry | Point-in-time graph. A linked firm with no SEC record has no industry and adds nothing |
| Semantic filter | A link counts only from assertions the stored semantic check does not deny (`links_as_of`, `SCHEMA.md`, Check outcomes). One run, named by its model and prompt version, filters the whole sample. XBRL links, which the check does not cover, and claims judged wrong only in status stay | A real quote can still not state the link. The check's model is a present-day one and may know what happened after a filing: a known leak, as the plan says of extraction. Its prompt tells it to judge each claim only from its own passage, which may lessen the leak but does not remove it |
| Same-industry links | Left out of the signal | A customer in the firm's own industry repeats the industry's own momentum, which is a control |
| Customer signal S(k, t) | For each corpus firm in industry k, the equal-weighted mean, over its customers' industries other than k, of that industry's return less the market's over the lookback. S is the mean over the firms of k that have one | The plan's first signal with an industry's return in place of a firm's; equal weights in the primary test |
| Target | Industry k's value-weighted return less the market's over the 20 trading days after the formation day | Market-adjusted, as the plan asks. The library gives close-to-close returns, so the period starts at the formation close |
| Primary horizon | 20 trading days | The horizon of the customer-momentum literature |
| Lookback | 20 trading days, ending at formation | Last month's news, as a proxy |
| Formation | Monthly, at the close of the last trading day; no overlap between target periods | Non-overlapping periods keep the standard errors simple |
| Controls | The industry's own return less the market's over the lookback (reversal), over months 12 to 2 before formation (momentum), and its 60-day volatility | The plan's controls that an industry has. Size and liquidity are a firm's and are removed |
| Primary measure | The slope on S in a regression over time, for the primary industry, of the target on S and the controls | With one industry in the main there is nothing to rank across, so the plan's rank IC does not apply |
| Primary test | One-sided t-test that the slope is above zero, Newey–West standard errors with 3 lags, at the 5% level | Monthly returns can still be autocorrelated |
| Sample | Every month from 2010 to 2025 that has a customer signal | The filings run from 2009; the library's returns run from 1926 |
| Test split | Develop the code on made-up data only. Phase 2: the primary test, once, on 2010 to 2023. Phase 3: the final test, once, on 2024 and 2025 | The primary test fits nothing and tunes nothing, so no real month is needed for development. A model that is fitted (B5 and above) trains on 2010 to 2020 and is judged on 2021 to 2023 |

## Secondary questions

Reported, never used to rescue a failed primary test. Each secondary test is adjusted with Holm's method across all of
them.

1. The supplier signal: the industries of a firm's suppliers, in place of its customers.
2. Every other industry that holds a corpus firm, pooled with the primary one, with standard errors clustered by month.
3. Exposure weights instead of equal weights (B4).
4. Horizons of 1 and 5 trading days.
5. Same-industry links kept in the signal.

**Negative controls**, as the plan asks: the links removed (the no-graph side); the customers' industries shuffled among
the linked industries, keeping each firm's number of links; and the industry's own momentum alone.

## Power

Not measured: these come from the formula for the test of a correlation, with n the number of months. The months are a
ceiling, since a month with no customer signal drops out and those are not yet counted. The smallest
correlation between the signal and the target that the test finds with 80% power at the 5% level is about 2.49 / √n.

| Period | Months | Smallest correlation found with 80% power | Power if the true correlation is 0.10 | If 0.05 |
| --- | --- | --- | --- | --- |
| Phase 2, 2010 to 2023 | At most 168 | 0.19 | 36% | 16% |
| Phase 3, 2024 and 2025 | At most 24 | 0.51 | 12% | 8% |

The two true correlations in the table are examples, not estimates. A correlation of 0.19 between one month's signal and
the next month's return would be large for a lead-lag effect. So unless the effect is unusually large, the primary test
will not pass and Gate 2 will return inconclusive. Phase 3's 24 months cannot confirm anything by themselves:
its test can only agree or disagree in sign with Phase 2.

## Stopping rules

- The primary test runs once on the Phase 2 period. A failed test is not rerun with other settings.
- Every variant tried is logged with its result and counted in the multiple-testing adjustment.
- **Go** needs the primary test to pass. **Inconclusive** is a positive slope that fails the test. **No-go** is anything
  else. No result is stated net of costs, since nothing is traded.

## Removed with the prices

The universe of stocks and its price and size filters; execution at the next open; the long-short portfolio; the spread,
commission and borrow costs; the net Sharpe ratio; and the bounded graph-learning experiment, whose trigger was a signal
that costs remove.

## Open before freezing

- [ ] The library's SIC definitions for the 49 industries are not on disk. They are one more file from the same library.
      Until they are read, which industries the 9 SIC codes of the corpus fall in is not known, nor how many months
      have a customer signal.
- [ ] Which graph is tested. The only full graphs on disk are the old parser's: the graph of the 741 filings on the new
      parser was not built.
- [ ] Which semantic check run filters that graph, named by its model and prompt version. `semis_all.sqlite` stores none, so
      the research code refuses it until its links are checked and loaded again.
- [ ] The research code reads a panel of securities with prices. It has to read industry returns and build the signal
      above. Until then it runs only on its made-up market.
- [ ] `linkgraph/research/spec.py` still holds the first draft's values. Its guard closes only 2021 to 2025, and this
      draft tests 2010 to 2023, so the months before 2021 are not guarded. Widening the guard to every real month is the
      first change to the code, before any real return is read.
- [ ] Sign-off by the project owner.

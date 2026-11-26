# U5 lexical search

Date: 2026-11-04. Written before any ranking code existed. Results are added below once measured, and nothing above the results heading changes after that.

## Decisions set in advance

- **Search is a way in, not a source of truth.** It returns identifiers and the exact passage text, and rank says nothing about what a filing contains.
- **One filing per call,** on an in-memory SQLite FTS5 index built when asked. Building takes 2 to 31 ms on every filing in the corpus, so nothing is stored and nothing can go stale. Scores are not comparable between filings.
- **Query text has no syntax.** Words are quoted before they reach FTS5, so a query cannot use operators or cause a syntax error.
- **Table text is not searchable,** because passages do not expose it. No match never means a filing does not discuss something.

## Labels

Each filing gets 5 queries: 2 questions, 1 keyword query, and 2 paraphrases that avoid the distinctive words of the passages that answer them. Paraphrases exist because labels written from the text favour word matching.

- Labellers were separate agents, who read filings through a labelling tool that has no search, and who did not see any ranking.
- `dev` has 6 filings and 30 queries, and is used to choose settings. `holdout` has 12 filings and 60 queries, and is scored once.
- Anything unlabelled is unjudged, not irrelevant, so measured precision-style figures are lower bounds. U6 should judge the pooled results of all methods.

## Pass marks

**Required, on all filings and on every supported Python:**

| Check | Mark |
|---|---|
| Every result read back by its `narrative_id` gives identical text | 100% |
| Identical results across Python 3.10 to 3.14 | 100% |
| Hostile or malformed queries raise only `LinkgraphError`, or return normally | 100% |
| Scores agree with an independent BM25 calculation | within 1e-9 |

**Baseline, measured on `holdout` once,** overall and by query style. These are what U6 must beat, so a low figure does not fail U5.

| Metric | Meaning |
|---|---|
| Recall@5, Recall@10 | Share of a query's grade 2 passages in the top k |
| Hit@10 | Share of queries with any grade 2 passage in the top 10 |
| MRR | Reciprocal rank of the first grade 2 passage, within the top 50 |
| nDCG@10 | Gains of 3 for grade 2 and 1 for grade 1, against the best order of the labelled passages |

**One decision depends on them.** If overall Recall@10 is at least 0.70, agent guidance may offer search as a first step. Below that, it stays a supplement to listing and reading sections.

Settings are chosen on `dev` only, by nDCG@10: tokenizer, whether heading text is indexed, and whether heading passages are returned. Ties go to the simpler setting.

## Results

Search is built and meets every required mark. Measured on the holdout, it works when a query uses the filing's own words and mostly fails when it does not. Overall Recall@10 is 0.657, below the 0.70 set in advance, so **search stays a supplement to listing and reading sections,** and agent guidance says so.

### Holdout baseline for U6

60 queries on 12 filings, run once with labels locked at `5e85eea8…` and search code frozen at `b828c578…`.

| Queries | Count | Recall@5 | Recall@10 | Hit@10 | MRR | nDCG@10 |
|---|---:|---:|---:|---:|---:|---:|
| All | 60 | 0.561 | **0.657** | 0.700 | 0.490 | 0.490 |
| Keyword | 12 | 0.826 | 0.917 | 0.917 | 0.733 | 0.758 |
| Question | 24 | 0.799 | 0.896 | 0.958 | 0.702 | 0.674 |
| Paraphrase | 24 | 0.191 | 0.288 | 0.333 | 0.157 | 0.172 |

- **Uncertainty:** the 95% bootstrap intervals are 0.544 to 0.769 for Recall@10 and 0.401 to 0.580 for nDCG@10. The Recall@10 interval includes 0.70, so this result does not show search is clearly below the mark. The rule was set in advance, so the outcome stands.
- **The overall figure depends on the query mix.** Paraphrases were set at 40% of queries by design, not because that is how often agents will ask them.
- **The misses are about vocabulary.** 18 queries found no answer in the top 10: 16 paraphrases, 1 question and 1 keyword query. That gap is what U6 has to close.
- **Dev agreed with the holdout:** Recall@10 was 0.675 on dev, so the settings did not overfit noticeably.

### Settings chosen on dev

Stemmed tokens, a passage also matches on its headings, and headings are not returned as results. These gave nDCG@10 of 0.565.

| Setting | nDCG@10 | Effect |
|---|---:|---|
| Chosen | 0.565 | |
| Without stemming | 0.496 | The largest effect |
| Without heading matches | 0.522 | |
| With headings returned | 0.554 | Within noise on 30 queries |

### Required marks

| Check | Result | Scope |
|---|---|---|
| Results read back as identical text | Pass | Through the tools on Sherwin-Williams and synthetic filings. Directly against the passage list on every corpus filing |
| Identical across Python | Pass | Python 3.10 to 3.14, with SQLite 3.45 to 3.53, on all 90 labelled queries |
| Hostile and malformed queries | Pass | 27 chosen cases and 1,500 random ones, on synthetic passages |
| Scores agree with independent BM25 | Pass, worst 5e-10 | 70,686 scores. That worst case is the rounding to 9 places. The tokens are shared with SQLite, so this checks the formula and how it is called, not the tokenizer |

All 1,185 tests pass.

### What limits these figures

- **Labels are incomplete, so figures are lower bounds.** In the top 4 of the 18 misses, one unlabelled passage clearly answers its query: `small_mexco` passage 161, for `holdout_042`. I read only those top 4, so this is not an estimate of the undercount. U6 should judge the pooled results of every method.
- **One rule breach while labelling.** The holdout labeller once filtered JPMorgan's headings by word, against its instructions, and wrote a query from a note it found that way. It replaced that query, and no label from that read remains. It reported this before the labels were locked, and it did see that text.
- **Each split had one labeller and no second reader.** IDs were copied by hand. I read each query against its top labelled passages and found no mismatch, but that was after the run, and it was not every label.
- **Some labels cannot be reached.** Headings are not returned, and the holdout labels include 3 grade 2 and 11 grade 1 headings, which slightly lowers these figures. No query has only headings as its answers.
- **Lopsided labels.** Grade 2 passages per query run from 1 to 6, so a single miss moves a small query a lot.
- **Tables are not covered.** No query asks for table contents, and they cannot be searched.
- **Live check on one filing.** BM25 search ran through the real filing lookup for Sherwin-Williams on 2026-11-04. It gave the pinned digest `18129ba7…` and relevant passages from both the 10-K and its exhibit. The document hashes equal those of the earlier live run, so the filing's bytes probably came from the 24-hour cache.

### Found along the way

- **A page break can split a sentence between passages.** In Sherwin-Williams, one passage ends "the Company was in" and the next starts "compliance with the covenant". Neither answers alone, so this belongs on the list for the next `narrative` ruleset.
- **Words common in a filing carry almost no weight.** FTS5 gives any word found in over half of the passages a near-zero weight, so a query of only such words returns results in nearly arbitrary order. The tool's notice covers weak results in general.

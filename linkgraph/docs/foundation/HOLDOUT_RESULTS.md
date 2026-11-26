# Holdout test of `unstructured_v1`

**Correction:** the "8.8%" and "5.9%" figures below came from a rough regex that joined neighbouring cells, and they
overstated the problem. Measured per cell with `tables/parser.py`, `unstructured_v1` left 114 sentences alone in table rows
across all 18 documents, 0.33% of prose characters. See [V2_RESULTS.md](V2_RESULTS.md). The finding and the pass-mark misses
stand: the affected text was mostly footnotes, which is why recall fell. The original text is kept as written.

Date: 2026-11-04. Six held-back filings (7 documents, 7,943 blocks) from Exxon Mobil, Johnson & Johnson, Realty Income, Daily
Journal, Ford and Walmart, tested once.

## Verdict

**The ruleset's integrity held, but it failed on completeness: prose stored inside data tables never becomes readable text.**
Nothing is lost from the accounting, but `documents/passages/` would not see it. That missed two pass marks. Because note text is
something the plan needs from this layer, I recommend a new ruleset before starting U3.

The result is recorded as it stands. No rule changed after the run. Any fix is a new ruleset, and these filings now count as
seen, so a fix needs new holdout filings.

## How it was run

1. Recorded the frozen state: `documents/blocks/` source sha256 `8cacd64c…`.
2. Labelled the filings using a separate viewer and raw HTML, without running the block rules: 181 anchors and 23 section
   boundaries. Fine-print and table anchors were picked at random by script. The labels were then checked against the raw
   bytes.
3. Locked the labels: sha256 `d8ca31d6…`.
4. Ran once. The holdout script refuses a second run, and refuses a changed ruleset.

## Results

| Metric | Pass mark | Development | Holdout |
|---|---|---|---|
| Paragraph recall | >= 0.99 | 1.0 | 1.0 |
| Paragraph exact and typed | reported | 1.0 | 0.974 |
| Heading exact and typed (labelled) | reported | 0.987 | 1.0 |
| List items exact and typed | reported | 1.0 | 1.0 |
| **Footnote recall** | >= 0.95 | 1.0 | **0.786** |
| **Fine-print recall** | >= 0.95 | 1.0 | **0.792** |
| Table leakage | 0 | 0 of 8 | 0 of 35 |
| Order accuracy | 1.0 | 1.0 | 1.0 |
| Round trip, conservation, no overlap, unique IDs | 0 problems | 0 | 0 |
| Same digests on six Python versions | identical | identical | identical |
| lxml differential | no differences | none | none |
| Figure-rich tables in prose, by `tables/parser.py` | named exceptions only | 2 | 0 |

The invariants, the pinned parser and the lxml cross-check all held on filings they had never seen, including 2012 and 2017
documents and a very large one. Table leakage is the strongest result, because the test is over four times larger than in
development.

## Why it failed

**Footnotes stored as table rows.** Exxon puts footnotes in the same `<table>` as the figures they explain, so `(1) Other
Americas includes crude oil production...` is a row. The rules turn a data table into one empty block, so that sentence is
counted in `table_text` but never appears as prose. This explains all 3 footnote misses and 4 of the 5 fine-print misses, all
in Exxon. The fifth is a Ford job title in a table of officers, where staying in the table looks correct.

**Development had this too.** A rough regex count of sentence-like text inside data tables gives about 8.8% of prose characters
in the holdout and about 5.9% in development. These are estimates, and the pattern may also catch long row labels. Development
scored 1.0 only because none of its footnote labels landed on such a row. Labels are the weak point here: they only test what
they happen to sample.

## Other findings

- **Ford's running headers are typed as headings.** 85 of Ford's 356 headings are repeats of "Item 7. ... (continued)". 52
  exceed the 90-character limit on repeated-header detection. The artifact metric did not catch this, because long anchors are
  stored in a form it does not check.
- **Heading precision is unchanged.** In a random sample of 40, about 75% looked like real headings by my judgement. Five of
  the errors are those Ford headers, and five are cover or label text such as "One Johnson & Johnson Plaza". This matches the
  development estimate.
- **Labelled heading score does not reflect this.** 1.0 on labelled headings says they were found, not that other headings
  are real.
- **One paragraph typed as a heading.** A 197-character fully italic paragraph in Realty Income.

## Recommendation: `unstructured_v2`

1. Split sentence-like rows out of data tables into their own blocks, keeping their byte spans, so notes become readable while
   figures stay in the table.
2. Detect repeated page headers by repetition and position, with no 90-character limit.
3. Treat long fully styled text as a paragraph unless it is short enough to be a title.
4. Add labels targeting notes inside tables, in the filings now seen, which join development.
5. Fetch new holdout filings and test once more.

The alternative is to accept `unstructured_v1` and start U3 with this limit recorded. That is quicker, but narrative would miss
notes stored in tables, and retrofitting them later changes every block ID in affected documents.

## Reproduce

Labels can be rechecked against the pinned bytes with `annotation/check_labels.py`. The run itself is deliberately not
repeatable, and its full record was saved with the run.

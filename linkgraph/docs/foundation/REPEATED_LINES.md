# Repeated lines: measuring what the page-furniture rule drops

Date: 2026-11-08. A measurement, not a holdout. The ten filings here were fetched and labelled for the one-time holdout of
`unstructured_v4`, which missed its mark and was not released.
They have been seen since, so the measurement can be run again, and a later ruleset is measured against the same labels by
recording a new file.

## The fault

`unstructured_v3` treats a line as page furniture when it is at most 160 characters long, its text with digits masked
occurs at least four times in the document, and that copy sits within three blocks of a page break or page number. Real
content is dropped this way: Apple's Item 14 sentence, which also stands under Items 11 to 13, comes out as furniture because
a page ends after it, and the item is then empty and typed `content` instead of `pointer`. Recorded as a known limit in
[U8_RELEASE.md](U8_RELEASE.md).

The metrics the project had could not see this. A label counts as found when its text is in some block, and three copies
out of four pass.

## The labels

`repeated` labels give how many copies of a line are not cells of a data table (`occurrences`) and how many of those are
the filing's own text (`content`); the rest are page furniture. Written by ten agents, one per filing, that were given only
the labelling instructions for the `v4` holdout and their own filing, and were told not to
look at how either layer works. The worklist came from `annotation/repeated_lines.py`, which reads raw bytes and knows nothing
of the rules; the one test of furniture was whether the line would still be there if the document had no page breaks.

| | Count |
|---|---|
| Filings | 10: Disney, PepsiCo, Allstate, Capital One, Southern Company, Adobe, Starbucks, Lockheed Martin (2006), McCormick (2011, with EX-13), Shell (20-F) |
| Repeated lines | 77 labels: 389 content copies and 3,046 furniture copies |
| Other anchors | 51 paragraphs, 30 footnotes, 28 fine print, 40 table exclusions, 20 order pairs, 30 headings, 20 list items |
| Section boundaries | 171, of which 41 are pointers |

Labels sha256 `00a19ccc…`. Every label's text was checked against the pinned bytes with `annotation/check_labels.py`.

## The scoring

`benchmarks/parsing/score.py`, `score_repeated`. Each copy is judged by the block that covers it in the source, not by matching text:
a content copy is lost only when it lies in a `page_artifact` block, and a furniture copy is left in only when it lies in a
prose block. A copy inside a table block is neither. A label gives counts, so counts are compared: page artifacts beyond the
furniture count are content lost, prose copies beyond the content count are furniture left in.

## `unstructured_v3`, recorded

Recorded by the repeated-lines benchmark. The marks are the `v4` holdout's, kept for reference.

| Metric | Reference mark | `v3` |
|---|---|---|
| **Repeated-content recall** | >= 0.95 | **0.913** (355 of 389) |
| Furniture removal | >= 0.95 | 0.976 (2,974 of 3,046) |
| Pointer roles | >= 0.95 | 0.951 (39 of 41) |
| **Paragraph recall** | >= 0.99 | **0.961** (49 of 51) |
| Footnote recall | >= 0.95 | 0.967 |
| **Fine-print recall** | >= 0.95 | **0.893** (25 of 28) |
| Table leakage | 0 | 0 of 40 |
| Order accuracy | 1.0 | 1.0 |
| Labelled section starts | >= 0.95 | 0.983 |
| **Labelled passages in the right section** | >= 0.95 | **0.884** (38 of 43) |
| Invariant problems, both layers | 0 | 0 |

34 content copies are lost, in two ways: a line that is a running header on most pages and content on a few (a company's
name above each statement and at the top of every continuation page), which a rule that decides per line of text cannot
separate; and content that mostly happens to sit beside a page break (a subheading used once per segment). The other three
missed marks are known limits that predate this: paragraphs split by page breaks or by one-line-per-block layout, fine print
stored as two blocks, and Item 8.

`unstructured_v4`, which required a strict majority of a line's copies at a page break, kept 361 of 389 on the same labels.

## Keeping the filings apart

The split `holdout_v4` is in `HELD_OUT` in `benchmarks/parsing/run.py`. The release record, the table audit and the search tests skip it, so no recorded whole-corpus
result changed when these filings were fetched.

## To measure a later ruleset

Change the rules, then record the repeated-lines benchmark again. The record is named after the ruleset, and a test fails
when the record on disk is not for the current rules or labels. A ruleset that is to
replace `v3` still needs a holdout on filings nobody has seen, as the design requires; these ten no longer qualify.

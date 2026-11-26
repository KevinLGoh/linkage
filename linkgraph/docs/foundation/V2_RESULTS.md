# `unstructured_v2`: results

Date: 2026-11-04. **The second holdout has run once: see the next section.** No rule changed after it.

## Second holdout

Nine new filings (10 documents, 18,291 blocks) from issuers not used anywhere else: Chevron, Alphabet, Pfizer, Bank of America,
Simon Property, United-Guardian, IBM (2009), Hormel (with its EX-13) and BP. Labels were written without running the rules and
locked before the single run: 239 anchors and 25 section boundaries, sha256 `08113a82…`. Source sha256 `47fbc04d…`.

**The fix for `unstructured_v1`'s failure held on unseen filings, but one pass mark was missed: paragraph recall, on a single
filing.** No text was lost in that miss.

| Metric | Pass mark | `v1`, first holdout | `v2`, second holdout |
|---|---|---|---|
| **Paragraph recall** | >= 0.99 | 1.0 | **0.958** (46 of 48) |
| Footnote recall | >= 0.95 | 0.786 | 1.0 (16 of 16) |
| Fine-print recall | >= 0.95 | 0.792 | 0.963 (26 of 27) |
| Table leakage | 0 | 0 of 35 | 0 of 45 |
| Order accuracy | 1.0 | 1.0 | 1.0 |
| Round trip, conservation, no overlap, unique IDs | 0 problems | 0 | 0 |
| Same digests on six Python versions | identical | identical | identical |
| Figure-rich tables in prose, by `tables/parser.py` | named exceptions only | 0 | 0 |
| Heading exact and typed (labelled) | reported | 1.0 | 0.925 |
| Broad table-note metric | reported | not measured | 0.367 |

### What was missed

- **Both paragraph misses are BP.** BP's 20-F has one element per printed line, in columns of different widths. Its paragraphs
  were split, not lost: one breaks before its last line, and one breaks after a semicolon. The rule compares each line with a
  single measure for the whole document, and this document has no single measure. All 46 labelled paragraphs in the other nine
  filings are exact. BP had only two paragraph labels, so 0.958 is a coarse number; BP's true rate is not well measured.
- **A heading split by a line break.** Pfizer's Item 2 heading comes out as two heading blocks, "…RESULTS OF" and "OPERATIONS".
  This also costs one section-heading match.
- **Lettered headings typed as footnotes.** Hormel's "(a) General Development of Business" and "(b) Segments".
- **Footnote not typed.** One BP note of the form "a Data as at…" is found but not typed as a footnote.
- **One fine-print miss.** A Pfizer comment beside figures, which stays in its table by design.

### lxml

Conda's lxml 5.2.1 differed on IBM and Hormel, recorded in the result file. lxml 6.1.3 agrees on all 10 documents. IBM's file
has 50 `&#1xx;` character references and no raw control bytes. Older libxml2 returns a control character for these, while HTML5
and stdlib give the intended character. The cross-check should be read with lxml 6.1.3 or later.

### Headings

In a random sample of 40, about 80% looked like real headings by my judgement, matching development. Errors include "PO Box
43304, Providence, RI", "bp.com/biodiversity" and "Austin, Minnesota". BP alone has 1,647 headings.

### Recommendation

**Accept `unstructured_v2` and start U3, with the miss recorded.** The design already treats 20-F as unsupported in `documents/passages/`
and requires only that its blocks validate, which they do. Fixing BP properly would use the page geometry in its markup and
would need a third holdout, for a form outside the first narrative scope. This is a judgement call: the pass mark stays recorded
as failed, and it is not waived by excluding BP.

Before relying on one-element-per-line documents, build `unstructured_v3` on their geometry. `documents/passages/` should treat `heading`
as a candidate, and should expect a heading to span two blocks.

## Development results

Scored on 18 development documents and 24,363 blocks, which include the six filings that tested `unstructured_v1`. These scores
show fit, because the rules were corrected against these filings.

## What changed from `unstructured_v1`

| Change | Why |
|---|---|
| Rows holding only prose in a data table become their own `footnote` blocks, with a `table_note` signal. A note between figures splits the table, so blocks stay in source order | Exxon's footnotes were invisible to prose |
| A short lead cell such as `Note 6.` or a marker does not stop a row being a note. A figure beside the text does | Realty Income's notes, and keeping bios and exhibit lists tabular |
| Repeated headers are detected up to 160 characters, and repeated "(continued)" lines wherever they fall | 85 of Ford's headings were running headers |
| Notes are never classed as page furniture | A bug in the first attempt at the row above: repeated footnotes near page numbers were marked as furniture |
| Bare years, parenthetical labels, glossary entries, and long passages in italics are no longer headings | Errors found by sampling |

## Results

| Metric | Pass mark | `v1` on its holdout | `v2` on development |
|---|---|---|---|
| Paragraph recall | >= 0.99 | 1.0 | 1.0 |
| Footnote recall | >= 0.95 | 0.786 | 1.0 |
| Fine-print recall | >= 0.95 | 0.792 | 0.961 |
| Table leakage | 0 | 0 of 35 | 0 of 98 |
| Order accuracy | 1.0 | 1.0 | 1.0 |
| Round trip, conservation, no overlap, unique IDs | 0 problems | 0 | 0 |
| lxml differential | no differences | none | none |
| Same digests, Python 3.10.22 to 3.14.10 | identical | identical | identical |

The two fine-print misses are a repeated TSMC line, now kept as page furniture, and a Ford job title in a table of officers.

## How much prose stays in tables

Measured per cell with `tables/parser.py`, over the same filings:

| | `unstructured_v1` | `unstructured_v2` |
|---|---|---|
| Sentences alone in a table row | 114 cells, 0.33% of prose characters | **0** |
| Sentences beside other cells | 157 cells, 0.62% | 132 cells, 0.52% |

What remains is mostly exhibit lists, officer biographies beside an age, and row labels. I left these in tables on purpose,
because they are tabular. If `documents/passages/` needs officer biographies, this rule would have to change.

**Broad table-note metric: 0.316.** I sampled 38 sentences from figure tables, wider than the rule, so the test could not be
circular. Of the 26 not in prose, most are the exhibit and biography rows above. This is reported, not a pass mark, because it
counts rows I chose to leave tabular. One non-tabular example does remain: a JNJ sentence that is a row label beside figures.

## Known limits

- **Heading precision is still only about 80%,** by my reading of a random sample of 38. Errors include signatures ("/s/ Tamala
  L. McComic") and cover text. I stopped tuning here, because more rules aimed at samples would be overfitting. `documents/passages/`
  should keep treating `heading` as a candidate.
- **A note beside a figure stays in the table,** by design.
- **One-`div`-per-line documents remain approximate,** as in `unstructured_v1`.
- **Labels are mine and unreviewed.**

## How the second holdout was chosen

Issuers are named in `HOLDOUT_SLOTS` in `annotation/fetch_corpus.py`, fixed before the rules were frozen. Chevron was included
deliberately, as an energy peer likely to format tables like Exxon. It scored 5 of 5 on table notes. The holdout script
refuses any source other than the frozen hash, and refuses a second run.

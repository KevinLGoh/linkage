# U2 canonical blocks: results

Date: 2026-11-04. Ruleset `unstructured_v1`, scored on the 10 development filings (11 documents, 16,265 blocks). The
holdout was not opened.

## Summary

`documents/blocks/` now turns a filing document into ordered, source-traceable blocks, with stable IDs and an account of
everything left out. All invariants hold on all development documents, and output is byte-identical on Python 3.10 to 3.14.

**These scores measure fit, not accuracy on new filings.** The rules were written and corrected against these same
filings. Only the holdout can show how they generalise.

**The holdout has since run:** see [HOLDOUT_RESULTS.md](HOLDOUT_RESULTS.md). It found a gap these scores could not show.

## Results

| Check | Result |
|---|---|
| Round trip: block text reproduces from its byte span | 0 problems, 11 of 11 documents |
| Conservation: every text character accounted for | 0 problems, 11 of 11 |
| Order, no overlapping spans, unique block IDs | 0 problems, 11 of 11 |
| Same digests on Python 3.10.22, 3.11.11, 3.12.5, 3.12.7, 3.13.18, 3.14.10 | identical |
| Same outcome on 27 malformed cases, same six Pythons | identical |
| lxml differential, block types and text | no differences, lxml 5.2.1 and 6.1.3 |
| Labelled paragraphs, list items, footnotes: exact and typed | 1.0 |
| Labelled headings: exact and typed | 0.987 (one miss, in Travelers) |
| Fine-print recall, 27 anchors chosen from raw HTML | 1.0 |
| Table leakage, labelled cases | 0 of 8 |
| Figure-rich tables per `tables/parser.py` | 906 whole in a data block, 26 with rows inside data blocks, 4 unmatched with no rows in prose, 2 in prose |

The two tables in prose are biography tables in Intel and Boeing, where the "figure" is an age beside long text. Treating
them as text is correct, and the test names them as the only exceptions.

## The pinned parser

**`documents/blocks/_html_parser.py` is a copy of CPython 3.14.10's `html.parser`.** U1 chose the standard library's parser,
and U2 found that it is not one parser: patch releases behave differently. On malformed input, 3.11.11 and 3.12.7 differ
from 3.10.22, 3.13.18 and 3.14.10 in 10 of 27 tested cases. Real development filings did not trigger this, but the design
requires the same bytes to give the same digest on every supported Python, so relying on that would be luck.

- **Gained:** output no longer depends on the interpreter, and a Python upgrade cannot change canonical data.
- **Cost:** this code reads untrusted input, and it no longer gets upstream fixes automatically. Security fixes to
  `html.parser` must now be reviewed and adopted by hand. A test pins the file's digest, so any change is deliberate.
- **Edits from upstream:** one behavioural change, reporting discarded input. Two compatibility edits, documented at the
  top of the file. The first of these, `\z` to `\Z`, fixes a crash on `<plaintext>` below Python 3.14.

## Bugs found by these checks

Each of these would have been invisible to the labelled scores:

| Found by | Bug |
|---|---|
| Running newer Pythons | My builder overwrote a private `HTMLParser._pending` attribute, crashing every patched Python |
| Comparing Pythons on malformed input | The behaviour split described above, and later the `<plaintext>` crash in the vendored copy |
| Malformed cases | Broken markup could swallow the rest of a document with no record. It is now reported in `excluded` |
| Conservation | Table text with no cell, such as captions and stray text, was being dropped |
| Round trip | Hidden inline elements inside a block. Exclusions are now subtracted, confirming U1's suspected cause |
| Random sampling | Names and page labels typed as headings, TSMC fragments in narrow columns, weight-600 bold unrecognised |
| lxml differential | Older libxml2 gives a raw control character for `&#146;`. The cause was outside my rules, and the check now normalises it |

## Known limits

- **Heading precision is mediocre.** Labels show 0.987, but that only measures recall of chosen headings. Reading two random
  samples of 38 after the final rule change, roughly 76% to 82% looked like real headings by my judgement. Common errors are
  glossary lines ("FDIC: Federal Deposit Insurance Corporation"), column labels ("(in millions)", "2025"), and place names.
  `documents/passages/` should treat `heading` as a candidate, and read `signals`, not as a fact. Heading recall on unlabelled text
  is not measured.
- **One-`div`-per-line documents remain approximate.** A paragraph whose last line fills the column merges with the next
  paragraph, because the markup gives no paragraph boundary. TSMC is the one such document here. The page geometry that
  could settle this has not been used.
- **Footnote and enumeration look alike.** A `(a)` clause in legal text is typed as a footnote.
- **Paragraphs split by a page break stay split.** This is by design: merging them is left to `documents/passages/`.
- **Labels are starter labels I chose, with no human review.**

## What changed from the U0 design

- Encoding is detected by a fixed order, rather than trusted from the document's declaration.
- Duplicate rate is replaced by a no-overlap invariant. U1 showed that repeated wording is mostly genuine, so the old metric
  could not fail for the right reason. The U1 pass mark stays recorded as failed.
- Layout tables emit no `table` block. Their rows become text blocks with a `layout_table` signal.
- `excluded` also covers comments, declarations and discarded markup.

## Tests

The architecture test is repaired: 95 tests pass, and it enforces the layer rules. I removed its evidence-closure section
and its migration-map tests, which needed files this project lacks.

Across the block tests, the block corpus tests, the U1 benchmark tests, the benchmark corpus tests and the architecture
test, all tests pass on all six Pythons, with some skipped where lxml is absent. The legacy full test run still has 10
errors, and the identity and characterisation tests still fail at import, all from missing files.

## Reproduce

The figures above come from the U2 benchmark run and the block and block corpus tests.

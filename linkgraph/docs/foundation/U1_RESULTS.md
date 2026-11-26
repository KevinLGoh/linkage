# U1 parser benchmark: results

Date: 2026-11-04. Scored on the 10 development filings (11 documents). The holdout was not opened.

## Correction (U2)

U2 found two statements below to be incomplete. They are kept as written, and the correction is here:

- **"On malformed input it kept text where lxml silently lost it."** This holds only on older Python patch releases such
  as 3.11.11 and 3.12.7. On 3.10.22, 3.13.18 and 3.14.10, the standard library also loses the unclosed-quote case, as lxml
  does. The other two reasons for the recommendation stand: byte positions and no dependencies.
- **"Same digest on Python 3.11.11 and 3.12.5"** was true but gave false comfort, because those releases share older parser
  behaviour. `html.parser` differs across patch levels in 10 of 27 malformed cases.

U2 therefore pins a copy of the parser. See [U2_RESULTS.md](U2_RESULTS.md).

## Recommendation

**Use stdlib `html.parser` as the canonical parser for `documents/blocks/`. Keep lxml as a development-only cross-check.**
Do not build a hybrid, and do not use Edgartools to produce canonical blocks.

On these filings all three tree parsers produced identical blocks, so text quality does not separate them. The standard
library wins on the other criteria:

1. It is the only candidate that can report byte positions, so it is the only one able to meet the provenance contract.
2. It adds no dependencies.
3. On malformed input it kept text where lxml silently lost it.

The plan expected a hybrid to win. The evidence does not support one, because a second parser would add no text.

## Results

| Metric | Pass mark | stdlib | lxml | BeautifulSoup | Edgartools |
|---|---|---|---|---|---|
| Paragraph recall | >= 0.99 | 1.0 | 1.0 | 1.0 | **0.952** |
| Paragraph exact and correctly typed | reported | 1.0 | 1.0 | 1.0 | 0.841 |
| Heading exact and correctly typed | reported | 0.987 | 0.987 | 0.987 | 0.481 |
| List items correctly typed | reported | 1.0 | 1.0 | 1.0 | 0.0 |
| Footnote recall | >= 0.95 | 1.0 | 1.0 | 1.0 | **0.714** |
| Fine-print recall | >= 0.95 | not tested | not tested | not tested | not tested |
| Table leakage, labelled cases | 0 of 8 | 0 | 0 | 0 | 0 |
| Prose blocks that are mostly numbers | reported | 45 | 45 | 45 | 49 |
| Order accuracy | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 |
| Duplicate rate | <= 0.5% | **1.32%** | **1.32%** | **1.32%** | **1.46%** |
| Blocks with a verifiable byte span | 1.0 | **0.9999** | **0** | **0** | **0** |
| Page furniture left in prose | reported | 1 | 1 | 1 | 237 |
| Same digest, two processes | identical | yes | yes | yes | yes |
| Same digest, Python 3.11.11 and 3.12.5 | identical | yes | not run | not run | not run |
| Time, all documents | reported | 6.5 s | 4.8 s | 11.3 s | 19.0 s |
| Peak memory, including scoring | reported | 203 MB | 245 MB | 291 MB | 389 MB |
| Dependencies added | reported | 0 | 1 | 2 | 22 direct, about 40 installed |

Bold marks a failed pass mark. No candidate passes every mark. Raw results were recorded with each run.

### The two marks stdlib misses

- **Duplicate rate.** Every candidate fails at a similar level, and the repeats inspected are mostly genuine, such as the
  auditor's report heading and "The information required by this Item will be included in the 2027 Proxy". Some are not
  prose at all, such as ruling lines of underscores in Travelers. The metric cannot tell real repetition from a parser
  artefact, so it does not separate candidates. The pass mark is left as written and recorded as failed. U2 should replace
  the metric with one based on repeated source spans, which can only catch real duplication.
- **Byte spans.** 15,570 of 15,571 blocks verify. The exception is a Mexco paragraph with a character inside the block's
  span that is excluded from its text. The cause looks like a hidden inline element, but this has not been confirmed. U2's
  round-trip check must account for exclusions inside a span.

## Where parsers actually differ

- **Tree parsers on real filings:** blocks and types were identical on all 11 documents.
- **Malformed input:** of 21 synthetic cases, five differed.

| Case | stdlib | lxml | BeautifulSoup |
|---|---|---|---|
| 3,000 nested `div`s | text kept | **no output** | text kept |
| Unclosed attribute quote | text kept, with some markup as text | **no output** | same as stdlib |
| `<![CDATA[...]]>` | dropped at first; kept after a fix to the adapter | dropped | kept |
| NUL byte | kept | replaced with U+FFFD | kept |
| Unknown entity `&nosuch;` | kept | kept | semicolon removed |

These cases are synthetic, and none is known to occur in the corpus. They matter because lxml gave no error, so the loss
would go unnoticed.

## Edgartools

Edgartools is a real document product, not just a parser, so these results are narrower than they may look:

- **Failures that matter here:** no source positions, so it cannot meet the provenance contract. TSMC's one-`div`-per-line
  markup is not rebuilt into paragraphs, so all three labelled TSMC paragraphs are missed. 237 running headers and footers
  stay in its text.
- **Not its goal:** it has no list-item or footnote types in the blocks I walked, so those 0.0 scores reflect a different
  design rather than bad parsing.
- **Sections:** it has section logic that my rules lack. With `parse_html` and the form set, 14 of 33 labelled sections
  came back with text, and 12 started at the labelled heading. Several were empty, including Apple's Item 1 and Item 7, and
  Boeing's `business` section contained Item 11. **This does not test its network-based Filing API, which may do better.**
  It is worth revisiting as a comparison at U3, not as a runtime dependency.

Its output was also deterministic across two runs.

## How far to trust this

- **My rules were written after reading these filings.** Near-perfect scores for the tree parsers show the rules fit the
  development set, not that they will work on unseen filings. The holdout exists to test that. Edgartools had no such
  advantage, so the stdlib-versus-Edgartools gap is overstated, especially on typing.
- **The parser ranking is unaffected by this**, because the tree parsers share the same rules.
- **The labels are unreviewed starter labels**, and I chose them using a viewer built on `html.parser`. Agreement from
  lxml, an independent parser, reduces that concern for text, but not for types.
- **Thin coverage:** 8 table-leak anchors, and no fine-print anchors, so that metric is untested. There are still 45
  mostly-numeric prose blocks, which the labels do not cover and which U2 should inspect.
- **Python versions:** only 3.11.11, 3.12.5 and 3.12.7 were run. 3.10, 3.13 and 3.14 are untested, and that is where
  `html.parser` behaviour is most likely to change.
- **Bugs found while auditing:** the first run contained errors in my own instrument, and these numbers come from the run
  after fixing them. `white-space:pre` also matched `pre-wrap`, `<hr>` in table cells was read as a page break, the
  Edgartools adapter lost nested headings and credited section names unfairly, and CDATA text was dropped. The rule and
  CDATA fixes have regression tests. The two Edgartools fixes do not, because the test suite does not depend on it.

## What U2 needs

1. Repair the architecture test, so the layer rules are enforced before new packages are added.
2. Move the block rules from the benchmark into `documents/blocks/` as `unstructured_v1`, using this benchmark as the regression
   base.
3. Run lxml as a development-only differential test on every corpus filing, reporting any difference in blocks.
4. Test determinism on Python 3.10, 3.13 and 3.14.
5. Replace the duplicate metric, add fine-print labels, and inspect the 45 numeric prose blocks.
6. Run the holdout once, only after the ruleset is frozen.

## Reproduce

Run from `linkage/`, with `lxml`, `beautifulsoup4` and `edgartools` installed for those
candidates. Set `EDGAR_LOCAL_DATA_DIR` for Edgartools, which otherwise creates `~/.edgar` on import.

```bash
python3 -m linkgraph.benchmarks.parsing.run --candidate stdlib --out results/stdlib.json
```

Edgartools' section names were scored by a separate script.

Versions used: lxml 6.1.3, beautifulsoup4 4.15.0, edgartools 5.62.1, Python 3.12.7.

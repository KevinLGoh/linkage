# Document foundation: U0 scope and contracts

Status: U5 search is measured in [U5_SEARCH.md](U5_SEARCH.md), and U6 compared learned retrieval with it in [U6_RETRIEVAL.md](U6_RETRIEVAL.md). `unstructured_v2` is frozen and has run its one-time holdout, missing one pass mark on a single filing ([V2_RESULTS.md](V2_RESULTS.md)). `unstructured_v1` is superseded ([HOLDOUT_RESULTS.md](HOLDOUT_RESULTS.md)). Both holdouts now count as seen.

This project stands alone and has no dependency on any other checkout.

## 1. Goal

Convert a filing document into ordered, source-traceable content blocks without assigning financial meaning.

```text
sources/sec/ Document (bytes + digest)
    -> documents/blocks/ UnstructuredDocument (ordered blocks)
    -> documents/passages/ NarrativeDocument (sections, hierarchy)     later: U3
    -> search/                                                         U5 built, U6 later
```

Canonical layers (`sources/sec/`, `tables/`, `xbrl/`, `documents/blocks/`, `documents/passages/`) are deterministic. Learned models may rank or
interpret canonical data, but never define it.

## 2. Scope

In scope for U0 to U2:

- HTML and iXBRL primary documents and HTML exhibits, one `Document` at a time
- blocks: `heading`, `paragraph`, `list_item`, `footnote`, `caption`, `text`, `table`, `page_artifact`
- source locations, block order, and accounting for everything excluded

Out of scope until later stages:

- section names such as Item 7 or MD&A (U3)
- search, embeddings, BM25 (U5, U6)
- LLM extraction, sentiment, knowledge graphs, HyDE, multi-query expansion (not planned for v1)
- pre-2001 plain-text filings and PDFs: refused with a clear error, never parsed as HTML. Plain-text exhibits were added later,
  under their own ruleset, `plaintext_v3` (PLAINTEXT.md)

## 3. Layer rules

| Layer | May import | Must not know |
|---|---|---|
| `sources/sec/` | `core/refs.py`, `core/errors.py` | any block, section or financial concept |
| `documents/blocks/` | `sources/sec/`, `core/refs.py`, `core/errors.py` | sections, financial meaning, `tables/`, `xbrl/` |
| `documents/passages/` | `documents/blocks/`, `sources/sec/`, `core/refs.py`, `core/errors.py` | `tables/`, `xbrl/`, `search/`, any model |
| `search/` | `documents/passages/`, `sources/sec/`, `core/refs.py`, `core/errors.py` | `tables/`, `xbrl/` |

`annotation/` and `benchmarks/` are tooling. They may read the product, but no product module may import them, and the product
is standard library only, apart from the optional search in `search/dense.py` ([DENSE_EXTRA.md](DENSE_EXTRA.md)). An architecture test enforces both, and also keeps financial and section vocabulary out of
`documents/blocks/`.

`documents/blocks/` and `tables/parser.py` both read tables and cannot import each other, so agreement between them is checked by
a corpus test (section 8), not by shared code.

## 4. Data contract

```python
@dataclass(frozen=True)
class SourceSpan:
    start: int              # byte offset into Document.content, inclusive
    end: int                # byte offset, exclusive
    dom_path: str           # for example /html[1]/body[1]/div[417]/span[2]

@dataclass(frozen=True)
class UnstructuredBlock:
    block_id: str
    order: int              # 0-based position in the document
    block_type: str         # closed domain, section 2
    text: str               # empty for a data table
    text_sha256: str
    span: SourceSpan
    signals: Mapping        # bold, italic, centred, font_size, heading_tag, list_marker, ...
    table: TableInfo | None # rows, columns and text characters of a data table; None for every other block

@dataclass(frozen=True)
class UnstructuredDocument:
    source: SourceRef       # role is primary_html or exhibit
    ruleset: str            # for example unstructured_v1
    blocks: tuple[UnstructuredBlock, ...]
    encoding: str           # utf-8, cp1252 or latin-1
    excluded: tuple[Exclusion, ...]   # reason, span and character count of everything left out
    digest: str             # SHA-256 of the canonical JSON of the fields above
```

Decisions behind this shape:

- **Byte spans are the primary location.** They are independent of the parser and can be checked against the document's
  SHA-256. `dom_path` is a convenience. Whether a parser can report offsets at all is a U1 measurement.
- **`block_id` is `sha256(document digest | ruleset | start | end)`, truncated to 16 hex characters.** Ordinals such as
  `P317` shift when the parser changes. This ID shifts only when the bytes or the ruleset change, and then visibly.
- **`SourceRef` is unchanged.** Locations sit beside it, because it describes a document rather than a position.
- **`signals` are recorded, not interpreted.** Filings usually mark headings with styled `div` and `span` elements rather
  than `h1` to `h6`. U2 records the evidence, and `heading` is a rule over it.

## 5. Normalisation

- Decode as strict UTF-8, else cp1252, else latin-1, recording the encoding used. Bytes are never replaced. Declared
  encodings are not trusted, because they are often wrong in filings.
- Convert NBSP to a space and collapse whitespace runs. Remove soft hyphens.
- No case folding, no NFKC, no repair of words split by the source.
- Inline elements, including iXBRL wrappers such as `ix:nonNumeric`, keep their text and do not end a block.
- `ix:header`, `head`, `script`, `style` and elements hidden by inline style or the `hidden` attribute are excluded and
  recorded in `excluded`.
- Comments, declarations and incomplete markup discarded at end of input never reach the tree. They are also recorded in
  `excluded`, so a broken tag or comment that swallows text cannot do so silently.

## 6. Cases the block model must handle

| Case | Why it matters | Rule |
|---|---|---|
| Layout tables | Filers often put bullets and headings in `table` elements, so dropping all tables loses prose | Classify each table as `layout` or `data`; layout tables yield text blocks, data tables yield one empty `table` block |
| Page furniture | Page numbers and repeated "Table of Contents" links split prose | Keep as `page_artifact` so nothing disappears; `documents/passages/` skips them |
| Paragraphs split across pages | One paragraph becomes two blocks | Stays split here; merging is a `documents/passages/` decision, and it records its source block IDs |
| `display:none` content and duplicated DOM nodes | Hidden text must not read as prose | Excluded and accounted for; exact duplicates are reported, not removed |
| Text in iXBRL text-block facts | Notes can be wrapped whole, sometimes escaped | Read through the wrapper; never parse escaped content twice |
| Source newlines inside text | Boeing 2005 wraps one paragraph over several source lines | A newline in text is whitespace and never ends a block |
| Bullets in three forms | Literal bullet text (Apple), bullet in one table cell and text in the next (Boeing, Mexco, Intel), or a bullet alone on a line before its text (Sherwin-Williams) | All three produce `list_item` |
| Furniture inside layout tables | Sherwin-Williams EX-13 puts page numbers and a running "MANAGEMENT'S DISCUSSION AND ANALYSIS OF" title in tables on every page; it reads like a section heading | Repeated page-boundary text is `page_artifact`, including inside layout tables |
| Paragraph split by a page furniture block | Apple footers and Sherwin-Williams running titles fall mid-section, and one Sherwin-Williams sentence continues after the page break | Order is preserved across the artifact; merging stays with `documents/passages/` |
| One element per printed line | TSMC's 20-F has about 32,000 `div`s and no `p` or `br`, with one `div` for each printed line | Blocks cannot be one per element; `documents/blocks/` must rebuild paragraphs from lines, using spacing and style, and record every source span |
| Running headers named like sections | Intel repeats "Risk Factors" and "MD&A" at page boundaries; JPMorgan repeats its form footer 286 times and Travelers its company header 87 times | Classify by repetition and page position, not wording, so a real heading with the same words survives |
| Markers on their own line | Microsoft puts `•` and `(a)` alone on the line before their text | The marker joins the following text in one block |
| Genuine repeated prose | Boeing repeats "We operate in six principal segments" in Item 1 and Item 7 | Never remove duplicates by text; ground-truth order anchors must use unique text |

Known concerns for `documents/passages/`, recorded here so U2 does not block them:

- MD&A can be incorporated by reference from an exhibit, so `NarrativeDocument` must be scoped to a filing and span
  several `UnstructuredDocument`s. Confirmed: Sherwin-Williams' 2018 Item 7 is a one-paragraph pointer to its EX-13.
- Item lists vary by year and issuer. Boeing's 2005 10-K has no Item 1A (risk factors sit inside Item 7), and its
  "Item 8. Consolidated Statements of Operations" merges the item label with a statement title.
- 10-Q item numbers repeat across Part I and Part II (Microsoft), and 20-F uses a different structure (TSMC, whose
  headings also omit the space after the item number).
- Item headings do not always mark content. Intel lists Item labels only in a cross-reference index near the end and
  orders sections its own way; JPMorgan's Item 7 points to later pages in the same document; Mexco puts Item headings in
  two-cell layout tables; a 10-K/A may hold only Part III.
- Tables of contents and cross-references look like section headings.

## 7. Untrusted text

Filing text is written by the issuer and later reaches an LLM. It can contain instructions. `documents/blocks/` stores it
exactly and never acts on it. The tools in U4 must mark returned text as filing content, not instructions, and must take
filing and block identifiers rather than URLs or paths.

## 8. Validation invariants

| Invariant | Check |
|---|---|
| Determinism | Same bytes and ruleset give the same `digest`, across two processes and every supported Python version |
| Round trip | Every block's text is reproduced by re-normalising the bytes at its span |
| Conservation | Every text character that reaches the tree is in exactly one block, table or exclusion. Text lost before the tree is reported as a markup exclusion |
| No overlap | No source byte belongs to two blocks. Replaces the duplicate rate from section 11, which could not tell real duplication from repeated wording |
| Pinned parser | `documents/blocks/_html_parser.py` is a fixed copy of CPython 3.14.10's parser, and its digest is tested. A change to it is a new ruleset |
| Order | `order` and `span.start` increase together |
| Table agreement | Tables `tables/parser.py` parses as full of figures do not become prose. The only exceptions are named in the test |
| Robustness | Synthetic cases: nested divs, odd iXBRL, inline spans, empty headings, nested lists, tables in divs, hidden nodes, duplicates, broken HTML |

Conservation needs no human labels, so it runs on any filing, including ones outside the corpus.

## 9. Benchmark corpus

16 filings, split before any rule is written:

- **Development (10):** visible while rules are written.
- **Holdout (6):** fetched and hashed, but not inspected until a ruleset is frozen. A holdout failure produces a new
  ruleset version, and that holdout then counts as seen.

The six filings in the first holdout tested `unstructured_v1`, are now development, and are marked `seen_as_holdout` in the
manifest. The second holdout is `HOLDOUT_SLOTS` in `annotation/fetch_corpus.py`.

`annotation/fetch_corpus.py` defines the slots, resolves each to a real filing from SEC indexes, and pins accession and
SHA-256 in `annotation/manifest.json`. Issuers are candidates until the manifest confirms them; fallbacks apply where a
candidate has no matching filing.

| Stratum | Development | Holdout | Tests |
|---|---|---|---|
| Large filer, recent 10-K | Apple, Intel | Exxon Mobil Corp (by CIK: the XOM ticker moved to a new holding company) | baseline; liquidity and debt notes |
| Recent 10-Q | Microsoft | Johnson & Johnson | repeated item numbers |
| Financial and REIT 10-K | JPMorgan Chase, Travelers | Realty Income | very large documents, industry-specific structure |
| Small company 10-K | Mexco Energy | Daily Journal | plain, irregular HTML |
| Older 10-K | 2005: Boeing | 2012: Ford | `font` tags, little CSS; older markup |
| 10-K with an HTML EX-13, 2012 to 2019 | Sherwin-Williams (fallback: Procter & Gamble had none) | Walmart | multi-document filing |
| Unusual | a 10-K/A; TSMC 20-F | none | partial document; different structure, reported as unsupported in `documents/passages/`, but blocks must still validate |

The holdout is one slot from each stratum except Unusual, drawn with a fixed seed from the slot list alone, before any
filing is fetched. The 10-K/A slot uses development issuers only. Filing bytes stay out of git; the manifest pins them,
and a pinned slot never moves. The fetcher's output names filings and sizes only, so running it does not inspect the
holdout.

## 10. Ground truth

Hand-label anchors rather than whole filings, in one truth file per filing, named by its accession:

```json
{
  "accession": "##########-##-######",
  "slot": "...",
  "status": "starter",
  "labelled_by": "claude",
  "reviewed_by_human": false,
  "documents": {"name.htm": "sha256"},
  "anchors": [
    {"kind": "paragraph", "document": "name.htm", "starts_with": "...", "ends_with": "..."},
    {"kind": "heading", "document": "name.htm", "text": "..."},
    {"kind": "order", "document": "name.htm", "before": "...", "after": "..."},
    {"kind": "absent", "document": "name.htm", "text": "...", "reason": "data-table cell"}
  ],
  "section_boundaries": [{"item": "Item 7", "document": "name.htm", "first_block_starts_with": "..."}]
}
```

Target per filing: 20 paragraphs, 10 headings, 5 list items, 5 footnotes, 5 fine-print passages, 10 table exclusions and
all section boundaries. Section boundaries wait for U3, but are labelled now so the labels predate that code.

Current state: 227 starter anchors and 33 section boundaries across all 10 development filings. The 27 fine-print anchors
were chosen from raw HTML by font size, independently of the block rules. That is below the
per-filing target, and no person has reviewed them. Notable filings carry a `notes` field describing their structure.

`annotation/check_truth.py` checks each label against the pinned raw bytes with no parser involved. It shows that a label's
text exists in the source, but not that its type is right or that it points at the intended occurrence: text that also
appears in a contents page passes. Truth files are refused for holdout filings.

## 11. U1 parser benchmark

Candidates: `edgartools`, BeautifulSoup and lxml, stdlib `html.parser`, and a hybrid if the results suggest one.

| Metric | Provisional pass mark |
|---|---|
| Paragraph recall | >= 0.99 |
| Table leakage (data-table cells in prose) | 0 |
| Order accuracy | 1.0 |
| Fine-print and footnote recall | >= 0.95 |
| Duplicate rate | <= 0.5% |
| Blocks with a verifiable byte span | 1.0 |
| Determinism across Python versions | identical digest |
| Dependency cost | reported, not scored |

Pass marks are set here, before any result exists, and any later change is recorded with its reason. A parser that
cannot report source positions fails the span metric and can only be used inside a hybrid.

Outcome: see [U1_RESULTS.md](U1_RESULTS.md). The accepted choice is `html.parser`, with lxml as a development-only
cross-check. No candidate met every pass mark. U2 pinned a copy of the parser, for the reason recorded in
[U2_RESULTS.md](U2_RESULTS.md), and replaced the duplicate metric with the no-overlap invariant in section 8.

## 12. Open items

1. **One-element-per-line documents:** paragraphs split in BP's 20-F, the one pass-mark miss. A fix would use page geometry and
   need new holdout filings.
2. **Labels:** starter labels only, with no human review.
3. **Legacy tests:** the full test run has 10 errors, and the identity and characterisation tests fail at import, because
   they need files this project does not have. The corpus tests have not been run.

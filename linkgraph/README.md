# linkgraph

The code for the company linkage network in [`../PLAN.md`](../PLAN.md). At this stage it holds the first "Build the
graph" steps: fetching SEC filings, parsing them into passages that can be traced to the source, searching them, and
checking that a quoted passage is in the filing. Extraction, entity resolution, the bitemporal store
and everything in "Use the graph" are still to be written.

Run from `linkage/`, because the package is imported by name. It needs Python 3.12 and the standard library only, except
for `search/dense.py` (see `requirements-dense.txt`), Leiden communities in the Gephi export (see
`requirements-communities.txt`; without them the export uses Louvain and says so), `benchmarks/parsing/` (lxml,
BeautifulSoup and edgartools as optional candidates) and `structured/`, which needs edgartools at exactly the version in
`requirements-structured.txt`. The plan's amendment of 28 November 2026 makes that one a dependency of the pipeline, not an
option; the rest of the package still imports and runs without it. `research/` and `validation/` need numpy
(`requirements-research.txt`).

```python
from linkgraph import filing

loaded = filing.load("0000104169-17-000021", "WMT", None)          # entity, filing record, passages
filing.verify_citations(accession="0000104169-17-000021", ticker="WMT",
                        citations=[{"narrative_id": "...", "quote": "..."}])
listed = filing.exhibits("0000104169-17-000021", "WMT", None)     # EX-21 and EX-10 on request; types=("EX-99",) for an 8-K
filing.read_table(accession="0000104169-17-000021", ticker="WMT", narrative_id="...", exhibit="...")
```

## Layout

| Directory | Plan step | What it does |
| --- | --- | --- |
| `core/` | All | Error types, document and filing identities (`refs.py`) and evidence identities |
| `sources/sec/` | Data sources | Fetch from sec.gov only: throttle, retries, cache, filing lists with `acceptance_datetime` |
| `documents/blocks/` | Parse and chunk | HTML, and plain-text exhibits (`plaintext_v5`), to ordered blocks with byte spans; invariants that no text is lost or duplicated |
| `documents/passages/` | Parse and chunk | Blocks to 10-K, 10-Q and 8-K items, headings and passages |
| `documents/loader.py` | Parse and chunk | Load one filing: primary document and EX-13; on request, each exhibit, such as EX-21, EX-10 or EX-99, on its own |
| `search/` | Extract links | Find candidate passages: BM25, and optional search by meaning |
| `tables/` | Extract links | Read a table passage as the filing shows it (subsidiary lists, major-customer tables) |
| `xbrl/` | Extract links | A filing's own XBRL facts with dimensions, for quantified exposure |
| `structured/` | Structured filing data | The edgartools branch: `edgartools.py` is the only importer of the library and gives it text the project already fetched; `sections.py` joins its section names to local blocks and records disagreements; `tables.py` joins its tables to those of the new source index (`parsing/`) and names each row a header or a body row, with every word still the index's; `table_view.py` shows such a table as header lines, column labels and rows; `audit.py` gives that join beside a loaded filing, changing no passage; `compare_facts.py` compares the two XBRL readers |
| `checks/` | Verify assertions | Check 1, the source check (a quote is in the named passage or table row); the deterministic parts of checks 3 and 4, entity and temporal, and `graph_checks.py`, which runs them read-only over a built graph, or with `--write` stores each outcome in the graph's own write-once table |
| `filing.py` | Verify assertions | One filing end to end: `load`, `exhibits`, and `read_table` and `verify_citations` on the filing or one exhibit |
| `questions/` | Question layer | The evidence half: for one filing and a question, BM25 passages and displayed table rows, each quoted verbatim, located by byte span and checked by the source check; a word rule routes the question as structured or narrative |
| `llm/` | Extract links | One interface to a hosted or local model; cost per request |
| `extract/` | Extract links | The benchmark arms: rules on a passage's text and tables, an LLM through one frozen prompt, the hybrid of the two, and a model's semantic check of each claim |
| `store/` | Store | The bitemporal relationship store on SQLite (`temporal.py`), its loader from extracted links, a Gephi export, and the company master |
| `annotation/` | Phase 0 annotation | Label file checkers, the corpus fetchers, and the semiconductor corpus's labelling, scoring and coverage scripts; `eval_sheets.py` draws the unlabelled Gate 1 sheets (relationships, recall documents, resolution) and freezes the rules' predictions beside each; `score_recall.py` scores the recall sheet filing by filing against the frozen links; `fetch_histories.py` lists and fetches the SEC name histories the resolver lacks |
| `research/` | Features, models, backtest | Phase 2: `contracts.py` holds the seams (links as knowable at a cutoff, the market data panel, the node-to-security map) and `spec.py` the choices of `RESEARCH.md` and the guard on its reserved test periods; then market data readers for files on disk, the signal, target and controls, the E0 to E5 relationship switch, baselines B0 to B5, rank IC statistics, the quintile portfolio with costs, ablations and the variant log. `securities.py` maps a graph node to a dated SEC registrant and counts registrant breadth. `synthetic.py` is a made-up market for tests |
| `validation/` | Best model, paper trading | Phase 3: model selection by criteria fixed beforehand, the pipeline freeze manifest, the one final test, and the append-only paper-trading ledger |
| `benchmarks/parsing/` | Parse and chunk | Run other parsers' trees through the same block rules; add Docling here. `index_equality.py` compares `parsing/` with `documents/blocks/` file by file, `index_parts.py` does the same for anchors, passages and table cells, and `passage_map.py` maps old passage ids to new ones |
| `parsing/` | Parse and chunk | The source index that is to replace `documents/blocks/` (`../PARSER_PLAN.md`): lxml at a pinned version on the original bytes, the same block rules, and each block located in the document's text stream instead of by byte span; also every anchor, link and table cell, and passages on the blocks (`passages_v1`). Nothing reads it yet |

## Settings

Each can be exported in the shell or written as `NAME=value` in a `.env` file, in the working directory or next to
`linkgraph/`; `.env.example` lists them all. A value set in the shell wins. Git ignores `.env`.

- `SEC_USER_AGENT`: required for SEC requests. It must contain a contact email.
- `SEC_MAX_RPS`: requests per second to SEC. Default 5, at most 10.
- `LINKGRAPH_CACHE`: the cache directory. Default `~/.cache/linkgraph`.
- `LINKGRAPH_CACHE_TTL`: seconds before a cached response is fetched again. Default 24 hours.
- `LINKGRAPH_CACHE_KEEP`: seconds a response stays on disk after it was last fetched; 0 keeps everything. Default 30 days.
- `EDGAR_LOCAL_DATA_DIR`, `EDGAR_CACHE_DIR`: where edgartools writes. Unset, `structured/` sets them to `edgartools/data` and
  `edgartools/cache` under the cache directory, so nothing is written under the home directory. Both must be writable:
  edgartools 6.4.0 returns fewer sections, with no error, when it cannot write its cache, so `structured/` refuses to run.
- `LINKGRAPH_LLM_CONTEXT_TOKENS`: the context length of a model with no profile in `llm/model.py`. Required for a local
  server.
- `LINKGRAPH_LLM_OUTPUT_TOKENS`: the most output tokens such a model writes in one reply, when under 32,000.
- `OPENROUTER_API_KEY`, `OPENAI_API_KEY`, `DEEPSEEK_API_KEY`, `DASHSCOPE_API_KEY`: the key of the provider named in
  `--model`, for the extraction arms. Local servers need none, only `<PROVIDER>_BASE_URL` when not on their default address.

The model for search by meaning is installed with
`python -c 'from linkgraph.search import dense; dense.install_model()'`.

## Fixed identifiers

Ruleset names, identity schemes such as `xbrl_fact_v1`, role tokens and `narrative_id` must not change, because they feed
digests and stored identifiers.

## Gaps for Phase 0

- Entity resolution reads today's `company_tickers.json`: no delisted firms, ticker history or former names.
- Exhibits load only on request, each on its own, and carry no items: an exhibit's passages are all under one section, such as
  `exhibit_21`. Most subsidiary lists are text passages, not table passages. `read_table` reads them only with `exhibit`, and
  takes a first row such as "Name | Jurisdiction", or such a row below any run of one-cell title rows (CAT sets three), as the
  column labels. A row whose cell ends in ":" before an empty cell, as a blank "Name:" line in a signature block, is not a
  header row. A list continued in later layout tables without their own header row takes those labels, with
  `column_labels_carried_from` naming the table they come from; quotes are not checked against carried labels.
- With `exhibit`, a data table the parser found no header for takes its first row as the column labels only if every cell is a
  short label over rows of figures or prose. Tables of the filing itself are read as before.
- `exhibits` returns exhibits in the order of the types asked, and at most 200 passages and 60,000 characters of passage text
  per call. The rest of an exhibit comes from further calls with `exhibit` and `start`.
- 8-Ks filed before 23 August 2004 are read by their 1 to 12 numbering. A label needs a caption that names its item, and an
  8-K whose labels are all missed gets the gap for no item section. Item 8 needs "fiscal year" in its caption; the four real
  filings seen to label it all use Form 8-K's "Change in Fiscal Year".
- An 8-K with no signatures heading after its items starts its signatures at a short block opening with "Pursuant to the
  requirements of the Securities Exchange Act of 1934, ... has duly caused this report to be signed". A heading set inside a
  data table, or a signature block inside an item's paragraph, still leaves the signatures in the last item.
- An 8-K item labelled out of order is placed only if it has prose of its own outside a table, or, for an Item 9.01 or old
  Item 7, a caption saying "exhibits" directly over a table of exhibit numbers. Anything weaker stays in the item before it, and
  the result's notes name it.
- An 8-K's EX-99 exhibits, such as the EX-99.1 press release, load with `types=("EX-99",)`. For an 8-K, `exhibits` also reads
  the primary document and links each exhibit to the items whose text names its number, "Exhibit 99.1" or the row "99.1 Press
  release" or "EX-99.1 Press release" of the Item 9.01 list, also when that list is a data table; a row "1.01", which could
  be an item's number, counts only if the index page lists EX-1.01. An exhibit index after the signatures counts as the
  Item 9.01 list (Item 7 before August 2004); without that item it ties its exhibits to no item, and `named_outside_items` says
  so. "Pursuant to both Item 2.02 and Item 7.01" links the exhibits that passage names to both items. "Attached as an exhibit"
  with no number links only when the filing lists one exhibit, or one EX-99. The front matter links nothing. `item_link_bases`
  gives the rule behind each link. When the index lists several exhibits as a bare EX-99, or numbers one differently from the
  8-K, the exhibit that prints the 8-K's number at its top, "Exhibit 99.2", is linked (`exhibit_heading`), with a note if the
  index numbers it otherwise. A line that is only "EX-99.2" counts too where the index page lists that exhibit otherwise, as
  when SEC's copy shows the filer's description of an EX-99 as "EX-99.1". Where no exhibit prints the number, one that the
  list alone describes as a press or news release goes to the one bare EX-99 whose title or top line is only "Press Release",
  "News Release" or "For Immediate Release" (`description`), with a note. A statement sent "For Immediate Release" carries
  such a line too, so the rule needs one exhibit alone to carry it. One that says so in its HTML title alone must also carry,
  among its first ten passages, a date the list gives that number, "disseminated on October 16, 2003"; the date does not tell
  apart exhibits filed the same day, so it only backs the title. Where the index lists a base only as bare exhibits, as many
  as the numbers of that base the filing names, and all but one number are matched so, each to its own exhibit, the number
  left goes to the exhibit left (`elimination`), if it was read and prints no number, with a note; no other number may be
  left unplaced, and a match by elimination never leads to another. Any other exhibit that gives no number stays unlinked,
  with a note naming it. A bare "Exhibit 100" is not linked to lettered parts such as EX-100.INS, which are data
  files. "Exhibit 4(i) to the ..." or "to Exxon Mobil Corporation's Report" names another filing's exhibit and links nothing.
  So does one "to Form 8-K" with no owner where that form is dated or filed ("to Form 8-K dated May 1, 2003"), is "a" Current
  Report, or is another form ("to Form 10-Q"), or where the words before say it was filed before ("previously filed as",
  "incorporated by reference to"). Otherwise "Exhibit 99.1 to Form 8-K" is read as this filing's.
- An index page whose document table SEC builds with JavaScript lists no documents. The exhibit path and `load`, for an EX-13,
  then list documents from the filing's header page, with a note.
- Plain-text exhibits (`.txt`, common before 2001) are read on request under the `plaintext_v5` ruleset, never
  by `load`. Their tables are read into columns from the gaps between fields and the dot leaders, with a name wrapped onto
  more lines joined into one row, and with no scales. PDF exhibits are still not read:
  `load_exhibits` names each one in a note.
- `sources/` has SEC only. GLEIF, OpenFIGI and market data need their own clients.
- `research/` and `validation/` have run on made-up data only. No market data is on disk, no price source or E2 benchmark is
  chosen, and `RESEARCH.md` is not frozen, so `research/spec.py` refuses any real panel on the 2021 to 2025 test periods.
  XGBoost (B6), the news baselines (B7, B8) and graph learning (B9) are not built. The Kenneth French file parser has not
  read a real download. On the all-years graph, `securities.py` finds a median of 55 registrants a month with a linked
  neighbour (never above 59), against the 100 `RESEARCH.md` needs for a test that can be more than inconclusive. A registrant
  is not a tradable security: prices must still be joined to CIKs by date.
- A graph built before `check_outcomes` and `document_extractions` existed stores no check outcome and no extraction
  identity. Every graph under `annotation/graph/` is such a graph; `SCHEMA.md` says what a rebuild records.
- `structured/` is the first part of the two-branch pipeline. `audit.py` reports its section join beside a loaded filing, and
  nothing reads that report yet. edgartools reads only text that
  `sources/sec` fetched, so it makes no request and the filing list still comes from `sources/sec/filings.py`. Its section
  names are joined to the primary document only, not to an EX-13. `submission` has been run on a made-up submission file
  only. No XBRL fact from edgartools is stored or cited: which reader owns fact identity is still to be decided, from
  `compare_facts.py`, which covers Inline XBRL and not edgartools' reader of the instance and linkbases.
- `questions/` returns evidence only. Its calculation half, figures worked out from XBRL facts, is not written: a structured
  question gets `calculation: None` until the project decides which XBRL reader owns fact identity (PLAN.md, condition 4).
- `annotation/manifest.json` and the slots in `fetch_corpus.py` describe the corpus the parsing and search were measured on. The
  semiconductor corpus has its own fetcher, `fetch_semis.py`, and manifest, `semis_manifest.json`. Its filings are in
  `annotation/filings/semis/`, apart from the development split, and `measure_semis.py` counts their disclosures by rules
  alone. Neither has truth files, so `benchmarks/parsing/run.py` does not score them.

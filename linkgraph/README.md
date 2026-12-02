# linkgraph

The code for the company linkage network. It fetches SEC filings, parses them into passages that can be traced to the
source, extracts links between companies, checks them, resolves company names and stores the links in a bitemporal graph,
which it exports to Gephi and to an interactive page. The research and validation code is written but has run on made-up
data only. What is missing is under Gaps for Phase 0, and [`../README.md`](../README.md) has the install steps and current
status. The plan steps below are those of `PLAN.md`, which is not in Git.

Run from `linkage/`, because the package is imported by name. It needs Python 3.12, and the filing pipeline needs lxml and
edgartools at exactly the versions in `requirements-structured.txt`: lxml builds the source index, and edgartools names
sections, table header rows and facts. Both are pinned because another version can read the same bytes otherwise. The
rest is the standard library, except for `search/dense.py` (see `requirements-dense.txt`), Leiden communities in the
Gephi export (see `requirements-communities.txt`; without them the export uses Louvain and says so), and `research/` and
`validation/`, which need numpy (`requirements-research.txt`).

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
| `sources/public.py` | Data sources | Fetch over https from three other hosts only: the Kenneth French Data Library, GLEIF's API (ISO 20275 legal forms) and GitHub's raw files (the Unicode CLDR release). Any other host, and a redirect off them, is refused. It names itself as this project and sends nothing about its user; it caches nothing |
| `sources/pinned.py` | Data sources | Files a publisher maintains, saved with their address, time and SHA-256 in a `manifest.json` beside them. A revised download is refused unless re-pinned, and a file that no longer matches its pin is never read |
| `reference/` | Data sources | Lists the pipeline takes from their publishers instead of typing them: the ISO 20275 legal forms from GLEIF (`legal_forms.py`), which key every counterparty name (`names.py`), and the Unicode CLDR place names that split an EX-21 line's jurisdiction (`places.py`). Each is fetched with `python -m linkgraph.reference.<module>` into `reference/data/`, which Git ignores, and pinned by digest; a module that needs one stops with that command if it is missing |
| `parsing/` | Parse and chunk | The source index: lxml at a pinned version on the original bytes, to ordered blocks, each located in the document's text stream, with every anchor, link and table cell; invariants that no text is lost or repeated, and a refusal of a document lxml read only in part. `passages.py` joins blocks into passages (`passages_v1`), and `document.py` sets them under sections as the narrative consumers read. `text_index.py` indexes a plain-text document line by line |
| `pipeline.py` | Parse and chunk | One document read end to end: the index, edgartools' sections and tables joined to it, and a filing's narrative |
| `validate.py` | Parse and chunk | Check a document as the pipeline read it against the index and the form's items: every finding, a status (accepted, partially resolved, unresolved) and the sections to look for again. It asks no model and no edgartools |
| `recover.py` | Parse and chunk | Propose, by meaning, where a section the validator names may start, or abstain. A proposal is recorded and changes nothing; the sentence encoder is handed in by the caller |
| `loading.py` | Parse and chunk | Load one filing from sec.gov: primary document and EX-13; on request, each exhibit, such as EX-21, EX-10 or EX-99, on its own |
| `search/` | Extract links | Find candidate passages: BM25, and optional search by meaning |
| `structured/` | Structured filing data | What edgartools reads, joined to the source index: `edgartools.py` is the only importer of the library and gives it text the project already fetched; `section_join.py` places its sections on the index's blocks; `tables.py` joins its tables to the index's and names each row a header or a body row; `table_view.py` shows a table as header lines, column labels and rows; `facts.py` gives a filing's Inline XBRL facts and the customers it tags. `schema.py` holds each form's items as data, and `hints_cache.py` keeps edgartools' reading of a document on disk. Every word and place is the index's |
| `checks/` | Verify assertions | Check 1, the source check (a quote is in the named passage or table row); the deterministic parts of checks 3 and 4, entity and temporal, and `graph_checks.py`, which runs them read-only over a built graph, or with `--write` stores each outcome in the graph's own write-once table |
| `filing.py` | Verify assertions | One filing end to end: `load`, `exhibits`, and `read_table` and `verify_citations` on the filing or one exhibit |
| `questions/` | Question layer | The evidence half: for one filing and a question, BM25 passages and displayed table rows, each quoted verbatim, located by its place in the document's text stream and checked by the source check; a word rule routes the question as structured or narrative |
| `llm/` | Extract links | One interface to a hosted or local model; cost per request; `judge.py` asks fixed-prompt questions whose answers are cached by the digest of the prompt, the model and the input, in place of hand-kept lists |
| `extract/` | Extract links | The benchmark arms: rules on a passage's text and tables, an LLM through one frozen prompt, the hybrid of the two, and a model's semantic check of each claim |
| `store/` | Store | The bitemporal relationship store on SQLite (`temporal.py`), its loader from extracted links, a Gephi export, an interactive page with a time slider (`view.py`, which fills the React viewer in `../frontend/`, built once there to one HTML file with `npm install && npm run build`; `npm run page` there builds it and makes the page in one step) whose evidence links open each filing on sec.gov at its quote (`fragments.py`), and the company master |
| `annotation/` | Phase 0 annotation | Label file checkers, the corpus fetchers, and the semiconductor corpus's labelling, scoring and coverage scripts; `eval_sheets.py` draws the unlabelled Gate 1 sheets (relationships, recall documents, resolution) and freezes the rules' predictions beside each. Labelling stopped on 28 November 2026 (`../PLAN.md`, second amendment), so the two sheets drawn stay unlabelled and the scorers have nothing new to score; `score_recall.py` scores the recall sheet filing by filing against the frozen links; `sheet_reading.py` reads a sheet the old parser drew with the current one, and freezes beside it each row's current passage, the rules' predictions on rows read otherwise and, for the recall sheet, the current links; `fetch_histories.py` lists and fetches the SEC name histories the resolver lacks |
| `research/` | Features, models, backtest | Phase 2: `contracts.py` holds the seams (links as knowable at a cutoff, the market data panel, the node-to-security map) and `spec.py` the choices of `RESEARCH.md` and the guard on its reserved test periods; then market data readers for files on disk, the signal, target and controls, the E0 to E5 relationship switch, baselines B0 to B5, rank IC statistics, the quintile portfolio with costs, ablations and the variant log. `securities.py` maps a graph node to a dated SEC registrant and counts registrant breadth. `fetch_market.py` downloads the French daily factors and 49 industry portfolios, and pins each file by address, time and SHA-256 in `manifest.json` beside it; Git ignores `research/data/`, the place meant for its `--out`. `lse_prices.py` fetches each registrant's daily candles (04:00 to 20:00 New York; `--timeframe 30m` for the regular session, at about a million charged rows a company), as published, and its splits and dividends from LSE Data with the owner's own `LSE_KEY` (`sources/lse.py`), `shares.py` its cover-page share counts from SEC company facts, both pinned the same way, and `lse_bars.py` turns them into daily bars for `CsvBarsSource`. The provider's licence allows personal research only and forbids publishing the data, so its files stay under the ignored `research/data/`; its free plan reaches ten years back, which does not cover `TRAIN`. `synthetic.py` is a made-up market for tests |
| `validation/` | Best model, final test | Phase 3: model selection by criteria fixed beforehand, the pipeline freeze manifest and the one final test. The paper-trading ledger was removed with paper trading (`../PLAN.md`, third amendment) |
| `benchmarks/parsing/` | Parse and chunk | Reports over corpus files: `pipeline_report.py` reads and checks every document of a manifest and writes the report a run is watched by; `table_join.py` counts how edgartools' tables pair with the index's; `link_report.py` compares two links files; `passage_map.py` maps the passage ids of `source_index_v1` to the current ones; `workers.py` runs them in processes with a time limit |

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
  edgartools 6.4.0 returns fewer sections, with no error, when it cannot write its cache, so the pipeline refuses to run.
- `LINKGRAPH_HINTS_CACHE`: set to 1, edgartools' reading of each document is kept under the cache directory and used again
  for the same text, form and versions. Off by default; `pipeline_report.py` turns it on.
- `LINKGRAPH_LLM_CONTEXT_TOKENS`: the context length of a model with no profile in `llm/model.py`. Required for a local
  server.
- `LINKGRAPH_LLM_OUTPUT_TOKENS`: the most output tokens such a model writes in one reply, when under 32,000.
- `OPENROUTER_API_KEY`, `OPENAI_API_KEY`, `DEEPSEEK_API_KEY`, `DASHSCOPE_API_KEY`: the key of the provider named in
  `--model`, for the extraction arms. Local servers need none, only `<PROVIDER>_BASE_URL` when not on their default address.

The model for search by meaning is installed with
`python -c 'from linkgraph.search import dense; dense.install_model()'`.

## Fixed identifiers

The index name (`source_index_v2`), the passage ruleset (`passages_v1`), the join mappers, the fact identity scheme
(`fact_v1`), role tokens and `narrative_id` must not change, because they feed digests and stored identifiers. The entity check's ruleset moved from `entity_v1` to `entity_v2` on 1 December 2026, when its legal forms came from
the ISO 20275 list; its stored outcomes under `entity_v1` stay as they were. A
`narrative_id` is now a passage id of `passages_v1` on `source_index_v2`. Every graph and sheet made before
28 November 2026 holds ids of `narrative_v3`. The `passage_map_*.json` files map those to passages of `source_index_v1`,
and `benchmarks/parsing/passage_map.py` maps v1's to the current ones (`../PARSER_PLAN.md`).

## Gaps for Phase 0

- Entity resolution reads today's `company_tickers.json`: no delisted firms, ticker history or former names.
- Sections are edgartools' reading of a filing. The project's own section rules are gone, and with them: the 8-K rules
  for items before 23 August 2004, items out of order and signatures with no heading; the following of a 10-K item that
  only points elsewhere into the EX-13; and the linking of an 8-K's items to its exhibits. A section edgartools does not
  name, or names where the index cannot place it, leaves its passages under the section before it, and every passage is
  still read. `../PARSER_PLAN.md` has what was measured before the change.
- Exhibits load only on request, each on its own, and carry no items: an exhibit's passages are all under one section, such as
  `exhibit_21`. `exhibits` returns exhibits in the order of the types asked, and at most 200 passages and 60,000 characters
  of passage text per call. The rest of an exhibit comes from further calls with `exhibit` and `start`.
- A table's header rows are the rows edgartools names headers. Where it has no table for one of the index's, or names every
  row a header, every row is a row. `read_table` gives no scales, currency or second block of column labels.
- An index page whose document table SEC builds with JavaScript lists no documents. The exhibit path and `load`, for an EX-13,
  then list documents from the filing's header page, with a note.
- Plain-text exhibits (`.txt`, common before 2001) are indexed line by line on request, never by `load`. Their tables are not
  read into columns. PDF exhibits are not read: `load_exhibits` names each one in a note.
- Facts are a filing's Inline XBRL facts only. A filing whose facts are in a separate instance document has none.
- `sources/` has SEC, and `public.py` for the French library. It ran against the live site on 28 November 2026: both French
  files came down and `research/sources.py` read them, 26,338 days from July 1926 and 49 industries, with French's mark for
  a missing return read as missing. One thing was not explained: a first try at the French industry file got something
  that was no zip archive. The risk-free rate in use is the RF column of the French factors file. The FRED and OpenFIGI
  fetchers, which also ran that day, were removed on 30 November 2026: nothing read their files, and OpenFIGI's
  identifiers served the security master that the third amendment removed. There is no price source and no fetcher for
  one, and no GLEIF client.
- `research/` and `validation/` have run on made-up data only, and are written for a test the project no longer makes: a
  panel of securities with prices, a portfolio and costs. `../PLAN.md`'s third amendment removed the prices of single firms,
  and `../RESEARCH.md` is redrafted to test the graph on the Kenneth French industry returns, which are on disk. The code has
  not been changed to that test. `RESEARCH.md` is not frozen, so `research/spec.py` refuses any real panel on the 2021 to 2025
  test periods, and it still holds the first draft's values.
  XGBoost (B6), the news baselines (B7, B8) and graph learning (B9) are not built. The Kenneth French file parser has read a real
  download of both its files. On the all-years graph, `securities.py` finds a median of 69 registrants a month with a linked
  neighbour (65 to 75). The redrafted test does not rank registrants, so this breadth is no longer its measure of power. A registrant
  is not a tradable security, and no prices are joined to it.
- A graph built before `check_outcomes` and `document_extractions` existed stores no check outcome and no extraction
  identity. Every graph under `annotation/graph/` is such a graph; `SCHEMA.md` says what a rebuild records.
- `questions/` returns evidence only. Its calculation half, figures worked out from XBRL facts, is not written: a structured
  question gets `calculation: None`.
- `annotation/manifest.json` and the slots in `fetch_corpus.py` describe the corpus the parsing and search were measured on. The
  semiconductor corpus has its own fetcher, `fetch_semis.py`, and manifest, `semis_manifest.json`. Its filings are in
  `annotation/filings/semis/`, apart from the development split, and `measure_semis.py` counts their disclosures by rules
  alone. Neither has truth files, so `benchmarks/parsing/run.py` does not score them.

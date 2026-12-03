# linkgraph

`linkgraph` builds a point-in-time network of company relationships from SEC filings. It fetches filings, turns them into traceable passages, extracts and checks company links, resolves company names, and stores the results in a bitemporal SQLite graph. The graph can be exported to Gephi or viewed as an interactive page.

Run commands from the repository root so Python can import the package. The project requires Python 3.12. See the [main README](../README.md) for installation and graph-building instructions.

The filing pipeline uses the exact versions of `lxml` and `edgartools` in [`requirements-structured.txt`](requirements-structured.txt). These versions are pinned because changes can affect source locations, section names, table headers, and facts.

Most of the package uses the Python standard library. Optional features have separate requirements files.

| File | Needed for |
| --- | --- |
| [`requirements-dense.txt`](requirements-dense.txt) | Semantic search |
| [`requirements-communities.txt`](requirements-communities.txt) | Leiden communities in Gephi exports. Without it, exports use Louvain |
| [`requirements-research.txt`](requirements-research.txt) | Research and validation tools |

Install the semantic search model after installing its dependencies.

```bash
python -c 'from linkgraph.search import dense; dense.install_model()'
```

## Filing API

The `filing` module provides the main interface for reading a filing and checking evidence.

```python
from linkgraph import filing

entity, record, narrative = filing.load(
    "0000104169-17-000021",
    "WMT",
    None,
)

checked = filing.verify_citations(
    accession="0000104169-17-000021",
    ticker="WMT",
    citations=[{"narrative_id": "...", "quote": "..."}],
)

exhibits = filing.exhibits(
    "0000104169-17-000021",
    "WMT",
    None,
)

table = filing.read_table(
    accession="0000104169-17-000021",
    ticker="WMT",
    narrative_id="...",
    exhibit="...",
)
```

`filing.exhibits` returns EX-21 and EX-10 exhibits by default. Pass `types=("EX-99",)` when reading press releases from an 8-K. Large exhibits are paginated with `exhibit` and `start`.

## Package layout

| Path | Purpose |
| --- | --- |
| `core/` | Shared errors, status values, document references, and evidence identifiers |
| `sources/sec/` | SEC requests, throttling, retries, caching, and filing lists |
| `sources/public.py` | Restricted HTTPS access to the Kenneth French Data Library, GLEIF, and Unicode CLDR data |
| `sources/pinned.py` | Download manifests with source URLs, timestamps, and SHA-256 hashes |
| `reference/` | Legal forms and place names fetched from their publishers and pinned locally |
| `parsing/` | Source indexing, document structure, passages, tables, and plain-text indexing |
| `structured/` | Sections, tables, and Inline XBRL facts read through `edgartools` and joined to the source index |
| `pipeline.py` | End-to-end parsing for one document |
| `loading.py` | Loading primary documents and requested exhibits from the SEC |
| `validate.py` | Deterministic checks against the source index and form structure |
| `recover.py` | Suggested locations for unresolved sections using a caller-provided sentence encoder |
| `search/` | BM25 and optional semantic search over filing passages |
| `extract/` | Rule-based, model-based, and hybrid relationship extraction |
| `checks/` | Source, entity, temporal, and graph checks |
| `questions/` | Evidence retrieval for questions about a filing |
| `llm/` | Hosted and local model interfaces with prompt-based caching |
| `store/` | Bitemporal SQLite storage, company records, Gephi export, and the interactive viewer |
| `annotation/` | Corpus fetching, evaluation sheets, labels, scoring, and coverage tools |
| `research/` | Market data readers, features, baselines, portfolios, and backtests |
| `validation/` | Model selection and final evaluation records |
| `benchmarks/parsing/` | Corpus reports and comparisons for parsing and passage identifiers |

Reference data is stored in `linkgraph/reference/data/` and ignored by Git. A module that needs missing reference data stops with the command required to fetch it.

The interactive viewer is built from [`../frontend`](../frontend). Run `npm install && npm run build` there once, or use `npm run page` to build the frontend and create the page in one step.

## Settings

Settings can be exported in the shell or added as `NAME=value` entries to `.env` in the repository root. Shell values take precedence. [`.env.example`](../.env.example) lists every available setting.

| Setting | Use |
| --- | --- |
| `SEC_USER_AGENT` | Required for SEC requests. Include a contact email |
| `SEC_MAX_RPS` | SEC requests per second. Defaults to 5 and cannot exceed 10 |
| `LINKGRAPH_CACHE` | Cache directory. Defaults to `~/.cache/linkgraph` |
| `LINKGRAPH_CACHE_TTL` | Time before a cached response is fetched again. Defaults to 24 hours |
| `LINKGRAPH_CACHE_KEEP` | Time a response remains on disk after its last fetch. Defaults to 30 days. Set it to 0 to keep all responses |
| `EDGAR_LOCAL_DATA_DIR` | Directory used by `edgartools` for local data |
| `EDGAR_CACHE_DIR` | Directory used by `edgartools` for its cache |
| `LINKGRAPH_HINTS_CACHE` | Set to 1 to cache how `edgartools` reads each document |
| `LINKGRAPH_LLM_CONTEXT_TOKENS` | Context limit for a model without a profile. Required for local model servers |
| `LINKGRAPH_LLM_OUTPUT_TOKENS` | Output limit for a model without a profile when the limit is below 32,000 |
| `OPENROUTER_API_KEY` | API key for OpenRouter models |
| `OPENAI_API_KEY` | API key for OpenAI models |
| `DEEPSEEK_API_KEY` | API key for DeepSeek models |
| `DASHSCOPE_API_KEY` | API key for DashScope models |
| `LSE_KEY` | LSE Data key used only by `research/lse_prices.py` |

When the `edgartools` directories are not set, they use `edgartools/data` and `edgartools/cache` inside the Linkgraph cache. Both directories must be writable. The pipeline stops if `edgartools` cannot write its cache because that can silently change the sections it returns.

Local model servers do not need a provider API key. Set the matching `<PROVIDER>_BASE_URL` when the server does not use the default address.

## Stable identifiers

Source indexes, passage rules, join mappings, fact identities, role tokens, and `narrative_id` values feed stored identifiers and content digests. Treat them as persistent data formats rather than internal names.

Current `narrative_id` values identify `passages_v1` passages on `source_index_v2`. Older graphs and evaluation sheets may use earlier identifiers. The `passage_map_*.json` files and `benchmarks/parsing/passage_map.py` map those identifiers to the current format.

## Current limitations

- Ticker lookup uses the current SEC company list, so it may not find a delisted company or an old ticker. Saved submission histories are used when resolving dated company names in the graph.
- Section boundaries come from `edgartools`. If it misses a section or the source index cannot place it, its passages remain under the previous section.
- Exhibits are loaded only when requested. They do not carry filing item numbers, and 8-K exhibits are not linked to their items.
- Each call to `filing.exhibits` returns at most 200 passages and 60,000 characters. Use the returned `next_start` value to read the rest.
- Plain-text exhibits are indexed line by line and their tables are not split into columns. PDF exhibits are listed but not read.
- Facts include Inline XBRL facts from the filing. Facts stored only in a separate instance document are not loaded.
- Table headers follow the rows identified by `edgartools`. `read_table` does not infer scales, currency, or a second set of column labels.
- The question layer returns supporting evidence. It does not calculate answers from XBRL facts.
- LSE Data is the only price source used by the research package. It is not survivorship-free, and its licence limits downloaded data to personal research.

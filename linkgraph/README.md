# linkgraph

`linkgraph` builds a point-in-time network of company relationships from SEC filings. It fetches filings, turns them into traceable passages, extracts and checks company links, resolves company names, and stores the results in a bitemporal SQLite graph. The graph can be exported to Gephi or viewed as an interactive page.

Run commands from the repository root so Python can import the package. The project supports Python 3.11, 3.12 and 3.13. See the [main README](../README.md) for installation and graph-building instructions.

The filing pipeline uses the exact versions of `lxml` and `edgartools` in [`requirements-structured.txt`](requirements-structured.txt). These versions are pinned because changes can affect source locations, section names, table headers, and facts.

## Optional dependencies

Most of the package uses the Python standard library. The default install is `requirements-structured.txt` and
[`requirements-anthropic.txt`](requirements-anthropic.txt), the SDK for Claude models. Optional features have
separate requirements files.

| File | Needed for |
| --- | --- |
| [`requirements-dense.txt`](requirements-dense.txt) | Semantic search. Needs Python 3.12 or newer |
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

To look up evidence in a filing directly, set `SEC_USER_AGENT` and call `evidence`.
It returns passages with quotes that passed the source check.

```python
from linkgraph.questions import evidence

evidence(
    accession="0000104169-17-000021",
    ticker="WMT",
    question="Which customers or suppliers are material?",
)
```

To ask one question of a company's latest filing and of every linked company that files, as known at a date, run
`questions.neighbours`. It follows the graph's current links at the cutoff, reads each company's latest 10-K that was
public by then, and prints the best quoted passages from each. A filing that cannot be read is reported and does not stop
the rest. A linked company that had stopped filing by then, shown by a Form 15 in its saved SEC history, is named with the
date it stopped but not asked; pass `--include-former` to ask it too. Set `SEC_USER_AGENT` first, and pass `--out` to keep
the full report as JSON.

```bash
python -m linkgraph.questions.neighbours \
  --db linkgraph/annotation/graph/semis_all_2026.sqlite \
  --company nvidia \
  --question "inventory and lead times" \
  --cutoff 2026-06-01 \
  --out nvidia-inventory.json
```

## Runbook

To preview all three stages, print the commands with `--dry-run`.

```bash
python -m linkgraph.annotation.runbook all --model MODEL --dry-run
```

Name a Claude model as `anthropic:claude-sonnet-5-5`. The bare id
`claude-sonnet-5-5` also works. The model always comes from `--model`, never from `.env`. The
`models` stage makes 14 model runs, or 18 when the extra evaluation sheets are
present.

The `sec` stage fetches the core semiconductor list and the prototype list.
To use a different prototype list, create a file in the same format and pass
`--anchors FILE` or set `LINKGRAPH_ANCHORS`. See the [company lists](annotation/anchors/).

If the SEC survey flags a company, check its record in EDGAR and correct the
company list if needed. Once you confirm the flagged entries are right, rerun
the `sec` stage with `--accept-survey`.

### Registrant matches

The viewer and the research code match each company name to an SEC registrant. A
name only one registrant has used can still mean another company, so the `models`
stage ends by asking the model whether each match fits the filing's passages. The
matches it refuses are left out, and a match not asked yet stays with a warning.

To check the matches of a graph you built yourself, count the questions, then
ask them. Answers are saved, so a rerun asks only about new matches. `--report`
lists the refused and unclear matches with their reasons. An unclear match stays.

```bash
python -m linkgraph.annotation.match_judge --db GRAPH --dry-run
python -m linkgraph.annotation.match_judge --db GRAPH --model MODEL
python -m linkgraph.annotation.match_judge --db GRAPH --report
```

### Local models

You can use Ollama, LM Studio, llama.cpp or vLLM instead of a paid API. Use the
prefix `ollama:`, `lmstudio:`, `llamacpp:` or `vllm:`.

1. Run the `sec` stage if you haven't already.
2. Load your model with a context of at least 64,000 tokens.
3. Test it on a small sheet.

   ```bash
   LINKGRAPH_LLM_CONTEXT_TOKENS=64000 python -m linkgraph.extract.llm_arm linkgraph/annotation/labels/relations_dev.csv --model ollama:MODEL
   ```

4. Run the scoring command it prints to see how accurate the model is.

### Another industry

To build a graph for another industry, give the company list a corpus name with
`--corpus` or `LINKGRAPH_CORPUS`. The run then skips the semiconductor
companies and writes its own files, ending in
`linkgraph/annotation/graph/corpus_NAME.sqlite`. The `models` stage skips the
comparison runs on the semiconductor sheets, so it makes 7 model runs.

```bash
python -m linkgraph.annotation.anchors_from_tickers F GM TSLA --out cars.json
python -m linkgraph.annotation.runbook all --anchors cars.json --corpus cars --model MODEL
```

`anchors_from_tickers` looks up each ticker in the SEC's saved ticker list and
writes nothing if one is missing. To grow the list from an SIC code, run
`python -m linkgraph.annotation.universe --links linkgraph/annotation/corpus_NAME_links.json --sic CODE`.

The extraction prompts were measured only on semiconductor filings. To measure
them on your corpus, label a sheet of its passages by hand, with the columns of
`labels/relations_dev.csv`, and save it as
`linkgraph/annotation/labels/relations_corpus_NAME.csv`. Nothing draws that sheet
for you. The next `models` run scores the model on it in `linkgraph/annotation/labels/runs/compare_arms.md`.

### 10-Q and 8-K pilot

With the annual links, the saved forms pilot and the annual semantic verdicts
in place, build both graphs and compare them offline. The loader keeps each
links file's hash, so its verdicts apply only to the claims they cover. New
claims without a verdict appear in the raw graph and are excluded by the
semantic filter.

```bash
annotation=linkgraph/annotation
annual_verdicts="$annotation/semis_all_2026_links.verdicts.gpt-6-luna.verify-fed008a29b9b.json"

python -m linkgraph.store.load \
  --db "$annotation/graph/forms_pilot_baseline.sqlite" \
  --links "$annotation/semis_all_2026_links.json" \
  --manifest "$annotation/semis_all_manifest.json" \
  --verdicts "$annual_verdicts"

python -m linkgraph.store.load \
  --db "$annotation/graph/forms_pilot_combined.sqlite" \
  --links "$annotation/semis_all_2026_links.json" "$annotation/semis_forms_links.json" \
  --manifest "$annotation/semis_all_manifest.json" "$annotation/semis_forms_manifest.json" \
  --verdicts "$annual_verdicts"

python -m linkgraph.checks.compare_forms \
  "$annotation/graph/forms_pilot_baseline.sqlite" \
  "$annotation/graph/forms_pilot_combined.sqlite" \
  "$annotation/semis_forms_manifest.json" \
  --semantic gpt-6-luna@verify-fed008a29b9b
```

### Roll out 8-Ks and 10-Qs

The annual corpus has 50 businesses across 53 SEC registrants. The rollout uses
all 53 registrants and the study window from 2009. It reads 8-Ks and their EX-99
exhibits in full, then uses the resulting graph for the 10-Q passage filter.
Each form has its own manifest and links file. The final graph is
`linkgraph/annotation/graph/semis_through_10q.sqlite`.

```bash
python -m linkgraph.annotation.rollout_forms --model gpt-6-luna \
  --annual-verdicts linkgraph/annotation/semis_all_2026_links.verdicts.gpt-6-luna.verify-fed008a29b9b.json
```

Add `--dry-run` to see the commands. The full run needs EDGAR access,
`SEC_USER_AGENT`, a supported Python environment and credentials for the
recorded model. Rerunning uses the pinned filings and the model and verifier
caches.

Once the 8-K extraction reports zero unanswered passages, add
`--resume-from-8k-links` to build and verify the 8-K links from the saved answers,
then continue with the 10-Qs.

### Checks

Links from prose, tables and XBRL tags use cached model responses. On a fresh
build, the graph contains only subsidiaries from Exhibit 21 until the `models`
stage supplies those responses. The semantic check compares claims from prose
and tables with their source passages. XBRL and Exhibit 21 links bypass that check.

Run the entity and temporal checks against the SQLite graph.

```bash
python -m linkgraph.checks.graph_checks --db linkgraph/annotation/graph/semis_all.sqlite
```

## Interactive viewer

From `frontend/`, list existing pages and rebuild one by filename.

```bash
npm run page -- --list-pages
npm run page -- semis_all_view.html
```

The filename selects the matching SQLite graph. Pages ending in
`_semantic_view.html` use a stored semantic check. If the graph has several
runs, select one with `--semantic MODEL@PROMPT`. For a custom database or
output path, use `--db` and `--out` with paths relative to the repository root.
Running `npm run page` without arguments still uses the default `semis.sqlite`
graph.

The page is one file that opens without a server. Its data is compressed, and the
browser reads each snapshot, block of quotes and set of ownership links only when
the view needs it. Add `--include-owns` to include Exhibit 21 subsidiaries, which
load when you pick **Owns** or **All relationships**.

The page opens on the filer with the most customer and supplier links. Pass
`--start business:nvidia` to open on another company, or `--start network` for the
whole network.

A company is labelled by the short name most filers use for it at the cutoff, and
its details give the name in full. A filer is only ever labelled by a form of the
name it filed under last by then. When several companies would share a label, one
keeps it and the others are told apart by their full name or, for a filer, the
year of its last filing.

Evidence links open the SEC filing at the relevant quote
when its location is available. Company details use annual filing covers
available at the cutoff and label SEC reference fields separately. Saved lists
and tracked companies live in the browser. Import and export them under
**Lists → Saved**.

### Company logo catalogue

The viewer uses the default company logo catalogue. Pass `--company-logos`
to use another file. See the [default catalogue](annotation/company_logos.json).

Key each record by its stable graph company ID. Record the SEC `filing`, the
`filing_website` named in it, the `official_site` it resolves to, the reviewed
`company_domain`, the `brand_page` and the `logo_url` linked from that page.
Follow those links to review the destination and logo before saving the image.
Set `asset` to the image path relative to the catalogue and `sha256` to the
digest of the reviewed file.

The exporter checks the filing against the company's CIK and the saved filing,
then checks the local image digest. It embeds the source record and any verified
image in the HTML so logos work offline. The viewer shows company initials
when an image is missing or unverified.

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
| `search/` | BM25 over filing passages, with adjoining question words also matched as phrases, and optional semantic search |
| `extract/` | Model-based relationship extraction, the semantic check, and the filter that chooses which passages a model reads |
| `checks/` | Source, entity, temporal, and graph checks |
| `questions/` | Evidence retrieval for questions about a filing |
| `llm/` | Hosted and local model interfaces with prompt-based caching |
| `store/` | Bitemporal SQLite storage, company records, Gephi export, and the interactive viewer |
| `annotation/` | Corpus fetching, labels, scoring, and company matching |
| `research/` | Market data readers, features, baselines, portfolios, and backtests |
| `validation/` | Model selection and final evaluation records |
| `benchmarks/parsing/` | Corpus reports and comparisons for parsing and passage identifiers |

Reference data is stored in `linkgraph/reference/data/` and ignored by Git. A module that needs missing reference data stops with the command required to fetch it.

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
| `ANTHROPIC_API_KEY` | API key for Claude models. Not needed after `ant auth login` |
| `OPENROUTER_API_KEY` | API key for OpenRouter models |
| `OPENAI_API_KEY` | API key for OpenAI models |
| `DEEPSEEK_API_KEY` | API key for DeepSeek models |
| `DASHSCOPE_API_KEY` | API key for DashScope models |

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

<div align="center">

<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/kit/svg/linkage-horizontal-reversed.svg">
    <img src="brand/kit/svg/linkage-horizontal-colour.svg" alt="linkage" width="480">
  </picture>
</p>

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Data from SEC EDGAR](https://img.shields.io/badge/data-SEC%20EDGAR-1F4E79)](https://www.sec.gov/search-filings)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-green)](LICENSE)

</div>

<p align="center"><strong>A network of company relationships from SEC filings.</strong></p>

Linkage reads 10-K filings to find customers, suppliers, subsidiaries, competitors and partners. It stores each link with
its source quote and the time the filing became public. When you query the graph for a past date, it only returns what had
been disclosed by then.

**[Open the live demo](https://kevinlgoh.github.io/linkage/)**, built from 741 semiconductor 10-Ks filed from 2009 to 2025.
It is a single 14 MB page, so it can take a few seconds to load.

## Screenshots

![The network of semiconductor companies, coloured by community](docs/images/viewer-overview.png)

![NVIDIA selected, with its suppliers, customers and company details](docs/images/viewer-company.png)

![NVIDIA in the company focus layout, with suppliers on the left and customers on the right](docs/images/viewer-focus.png)

## How it works

```mermaid
flowchart LR
    A[SEC filings] --> B[Parse]
    B --> C[Extract links]
    C --> D[Check]
    D --> E[(SQLite store)]
    E --> F[Interactive page]
    E --> G[Gephi export]
    E --> H[Research]
```

## What you get

### Quoted evidence

Each link keeps its source passage or table row. The source check confirms that the quote appears in the filing.

### History without hindsight

Assertions are never edited. Corrections and terminations are stored as new assertions, and every query has a cutoff date.
A link without fresh evidence becomes stale rather than ending.

### Semantic checks

A model checks each text and table claim against its source passage. By default, exports and the interactive page hide
claims that it rejects. This check does not cover links from XBRL tags or Exhibit 21.

### Interactive page

The interactive page is a single HTML file with a timeline, search, communities and evidence links. Each evidence link
opens the filing on sec.gov at the relevant quote when its location is available.

### Gephi export

The graph can be exported as a GEXF file for any cutoff date.

## Results

The demo graph covers 53 companies, 43 of them semiconductor makers, and 741 of their 10-Ks, filed from 2009 to 2025. It holds 34,237
dated assertions about 6,273 relationships between 5,258 companies: 4,426 subsidiaries from Exhibit 21, 985 supply links,
732 competitors and 130 partners. Every assertion passes the source check, and the temporal integrity tests pass.

**Accuracy.** On a holdout of filings that were labelled by hand and never used for tuning, the rules found named
customers and suppliers with 64% precision and 69% recall. With the semantic check added, precision rose to 93% and
recall fell to 65%. The rules and the parser have changed since that measurement, and their accuracy now has not been
measured again.

**Does the graph predict returns?** I tested whether the recent returns of the semiconductor industry's customer
industries predict the industry's next month, using the Kenneth French industry returns. The specification was frozen
before any real return was read.

| Period | Months | Slope on the customer signal | t | One-sided p |
| --- | --- | --- | --- | --- |
| 2010 to 2023 | 167 | +0.035 | 0.26 | 0.40 |
| 2024 to 2025, reserved for one final test | 23 | +0.69 | 0.60 | 0.28 |

The sign is positive in both periods but far from significant, and shuffled customer industries do as well (p 0.61). The
result is inconclusive. Almost all the companies sit in one industry, so there is one series to predict and the test
can only detect a strong effect. Broader coverage would be needed for a sharper answer. The main contribution is the dataset itself: links that can
be traced to a quote and dated to the moment they became public.

## Install

Linkage requires Python 3.12. Run all commands from the repository root because the package is imported by name.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r linkgraph/requirements-structured.txt
cp .env.example .env
```

Set `SEC_USER_AGENT` in `.env` to your name and contact email, as required by the SEC. Model runs also need an API key for
the chosen provider. [.env.example](.env.example) lists all available settings.

The remaining requirement files are optional.

| File | Needed for |
| --- | --- |
| [requirements-research.txt](linkgraph/requirements-research.txt) | `research/` and `validation/` |
| [requirements-communities.txt](linkgraph/requirements-communities.txt) | Leiden communities. Louvain is used when this dependency is not installed |
| [requirements-dense.txt](linkgraph/requirements-dense.txt) | Search by meaning |

Building the interactive page requires Node.js.

```bash
cd frontend && npm install && npm run build && cd ..
```

## Build the graph

A fresh clone contains the manifests and labels, but not the filings, links or graph. The runbook fetches and builds them
in three stages, checking each result before continuing. Start by printing the commands.

```bash
python -m linkgraph.annotation.runbook all --model MODEL --dry-run
```

Replace `MODEL` with the model's provider and name, and set that provider's key:

| Provider | `--model` | Key |
|---|---|---|
| OpenRouter | `openrouter:openai/gpt-5.6-sol` | `OPENROUTER_API_KEY` |
| OpenAI | `openai:gpt-5.6-sol` | `OPENAI_API_KEY` |
| Anthropic | `claude-sonnet-5-5`, with no prefix | `ANTHROPIC_API_KEY` |

The runbook does not read `anthropic:` as a prefix. The model is always given with `--model`, never read from `.env`. The
`models` stage has 16 model runs, or 22 when the extra evaluation sheets are present. Answers are cached, so running a
stage again only asks for new ones.

Then run the stages in order.

```bash
python -m linkgraph.annotation.runbook sec        # fetch filings and reference lists
python -m linkgraph.annotation.runbook resolve    # fetch name histories and resolve companies
python -m linkgraph.annotation.runbook models --model MODEL
```

The `sec` stage fetches the companies listed in [linkgraph/annotation/anchors/](linkgraph/annotation/anchors/). To add
another list to the semiconductor graph, write a file in the same format and pass it with `--anchors FILE` or set
`LINKGRAPH_ANCHORS`. It replaces the prototype list, and the core semiconductor list is still fetched.

For another industry, give the list a corpus name as well. The run then fetches no semiconductor companies and writes its
own files, ending in `linkgraph/annotation/graph/corpus_NAME.sqlite`. The `models` stage skips the comparison runs on the
semiconductor sheets, so it makes 7 model runs.

```bash
python -m linkgraph.annotation.runbook all --anchors cars.json --corpus cars --model MODEL
```

To write the anchor file from tickers, run `python -m linkgraph.annotation.anchors_from_tickers F GM TSLA --out cars.json`.
It looks each ticker up in SEC's saved ticker list and writes nothing if one is missing.

You can also set `LINKGRAPH_CORPUS`. The extraction rules and prompts were measured only on semiconductor filings. To measure
them on your corpus, draw a sheet with `python -m linkgraph.annotation.relations_sheet --draw-corpus NAME` and label it as
[ANNOTATION.md](ANNOTATION.md) describes. The next `models` run scores every arm on it in
`linkgraph/annotation/labels/runs/compare_arms.md`. To grow the company list from an SIC code, run
`python -m linkgraph.annotation.universe --links linkgraph/annotation/corpus_NAME_links.json --sic CODE`.

Links from prose, tables and XBRL tags use cached model answers. A graph built before the `models` stage therefore contains
only subsidiaries from Exhibit 21, the list of subsidiaries attached to a 10-K (for example,
[NVIDIA's for 2025](https://www.sec.gov/Archives/edgar/data/1045810/000104581025000023/subsidiariesofregistrantfy.htm)). The `sec` stage may stop when it flags a company. Check the company on EDGAR, then run
the stage again with `--accept-survey`.

## Use the graph

```bash
DB=linkgraph/annotation/graph/semis_all.sqlite

python -m linkgraph.store.view --db $DB                            # write the interactive page
python -m linkgraph.store.export --db $DB --cutoff 2020-01-01      # write a Gephi file
python -m linkgraph.checks.graph_checks --db $DB                   # run the entity and temporal checks
```

The page and export use the graph's semantic check run. If the graph contains several runs, choose one with
`--semantic MODEL@PROMPT`. If it contains none, use `--no-semantic` to show every link.

The viewer uses the [company logo catalogue](linkgraph/annotation/company_logos.json) by default. Pass `--company-logos`
to use another catalogue. Key each record by its stable graph company ID, then record its SEC `filing`, the
`filing_website` named in that filing, the `official_site` it resolves to, the reviewed `company_domain`, the `brand_page`,
and the `logo_url` linked from that page. Follow those links directly to review the destination and logo before saving
the image. Set `asset` to its path relative to the catalogue and `sha256` to the digest of the reviewed file.

The exporter checks the filing against the company's CIK and the saved filing, then checks the local image digest. It
embeds the source record and any verified image in the HTML. An absent or unverified image shows company initials. The
export and viewer need no network access for logos. Company details use annual filing covers when available at the
cutoff, with separate labels for SEC reference fields. Saved lists and tracked companies live in the browser, with
import and export under **Lists → Saved**.

You can also read filings without a graph. This requires `SEC_USER_AGENT` and returns passages with quotes that passed the
source check.

```python
from linkgraph.questions import evidence

evidence(accession="0000104169-17-000021", ticker="WMT", question="Which customers or suppliers are material?")
```

## Layout

| Path | Holds |
| --- | --- |
| [linkgraph/](linkgraph/) | The Python package for fetching, extraction and research. Its [README](linkgraph/README.md) describes each module |
| [frontend/](frontend/) | The React viewer, built to one HTML file |
| [tests/](tests/) | The test suite, which uses `unittest` |

## Tests

```bash
python -m pip install -r linkgraph/requirements-research.txt
python -m unittest discover -s tests -t .
```

Run `npm run typecheck` in `frontend/` to check the viewer's types.

GitHub Actions runs the tests, the viewer build and an import check of every module on each pull request
([checks.yml](.github/workflows/checks.yml)).

## Licence

The code is released under the [MIT Licence](LICENSE). The filings it reads come from SEC EDGAR, and the industry returns
used in the research come from the Kenneth French data library under its own terms.

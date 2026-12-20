<div align="center">

<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/kit/svg/linkage-horizontal-reversed.svg">
    <img src="brand/kit/svg/linkage-horizontal-colour.svg" alt="linkage" width="480">
  </picture>
</p>

[![Python 3.11, 3.12 and 3.13](https://img.shields.io/badge/Python-3.11%20%7C%203.12%20%7C%203.13-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Data from SEC EDGAR](https://img.shields.io/badge/data-SEC%20EDGAR-1F4E79)](https://www.sec.gov/search-filings)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-green)](LICENSE)

</div>

<p align="center"><strong>A network of company relationships from SEC filings.</strong></p>

Linkage builds a point-in-time graph of company relationships from SEC 10-K
filings. It finds customers, suppliers, subsidiaries, competitors and partners,
and records the source evidence and when each filing became public.

Choose a date to see what had been disclosed by then. Later filings can update
or end a relationship, while links without fresh evidence become stale. The
interactive viewer lets you explore the timeline and open the source filings.
You can also export a snapshot to Gephi.

**[Open the live demo](https://kevinlgoh.github.io/linkage/)**, built from 776 semiconductor 10-Ks filed from 2009 to 2026.
It is a single 4.4 MB page.

## Screenshots

![The network of semiconductor companies, coloured by community](docs/images/viewer-overview.png)

![NVIDIA selected, with its suppliers, customers and company details](docs/images/viewer-company.png)

![NVIDIA in the company focus layout, with suppliers on the left and customers on the right](docs/images/viewer-focus.png)

## How it works

```mermaid
flowchart LR
    A[SEC filings] --> B[Extract and check links]
    B --> C[(SQLite graph)]
    C --> D[Interactive viewer]
    C --> E[Gephi export]
```

## Results

The demo graph covers 53 companies, 43 of them semiconductor makers, and 776 of their 10-Ks, filed from 2009 to 2026. It holds 66,667
dated assertions about 11,754 relationships between 7,626 companies: 5,267 subsidiaries from Exhibit 21, 3,378 supply links,
1,911 competitors and 1,198 partners. All but 18 assertions pass the source check, and no assertion is available before
its filing was published.

**Accuracy.** On a holdout of filings that were labelled by hand and never used for tuning, the first
extractor, a set of text patterns, found named customers and suppliers with 64% precision and 69% recall. With the semantic
check added, precision rose to 93% and recall fell to 65%. That extractor has since been removed. A model now reads the links
and a second pass checks them, and that combination has not been scored on the holdout yet.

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

Use Python 3.11, 3.12 or 3.13 and run these commands from the repository root.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r linkgraph/requirements-structured.txt -r linkgraph/requirements-anthropic.txt
cp .env.example .env
```

Set `SEC_USER_AGENT` in `.env` to your name and contact email. Add an API key
for the model provider you plan to use. See [the example settings](.env.example)
and [optional dependencies](linkgraph/README.md#optional-dependencies).

## Build the graph

The default run uses two company lists, including a core semiconductor list.
It fetches their filings and builds the graph in three stages.

```bash
python -m linkgraph.annotation.runbook sec
python -m linkgraph.annotation.runbook resolve
python -m linkgraph.annotation.runbook models --model MODEL
```

Replace `MODEL` with the model's provider and name, and set that provider's key.

| Provider | `--model` | Key |
|---|---|---|
| OpenRouter | `openrouter:openai/gpt-5.6-sol` | `OPENROUTER_API_KEY` |
| OpenAI | `openai:gpt-5.6-sol` | `OPENAI_API_KEY` |
| Anthropic | `anthropic:claude-sonnet-5-5` | `ANTHROPIC_API_KEY`, or sign in with `ant auth login` |

The `models` stage calls a paid API unless you use a
[local model](linkgraph/README.md#local-models). A first full run sends tens of
millions of input tokens, so check your provider's prices first. Answers are
cached, so reruns only pay for new or changed passages.

The graph is written to `linkgraph/annotation/graph/semis_all.sqlite`. You can
rerun a stage to reuse downloaded data and cached model responses. See the
[runbook notes](linkgraph/README.md#runbook) to preview the full run, build a
graph for another industry or troubleshoot the SEC survey.

## Open the interactive viewer

Install Node.js 24, then build the viewer and generate a standalone HTML file.

```bash
npm --prefix frontend install
npm --prefix frontend run build
python -m linkgraph.store.view \
  --db linkgraph/annotation/graph/semis_all.sqlite \
  --out linkage.html
```

Open `linkage.html` in your browser. Use the timeline to change the cutoff date,
search for a company or follow an evidence link back to its filing.

## Export to Gephi

```bash
python -m linkgraph.store.export \
  --db linkgraph/annotation/graph/semis_all.sqlite \
  --cutoff 2020-01-01 \
  --out linkage-2020.gexf
```

The viewer and export hide claims rejected by the stored semantic check.
If the graph contains more than one check run, select one with
`--semantic MODEL@PROMPT`. Use `--no-semantic` to turn off that filter.

## Develop

See the [Python package README](linkgraph/README.md) for the filing API,
settings and module layout. The React viewer lives in [frontend/](frontend/).

```bash
python -m pip install -r linkgraph/requirements-research.txt
python -m unittest discover -s tests -t .
npm --prefix frontend run typecheck
```

GitHub Actions runs the Python tests, viewer build and module import check on
pull requests. See [the checks workflow](.github/workflows/checks.yml).

## Licence

The code is released under the [MIT Licence](LICENSE). The filings it reads come from SEC EDGAR, and the industry returns
used in the research come from the Kenneth French data library under its own terms. The viewer includes the Outfit font
under the SIL Open Font License 1.1.

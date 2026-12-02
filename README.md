<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/kit/svg/linkage-horizontal-reversed.svg">
    <img src="brand/kit/svg/linkage-horizontal-colour.svg" alt="linkage" width="280">
  </picture>
</h1>

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Data from SEC EDGAR](https://img.shields.io/badge/data-SEC%20EDGAR-1F4E79)](https://www.sec.gov/search-filings)

**A point-in-time network of company relationships, built from SEC filings.**

Linkage reads 10-K filings, finds customers, suppliers, subsidiaries, competitors and partners, and stores each link with
the quote it came from and the time the filing became public. Ask for the graph on a past date and you get only what had
been disclosed by then.

The research question is whether these links help predict industry returns. That test has not been run.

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

## Status

| Part | State |
| --- | --- |
| Corpus | 741 10-K filings from 53 semiconductor registrants, filed from 2009 to 2025. Manifests are tracked, filings are not |
| Graph | Built locally and not in the repository. The current pipeline has built a 69-filing sample. The 741-filing graph still holds links from the older rules. Links are extracted claims, not verified facts |
| Accuracy | Measured on earlier code only. Labelling has stopped, so the current pipeline has no accuracy figure |
| Research | [RESEARCH.md](RESEARCH.md) is a draft. The code has run on made-up data only |

The scores below are for named customers and suppliers in 108 passages that were kept apart from development. The rules
were frozen before labelling.

| Method, on the fresh holdout | Precision | Recall |
| --- | --- | --- |
| Rules | 64% | 69% |
| Rules, then the semantic check | 93% | 65% |
| Rules, with a model on unsettled passages | 58% | 88% |
| Model alone | 45% | 92% |

The three model rows used gpt-6-luna. Every row counts each passage alike. Weighted by the size of the pool each passage was
drawn from, the rules score 52% and 56%, and the model alone 6% and 91%. The target was 90% precision and 75% recall, and
no method met both. Extraction now has a model read whole filing sections and then runs the semantic check, a combination
these rows do not score. The full results are in [FEASIBILITY.md](FEASIBILITY.md).

## What you get

**Quoted evidence.** A link keeps the passage or table row it came from. The source check tests that the quote is really
in the filing.

**History without hindsight.** Assertions are never edited. Corrections and terminations are added as new ones, and every
query has a cutoff date. A link with no fresh evidence goes stale rather than ending.

**A semantic check.** A model reads each text and table claim against its own passage. Exports and the page hide the claims
it denies by default. Links from XBRL tags and Exhibit 21 are not covered by this check.

**An interactive page.** One HTML file with a timeline, search, communities and evidence links that open the filing on
sec.gov, at the quote where it could be placed.

**A Gephi export.** A GEXF file for any cutoff.

## Install

Linkage needs Python 3.12. Run everything from the root of this repository, because the package is imported by name.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r linkgraph/requirements-structured.txt
cp .env.example .env
```

Set `SEC_USER_AGENT` in `.env` to your name and a contact email, which SEC asks for. Model runs also need the API key of
their provider. [.env.example](.env.example) lists every setting.

The other requirement files are optional.

| File | Needed for |
| --- | --- |
| [requirements-research.txt](linkgraph/requirements-research.txt) | `research/` and `validation/` |
| [requirements-communities.txt](linkgraph/requirements-communities.txt) | Leiden communities. Without it, Louvain is used |
| [requirements-dense.txt](linkgraph/requirements-dense.txt) | Search by meaning |

The interactive page needs Node.js once, to build the viewer.

```bash
cd frontend && npm install && npm run build && cd ..
```

## Build the graph

A fresh clone holds the manifests and labels, but no filings, links or graph. The runbook fetches and builds them in three
stages and checks each result before the next. Print the commands first.

```bash
python -m linkgraph.annotation.runbook all --model openrouter:MODEL_ID --price-as claude-haiku-5-5 --budget 1 --dry-run
```

Then run the stages in order.

```bash
python -m linkgraph.annotation.runbook sec        # fetch filings and reference lists
python -m linkgraph.annotation.runbook resolve    # fetch name histories and resolve companies
python -m linkgraph.annotation.runbook models --model openrouter:MODEL_ID --price-as claude-haiku-5-5 --budget 1
```

Replace `MODEL_ID` with a model your provider serves. `--price-as` names the known prices used to enforce the budget, and
can be left out for a model whose prices are known here. With it, unclear company successions are left undecided.

The `models` stage costs money. `--budget` is the most US$ for **each** model run. The stage has 15 runs, or 21 when the
extra evaluation sheets are present. Answers are cached, so running a stage again pays only for new ones.

Links from prose, tables and XBRL tags come from cached model answers, so a graph built before the `models` stage has only
Exhibit 21 subsidiaries. The `sec` stage may stop on a flagged company. Check it on EDGAR, then run the stage again with
`--accept-survey`.

## Use the graph

```bash
DB=linkgraph/annotation/graph/semis_all.sqlite

python -m linkgraph.store.view --db $DB                            # write the interactive page
python -m linkgraph.store.export --db $DB --cutoff 2020-01-01      # write a Gephi file
python -m linkgraph.checks.graph_checks --db $DB                   # run the entity and temporal checks
```

The page and the export use the graph's one semantic check run. If there are several, name one with
`--semantic MODEL@PROMPT`. If there are none, `--no-semantic` shows every link.

Filings can also be read without a graph. This needs `SEC_USER_AGENT` and returns passages with quotes that passed the
source check.

```python
from linkgraph.questions import evidence

evidence(accession="0000104169-17-000021", ticker="WMT", question="Which customers or suppliers are material?")
```

## Layout

| Path | Holds |
| --- | --- |
| [linkgraph/](linkgraph/) | The Python package, from fetching to research. Its [README](linkgraph/README.md) describes each module |
| [frontend/](frontend/) | The React viewer, built to one HTML file |
| [tests/](tests/) | The test suite, which uses `unittest` |

## Documentation

| Document | Covers |
| --- | --- |
| [SCHEMA.md](SCHEMA.md) | Tables, edge types, time rules, checks, exports and known gaps |
| [FEASIBILITY.md](FEASIBILITY.md) | What was measured, and what is not known |
| [ANNOTATION.md](ANNOTATION.md) | How the relationship labels were defined |
| [RESEARCH.md](RESEARCH.md) | The draft research specification |
| [PARSER_PLAN.md](PARSER_PLAN.md) | The parser replacement and its measurements |
| [CONSTANTS_AUDIT.md](CONSTANTS_AUDIT.md) | An audit of values that need manual upkeep |

## Tests

```bash
python -m pip install -r linkgraph/requirements-research.txt
python -m unittest discover -s tests -t .
```

Check the viewer's types with `npm run typecheck` in `frontend/`.

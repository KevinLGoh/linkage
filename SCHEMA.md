# Graph schema

Phase 1 · 27 November 2026 · KG

This file records the graph schema and temporal update rules **as built**, not as planned. The plan is in
[`PLAN.md`](PLAN.md), Graph data model. The store is standard-library SQLite: `linkgraph/store/temporal.py` holds the
schema and queries, `load.py` fills it from the semiconductor corpus, and `export.py` writes a Gephi view.

```
python -m linkgraph.store.load [--replace]                     # semis_links.json → annotation/graph/semis.sqlite
python -m linkgraph.store.export --cutoff 2020-01-01 [--include-owns]
```

## Tables

Three of the plan's nine tables exist: `relationships`, `documents` and `assertions` (the plan's
`relationship_assertions`). `entities`, `securities`, `entity_identifiers`, `entity_aliases`, `events` and `market_data`
do not. `assertion_sources` is an addition, made by `load.py`.

| Table | Built in | Holds |
| --- | --- | --- |
| `relationships` | temporal.py | One canonical edge: `source`, `target`, `type`, `scope` (unused, empty), unique together |
| `documents` | temporal.py | One source document: `id`, `published_at`, `available_at`, `ingested_at`, `availability_observed` |
| `assertions` | temporal.py | One dated claim from one document: `relationship_id`, `document_id`, `kind`, `valid_from`, `valid_to`, `exposure`, `quote`, `supersedes` |
| `assertion_sources` | load.py | Extraction provenance per assertion: `slot`, `role`, `status`, `method` (text, table, xbrl, ex21), raw `issuer` and `counterparty` names, `narrative_id`, `jurisdiction`, `source_check` |

Times are ISO 8601 text in UTC, to the second. `assertion_sources` keeps what the store's columns cannot: the extractor's
own status, the raw counterparty spelling (needed for entity resolution later) and the Exhibit 21 jurisdiction.

## Edge types and direction

The type fixes the direction. Each direction carries its own exposure, so a link is never stored both ways.

| Type | Runs from → to | Extracted role |
| --- | --- | --- |
| `supplies_to` | supplier → customer | `customer`: issuer → counterparty; `supplier`: counterparty → issuer |
| `owns` | parent → subsidiary | `subsidiary` (Exhibit 21): issuer → counterparty |

## Node identity until the company master exists

There is no `entities` table, so a node is a string id.

| Node | Id | Rule |
| --- | --- | --- |
| Corpus business | `business:<key>` | `business()` in relations_sheet.py: Avago, Broadcom Ltd and Broadcom Inc are one business, `broadcom` |
| Customer or supplier | `name:<words>` | `words()` from score_relations.py, joined by hyphens: lower case, punctuation and legal forms removed |
| Subsidiary | `name:<words>` | Same, but legal forms kept, so `NVIDIA GmbH` and `NVIDIA Ltd` stay two nodes; footnote marks like `(13)` removed |

A counterparty becomes a corpus business by name:

- A customer or supplier maps to a business when `same_firm` matches one of that business's issuer names, after the
  EDGAR state suffix (`/DE`, `/CA/`) is removed. If several businesses match, only an identical normalised name decides;
  otherwise it stays a `name:` node and is counted as ambiguous.
- A subsidiary maps to a business only when its full name, legal form included, equals that business's issuer name, and
  never to its own parent. So `NVIDIA Ltd` under NVIDIA stays a subsidiary node, while `Xilinx, Inc` under AMD becomes
  `business:xilinx`.
- A counterparty with no words left (`Inc.`, `(12)`, empty) is skipped and counted. So is a customer or supplier that
  resolves to the issuer itself. Tests: `DirectionTest` in `tests/test_store_load.py`.

On the semiconductor corpus: 23 business nodes and 1,472 name nodes; 11 `supplies_to` edges and 1 `owns` edge join two
businesses; no ambiguous names.

## Extracted status to assertion kind

| Extracted status | Kind | Why |
| --- | --- | --- |
| `current`, `past`, `unclear` | `asserts` | Each says the link existed at some point; the store has no confidence column, so `unclear` is kept in `assertion_sources` only |
| `terminated` | `terminates` | The filing reports the link ended |
| `negated` | `negates` | The filing denies the link |
| `proposed` | not loaded | `asserts` would read as active now; `negates` would claim a denial nobody made. Skipped and counted |

`valid_from` and `valid_to` stay empty: a 10-K date is when the link became known, not when it began or ended. Exposure is
kept as extracted (`12% revenue`, `named`); an empty exposure is stored as missing, not zero. Within one document,
assertions are written in the order asserts, terminates, negates, so a termination in the same filing as a mention wins.

## Documents and time

One document per 10-K slot (`amd_2019`).

| Field | Value | Observed or reconstructed |
| --- | --- | --- |
| `published_at` | EDGAR `acceptanceDateTime` from semis_manifest.json, read as UTC | Observed |
| `available_at` | Acceptance plus 30 minutes of assumed pipeline latency | Reconstructed |
| `ingested_at` | The time the loader ran, one value per run | Observed, but not historical |
| `availability_observed` | Always false | — |

A slot with no links still gets a document, since silence is evidence too. A database is never appended to: the loader
refuses an existing file unless `--replace` rebuilds it.

## Update rules and how they are enforced

| Rule (PLAN.md) | Enforcement | Test |
| --- | --- | --- |
| Original assertions are never changed | Triggers abort UPDATE and DELETE on `documents`, `assertions` and `assertion_sources` | `test_original_assertions_are_never_changed`, `test_loaded_rows_are_written_once` |
| Corrections and terminations are new assertions | `corrects` needs `supersedes`; `terminates` is its own row | `test_a_correction_is_a_new_assertion_seen_only_once_available`, `test_statuses_map_to_assertion_kinds` |
| Silence does not end a relationship | Status is `stale` after 456 days unconfirmed, never `ended` | `test_silence_does_not_end_a_relationship`, `test_december_2024_stale_not_ended` |
| Conflicting assertions are all kept | `asserts` plus `negates` gives `conflicted`, with every claim listed | `test_conflicting_assertions_are_all_kept` |
| A historical query cannot see later evidence | Every query filters on `documents.available_at <= cutoff` | `test_a_cutoff_hides_evidence_available_later`, `test_a_snapshot_sees_only_filings_available_by_the_cutoff` |
| Derived values are point-in-time | Status, last confirmation, evidence count and exposure are computed per query, never stored; export labels too | `test_derived_values_are_point_in_time` |

Tests are in `tests/test_temporal.py` and `tests/test_store_load.py`.

## Derived state

`state(relationship, cutoff)` returns one of:

| Status | Meaning |
| --- | --- |
| `active` | Positive evidence, last confirmed within 456 days |
| `stale` | Positive evidence, none within 456 days, no termination |
| `ended` | The latest claim is a termination |
| `conflicted` | Both positive and negating claims are visible |
| `unknown` | Nothing visible, or only negations |

`snapshot(cutoff)` lists every relationship with a visible claim.

## Gephi export

`export.py` writes GEXF 1.3 from `snapshot(cutoff)`. A bare date cutoff means the start of that day in UTC.

| Element | Attributes |
| --- | --- |
| Node | `label` (latest visible issuer name, else the most common visible spelling), `kind` (issuer or counterparty), `sector` (`semiconductors` for corpus businesses, else `unknown`), `community` |
| Edge | `label` and `relation` (the type; GEXF reserves `type` for directed or undirected), `status`, `evidence_count` (also the weight, floored at 1), `exposure` (latest visible one with a number, else latest), `last_confirmed_at` |

Edges whose state is `unknown` (only negations) are left out. `owns` edges are left out unless `--include-owns` is given.
Communities come from asynchronous label propagation on the undirected exported graph, visiting nodes in sorted order
with sorted tie-breaks, numbered by size. This is a deterministic stand-in: **Leiden is the planned method**, once a
graph library is installed.

## Known gaps

- Node identity is by name, not point in time. `Broadcom` in a 2014 filing means Broadcom Corp, but name matching cannot
  tell; a counterparty that matches both is left as a name node. Aliases such as Foxconn and Hon Hai stay apart.
- Name nodes inherit extraction noise: truncated names (`Bhd`, `Interactive Entertainment LLC`), years and phrases
  (`2019`, `China-based`) and run-together lists become nodes.
- Extraction status, method, `narrative_id` and jurisdiction live in `assertion_sources`, which `state()` ignores. There
  is no extraction or resolution confidence anywhere.
- Most `terminated` links are extractor misreads of revenue-share sentences, so most `ended` edges are wrong upstream.
- 31 `owns` targets carry two jurisdictions: same-named subsidiaries in different countries may be merged.
- `proposed` links are not stored. `superseded_at` from the plan is not a column; supersession is the `corrects` row.
- No `valid_from` or `valid_to` is filled from 10-K text.
- Exposure is free text, not parsed into the plan's five exposure classes.
- `available_at` is reconstructed for every document; `availability_observed` is never true.
- `snapshot` runs one query per relationship and has no index on `assertions.relationship_id`; fine at 1,543
  relationships, not at scale.
- No entity, security or market data tables, so nothing yet maps a node to a tradable security.

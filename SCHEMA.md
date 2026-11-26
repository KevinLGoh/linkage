# Graph schema

Phase 1 · 27 November 2026 · KG

This file records the graph schema and temporal update rules **as built**, not as planned. The plan is in
[`PLAN.md`](PLAN.md), Graph data model. The store is standard-library SQLite: `linkgraph/store/temporal.py` holds the
schema and queries, `load.py` fills it from the semiconductor corpus, `export.py` writes a Gephi view and
`communities.py` finds its communities.

```
python -m linkgraph.store.load [--replace]                     # semis_links.json → annotation/graph/semis.sqlite
python -m linkgraph.store.export --cutoff 2020-01-01 [--include-owns]
```

## Tables

Three of the plan's nine tables exist: `relationships`, `documents` and `assertions` (the plan's
`relationship_assertions`). `entities`, `securities`, `entity_identifiers`, `entity_aliases`, `events` and `market_data`
do not. All three are in `temporal.py`.

| Table | Holds |
| --- | --- |
| `relationships` | One canonical edge: `source`, `target`, `type`, `scope` (unused, empty), unique together |
| `documents` | One source document: `id`, `published_at`, `available_at`, `ingested_at`, `availability_observed` |
| `assertions` | One dated claim from one document: `relationship_id`, `document_id`, `ordinal`, `kind`, `valid_from`, `valid_to`, `exposure`, `quote`, `supersedes`, `confidence`, and the provenance columns below |

Times are ISO 8601 text in UTC, to the second. Indexes: `assertions(relationship_id)` and `documents(available_at)`.

Provenance is a set of nullable columns on `assertions`, not a child table. It is one-to-one with the assertion, so the
assertion's write-once triggers cover it, and no claim can exist with half its provenance written. `state()` reads none
of it.

| Column | Holds |
| --- | --- |
| `method` | `text`, `table`, `xbrl`, `ex21` or `llm` (checked) |
| `role` | The counterparty's extracted role: `customer`, `supplier` or `subsidiary` |
| `source_status` | The extractor's own status (`current`, `unclear`, `proposed`…), before mapping to a kind |
| `raw_issuer`, `raw_counterparty` | Names as filed, needed for entity resolution later |
| `narrative_id`, `jurisdiction`, `source_check` | Passage id, Exhibit 21 jurisdiction, whether the quote was found in the source |
| `confidence` | Extraction confidence in [0, 1]; empty for rule links, which have none |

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

On the semiconductor corpus: 23 business nodes and 1,521 name nodes; 13 `supplies_to` edges and 1 `owns` edge join two
businesses; no ambiguous names.

## Extracted status to assertion kind

| Extracted status | Kind | Why |
| --- | --- | --- |
| `current`, `past`, `unclear` | `asserts` | Each says the link existed at some point; `unclear` survives only in `source_status` |
| `terminated` | `terminates` | The filing reports the link ended |
| `negated` | `negates` | The filing denies the link |
| `proposed` | `proposes` | Stored, but never read as active; see Derived state |

`valid_from` and `valid_to` stay empty: a 10-K date is when the link became known, not when it began or ended. Exposure is
kept as extracted (`12% revenue`, `named`); an empty exposure is stored as missing, not zero. Within one document,
claims are read by `ordinal`, the link's position in its slot's list, counted before any skips: a termination stated
after a mention in the same filing wins, and one stated before it loses. The list is extraction order (text passages,
then XBRL members, then Exhibit 21), which approximates order in the filing.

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
| Original assertions are never changed | Triggers abort UPDATE and DELETE on `documents` and `assertions`, provenance included | `test_original_assertions_are_never_changed`, `test_provenance_is_stored_with_the_assertion_and_written_once`, `test_loaded_rows_are_written_once` |
| Corrections and terminations are new assertions | `corrects` needs `supersedes`; `terminates` is its own row | `test_a_correction_is_a_new_assertion_seen_only_once_available`, `test_statuses_map_to_assertion_kinds` |
| Silence does not end a relationship | Status is `stale` after 456 days unconfirmed, never `ended` | `test_silence_does_not_end_a_relationship`, `test_december_2024_stale_not_ended` |
| Conflicting assertions are all kept | `asserts` plus `negates` gives `conflicted`, with every claim listed | `test_conflicting_assertions_are_all_kept` |
| A historical query cannot see later evidence | Every query filters on `documents.available_at <= cutoff` | `test_a_cutoff_hides_evidence_available_later`, `test_a_snapshot_sees_only_filings_available_by_the_cutoff` |
| Derived values are point-in-time | Status, last confirmation, evidence count and exposure are computed per query, never stored; export labels too | `test_derived_values_are_point_in_time` |

Tests are in `tests/test_temporal.py`, `tests/test_store_load.py` and `tests/test_communities.py`.

## Derived state

`state(relationship, cutoff)` reads the visible claims in order of `published_at`, then `ordinal`, then id, and
returns one of:

| Status | Meaning |
| --- | --- |
| `proposed` | Only proposals are visible |
| `active` | Positive evidence, last confirmed within 456 days |
| `stale` | Positive evidence, none within 456 days, no termination |
| `ended` | The latest claim is a termination |
| `conflicted` | Both positive and negating claims are visible |
| `unknown` | Nothing visible, or only negations (and proposals) |

A proposal is never evidence that a link exists: once any other claim is visible it is ignored, and it never counts
toward `evidence_count`, `last_confirmed_at` or exposure. So a later `asserts` makes the link active, and a `terminates`
ends it. A `corrects` is positive evidence whatever it supersedes, a proposal included.

`snapshot(cutoff)` lists every relationship with a visible claim. It runs one query, ordered by relationship, and groups
in Python; a test checks it equals `state()` per relationship on a random fixture.

## Gephi export

`export.py` writes GEXF 1.3 from `snapshot(cutoff)`. A bare date cutoff means the start of that day in UTC.

| Element | Attributes |
| --- | --- |
| Node | `label` (latest visible issuer name, else the most common visible spelling), `kind` (issuer or counterparty), `sector` (`semiconductors` for corpus businesses, else `unknown`), `community` |
| Edge | `label` and `relation` (the type; GEXF reserves `type` for directed or undirected), `status`, `evidence_count` (also the weight, floored at 1), `exposure` (latest visible one with a number, else latest), `last_confirmed_at` |

Edges whose state is `unknown` (only negations, perhaps with proposals) or `proposed` are left out. `owns` edges are left out unless
`--include-owns` is given.

Communities come from Louvain modularity optimisation (`communities.py`, pure Python) on the undirected exported graph:
both directions of a pair add their weights, and each edge weighs its evidence count, floored at 1 like the GEXF weight.
Nodes and candidate communities are visited in sorted order, a node moves only for a strictly positive gain, ties go to
the smallest community, and communities are numbered by size, so a rerun gives the same file under any hash seed.
Louvain can return a community that is internally disconnected (none are, at the three cutoffs below). **Leiden**, which
guarantees connected communities, **is still the planned method**; it needs a graph package the owner has not approved.

| Cutoff | Nodes | Edges | Communities | Modularity | Largest |
| --- | --- | --- | --- | --- | --- |
| 2015-01-01 | 86 | 91 | 11 (label propagation: 15) | 0.776 (0.720) | 14, 13, 10 |
| 2020-01-01 | 137 | 166 | 11 (14) | 0.717 (0.652) | 29, 19, 16 |
| 2025-01-01 | 147 | 188 | 11 (11) | 0.682 (0.589) | 31, 25, 17 |

## Known gaps

- Node identity is by name, not point in time. `Broadcom` in a 2014 filing means Broadcom Corp, but name matching cannot
  tell; a counterparty that matches both is left as a name node. Aliases such as Foxconn and Hon Hai stay apart.
- Name nodes inherit extraction noise: truncated names (`Bhd`, `Interactive Entertainment LLC`), years and phrases
  (`2019`, `China-based`) and run-together lists become nodes.
- `state()` ignores provenance and `confidence`, and `confidence` is empty for every loaded link. There is no resolution
  confidence.
- Most `terminated` links are extractor misreads of revenue-share sentences, so most `ended` edges are wrong upstream.
- 35 `owns` targets carry more than one jurisdiction: same-named subsidiaries in different countries may be merged.
- `superseded_at` from the plan is not a column; supersession is the `corrects` row. A proposal never goes stale.
- The corpus has no `proposed` links yet (3,054 `current`, 1 `terminated`), so proposals are tested on synthetic data only.
- No `valid_from` or `valid_to` is filled from 10-K text.
- Exposure is free text, not parsed into the plan's five exposure classes.
- `available_at` is reconstructed for every document; `availability_observed` is never true.
- A database built before `ordinal` and the provenance columns must be rebuilt with `--replace`.
- No entity, security or market data tables, so nothing yet maps a node to a tradable security.

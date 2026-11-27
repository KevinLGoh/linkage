# Graph schema

Phase 1 · 27 November 2026 · KG

This file records the graph schema and temporal update rules **as built**, not as planned. The plan is in
[`PLAN.md`](PLAN.md), Graph data model. The store is standard-library SQLite: `linkgraph/store/temporal.py` holds the
schema and queries, `load.py` fills it from the semiconductor corpus, `export.py` writes a Gephi view and
`communities.py` finds its communities.

```
python -m linkgraph.store.load [--replace]                     # semis_links.json → annotation/graph/semis.sqlite
python -m linkgraph.store.load --db linkgraph/annotation/graph/semis_all.sqlite --links linkgraph/annotation/semis_all_links.json \
    --manifest linkgraph/annotation/semis_all_manifest.json --replace     # the all-years graph, kept apart
python -m linkgraph.store.export --cutoff 2020-01-01 [--include-owns] [--include-prose-roles] [--communities auto|leiden|louvain]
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
assertion's write-once triggers cover it, and no claim can exist with half its provenance written. `state()` reads only
`source_status`, to distinguish historical evidence from a present confirmation.

| Column | Holds |
| --- | --- |
| `method` | `text`, `table`, `xbrl`, `ex21` or `llm` (checked) |
| `role` | The counterparty's extracted role: `customer`, `supplier`, `subsidiary`, `competitor` or `partner` |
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
| `competes_with` | issuer → rival | `competitor`: issuer → counterparty |
| `partners_with` | issuer → partner | `partner` (joint venture, alliance, merger party): issuer → counterparty |

Rivalry and partnership are symmetric in meaning but stored directed, from the issuer whose filing states them. So A's
filing naming B and B's filing naming A give two relationships, one per point of view; a reader wanting the undirected link
takes either. `type` itself is not checked by the schema; `edge()` in load.py raises on any other role.

## Node identity until the company master exists

There is no `entities` table, so a node is a string id.

| Node | Id | Rule |
| --- | --- | --- |
| Corpus business | `business:<key>` | `business()` in relations_sheet.py: Avago, Broadcom Ltd and Broadcom Inc are one business, `broadcom` |
| Customer or supplier | `name:<words>` | `words()` from score_relations.py, joined by hyphens: lower case, punctuation and legal forms removed |
| Subsidiary | `name:<words>` | Same, but legal forms kept, so `NVIDIA GmbH` and `NVIDIA Ltd` stay two nodes; footnote marks like `(13)` removed |

A counterparty becomes a corpus business by name, on the date of the filing that names it:

- A customer, supplier, rival or partner maps to a business when `same_firm` matches one of that business's names that
  holds on the filing's acceptance date, after the EDGAR state suffix (`/DE`, `/CA/`, `/DEL/`) is removed. If several
  businesses match, only an identical normalised name decides; otherwise it stays a `name:` node and is counted as
  ambiguous.
- `/ADR` is not a state suffix and is never stripped. It identifies a depositary facility's filer rather than the foreign
  issuer, so an ADR-only SEC name is excluded from issuer matching in both the graph and resolution benchmark.
- A business's names are dated (`issuer_names()` in load.py). Links carry EDGAR's current name, which can belong to a later
  owner, so each registrant's name holds:
  - from its first 10-K, or with no start for the first registrant of its business (Avago, not Broadcom Inc.);
  - to its last 10-K plus 456 days, or with no end while it still files;
  - within the name's own dates where `resolve_semis --fetch` has saved the registrant's submission history, and only if
    the name was in use on one of the registrant's own 10-Ks. Former names count the same way.

  So `Broadcom` is Broadcom Corp. in 2014, nobody between May and December 2016, Broadcom Ltd from its December 2016
  10-K to April 2018, when SEC dates its change of name, nobody again until Broadcom Inc.'s first 10-K in December 2018,
  and Broadcom Inc. from then. Renesas Electronics America, a name EDGAR gave IDT after its last 10-K, never counts, so
  mentions of Renesas, a rival, do not resolve to IDT. Without a saved history the current name holds throughout.
- A match is dropped, leaving a name node, when the mention's legal form is of the other family from every name the
  business has had: a US form (Inc, Incorporated, Corp, Corporation) against only foreign ones (Ltd, Limited, Pte, plc, NV,
  AG, GmbH, SA, BV), or the reverse (`form_family()` in load.py). Filings write Inc. and Corporation for each other, so a
  form within one family, or none, says nothing. So MaxLinear's February 2016 "Broadcom Ltd", inside Broadcom Corp.'s
  456-day tail, stays a name node. The first form in the mention decides, so a run-together list takes the form of the
  firm it starts with. Counted as `names of another legal form`: 1 in the all-years graph, 0 in the sampled.
- A subsidiary maps to a business only when its full name, legal form included, equals one of that business's names, on
  any date, and never to its own parent. So `NVIDIA Ltd` under NVIDIA stays a subsidiary node, while `Xilinx, Inc` under AMD becomes
  `business:xilinx`.
- A counterparty with no words left (`Inc.`, `(12)`, empty) is skipped and counted. So is a customer or supplier that
  resolves to the issuer itself. Tests: `DirectionTest` in `tests/test_store_load.py`.

| Graph | Business nodes | Name nodes | Joining two businesses | Ambiguous mentions |
| --- | --- | --- | --- | --- |
| 69 sampled filings (`semis.sqlite`) | 23 | 1,685 | 18 `supplies_to`, 1 `owns`, 45 `competes_with`, 3 `partners_with` | 0 |
| 741 filings, all years (`semis_all.sqlite`) | 50 | 5,275 | 51 `supplies_to`, 3 `owns`, 192 `competes_with`, 18 `partners_with` | 0 (122 before names were dated) |

## Extracted status to assertion kind

| Extracted status | Kind | Why |
| --- | --- | --- |
| `current`, `past`, `unclear` | `asserts` | Each says the link existed at some point; the source status remains available to derived state |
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
| A past disclosure does not confirm present state | It remains evidence but is excluded from state changes, derived exposure and `last_confirmed_at` | `test_a_past_link_is_historical_evidence_not_a_current_confirmation`, `test_a_past_link_neither_refreshes_nor_reactivates` |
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
toward `evidence_count`, `last_confirmed_at` or exposure. So a later current `asserts` makes the link active, and a
`terminates` ends it. A `corrects` is positive evidence whatever it supersedes, a proposal included.

A `past` assertion remains positive historical evidence and counts toward `evidence_count`, but it does not refresh
`last_confirmed_at`, supply the derived exposure, reactivate an ended link or conflict with a present negation. A
relationship supported only by past assertions is therefore stale immediately, with no fabricated confirmation date or
current weight.

`snapshot(cutoff)` lists every relationship with a visible claim. It runs one query, ordered by relationship, and groups
in Python; a test checks it equals `state()` per relationship on a random fixture.

## Gephi export

`export.py` writes GEXF 1.3 from `snapshot(cutoff)`. A bare date cutoff means the start of that day in UTC.

| Element | Attributes |
| --- | --- |
| Node | `label` (latest visible issuer name, else the most common visible spelling), `kind` (issuer or counterparty), `sector` (`semiconductors` for corpus businesses, else `unknown`), `community` |
| Edge | `label` and `relation` (the type; GEXF reserves `type` for directed or undirected), `status`, `evidence_count` (also the weight, floored at 1), `exposure` (latest visible one with a number, else latest), `last_confirmed_at` |

Edges whose state is `unknown` (only negations, perhaps with proposals) or `proposed` are left out. `owns` edges are left out unless
`--include-owns` is given, and `competes_with` and `partners_with` unless `--include-prose-roles` is given: rivals and
partners named in prose describe the industry, not the supply chain. Without `--out`, the file name gains `_owns` and
`_prose` to match.

Communities come from **Leiden** (`leiden()` in `communities.py`, with `igraph` and `leidenalg` pinned in
`linkgraph/requirements-communities.txt`) when those packages are installed, and otherwise from **Louvain** in pure Python.
`--communities auto|leiden|louvain` chooses (auto by default), and the method and package versions are printed and written
into the file's description, so a view never changes method silently. Both run on the undirected exported graph: both
directions of a pair add their weights, and each edge weighs its evidence count, floored at 1 like the GEXF weight.

- **Leiden:** nodes in sorted order, the two directions summed into one edge in sorted order, a fixed seed (20261127), and
  iterations until no node moves. It guarantees connected communities.
- **Louvain:** nodes and candidate communities are visited in sorted order, a node moves only for a strictly positive gain,
  and ties go to the smallest community. It can return a disconnected community, though none is at these cutoffs.

Both number communities by size, then by their smallest member, so a rerun gives the same file under any hash seed.

Customer and supplier edges only. The owner installed the pinned packages on 27 November 2026, so exports now use Leiden,
`runbook` stages included; the Gephi files in `graph/` are Leiden's, byte-identical whether exported in the owner's Python
or a fresh environment with the same versions. Louvain's figures are kept for comparison (`--communities louvain`):

| Graph | Cutoff | Nodes | Edges | Louvain: communities, modularity, largest | Leiden: communities, modularity, largest |
| --- | --- | --- | --- | --- | --- |
| 69 filings | 2015-01-01 | 103 | 117 | 10, 0.716, 23 14 13 | 10, 0.718, 23 14 14 |
| 69 filings | 2020-01-01 | 161 | 201 | 11, 0.676, 33 26 21 | 11, 0.676, 33 26 21 |
| 69 filings | 2025-01-01 | 177 | 227 | 10, 0.658, 43 25 23 | 10, 0.658, 43 26 24 |
| All years | 2015-01-01 | 450 | 646 | 17, 0.671, 59 53 51 | 17, 0.672, 60 55 55 |
| All years | 2020-01-01 | 621 | 891 | 19, 0.666, 92 68 61 | 20, 0.667, 67 62 58 |
| All years | 2025-01-01 | 704 | 1,023 | 16, 0.667, 100 79 70 | 19, 0.664, 77 77 68 |

No community is disconnected under either method. Modularity agrees within 0.003; on the all-years graph Leiden splits the
largest Louvain communities, giving more even ones.

## Known gaps

- Corpus businesses are matched on dated names, but other counterparties are name nodes with no dates. Aliases such as
  Foxconn and Hon Hai, and spellings such as Apple and Apple Computer, stay apart.
- A business's name holds for 456 days after its registrant's last 10-K, so a new firm taking the name in that window is
  read as the old one unless its legal form tells them apart. Mentions after the window, often of an acquired firm's unit
  (AMD's Xilinx, Analog Devices' Linear), stay name nodes.
- Abbreviations (`IDT`) and names a registrant never filed under do not match.
- Gephi labels a business by the issuer name its links carry, EDGAR's current one, so IDT's node reads "Renesas Electronics
  America Inc." at every cutoff, though matching uses its dated names.
- Name nodes inherit extraction noise: truncated names (`Bhd`, `Interactive Entertainment LLC`), years and phrases
  (`2019`, `China-based`) and run-together lists become nodes.
- Apart from `source_status`, `state()` ignores provenance and `confidence`; `confidence` is empty for every loaded link.
  There is no resolution confidence.
- Most `terminated` links are extractor misreads of revenue-share sentences, so most `ended` edges are wrong upstream.
- 35 `owns` targets carry more than one jurisdiction: same-named subsidiaries in different countries may be merged.
- `superseded_at` from the plan is not a column; supersession is the `corrects` row. A proposal never goes stale.
- Proposals now come from the partner rules (proposed mergers): 18 of 3,620 assertions in the 69-filing graph and 200 of
  33,423 in the all-years graph. Their precision is still untested: the partner rules made no prediction on the fresh
  holdout, and found none of its 7 labelled partners.
- No `valid_from` or `valid_to` is filled from 10-K text.
- Exposure is free text, not parsed into the plan's five exposure classes.
- `available_at` is reconstructed for every document; `availability_observed` is never true.
- A database built before `ordinal` and the provenance columns must be rebuilt with `--replace`.
- No entity, security or market data tables, so nothing yet maps a node to a tradable security.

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
python -m linkgraph.store.export --cutoff 2020-01-01 [--include-owns] [--include-prose-roles] [--communities auto|leiden|louvain] [--whole-graph] [--semantic [MODEL] | --no-semantic]
python -m linkgraph.checks.graph_checks --db GRAPH [--write]    # checks 3 and 4 on every assertion; --write stores them
```

## Tables

Three of the plan's nine tables exist: `relationships`, `documents` and `assertions` (the plan's
`relationship_assertions`). `entities`, `securities`, `entity_identifiers`, `entity_aliases`, `events` and `market_data`
do not. Three tables outside the plan hold check outcomes and extraction identity. All six are in `temporal.py`.

| Table | Holds |
| --- | --- |
| `relationships` | One canonical edge: `source`, `target`, `type`, `scope` (unused, empty), unique together |
| `documents` | One source document: `id`, `published_at`, `available_at`, `ingested_at`, `availability_observed` |
| `assertions` | One dated claim from one document: `relationship_id`, `document_id`, `ordinal`, `kind`, `valid_from`, `valid_to`, `exposure`, `quote`, `supersedes`, `confidence`, and the provenance columns below |
| `check_outcomes` | One check's outcome for one assertion under one ruleset; see Check outcomes |
| `document_extractions` | What extracted one document's links; see Extraction identity |
| `assertion_models` | The model and prompt version one LLM link carried; see Extraction identity |
| `unnamed_counterparties` | A customer or supplier a filing reports without naming it: the filer, role, label, method, quote and exposure. Never a node; see Unnamed counterparties |

Times are ISO 8601 text in UTC, to the second. Indexes: `assertions(relationship_id)` and `documents(available_at)`.

The last four tables are not in `SCHEMA`, so a graph built before them lacks them and needs no rebuild. A writer
creates them when it first writes (`CHECK_TABLES` and `EXTRACTION_TABLES`, `CREATE ... IF NOT EXISTS`); opening a graph
creates nothing. Every reader takes an absent table as nothing stored, never as an error. `state()` and `snapshot()` read one only
when given `semantic=...`. The export, the view and `research/contracts.py` give it by default: see Check outcomes.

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
- A counterparty its own filing names by a short form it defines, such as `GLOBALFOUNDRIES Inc. ("GF")`, is named by the
  long form, and so is a name cut short inside a long form the filing defines ("Ajax Foresight Global Manufacturing Sdn"
  inside "… Sdn. Bhd."). A short form its own filing does not define takes the long form the filings accepted by then
  give it, only where they all name one firm, so no mention takes a meaning from a later filing. A short form that
  already begins its long form ("GlobalFoundries" for "GLOBALFOUNDRIES Singapore Pte. Ltd.") stays as written.
  Definitions are found by `annotation/short_forms.py`, a fixed rule for text in parentheses after a name, and read from
  the saved filings at load (`filing_definitions`); the name as written stays in the assertion.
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

## Check outcomes

The plan's four checks on every link (PLAN.md, Research method). Check 1, the source check, is the `source_check` column,
written with the assertion. Checks 3 and 4 run on a built graph (`checks/graph_checks.py`), and `--write` stores their
outcomes in `check_outcomes`, one row per assertion and check.

| Column | Holds |
| --- | --- |
| `assertion_id` | The assertion checked |
| `check_name` | `source`, `semantic`, `entity` or `temporal` (checked) |
| `ruleset` | The check module's `RULESET`: `entity_v1`, `temporal_v1`. A change to any rule's behaviour is a new name |
| `outcome` | `pass`, `fail` or `not_checked` (checked) |
| `reasons` | The reason codes behind the outcome (`Verdict.reasons`), as a JSON list |
| `model`, `prompt_version` | The semantic check's model and prompt; required for it and refused for every other check |
| `inputs_sha256` | What the check read besides the graph: for the entity check, the dated names it rebuilt; else empty |
| `checked_at` | When the outcome was written |

- **Written once per assertion, check and ruleset** (and, for the semantic check, model and prompt version): a unique index
  enforces it, and the runner skips a check whose outcomes the graph already holds under the same ruleset. A later ruleset
  adds rows beside the old ones and replaces none.
- **Point in time through the assertion.** `read_check_outcomes(db, cutoff, assertion_id=... | relationship_id=...)` returns
  an outcome only when its assertion's document was available by the cutoff. `checked_at` is not filtered on.
- **The semantic check gates by default; the others gate nothing.** `snapshot(cutoff,
  semantic=(model, prompt_version))` leaves out, before deriving any state, each assertion whose semantic outcome of that
  run gives `verdict wrong_counterparty`, `verdict wrong_role` or `verdict not_stated`, or from `verify_v4` on a
  counterparty of `kind not_a_company` or `kind unnamed_company`, or that was asked and never given a valid verdict
  (`verdict failed`) (`DENYING_REASONS`), so statuses and evidence counts agree with the edges shown. An assertion the
  check does not cover (an XBRL link, `no_passage`), one judged wrong only in its status, and an Exhibit 21 line stay. A run the graph does not store is an error. `export`, `view` and `research/contracts.py` filter by the
  graph's only run (`chosen_run`), or the one named (`--semantic MODEL@PROMPT`, `Study.semantic`); no run or several is an error. A
  graph with no run and no text, table or model link has nothing to filter. Only `export` and `view` can show every
  link, with `--no-semantic`.
- **Semantic outcomes come with the load.** `annotation/verify_corpus.py` runs `extract/verify.py` on every text and table
  link of a links file, reading the passage text `corpus_links` saved beside the links (`passages`, keyed
  `<method>:<narrative_id>`), and writes `<links stem>.verdicts.<model>.<prompt version>.json`. `load.py --verdicts` stores each run under
  its code tag as the ruleset, with its model and prompt version: `supported` passes; `wrong_status` and `wrong_role`
  fail with `corrected_status <status>` or `corrected_role <role>` recorded but not applied (a `verify_v1` run gave no
  role); the other verdicts fail. From `verify_v2` a role rejected without another allowed role named is no verdict, so
  a distributor the model calls "not a customer" stays visible as `not_checked` rather than hidden. From `verify_v3`
  each verdict also gives the flow, which way the passage has goods or services go (`flow <flow>` in the reasons), and a
  verdict that leaves a customer or supplier role against its own flow, or swaps the two with no flow stated, is no
  verdict either; an XBRL link is `not_checked`
  (`no_passage`); a claim the model gave no valid verdict for is `not_checked` (`verdict failed`); an Exhibit 21 line gets
  none. The loader refuses a run its budget stopped and a run of other links, so rebuilding with `--replace` keeps the
  outcomes, and the runbook passes every complete run of the current links. The loader builds the new graph beside the old
  one and replaces it only when the build succeeds.

On a copy of `semis_all.sqlite` (33,814 assertions), `--write` stored 67,628 outcomes, equal to the read-only report:

| Check | Type | Pass | Fail | Not checked |
| --- | --- | --- | --- | --- |
| Entity | `supplies_to` | 6,011 | 305 | 245 |
| Entity | `owns` | 20,689 | 1,306 | 3 |
| Entity | `competes_with` | 4,712 | 0 | 0 |
| Entity | `partners_with` | 543 | 0 | 0 |
| Temporal | `supplies_to` | 4,859 | 11 | 1,691 |
| Temporal | `owns` | 0 | 0 | 21,998 |
| Temporal | `competes_with` | 4,660 | 52 | 0 |
| Temporal | `partners_with` | 541 | 2 | 0 |

The owner's graphs under `annotation/graph/` hold no outcomes: none was written there.

## Extraction identity

What extracted a document's links, so a freeze can say what built the graph. The loader writes one `document_extractions`
row per document, and an `assertion_models` row for each LLM link that carries a model or prompt version.

| Column | Holds |
| --- | --- |
| `extractor` | `rules`, or an arm of `extract/arm_tags.py`; empty when nothing says |
| `rules_sha256` | SHA-256 of `extract/rules.py` (`rules_sha256()` in relations_sheet.py) |
| `code_tag` | The arm's code tag from `arm_tags.py`; empty for `rules`, which has no tag there |
| `recorded` | `extraction` when the link file recorded the values, `load` when the loader did |
| `links_sha256` | SHA-256 of the link file's bytes as loaded; empty when the links came from no file |
| `recorded_at` | The loader's `ingested_at` |
| `model`, `prompt_version` (`assertion_models`) | As the LLM link carries them, under the key names `llm_arm.py` writes |

What each step records:

| Step | Records | Does not record |
| --- | --- | --- |
| `corpus_links.py` partial file | `rules_sha256`, and the index and passage ruleset, in its header line, to refuse resuming under other rules or with passage ids of another index | — |
| `corpus_links.py` link file, before 28 November 2026 | Per link: `source` (text, table, xbrl, ex21), `source_check`, names, quote, dates | The extractor, any rules hash or code tag, any model |
| `corpus_links.py` link file, since | Per slot also `extraction`: `{"extractor": "rules", "rules_sha256": ..., "index": "source_index_v2", "passages": "passages_v1"}`. The last two say what each link's `narrative_id` is an id of; a record with neither does not say: two such files exist, one with `narrative_v3` ids and one with ids of `source_index_v1` | A code tag (the rules extractor has none); hashes of the other code it runs |
| `store/load.py` | Per document a `document_extractions` row; per LLM link with them, its model and prompt version | Anything the link file does not carry, apart from the load-time values below |

A slot's own `extraction` record is used whole, marked `extraction`; a value it leaves out stays empty. Without it, the
loader records what it can, marked `load`: the extractor is `rules` only when every link in the file is a text, table,
XBRL or Exhibit 21 link, which only `corpus_links.py` makes, and then the rules hash is the one present at load. Otherwise
the extractor and rules hash stay empty. No code tag, model or prompt version is ever filled in by the loader.

The freeze manifest (`validation/manifest.py`) pins each graph's stored identity under `graph_extraction`, and says in
plain words when a graph stores none or some of it was recorded at load. Verification fails when the identity a graph
stores now differs from the pinned one.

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
| Check outcomes are written once; a later check adds beside the old | Triggers `check_outcomes_fixed_u` and `_d` abort UPDATE and DELETE; unique index `check_outcomes_once` on assertion, check, ruleset, model and prompt version; the runner skips a stored ruleset | `test_outcomes_are_written_once_and_a_new_ruleset_adds_beside_the_old`, `test_a_second_write_of_the_same_rulesets_is_refused_and_writes_nothing`, `test_a_new_ruleset_of_one_check_is_added_beside_the_old_outcomes` |
| A check outcome is seen only with its assertion | `read_check_outcomes` filters on the assertion's `documents.available_at <= cutoff` | `test_an_outcome_is_seen_only_once_its_assertion_is` |
| Extraction identity is written once | Triggers `document_extractions_fixed_u` and `_d`, `assertion_models_fixed_u` and `_d`; one row per document or assertion (primary key) | `test_identity_is_counted_by_document_and_written_once` |
| An older graph reads as nothing stored | Readers check `sqlite_master`; opening a store creates no table | `tests/test_store_older_graphs.py` |

Tests are in `tests/test_temporal.py`, `tests/test_store_load.py`, `tests/test_communities.py`, `tests/test_checks_graph.py`
and `tests/test_store_older_graphs.py`.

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
| Node | `label` (latest visible issuer name, else the most common visible spelling), `kind` (issuer or counterparty), `sector` (a corpus business's SEC `sicDescription`, from the registrant holding at the cutoff, else `unknown`), `sic` (its SIC code, where known), `community`. SEC gives today's SIC only |
| Edge | `label` and `relation` (the type; GEXF reserves `type` for directed or undirected), `status`, `evidence_count` (also the weight, floored at 1), `exposure` (latest visible one with a number, else latest), `last_confirmed_at` |

Edges whose state is `unknown` (only negations, perhaps with proposals) or `proposed` are left out. `owns` edges are left out unless
`--include-owns` is given, and `competes_with` and `partners_with` unless `--include-prose-roles` is given: rivals and
partners named in prose describe the industry, not the supply chain. Without `--out`, the file name gains `_owns` and
`_prose` to match.

Communities are found on the **present supply chain** alone (`supply_communities()` in `communities.py`), whatever the
export includes, and afresh at each cutoff:

1. **Supply links only.** `supplies_to` edges; `owns`, `competes_with` and `partners_with` never shape a community, so
   `--include-owns` and `--include-prose-roles` change the edges shown but not the communities.
2. **Active and stale only.** An `ended` or `conflicted` link is exported and shown but does not shape the present
   communities. A node with no active or stale supply link has no `community`.
3. **Equal weights.** Each undirected pair counts once, whatever its direction or evidence count: evidence counts measure
   how often a link is disclosed, not how strong it is. The GEXF `weight` is still the evidence count, for layouts.
4. **The 2-core first**, unless `--whole-graph` is given. Nodes with one neighbour are peeled off until none is left, and the communities are found on what
   remains. Each peeled node then joins the community of the neighbour it hung from, so the many counterparties that only
   one filer names (about three in four nodes) cannot pull a community their way. A component with no cycle is one community.
5. **Leiden** (`leiden()`, with `igraph` and `leidenalg` pinned in `linkgraph/requirements-communities.txt`) when those
   packages are installed, and otherwise **Louvain** in pure Python. `--communities auto|leiden|louvain` chooses (auto by
   default), and the method, package versions and "on the 2-core" are printed and written into the file's description, so a
   view never changes method silently.

- **Leiden:** nodes in sorted order, the two directions summed into one edge in sorted order, a fixed seed (20261127), and
  iterations until no node moves. It guarantees connected communities, and attaching peeled nodes keeps them connected.
- **Louvain:** nodes and candidate communities are visited in sorted order, a node moves only for a strictly positive gain,
  and ties go to the smallest community. It can return a disconnected community, though none is at these cutoffs.

Both number communities by size, then by their smallest member, so a rerun gives the same file under any hash seed.
The owner installed the pinned packages on 27 November 2026, so exports use Leiden, `runbook` stages included. The Gephi
exports and view pages in `graph/` were written again with these rules on 1 December 2026.
Industries describe communities in the interactive view; they never decide them.

The table compares Leiden on the whole present supply graph with the 2-core method, on the stores as of 1 December 2026.
Each cell is communities, modularity and the three largest. Modularity is measured on the whole present supply graph with
equal weights, so the 2-core method, which optimises only the core, scores lower by construction:

| Graph | Cutoff | Nodes | Pairs | 2-core | Whole graph (Leiden) | 2-core, then attach (Leiden) | 2-core, then attach (Louvain) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 69 filings | 2015-01-01 | 102 | 114 | 25 | 12, 0.694, 19 13 11 | 6, 0.597, 40 26 17 | 7, 0.528, 53 20 14 |
| 69 filings | 2020-01-01 | 160 | 197 | 40 | 12, 0.676, 28 25 18 | 8, 0.633, 57 29 28 | 9, 0.636, 55 30 18 |
| 69 filings | 2025-01-01 | 176 | 223 | 45 | 12, 0.666, 36 25 18 | 6, 0.592, 75 38 27 | 6, 0.595, 74 30 28 |
| All years | 2015-01-01 | 429 | 607 | 111 | 16, 0.651, 54 50 39 | 8, 0.598, 160 96 74 | 8, 0.574, 158 117 87 |
| All years | 2020-01-01 | 584 | 828 | 134 | 19, 0.675, 64 62 62 | 10, 0.645, 176 93 81 | 9, 0.632, 146 136 104 |
| All years | 2025-01-01 | 660 | 950 | 150 | 16, 0.676, 94 74 68 | 9, 0.649, 166 104 98 | 9, 0.617, 188 149 100 |

No community is disconnected under either method. Peeling roughly halves the number of communities and makes the largest
two to three times bigger. Few whole-graph communities were one filer with only its own counterparties (two or three per
cutoff on the all-years graph); the change comes from finding communities among the quarter of nodes in the 2-core, where
each counterparty named by one filer no longer weighs in. `--whole-graph`, on both the export and the view, clusters the
whole present supply graph instead, with the same rules 1–3 and 5.

## Interactive view

`view.py` writes one HTML file that opens from disk with no server, after the viewer of the mental-model project: a canvas
that can be dragged and zoomed, a side panel that previews on hover and pins on click, and a search box (`/`). It adds a time
slider over filing years, with a Single year or Year range switch, a label that takes typed years, a play button and the arrow keys.

```bash
python3 -m linkgraph.store.view --db linkgraph/annotation/graph/semis.sqlite
```

| Part | What it shows |
| --- | --- |
| Cutoffs | 1 January of each year from the year of the first filing, which sees nothing, to the year after the last; `--cutoffs` gives others |
| Years | Year range, where the page opens on every year, has two handles for the first and last filing year, both included; on one year they show that year alone. Single year has one handle for one year; switching to it keeps the range's last year, and switching back restores the range. Filing year Y runs from the cutoff of 1 January Y to that of the next, so the graph is as knowable at 1 January after the last year, kept to the links with a claim that became available on or after 1 January of the first; a link's evidence lists those claims, with the earlier ones folded below. Status and counts stay that cutoff's own, from every filing to then. Every year from the first opens with nothing before it, so the years from the first to Y show what was knowable at 1 January Y+1, and no separate point-in-time view is needed. A handle dragged past the other pushes it along, and ← and → slide the years with their number kept |
| Typed years | The label is two boxes for the first and last year, four digits each, with a fixed dash between them that cannot be typed or deleted; Single year has one box. Enter, or leaving both boxes, applies them, years in either order, and a range such as `2015–2019` pasted into a box fills both. A year outside the filings, or a box without four digits, shows why and changes nothing; Escape restores the boxes. They take years only when every cutoff is 1 January, as the default ones are; otherwise only the handles move |
| Play | Replays the years' filings a year at a time, from the first year alone to the whole span, where it stops; the button pauses and resumes. On a single year it steps to the next year, and on through the years. Moving a handle, typing years or pressing an arrow key ends it |
| Edges | `edges()` of the Gephi export at each cutoff: the same statuses, evidence counts and exposures. Customer and supplier links are on by default; rivals and partners are behind switches, and `owns` is in the file only with `--include-owns` |
| Evidence | For a link, every claim of its `State` at that cutoff: the quote, kind, method, source check, the filing's accession, and a link to its own document on sec.gov that opens at the quote (below) |
| Communities | Found, as in the export, on the active and stale customer and supplier links alone at each cutoff. A colour carries over from the cutoff before to the community that overlaps it most, so no colour depends on later data. A node with no active or stale supply link has none. A filer's panel describes its community: the commonest SEC industries of its members that have one (today's SIC, as in the export), its most connected members and central links, how many members came from each community at the cutoff before, and, when that earlier community split, where its other members are now |

Every value is computed in Python at its cutoff, and the page derives none of them, so moving the slider back never shows a
later filing (`tests/test_store_view.py`). Quotes are set as text, never as HTML, and every `<` in the data is escaped. The
page fetches only its heading font from Google Fonts. On the all-years graph it is 15.8 MB, with 18 cutoffs, 11,656 claims
and 684 filings: each cutoff repeats its edges, and each claim and filing is stored once.

### Passage links

Each claim links to its document on sec.gov with a text fragment (`#:~:text=`), so a browser that supports them opens the
filing with the quote highlighted (`fragments.py`). An Exhibit 21 row is looked for in the EX-21 first, anything else in the
10-K first, in the saved copies the fetch manifests name. The generator follows Chromium's: an exact selector for a quote
within one block of up to 300 characters, else a start and an end grown from 3 words to 10, then up to 10 words of context
before or after. A finder with a browser's matching rules checks each candidate, and a link counts as checked only when it
lands exactly on the quote. A card says when its link is unchecked; an XBRL claim, which quotes a member name, opens the
filing at its top. `--jobs` reads the filings in that many processes, eight by default; the output is the same for any
number.

| All-years graph, 11,656 claims | Links |
| --- | --- |
| Checked: exact selector | 6,599 |
| Checked: start and end, without context / with a prefix, a suffix or both | 3,561 / 970 |
| Unchecked: the quote is not in the saved copy, as where a footnote mark was moved | 98 |
| Unchecked: found, but no selector within the limits reaches it first (105 table rows, 48 sentences) | 153 |
| To the filing only: XBRL | 275 |

Three limits. The quote's place is the first occurrence of its words, because the stored passage ids belong to an earlier
id scheme and cannot be mapped to positions, so a quote repeated word for word in one filing points at its first copy. The
document text is a regular-expression reading of the saved HTML, so a browser can still disagree where that reading
misses the page's layout. Context may come from the neighbouring block: the specification moves past white space through
the page's nodes without stopping at a block, which is how this reads it, untested in a browser here. Building takes 76
seconds in one process; the time with more was not measured, since this sandbox refuses process pools.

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
- Semantic outcomes (check 2) need a links file that saved its passages; one written before `cited_passages_v1` has none
  and must be extracted again. The verifier's precision was measured once, as `verify_v1` on the fresh holdout's named
  customers and suppliers under one model; with labelling stopped, it is not measured on the corpus or another model.
  `verify_v2` can be scored on the sheets already labelled, but those labels have been read before, so it gets no
  unbiased score.
- Entity outcomes are stored per assertion's availability, but not computed point in time: the dated names they read are
  rebuilt from every document in the graph and from submission histories saved today, so a name's end date and a
  registrant's place of incorporation can come from later filings.
- A ruleset name is a promise, not a hash. The temporal check reads the end, negation and proposal words of
  `extract/rules.py`, so a change there changes its outcomes under the same name unless the name is changed too. The
  freeze manifest pins the `RULESET` names, not the check modules' files, which its pipeline closure does not reach.
- Extraction identity recorded at load is weaker than at extraction: it names the rules present when the graph was loaded,
  which need not be those that extracted the links. Every link file written before 28 November 2026 gives only that.
- The graph does not store which index and passage ruleset an assertion's `narrative_id` belongs to. Only the link file
  says, in each slot's `extraction`, and the graph names that file by `links_sha256`. Three kinds of id exist: `narrative_v3`
  in every graph built before 28 November 2026, and `passages_v1` on `source_index_v1` or on `source_index_v2` since
  (`PARSER_PLAN.md`). A graph without its link file cannot say which it holds.
- `rules_sha256` covers `extract/rules.py` alone, not the table, Exhibit 21, XBRL and passage code that `corpus_links.py`
  also runs, nor `corpus_links.py` itself. The rules extractor has no code tag in `arm_tags.py`.
- The LLM path (`assertion_models`, an arm as extractor) is exercised only by synthetic links in tests: no link file holds
  an LLM link.
- `semis.sqlite` and `semis_all.sqlite` were built before extraction identity was stored, so they store none, and the
  manifest says so. Loaded again with `--replace`, they would get identity recorded at load.
- No entity, security or market data tables, so nothing yet maps a node to a tradable security.

## Unnamed counterparties

A filing often reports a customer or supplier without naming it: an XBRL member such as `DistributorAMember`, or a
sentence such as "one distributor accounted for 12% of revenue". Nothing says which firm it is, so it makes no node and
no edge, but `unnamed_counterparties` keeps it as a record of its filer, which the viewer lists last in the filer's
panel, filed by the cutoff shown and, in a year range, not before its start. Rows come from two places:

- an XBRL customer member judged `unnamed_company` (`annotation/xbrl_members.py`); a member judged a group, a total or
  no company is neither linked nor kept;
- a text or table link, its counterparty written `unnamed` by the extraction or named only by a label, that the semantic
  check (`verify_v4` on) finds stated, judges of kind `unnamed_company`, and for which the filing gives a figure in the
  link's exposure (`reported_unnamed`). A passing mention such as "our suppliers" gives none and is not kept. These rows
  carry the run's model and prompt version and are read only with that run (`read_unnamed(db, semantic)`).

A link the extraction writes `unnamed` never makes a node.

The table is written once, like the check outcomes, and created when first written.

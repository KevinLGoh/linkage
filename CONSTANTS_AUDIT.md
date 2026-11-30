# Constants audit: values that need manual upkeep

30 November 2026. This audit is read-only. It changed no code and committed nothing.

**Tree audited.** The owner's working tree in the main checkout at:

- Branch `feat/interactive-graph-view`, commit `329e651`, which is 122 commits ahead of `main` (`b478018`).
- Plus the uncommitted work in that checkout:
  - `annotation/verify_corpus.py`, untracked.
  - `llm.model.priced_models()`.
  - The `verify_v2` prompt, which corrects roles.
  - The `--verdicts` load in `store/load.py`.
  - The runbook's semantic graph.

On that branch:

- `documents/`, `tables/` and `xbrl/` are deleted.
- `parsing/`, `structured/` (edgartools), `questions/`, `research/`, `validation/`, `checks/entity.py` and `store/view.py` are new.

Findings against the deleted packages are left out. Where a finding came from `main` and still holds on the branch, it is cited at its branch location. Line numbers are those of that tree on this date.

**What was not read.** The shared notes folder could not be listed from this session's sandbox. Sibling notes were not read.

## How to read this

Each value is in one of five classes.

| Class | Meaning |
| --- | --- |
| **Upkeep** | An open vocabulary or a tuned value. It grows or goes stale when new filers, new wording, new years, new models or new prices appear. |
| **Coupled** | It is derived by hand from another value, and drifts when that value changes. |
| **Anchor** | A seed, sample size, pin or frozen rule set behind a recorded measurement. It needs no upkeep while nothing it depends on changes. |
| **Stable** | Domain semantics, or a closed set fixed by a standard. It stays as it is. |
| **None found** | Upkeep, with no replacement that needs none. |

Each replacement is one of five kinds.

| Kind | What it is |
| --- | --- |
| **S, structure** | The document already says it: XBRL concepts, contexts, units, labels; DEI facts; edgartools sections and row roles; HTML structure. |
| **D, digest-pinned data** | A file its publisher maintains, fetched automatically and pinned by SHA-256. SEC name files and submissions, the GLEIF ISO 20275 list, ISO 4217, CLDR, FASB taxonomy files, a provider's model list. |
| **J, judgement** | A fixed prompt, cached by the digest of the prompt, the model and the input, as `extract/verify.py` does now. Labelling has stopped, so no judgement can be scored: it is checked only for agreement with what it replaces. |
| **F, freeze** | Keep the value, declare it frozen, and accept the decay that is measured or expected. This is upkeep-free by decision, not by design. |
| **R, remove** | The consumer is gone or is not needed. |

**Two mechanisms carry every D and J replacement.** Build them once.

1. **A reference-data fetcher.** It downloads each publisher file into one directory. It records URL, fetch time and SHA-256 in a manifest, and it refuses a changed file unless asked to re-pin. Two parts exist already: `resolve_semis --fetch` saves SEC's two name files without a digest, and `research/fetch_market` records digests that nothing checks (G4). Every D replacement below is one more line in that manifest. Each source outside sec.gov also needs a new entry in the fetch allowlists (`sources/sec/transport.py` allows only SEC hosts; `sources/public.py` has its own `HOSTS`): gleif.org, xbrl.fasb.org, unicode.org (CLDR), openrouter.ai and the French library's host, which is already there.
2. **A judgement cache.** It is `verify.py`'s cache made general. The key is `sha256(prompt digest, model, input)`. The **prompt digest replaces the hand-bumped `PROMPT_VERSION` strings** (D1 below), so a prompt edit can never reuse old answers by mistake.

**What any change costs in measured results.** Labelling stopped on 28 November 2026 (second amendment), so:

- **No unbiased sheet remains** to score a replacement. Every sheet in `labels/` has been scored. The fresh holdout was the last unseen one, and its rules row is already marked "changed since the freeze".
- **A replacement can be compared with what it replaces.** It can show agreement, and the disagreements can be read. That gives agreement, not accuracy.
- **Any edit to a file in `extract/arm_tags.SOURCES` gives every saved run of that arm a new code tag.** `compare_arms.md` then marks every existing model row "(older code)". This includes edits to `rules.py`, `score_relations.py`, `relations_sheet.py`, `measure_semis.py`, `llm_arm.py`, `check_truth.py`, `check_relations.py` and `verify.py`. The numbers stay readable. They stop describing the live code.
- **The live-rules rows of `compare_arms.md` rescore `rules.py` on every run.** So a rule change moves them with no new labelling. Read them as a record of the code at that hash, not as a fresh measurement.

## Summary

| # | Value | Where | Feeds the graph? | Class | Replacement | Cost | Changes a measured result? |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A1 | Rules regex bank | `extract/rules.py` | yes | Upkeep | F or J; no S or D replacement | F: none. J: about $37 per 4,000 filings on Haiku 5.5, plus the check | Yes: every rules row; FEASIBILITY §6, §9, Phase 1 graph tables  |
| A2 | Hybrid routing regexes | `extract/hybrid.py:36-70` | no (hybrid arm only) | Upkeep | S: route by section, or J | Hours; about $37 per 4,000 filings for section routing | Yes: hybrid rows; §10 hybrid cost  |
| A3 | `PERCENT`, `CUSTOMER`, `REVENUE`, `NAMED_PATTERNS`, `NOT_A_NAME` | `annotation/measure_semis.py:23-41` | via hybrid routing | Upkeep, or Anchor where it only produced §3/§4 | F for the coverage record; S or J for routing | None (freeze) | Yes if changed: §4 coverage counts, hybrid routing  |
| A4 | EX-21 `PLACES`, `STATES`, `TITLE`, `ASIDE` | `extract/subsidiaries.py` | yes (`owns`, jurisdiction) | Upkeep | D: CLDR territory and US subdivision names; J for titles | Under a day; about 750 calls | Yes: EX-21 counts in `compare_arms.md`; 22,679 subsidiaries  |
| A5 | `EXHIBIT_TITLE` | `measure_semis.py:44` | scoring only | Upkeep | J, or F | None (freeze) | Yes: EX-21 line-count rows  |
| A6 | `fiscal_year_of` heuristic | `extract/rules.py:329` | yes (statuses) | Upkeep (mild) | S: `dei:DocumentFiscalYearFocus` | An hour | Statuses in 2 of 228 Inline filings  |
| A7 | `pattern_speed.MODULES` | `extract/pattern_speed.py:38` | no (a check) | Upkeep (hand list) | Scan every module | An hour | No  |
| B1 | Legal-form lists, all copies | `score_relations.LEGAL`, `rules.py` (`LEGAL_ONLY`, `NAME_FORMS`, `NAME`, `LIST`, `SENTENCE_END`, `UNSPLIT_SENTENCE`, `LEGAL_ENDING`), `hybrid.LEGAL_SUFFIX`, `load.US_FORMS`/`FOREIGN_FORMS` | yes (node ids) | Upkeep | D: GLEIF ISO 20275 ELF list | About a day, then a rebuild | Yes: graph tables, `stale_links`, resolution if the resolver switches  |
| B2 | `form_family` | `store/load.py:113-127` | yes | Upkeep | D: ELF list by jurisdiction, *if* it keeps the US/foreign split (unverified) | Hours, after reading the ELF list | Yes, slightly: it moved one mention (MaxLinear's "Broadcom Ltd")  |
| B3 | `ALIASES` (16) | `annotation/resolve_semis.py:65` | resolution only | Upkeep | S + D: the filing's own `("TSMC")` definitions, dated SEC names, prefix match; J for the rest | Hours to a day; a few hundred calls | Yes: coverage 100/119 (84%) falls to 84/119 (71%) without it  |
| B4 | `BUSINESS` predecessor map | `annotation/relations_sheet.py:57` | yes (node ids) | Upkeep | D: successor filings (8-K12B / 8-K12G3) in SEC submissions, + J | One to two days; a handful of calls | None if it reproduces the three mappings  |
| B5 | `ANCHORS`, `PROTOTYPE_ANCHORS` | `annotation/fetch_semis.py:55-124` | yes (the corpus) | Upkeep | F: key by the CIKs already pinned. For growth, D + S: an SIC 3674 seed plus the registrants its filings name. No single SIC code reproduces the 53 (43 are 3674) | An hour (freeze); one to two days (growth) | None for the freeze; every corpus count for growth  |
| B6 | XBRL customer members (`ANONYMOUS_MEMBER`, `member_name`) and the concept and axis names | `measure_semis.py:42`, `corpus_links.member_name`, `structured/facts.py:24-26` | yes (275 links) | Upkeep; 15 links from five anonymous members already kept as customers | S: member label from the label linkbase, namespace URIs; D: FASB deprecation files; J on the label | A day; about 230 label fetches and tens of calls | Yes: the XBRL links (24 sampled, 275 all years)  |
| B7 | `STATE_SUFFIX` (two copies) | `load.py:41`, `resolve_semis.py:43` | yes | Stable (EDGAR naming); two identical copies | Keep one copy | Minutes | No  |
| C1 | `ALL_YEARS = (2009, 2025)`, `TARGET_YEARS` | `fetch_semis.py:41-44` | yes | Upkeep | Derive the end from today; keep the start as a decision | Minutes | No for recorded runs; new filings appear in the next fetch  |
| C2 | `CUTOFFS` | `annotation/runbook.py:47` | export views | Upkeep | Derive from the manifest | Under an hour | No if 2015, 2020 and 2025 stay in the set  |
| C3 | `LATE_START = 2016` | `runbook.py:72` | survey flag | Coupled | `ALL_YEARS[0] + 7` | Minutes | No  |
| C4 | 456 days (`STILL_FILING_WITHIN`, `STALE_AFTER`) | `store/master.py:35`, `store/temporal.py:23` | yes | Stable (from the 10-K deadline rule); one constant written twice | One constant, documented as derived | Minutes | No  |
| C5 | `MARKET_OPEN`, weekends-only calendar | `store/temporal.py:21` | no (paper-trading ledger only) | Upkeep (holidays missing) | R with the ledger; else D: trading days from the French daily file | Deletion | No  |
| C6 | `PIPELINE_LATENCY = 30 min` | `store/temporal.py` | yes (`available_at`) | Anchor (an assumption) | None needed | None | No  |
| D1 | `PROMPT_VERSION` strings | `llm_arm.py:28`, `hybrid.py:32`, `verify.py:35` | cache keys, run names | Upkeep (hand-bumped) | Digest of `SYSTEM` + `TOOL` | An hour, then cached answers paid for again once | Re-keys caches and run names; no number moves  |
| D2 | `arm_tags.SOURCES` | `extract/arm_tags.py:15-24` | run names | Upkeep (hand-kept import list) | The import closure, computed | Hours | All existing runs become "(older code)"  |
| D3 | `PROFILES` prices | `llm/model.py:180-196` | budgets, dry runs, §10 | **None found** for a first-party price feed | Budget in tokens; cost from provider report or bill | About a day | §10 dollar figures become dated records  |
| D4 | `PROFILES` windows and output limits | `llm/model.py` | request sizing | Upkeep | D: Anthropic Models API (`max_input_tokens`, `max_tokens`); OpenRouter's model list; env for local | Half a day | No  |
| D5 | Model quirks (`tools_without_reasoning`, `refusal_fallback`, `analyses`) | `llm/model.py:150-167` | requests | Upkeep (first two); Anchor (`analyses`) | Detect from the provider's error and retry; `analyses` stays a recorded evaluation | Hours | No  |
| D6 | Provider error regexes (`TOO_LONG`, `BLOCKED`, `UNSUPPORTED`, `RESET`) | `llm/providers/openai_compatible.py:157-185` | error handling | Upkeep | Structured error codes where given; count tokens before sending | Hours | No  |
| D7 | `DIALECTS` base URLs, `LOCAL`, `HOSTED` | `openai_compatible.py:132-145`, `model.py:227-228` | requests | Stable enough (env overrides exist) | None needed | None | No  |
| D8 | Request sizing guesses (`CHARS_PER_TOKEN`, `OUTPUT_GUESS`, `BATCH_SIZE`, `MAX_CLAIMS`, `MIN_WINDOW` ...) | `llm_arm.py`, `hybrid.py`, `verify.py`, `model.py` | dry runs, batching | Anchor | Token counting endpoint for estimates | Hours, optional | Dry-run estimates only  |
| E1 | Block-kind thresholds and English heading vetoes | `parsing/kinds.py:98-132`, `parsing/lines.py:47-52` | yes: `heading` passages are never extracted | Upkeep | **None found** structurally; R: drop the heading filter in `corpus_links.py:75` | One line (R); about a million calls (J) | Yes: Phase 1 link counts (the R option); ids re-keyed (a rule change)  |
| E2 | `BULLETS` and marker lines | `parsing/lines.py:42-45` | yes: EX-21 lines | Upkeep | S: Unicode category P*/S* | Hours | Yes: EX-21 rows, subsidiary count  |
| E3 | Data or layout table | `parsing/lines.py:58, 382-408` | yes | Upkeep | S: Unicode `Sc`; `ix:nonFraction` present; **none found** before Inline XBRL | Hours | Re-keys tables  |
| E4 | Page furniture numbers | `parsing/kinds.py:15-29` | yes | Upkeep | **None found**; F | None (freeze) | No recorded number  |
| E5 | `_OPEN_HEADING` stop words | `parsing/passages.py:19` | passage ids | Upkeep | S: same style, no break | Hours | Re-keys some passages  |
| E6 | `INDEX`, `RULESET` and other id versions | `parsing/model.py:15-16`, `parsing/passages.py:15` | ids | Upkeep (hand-bumped) | Digest of output on the pinned corpus | A day; one corpus pass per change | One re-key  |
| E7–E8 | Library pins typed twice; validation's hand file lists | `parsing/tree.py:17-19`, `validation/manifest.py:49-58` | no | Coupled | Read from the requirements file; pin every `.py` | Minutes | No |
| F1 | edgartools 6.4.0 pin and private attributes | `structured/edgartools.py:22, 73` | yes | Anchor (fails loudly) | None needed | None | An upgrade reruns the joins (98.7%, 99.2% / 99.8%)  |
| F2–F3 | `checks/entity.py` and `checks/temporal.py` word banks | `checks/` | no (QA outcomes only) | Upkeep | J, with `verify_v2` covering status; D for legal forms | A day; thousands of cached calls | No |
| F4 | Form item lists, `item_of` regex | `structured/schema.py`, `section_join.py:53` | citations' section | Stable; **none found** as data | Widen `[a-c]` to `[a-z]` | Minutes | No  |
| F5 | Currency symbols | `structured/table_view.py:24, 84` | yes (table rows) | Upkeep | S: Unicode `Sc` | Minutes | No  |
| F6 | Question routing and stop list | `questions/` | no | Upkeep | IDF from the BM25 index; J | Hours | No  |
| F7 | SEC delivery-script regex | `sources/sec/delivery.py:13-14` | yes (document identity) | Upkeep | Full submission `.txt` (unverified) | A day; one larger fetch per filing | No, while it matches  |
| F8 | SEC rate and fields | `sources/sec/transport.py`, `filings.py` | fetches | Stable; **none found** for the rate | Warn on missing fields | Hours | No  |
| G1 | Firm-to-industry CSV | `research/sources.py:21-24, 173-253` | research target | Upkeep (hand-typed) | D + S: SEC `sic` + French SIC definitions | About 100 lines; one fetch | None yet  |
| G2 | Price, portfolio, FRED, OpenFIGI and ledger code | `research/`, `validation/ledger.py` | no | Dead under the third amendment | R | Deletion | No  |
| G3 | Study periods typed twice | `research/spec.py:26-28`, `research/securities.py:62` | research | Anchor, duplicated | One frozen record; data window from the data | Hours | PLAN.md's "55" can move  |
| G4 | French files' digests recorded, never checked | `research/fetch_market._record` | research data | Upkeep (manual check) | Enforce on read | About 15 lines | No  |
| G5 | `"sector": "semiconductors"`, "456 days" in the viewer | `store/export.py:130`, `store/viewer/app.js:54-55` | views | Upkeep | D: SEC `sic`; pass `STALE_AFTER` | Hours | No  |
| G6 | Text-fragment limits and tag regexes | `store/fragments.py:22-36` | views | Borderline | `html.parser` | Hours | `SCHEMA.md` passage-link table  |

Section H lists frozen records and anchors. Section I lists the stable semantics that stay. Section J says plainly where nothing upkeep-free exists. Section K gives an order of work.

---

## A. Extraction

### A1. The rules regex bank: `extract/rules.py`

- **What it is.** It has two parts.
  - **Name patterns.** `NAME`, `LIST`, `BEFORE_VERB`, `SHARE_VERB`, the four role pattern tuples (`CUSTOMER_PATTERNS` to `PARTNER_PATTERNS`) and the supply-taker logic (`TAKING_VERBS`, `NAMED_SUBJECT`, ...).
  - **Word lists and status rules.** `NOT_A_NAME`, `PLACES`, `SEGMENTS`, `LEGAL_ONLY` and the exposure, status and table regexes (`TERMINATED`, `NEGATED`, `PROPOSED`, `MAJOR`, `TABLE_SHARE`, `ANONYMOUS_ROW`, ...).
  - The branch did not change the file since `main`.
- **What it feeds.** Every `text` and `table` link in `semis_all_links.json`, through `annotation/corpus_links.filing_links` and then `store/load.py`. Also the rules arm, the hybrid arm, which embeds it, and `verify --rules`.
- **Why it needs upkeep.**
  - It was written from development filings. Each round added wording the labels showed missing (FEASIBILITY §6 and Phase 1, steps 5 to 9).
  - `NOT_A_NAME` holds domain words that grow: `soi sige gaas gan sic cmos bicmos finfet mems ldmos`, `libor`, `drc`.
  - `SEGMENTS` is "of the words development filings show".
  - The fresh holdout measured its decay on unseen filings. Frozen rules on 108 rows gave 64% precision and 69% recall, against 99% and 95% on the development rows they were tuned on (`compare_arms.md`).
- **No structural or external-data replacement exists for the prose patterns.** No document structure says "X is a customer" in prose. The one structural source is the XBRL major-customer facts (B6), which only some filers tag.
- **Upkeep-free options.**
  1. **F, freeze `rules.py` at its current hash.** No upkeep. The decay is the measured fresh-holdout figure, and it gets worse as wording drifts. This is the only option whose accuracy on unseen filings is measured.
  2. **J, the model arm with the semantic check.** `llm_arm` (`relations_v1`) reads every candidate passage and `verify` (`verify_v2`) checks each claim. Both are fixed prompts cached by digest, so no list is kept.
     - **The nearest measured rows, fresh holdout (`compare_arms.md`):**

       | Arm | Precision | Recall |
       | --- | --- | --- |
       | Plain LLM | 45% | 92% |
       | Hybrid with the check | 75% | 87% (chosen after scoring) |
       | Rules with the check | 93% | 65% |

     - **The combination LLM-then-check has no row on any sheet, and with labelling stopped it cannot get one.** `verify_v2`, with role correction, is newer than every verified row, which used `verify_v1`.
     - **Cost.** About $37 per 4,000 filings on Haiku 5.5 for the whole filing (§10), plus the check, which takes up to 40 claims a request. §10's cheaper keyword-filtered design ($29) selects passages with a keyword list, so it is not upkeep-free. Section routing (A2) costs about the whole-filing figure.
  3. **F + J, keep the frozen rules and add the check (`verify_corpus`).** This is what the uncommitted runbook now does for the all-years graph. It needs no upkeep. Its measured analogue is "rules with the check", 93% precision and 65% recall on the fresh holdout (with `verify_v1`).
- **What changes.**
  - Option 1 changes nothing recorded.
  - Options 2 and 3 replace the graph's links. That moves the promoted all-years build (34,498 links; supply edges 620, 846 and 970 at the three cutoffs, FEASIBILITY Phase 1 step 10) and the `stale_links` counts on it (977 pairs, 731 silent, 355 and 376).
  - Any edit to `rules.py` re-tags the rules-based runs in `compare_arms.md`.

### A2. Hybrid routing: `extract/hybrid.py:36-70`

- **What it is.** `CUE`, `STATUS`, `SUPPLY`, `LEGAL_SUFFIX`, `PROSE_CUE`, `NOT_A_FIRM` (which includes month names and words such as "Agreement" and "Merger") and `firm_like`. Together they decide which passages go to the model.
- **What it feeds.** The hybrid arm, and the hybrid cost figure: 25 passages a filing over all years, and §10's "about 22 unsettled passages", $9 and $180 per 4,000 filings. In `corpus_links.filing_links` it only counts routed passages. It does not change the graph.
- **Why it needs upkeep.** It is a keyword list of cue words, and a new way of writing "foundry" or "rival" is missed.
- **Replacement.**
  - **S, route by section.** Send every passage of Items 1, 1A, 7 and the notes of Item 8. The parser's section keys or edgartools' items give the section, with no words. Those items are most of a 10-K, so the cost is near §10's whole-filing design (about 77,000 tokens a filing, $37 or $740 per 4,000 filings), not the keyword-filtered one.
  - **J, a one-token cheap-model gate per passage** ("does this passage state a business relationship of the issuer?"), cached by passage digest. The judgement design costs about the whole-filing figure ($37 on Haiku 5.5) for the gate alone.
- **What changes.** The hybrid rows, and §10's hybrid cost.

### A3. `measure_semis.py` patterns

- **What it is.** `PERCENT`, `CUSTOMER`, `REVENUE`, `NAMED_PATTERNS`, `NOT_A_NAME` (lines 23-41), and `EXHIBIT_TITLE` (A5).
- **What it feeds.**
  - **The Phase 0 coverage record.** `NAMED_PATTERNS` and `NOT_A_NAME` feed `semis_coverage.json` (FEASIBILITY §3 and §4).
  - **The sampling frames.** `relations_sheet` imports `_named` (which uses both) and `PERCENT`, `CUSTOMER` and `REVENUE`. `frame_of` uses them to split `rule_named` from `rule_unnamed`, so they define the stratum pools behind every weighted cell of `compare_arms.md`. The pools are written once, so the frames are an **anchor**: freeze them.
  - **Hybrid routing.** `PERCENT` is also imported by `extract/hybrid.py:26` for routing, which is live code.
  - The task also named `NOT_A_NAME` here. It is a second, smaller copy of `rules.NOT_A_NAME`, and it changes only the coverage record.
- **Replacement.**
  - For routing, see A2.
  - For the coverage record and the frames, **F**. Moving the frame definition would change every pool weight.
- **What changes.** §4's rules-only coverage counts and the weighted cells, if these are not frozen.

### A4. EX-21 jurisdictions and titles: `extract/subsidiaries.py`

- **What it is.**
  - `PLACES`: 41 US states, the District of Columbia and about 60 countries and territories.
  - `JURISDICTION`, built from `PLACES`.
  - `TITLE`, the exhibit title and column labels.
  - `ASIDE`: "(a Delaware corporation)".
  - `LEADING_MARK`.
- **What it feeds.** Every `owns` link and its `jurisdiction`: 22,679 subsidiaries over all years. Also the EX-21 rows of `compare_arms.md`, the line-count and subsidiaries-read error.
- **Why it needs upkeep.** A subsidiary in a place not listed ("Curaçao", "Jersey", "Gibraltar") keeps the place in its name. That gives a different node id and no jurisdiction.
- **Replacement.**
  - **D.** Unicode CLDR's English territory names with their short and variant forms ("South Korea", "Republic of Korea"), and its subdivision names for US states. CLDR is a free machine-readable release, digest-pinned. ISO's own 3166 lists are not a free download, as far as I know, so they are not proposed. They cover states and countries. They do not cover the informal forms filings use ("England and Wales", "PRC", "Labuan"). Those stay a small residue, decided by **J**: a cached call on the exhibit's unmatched line endings.
  - **J for `TITLE`.** One call per exhibit: "which leading lines are titles?", cached by exhibit digest.
- **Cost.** Under a day for the CLDR fetch and matcher. About one model call per EX-21, roughly 750 over all years.
- **What changes.** The EX-21 rows in `compare_arms.md`, the subsidiary node ids, and the 22,679 count.

### A5. `EXHIBIT_TITLE`: `measure_semis.py:44`

- **What it feeds.** `subsidiary_rows`, which `score_relations` uses to score EX-21 line counts.
- **Class.** It is part of the scoring instrument, so **F**. If A4's title judgement replaces `TITLE` in extraction, keep this one frozen, so that the instrument does not move with the thing it measures.

### A6. `fiscal_year_of`: `extract/rules.py:329-337`

- **What it is.** It takes a 10-K's fiscal year from its period of report: that date's year, or the year before for a period ending in the first week of January.
- **What it feeds.** `_period_status`: a share given only for an earlier year makes a link `past`. It is used in `corpus_links.py:78` and in scoring, so it reaches link statuses in the graph.
- **Class.** Upkeep, though a mild case: it is a calendar heuristic. Its docstring says it agrees with the filing's own `dei:DocumentFiscalYearFocus` on 226 of 228 Inline filings.
- **Replacement, S.** `dei:DocumentFiscalYearFocus`. It is in every Inline filing, and in the separate XBRL instance of filings from about 2011 on. Keep the heuristic only for older filings.
- **Cost.** An hour, with one extra instance read for filings from before Inline XBRL.
- **What changes.** Statuses in the 2 disagreeing filings. Edits to `rules.py` also re-tag the rules runs (D2).

### A7. `pattern_speed.MODULES`: `extract/pattern_speed.py:38`

- **What it is.** A hand list of the modules whose regexes the slow-pattern check runs: `rules`, `hybrid` and `subsidiaries`.
- **Why it needs upkeep.** Regexes outside those three are not checked: `measure_semis`, `parsing/lines.py`, `checks/`, `structured/`, `questions/` and the provider adapter. One slow pattern already hung the all-years pass (FEASIBILITY Phase 1).
- **Replacement.** Scan every module under `linkgraph/` for compiled patterns.
- **Cost.** An hour. It may find slow patterns that are not yet known. No recorded number changes.

---

## B. Entity identity and resolution

### B1. Legal-form lists, and the node ids they set

- **The copies, all hand-typed and all different.**
  - `annotation/score_relations.py:31` `LEGAL`: inc, ltd, llc, corp, corporation, co, company, limited, plc, ag, gmbh, sa, nv, the.
  - `extract/rules.py`: `LEGAL_ONLY`, `NAME_FORMS`, and the forms written into `NAME`, `LIST`, `SENTENCE_END`, `UNSPLIT_SENTENCE`, `LEADING_SUFFIX` and `LEGAL_ENDING`. The extra forms there are Pte, Bhd, Sdn, Incorporated and N.V.
  - `extract/hybrid.py` `LEGAL_SUFFIX`.
  - `store/load.py` `US_FORMS` and `FOREIGN_FORMS`, which add pte and bv.
- **What it feeds.** `words()` and `same_firm()` set every `name:` node id and every match to a corpus business in `store/load.Resolver`. They also set `resolve_semis` keys, `corpus_links.coverage` and `stale_links`, and every label match in the scorers.
- **Why it needs upkeep.**
  - A form not listed stays in the key, so "Foxconn Technology Co Ltd" and "Foxconn Technology Pty Ltd" give different nodes.
  - Each new jurisdiction in the corpus adds forms: S.p.A., K.K., Oy, AB, S.A. de C.V., Sdn. Bhd.
- **Replacement, D.** GLEIF's ISO 20275 Entity Legal Forms code list. It is published as CSV, with each form's local name and abbreviations by jurisdiction. Take the abbreviations as one set, and strip them **only at the end of a name**. Some, such as "AG", "SA" and "Co", are also ordinary words or name parts.
  - **Unverified.** This session's sandbox refused the fetch, so the list was not read. Check whether "Co" and "Company" are in it (they are not ISO legal forms everywhere), and whether US entries carry "Inc." and "Corp."
  - The regex-embedded copies in `rules.py` stay unless A1 changes. A frozen rules file keeps its own copy as part of the freeze.
  - **Keep the scorers on a frozen copy of today's `LEGAL`.** If the scorers move, every match-based cell of `compare_arms.md` and FEASIBILITY §6 moves with it.
- **Cost.** About a day for the fetcher entry and normaliser, then a rebuild.
- **What changes.**
  - The promoted all-years graph's supply edges (620/846/970 at the three cutoffs).
  - The `stale_links` pairs on it (977; 731 silent; 355 and 376).
  - "Links between two businesses: 12" (§9).
  - Resolution, if `resolve_semis` switches too: 100/101 and 100/119.

### B2. `form_family`: `store/load.py:113-127`

- **What it is.** `US_FORMS = {inc, incorporated, corp, corporation}` and `FOREIGN_FORMS = {ltd, limited, pte, plc, nv, ag, gmbh, sa, bv}`.
- **What it feeds.** `Resolver._business`. A mention whose first legal form is of the other family from every name the business has had is left as a name node.
- **Why it needs upkeep.** The families are a judgement about which forms are American, and the list is short. A Japanese "K.K." or a Korean "Co., Ltd." already falls through to `None`.
- **Replacement, D.** The ELF list gives each form's jurisdiction, so the family is "US jurisdiction" or "not US".
  - **The split may not survive.** Some US states accept "Limited" or "Ltd." as a corporate ending. If the ELF list says so, "ltd" belongs to both families, and the rule loses the one case it was written for (MaxLinear's February 2016 "Broadcom Ltd"). Then:
    - **J.** One cached call per such mention: "is this the same legal entity as X, on this date?"
    - **R.** Drop the rule and accept the one known mismatch.
- **What changes.** FEASIBILITY records that it "moves that one mention and nothing else".

### B3. `ALIASES`: `annotation/resolve_semis.py:65-101`

- **What it is.** 16 entries: TSMC, UMC, GF, ASML, Cisco, HP, Marvell (twice, dated at 2021-04-20), ST Microelectronics, Avnet Electronics, Silicon Motion, Hynix, TowerJazz, Seagate, Ericsson, Amazon and Honeywell.
- **What it feeds.**
  - `resolve_semis.resolve`, and through it `labels/resolution_dev.csv`.
  - `research/securities.py` (lines 182, 224 and 287-290), which counts PLAN.md's "55" linked firms with a known industry.
  - **Not the graph**: `store/load.py` does not read it. `store/master.py` separately turns the sheet's right verdicts into aliases (`RESOLUTIONS`); that is a frozen record, since no new verdicts come.
- **Why it needs upkeep.** Each new abbreviation or trade name needs an entry, and each was copied from a verdict on the development sheet.
- **Measured weight.** 16 of the 100 right resolutions on the sheet have basis `alias`, and all 16 are judged right. Without the table:
  - Precision becomes 84/85 (98.8%), against 100/101 (99.0%).
  - Confirmed coverage becomes 84/119 (71%), against 100/119 (84%).
- **Replacement, in layers. None alone covers all 16.**

  | Layer | Kind | What it does | Covers |
  | --- | --- | --- | --- |
  | 1 | S | The mentioning filing's own definitions: `Taiwan Semiconductor Manufacturing Company Limited ("TSMC")`, which `rules.SHORT_FORM` already finds and throws away. Record each defined short form beside the full name, per filing, and resolve the short form through the full name. | TSMC, UMC, GF and Hynix, where the filing defines them. Unverified per case. |
  | 2 | S/D | A unique-prefix match on dated SEC names. `store/load.same_firm` already matches by first words; `resolve_semis` matches exactly. | Probably Cisco, Amazon, Ericsson, Seagate, Honeywell, Silicon Motion, ASML and Marvell. This was judged from the shape of their registrant names, not run; uniqueness among all candidates was not checked. |
  | 3 | D | Dated former names from saved submissions. Already used. | Marvell's 2021 handover; Honeywell's 1999 change, if the history is fetched. |
  | 4 | J | One cached call for what is left. The input is the mention, the passage and the candidate registrants with their dated names. The question: "which, if any, is meant?" | ST Microelectronics vs STMicroelectronics (spacing), TowerJazz (trade name), Avnet Electronics (a division), HP. |

  - **Layer 2 is a precision risk.** The table's own comment leaves out filer-local short forms ("Applied", "Lam", "ON", "Arrow") for this reason.
  - **The layered resolver is unmeasured, and cannot be measured now.** The 16 aliased rows are on the scored sheet, so a match on them is agreement, not accuracy.
- **Cost.** Layer 1 is a small change in `rules.py`, which re-tags the rules runs (D2). Layer 2 is an hour. Layer 4 is a day, and a few hundred calls over all years.
- **What changes.** The 100/101 and 100/119 figures, unless every layer reproduces the 16.

### B4. `BUSINESS`: `annotation/relations_sheet.py:57`

- **What it is.** `{"avago": "broadcom", "broadcom_ltd": "broadcom", "marvell_group": "marvell"}`.
- **What it feeds.** `business()`, which sets every corpus node id in `store/load.py`, `store/master.py` entities, `corpus_links` and the holdout draw.
- **Why it needs upkeep.** Each reorganised firm with a new CIK needs an entry, and so does each prototype firm. Cree to Wolfspeed kept its CIK; a future change may not.
- **Replacement, D + J.**
  - The successor's submissions list its 8-K12B or 8-K12G3, the succession filing.
  - One cached call on that filing's cover text names the predecessor registrant.
  - Group CIKs by the chain.
- **Cost.** One to two days, and a handful of calls.
- **What changes.** Nothing, if it reproduces the three mappings. The holdout draw must be pinned first (H1), or a change in the business list silently redraws it.

### B5. The corpus: `ANCHORS` and `PROTOTYPE_ANCHORS`, `annotation/fetch_semis.py:55-124`

- **What it is.** 26 core and 27 prototype anchors, each a hand-typed ticker or CIK with an expected EDGAR name. `PROTOTYPE_ANCHORS`' own comment says "the CIKs of acquired firms are from memory".
- **What it feeds.** Which filings exist at all: 741 in `semis_all_manifest.json`. Also `fresh_businesses()`, which sets the fresh holdout.
- **Why it needs upkeep.**
  - Tickers move. QRVO left SEC's ticker file, SNDK went to a new registrant, and IDT carries Renesas's name.
  - New firms enter the industry, and acquired firms leave it.
- **Two parts, two answers.**
  - **The identifiers can stop needing upkeep at once, F.** Every anchor is already resolved to a CIK in `semis_all_manifest.json`. Key the anchors by CIK, not by today's ticker, and the list becomes a frozen record of the chosen 53. Ticker drift then cannot touch it. Cost: an hour.
  - **Choosing which firms are in the universe has no single-code replacement.** The saved submissions give the 53 anchors' SIC codes:
    - 43 are 3674, semiconductors.
    - 10 are elsewhere: Qualcomm 3663; Lam and Axcelis 3559; KLA 3827; Teradyne 3825; MKS 3823; Onto 3829; Entegris 3089; Western Digital and SanDisk 3572.
    - PLAN.md records the same split ("53 registrants fall in 9 SIC codes, and 43 of them in one").
    - So "every registrant in SIC 3674", or in one Fama–French industry, would drop the equipment, materials and storage firms that were chosen as the supply chain. A typed list of SIC codes would be a hand list again.
- **Replacement for growing the universe, D + S.** Define it as a seed plus the graph's own reach:
  - The seed is every registrant with SIC 3674, from the saved submissions and SEC's name files. Past registrants come from saved histories, so acquired firms are not lost.
  - Add the registrants that the seed's filings name as customers or suppliers and that resolve to a CIK (B3). Equipment, materials and storage firms come in because semiconductor filers name them, not because a list does.
  - This is unmeasured, and it changes what "the corpus" means. It is for PLAN.md's later stages (200 to 500 firms), not for the recorded 53.
  - The roles (designer, equipment, ...) are descriptive only. Drop them, or take them from SIC.
- **Cost.** One to two days, then far more filings to fetch.
- **What changes.** Nothing, for the CIK-keyed freeze. With the generated universe, every corpus count from the 69-filing and 741-filing tables onward changes. **Pin the holdout and fresh draws first (H1).**

### B6. XBRL customer members: `measure_semis.py:42` and `annotation/corpus_links.py:46`

- **What it is.**
  - `ANONYMOUS_MEMBER` is a regex of words: Major, Top, Largest, Second, Undisclosed, Total, One to Ten, Customer(s), Company or Companies.
  - `member_name` splits a CamelCase member id ("AppleIncMember" becomes "Apple Inc").
  - The concept and axes are typed in `structured/facts.py`: `ConcentrationRiskPercentage1`, `srt:MajorCustomersAxis` and `us-gaap:ConcentrationRiskByBenchmarkAxis`.
- **What it feeds.** The `xbrl` customer links in the graph: 24 in the 69-filing corpus ("XBRL 24", FEASIBILITY §6), and 275 of the 34,498 links in `semis_all_links.json`.
- **Checked here.**
  - **Anonymous members already leak into the all-years links as customers.** "Distributor A" (7 links), "Authorized Distributors" (4), "Distributor1" (2), "First Largest Customer" and "Large Distributor Two" (1 each). The regex knows none of these words.
  - **All 60 distinct members in `semis_coverage.json` (the 69-filing corpus) are in the filer's own namespace.** For example `amd:CustomerAMember` and `crus:AppleIncMember`. So the namespace cannot tell a named member from an anonymous one.
  - The regex already misses `uctt:LamResearchCorporationAppliedMaterialsIncAndAsmInternationalIncMember`. It reads that member as one firm named "Lam Research Corporation Applied Materials Inc And Asm International Inc".
- **Why it needs upkeep.** Anonymous members are named freely: CustomerA, Customer5, CompanyB, UndisclosedCustomer_2.
- **Replacement, S + J.**
  - The member's **standard label** in the filing's label linkbase: "Apple Inc. [Member]", "Customer A [Member]". It gives the exact name, so the CamelCase guess goes.
  - Whether that label names a firm, a group or an anonymous customer is one cached **J** call per distinct label: tens over all years.
  - edgartools 6.4.0 can read member labels (F1), but nothing here calls it. The pinned slots hold only the `.htm` documents, so this needs one more sec.gov fetch per Inline filing: the EX-101.LAB document, about 230 files.
- **Concept names.**
  - `ConcentrationRiskPercentage1` is a renamed FASB element; the "1" marks the rename. The next rename stops every XBRL link silently.
  - **D.** The FASB taxonomy's deprecation files, digest-pinned, map old to new names per taxonomy year. That such files exist and cover this element is from recall and was not checked here. They need a new host (xbrl.fasb.org) in the fetch allowlist.
  - The dimension names are written with the filer's prefix, not the namespace. A filer that binds `srt` to another prefix would not match. Six `ifrs-full:MajorCustomersAxis` facts in the cached filings are already missed. **S:** compare namespace URI plus local name.
- **What changes.**
  - The XBRL link count and names: 275 links over all years, and FEASIBILITY §6's 24.
  - FEASIBILITY §2 and §4's "9 of 25" Inline XBRL filings that name a customer. `ANONYMOUS_MEMBER` decides which members count as named.

### B7. `STATE_SUFFIX`: two copies

- **Where.** `store/load.py:41` and `resolve_semis.py:43`. On the branch both keep `/ADR`; on `main` they differed.
- **Class.** EDGAR's conformed-name convention is stable. The duplication is coupled drift waiting to happen, as it already happened once.
- **Fix.** One shared definition. No number changes.

---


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

## C. Corpus scope, dates and windows

### C1. `ALL_YEARS = (2009, 2025)` and `TARGET_YEARS = (2014, 2019, 2024)`: `fetch_semis.py:41-44`

- **What it feeds.** Which 10-Ks are fetched.
- **Why it needs upkeep.** A 10-K filed in 2026 is never fetched until someone edits the tuple.
- **Replacement.**
  - The end year is the current year, read at run time. The manifest pins what was fetched, so a rerun stays reproducible.
  - The start year, 2009, is a research decision (PLAN.md) and is an **anchor**.
  - `TARGET_YEARS` is the sampled corpus's frozen design and is an **anchor**.
- **What changes.** Nothing recorded. New filings join the next fetch.

### C2. `CUTOFFS`: `annotation/runbook.py:47`

- **What it is.** 2015-01-01, 2020-01-01 and 2025-01-01.
- **What it feeds.** The GEXF views.
- **Replacement.** 1 January every five years from the first filing year, plus the newest acceptance date in the manifest.
- **What changes.** Nothing, while 2015, 2020 and 2025 stay in the derived set.

### C3. `LATE_START = 2016`: `runbook.py:72`

- **Class.** Coupled: it is `ALL_YEARS[0] + 7`, written by hand.
- **Fix.** Derive it. No number changes.

### C4. The 456-day windows

- **Where.** `store/master.STILL_FILING_WITHIN` and `store/temporal.STALE_AFTER`. `resolve_semis`, `stale_links` and `research/securities` use the first.
- **Class.** Stable. It is about 15 months, from the annual-report cadence: a 10-K is due within 90 days of a fiscal year-end, so a year plus the longest deadline plus slack. It is the same quantity written twice.
- **Fix.** One constant, with its derivation in one docstring.
- **What changes.** Nothing.

### C5. `MARKET_OPEN` and `next_session_open`: `store/temporal.py:21`

- **What it feeds.** Its one caller is `validation/ledger.py:333`, the Gate 3 paper-trading ledger. Nothing in `linkgraph/` imports that ledger; only its tests do.
- **Why it would need upkeep.** It skips weekends but not exchange holidays, and the ledger's own docstring says so.
- **Replacement: R.** The third amendment removed firm-level trading, so the ledger and this function go with it (section G2).
- **If either is kept, D.** The trading days are the dates in the French library's daily return files, which `research/` already downloads. A day with a return is a session, so no holiday list is needed.
- **What changes.** Nothing recorded.

### C6. `PIPELINE_LATENCY = 30 minutes`: `store/temporal.py`

- **Class.** An assumption recorded in FEASIBILITY §8 ("assumed latency"), so an **anchor**. Each document records whether its time was observed.
- **Action.** Nothing.

---

## D. Models, prompts and costs

### D1. `PROMPT_VERSION` strings

- **Where.** `relations_v1` (`llm_arm.py:28`), `relations_batch_v1` (`hybrid.py:32`) and `verify_v2` (`verify.py:35`).
- **What it feeds.** Every cache key and run-file name.
- **Why it needs upkeep.** It is bumped by hand. An edit to `SYSTEM` or `TOOL` without a bump reuses cached answers to a different prompt.
- **Replacement.** The prompt's digest: `sha256(SYSTEM, TOOL)`, its first 12 hex digits.
- **What changes.** It re-keys every cache and run name once, so the cached answers are paid for again on the next run. That is up to the runbook's ten times `--budget`. No recorded number moves.

### D2. `arm_tags.SOURCES`: `extract/arm_tags.py:15-24`

- **What it is.** A hand-kept list of the files each arm's output depends on.
- **Why it needs upkeep.** It already misses one: `llm_arm.py` imports `extract/rules.py` (`Candidate`), and `rules.py` is not in `_MODEL`. Since the branch, `measure_semis.py` also imports `pipeline` and `structured.facts`, and they are not listed.
- **Replacement.** The import closure of each arm's module inside `linkgraph/`, computed with `ast` at tag time.
- **What changes.** **Every existing run gets a new tag**, so `compare_arms.md` marks all model rows "(older code)". Do it once, at a moment chosen for it.

### D3. Prices in `PROFILES`: `llm/model.py:180-196`

- **What it is.** Input, cache-read, cache-write and output prices, long-prompt bands and multipliers for five models. They were read from the providers' pages on 14, 15 and 27 November 2026 and are "not yet checked against a bill".
- **What it feeds.**
  - Budget enforcement in every model run (`cost_usd` before each request).
  - The dry runs, which since the uncommitted change cost every model in `PROFILES` (`priced_models()`).
  - The §10 economics.
- **Why it needs upkeep.** Prices change and models retire.
- **How models are reached.** `llm_arm.client_for` has only the OpenAI-compatible adapter, so every model call goes through OpenRouter, OpenAI or a local server. The three Claude profiles are used only as `--price-as` stand-ins and in dry runs: a gpt-6-luna run through a router is budgeted at a Claude profile's prices.
- **No first-party machine-readable price source was found.**
  - Anthropic's Models API returns the window, the output limit and capabilities, but no prices. It would also need an Anthropic key, which this pipeline does not otherwise use.
  - OpenAI's model list returns no prices. This is from recall and was not checked here.
  - OpenRouter's model list publishes per-model prices. It is a router's list, not the first party's, but it is the route the pipeline actually uses. Its field names are from recall and were not checked here.
- **Upkeep-free design.** Stop needing prices before the run.
  1. **Set budgets in tokens.** `--max-input-tokens` and `--max-output-tokens`. The pre-flight check needs only token counts, which the code already estimates.
  2. **Record dollars after the run, from what the provider reports.** `Tokens.cost` already holds OpenRouter's charge for each request, and `cost_usd` already prefers it.
  3. **Optionally, D:** OpenRouter's model list, digest-pinned, to show an estimated dollar figure beside the token budget. Label it "router's list price".
- **What changes.** §10's dollar figures ($37 and $740, $29 and $590, $9 and $180 per 4,000 filings) become a dated record. Their token columns stay valid.

### D4. Windows and output limits in `PROFILES`

- **Replacement, D.**
  - **OpenRouter, the route in use:** its model list gives each model's window and output limit. The field names are from recall and were not checked here.
  - **Anthropic:** the Models API's `max_input_tokens` and `max_tokens`, if an Anthropic key is ever added.
  - **OpenAI direct:** as far as I know its model list has no window, so the window stays configured through `LINKGRAPH_LLM_CONTEXT_TOKENS`, as for local servers. **None found** for a first-party OpenAI window.
- **Cost.** About half a day, with one new host in the allowlist.
- **What changes.** No number.

### D5. Per-model quirks: `llm/model.py:150-167`

- `tools_without_reasoning` (gpt-6-luna) and `refusal_fallback` (Haiku 5.5) are quirks found by trial. Each new model may need its own.
  - **Replacement.** Detect from the provider's refusal and retry, as `OPTIONAL` and `UNSUPPORTED` already do for unsupported parameters.
- `analyses` records an evaluation the model passed. It is an **anchor**: a new model earns it by running the evaluation. That is work, not upkeep of a value.

### D6. Provider error regexes: `llm/providers/openai_compatible.py:157-185`

- **What it is.** `TOO_LONG` is a phrase bank: "context length", "maximum context", "too many tokens", "prompt is too long", ... `BLOCKED`, `UNSUPPORTED` and `RESET` copy OpenRouter's and LiteLLM's wording.
- **Why it needs upkeep.** Each server words these differently, and wording changes between versions.
- **Replacement.**
  - **S.** Structured error codes where the provider gives them: OpenAI's `error.code == "context_length_exceeded"`, OpenRouter's `error.code` and `metadata`.
  - **Avoid the error.** Count tokens before sending: Anthropic's `count_tokens`, or the window from D4.
  - **None found** for a local server that returns only prose. Keep the phrase list as a fallback; if it misses, the request is reported as `rejected` instead of `context_full`.

### D7. `DIALECTS` base URLs, `LOCAL` and `HOSTED`

- **Class.** Each provider's documented endpoint, overridable by environment variable. Stable enough. A moved URL fails loudly.
- **Action.** None.

### D8. Request sizing

- **What it is.**
  - `CHARS_PER_TOKEN = 4`, `OUTPUT_GUESS = 150` and `OUTPUT_PER_CLAIM = 60` are dry-run estimates.
  - `BATCH_SIZE` (10 and 15), `MAX_CLAIMS = 40` and `BATCH_MAX_OUTPUT = 8000` are batching choices.
  - `MIN_WINDOW`, `UNPROFILED_OUTPUT` and `MIN_OUTPUT` are floors.
- **Class.** Anchors behind recorded runs. Batch composition is part of the cached request.
- **Optional.** The token-counting endpoint, instead of characters ÷ 4, for the estimates. It changes the dry-run figures only.

---

## E. The parser: `parsing/`, `pipeline.py`, `validate.py`, `validation/`

**How parser ids work.**

- `block_id` hashes `INDEX` and each block's content and offsets (`parsing/model.py`).
- `passage_id` hashes `RULESET` and its block ids (`parsing/passages.py`).
- `README.md` ("Fixed identifiers") forbids changing ids silently. So **any rule change below re-keys block and passage ids** and needs a new `INDEX` or `RULESET` name.
- The verify cache is keyed by passage **text**, not id, so cached verdicts survive a re-key.

The scored sheets hold the old parser's stored text. So **no `compare_arms.md` cell moves with a parser change**, except the EX-21 rows, which `score_relations` recomputes live through `pipeline.read_document`.

### E1. Block kinds: `parsing/kinds.py:98-132` and the heading vetoes in `parsing/lines.py:47-52`

- **What it is.**
  - Tuned lengths: 150, 300, 80, and a title-case ratio of 0.6.
  - English-only vetoes: `_DATE_LINE` ("Month d, yyyy"), `_GLOSSARY_LINE`, and `_NUMBERED_NOTE` / `_NOTE_LEAD` (the word "note").
- **What it feeds.** `annotation/corpus_links.py:75` drops every `heading` passage before extraction. So a bold sentence under 300 characters that names a customer is never read by the rules or the model. Search and the sheets apply the same filter.
- **Class.** Upkeep (tuned).
- **No structural replacement.** Filings rarely use `<h1>`–`<h6>`. edgartools' own block typing was measured worse: headings 0.481, list items 0.0 (`PARSER_PLAN.md:267`).
- **Upkeep-free option, R.** Remove the `kind != "heading"` filter in `corpus_links`, and keep kinds only for `heading_path`. One line, no re-key. It adds links from heading text, so it changes the Phase 1 link counts.
- **The judgement option.** A J judgement per block is possible but large, about a million blocks.

### E2. Markers and bullets: `parsing/lines.py:42-45`

- **What it is.** `BULLETS` holds 9 glyphs. Symbol-font and Wingdings bullets ("Ø", "§", "➢", "o") are missing. `_MARKER_ONLY`, `_BULLET_LINE` and `_FOOTNOTE_LINE` set `list_item` and `footnote`, and join a marker to its text.
- **What it feeds.** `extract/subsidiaries.py` reads only `heading`, `text` and `paragraph` lines. So a bulleted or "(1) Foo Ltd." subsidiary is dropped. EX-21 lines are about two thirds of all links.
- **Replacement.** S: a single character of Unicode category P* or S* is a marker, read from `unicodedata`, with no list. Separately, let `subsidiaries()` read `list_item` and `footnote` lines too.
- **What changes.** It re-keys the affected blocks. It moves the EX-21 rows of `compare_arms.md` and the subsidiary count.

### E3. Data table or layout table: `parsing/lines.py:58` and `:382-408`

- **What it is.** `_NUMERIC_CELL` knows only `$€£¥`. `_is_data_table` and `_is_note_row` are thresholds: 200 characters, 2 rows, 3 cells, 4 and 8 words.
- **What it feeds.** A data table goes only to `customer_tables`. A layout table goes to the text arms. So it decides which extractor sees a customer list.
- **Replacement.**
  - S: Unicode category `Sc` for currency.
  - S: for Inline XBRL filings, a table holding `ix:nonFraction` is data.
  - **None found** for pre-2019 filings. edgartools does not say which tables are layout (`PARSER_PLAN.md:178`).
- **What changes.** It re-keys the affected tables.

### E4. Page furniture: `parsing/kinds.py:15-29` and `lines.py:46`

- **What it is.** A header of at most 160 characters, a shape repeated 4 or more times within 3 items of a page break, "(continued)" twice, and English "page N".
- **Class.** The counting is document-relative and the page-break signal is CSS, which is good. The numbers and the English words are tuned.
- **None found.** There is no upkeep-free replacement for the numbers. **F.**
- **What changes.** Furniture blocks are left out of passages and citations. `PARSER_PLAN.md` records that "6 blocks stop being page furniture" with no link change.

### E5. `_OPEN_HEADING`: `parsing/passages.py:19`

- **What it is.** An English stop-word list that joins a heading ending in "of", "and", "the" and so on to the next one.
- **What it feeds.** `passage_id`.
- **Replacement.** S: join consecutive headings with the same style tuple and no break between them.
- **What changes.** It re-keys only the passages whose grouping changes. No recorded number moves.

### E6. Version names in ids

- **What they are.** `INDEX = "source_index_v2"`, `INDEX_V1`, `RULESET = "passages_v1"`, `TEXT_INDEX`, `VALIDATOR = "document_checks_v1"`, `RECOVERY` and `corpus_links.RESULT_SHAPE`.
- **Class.** Upkeep: they are bumped by hand.
- **Replacement.** The digest of the rule source, as `rules_sha256` and `arm_tags` already do.
- **The trade-off.** With a digest, every edit to a rule file re-keys every id, comments included. The hand-bumped name exists so that an edit that changes no output keeps its ids. A middle way needs no upkeep: compute the name from the digest of the **output** on the pinned corpus, so a re-key happens exactly when output changes. It costs one corpus pass per change, which the validation stage already runs.

### E7. Library pins: `parsing/tree.py:17-19` and `validate.py:37`

- **What they are.** `PINNED_LXML` and `PINNED_LIBXML2` are typed beside `requirements-structured.txt` (`lxml==6.2.0`). `EDGARTOOLS_DEPTH = 256` assumes edgartools 6.4.0's internals.
- **Class.** Anchor, and coupled.
- **Replacement.** Read the pin from the requirements file, and build `PARSER` from `etree.LXML_VERSION`. Trivial, with no re-key.

### E8. `validation/manifest.py`: `PIPELINE_ENTRIES` and `DECLARED`

- **What they are.** Hand lists of the files and version names the validation pins. The new `annotation/verify_corpus.py` is outside them.
- **Replacement.** Pin every `.py` file under `linkgraph/`. Trivial.

### E9. The v1 rules still present

- **What they are.** `_ITEM_HEADING`, `_NOTE_HEADING` and the 200-character item limit. They run only under `as_v1()`, to map stored v1 ids.
- **Class.** Anchor, until the stored ids are mapped. Then **R** (`PARSER_PLAN.md:106`).

### E10. Low-impact thresholds

- **What they are.**
  - `validate.py:31-36`.
  - `loading.py:117-119`: `EXPECTED_SECTIONS` is Form 10-K's item list, which is stable.
  - `recover.py:24-27`, which is recorded as not calibrated.
  - `parsing/invariants.MINIMUM_STREAM_SHARE = 0.999`.
- **What they feed.** Notes, statuses or proposals only. None reaches the graph.
- **Action.** F.

---

## F. The structured branch, the checks, the question layer and the sources

### F1. edgartools and its pin: `structured/edgartools.py:22, 73`

- **What it is.** Any edgartools other than 6.4.0 is refused. Several things hold only for 6.4.0:
  - Three private attributes are patched or read: `_CRUMB_LINE_RE`, `_section_extractor` and `_documents_by_sequence`.
  - The literals `_FRIENDLY` section names (`section_join.py:32`) and `"toc"` (`section_join.py:149`, `validate.py:177`).
- **Class.** Anchor. It fails loudly, never silently. An upgrade means rerunning the joins, which were measured under this pin: sections 14,485 of 14,678 (98.7%) on the same block, and tables 99.2% / 99.8% (`PARSER_PLAN.md:254, 261`).
- **The other pins.** `PINNED_DEPENDENCIES` (httpx2, lxml, pandas, pyarrow, rich) are recorded but not enforced. The dense, communities and research requirements files are optional anchors that go stale silently.
- **Member labels.** edgartools can read them: `edgar.xbrl` `parse_labels_content` fills `element_catalog[...].labels`, and `FactQuery._get_member_label` returns the label less "[Member]". linkgraph calls neither. Its reader, `edgar.documents.inline_xbrl_set`, reads only the HTML. See B6.

### F2. `checks/entity.py` word banks: Upkeep, QA only

- **What it is.**
  - `LEGAL_FORMS`, `LEADING_FORMS` and `FIRM_FORMS` (lines 327-331, 457).
  - `PLACEHOLDER`.
  - `PLACES`, which calls itself "a hand list, so not complete".
  - `SEGMENT`, `LINE_ITEM_WORDS`, `DESCRIPTOR_CLAUSE`, `COLUMN_HEADER` / `CUT_HEADER`, `SENTENCE` / `VERB` and `PAGE_FURNITURE`.
  - The "-based / headquartered" words.
- **What it feeds.** Stored `entity_v1` check outcomes. Only `semantic` outcomes hide an assertion (`store/temporal.py:251-255`), so these never change the graph, and no document reports their counts.
- **Replacement.**
  - **J.** One "is this a named firm?" call per distinct counterparty name, cached by digest. A few thousand to tens of thousands of names, on a small model.
  - **D.** The ELF list for the legal forms (B1), and US-GAAP standard labels for `LINE_ITEM_WORDS`.
- **What stays.** `US_STATES` and `UNITED_STATES` are a closed set, though they lack the territories.

### F3. `checks/temporal.py:36-50` cue regexes: Upkeep, QA only

- **What it is.** `END`, `HYPOTHETICAL_BEFORE`, `NOT_AN_END_AFTER`, `PAST`, `NEGATED_OTHERS` and `PROPOSAL`. They build on `rules.TERMINATED` and `PROPOSED`.
- **Replacement, J.** `verify_v2` already judges status and corrects it (`wrong_status` with `corrected_status`). So the semantic check covers this check's purpose, and the regexes can be **R**. The cost is the verify run the runbook already makes.

### F4. Form item lists: `structured/schema.py:13-47` and `section_join.item_of`

- **What it is.** The 10-K, 10-Q and 8-K items, including Item 1C (2023), 9C (2022) and 8-K 1.05 (2023), and `DECIMAL_8K_FROM = 2004-08-23`.
- **Class.** Stable. They change only when the SEC amends a form, and **none found**: SEC publishes no machine-readable item list.
- **One cheap fix.** `item_of`'s `\d{1,2}[a-c]?` turns a future "Item 1D" into `not_an_item`. Widen it to `[a-z]`.

### F5. Currency symbols: `structured/table_view.py:24, 69, 84`

- **What it is.** A typed set of symbols, repeated twice.
- **What it feeds.** Table rows read by `extract/tables.py` and `subsidiaries.py`, so it reaches the graph.
- **Replacement.** S: `unicodedata.category(c) == "Sc"`. Minutes of work.

### F6. The question layer: `questions/routing.py:16-35` and `questions/quotes.py:21`

- **What it is.** `LINE_ITEMS`, `MEASURE_CUES`, `NARRATIVE_CUES`, and a `FUNCTION_WORDS` stop list.
- **What it feeds.** The question layer only. Nothing outside `questions/` imports it.
- **Replacement.**
  - The stop list becomes inverse document frequency within the filing, from the BM25 index already built.
  - Routing becomes **J**, cached by the question's digest.

### F7. SEC delivery script: `sources/sec/delivery.py:13-14`

- **What it is.** `_APPENDED` and `_ONLY_CLOSING` match the `<script src="/...">` element that SEC's servers add to each document, so `content_sha256` hashes the document without it.
- **What it feeds.** The identity of every document. It reaches `fact_id`, the corpus pins and every digest-keyed cache.
- **Class.** Upkeep. It copies what SEC's servers send today, and no publisher defines it. If SEC changes the element, nothing is stripped, the pins stop matching and fetches fail their pin checks. The failure is loud, and no content is lost.
- **Replacement (not verified).** Take identity from a copy without the script: EDGAR's full submission `{accession}.txt` (SGML), which includes every document. It costs one larger fetch per filing.

### F8. SEC endpoints, fields and rate: `sources/sec/filings.py`, `sources/sec/transport.py`

- **What it is.**
  - SEC's documented URLs and the submissions JSON's field names (`_COLUMNS`).
  - `SEC_MAX_RPS = 10` (SEC's published ceiling), with a default of 5 that the environment can change.
  - The User-Agent, which comes from `SEC_USER_AGENT`.
- **Class.** Stable, but **none found** for the rate: SEC publishes it only as prose on its fair-access page.
- **Two silent blanks.**
  - A renamed field in `_COLUMNS` reads as `""` or `0`.
  - `resolve_entity(cik=...)` swallows a lookup error.
  - Fix: warn on a missing column, and stop swallowing the error. Small.

### F9. Research hosts: `sources/public.py:20-24`

- **What it is.** The `HOSTS` allowlist, `USER_AGENT = "linkgraph-research"` and a 0.5-second interval, used by `research/fetch_market`.
- **Class.** Stable. The OpenFIGI host goes with G2.

### F10. Search: `search/`

- **What it is.** The dense model pin, and the BM25 settings tuned in U5.
- **Class.** Anchors (H5). They are used by search, `questions/` and the benchmarks, not the graph.

---

## G. The research layer and the store's views

### G1. Firm-to-industry map: `research/sources.py:21-24, 173-184, 238-253`

- **What it is.** The industry of each security comes from an owner-supplied CSV (`security,industry,valid_from,valid_to`), labelled with French names such as `Chips`. Nothing in `research/` reads a SIC code.
- **What it feeds.** Every feature and baseline of the third-amendment test:
  - `Panel.industry`;
  - `features.target`;
  - `lookback_returns(adjust="industry")`;
  - `baselines.sector_momentum`;
  - `relations.industry_edges` and `shuffled_edges`.
- **Class.** Upkeep. A hand-typed mapping, the exact kind the owner's rule forbids. It is not written yet, so nothing depends on it.
- **Replacement, D + S.**
  - Each registrant's `sic` from its saved SEC submissions; for example, `CIK0000002488.json` holds `"sic": "3674"`.
  - The French library's own 49-industry SIC definition file, added to `fetch_market.FRENCH_FILES` beside the two return files and pinned. Confirm its exact name on the library's page when fetching.
  - Each firm's industry is then the one whose SIC ranges hold its code. SEC submissions give only today's SIC, so a firm that changed industry is assigned its current one. **None found** for a dated SIC history from SEC.
  - SIC 3674 maps to one French industry, so 43 of the 53 registrants share one industry. PLAN.md already records that this leaves few industries to predict. The mapping removes the hand typing; it does not add industries.
- **Cost.** About 100 lines and one fetch.
- **What changes.** No number yet.

### G2. Dead specification under the third amendment: R

These are not upkeep but stale code. Delete them rather than maintain them:

- `research/spec.py`: `MINIMUM_PRICE`, `SIZE_PERCENTILE`, `QUANTILES`, `COMMISSION_BPS`, `BORROW_*`, `GO_NET_SHARPE`.
- All of `research/portfolio.py`, including `TRADING_DAYS_PER_YEAR = 252`.
- `CsvBarsSource`'s price paths and `corwin_schultz`.
- In `features`: `MINIMUM_PRICE`, `universe` and the Amihud constants.
- `POWER_FIRMS` and `POWER_MINIMUM_FIRMS = 100` (`securities.py:61`, `evaluate.py:46`). Both cite "RESEARCH.md, Power", which now counts months, not firms.
- `fetch_market`'s FRED `DTB3` and OpenFIGI fetchers: nothing reads their output.
- `validation/ledger.py` and `next_session_open` (C5).

### G3. Study periods, typed twice and already apart

- **Where.**
  - `research/spec.py:26-28`: `TRAIN` 2014–2020, `PHASE_2_TEST` 2021–2023, `PHASE_3_TEST` 2024–2025.
  - `research/securities.py:62`: `FIRST_YEAR, LAST_YEAR = 2014, 2025`.
  - `RESEARCH.md` gives a 2010–2025 sample with training 2010–2020, and says the code's guard is stale.
- **Class.** The split boundaries are pre-registered research choices: an **anchor** once signed off, and no data source can supply them. The duplication is the upkeep.
- **Replacement.**
  - Keep one frozen record, and have the other code and `RESEARCH.md` read it.
  - Derive the data window from the data: the first filing's `available_at`, and the last date in the pinned French file.
- **What changes.** `PLAN.md`'s "55" registrants counted over 2014–2025 can move, as it also depends on `ALIASES` (B3) and the 456-day filing life (C4).

### G4. Digest pins recorded but not enforced: `research/fetch_market._record`

- **What it is.** The fetcher writes each file's SHA-256 to `manifest.json`. `read_french` never checks it.
- **Why it matters.** The French library revises history with each CRSP vintage, and a re-fetch silently replaces the file. Every D replacement in this audit depends on the pin being checked.
- **Fix.** The reader takes the manifest and refuses a mismatch. About 15 lines. This is the reference-data fetcher of "How to read this", which already exists here in part.

### G5. Single-build facts written into the store's outputs

- **What they are.**
  - `store/export.py:130` writes `"sector": "semiconductors"` for every issuer. That is wrong for the corpus registrants outside the semiconductor SIC codes (RESEARCH.md counts them). **D:** `sic` and `sicDescription` from saved submissions.
  - `store/viewer/app.js:54-55` hard-codes "456 days", and a claim that most ended links "come from misread revenue-share sentences". Pass `STALE_AFTER` in the payload. Compute the claim or drop it.
  - The default file names `semis_*` and the manifest names in `view.py:40` and `master.py:29-30`. Low priority.
- **What changes.** No number.

### G6. `store/fragments.py`: text-fragment selectors

- **What it is.** The HTML block tag list, the tag-stripping regexes and Chromium's text-fragment limits (`MAX_EXACT = 300`, word windows of 3 and 10, fallback of 6).
- **Class.** Borderline. `resolve()` re-checks every selector against the filing, so a drift in browser behaviour costs coverage, not correctness.
- **Replacement.** The standard library's `html.parser` for the stripping. The limits stay.
- **What changes.** `SCHEMA.md`'s passage-link table (6,599 / 3,561 / 970 / 98 / 153 / 275).

### G7. `eval_sheets.RESOLVER_SOURCES` and `sheet_reading`'s pins

- **What they are.** `eval_sheets.py:107` is a hand-kept file list behind a hash, like D2. `sheet_reading.py:291` writes `PINNED_VERSION = "6.4.0"`, `INDEX` and `RULESET` into freezes.
- **Replacement.** The import closure (D2). The pins are anchors.

---

## H. Frozen records and reproducibility anchors

These values need no upkeep while what they depend on stays fixed. They are listed because **some depend on values that this audit proposes to generate**.

### H1. The holdout draws must be pinned before B4 or B5 change

- **The two draws.**
  - `relations_sheet.holdout_businesses()` is `random.Random(20261127).sample(sorted(business(ANCHORS)), 5)`. It is **recomputed on every call**, from `corpus_links` (the `holdout` flag), `resolve_semis` and the sheet draws.
  - `fresh_businesses()` is "every prototype anchor".
- **The risk.** If `ANCHORS` or `BUSINESS` becomes generated (B4, B5), the same seed draws different businesses without any error. The holdout and fresh-holdout sheets would then no longer match the flags in the links.
- **Fix.** Write the drawn sets once, as a pinned file. Today's draw is amkor, intel, kla, qorvo and qualcomm. Do this **before** any change to B4 or B5. No number changes.

### H2. Seeds, frame sizes and sampling rules

- **Where.** `relations_sheet.py:33-57`: `HOLDOUT_SEED`, `SAMPLE_SEED`, `HOLDOUT_SAMPLE_SEED`, `FRESH_SAMPLE_SEED`, `FRAME_SIZES`, `HOLDOUT_FRAME_SIZES`, `PER_FILING`, `MAX_TEXT`, `RANDOM_SECTIONS` and `HARD`. Also `repeated_lines.py`'s `MINIMUM`, `LONGEST` and `SEED`.
- **What they are.** They define the drawn sheets and the stratum pools behind every weighted cell of `compare_arms.md`. The pools are written once, and the drawing commands refuse to overwrite a sheet.
- **Action.** Keep them as they are.

### H3. Label tooling

- **What it is.** `score_relations`, `check_relations`, `check_truth`, `compare_arms`' file lists (`SHEETS`, `SAVED_RULES`, `FROZEN`, `FROZEN_TAGS`, `POST_HOC`), and `resolve_semis.score`. These are the instruments that produced the recorded numbers.
- **Action.**
  - Freeze them, with `score_relations.LEGAL` kept as a frozen copy (B1).
  - `compare_arms`' "rules, live" row rescores the live rules on every run (see "How to read this"). Either label it as such or drop it.

### H4. The Phase 0 parser benchmark instruments

- **What they are.** `benchmarks/parsing` scoring constants, the U1-era package versions and the Python patch level.
- **Status.** Recorded, not pinned in a requirements file. A rerun does not reproduce U1.
- **Fix.** A pinned requirements file for the benchmark.

### H5. Models and corpus pins

- **What they are.**
  - The dense-retrieval model: `BAAI/bge-base-en-v1.5` at a fixed revision, with `DIMENSIONS`, `MAX_TOKENS` and the query prefix.
  - The search tokenizer settings tuned in U5.
  - `requirements-*.txt`.
  - `LEIDEN_SEED`.
  - `corpus_links.CHUNK_TOKENS = 8000`.
- **Class.** Anchors. Updating them is optional, and failure is loud.
- **Coupling.** `DIMENSIONS` and `MAX_TOKENS` are coupled to `MODEL`. Read them from the model's config, so that changing the model cannot mismatch them.

---

## I. Stable domain semantics: these stay

| Value | Where | Why it stays |
| --- | --- | --- |
| Edge directions: `supplies_to` from supplier to customer, `owns` from parent to subsidiary, `competes_with` and `partners_with` from the stating issuer | `store/load.edge` | The graph's meaning. `SCHEMA.md` documents it. |
| Assertion kinds `asserts`, `terminates`, `corrects`, `negates`, `proposes`, and the status-to-kind map `KIND` | `store/temporal.KINDS`, `store/load.KIND` | Bitemporal update rules, FEASIBILITY §8. |
| Roles (customer, supplier, subsidiary, parent, competitor, partner) and statuses (current, past, terminated, proposed, negated, unclear) | `annotation/check_relations.ROLES`, `STATUSES` | The relation ontology. It is also the enum in the model tools' JSON schema, so the prompts and the labels share it. |
| Verdicts (`supported`, `wrong_counterparty`, `wrong_role`, `wrong_status`, `not_stated`) and `failed`/`not_checked` | `extract/verify.VERDICTS`, `store/load.semantic_outcome` | The semantic check's contract. |
| The application's stop reasons and their map from provider finish reasons (`FINISH`), the effort levels (`EFFORT`) | `llm/model.py:43`, `openai_compatible.py:148-150` | Internal vocabulary. The provider side of the map is each API's documented enum. |
| Form 10-K, 10-Q and 8-K item lists, Reg S-K exhibit numbers (EX-21, EX-101, EX-104), annual-report form types (`10-K`, `10-K405`, `10-KT`, `20-F`, `40-F`) | `loading.py`, `fetch_semis.py`, `resolve_semis.ANNUAL_REPORTS` | Closed sets fixed by SEC forms. Rulemaking amends them rarely, and loudly. |
| HTML and CSS tag sets, `ix:header`, the EDGAR SGML envelope, XBRL 2.1, ISO 4217 and UTR namespaces, CIK and accession formats | `parsing/tree.py`, `structured/`, `core/refs.py` | Fixed by published standards. |
| Month names, the 456-day cadence (C4), the 5:30 p.m. ET filing-date rule, the 9:30 market open | various | Calendar and regulatory facts. |
| The EDGAR conformed-name state suffix (B7) | `store/load.py`, `resolve_semis.py` | EDGAR's naming convention. Keep one copy. |

---

## J. Where no upkeep-free replacement exists

These are said plainly. Each needs a decision between freezing it, with known decay, and paying for a model judgement that cannot now be scored.

1. **The rules' prose patterns (A1).** No document structure states relationships in prose. Freezing is measured: 64% precision and 69% recall on unseen filings. A model replacement is not measured in the form it would run.
2. **Block typing and page furniture in the parser (E1, E4).** Filings carry no structural heading signal, and edgartools' typing measured worse. One part is removable: dropping the heading filter in `corpus_links` (E1) is a one-line change with no re-key.
3. **Data or layout table before Inline XBRL (E3).**
4. **A first-party price feed (D3).** None was found for Anthropic or OpenAI. The upkeep-free route avoids needing prices before a run: budgets in tokens, and dollars from the provider's own report.
5. **OpenAI's context window (D4).** It stays configured by environment variable.
6. **Prose-only provider errors from local servers (D6).**
7. **The last abbreviations in resolution (B3, layer 4).** Trade names and divisions (TowerJazz, Avnet Electronics) have no publisher-maintained alias source. GLEIF's `otherNames` may hold some; this was not checked. A judgement is the only option, and it is unscored.
8. **The ELF list's US/foreign split (B2).** This is not yet known. It may not exist in the data.

---

## K. Order of work

The order follows dependencies, so that no step silently changes a recorded number that an earlier step relied on.

1. **Pin before you generate.**
   - Write the holdout and fresh-holdout business sets to a pinned file (H1).
   - Enforce the French files' digests (G4).
   - Build the one reference-data fetcher with a digest manifest (How to read this).
   - No number moves.
2. **Mechanical fixes that need no labels and move no number.**
   - C2, C3 and C4: derived cutoffs, `LATE_START`, one 456-day constant.
   - B7: one `STATE_SUFFIX`.
   - E7 and E8: pins read from requirements; pin every file.
   - F4: the `item_of` regex.
   - F5 and E3's currency test: Unicode `Sc`.
   - F8: warn on missing SEC fields.
   - G5: SEC `sic` in the export, and the payload's 456 days.
   - C1: the end year from today.
3. **Removals under the third amendment (G2, C5).** Delete the price, portfolio, FRED, OpenFIGI and ledger code.
4. **Re-keys, done once and on purpose.** Each is announced as a new version in `README.md`'s fixed-identifier terms.
   - D1: prompt digests.
   - D2: the import closure for code tags.
   - E6: output-digest id names.
   - After this, `compare_arms.md` shows every row as "(older code)".
5. **The structured and data replacements that change graph numbers.** Rebuild once after all of them, and record the diff against today's graph in FEASIBILITY:
   - B6: member labels and namespace URIs.
   - B1 and B2: ELF list, after checking its US/foreign split.
   - A4: CLDR places.
   - E2: Unicode markers, and `list_item` lines in EX-21.
   - B4: succession chains.
   - B5 and G1: SIC universe and industries, with the recorded 53 pinned.
6. **The decisions only the owner can make. Each trades a measured number for an unscored one.**
   - A1: freeze the rules, or move to model extraction with the check.
   - A2: route by section.
   - B3: layered resolution.
   - E1: drop the heading filter.
   - D3: token budgets instead of prices.

---

## L. Status, 1 December 2026

The owner asked for steps 1 to 6 of section K. On branch `chore/remove-hand-kept-constants`, cut from
`feat/semantic-check-corpus-links` (`d584429`), the work is applied and committed, and nothing is pushed. In step 6 the owner
chose A1/A2, B3 and E1, and kept D3 (typed prices) as it is. The full test suite passes.

**Nothing here has run on real data.** This session had no network, no `SEC_USER_AGENT` and no model key. So every
publisher file (the ISO 20275 list, CLDR names, the French SIC definitions, label linkbases, succession filings) and every
judgement is written and tested on fixtures, but not yet fetched or asked. Until those runs happen:

- **Text and table links are 0.** Every routed passage is counted as awaiting extraction.
- **XBRL customer links are 0** until they are judged.
- **`corpus_links` and `store.load` stop** with a message naming the fetch command, until the legal-form and place lists are fetched.

Every graph figure in FEASIBILITY.md is therefore a record of the code before this branch. It can be re-measured only after
the fetches and paid runs, and no figure can be scored again, because labelling has stopped.

| Item | What was done |
| --- | --- |
| H1 | The holdout and fresh-holdout businesses are pinned in `labels/held_out_businesses.json`; a test re-derives the seeded draw |
| G4 + mechanism 1 | `sources/pinned.py` records and reads publisher files by SHA-256 and refuses a revision unless re-pinned. The French reader enforces it |
| C1–C4, B7, E7, E8, E3/F5, F8, G5 | Done as described. One extra: the freeze manifest now pins every package file |
| F4 | Not done. Widening `item_of` changes section keys on a 20-F (`tsm-20251231`). This is the owner's call |
| G2, C5 | Paper-trading ledger, `next_session_open`, FRED and OpenFIGI removed. The research price pipeline (`portfolio.py`, the price constants in `spec.py`, `corwin_schultz`, `POWER_FIRMS`) is still wired into `evaluate.py`. It goes with the Phase 2 rewrite to the industry test, which waits on `RESEARCH.md` |
| D1 | Prompt versions are digests (`relations-…`, `relations_batch-…`, `verify-…`). Earlier answer caches are not reused |
| D2, A7, G7 | Code tags, the slow-pattern check (180 patterns, none slow) and the resolver's sources are computed from imports |
| E6 | The names stay fixed (README, Fixed identifiers). `tests/test_parser_names.py` fails if output changes under them |
| Mechanism 2 | `llm/judge.py`: fixed-prompt questions cached by digest, with a budget |
| B1, B2 | `reference/legal_forms.py` and `reference/names.py`. Production keys use the ISO 20275 list, stripping forms only from the end of a name. `form_family` comes from the list's jurisdictions; an ambiguous form gives no decision. The scorers keep the frozen `LEGAL`. GLEIF's API omits abbreviations, so the list is GLEIF's published code-list CSV, version 1.6 (19 February 2026), checked against the real file on 1 December 2026 |
| A4, A5, E2 | `reference/places.py` (CLDR release 49.0.0; the US subdivisions are in `cldr-subdivisions-full`, checked 1 December 2026) and cached judgements of EX-21 endings and lines (`extract/ex21_judge.py`). Titles come from structure. On the 68 sampled exhibits, with the old typed list standing in for CLDR, no real entity is lost to the new rules; junk rows and column labels are removed. `measure_semis.EXHIBIT_TITLE` stays frozen |
| B4 | `annotation/successions.py` derives business chains from 8-K12B/12G3 filings paired with Form 15s, with a judgement where several predecessors fit. The 2016 Avago filing is ambiguous in the saved data and is kept as recorded |
| B5 | Anchors are keyed by their pinned CIKs. `annotation/universe.py` proposes a grown universe (an SIC 3674 seed plus the registrants its links name); it is not wired into the fetch |
| G1 | `research/industries.py` maps SEC SIC codes to French industries from the library's own definitions. The file name `Siccodes49.zip` is the one the library's 49-industry page links to (checked 1 December 2026) |
| B6 | Facts are matched by namespace URI (this adds the IFRS major-customer facts), labels come from the label linkbase, and named or anonymous members are decided by cached judgement (`annotation/xbrl_members.py`). `measure_semis.ANONYMOUS_MEMBER` stays only for the Phase 0 record |
| A1, A2, E1 (owner's choice) | `extract/model_arm.py` reads Items 1, 1A, 7 and 8, headings and table rows included, batched by tokens and cached per passage. `corpus_links` takes text and table links only from its cache. The rules, hybrid and LLM arms stay as frozen instruments. The dry run costs about $50 per 4,000 filings on Haiku 5.5, before the semantic check |
| B3 (owner's choice) | `ALIASES` is gone. Mentions resolve through the short forms a filing defines (`annotation/short_forms.py`), a unique dated prefix, dated former names, or a cached judgement (`annotation/resolve_judge.py`). On the judged sheet, with a fixture standing in for the ISO list, layers 1–3 give 89 right and 1 wrong of 119 resolvable, against 99 with the old table under the same fixture. 9 of the 17 rows that used the table await the judgement. The prefix gates were fitted after seeing the sheet, so this is agreement, not precision |

**Not done, or the owner's to decide:**

- F4.
- The research price pipeline (G2). Its price source is now chosen: LSE Data (`research/lse_prices.py`, `shares.py`,
  `lse_bars.py`), written to the API's documentation and tested on made-up answers only. Not run: it needs the owner's
  key, and the free plan's ten-year window starts about 1 December 2016, after `TRAIN` starts (1 January 2014), so the
  study needs a paid plan or a later start. The licence covers personal research only (any organisation needs a
  licence), forbids publishing the data, and says the prices are the provider's own, from undisclosed sources, and
  that history may be rebuilt; every file is pinned so a rebuild is refused, not absorbed. Market capitalisation
  comes from SEC cover-page share counts filed before each day, not the provider's snapshot, which would be
  look-ahead. No delisting returns, so the bars are not survivorship-free. Whether `portfolio.py` and the rest stay
  is still the Phase 2 rewrite's call. First run, 1 December 2026: 129 registrants from the graph; 121 have SEC share
  counts (the other 8 report by class or file no 10-K). The free plan charges a 30-minute export for the stored
  1-minute bars it folds (about a million rows a company), so the owner chose the provider's daily candles, one row a
  session, whose open and close include pre-market and after-hours trading.
  The catalogue holds no delisted stock: of the 129, the acquired chip makers (Maxim, Xilinx, Altera, Cypress, Linear,
  Atmel, Cavium, Microsemi, IDT, Avago, the old Broadcom, Qorvo and others) have no series, so the bars are not
  survivorship-free and lean towards firms that still trade. Listings keep NASDAQ, NYSE and AMEX rows and, where a
  CIK has several, the instrument the exchange names as common stock.
  The first build has 246,503 rows of 110 registrants. Over the training years it shares all 1,027 days with the French
  calendar, and its equal-weighted mean return correlates 0.90 with the French market. 29 of its 30 split days move
  by their factor; the provider recorded IDT's Rafael spin-off (27 March 2018) as a 1-for-2 reverse split, so a factor
  its own prices contradict now leaves that day without a return.
- D3, D4, D5 and D6, kept by the owner's choice or outside section K.
- The FASB deprecation files for renamed concepts (B6).
- F2, F3, F6, F7, G3 and G6, which are outside section K.

**The order to run.** The reference fetches come first (legal forms, places, French industries), then the XBRL label fetch
and judgement, the EX-21 judgement, successions, `model_arm` (paid), `corpus_links`, `resolve_judge`, `verify_corpus` and the
graph build. The runbook's stages give the exact commands.

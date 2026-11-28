# Phase 0 feasibility

Started 27 November 2026 · KG

This file records the Phase 0 measurements and findings that [`PLAN.md`](PLAN.md) asks for. Each section below is one item of
the Phase 0 checklist and names the Gate 0 row it feeds. Gate 0 tests feasibility, not completion: a section is done when it
holds a measurement, not when its task is finished.

Status: **measured**, **in progress**, **not started**, or **needs a decision** (an input only the project owner can give).

| # | Checklist item | Gate 0 row | Status |
| --- | --- | --- | --- |
| 1 | Confirm market data access | Suitable data is actually accessible | No premium access; deferred to before Phase 2 |
| 2 | Confirm the conventional relationship benchmark | Research method defined | Compustat unavailable; deferred to before Phase 2 |
| 3 | Select initial companies | Enough usable relationship disclosures exist | Measured |
| 4 | Collect historical filings | Enough usable relationship disclosures exist | Measured (rules-only first pass) |
| 5 | Annotate evaluation examples | Extraction tested | Measured: 167 development rows labelled by the owner |
| 6 | Benchmark extraction | Extraction tested | Measured on the fresh holdout: rules 64% precision and 69% recall; with gpt-6-luna, hybrid 58% and 88%, model alone 45% and 92%, rules with the semantic check 93% and 65%. None meets both targets |
| 7 | Test entity resolution | Historical identities resolve reliably | Measured: 99.0% precision (100 of 101), 84% confirmed coverage of resolvable mentions (100 of 119); the initial unbiased score was 70 of 71 and 70 of 114 |
| 8 | Build a temporal prototype | Critical point-in-time tests pass | Measured: 13 of 13 tests pass |
| 9 | Measure graph coverage | Enough tradable relationships to justify expanding | Measured for links; tradability needs item 1 |
| 10 | Measure extraction economics | The project fits the available budget | Measured, except cost per verified link |
| 11 | Freeze the research specification | Research method defined | Drafted in RESEARCH.md; not frozen |
| 12 | Make the feasibility decision | All | Decided: graph first; Phase 2 data later |

## 1. Market data access

Needed: daily returns, delisted and bankrupt firms, historical ticker and identifier maps, splits and dividends, and volumes.
The plan says to check university WRDS access (CRSP, Compustat, I/B/E/S) before paying a vendor.

**No premium access** (owner, 27 November 2026, correcting an earlier answer). There is no WRDS (CRSP, Compustat),
Bloomberg, LSEG Workspace or other paid terminal. The free sources cover most of the need, but not all:

| Need | Free source | Gap |
| --- | --- | --- |
| Market and industry returns, factors | Kenneth French Data Library: daily factors and 49 industry portfolios | None for the market and industry adjustment |
| Identities, filing history, delistings as events | SEC EDGAR: submissions, former names, filing forms | No prices |
| Fundamentals for the controls | SEC XBRL company facts, from about 2009 | Coverage thins before 2011 |
| Daily prices and volumes of listed stocks | Free price APIs, such as Stooq or the free tiers of Tiingo and EODHD | Delisted firms are often missing, so the sample has survivorship bias |
| Delisting returns | None | Must be assumed, such as −30% for a performance delisting |
| Bid–ask spreads | None | Can be estimated from daily highs and lows (Corwin–Schultz) |

The missing piece is a survivorship-free history of daily prices with delisted firms. Without it, the plan's backtest
cannot meet its own rule on survivorship bias. The graph (Phase 1) needs no market data at all.

**Decision (owner, 27 November 2026): graph first, decide later.** Phase 1 goes ahead. The price source and the E2
benchmark for Phase 2 are chosen before Phase 2 starts, from a supervisor's or co-author's access, a later library
subscription, a low-cost purchase, or free data with its bias stated.

## 2. Conventional relationship benchmark

E2 needs conventionally identified customer-supplier links. Compustat Customer Segments and commercial supply chain data
are not available. The free candidates are:

- **Filer-tagged XBRL customers**: the named `MajorCustomersAxis` members filers tag themselves. They are independent of our
  text extraction, but thin: 9 of 25 Inline XBRL filings in the corpus name a customer, and only from about 2019.
- **Rule-extracted 10% customer sentences**: wider, but built from the same disclosures as our extraction, so E5 against E2
  would only test what the model and table reading add beyond those sentences.

## 3. Initial companies

Rule: 10 to 20 US semiconductor issuers that file 10-Ks (not 20-Fs), across the supply chain (designers, manufacturers,
equipment and materials, assembly and test), with some that disclose major customers by name. A few firms that were later
acquired or delisted are included by CIK, because ticker lookup knows only today's tickers.

The list holds 26 registrants for 23 businesses, above the plan's 10 to 20 companies. The three predecessor registrants
carry the history of today's Broadcom and Marvell, and Broadcom Corp adds an acquired firm.

| Role | Anchors |
| --- | --- |
| Designers | NVDA, AMD, QCOM, AVGO, MRVL, CRUS, SWKS, Qorvo (by CIK) |
| Manufacturers and analog | INTC, MU, TXN, MCHP |
| Equipment and materials | AMAT, LRCX, KLAC, ICHR, UCTT |
| Assembly and test | AMKR |
| Acquired, by CIK | Xilinx, Maxim Integrated, Cypress Semiconductor, Linear Technology, Broadcom Corp |
| Predecessor registrants, by CIK | Avago Technologies, Broadcom Ltd, Marvell Technology Group |

**EDGAR survey, 27 November 2026** (`fetch_semis --survey`, which writes `annotation/semis_survey.json`; untracked, because
it can be regenerated). On the first run, 21 of the 22 candidates resolved; Qorvo did not resolve by ticker. The second run,
with Qorvo by CIK and the five added registrants, resolved all 26. Every EDGAR name matches, and none of the 26 files a 20-F
or 40-F. The added registrants file 10-Ks over these years: Qorvo 2015–2026, Broadcom Corp 2000–2015, Avago 2009–2015,
Broadcom Ltd 2016–2017 and Marvell Technology Group 2001–2021.

- The 17 current filers that resolved by ticker have 10-Ks back to 1994–2005, except Ichor (from 2017), Broadcom (from 2018)
  and Marvell (from 2022).
- All five acquired firms resolve by CIK, with 10-Ks until their exit year: Xilinx and Maxim 2021, Cypress 2020, Linear 2016,
  Broadcom Corp 2015.
- Between 2 (Broadcom Ltd) and 26 of each registrant's 10-Ks have an HTML primary document. The rest are older plain text.

**Finding for entity resolution (item 7).** A ticker leads only to its current registrant. QRVO is missing from SEC's ticker
file altogether. Broadcom's and Marvell's earlier 10-Ks were filed by predecessor registrants with their own CIKs: Avago,
then Broadcom Ltd, then Broadcom Inc., and Marvell Technology Group before Marvell Technology, Inc. A point-in-time company
master has to chain registrants as well as tickers. EDGAR also gives a registrant's current name, so Broadcom Ltd shows as
"Broadcom Pte. Ltd.". Names at filing time have to come from the filings themselves.

## 4. Historical filings

**Collected, 27 November 2026.** 69 10-Ks from the 26 anchors, filed in or near 2014, 2019 and 2024, plus each firm's last
10-K if it stopped filing. 68 come with their EX-21. Cirrus Logic's 2014 filing lists none. Together they are 137
documents, 198 MB, pinned in `annotation/semis_manifest.json` (`fetch_semis --verify`: 0 problems). They are stored in
`linkgraph/annotation/filings/semis/`, apart from `development/`, which the output baseline reads. 28 of the 69 primary
documents are Inline XBRL, mostly 2024 and a few 2019–2021.

```bash
python3 -m linkgraph.annotation.fetch_semis             # fetch or resume
python3 -m linkgraph.annotation.measure_semis           # coverage below, offline; writes annotation/semis_coverage.json (untracked)
```

**Rules-only disclosure coverage** (`measure_semis`, no LLM). These are candidates found by patterns, not verified
relationships.

| Measure | Result |
| --- | --- |
| 10-Ks parsed into items and passages | 69 of 69 |
| EX-21 listing 10 or more entities, by a line-count heuristic | 57 of 69 (median about 36); the rest are short "significant subsidiaries" lists |
| At least one customer-concentration passage | 69 of 69 (Skyworks 2014 only once spelled-out "ten percent" counts) |
| At least one customer named by the text rules | 34 of 69 |
| Text-rule names that are company names, judged from the string alone | 51 of 74 (69%); the rest are places, "Ltd", "U.S.-based" or the issuer itself |
| Inline XBRL 10-Ks tagging a major customer | 25 of 28 |
| Of those 25, naming the customer (AppleIncMember, not CustomerOneMember) | 9 of 25 |
| Filings with a real named customer, either source | 32 of 69 |
| Anchors with a named customer in some year | 19 of 26 |

The figure for company names is the developer's own read of 74 strings, without reading whether each passage asserts a
customer relationship. It is neither a precision measurement nor an independent label. The annotated set (item 5) replaces
it.

A keyword spot-check of the 7 anchors without a named customer found misses in 9 more filings: KLA 2014 and 2019 (names in
a table), Lam 2019 ("included Micron Technology, Inc.; Samsung …"), Linear 2014 and 2016 ("Arrow worldwide accounted for"),
Skyworks 2014 and 2019 (Samsung, and Huawei in 2019) and Ichor 2019 and 2024 (Lam Research, Applied Materials and ASML as "our three largest
customers"). So **at least 41 of 69 filings and 24 of 26 anchors name a major customer**. The rules found at most 78% of
those filings. The spot-check found no named customer for NVIDIA or Texas Instruments: NVIDIA writes "our largest
customer". Its name list was short, so this is not proof that none is named.

What this shows so far:

- **Usable disclosures exist.** Subsidiary lists are near universal, and most firms name their 10% customers in some year.
  A rules-only arm is viable for both, and the misses above are pattern gaps, not missing data.
- **Direction matters.** Firms that hide their customers, such as Lam, still appear by name in their suppliers' filings
  (Ichor and Ultra Clean name Lam and Applied Materials). Coverage of an anchor's links must count both sides.
- **XBRL helps but does not replace the text.** It names customers in 9 of the 25 Inline XBRL filings that tag one, and gives
  each percentage's base, revenue or receivables, which feeds the exposure field.
- **Named customers are often contract manufacturers or distributors**, such as Foxconn, Pegatron, Avnet, Arrow and WT
  Microelectronics, rather than the end customer. Distribution links need their own relationship handling.
- **Many named customers are foreign or private**, such as Samsung, TSMC, Huawei, Foxconn and Kingston. This fits the plan's
  graph, but it reduces the tradable US neighbours that item 9 counts.

## 5. Annotation

`ANNOTATION.md` defines the labels: counterparty, role, status, exposure and a quote, from the issuer's point of view, with
the plan's hard cases. `relations_sheet.py` drew 167 development rows into `linkgraph/annotation/labels/relations_dev.csv`:

| Frame | Rows | Measures |
| --- | --- | --- |
| `rule_named` | 40 | Precision of the rules |
| `rule_unnamed` | 25 | Names the rules miss |
| `hard` | 30 | Ended, proposed, negated and supplier-side relationships |
| `random` | 40 | Recall, from the passages no other frame caught |
| `ex21` | 10 | The owns relationship, as a count of listed entities |
| `rules_v2` | 12 | Precision of the extractor's supplier and list patterns, added after the first draw |
| `tables` | 10 | Customer tables: the sentence that introduces each, then its rows |

Five of the 23 businesses are held out (Amkor, Intel, KLA, Qorvo and Qualcomm), drawn by seed before any passage was read.
No development row comes from them. The sheet hides what the rules proposed, so it cannot steer a label. The frames are
strata of very different sizes, so the pool sizes are saved and the pooled scores are weighted by them. `check_relations`
checks a filled sheet's syntax and that each quote is in its passage and in the pinned filing; tested on one quote from each
of the 157 passage and table rows, it found all of them.

**Labelled, 27 November 2026,** by the owner: all 167 rows, with 0 problems from `check_relations`. They hold 162
relationships on passage and table rows, 22 of them unnamed ("Customer A"); 86 rows state none. 143 relationships are
current, 11 past, 5 terminated, 2 proposed and 1 unclear. Labelling found one checker fault: a quote that runs across a page break
has the page number and "Table of Contents" inside it in the filing, so the checker now looks again without them. A second
annotator on a subset is still to do.

## 6. Extraction benchmark

Three arms read the same passages, and `score_relations` scores each against the labels, by frame and role. The rules'
predictions before the changes below are saved (`labels/predictions_rules_baseline.json`), so the labels will show what the
changes gained.

- **Rules** (`linkgraph/extract/rules.py`, `tables.py`, `subsidiaries.py`): customers and suppliers from a passage's
  sentences, customers from the rows of tables introduced as customer tables, and subsidiaries from EX-21. Lower-case words
  count in a name before a legal suffix ("SK hynix Inc."). Patterns came from development filings, apart from one change
  made after a whole-corpus count (`ANNOTATION.md`, Holdout).
- **Structured sources**: named XBRL customer members, and EX-21 entities, need no reading at all.
- **LLM** (`linkgraph/extract/llm_arm.py`): one frozen prompt (`relations_v1`), structured output through one tool, every
  answer cached, and a hard spend cap. A relationship whose quote is not in its passage is dropped, so the model cannot add
  what the passage does not say. A failed reply is not cached.
- **Hybrid** (`linkgraph/extract/hybrid.py`): the rules everywhere, and the model only on passages the rules leave unsettled,
  15 to a request. A passage is routed when it mentions a customer, distributor, supplier or foundry, gives a share or a
  status word, and either the rules found no name in it or it has a status word the rules may misread ("terminated",
  "previously", "proposed"). Routing on the mention alone would send about 108 passages a filing, mostly risk factors; the
  share or status condition brings it to 13.5. On the sheet it routes 45 of 157 rows into 3 requests: about half a cent on
  Haiku 5.5.

Over the whole corpus the rules and structured sources give 346 supply links (text 237, tables 89, XBRL 24, less
duplicates by source) and 2,547 subsidiaries. Every text and table candidate passes the project's source check (`checks/`),
and all but one EX-21 line is found in its exhibit; this holds largely by construction, since each quotes what it was read
from, so it shows the plumbing works, not that the links are right. Remaining gaps: a customer named before a long aside,
and names inside tables not introduced as customer tables.

**Rules against the labels** (`score_relations`; development rows only). The frozen rules were tuned on these rows, so
their figures are optimistic until the holdout sheet confirms them:

| Measure | Baseline rules | With tables | Frozen rules |
| --- | --- | --- | --- |
| Precision of customers and suppliers, weighted by stratum | 95% | 96% | **99%** |
| Recall of customers and suppliers, weighted | 34% | 47% | **93%** |
| Recall of customers and suppliers, unweighted (134 named links) | 51% | 72% | **95%** (127) |
| Customer tables (`tables`) | 0 of 28 | 28 of 28 | 28 of 28, every one correct |
| Status right, where the link is right, weighted | 90% | 93% | 89% |
| EX-21 entity count against the labelled count | within 14% | within 6% on all 10 lists | within 6%, exact on 7 |

The frozen rules add general patterns for what the labels showed missing: distributors in lists ("revenue generated through
Avnet Inc. and Weikeng…", "our primary distributor is…"), names around asides and dashes, a name before a long comma
clause, lists before "who" or "which", supply arrangements ("foundry arrangements with", "purchased… from"), lower-case
legal suffixes ("ARRIS International plc"), and no sentence break after "Co." or "Inc.". One candidate is kept per firm, and
"year ended" no longer reads as a termination: across the corpus it had turned 5 of 6 "terminated" links false. Status is
still below its earlier level because the new patterns reach links the label calls past, which the rules mark current;
that is what the hybrid's status routing is for. Roles the rules do not read, partners and subsidiaries named in prose, stay out of
these figures; counted in, pooled recall is 28%, resting on a handful of partner links in the `random` frame.

**Hybrid routing, widened.** A passage now also goes to the model when a sentence names firms the rules did not claim, beside
ones they did (a list read in part), or in a sentence about foundries, wafers, subcontractors or purchases. That routes about
22 passages a filing (13 before), about $9 per 4,000 filings on Haiku 5.5, and 56 of the sheet's 157 rows.

**Holdout sheet, drawn.** `labels/relations_holdout.csv` holds 103 rows from Amkor, Intel, KLA, Qorvo and Qualcomm, drawn after
the rules were frozen, with nobody having read them. Its pool sizes and the frozen rules' hash are saved beside it, and the
frozen rules' development predictions in `labels/predictions_rules_frozen.json`.

**Holdout scored, once, 27 November 2026** (the owner's labels; the rules' hash matched the frozen one):

| Customers and suppliers | Development rows (tuned on) | **Holdout rows** |
| --- | --- | --- |
| Precision, unweighted | 99% | **64%** (36 of 56) |
| Recall, unweighted | 96% | **60%** (36 of 60) |
| Precision, weighted by stratum | 99% | 44% |
| Recall, weighted | 95% | 13% |
| Status right, where the link is right | 89% | 94% |
| EX-21 entity count against the labelled count | within 6% | within 7% on all 5 lists, exact on 1 |

**The rules were overfitted to the development filings.** Subsidiary lists generalise; customer and supplier extraction
does not, and the rules alone are well below the plan's 90% precision and 75% recall. The weighted recall rests mostly on
one passage, a list of ten named customers in a stratum where each row stands for 33 passages, so it is very uncertain; the
unweighted figures are the steadier read. The holdout passages, read after scoring, show general patterns the development
filings did not:

- names in parentheses or after a comma: "our largest end customer (Apple)", "end customer, Apple Inc. ("Apple"), through…"
- "accounting for" rather than "accounted for": "with Hewlett-Packard Company accounting for 17%"
- "revenues from Apple, Samsung and Xiaomi each comprised 10% or more", the form dropped earlier for naming product lines
- a colon before a list: "Our IDM customers include: Intel Corporation; Renesas…" (10 of the 24 misses)
- a transposed customer table, with firms under year columns (KLA), read as "2019" and "Year ended June"
- anonymous rows named "Customer/licensee (x)", and "China-based", "Ultrabook" and "SOI" read as firms

**After the holdout.** The rules now cover the general patterns above: names in brackets or after a comma, "accounting
for", "revenues from … each comprised", a colon before a list, anonymous "Customer/licensee (x)" rows, and "-based"
descriptors. A transposed customer table is no longer read row by row; the hybrid sends it to the model instead. Supplier
patterns skip sentences about competitors or joint ventures, and "supply agreement with" no longer implies a direction.
On the used holdout these rules reach 92% precision and 75% recall (45 of 49 and 45 of 60), against 64% and 60% before; the
development rows hold at 99% and 95%. The holdout figure is optimistic, since the fixes came from its passages, so it is not
a result: only a fresh holdout can say whether the fixes generalise.

This holdout is now used. Rules changed after it need a fresh holdout for an unbiased figure: the 27 prototype registrants,
once fetched, are the natural source, since no rule has seen them. The hybrid and LLM arms have still not been run.

**Model arms, ready to run.** The hybrid embeds the rules, so on the holdout only the plain LLM arm is still unbiased.
A bug that would have wasted every real run is fixed: the model adapter reports a reply carrying the tool call as
stopping for "tool_calls", and the LLM and hybrid arms had treated that as a failure, so every good reply would have been
discarded, not cached, and paid for again on each run. Runs now write to `labels/runs/<sheet>/<arm>.json`, so runs on the
two sheets never overwrite each other.

- **Semantic check** (`linkgraph/extract/verify.py`), the plan's second check: a model reads each claim beside its passage
  and returns supported, wrong counterparty, wrong role, wrong status (with the right one) or not stated, from the passage
  alone. Only supported claims, and those with a corrected status, are kept. It never sees the labels, and its confidence is
  never used. On the rules' claims it costs about 0.7 cents on the development sheet and 0.3 cents on the holdout with Haiku
  5.5.
- **Comparison report** (`python3 -m linkgraph.annotation.compare_arms`): one table per sheet with every arm, including any
  run under `labels/runs/`: precision and recall, unweighted and weighted, status, exposure, all-roles recall, and the EX-21
  counts. It reproduces the published holdout score of the frozen rules exactly.

**Waiting on:** a model run of the hybrid, LLM and semantic-check arms on both sheets, then a fresh holdout from the
prototype registrants.
The model id is a placeholder; use the id the router lists.
`--price-as` names the profile whose prices enforce the budget, and a charge the router reports itself is used where it
gives one:

```bash
python3 -m linkgraph.extract.hybrid linkgraph/annotation/labels/relations_holdout.csv --model openrouter:<model id> --price-as claude-haiku-5-5 --budget 1
python3 -m linkgraph.extract.verify linkgraph/annotation/labels/relations_holdout.csv --rules --model openrouter:<model id> --price-as claude-haiku-5-5 --budget 1
python3 -m linkgraph.annotation.compare_arms
python3 -m linkgraph.extract.llm_arm --model openrouter:<model id> --price-as claude-haiku-5-5 --budget 2
```

## 7. Entity resolution

`resolve_semis.py` resolves each counterparty named in the development links to one SEC registrant, or abstains. The
candidates are registrants with a ticker today plus the corpus's own registrants, under every name SEC lists for them,
current and former. A mention resolves only when its normalised name matches exactly one candidate, and a former name
counts only if it was in use on the filing date. The resolution unit test covers each of these cases. The fetch and the
parser of SEC's name file have not run against the real file yet, so the resolver stops with an error if any corpus
registrant is missing from what it parsed, rather than reporting every mention as unresolvable.

Findings so far, from items 3 and 4: a ticker leads only to the current registrant; reorganised businesses (Broadcom,
Marvell) span several CIKs; and EDGAR shows a registrant's current name. Many counterparties are foreign or private
(Samsung, Foxconn, Huawei, Kingston) and have no SEC registrant to resolve to. They stay in the graph unresolved to a
security, as the plan allows.

**Initial unbiased measurement** (27 November 2026, before resolving the sheet's misses, from the owner's verdicts on all
297 mentions in `labels/resolution_dev.csv`):

| Measure | Result |
| --- | --- |
| Precision: resolved mentions that name the right registrant | 70 of 71 (98.6%; 95% interval 92.4–99.8%); by mention count, 356 of 357 |
| Coverage: mentions that should resolve and do | 70 of 114 (61%; 52–70%) |
| Abstained | 226 of 297: 183 judged right to abstain, 43 that should have resolved |

The one wrong match is "ESG", sent to a small registrant, ESG Inc. The initial score covers `resolve_semis`'s exact-name matching
on the sampled corpus's non-holdout mentions, not the graph loader's prefix matching. It meets the plan's 98% on the point
estimate only: the interval's lower end is 92%, and one more error would put it under 98%.

Coverage is the weak side. The 43 misses, tallied by cause from the resolver's own inputs (read-only):

| Cause | Misses | Examples |
| --- | --- | --- |
| No SEC name matches, even with the state suffix and "Incorporated" removed: aliases, abbreviations, foreign firms | 22 | TSMC, ASML, NXP, Cisco, "Marvell" |
| One candidate would match once the state suffix ("QUALCOMM INC/DE" reads as "qualcomm de") or "Incorporated" is removed | 12 | Qualcomm, Applied Materials, Linear Technology, Synaptics, Cypress |
| An SEC name matches, but its registrant is outside the candidate pool, which holds only today's tickers and the corpus | 8 | Google (the pre-Alphabet registrant), Dell, Seagate, Ericsson |
| Several candidates | 1 | Broadcom |

The middle rows count names that would match, not matches checked right.

That initial score remains the unbiased baseline. After the misses were investigated and the new resolutions adjudicated,
the current resolver gets 100 of 101 resolved rows right (99.0%) and confirms 100 of 119 resolvable rows (84%). The 26
newly resolved rows and the five dated past registrants are right; SailPoint's 2025 name no longer matches its 2019 mention.
Those figures are a development result, not a new unbiased score. A new sheet is required to measure the improved resolver.

**Company master** (`linkgraph/store/master.py`): one entity per business, with each registrant's CIK dated from its first to
its last 10-K, today's ticker, and its EDGAR name. Dated former names come in once `resolve_semis --fetch` has saved the
submission histories, and counterparties the owner judged right in `resolution_dev.csv` join as aliases. Lookups respect
dates: Avago's, Broadcom Ltd's and Broadcom Inc.'s CIKs each resolve to the one Broadcom entity within their own years, and
to nothing between them.

## 8. Temporal prototype

`linkgraph/store/temporal.py` is a standard-library SQLite prototype of the bitemporal store. Documents and assertions are
written once: the database refuses any update or delete. Status, last confirmation, evidence count and exposure are computed
at query time from assertions whose document was available by the cutoff. **13 of 13 tests pass** (`tests/test_temporal.py`):

- The plan's example gives its four answers: active (December 2022), last confirmed January 2023 (December 2023), stale but
  not ended (December 2024), and ended June 2023 (April 2025).
- One test for each update rule: originals never change, corrections and terminations are new assertions, silence does not
  end a link, conflicting claims are all kept, and later evidence is never visible.
- Derived values are point-in-time, and ten confirmations stay one relationship.

**Availability times.** EDGAR's `acceptanceDateTime` ends in Z, and it is real UTC. Read as UTC, it gives all 69 filing dates
of the corpus under SEC's 5:30 p.m. ET rule; read as Eastern time, only 14. `available_at` is acceptance plus 30 minutes of
assumed latency, and entry is the next market open after it. The store records whether each document's availability time
was observed (`availability_observed`). Times rebuilt from acceptance are to be stored as not observed; nothing loads the
corpus into the store yet. Exchange holidays wait for the CRSP
trading calendar.

**Loaded with the corpus** (`linkgraph/store/load.py`; `SCHEMA.md` gives the schema and rules as built). The 3,194 links
become 1,649 relationships from 69 filings: customer and supplier links as `supplies_to`, subsidiaries as `owns` (1,883
since the rival and partner rules added `competes_with` and `partners_with`). Every
document's times are stored as reconstructed. A proposed link is stored as a proposal, which never reads as active. Each
assertion keeps its raw names, method, original status and position in its filing, and position decides order within one
filing. `linkgraph/store/export.py` writes a Gephi (GEXF) view of the graph at any cutoff, with communities from Leiden when
`igraph` and `leidenalg` are installed (`linkgraph/requirements-communities.txt`), else from Louvain in plain Python
(`store/communities.py`); the community counts below and in Phase 1's all-years table are Louvain's (`SCHEMA.md` gives
Leiden's beside them):

| Cutoff | Nodes | Customer and supplier edges | Active | Stale | Ended | Communities |
| --- | --- | --- | --- | --- | --- | --- |
| 1 January 2015 | 103 | 117 | 116 | 0 | 1 | 10 |
| 1 January 2020 | 161 | 201 | 116 | 84 | 1 | 11 |
| 1 January 2025 | 177 | 227 | 73 | 153 | 1 | 10 |

Counts as rebuilt on 27 November 2026, with the current rules and dated names (Phase 1, below). Most stale edges come from
sampling filings five years apart: a link not repeated in the next sampled 10-K goes stale. The all-years fetch (Phase 1,
below) fills the gaps. Counterparties other than the corpus businesses are still name nodes until entity resolution (item 7).

## 9. Graph coverage

From the 647 supply-link candidates the current rules find over all 69 filings (`corpus_links --summary`). They are unverified: they include false
positives and miss names the rules cannot read, so the counts are rough in both directions until item 6 measures them.

| Diagnostic | Result |
| --- | --- |
| Filings with at least one customer or supplier link | 61 of 69 (88%) |
| Median distinct counterparties per filing | 4 |
| Isolated filings | 11.6% (KLA's transposed tables and Qualcomm's anonymous rows no longer give junk links) |
| By period | 2014: 18 of 21 linked; 2019: 19 of 21; 2024: 15 of 18 |
| Links with a quantified exposure | 42% |
| Subsidiaries listed in EX-21 | 2,547 |
| Links between two businesses of the corpus | 12, for example Ichor and Ultra Clean to Lam and Applied Materials, Micron to Intel and Applied Materials, and NVIDIA to Amkor and Micron |

The links are dense around a few large counterparties (Apple, Samsung, Foxconn, TSMC, Intel, Avnet), and many of those are
foreign or private. **Not yet measured:** how many linked firms are tradable US stocks. That needs resolution (item 7) and the
CRSP link (item 1). A 23-business corpus links mostly outward. The 200 to 500 firm pilot universe is what makes neighbours
also members.

## 10. Extraction economics

Measured on the 69 filings (`corpus_links --summary`). LLM costs are estimates from token counts at about four characters a
token, with assumed output lengths, at the prices `llm/model.py` holds (read from the providers' pages on 14 and 15 November
2026, not yet checked against a bill). Each request is costed alone, since Haiku bills long prompts at a higher rate.

| Design | Per filing | 4,000 filings, Haiku 5.5 | 4,000 filings, Sonnet 5.5 |
| --- | --- | --- | --- |
| Rules | 0.05 s of rules, 0.8 s with parsing; no fee | $0 | $0 |
| LLM on the whole filing, in 8,000-token pieces | about 77,000 input tokens | about $37 | about $740 |
| LLM on keyword-filtered passages, one request each | about 34,000 input tokens | about $29 | about $590 |
| Hybrid: rules, then the model on about 22 unsettled passages, 15 to a request | about 5,600 input tokens | about $9 | about $180 |

The filtered design sends the fixed prompt with every passage, which is about half its input; the hybrid pays it once per
batch and reads a tenth as many passages.
The plan's illustration was about $120 for 4,000 documents. That fits between the two models, so **cost is not a constraint at
the pilot's scale**. **Not yet measured:** cost per verified link, which needs precision from the labels (item 6).

## 11. Research specification

Drafted in `RESEARCH.md`, **not frozen**. It proposes:

- the primary E5 against E2 test, on the mean monthly incremental rank IC, one-sided with Newey–West errors
- a market- and industry-adjusted 20-day target with monthly formation, and the controls
- a train, Phase 2 test and Phase 3 test split of 2014–2020, 2021–2023 and 2024–2025
- the stopping rules, and the bounded GNN experiment

Fields that needed WRDS are marked, among them the universe per month and the power figure; they now need free sources. It freezes on the owner's sign-off
after item 1.

## 12. Feasibility decision

**Proceed to Phase 1 for semiconductors, which needs no market data (owner's decision: graph first, decide later). Phase 2
waits for a survivorship-free price source, or runs as an exploratory test with its bias stated.** The decision is the owner's. The
evidence row by row:

| Gate 0 requires | Evidence | Verdict |
| --- | --- | --- |
| Suitable data is actually accessible | No WRDS or terminal access. Free sources cover factors, industries, identities and fundamentals, but not delisted prices | **Not met** for Phase 2 as planned; not needed for Phase 1 |
| Enough usable relationship disclosures exist | Every 10-K parses; at least 41 of 69 name a major customer; 24 of 26 registrants name one in some year; 57 of 69 subsidiary lists have 10 or more entities | **Met** |
| Accuracy looks achievable at reasonable cost | Rules alone on the first holdout: 64% precision and 60% recall of customers and suppliers (99% and 96% on the development rows they were tuned on). On the fresh holdout, unseen firms scored once with the rules frozen: 64% precision and 69% recall (52% and 56% weighted); EX-21 counts within 6%. With gpt-6-luna (reasoning off) on the fresh holdout: hybrid 58% and 88%, model alone 45% and 92%, rules with the semantic check 93% and 65%; all three runs on all three sheets cost $0.066. A hybrid costs about $9 per 4,000 filings at these prices | **Not met**: no arm reaches both 90% and 75%, and the pre-registered check on the hybrid's output failed (75% precision, 87% recall) |
| Historical identities resolve reliably | Initial unbiased result: 70 of 71 resolved mentions right (98.6%) and 70 of 114 resolvable mentions found (61%). After adjudicating improvements: 100 of 101 right (99.0%) and 100 of 119 confirmed (84%); registrant chains and name changes are dated | **Met on the development point estimate**, not independently established: the improved resolver needs a new sheet |
| Critical point-in-time tests pass | 13 of 13, including the plan's example and every update rule | **Met** |
| Enough tradable relationships to justify expanding | 86% of filings linked, median 3 counterparties; tradable share not yet known | **Partly met**: needs items 1 and 7 |
| The project fits the available budget | Owner's budget (27 November 2026): $0 wherever possible, $10 at most, data subscriptions included. Rules are free; the hybrid on Haiku 5.5 costs about $9 per 4,000 filings; this round's model arms are capped at $9 (`--budget 1`, nine runs) and should cost cents; a model on every passage ($30–740) does not fit, and neither does a paid price source | **Met** for Phase 1 with rules or the hybrid on Haiku-class models. Phase 2 must use free price data, so it runs as an exploratory test with its survivorship bias stated |
| A credible experiment is possible with the data available | Specification drafted; power depends on linked stocks per month | **Open**: a price source and an E2 benchmark without premium data, then sign-off |

Nothing found so far says the project cannot work, but extraction accuracy is the open risk. On unseen filings the rules
alone reach 64% precision and 60–69% recall, short of the plan's 90% and 75%; the fresh holdout confirms it with rules no one
tuned on it. The graph can proceed now, but its links must not be treated as verified until a model arm scores at the plan's
targets on the fresh holdout. Improved rules can no longer be tested on it without bias: only its frozen predictions are an
unbiased rules score. That is Phase 1's first task. The signal test needs a decision on prices first: without premium data, choose the price source for Phase 2
before it starts.

### Checks and known limits

- **No behaviour change:** the output baseline compares identical on every filing of the original corpus
  (`tests.output_baseline compare`), so none of the Phase 0 work changed parsing, search, tables or citations.
- **Footnote marks in tables:** the table reader used to append a mark to a cell's end even when the filing puts it before
  the text, so 20 table lines in the semiconductor corpus failed the quote check, among them one Applied Materials 2014
  subsidiary. A mark before the text now stays before it. No identity scheme or digest changed: cell identities hash
  positions, not text. On the original corpus one cell moved, in one Sherwin-Williams table, and the output baseline was
  re-recorded after that difference was checked (the old one is kept beside it). Every link in the corpus now passes its
  quote check. Marks in the middle of a cell's text still go to its end.
- **Known extraction faults seen only in holdout filings**, held while the rules were frozen for the fresh holdout (the
  hybrid's code tag includes the rules) and now open to fix: a table's year header read as a
  firm, a short form in quotes kept in a name (`Apple Inc. ("Apple")`), "Customer/licensee (x)" rows, a name cut at
  "Sdn. Bhd.", and "China-based".

### Phase 1, started

- **All years, fetched** (27 November 2026, by the owner's runbook run): every original 10-K and 10-KT of 2009–2025 for the
  26 core registrants and the 27 prototype registrants, 741 filings pinned in `semis_all_manifest.json`, the 69 sampled ones
  reused. The prototype survey checked every identifier: all 27 resolve, with IDT under EDGAR's current name, Renesas
  Electronics America, after Renesas bought it in 2019.
- **All years, initially extracted**: 34,106 candidate links, every one passing its quote check. They give
  6,592 customer and supplier links and 22,679 subsidiaries. 641 of 741 filings (86.5%) have a customer or supplier link,
  with a median of 4 counterparties a filing. The hybrid would route about 25 passages a filing. This build is archived as
  `semis_all_links_original.json`; the corrected 34,498-link build below is now the default.
- **Initial all-years graph**: 6,288 relationships, rebuilt with dated names and the registrants' saved SEC histories.
  This build is archived as `graph/semis_all_original.sqlite`; the corrected graph below is now `graph/semis_all.sqlite`.

  | Cutoff | Nodes | Customer and supplier edges | Active | Stale | Ended | Communities |
  | --- | --- | --- | --- | --- | --- | --- |
  | 1 January 2015 | 450 | 646 | 267 | 375 | 4 | 17 |
  | 1 January 2020 | 621 | 891 | 220 | 664 | 5 | 19 |
  | 1 January 2025 | 704 | 1,023 | 159 | 857 | 5 | 16 |

  Two edges in 2020 and 2025 are conflicted (asserted and denied), so the status columns sum to two fewer. Rivals and
  partners, exported on request (`--include-prose-roles`), take the 2025 view to 1,046 nodes and 1,724 edges.
- **What the stale edges are** (`python3 -m linkgraph.annotation.stale_links`). Most edges are stale even with every year
  present: a link no 10-K repeats within 15 months. Reading each of the 1,043 customer and supplier pairs (one business and
  one counterparty it names) through the business's own run of 10-Ks:

  | After the pair's last assertion | Pairs |
  | --- | --- |
  | Nothing: asserted in the business's latest 10-K | 133 |
  | Nothing: the business stopped filing (acquired, merged) | 60 |
  | Later 10-Ks name the same firm under another spelling, which resolution would merge | 66 |
  | Later 10-Ks are silent on it, but name the counterparty somewhere in the next one | 372 |
  | Later 10-Ks are silent on it, and the next one does not name it at all | 412 |

  So at least 412 of the 784 silent pairs (53%) are real silence: the next filing does not mention the firm at all. At most
  372 could be links the rules stopped reading. That is an upper bound: a whole-word hit on a short or common name
  ("Intel", "ON", "Canada") counts as named, and only 9 of the 372 come back in that filing as a rival or partner. 235 of
  the 784 were seen in one 10-K only, where extraction noise is likeliest. Links do come back: 85 pairs have a gap, a 10-K
  between two assertions that does not assert the link, and in 158 of their 242 gap years the counterparty is still named
  in the filing, which points to rules missing a link that was there. So "stale" mixes real lapses with recall misses, with
  real silence the larger part. The fresh holdout measures the rules' recall directly.
- **Names dated for matching.** A counterparty now matches a corpus business only on a name that held on the mentioning
  filing's date (`SCHEMA.md`, Node identity). Links had carried EDGAR's current names, undated, which gave two faults:
  - The 122 ambiguous mentions were all one name, `Broadcom`, matching both Broadcom Corp. and the Avago–Broadcom chain.
    By date, 92 now go to Broadcom and 23 to Broadcom Corp., and 7 from the 2016 handover stay a name node. No mention is
    ambiguous now. One of the 7 is MaxLinear's February 2016 "Broadcom Ltd", inside Broadcom Corp.'s 456-day tail: a
    match is now dropped when a US legal form meets a business that only ever had foreign ones, or the reverse. It moves
    that one mention and nothing else. Capping the tail at the next holder's start, as first planned, could not work:
    Broadcom Ltd's first 10-K comes after the tail ends.
  - IDT's filings carry EDGAR's current name, Renesas Electronics America, so 88 mentions of Renesas, a rival, resolved to
    IDT. The 38 after IDT's last 10-K stopped first. Since the owner's `runbook resolve` run (27 November 2026) saved the
    corpus registrants' own SEC histories, the other 50 do too ("Renesas" 33, "Renesas Electronics Corporation" 17): the
    name Renesas Electronics America dates from after IDT's last 10-K, so it never counts. Measured against the graph
    before that run (`graph/semis_all_before_fetch.sqlite`), 94 mentions moved:
    - all 26 mentions of "Integrated Device Technology" now reach IDT, under its former name;
    - 9 of "Cree" reach Wolfspeed. Broadcom's December 2021 "Cree" comes after the rename to Wolfspeed and stays a name
      node, and 2 are Cree's own filings naming itself, now skipped as self-links;
    - no outside "Nanometrics" reaches Onto. The one outside mention, FormFactor's February 2020, comes after Nanometrics
      became Onto, and the other 3 are Onto's own filings naming itself;
    - 4 mentions of "Broadcom" from April to December 2018 became name nodes. SEC dates the name Broadcom Ltd to April
      2018, and Broadcom Inc. counts only from its first 10-K that December. That costs recall, not precision.
  - The resolution sheet was written again by the same run: 33 rows gained their registrant name, none now lacks one,
    and 71 of 297 mentions resolve. "ARM Holdings" no longer resolves: its only SEC candidate is today's Arm Holdings
    plc, listed in 2023, whose name was not in use when the mention was filed.
  - 26 mentions of firms after they stopped filing (Altera, Microsemi, Linear, Xilinx, SanDisk) now stay name nodes, as the
    plan's abstain-rather-than-force rule asks. Most refer to the acquirer's unit or the past acquisition.
  - `DIODES INC /DEL/` kept "del" in its name; 4 mentions of Diodes Incorporated now reach Diodes.
  - Not a resolution fault: Texas Instruments' segment "Analog" is extracted as a customer (4 links) and matches Analog
    Devices. It is left for the rules, now unfrozen (see the closed fresh holdout below).
- **The fresh holdout, drawn:** `labels/relations_fresh.csv`, 113 rows from 26 of the prototype registrants and 96 of their
  filings, drawn after the rules were frozen (the hash is saved beside it), with nobody having read it. No rule has seen
  these firms. The development and first holdout sheets can never draw from them, and the corpus pass marks their filings as
  held out.
- **The fresh holdout, scored once** (27 November 2026): the owner labelled all 113 rows, and the rules frozen before
  labelling (`labels/predictions_rules_fresh.json`, rules hash f6994cc8c231) were scored with `compare_arms`. This is the
  first rules score on firms no rule had seen, from a sheet no one read while the rules were changed. The owner labelled
  every row by hand, with no rule or model output in view.

  | Named customers and suppliers | Precision | Recall |
  | --- | --- | --- |
  | All, unweighted | 64% (57/89; 95% interval 54–73%) | 69% (57/83; 58–78%) |
  | All, weighted by stratum pool | 52% | 56% |
  | Passages naming a customer by rule (`rule_named`) | 85% (34/40) | 81% (34/42) |
  | Customer tables | 76% (16/21) | 100% (16/16) |
  | Passages where the rules find a candidate that the sheet's original filters did not draw (`rules_v2`): customers | 38% (5/13) | 33% (5/15) |
  | The same: suppliers | 13% (2/15) | 22% (2/9) |

  Status is right on 88% of matched links (50/57), exposure on 69% (37/54). EX-21 line counts fall within 6% of the
  labels, and subsidiaries read within 12%. The rival and partner rules made no prediction on the 113 rows and found none of
  the 11 rivals and partners labelled, so their recall is 0 of 11 and their precision is unmeasured. This is a miss by the
  rules, not the scoring: a rival sentence passed through the same runner yields its competitors.

  What it says: the two holdouts agree on precision (64% each, unweighted) and do not differ detectably on recall (60%
  then, 69% now, inside the fresh interval), though their firms and strata differ. Weighted, the first holdout gave 44% and
  13%. In the plain customer sentences and the customer tables, recall reaches the plan's 75% (81% and 100%), but precision
  does not reach 90% (85% and 76%). The losses are in suppliers and the passages only the newer rules pick out, where most
  predictions are false, and in rivals and partners, which the rules do not reach. The intervals treat links as
  independent, but links cluster within passages, so the true uncertainty is wider than ten points. The rules alone do not
  meet the plan's 90% and 75%. The model arms, already tagged for this sheet, are scored on it when step 5 runs. Until they
  have, the rules stay frozen: a rule fix would change the hybrid's tag and leave no unbiased hybrid run here. The frozen
  rules row and model runs under the recorded tags are the sheet's only unbiased figures. Testing improved rules without
  bias needs a new draw.
- **The model arms, run once** (27 November 2026, `runbook models --model gpt-6-luna --budget 1`; files in
  `labels/runs/`, report in `labels/runs/compare_arms.md`). The model is OpenAI's gpt-6-luna at its Standard rates,
  with reasoning off: on Chat Completions it takes function tools only with `reasoning_effort` "none". All nine runs cost
  $0.066. On the fresh holdout every run carries the code tags recorded before labelling, so all are unbiased.

  | Fresh holdout, named customers and suppliers | Precision | Recall | Weighted precision | Weighted recall | Status |
  | --- | --- | --- | --- | --- | --- |
  | Rules, frozen | 64% (57/89; 54–73%) | 69% (57/83; 58–78%) | 52% | 56% | 88% (50/57) |
  | Hybrid: rules, then the model on unsettled passages | 58% (73/126; 49–66%) | 88% (73/83; 79–93%) | 37% | 83% | 86% (63/73) |
  | Model alone on every passage | 45% (76/168; 38–53%) | 92% (76/83; 84–96%) | 6% | 91% | 84% (64/76) |
  | Rules, then the semantic check on each claim | 93% (54/58; 84–97%) | 65% (54/83; 54–74%) | 91% | 54% | 65% (35/54) |

  No arm meets both 90% and 75%. The model finds what the rules miss, at the cost of many false links; the model alone
  is unusable outside the passages the rules pick out (6% weighted precision). The semantic check is the opposite: it kept
  54 of the rules' 57 true links (95%) and 4 of their 32 false ones (12.5%), but it lowers status accuracy on every sheet
  (fresh 88% to 65%, development 91% to 79%, first holdout 100% to 88%). It keeps a claim it judges `wrong_status` with
  its own corrected status (`verify.py`), and those corrections are mostly wrong. On the development sheet it is harsher,
  keeping 107 of 127 true links (84%).

  Conditions: Luna ran with reasoning off, so these are not its best. The development sheet's hybrid run lost one
  request and its check lost 2 claims, so those two rows understate recall slightly. On the first holdout only the plain
  model row is unbiased; the rules and everything built on them were scored there before.

- **Rules fixed after the fresh holdout closed** (branch `feat/phase-1-rule-fixes`). Every fix came from the development
  sheet, the first holdout, or unlabelled rule output on filings of firms outside the fresh holdout; nothing on the fresh
  holdout was read or scored. Each fix has synthetic tests, the development sheet loses no true link (127 of 128 right,
  127 of 134 found, exposure 124 of 124, as before), and the slow-pattern check flags only the known pattern.
  - *Recall:* rival lists with a kind of firm before them ("compete with contract foundries, such as ...", "companies such
    as") and a business segment's own rivals ("QCT's competitors include"; only a short all-capital code counts, so
    another firm's rivals give nothing); customer tables with firms under year columns, read by their cells, with any
    unsplittable row sending the table to the model as before; "and" after a legal form starting the next firm; "revenues
    from" firms with a legal form; "our existing customer, X"; joint ventures with several parties; "we invested in X, a
    joint venture"; agreements to acquire, however worded.
  - *Precision:* no supplier from securities, shares, stakes, facilities or businesses bought, or from asset, stock and
    share purchase agreements; no customer or supplier from a sentence about a person; process technologies (SOI, SiGe)
    and more countries (Belarus, Canada, Malaysia) are not firms; "revenue from Data Center accounted for 52%" no longer
    gives a customer "Center"; "devices that include X" names a product, not a customer; a list stops at a sentence break.
  - *Checked on the corpus* (eight passes, the last with the final rules; 326 filings: those outside both holdouts plus the
    first holdout's firms, read long ago; the fresh holdout's firms excluded). Against the original rules, counting links
    whose firm, by `same_firm`, is new or gone in that filing, so renames do not count and a firm repeated in one filing
    counts each time: 273 rival, 116 customer, 45 supplier and 24 partner links new; 30 customer and 64 supplier links
    gone; no status changed; three exposures changed, Lam's 2009 Samsung share rightly (19%, from that year's sentence),
    HTC's wrongly (the 26% it shares with Samsung), and one harmless duplicate. Every link gone in the first holdout's
    firms was read, and a sample elsewhere: all junk (auction-rate securities from UBS, executives' former employers,
    share purchases from Powerchip and Qimonda, J-Devices' acquisitions, "Ultrabook", "SOI", "RoHS", fragments such as
    "Inc. To", "TC" and "G Electronics"). The new links read are real (Nvidia's substrate and memory suppliers, Lam's and
    KLA's rivals, Qualcomm's customers OPPO, Xiaomi and HTC, acquisitions such as Mellanox, NXP and Veoneer). The passes
    caught six faults of the fixes themselves, each fixed and tested before the last pass: Broadcom Corp.'s 27 customers
    dropped, Xilinx's foundry list dropped ("He Jian" read as a pronoun), second firms after "and" dropped, respective
    shares mispaired after a list ending in ", Inc.", a fragment "Ltd. James J", and HTC skipped. The segment rule fires
    only on Qualcomm's QCT (185 rivals), and the table reader finds only KLA's real customers (Intel, Samsung, TSMC,
    Micron).
  - *Left wrong:* Avago's 2014 "definitive agreement for Intel to acquire" gives a partner LSI; Intel's "supply from IMFT"
    gives Micron a supplier; HTC carries a share it splits with Samsung; newly found customers whose share stands nearer
    another firm (Samsung and Hon Hai beside Apple) carry none; a firm named only as "revenues from HTC constituted ..."
    is not read, like a product line. (Statuses by year followed; see the next item.)
  - *Not evidence:* the first holdout's gains (57 of 57 right and 57 of 60 found, against 45 of 49 and 45 of 60) are on
    a sheet the rules were corrected against. The improved rules are measured only on a new draw of unseen firms.
- **Statuses by year** (branch `feat/phase-1-status-by-year`). ANNOTATION.md labels a link `past` when "it gives a figure
  only for an earlier year". The rules now know each filing's fiscal year, from its period of report (that date's year, or
  the year before for a period ending in the first week of January); this agrees with the filing's own
  `dei:DocumentFiscalYearFocus` on 226 of the 228 inline-XBRL filings, and the two that differ tag a year two before their
  period. A customer or supplier link whose share is given only for an earlier year is `past`; the years are those the
  share pairing already finds, kept inside the share's semicolon clause, so "...Apple constituted more than 10%; and in
  fiscal 2011, revenues from HTC ..." leaves Apple current. A link with no share, or a share with no year, keeps the
  sentence's status. For one firm, any present-state claim beats a past one, then the stronger exposure decides; this keeps
  one link per firm without letting a historical share hide a current mention.
  - *Read sheets:* development statuses 124 of 127 right, from 116, with none lost and exposure 124 of 124 (Cisco,
    Samsung, Huawei, Jabil and the three Cypress links now `past`; Intel and HP stay `current` because the passage separately
    says the issuer has sales to them); the first holdout is unchanged at 57 of 57.
    The three left are out of scope for this rule: Huawei is `unclear`, and Varian and Novellus are `terminated`.
  - *Corpus* (the 326 filings as before, against the last accepted pass): 138 links turn from `current` to `past` and
    nothing else changes, no firm gone or new and no exposure changed. A sample read is right, and none turns on a year
    used as an agreement's name. In nine filings every link with a share turns `past`; each reports only earlier years
    there ("In 2015, Apple Inc. accounted for approximately 11 percent" in Texas Instruments' fiscal 2016 10-K), so none
    points to a wrong fiscal year.
  - *Graph treatment, decided:* customer tables keep their own status. The graph keeps `past` as historical evidence, but
    it does not refresh the link's last confirmation, supply its derived exposure, reactivate an ended link or conflict
    with a present negation. A link supported only by past disclosures is stale immediately. `stale_links` likewise does
    not count past claims as sightings. The all-years graph needs rebuilding before its active and stale counts reflect
    these changes.
- **The fresh holdout is closed** (owner's decision, 27 November 2026). No second model, such as Claude Haiku 5.5 with
  reasoning, is run on it, and the rules unfreeze. Six arms have now been scored there, so nothing more run on it counts
  as unbiased; its frozen rules row and the model runs under the recorded tags keep their figures. Any improved
  extraction method, rules or model, is measured on a new draw of firms no one has labelled.
- **Improved-rules provisional check, pre-registered before running** (27 November 2026). Make one diagnostic exception
  to the closed-sheet rule: run the rules at SHA-256
  `43a7666fdbd1e6ca87457c194445d670550dba4ad807a87fd01bd7aa49379a92` once on the used fresh sheet, save the immutable
  predictions as `runs/relations_fresh/rules_improved_code-43a7666fdbd.json`, and mark the arm as chosen after scoring.
  This is not an unbiased result. The pass rule is unweighted precision at least 90%, recall at least 75%, and status
  accuracy at least the frozen rules' 88% (50/57); all must hold. Whatever the result, do not score another rules revision
  on this sheet before a new draw.
  - *Result, failed* (run once, 27 November 2026; the committed pre-registration is `8b56c22`): precision 69% (61/88)
    and recall 73% (61/83) miss their bars; status 97% (59/61) clears either reading of 88%. Against the frozen rules
    (57/89, 57/83, 50/57), the improved rules find four more links, with five fewer false links (27 from 32) and nine more statuses
    right. Most false links are in the `rules_v2` frame (8 of 13 customers and 11 of 13 suppliers wrong) and in tables
    (5 of 21). This score is provisional and is not a Gate 0 figure.
- **Third rules round and resolution** (branch `feat/phase-1-rule-and-resolution-fixes`, 27 November 2026). Tuned on
  the development sheet; the first holdout was a no-regression check only, and nothing was run on the fresh sheet. None of
  these figures is unbiased: the new draw measures them.
  - *Slow pattern* (step 5): the share-subject pattern restarted at every name of a long list, so it was quadratic. It now
    consumes a list that no share follows in one step, which is exact, since a match from a later name would also extend
    one from the first. Predictions on both used sheets are byte-identical before and after, and so are its matches on all
    132,908 sentence variants of the sampled corpus. `KNOWN_SLOW` is empty, and the speed check finds no slow pattern.
  - *Name faults* (step 6): a sentence no longer ends before a legal form, so "Sdn. Bhd." and "Pte. Ltd." names stay
    whole; a leading "-based" descriptor is dropped; a quoted short form is stripped from table cells; a bare or unspaced
    "Customer/licensee" row is anonymous. Business segments are dropped by a short list of words the development filings
    show (Analog, Embedded Processing, "Item 1. Business"), since nothing in such a sentence tells a segment from a
    customer; a segment outside the list is still read as a firm. No sheet score moved. On all years of the development
    filings, 10 filings changed, each for the better on reading.
  - *Share pairing* (step 7): a figure belongs to the whole subject of its share verb, read back from the verb, not only to
    the names the patterns matched. A supply chain ("Hon Hai …, its affiliates and other suppliers to Apple Inc.") is one
    owner. A figure several firms share is none of theirs: their exposure is blank, following ANNOTATION.md, Groups, and
    dev row r053; its year still dates the link. A bare 10% threshold holds for each firm of
    the subject unless the sentence says together, collectively, combined or aggregate, and figures listed against the
    years after them are the group's ("A and B accounted for 15% and 12% in 2022 and 2021" now reads as shared). These
    three readings are now explicit in ANNOTATION.md. Dev is unchanged; the first holdout gains two exposures, from the
    Qualcomm text that was the known example. On 345 corpus filings outside the fresh holdout, 54 links change and no firm
    is new or gone. Left wrong: firms the patterns never match ("revenues from HTC constituted …"), Qualcomm 2020's
    "combined" OPPO and vivo, and per-year pairs of figures.
  - *Third-party deals and supply* (step 8): an acquirer named before "to acquire" is the party, so "a definitive
    agreement for Intel to acquire LSI's Axxia business" gives Avago no partner. For the supply patterns that do not say
    who takes the supply, a passive agent, else a possessive on the supply, else the nearest subject in the clause decides,
    and no subject means the issuer; "Intel notified us of its election to receive supply from IMFT" gives Micron no
    supplier. Neither case is on a sheet, so no score moved. On 345 corpus filings, 15 passage links are gone, none new,
    all read and all wrong. Left: counterparties to an agreement the issuer signed stay proposed partners even where a third
    party is the acquirer.
  - *Resolution coverage* (step 9): SEC names are compared without their state of incorporation, "Incorporated" or a
    dotted legal form, keeping "/ADR"; an ADR-only filer is not treated as the foreign issuer in either resolver. A name holds
    only over its own dates, and a registrant with no ticker today has no name past its last annual report plus 456 days.
    A small dated alias table (16 entries, each citing its source on the development sheet or its ticker) covers
    abbreviations. The 26 newly resolved rows are all judged right. Altera, Atmel, IDT, Microsemi and Cavium are also right:
    each saved history shows that registrant reporting under the mentioned name on the mention date, so treating them
    differently from Xilinx and Maxim would add survivorship bias. Past-registrant matching is therefore on by default,
    with `--no-past-registrants` available for comparison. Confirmed coverage is 100/119 (84%), from 101 right verdicts
    less SailPoint's 2025 name, which no longer matches a 2019 mention; one resolved match is wrong.
  - *All-years graph, rebuilt and promoted* (step 10). Two corpus passes over all 741 filings were written beside the kept ones:
    `semis_all_links_decisions.json` (the decisions on past claims only) and `semis_all_links_fixed.json` (with steps 5
    to 8), loaded into `graph/semis_all_decisions.sqlite` and `graph/semis_all_fixed.sqlite`, with Gephi views
    `graph/semis_all_fixed_<cutoff>.gexf`. The decisions alone turn 18 `past` links `current` and change nothing else. The
    rule fixes take links from 34,506 to 34,498: 43 firm-and-role pairs gone and 42 new. Outside the fresh holdout's firms,
    all 31 pairs gone and 15 new were read with their quotes, and all are right: the third-party links (ATIC, LSI, IMFT,
    Micron, GE, MeiYa), Texas Instruments' segments, Lam's "Business", Amkor's "Bhd" and the quoted-form and cut duplicates
    in Qorvo's tables are gone, and Ichor's and NVIDIA's suppliers are whole. One cut name is left: Qorvo 2020's table
    still gives "Ltd. and affiliates" beside Huawei. On pairs kept, two statuses flip from `current` to `past`, both right
    (Intel 2017's HPE, in a share given for 2015; NVIDIA 2021's Dell, for fiscal 2020), and 38 exposures change: 16
    shared figures become blank and 20 gain a figure, as in step 7. Changes in the fresh holdout's firms were not
    reviewed, but the listing showed their pair names (FormFactor's competitors after a "Pte. Ltd." name; IDT's
    "Stock-based compensation" gone) and two quotes were read (Diodes's Yong Xiang and Cavium's Xpliant, both third-party
    deals now dropped). The fresh sheet is closed, so no score depends on this. Supply edges by status:

    | Cutoff | Old graph, current code | Decisions only | All fixes |
    | --- | --- | --- | --- |
    | 2015-01-01 | 646: 267 active, 375 stale | 624: 244 active, 378 stale | 620: 243 active, 375 stale |
    | 2020-01-01 | 891: 220 active, 664 stale | 856: 205 active, 647 stale | 846: 204 active, 638 stale |
    | 2025-01-01 | 1,023: 159 active, 857 stale | 981: 160 active, 817 stale | 970: 159 active, 807 stale |

    The fixed links, database and three standard Gephi views now use the canonical `semis_all_links.json` and
    `graph/semis_all*` names that the runbook already targets. The previous canonical build is archived under `original`;
    the old prose export is archived because no fixed prose view was built. This promoted artifact predates the step 9
    resolution and `/ADR` decisions; the next `runbook resolve` rebuild will apply those identity changes. `stale_links`
    on the fixed graph: 977 pairs,
    731 silent, of which 355 are named again in the issuer's next 10-K (10
    of them there as a rival or partner) and 376 are not. So about half the silent links are the rules missing a later
    mention, not a lapse; that is the next recall target.
- **Pre-registered follow-up: the semantic check on the hybrid's output** (written and committed before it is run).
  - *Why it is not unbiased:* it was chosen after four arms (rules, hybrid, model alone, rules with the check) had been
    scored on the fresh holdout, because their results suggest the combination. Its fresh score is therefore
    provisional, and only a new draw can confirm it.
  - *What runs:* `verify` with `--predictions` set to each sheet's hybrid run above, gpt-6-luna, reasoning off,
    `--budget 1`, on all three sheets, under the code tags already recorded (`verify` code-ec04f5aff621). Nothing else
    is changed or added, and no other combination is tried on the fresh holdout.
  - *Pass rule, decided now:* on the fresh holdout, unweighted precision at least 90%, unweighted recall at least 75%,
    and status accuracy no worse than the hybrid's 86% (63/73). All three must hold. The weighted figures and the other
    two sheets are reported but do not decide.
  - *What a pass means:* a provisional candidate for Phase 1's extraction method, to be confirmed on a new draw. A fail
    leaves Gate 0's accuracy row not met.
  - *Result (27 November 2026): fail.* On the fresh holdout the check kept 96 of the hybrid's 126 claims. Of the claims
    it judged, it dropped no true link (72 of 72 kept) but kept 24 of 52 false ones (46%, against 12.5% of the rules'
    false links); one true and one false claim got no verdict. Precision 75.0% (72/96; 95%
    interval 65–83%), recall 86.7% (72/83; 78–92%), status 72.2% (52/72); weighted 50% and 83%. Precision and status miss
    their thresholds, so the rule fails on two of its three conditions. Two claims got no valid verdict after two runs
    and are dropped; kept with the hybrid's own status they would give 74.5%, 88.0% and 72.6%, so the verdict does not
    depend on them. A likely cause, not a tested one: by a simpler match than the scorer's, 16 of 20 kept false links are
    the model's own, not the rules', and the same model checking them finds them plausible. The projection from the
    rules' output did not allow for that. The run appears in `labels/runs/compare_arms.md` marked "chosen after
    scoring" (`labels/relations_fresh_post_hoc.json`), so the report never shows it as unbiased.
- **Resolution sheet, regenerated:** subsidiaries are now left off, being the issuer's own entities, so it holds 297
  mentions of customers, suppliers, rivals and partners, 72 of them resolved to one registrant. The submission histories
  were fetched for the earlier, longer list, so some new matches show no registrant name yet: run `runbook resolve`
  before judging, which fetches again and writes the sheet afresh.
- **Extraction after the holdout:** exposure is read per firm, the latest period and its own base (agreement on matched
  development links rose from 66% to 100%, in-sample), and new rules read rivals ("we compete with", "our competitors
  include") and partners (joint ventures, alliances, proposed mergers) where the issuer is a party. No labelled
  development row has a named rival or partner, so their precision is measured only on the fresh holdout.
- **Fixed on the way:**
  - A routing pattern for all-capital names could split a run of capitals in exponentially many ways. It hung the all-years
    pass for an hour on one filing. It is rewritten, and the corpus pass now skips and reports a filing that runs over
    5 minutes, so a rerun retries it.
  - Two fetches run at once had collided on the same temporary files. A fetch and the runbook now each hold a lock.
  - The quote checker read only the sampled manifest; it now reads the all-years one too.
  - The fresh holdout's one unbiased rules score is protected: the rules' predictions on it were saved before labelling,
    and `score_relations --save` now refuses to overwrite a saved run. `compare_arms` shows the frozen row on the fresh
    sheet, and `score_relations` on that sheet names the frozen file once `rules.py` has changed. Model runs are named
    by model and code tag, so a later run never overwrites one made before labelling, and the fresh sheet's tags are
    recorded in `labels/relations_fresh_arm_tags.json`.
  - A check for slow patterns, `python3 -m linkgraph.extract.pattern_speed` (and `tests/test_pattern_speed.py`), runs every
    extraction pattern over adversarial text in a worker it kills after 5 seconds, and reports exponential backtracking or
    time growing far faster than the text. It catches the pattern that hung the pass. Among the 88 current patterns it finds
    one: the customer and role patterns' shared name span is quadratic on long comma lists of capitalised names (0.08 s on
    2,000 characters, so seconds on a very long list, not hours). It is recorded as known and left while `rules.py` is
    frozen; the test fails on any new slow pattern. `runbook sec` runs the check before the corpus pass and lists any slow
    pattern among its warnings, without stopping.
- **Runbook:** `python3 -m linkgraph.annotation.runbook sec resolve models` runs the owner's commands in order, checks each
  result, and stops at the first failure with what to fix.

### What the owner does next

1. Done: the 167 development rows and the 103 first-holdout rows are labelled and scored.
2. Done: the SEC fetches, by the runbook.
3. Done: `runbook resolve` fetched the histories and rebuilt the graph, and the owner judged all 297 mentions of the
   resolution sheet. The initial unbiased result was 98.6% precision and 61% coverage; after adjudicating the resolver
   improvements, the development result is 99.0% precision and 84% confirmed coverage (item 7).
4. Done: the 113 rows of the fresh holdout are labelled, and the frozen rules are scored on them (Phase 1, above).
5. Done: the model arms ran with gpt-6-luna, and the pre-registered follow-up failed on the fresh holdout (Phase 1,
   above). On the development sheet it gives 80% precision (105/131), 78% recall (105/134) and 78% status, consistent
   with the fail; 5 claims there got no verdict in three runs, the same ones each time, so the file is scored as it
   stands. On the first holdout it gives 69% precision (53/77), 88% recall (53/60) and 85% status, with 4 claims
   unverdicted; that row is not unbiased either, since the hybrid embeds rules changed after that sheet was scored. All
   three sheets miss 90% precision, so the fail is not a quirk of the fresh sample. The original instructions follow.
   With a model id and key: `runbook models --model openrouter:<model id> --price-as claude-haiku-5-5 --budget 1`, then read
   `labels/runs/compare_arms.md`. It runs the three arms on all three sheets, the fresh holdout included (up to nine times
   the budget). The arms read only the rows' text, so they can run before the fresh sheet is labelled. Their scores on it
   appear once it is. The rules' predictions on the fresh sheet were frozen before any row was labelled
   (`labels/predictions_rules_fresh.json`, under the rules hash it was drawn with). The comparison shows them as
   "rules, frozen" beside the live rules. While `rules.py` is unchanged the two rows agree, and both are the unbiased
   score. Once it changes, the live row is marked "changed since the freeze", and only the frozen row stays unbiased.
   The model runs are kept the same way. Each run file is named with the model and a tag of the code it depends on
   (`extract/arm_tags.py`): the hybrid's tag covers `hybrid.py` and the rules, so a change to its routing alone counts.
   A rerun on unchanged code completes its own file, as after a budget stop, and a run under changed code is a new file
   beside the old. The tags recorded before labelling (`labels/relations_fresh_arm_tags.json`) mark which fresh-sheet
   runs are unbiased; later ones show as "code changed since the freeze". So step 5 can be rerun after a rule fix
   without losing anything, but each code version costs a new hybrid and semantic-check run against the $10 ceiling.
6. Settled on 28 November 2026 by `PLAN.md`'s third amendment: the project uses no prices of single firms, so none is
   chosen, and Phase 2 tests the graph on the Kenneth French industry returns. There is no E2 benchmark: the comparison of
   extracted with conventional links cannot be made.
7. `RESEARCH.md` is redrafted for that test. It stays a draft until it is signed off. The code's guard closes only 2021 to 2025 until
   then, which is narrower than the redrafted test period; `RESEARCH.md` lists that as open.

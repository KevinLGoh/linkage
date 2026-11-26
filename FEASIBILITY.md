# Phase 0 feasibility

Started 27 November 2026 · KG

This file records the Phase 0 measurements and findings that [`PLAN.md`](PLAN.md) asks for. Each section below is one item of
the Phase 0 checklist and names the Gate 0 row it feeds. Gate 0 tests feasibility, not completion: a section is done when it
holds a measurement, not when its task is finished.

Status: **measured**, **in progress**, **not started**, or **needs a decision** (an input only the project owner can give).

| # | Checklist item | Gate 0 row | Status |
| --- | --- | --- | --- |
| 1 | Confirm market data access | Suitable data is actually accessible | In progress (WRDS) |
| 2 | Confirm the conventional relationship benchmark | Research method defined | In progress (follows item 1) |
| 3 | Select initial companies | Enough usable relationship disclosures exist | Measured |
| 4 | Collect historical filings | Enough usable relationship disclosures exist | Measured (rules-only first pass) |
| 5 | Annotate evaluation examples | Extraction tested | Not started |
| 6 | Benchmark extraction | Extraction tested | Not started (rules first; model chosen later) |
| 7 | Test entity resolution | Historical identities resolve reliably | Not started |
| 8 | Build a temporal prototype | Critical point-in-time tests pass | Not started |
| 9 | Measure graph coverage | Enough tradable relationships to justify expanding | Not started |
| 10 | Measure extraction economics | The project fits the available budget | Not started |
| 11 | Freeze the research specification | Research method defined | Not started |
| 12 | Make the feasibility decision | All | Not started |

## 1. Market data access

Needed: daily returns, delisted and bankrupt firms, historical ticker and identifier maps, splits and dividends, and volumes.
The plan says to check university WRDS access (CRSP, Compustat, I/B/E/S) before paying a vendor.

Access route: WRDS through the university (owner, 27 November 2026). Still to confirm, by query rather than by
subscription list: CRSP daily stock file with delisting returns, CRSP–Compustat link history, Compustat Customer Segments,
and the earliest usable date of each.

## 2. Conventional relationship benchmark

E2 needs conventionally identified customer-supplier links. Candidates are Compustat Customer Segments (through WRDS), a
commercial supply chain dataset, or a narrower rule-extracted benchmark. The choice follows item 1.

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

## 5 to 12

Not started. Each section is written when its work begins.

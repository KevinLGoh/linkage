# U8 validation and freeze

Date: 2026-11-05. Written before the release checks were built or any fresh filing was fetched. Results are added below once measured, and nothing above the results heading changes after that.

## The question

Is this fit to freeze as version 1 of the document foundation? Everything so far was built and tuned on the same 44 filings, so the release has to face filings nothing has touched, and inputs built to break it.

## The checks

The plan's seven classes, plus table shape, which U7B showed that presence checks cannot see.

| Class | What it asks | How |
|---|---|---|
| Completeness | Is every piece of text accounted for? | Conservation and coverage invariants |
| Ordering | Is source order kept? | Order invariants |
| Exclusion | Do tables stay out of prose? | Figure-rich tables per `tables/parser.py`, against prose |
| Provenance | Does every passage map back to its source? | Byte spans re-read from the document |
| Round trip | Does search lead to exact text? | Through the real tools, on every filing: search, read, compare |
| Determinism | Same filing, same output? | Repeat runs, a simulated new fetch, and Python 3.10 to 3.14 |
| Robustness | Does it survive hostile input? | Planted cases for each kind the plan lists, and seeded mutation of real filings |
| Table shape | Do tables read correctly, not just contain the text? | Every row as wide as its labels, and no spanning echoes or merged values |

## Fresh filings

12 filings from issuers not in the corpus, fetched by the project owner and run once. No rule, setting or label is chosen on them. They carry no accuracy labels, since three holdouts already measured the rulesets, so this tests the invariants, tools and shape on new input. **It does not measure accuracy again.**

## Marks

**On the corpus and on fresh filings:**

| Check | Mark |
|---|---|
| Invariant problems, in `documents/blocks/` and `documents/passages/` | 0 |
| Search results that read back as different text | 0 |
| Uncaught exceptions from any tool on any filing | 0 |
| Passage IDs or digests changed by a simulated new fetch | 0 |
| Digests differing across Python 3.10 to 3.14 | 0 |
| Table passages that do not resolve | At most 2% |
| Tables whose rows are not as wide as their labels | 0 |

**Robustness:**

| Check | Mark |
|---|---|
| Planted cases behaving as stated | All |
| Uncaught exceptions under mutation, other than `LinkgraphError` | 0 |
| Invariant problems under mutation | 0 |

A failure on fresh filings is recorded. It is fixed only by a new ruleset and tested on other filings, never in place, and it may mean no freeze yet.

## What the freeze contains

A release record pins the rulesets, the search method, the dense model, the tool list and schema, and a hash of every product source file. A test then fails on any unrecorded change. The project owner decides whether to accept the release and creates the tag.

## Results

**The canonical layers held up on everything, and one robustness mark is missed. The section map is weaker on fresh filings than the holdouts suggested.** Whether to freeze on this is the project owner's decision. My recommendation is below.

### Fresh filings

12 filings from new issuers, run once: Coca-Cola, P&G, MetLife, American Tower, Duke, Schlumberger, Oracle, Visa, Acme United, GE (2010), Parker-Hannifin (with an EX-13) and SAP. My first EX-13 issuers had no such filing, so I replaced that slot before anything ran.

| Check | Corpus, 44 filings | Fresh, 12 filings | Mark |
|---|---:|---:|---:|
| Passages | 61,857 | 17,628 | |
| Invariant problems | 0 | 0 | 0 |
| Search results read back as different text | 0 of 4,026 | 0 of 1,138 | 0 |
| Uncaught exceptions | 0 | 0 | 0 |
| IDs or digests changed by a new fetch | 0 | 0 | 0 |
| Digests differing across Python 3.10 to 3.14 | 0 | 0 | 0 |
| Table passages unresolved | 0 of 4,646 | 0 of 1,477 | At most 2% |
| Rows not as wide as their labels | 0 of 58,425 | 0 of 17,765 | 0 |
| Table rows matching `lxml` | 0.993 | 0.9985 | Not a release mark |
| Inline XBRL tags found in the rows | 0.996 | 1.000 | Not a release mark |

### Robustness

| Check | Result | Mark |
|---|---|---|
| Planted cases of each kind the plan lists | All behave as stated | All |
| Uncaught exceptions under mutation, on 1,560 documents | 0 | 0 |
| Invariant problems under mutation | **Missed.** 41 of 1,500 synthetic mutants have blocks out of order | 0 |

**The missed mark is a real defect.** When table markup is damaged, content after the table can come out before it. No text is lost and spans stay right, but order no longer follows the document. It has appeared in none of the 56 real filings. A fix needs a new ruleset, which would change every passage ID, so it is recorded instead, and the tools now add a note wherever it occurs.

The round-trip check also failed on 27 mutants. In those I inspected, this is the checker's own limit, since its tag pattern strips text such as `<=r>` that the parser rightly kept. A test now requires a literal `<` to explain any such failure.

### What the invariants could not see

The fresh run carries no accuracy labels, so I looked at the section map myself, by section size and by the start of each discussion section. This is not a measurement, but 2 of the 11 filings with section rules are clearly wrong in a major section.

| Filing | What happens | Effect |
|---|---|---|
| Parker-Hannifin | Item labels run straight into prose, as in `ITEM 1. Business. Parker-Hannifin Corporation is`, and this form is not recognised | No Item 1, 7 or 8, and 117,000 characters of annual report sit under `exhibit_other` |
| American Tower | Item 8 says `See Item 15(a)`, the statements follow the signatures, and the pointer resolved to the wrong place | Item 8 holds 5,767 characters, and 168,000 sit under `signatures` |

The other nine look right. Holdout figures of 0.958 for section starts and 0.975 for placement, on `narrative_v2`, should therefore not be read as the rate on new filings: run-in labels are a form those holdouts did not surface. All the text is there and searchable in both cases, so a wrong section misleads only a reader who trusts the map. **The tools now say when an expected section is missing or the signatures are unusually long.** That note came after this run and fires on 7 of the 56 filings. I read why for the two above, and did not check the other five.

### Recommendation

**Accept as v1, with the limits below stated.** What the release promises holds on new filings: exact text, stable identity, provenance, and determinism. Its weakness is interpretive: the section map and table labels are readings of the filing, and both can be wrong. Fixing the section map needs `narrative_v4`, which changes every passage ID, invalidates the recorded labels, and needs its own fresh holdout, so it is better as the next release than as a delay to this one.

The other reasonable choice is to fix run-in labels first, if most of the filings you care about are older or use an EX-13.

### Known limits of this release

**Section map**
- Item labels that run into prose are not recognised (new in U8).
- A resolved Item 8 is unreliable, including when statements follow the signatures.
- "Items 1 and 2" is not read as a label, and index-only filings get few sections.
- A 20-F gets no sections.
- Heading precision is about 80%, and `heading_path` can be stale.
- A page break can split a sentence across two passages.

**Page furniture** (found after release, 2026-11-06)
- Repeated text beside a page break can be dropped. A line of at most 160 characters that occurs four or more times is treated as a running header or footer wherever one of its copies sits within three blocks of a page break. Real content is lost this way. Item 14 of Apple's 2026 10-K comes out empty and typed `content` instead of `pointer`, because its one sentence also stands under Items 11 to 13 and a page ends after it. Where a company prints its name above each financial statement and also at the top of every page, the statement titles are dropped with the headers.
- Measured on ten filings not seen before: 34 of 389 labelled copies of repeated content were dropped (8.7%), in lines such as subheadings repeated in each segment and company names on statement titles.
- A fix was tried and not released. `unstructured_v4` requires most of a line's copies to sit at a page break. Its holdout missed: 28 of 389 copies were still dropped, against a pass mark of 0.95 kept. The rule decides per line of text, so it cannot keep some copies of a line and drop others.

**Tables**
- Column labels can be wrong for part of a table. `mid_table_headings` points at many such cases, not all, and `filing.verify_citations` cannot catch a wrong period.
- Tables are not searched.
- Scale can be missing, and a stated scale far above a table is not found.

**Search**
- BM25 is weak when a query does not use the filing's words: paraphrase Recall@10 is 0.24.
- Dense search is much better there, but it is optional, needs about 1.4 GB, has not been compared across platforms, and has not had a clean install. Its download command ran only with files already cached.

**Agents**
- Evaluated on 18 questions and 7 filings, by AI agents with no human reader. The questions were chosen so their answers were reachable.
- Fact signs are XBRL's, and concept suggestions can be irrelevant.

**Live SEC**
- Each new tool has run against SEC on one filing, and the bytes probably came from the cache. Stability across a fresh response is shown only by simulation.

**Not reviewed**
- Fact extraction still records raw hashes, and its `evidence_id` changes between fetches. `fact_id` is the stable identifier.
- The real-filings test still compares raw hashes for other SEC responses.

**Malformed input**
- Damaged table markup can put blocks out of order, and the tools report it.

### After acceptance

The release test fails on any change to a product file, a ruleset, the search methods, the tools or the schema. A later change must be recorded on purpose, with the release script.

### Changes after acceptance

**2026-11-07: three small changes, and the record made again on purpose.** All three came from testing the release by hand. The rulesets, the search methods and the list of tools are unchanged, and no block or passage ID changes.

| Change | Files | Why |
|---|---|---|
| The record no longer lists files under `.claude/` | The release script | `.claude/worktrees/` holds other checkouts of this repository. The first record listed 60 of their files as product files, so adding a worktree there failed the release test. The record now has 46 files, all from this checkout. |
| `--help` says that `--ticker` or `--cik` is required | The CLI | Every command that names a filer needs one of the two, and the help showed both as optional. Words only: the check stays in the tool layer, so the CLI gains no logic. |
| `filing.read_table` returns `scale_exceptions` | `tables/reader.py`, `filing.py`, the tool schema | A caption such as "($ in millions, except per share data)" gave one multiplier for the whole table and nothing to say the per-share row is outside it. The parser already knew, and the facts extraction step already normalised such rows correctly; the reader dropped it. The field is `["per_share"]`, `["shares"]`, both, or empty. One sentence in the tool's description names it. |

What this does and does not cover:

- **The table audit is unaffected.** It digests every table read in the corpus, and the new field is not part of that digest, so the recorded audit still reproduces.
- **The agent evaluations were not run again.** The U7B evaluation used the earlier description of `filing.read_table`, one sentence shorter. Whether agents use the new field has not been measured.
- **Checked on one real filing.** In Apple's Item 8, 3 of 38 tables carry an exception, including the statement of operations, whose caption excepts both share counts and per-share amounts.

**2026-11-24: the table audit measured again.** The table parser changed between 2026-11-20 and 2026-11-23, and the record was made again with each change. The table rows above are left as they were measured. Measured again:

| Check | Corpus, 44 filings | Fresh, 12 filings |
|---|---:|---:|
| Table passages unresolved | 0 of 4,646 | 0 of 1,477 |
| Rows not as wide as their labels | 0 | 0 |
| Table rows matching `lxml` | 0.994 | 0.9987 |
| Inline XBRL tags found in the rows | 0.996 | 1.000 |

The row widths were checked on `filing.read_table`'s parser output directly, not through the release checks, which run the fresh filings only once. The fresh column is no longer a test on unseen filings for the table parser, because I read those filings' tables while making the changes. `U7B_TABLES.md` gives the rest. Its column-year check now tests 3,999 more cells, and 349 of them are wrong labels in 15 tables. These are tables that had no column labels before, and now give an earlier block the first block's date.

**2026-11-24: `filing.read_table` returns `label_blocks`.** A list of where the column labels change partway down a table, and the labels from that row on. With it, 312 of those 349 figures have the right label, and 37 cannot be judged. `column_labels` and `rows` are unchanged on every table passage, and the tool's description says how to use the field. The web app passes the field on to the agent. The agent evaluations were not run again.

**2026-11-24: a title over column names is part of the header.** A lone line above a table's column names, with only empty rows above it, was not taken as part of the header unless a row of periods followed. 41 table passages get new column labels, 39 of which had none, among them Bank of America's preferred stock summary, where amounts per share could be read as millions. One cost: Costco's 11 counts of warehouses, withheld before, now take their caption's scale of millions. The record was made again. Measured again: table rows matching `lxml` 0.9937 on the corpus and 0.9987 on the fresh filings, Inline XBRL tags found 0.996 and 1.000, and no table passage unresolved. `U7B_TABLES.md` gives the rest. The agent evaluations were not run again.

**2026-11-24: a note mark set apart does not end the header.** "repurchased (1)" in a row of column names was read as holding a figure, so the header ended above it. 6 more table passages get column labels, among them Wells Fargo's share repurchases and Bank of America's fair value inputs. The record was made again. `U7B_TABLES.md` gives the rest. The agent evaluations were not run again.

**2026-11-24: a count of things is not money.** A figure named "Number of …" for anything but shares no longer takes a money caption's scale: Travelers' reported claims and Realty Income's properties were read as millions and thousands. The record was made again; the table audit's digest is unchanged, since column labels and rows are. `U7B_TABLES.md` gives the rest.

**2026-11-24: five more changes, and the record made again.** The table audit's digests and the output pins are unchanged by all five.

| Change | Files | What changes |
|---|---|---|
| A row whose label names percent as its unit is read as percentages | `tables/parser.py` | 27 untagged figures of ExxonMobil, SAP and Hormel, each to the right value. `U7B_TABLES.md` gives the rest. |
| A table inside a cell takes the caption of the table around it | `tables/parser.py`, `tables/reader.py` | Nothing in the corpus, which has no such table. Tested on hand-written tables only. |
| `ix:continuation` chains are followed and `ix:exclude` is left out of a fact's text | `xbrl/facts.py` | On the Inline route only, which is used when SEC's extracted instance is not: 2,274 non-numeric facts, 2,228 now whole where they were cut short and 46 without page numbers and running heads. No figure changes. |
| The ticker file is parsed once while its bytes are unchanged | `sources/sec/filings.py`, `sources/sec/transport.py` | A ticker lookup takes about 0.7 ms instead of 6.7 ms. The file is still read and checked on every lookup. |
| Dense vectors not used for `LINKGRAPH_CACHE_KEEP` are removed | `sources/sec/cache.py`, `search/dense.py` | As the response cache is pruned, at most once a day. Not run on the real search path here, which needs numpy. |

The agent evaluations were not run again.

**2026-11-24: three more scale fixes, and the record made again.** A row's own scale written without "in" and a row in times, a caption that names sales or square footage as what it scales, and the inputs to a fair value no longer take a money caption's scale. With the reader blind to the tags, the tagged figures it gets wrong fall from 1,213 to 1,027, and none is made worse. The table audit's digest changed only because three tables now give their caption's subject in their scale; its counts are unchanged. The output pins are unchanged. `U7B_TABLES.md` gives the rest. The agent evaluations were not run again.

**2026-11-25: six more unit fixes, and the record made again.** A row label's own scale, a column of rates signed on its first figure, a lone note mark in a column of its own, a scale under one column's name, a cell of several figures, and advisors under an "except employees" caption. With the reader blind to the tags, the tagged figures it gets wrong fall from 1,027 to 840, and none is made worse. The table audit's digests changed, as the scales of some views did. Three whole-output pins were made again, the tables of Apple's 10-K, Microsoft's 10-Q and TSMC's 20-F, each of which holds a note mark, a buyback count or a cell of several figures that these fixes change; no spot-checked cell changed. `U7B_TABLES.md` gives the rest. The agent evaluations were not run again.

**2026-11-25: five more, and the record made again.** A per-share heading past its share count, labels that say headcount or count, ratios not named as ratios, more note marks, and columns outside a narrow caption. With the reader blind to the tags, the tagged figures it gets wrong fall from 840 to 611, and none is made worse. What `filing.read_table` returns is unchanged, and so are the table audit's digests. One whole-output pin was made again, the tables of Mexco's 10-K/A, whose six legend marks are now text; no spot-checked cell changed. `U7B_TABLES.md` gives the rest. The agent evaluations were not run again.

**2026-11-25: `filing.read_table` returns `columns_outside_scale`, and four more table fixes.** The new field lists the columns a caption over the others does not reach, where the parser judged them to be in another unit; its description is one sentence, and the tool schema and the golden requests were made again. Allocations signed on their first figure, headings of counts, ratios named by their heading and note marks set wider than their figures are the others. With the reader blind to the tags, the tagged figures it gets wrong fall from 611 to 567, and none is made worse. The table audit's digests and the output pins are unchanged. `U7B_TABLES.md` gives the rest. The agent evaluations were not run again.

**2026-11-25: three more percentages, and the record made again.** A "% of" heading under any caption, a margin, ratio or rate signed on its block's first figure, and a column that shares out a whole. 217 figures that were millions or withheld are percentages; with the reader blind to the tags, 39 tagged figures move from withheld to right and none is made worse. The table audit's digests and the output pins are unchanged. `U7B_TABLES.md` gives the rest. The agent evaluations were not run again.

**2026-11-25: two more, and the record made again.** A line followed by its own parts in a column that shares out a whole, and a change column whose figures are their rows' changes. 418 untagged figures that were millions or withheld are percentages; no tagged figure moves. The table audit's digests and the output pins are unchanged. `U7B_TABLES.md` gives the rest. The agent evaluations were not run again.

**2026-11-25: the parts of a change, and changes in points, and the record made again.** 132 figures of Johnson & Johnson's operations and currency change are percentages, and 86 others are percentages or are withheld as changes in points or basis points. No tagged figure moves. The table audit's digests and the output pins are unchanged. `U7B_TABLES.md` gives the rest. The agent evaluations were not run again.

**2026-11-25: figures set in two cells, and change columns in stacked blocks, and the record made again.** Negatives set as "(36" and ")" are read as one figure by the change-column rules, and "(4" and ")%" as a percentage everywhere; Capital One's lower blocks under their own "Change" heading are read under their own labels. 159 untagged figures change, 148 of them to percentages; with the reader blind to the tags, 4 tagged figures move from unread to right and none is made worse. The table audit's digests are unchanged; the output pins of two filings were made again. `U7B_TABLES.md` gives the rest. The agent evaluations were not run again.

**2026-11-25: rates under "except as noted", and a weak basis-point reading, and the record made again.** A caption that excepts what is noted now lets a margin, ratio or rate signed on its block's first figure be read as a percentage, unless the block marks a figure in times; and a change of amounts is no longer withheld as basis points on the strength of figures to one place where another pair agrees with it as a percentage. 70 figures that were millions or withheld are percentages; with the reader blind to the tags, 24 tagged figures move from withheld to right and none is made worse. The table audit's digests and the output pins are unchanged. `U7B_TABLES.md` gives the rest. The agent evaluations were not run again.

**2026-11-26: figures in times, and yields that sign a block, and the record made again.** A figure marked "x" is a ratio, with no scale or currency, and a row named for a yield, rate or return carries a block of percentages on. 62 untagged figures that were millions or withheld are now ratios or percentages; no tagged figure moves. The table audit's digests and the output pins are unchanged. `U7B_TABLES.md` gives the rest. The agent evaluations were not run again.

**2026-11-26: two loose ends explained, and a guard on changes signed further down.** The 2,066 cells the table audit lost were rows taken into the header, and no figure was lost from any passage; the labels that became sentences are header words. A change in a column signed only further down that is also its row's difference is withheld. No figure in the corpus changes, and the record was made again. `U7B_TABLES.md` gives the rest. The agent evaluations were not run again.

**2026-11-26: the 567 broken down, a money figure tagged in hundredths, and a header row set off to the left, and the record made again.** Of the tagged figures the reader gets wrong with the tags hidden, the tags put 524 right; the other 43, BP's pence and cents per share, were a hundred times too large and are now right. Capital One's 2024 and 2023 columns in six tables no longer say "Change". No other figure moves. The table audit's digests and the output pins are unchanged. `U7B_TABLES.md` gives the rest. The agent evaluations were not run again.

**2026-11-26: counts judged on their own headings, a tag that multiplies a count, and a percentage beside its amount, and the record made again.** With the reader blind to the tags, the tagged figures it gets wrong fall from 567 to 348. With the tags, MetLife's 10 counts of claims tagged in millions, which were 221 billion and the like, are withheld and flagged; nothing else changes. The table audit's digests and the output pins are unchanged. `U7B_TABLES.md` gives the rest. The agent evaluations were not run again.

**2026-11-26: figures set across a spacer, multiples, percentages by their pairs, rows, names and assumptions, and a fall to nothing, and the record made again.** With the reader blind to the tags, the tagged figures it gets wrong fall from 348 to 245, and none is made worse. With the tags, 2,731 negatives in older filings that were text are now figures, 21 ratios are multiples where they were millions or withheld, and 170 figures are percentages where they were millions or withheld. The table audit's digests are unchanged. `U7B_TABLES.md` gives the rest. The agent evaluations were not run again.

**2026-11-26: a holdout for units, and ratios by their heading or caption, and the record made again.** A holdout of 13 fresh filings is pinned, its sealed half unread. Under a heading or caption that names ratios, 224 figures that were millions or withheld are percentages, 25 that were millions are withheld as ratios of unknown unit, and 92 already withheld are marked so; with the reader blind to the tags, tagged figures it gets wrong fall from 295 to 267 on the corpus and the unsealed filings, and none is made worse. No tagged figure changes with the tags, and the table audit's digests are unchanged. One output pin moved, Travelers' tables, whose "Underwriting expense ratio | 28.5" between a signed loss ratio and combined ratio is now 28.5% where it was withheld; it was pinned again. `U7B_TABLES.md` gives the rest. The agent evaluations were not run again.

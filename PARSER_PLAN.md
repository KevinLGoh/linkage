# Parser replacement plan

Draft 2 of 28 November 2026, for a full replacement. Section 0 gives the state of the work: the old parser has been removed and everything reads the new pipeline. This plan binds the architecture document "SEC filing parser: architecture and implementation plan" (called "the architecture" below) to this repository. It does not repeat the architecture; it says what each part means here, what the evidence on disk supports, and in what order to do the work.

Draft 1 kept the existing block parser as the source index. The owner chose to replace everything, tokenizer included, so this draft does.

## 0. Status: the old parser is removed

On 28 November 2026 the owner said to remove the old parser completely. `linkgraph/documents/`, `linkgraph/tables/` and
`linkgraph/xbrl/` are deleted, with the old section join, the tools that compared old with new, and their tests. Commit
`d58f762` is the last that holds them. Sections 1 to 14 below are the plan as it stood before; where they say "to do" or
"while both exist", this section says what happened. Nothing here is committed yet.

**What reads a filing now**

| Step | Module |
| --- | --- |
| Bytes to blocks, cells, anchors | `parsing/` (`source_index_v2`; first built as `source_index_v1`), and `parsing/text_index.py` for a plain-text document |
| Blocks to passages and the narrative | `parsing/passages.py` (`passages_v1`), `parsing/document.py` |
| Sections, table rows, facts from edgartools | `structured/section_join.py` (`section_join_v3`), `structured/tables.py`, `structured/table_view.py`, `structured/facts.py` |
| One document or filing end to end | `pipeline.py` |
| Fetching a filing and its exhibits | `loading.py`, with the document listing in `sources/sec/documents.py` |
| The tools' entry points | `filing.py`: `load`, `exhibits`, `read_table`, `verify_citations` |

**Run once before the old code went**

| Comparison | Result |
| --- | --- |
| Sections placed on the index against the old rules, the 741 10-Ks | 14,988 sections placed, against 11,774 of the old rules' own (it held a further set only as pointers). Of 11,558 sections both have where the blocks are the same, 11,159 (96.5%) start on the same block, 87 within 3 blocks and 312 further. 200 sections only the old rules had, 98 of them Item 1B. 32 sections edgartools names could not be placed. For one 10-K, Texas Instruments' of 2010, edgartools names no section at all |
| Customers tagged in Inline XBRL, the 241 of the 741 10-Ks that have such tags | The same in all 241: 657 customer members, with the same benchmarks |
| The carried cases for 8-Ks and signatures, 69 tests written for the old section rules, now run on edgartools itself | 23 hold. 46 do not and are kept, marked as expected failures: among them the 8-K numbering before 23 August 2004, items out of order, a signature block with no heading, and titles that now keep the item's label. They were not sorted one by one into real losses and differences of form |
| Links of the 741 filings, old pipeline against new (`python -m linkgraph.benchmarks.parsing.link_report`, on `annotation/semis_all_links_old_parser.json` and `semis_all_links_new_parser.json`, both written for this and untracked) | **Text:** 10,463 links, all the same. **Inline XBRL:** 275, all the same. **EX-21:** 22,679 old and 23,361 new; 21,937 the same (96.7% of the old), 742 lost, 1,424 gained. **Customer tables:** 1,081 old and 1,002 new; 919 the same (85%), 162 lost, 83 gained. The links of 378 filings are the same and those of 363 differ, all of them in tables or EX-21 lists, which is where edgartools' header rows decide what a row is. A link counts as the same when its source, counterparty, role and quote are, with whitespace set aside |
| Passage ids | Maps from `narrative_v3` ids written for all three corpora: `passage_map_semis_all.json`, `passage_map_semis.json`, `passage_map_manifest.json`, at the repository root, untracked. Checked against the new pipeline's own links: for every one of the 10,463 text links and 919 table links that both links files hold, the map takes the old passage id to the new link's |
| The source check | Every link passes it in both files, old and new |

**Decisions since section 2 was written**

- **D11, header rows and the rules.** The owner chose that the rules also read the rows edgartools names headers. Measured on the 302 10-Ks with a customer table, both ways of doing it are worse than reading body rows only: read with the rows, a header line of years makes the rules take the table as set out sideways, and customers named fall from 833 to 384; read each on its own, 20 lost names come back and 117 false ones are added. So the rules read body rows only, and 90 customer names stay lost, 40 of them in rows edgartools names headers. To get those back, the header rows themselves would have to be chosen otherwise.
- **D12, removal.** The owner said to remove the old parser. It was removed once every consumer had moved and the suite passed.

**Capabilities that stopped**

- The project's own section rules: 8-K items before 23 August 2004, items out of order, signatures with no heading, sections read from titles where item labels are missing.
- Following a 10-K item that only points elsewhere into the EX-13. An EX-13's passages are under `exhibit_other`.
- Linking an 8-K's items to its exhibits.
- Reading a plain-text exhibit's table into columns. Its lines are still indexed.
- In `read_table`: scales, currency, a second block of column labels, warnings, and the old rules that took an exhibit table's first row as its labels or carried labels from the table before.
- Facts filed in a separate instance document. Only Inline XBRL is read.
- Byte spans. A place is a range of the document's text stream.
- The output baseline of the old parser (`tests/output_baseline.py`), and every tool that compared old with new.
- In `filing`: the refusal when a document changes between loading a filing and reading one of its tables, since a table is no longer read from the bytes a second time; the line of column labels as a line a quote may be checked against (`extract/tables.py` still gives it to the rules arm's check); and `mid_table_headings`, in whose place `read_table` gives `headings_in_rows`.

**Built after the removal** (28 November 2026, on branch `feat/pipeline-validation`)

| Piece | Module | State |
| --- | --- | --- |
| The forms' items as data | `structured/schema.py` | The item tables of the old rules, carried over. One date only, 23 August 2004 for Form 8-K's numbering, since no other was sourced: an item has no "from" date, so none is called missing for its date |
| Validation (section 7) | `validate.py` (`document_checks_v1`) | A pure function of a document as read, its form and its filing date. Checks of schema, boundaries, ordering, provenance, duplication and completeness, and guards for edgartools: a contents page it did not use, tables it has not, a document it could not read, markup deeper than it reads. The status is a plain rule with no learned threshold |
| Recovery (section 8) | `recover.py` (`section_proposals_v1`) | Proposals only. For each section the validator names, the document's headings are compared by meaning with what the item is about, and the best is proposed or nothing is. A proposal changes no section. The owner ran it over the 741 filings on 28 November 2026 (below); the sandbox this was built in cannot, since it may not read the encoder in `~/.cache/huggingface`. Its two limits are not calibrated |
| A kept reading (phase 6) | `structured/hints_cache.py` | edgartools' reading of a document, as JSON written whole, under a key of the text, the form and the versions. Off unless `LINKGRAPH_HINTS_CACHE=1` |
| Workers (phase 6) | `benchmarks/parsing/workers.py` | One task at a time to each worker, a time limit, and a dead worker costs one task |
| The run report (phase 8) | `benchmarks/parsing/pipeline_report.py` | Reads and checks every document of a manifest; counts by status, finding and placement; lists documents read without edgartools; times each; compares some read three ways |

**The run over the 741 filings and their 725 exhibits** (`annotation/semis_all_pipeline_report.json`, untracked; 6 workers)

- **Time.** The first run, asking edgartools for every document, took 412 seconds; a primary document took a median of 3.2 seconds and at most 7.6. The old parser took about 0.8 (`FEASIBILITY.md:410`). A second run, with edgartools' readings kept, took 76 seconds, a median of 0.58 a document.
- **Primary documents:** 423 accepted, 317 partially resolved, 1 unresolved (Texas Instruments 2010, where no section is placed). Accepted means the checks found nothing, not that the sections are right.
- **What makes a document partly resolved:** in 255, an expected section holds under 500 characters, and for 123 of them that is the only finding. It is nearly always Item 8 (249), which in the five read only says the statements are at Item 15 or at the end of the report. That is the pointer the old rules followed and nothing follows now. In 137, a section placed weakly; in 34, sections out of the form's order; in 29, sections on one block (78 sections); in 13, a section edgartools named that could not be placed; in 13, an expected section missing.
- **It reproduces what was known:** 32 sections unresolved, 266 placed weakly, 228 tables with no partner (60 of them in Maxim 2009), no table at all for Monolithic Power 2016, and blocks out of order in Skyworks 2010.
- **A guard that was wrong at first.** "A contents page edgartools did not use" fired on 22 filings when it counted any five links that find an anchor; in the one read, all 79 were links back to the top. It now asks that the document's links lead to the starts of three placed sections, and fires on none of the 741.
- **Exhibits:** 724 accepted. Maxim's EX-21 of 2009 has no table from edgartools.
- **No document was read without edgartools,** primary or exhibit, which answers what the links file could not.
- **Determinism:** 12 primary documents spread over the manifest were read three ways: in a worker; in one process with edgartools' own cache empty; and again with it warm. The index, sections and tables were the same each time. This guard had never run.
- **Other forms** (the 16 development filings, `annotation/manifest.json`): 7 accepted, 9 partially resolved. The two 10-Qs are accepted with keys such as `part_i_item_2` and `part_ii_item_1a`. The 20-F has 21 sections placed and a note that the schema holds nothing for its form. The amended 10-K is faulted for three expected sections it does not hold, which for an amendment may be no fault.

**Where the validator is used**

- `annotation/corpus_links.py` writes each filing's status, finding counts and reading notes beside its links.
- `loading.py` adds to a loaded filing's notes what the validator found of edgartools' reading: tables it has not, a document it could not read.
- `loading.section_gaps` still has its own copy of the short-section rule, the same three items and 500 characters.

**Stage two of the index** (28 November 2026, on branch `feat/index-stage-two`)

The index is now `source_index_v2`. It is v1 less two rules. Every block id and passage id changed again, since the index
name is part of a block's id. Commit `388d070` is the last where v1 is the index; v1 can still be built by name
(`build_index(..., index="source_index_v1")`), so that ids stored under it can be mapped.

| Rule of v1 | Where it fires, in all 2,079 HTML files | Decision |
| --- | --- | --- |
| The lines of SEC's envelope read as blocks of the document | 1,548 files. Without it, 6,153 envelope lines are no longer blocks and 228 blocks near the top are no longer marked page furniture: the envelope's sequence number had been read as a page number | **Dropped.** The words are SEC's, not the filing's. They are left out with the reason `sec_envelope`, and still counted, so no text goes unaccounted |
| A line is a heading because it opens with "Item 7." or "Note 3" | 120 files, 187 blocks, which become paragraphs or plain text | **Dropped.** Naming items is edgartools' part now. A section still starts on such a line; the line is only no longer of kind heading |
| Printed lines joined into paragraphs, where half a document's lines are preformatted | 10 files, of four filers (TSMC, Boeing, Walmart, Exxon); none in the 741 filings. Without it, 1,401 paragraphs become 7,711 single lines | **Kept, as a general rule.** It fires on a property of the document, in several filers' filings, and without it sentences are cut across blocks |
| A row of prose under a table's figures read as a footnote, not as part of the table | 345 files, 1,404 blocks. Without it about 165,000 characters of footnote prose leave the passages and sit only in table text | **Kept, as a general rule.** It is what keeps a table's notes readable and searchable as text |

**Measured on 20 filings spread over the 741, with their exhibits** (the owner set about 20 as the size of a test run, and 100 as the most):

- With every rule on, each index has the digest in the run report and each filing's links are those of the saved links file, so the switch itself changed nothing.
- With the two dropped rules off together: 11 filings change; 44 envelope lines stop being blocks, 6 blocks stop being page furniture, 1 heading becomes a paragraph; 34 passages change, none of them one that a stored assertion or a sheet row names; no section moves; no table join changes; **no link is lost or gained.**
- With the note rule off, which was kept: 3,187 characters of prose leave the passages and no link changes in these 20.
- The 69 carried cases for 8-Ks and signatures stand as before: 23 hold, 46 are expected failures, none changed side.

**Passage ids.** `benchmarks/parsing/passage_map.py` maps a v1 passage to the current passage at the same offsets, and joins a map from older ids on in front. On the 20 filings: 19,486 of 19,519 v1 passages map; the 33 that do not are the envelope's lines; all 84 ids there that a stored assertion or sheet row names map. **The map for a whole corpus has not been written:** the sheets name passages in 270 filings and the store in 710, which is more than a test run. It is one command, reading no edgartools:

    python -m linkgraph.benchmarks.parsing.passage_map --manifest linkgraph/annotation/semis_all_manifest.json --from-map passage_map_semis_all.json --sample 0 --jobs 6 --out passage_map_semis_all_v2.json

Until it is run for a corpus, that corpus's stored ids reach v1 passages only. A rebuilt graph holds current ids, but the sheets do not change with it. The two Gate 1 sheets now have their current ids beside them (below). The three labelled sheets and the stores still name passages by older ids, and `annotation/sheet_reading.py` builds v1 to read any such sheet, so the two v1 rules and `index="source_index_v1"` stay.

**The graph on the new pipeline: tried on 20 filings, not yet rebuilt** (28 November 2026)

The whole chain was run on the 20 filings of the stage-two sample, into a scratch directory: `corpus_links`, `store.load`, `store.export` at the three cutoffs, and `checks.graph_checks --write`. No code of the chain needed a change to run on `source_index_v2`.

- **Links.** 897 links, the same 897 as the same filings give on `source_index_v1` (`semis_all_links_new_parser.json`, same rules hash): every field of every link is equal apart from `narrative_id`. 248 links name a passage, and each v1 id reaches its v2 id through the map; the other 649 are Exhibit 21 and XBRL links, which name none. Two runs on v2 give the same links.
- **Graph.** Loaded with one ingestion time, the v1 and the v2 links give the same 20 documents, 800 relationships and 890 assertions, row for row, apart from `narrative_id` and the hash of the links file. The three exports are the same bytes. The entity and temporal checks give the same report: entity 842 pass, 40 fail, 8 not checked; temporal 228 pass, 662 not checked. The 40 failures are names that are no names (a column header, a footnote number, a region).
- **What a rebuild now stores.** `document_extractions` has a row for each of the 20 documents, recorded at extraction, and `check_outcomes` 890 rows for each check. A second `--write` adds none.
- **Against `graph/semis_all.sqlite`,** which the old parser and an older loader built, for the same 20 filings and by name: 856 assertions the same of 875 old and 890 rebuilt. Every text and XBRL link is the same. One table link is gone, whose "customer" was the label "Percentage of gross accounts receivable". The rest is Exhibit 21: 18 old names and 34 new, the kind of difference already counted over the corpus in the table above. The 34 are 29 different names: 10 are a name now read apart from its jurisdiction; 9 are subsidiaries the old graph lacked (of Entegris, Photronics and Texas Instruments); 9 are header cells and footnote numbers read as names, which the entity check fails; one name is cut short ("Benchmarq Microelectronics Corporation of").
- **A graph of 20 filings is not a part of the whole graph.** 33 assertions sit on a `name:` node where the whole graph has a `business:` node, because the loader takes a registrant's names and their dates from the filings it is given. It is the same on v1 and v2.
- **Time.** 4.2 seconds a filing on a first read and 1.9 with edgartools' readings kept, one process: about 25 to 50 minutes for the 741.

`corpus_links` now writes the index and the passage ruleset into each filing's `extraction` record, and refuses to carry on from a partial file written on another index. The graph itself does not store them (`SCHEMA.md`, Known gaps).

The rebuild of the 741 filings, under new names beside the old files (the export once for each cutoff: 2015-01-01, 2020-01-01, 2025-01-01):

    LINKGRAPH_HINTS_CACHE=1 python -m linkgraph.annotation.corpus_links --manifest semis_all_manifest.json --links semis_all_links_source_index_v2.json
    python -m linkgraph.store.load --db linkgraph/annotation/graph/semis_all_source_index_v2.sqlite --links linkgraph/annotation/semis_all_links_source_index_v2.json --manifest linkgraph/annotation/semis_all_manifest.json
    python -m linkgraph.store.export --db linkgraph/annotation/graph/semis_all_source_index_v2.sqlite --cutoff 2025-01-01 --out linkgraph/annotation/graph/semis_all_source_index_v2_2025-01-01.gexf --no-semantic
    python -m linkgraph.checks.graph_checks --db linkgraph/annotation/graph/semis_all_source_index_v2.sqlite --write

`annotation/runbook.py` is not the way to do it: its names are `semis_all_links.json` and `graph/semis_all.sqlite`, which it writes over. `score_recall.py` and `eval_sheets.py` hold the Gate 1 sheets to `semis_all_links.json` by its hash, so the rebuilt files cannot take those names without ending that freeze. Whether they do is the owner's.

**The Gate 1 sheets under the new parser** (28 November 2026, on branch `feat/gate-1-new-parser-freeze`)

The two unlabelled Gate 1 sheets were drawn by the old parser: `labels/relations_eval.csv` (750 rows of 267 filings) and `labels/relations_recall.csv` (4,451 rows, 6 whole filings). Their rows hold `narrative_v3` ids and the old parser's text, and their freezes hold the rules' predictions on that text and the old pipeline's links. The graph to be judged at Gate 1 is the new parser's. `annotation/sheet_reading.py` reads each row with the new parser and writes, beside each sheet and before any row is labelled, what the new parser reads there and what the rules predict from it. The sheets and their freezes are not changed: their hashes are the same before and after.

- **The freeze still reproduces.** Today's rules give both frozen prediction files byte for byte. The scorers predict from a row's text alone, so a row read with the same text needs nothing new.
- **Prose rows.** All 664 on the evaluation sheet and 4,080 of 4,084 on the recall sheet go to a current passage at the same place with the same text. The other 4 are the first row of four filings: a line of SEC's envelope, which is no longer a passage.
- **Table rows** (built again with edgartools, 58 filings). Evaluation sheet: 35 of 53 read the same; of the 18 that changed, the rules predict the same on 8 and otherwise on 10 (6 lose a name, 3 gain one, 1 swaps one). Recall sheet: 348 of 362 the same; of the 14 that changed, 12 are tables the rules do not read, and one loses a name.
- **Exhibit 21 rows.** All 38 changed in one way: the row is the old text less its first three lines, which were the envelope's. These rows are labelled with a count, and the rules predict nothing from them.
- **The rules' predictions in all:** 570 links on the evaluation sheet against 574 frozen, and 48 against 49 on the recall sheet. No row with the same text is predicted otherwise.
- **The recall filings' links** (`corpus_links` on the 6 filings): 158 against 159 frozen. Text 29 and XBRL 4, all the same; table 19 the same and 1 gone; Exhibit 21 102 the same, 4 gone and 4 new. Each of the 48 links that names a passage is on a sheet row.
- **The labelled development sheet,** tried in a scratch directory: all 157 passage rows the same, the 10 exhibit rows changed as above, and the same score as today.

| File beside the sheet | Holds |
| --- | --- |
| `relations_<name>_reading_source_index_v2.json` | Each row's current passage id, how it was joined, whether its text is the same, and the current text where it changed. For the recall sheet also the new parser's links, each placed on its sheet row |
| `predictions_rules_<name>_source_index_v2.json` | The rules' predictions on each row as now read, under the rules hash of the draw |

**Labelling stopped on 28 November 2026** (`PLAN.md`, second amendment), after these readings were made. Neither sheet will be labelled, so neither will be scored, and Gate 1 no longer has an accuracy target. It keeps two checks. What is known of them on the new parser: no link fails the source check, of 35,101 from the 741 filings on `source_index_v1` and of 897 from 20 filings on `source_index_v2`; and the temporal integrity tests are in the suite, which passes. The graph of the 741 filings on `source_index_v2` was not built, so Gate 1 has not been run on it. The sheets, the readings and the tools are kept as they are. These two commands score a sheet that has labels:

    python -m linkgraph.annotation.sheet_reading linkgraph/annotation/labels/relations_eval.csv --score
    python -m linkgraph.annotation.score_recall --reading linkgraph/annotation/labels/relations_recall_reading_source_index_v2.json

The first gives the rules' score as the new parser reads the rows, on every row and on the rows read the same, beside the frozen score. The second scores the new parser's links against the owner's whole-document labels and says in its heading that it is not the score of the pipeline the sheet was drawn with. Without `--reading`, `score_recall` refuses today: the code tags of `hybrid` and `verify_rules` changed when the files they hash were moved to the new parser (commit `52ca9aa`, seven hours after the draw).

**Limits.**

- The readings were made with the parser as of commit `00bc678`. The files name the index, the passage ruleset, edgartools' version and the rules' hash, but no hash of the table code.
- The evaluation sheet was drawn from the old parser's rows and is weighted by the old pools. A row only the new parser would give could not be drawn, so the new parser's score on this sheet is its score on the old parser's rows.
- Reading the table rows asked edgartools about 58 filings; the other 215 were read by the index alone.
- No model arm has run on either sheet (`labels/runs/` holds no such run), and the tags recorded at the draw can no longer be reproduced. So a hybrid or semantic-check run on these sheets will show as made under changed code, though no row is labelled. With labelling stopped, no such run can be scored either way. `annotation/runbook.py models` would still run the arms on both sheets, because they are in `labels/`, and spend its budget on runs nobody scores.

**Rows whose text changed.** A label describes the text its reader saw, which is the old parser's. For the 32 table rows and 38 exhibit rows whose text changed, a label would not carry over to the new text by itself, so the tool reports those rows apart and decides nothing. With labelling stopped, the question does not arise. The three labelled sheets (`relations_dev`, `relations_holdout`, `relations_fresh`) have no such reading; the fresh holdout is closed and was not read.

**Not done**

- `PLAN.md` still says the opposite of all this. Amending it is the owner's.
- The stores under `annotation/graph/`, the links files and the sheets hold `narrative_v3` ids. None was rebuilt or changed; the maps join them to the new ids, and the two Gate 1 sheets have a reading by the new parser beside them.
- Nothing can score recovery: there are no labelled section starts, and since labelling stopped (`PLAN.md`, second amendment) there will be none. Recovery stays proposals only. The owner's run over the 741 filings (`recovery_run.json`, on `source_index_v1`, 40 minutes with 6 workers) named 466 sections in 292 filings: 41 proposed, 317 abstained, 108 with no description to compare with (items 4, 5, 6, 9, 9B, 9C, 10 to 14, 16 and 1B).
- The limits of `recover.py` are not calibrated and, without labels, will not be. The run shows which one works. 303 of the 317 abstentions score 0.6 or more, so the score limit hardly binds; every abstention is by the margin. Read by their headings alone, not against the filings: about 30 of the 41 proposals name a likely start (an "Item 8" or "Item 7" heading, "Consolidated Financial Statements", "PART IV" for item 15); 10 look wrong or doubtful (a note or a sub-heading inside the item, "Introduction", a risk factor for item 3), and 9 of those 10 have a margin under 0.07. The tenth, a start one heading early, has 0.105. A margin limit near 0.075 would drop 12 proposals, 3 of them likely ones. This is a reading, not a measure, and the limits are unchanged.
- 260 of the 466 are item 8: 149 placed with almost no text under it, 109 placed by an anchor alone. The first is an item 8 that only points to the statements at the end of the filing, which is a pointer to follow, not a start to find. Recovery abstains on 235 of the 260.
- The key of a kept reading names edgartools' version and not the adapter's own code. A change to what the hints hold needs `hints_cache.FORMAT` changed by hand.
- An amended filing is held to the same expected sections as an original.
- Semantic consistency (section 7), the persistent result cache beyond edgartools' hints, and a learned size band are not built.
- Two test helpers do one job, `tests/hints.py` and `tests/hand_hints.py`.

## 1. Summary

1. **Everything that reads a filing is replaced.** `documents/` (blocks, passages, sections, loader), `tables/` and `xbrl/` go: about 11,200 lines, and about 24 of the 84 files under `tests/`. EdgarTools becomes the primary parser for sections, table structure, XBRL facts and filing metadata.
2. **A new source index is still needed, and it must be written.** The architecture requires an index that is independent of EdgarTools (its sections 5 and 18). EdgarTools 6.4.0 cannot be that index: it rewrites the HTML before parsing, keeps no source position on any node, and gives each node a random id on every parse. The new index is an lxml reader of the original bytes. It is not rule-free: EdgarTools does not say which tables are layout, so the index must still turn layout-table rows into lines and tell a data table from a layout one, by general rules carried over from the old parser (section 5).
3. **Byte spans end.** lxml reports only a line number for an element, and the largest filing on disk (12.9 MB) has 8 newlines. The new index locates text by its character offsets in the document's text stream (the tree's text nodes joined in document order), and keeps the element path for display. The architecture allows this ("source offsets or reproducible DOM references"). The source check compares a quote with passage text and table lines, never with the bytes at a span, so it still works. What is lost is the ability to verify a location without the pinned lxml (decision D2).
4. **Quoted text never comes from EdgarTools.** Passage text and table cell text come from the new index reading the original bytes. EdgarTools supplies structure: which blocks form a section, which cells form a row and a header, which element is a fact. Each is mapped to the index and checked there.
5. **Every stored identifier changes.** All block and passage ids, both ruleset names, and the table cell and fact identities. The stores hold 33,814 assertions in `semis_all.sqlite`; all are rebuilt.
6. **Those assertions are the regression oracle, and most of them depend on the new index, not on EdgarTools.** 21,998 of them (65%) come from EX-21 subsidiary lists. On the 725 EX-21 exhibits of the corpus, 80% of the entries are read from text lines, most of them rows of layout tables, and 20% from table rows. That risk is now measured on the built index: on 2,059 of the 2,079 HTML files on disk it gives the old parser's blocks exactly, in kind, text, signals and table shape (1,008,459 blocks in all). The other 20 files differ in signals, a few kinds and, in five, where one block ends and the next begins. In each of the 20 the prose, table and hidden characters total the same under both parsers, so no text is lost or moved between them. The four differences read so far come from tags the filer opened or closed out of order, which libxml2 repairs differently from the old tokenizer; the rest were not read (section 3). Getting there needed three guards against libxml2 dropping content with no error. What remains unmeasured is EdgarTools itself: tables, facts, and sections outside 10-Ks.
7. **There are no acceptance gates (decision D9).** Each part of the old code is compared with its replacement once, as a report, and is then deleted when its consumers have moved. The comparison is kept because the old parser is the only check on the new one: it found every case so far of lxml dropping content.
8. **This rewrites most of today's amendment to `PLAN.md`,** which is frozen. The owner must amend it first (decision D1).

## 2. Decisions needed from the owner

| # | Decision | Default in this plan | Note |
| --- | --- | --- | --- |
| D1 | Amend the frozen `PLAN.md` | Yes, with the wording in section 12 | Blocks everything. The amendment is wider than in draft 1 |
| D2 | How text is located | **Settled on 28 November 2026: no byte spans; positions hold under a pinned lxml.** The vendored tokenizer goes with the rest. As built, a position is a character range in the text stream, with the element path beside it | Read from the owner's answer "Completely replace it" to this question; say so if it meant something else |
| D8 | Phase 1 comparisons of EdgarTools with the current table and XBRL readers | **Settled on 28 November 2026: skipped** ("Continue without measurement") | The stop point before the index is gone. The first evidence on EdgarTools tables and facts now comes from the adapter in Phase 3 |
| D10 | Whose header rows the new table reader shows | **Settled on 28 November 2026: EdgarTools'** | Section 3 has what that changes: subsidiary lists differ in 44% of EX-21 exhibits, and the customers named differ in 70 of the 302 10-Ks that have a customer table, with gains and losses both ways |
| D9 | Acceptance gates before cutover | **Settled on 28 November 2026: dropped** ("No, drop them") | The thresholds, the holdout and the rule that a failing part stays on the old code are gone (section 9). Tests of new code and one comparison of each part with the old parser remain, as reports. This departs from the architecture's own sections 14.5 and 19, which set thresholds before release |
| D3 | Plain-text exhibits (`plaintext_v5`, 665 lines of layout rules) | Index them line by line with exact character offsets; drop the column-reading rules | EdgarTools has no reader for them. All 41 `.txt` files on disk are in `samples/`; no stored assertion comes from one. Affects filings before about 2001 |
| D4 | 8-K item-to-exhibit linking (`loader.py:382-958`, about 577 lines) | Not carried over now. Rewritten as a downstream module after the 8-K cutover, if 8-Ks enter extraction | It is linking, not parsing, and EdgarTools has no equivalent. Until then an 8-K's exhibits load without item links |
| D5 | When to cut over | After the Gate 1 sheets are scored, and before the pipeline freeze | `score_recall.py` joins sheet rows to links by `narrative_id`. Nothing is frozen yet (`research/spec.py:15`, no manifest on disk) |
| D6 | Test tooling | Add Hypothesis as a development dependency. Keep `unittest` style; pytest may run it | The suite has no pytest config |
| D7 | Embedding model for recovery | Reuse the pinned `BAAI/bge-base-en-v1.5` of `search/dense.py` | Installed, pinned by revision, loaded offline. `sentence-transformers` is not installed |

D1 is still the owner's to make: `PLAN.md` is frozen and says the opposite of this work. D5 is a matter of one join, not a gate: `score_recall.py` joins the Gate 1 sheets to links by `narrative_id`. The passage map now covers every sheet row and every stored assertion of the 741-filing corpus (section 3), so the join survives the cutover whenever it happens.

## 3. What the evidence says

Each figure names where it came from. Four things were run for this plan: a probe of lxml on local filings, counts from the stores, a count of how EX-21 exhibits are read, and a comparison of the old block rules on the two trees. Everything else is read from source or from result files already on disk.

**EdgarTools 6.4.0** (read from the installed source, with small offline runs)

- Rewrites the HTML by regex before lxml sees it, including inside attributes. Decodes bytes as UTF-8 with replacement.
- Nodes have no source line, offset or path. Node ids are `uuid4`.
- Two text renderings that disagree: document text rewrites dashes and punctuation spacing; section text from a contents page is built from another tree and does not.
- Table cell text is rewritten (entities, whitespace, break markers). A table keeps only its `id` and classes from the source.
- Inline XBRL facts keep the source element's `id` and a scaled value, not the text displayed.
- Sections from a contents page carry no usable offsets. The real boundary is on a private object, `Document._section_extractor.section_boundaries`, which holds the source anchor id. Section objects have no parent or children.
- Without `ParserConfig(form=...)` the contents-page path does not run, even when the form is detected.
- Silent failures: every detection strategy returns nothing on error; contents-page trees are parsed without `huge_tree`, so text below depth 256 is dropped with no error; an unwritable cache gives fewer sections with no error.
- `_CRUMB_LINE_RE` backtracks exponentially and has no timeout. `structured/edgartools.py:70-88` already makes it atomic.
- The anchor cache is a pickle written non-atomically and read with `pickle.load`, with no lock. A parser object is not safe to share between threads. Reading `.sections` changes live nodes.
- Sections are supported for 10-K, 10-Q, 8-K, 20-F and their amendments, plus some title-based schemas.
- Its table types are financial, metrics, reference, general, contents and exhibit index (`documents/types.py:43`). It has no "layout" type, and no layout decision was found in the package.
- Local entry points exist for all four jobs: `HTMLParser.parse`, `parse_inline_xbrl_set`, `XBRL.from_files`, `FilingSGML.from_text`.

**lxml 6.2.0 with libxml2 2.14.6** (measured for this plan)

- An element exposes `sourceline` and nothing else about position.
- `jpm-20251231.htm`: 12,927,437 bytes, 8 newlines, 140,026 elements. Line numbers locate nothing.
- Element paths from `getpath()` were unique for every element checked and identical on a second parse of the same bytes, on that file and on a 3.3 MB filing of 40,759 lines.
- `benchmarks/parsing/trees.py` already builds an lxml tree from the original bytes for the benchmark, with positions left empty for this reason.
- lxml's own paths do not resolve under a tag with a colon in it: `tree.xpath()` on the path of an `ix:` element raises "Undefined namespace prefix". The index counts its own steps instead.
- libxml2 drops content with no error in three ways found so far. The index guards each, and a fourth check covers ways not yet found:
  1. **Depth.** It stops at about 2,047 levels of nesting, even with `huge_tree`: at 5,000 nested tags both the deep text and a paragraph after it were lost. The index refuses a document deeper than 1,500. The deepest filing read so far nests 27 deep.
  2. **SEC's envelope.** 1,548 of the 2,079 files start with `<DOCUMENT><TYPE>…<TEXT>`. Given that, libxml2 opens its own `<html><body>` and then discards the filing's real `<body>` tag with its attributes, so a size or weight set there is lost: 59 files came out with other signals, and some headings became plain text. The index parses the document inside the envelope on its own and puts the envelope round the tree by hand.
  3. **An early `</html>`.** libxml2 reads nothing after it. Two Photronics 10-Ks close their body and html after the cover page and go on for hundreds of pages: 45 blocks were read where the old parser reads 768 and 834. The index takes the `</body>` and `</html>` end tags out before parsing, which is how a browser treats them.
  4. **The general check.** Every other invariant reads the tree lxml built, so none can see text lxml never read. The index therefore compares the stream's visible characters with those left when the bytes are stripped of comments and tags by pattern, with no parser. The two agree to four decimal places on all 2,079 files, and the cut-short 10-K stood at about 1%. `build_index` refuses a document under 99.9%, so a document read in part never reaches a consumer.
  5. **An envelope in another form.** A document that starts with `<DOCUMENT>` but not in the form the index takes apart is refused, because parsed whole it would lose the body's styles with nothing to show it. None of the 2,079 files is such a document.

**The current parser** (read from source)

- Byte spans come from a vendored copy of the standard library's `html.parser`, the only one of the three tree builders benchmarked here that reports positions.
- `checks/source.py:57-78` compares a quote with passage text, or with the row lines of the table reader. It never reads the bytes at a span. Spans are passed on to callers (`checks/source.py:74`, `questions/collect.py:51`) and used to find a table in the bytes (`filing.py:96`).
- `tables/` is one parser. Its ten modules under `tables/table/` (3,204 lines) are imported only by `tables/parser.py`. Callers use `reader.read_table`, `table_intervals`, `enclosing` and `row_text`.
- `xbrl/` reads the raw bytes itself. Its callers are `filing.verify_citations` (facts by id), `measure_semis.xbrl_customers` (customer members from dimensions) and `structured/compare_facts.py`.
- `extract/subsidiaries.py:68-91` reads an EX-21 two ways, from table rows and from text lines, and keeps the longer list.
- Block text is assembled in `rules.py:218-260`: the text nodes of a run are joined with nothing between them, invisible characters are removed, whitespace runs become one space, and the ends are trimmed (`normalise`, `:122`). A run ends at a `<br>`, at a block element, at a table and at a page break. So an inline element adds no space, and a `<br>` starts a new block.
- A table is a data table when at least two rows have a figure outside the first cell, or at least two rows have three cells, and cells average 200 characters or fewer (`rules.py:389-400`). It becomes one block with empty text. Any other table is layout: a row of one-line cells becomes one line, its cells joined by a space (`:322-330`, `:362`).
- A block's kind (heading, paragraph, list item, footnote, caption, table, page artifact) is decided by rule (`rules.py:486-520`). Kept consumers filter on it: `corpus_links.py:55` and `relations_sheet.py:92` skip headings, `checks/source.py:64-65` treats a table with empty text as a table, and `subsidiaries.py:79` reads headings, text and paragraphs as lines.

**Measurements on disk**

| Measurement | Result | Limits |
| --- | --- | --- |
| Stores under `annotation/graph/` (counted for this plan) | `semis_all.sqlite`: 21,998 `ex21`, 10,460 `text`, 1,081 `table`, 275 `xbrl` assertions | Rule output, not truth. The seven stores differ from each other (`text` 10,147 to 10,465; `table` 998 to 1,084), so none is a fixed baseline |
| How `subsidiaries()` reads the 725 HTML EX-21 exhibits of `semis_all_manifest.json` (run for this plan) | Text lines give the longer list on 563 exhibits (78%), with 19,317 entries; table rows on 162, with 4,951. The 563 hold 16,864 blocks that are layout-table rows | Entries before entity resolution, so not the same count as assertions |
| `semis_section_joins_v2.json`: 741 10-Ks, 53 registrants, EdgarTools 6.4.0 | Of 14,678 comparable sections, 14,485 (98.7%) start on the same block as the existing parser; 32 of 14,989 unresolved; 0 failures | Agreement, not accuracy. 10-K only, one sector. The join maps through the old blocks, which this plan removes |
| The old block rules on an lxml tree (`benchmarks/parsing/trees.build_lxml`) against the old tree (run for this plan) | All 725 EX-21 exhibits: 27,588 blocks identical in kind and text; `subsidiaries()` gives the same 24,268 entries on every exhibit. 116 primary documents: 145,332 blocks identical. Parsing took 35 s on lxml against 55 s | Compared kind and text only, not signals, which is where the envelope's effect showed later. Timing is one sequential run |
| The new index against the old blocks (`python -m linkgraph.benchmarks.parsing.index_equality`, all 2,079 HTML files under `annotation/filings/`) | 2,059 files the same: kind, text, signals, table shape, hidden text left out, and the same answers from the invariants. 1,008,459 blocks. 20 files differ (19 distinct documents; 16 among the 8-K and older samples, 4 in the semiconductor corpus). In 10 only signals differ (66 blocks); in 5 a kind also changes (7 blocks, a heading read as text or the reverse); in 5 the number of blocks differs (192 against 156, 98 against 99 twice, 239 against 238, 1,136 against 1,133). No file fails a new invariant that it passed under the old parser, and the stream share is 1.0000 on every file. In each of the 20, prose, page-furniture, table and hidden characters total the same under both parsers; in 15 the block texts are the same set, and in 5 the same characters are divided into blocks differently | The causes read so far are tags out of order: formatting opened before a block (`<U><B><P>…</B></U>`), where libxml2 closes it and the old tokenizer keeps it, and an end tag that closes several open elements at once, where the reverse happens. Neither parser is a browser. The five files with other block counts were not read line by line |
| Anchors of the new index against the old join's search of the bytes (`index_parts`, all 2,079 files) | Of 22,703 anchors that a link of the same document points to, 22,702 land on the same blocks under both. The one that does not is in the Maxim 10-K, whose blocks are divided differently. No file passed the limit of 400 anchors compared. 470 link targets have no anchor in the document | Anchors nothing links to were not compared; a search of the bytes for each is what makes the old method slow |
| Passages on the new blocks against the old joining rule on the old blocks (`index_parts`, all 2,079 files) | 2,069 files give the same passages: kind, text and number of blocks. The other 10 are among the 20 files whose blocks differ | Whole-document joining on both sides, so this tests the carried rule, not the old sections |
| Table cells of the new index against the rows the old table reader shows (`index_parts --tables`, the 725 EX-21 exhibits and 100 of the 741 10-Ks drawn at random) | 18,712 tables in 824 files. 18,140 give the same characters row by row, and 17,920 of those the same spaces too; in the other 220 a space falls elsewhere, which matters to patterns that read a row. In 77 the same text falls into other rows, and in 55 a footnote mark sits elsewhere in its row: the old reader moves a mark set inside a cell's text to the end of the cell, and the index leaves it where the filing has it. For 132 the old reader shows no rows, as for a page number set in a table of one cell. Not compared: 302 tables with a cell spanning rows, which the old reader repeats on each row, and 6 set inside another table. The 825th file, Intel's 10-K for 2022, was not compared at all: it has 3 tables under `display:none`, which the index leaves out, so its tables did not line up one for one | On the 18 development files, 3 tables differ because the old reader shows text the filing hides in a cell, a row label or a dash under `display:none`; the index leaves it out, as the blocks always have, and records how much each cell hides |
| The passage map (`passage_map --form 10-K`, the 741 10-Ks of `semis_all_manifest.json`) | 727,178 old passages: 726,226 joined through equal blocks, 889 by text, 56 tables by their rows, columns and characters, 3 by being held in one new passage, 4 not joined (four short headings of the Maxim 10-K). No new id is named twice. Every one of the 11,541 assertions of `semis_all.sqlite` that names a passage, and every row of `relations_eval.csv` (717) and `relations_recall.csv` (4,446), is in the map | The other corpora were not mapped. The map lives in a scratch directory |
| The table join: EdgarTools 6.4.0 tables against the index's (`python -m linkgraph.benchmarks.parsing.table_join`; the 725 EX-21 exhibits and 100 of the 741 10-Ks drawn at random, and then all 741 10-Ks with `--join-only`) | **825 files:** the index has 18,871 tables with text, and 18,716 (99.2%) are paired with a table of EdgarTools' with the pairing confirmed by text: 17,617 by text found once on each side, 823 by the same text in the same place between two such tables, 276 by the same characters in another order. Every row of those tables finds its row. 155 tables have no partner. **All 741 10-Ks:** 131,818 tables with text, 131,590 (99.8%) paired and confirmed, 228 with no partner, in 13 filings. **Where they are lost:** for Monolithic Power's 10-K of 2016 EdgarTools returns no table at all, and 11 nodes for the whole document, with no error; the index has 140 tables there. For Maxim's filing of 2009 it returns no table for the EX-21, whose two tables are the subsidiary list itself (55 and 7 rows), and loses 60 of the 79 tables of the 10-K. The rest are page numbers set in tables, in Intel's 10-Ks | First evidence on EdgarTools' tables. The cause of the lost tables was not looked for. Maxim's 2009 documents are also among the 20 where the index differs from the old blocks. On the 18 development files, 2 tables pair as hidden text: EdgarTools shows what the filing hides |
| Header rows through the join against the old table reader (the 825 files; tables with a cell spanning rows or a table inside are left out) | Of 17,979 tables compared, 11,799 (66%) have the same header rows and the same body rows. In 2,628 only EdgarTools names a header, in 2,214 only the old reader does, and in 1,325 both do and one takes more rows. On the EX-21 exhibits alone, 1,358 tables: 613 the same (45%), and in 671 only the old reader names a header. EdgarTools also names rows partway down a table as headers, such as a heading over a group of rows; it gives all its header rows apart from the others, so their place in the table comes only from the join | Agreement between two heuristics, not accuracy. Read by eye, both err: the old reader takes a cover page's state and tax number as a header, and EdgarTools takes a checkbox line or a footnote as one. `subsidiaries()` leaves header rows out, so on an EX-21 the choice of header rows could lose an entity or add one; that has not been measured |
| The table view with no header named against the old reader told to find none (`python -m linkgraph.benchmarks.parsing.table_view_report cells`, the 825 files) | Both then show every row, so this checks the laying out of cells in columns alone. 18,206 tables give the same cells, 276 of them with a cell spanning rows, which nothing had compared before. 226 differ only in spaces, in 68 a footnote mark sits elsewhere in its row, and in 74 the rows read the same and the columns fall otherwise: the old reader keeps a cell's invisible characters, a zero-width space or a byte-order mark, as a cell of its own. No other difference. The view's own check, that every row with text is shown once, fails on no table | 132 tables the old reader shows no rows for, 6 set inside another and one filing were not compared |
| Subsidiaries from EX-21 exhibits: `extract.subsidiaries` run unchanged, with the old reader and with the new view under EdgarTools' header rows (`table_view_report ex21`, all 725 exhibits) | The same list in 406 exhibits (56%), and the same names in 408. Entries: 22,679 old, 23,361 new. By name, 763 are lost and 1,445 gained; by name and jurisdiction together, 965 and 1,647, since an entry whose jurisdiction alone changes counts as both. In 267 exhibits the list is now read from tables where it was read from lines, because with fewer rows named headers the tables give the longer list. Of the differing pairs listed (up to 8 an exhibit): 155 of 1,291 gains and 89 of 726 losses read as a header row taken for an entity, so each reader does that; and 278 of the losses had no jurisdiction, as where the old lines gave "Ad Cooperative LLC DE" as one name and the new cells give the name and "DE" apart. Maxim's 2009 exhibit, whose tables EdgarTools lacks, gives the same 33 entries, read from lines both ways | No truth for subsidiaries, so this says what changes, not which is right. The differences were read in six exhibits only. Tables that EdgarTools names all header were not counted |
| Customer tables of the 741 10-Ks: `extract.tables.customer_tables` and `rules.extract_table` run unchanged, the same two ways (`table_view_report customers`) | 302 filings have a customer table, 551 tables either way. Over those 302: the body rows are the same in 189; the lines a quote is checked against are the same in 291 once the old reader's own line of column labels is set aside, so in most of the rest the same lines are only divided otherwise between header and body. Customers named: 833 old, 789 new. The same customers in 232 filings; in the other 70 (23%), 90 names are lost and 49 gained. 40 of the 90 lost names stand in the new header lines: EdgarTools read their rows as header rows, and the rules read body rows only. Broadcom's 10-K of 2010 loses Samsung and Motorola so, and that of 2011 loses Apple | First measure of what EdgarTools' header rows cost in links. Some of the other 50 losses are the old reader's own mistakes, such as a label row taken for a customer, and some gains are new mistakes, such as a year; the split was not counted |
| `PLAN.md:332`: 54 filings, 6.4.0 | 651 of 665 comparable sections on the same block | No script, filing list or result file on disk |
| Deleted `U1_RESULTS.md` (`git show 6549676^:linkgraph/docs/foundation/U1_RESULTS.md`): 10 filings, EdgarTools **5.62.1** | The existing block rules on an lxml tree: paragraph recall 1.0, headings 0.987, the same as on the standard-library tree. EdgarTools' own blocks: paragraphs 0.952, headings 0.481, list items 0.0, 237 page-furniture blocks in prose against 1 | Old version. The adapter (`benchmarks/parsing/run.py:59-61`) passes no form, so its section figures say nothing about 6.4.0 |
| `FEASIBILITY.md:114`, `:410` | Existing parser: 69 of 69 10-Ks parsed; about 0.8 s a filing | — |

**What does not exist**

- No section-boundary truth. `annotation/truth/` is absent. The sibling `edgar_agent` corpus has truth files, but they are labelled by a model, not reviewed by a person, and their holdouts are spent.
- No measurement of EdgarTools tables or XBRL against the local readers. `compare_facts.py` exists and has no recorded result.
- No measurement of EdgarTools on 10-Q, 8-K, 20-F or amendments.
- No 8-K in any manifest. `annotation/manifest.json` lists 50 10-Ks, 11 10-Qs, 4 20-Fs and one 10-K/A, with only its 16 development slots on disk. `annotation/filings/samples/` holds 641 files of 8-Ks and exhibits outside any manifest.

**What follows for the design.** The lxml tree is a safe replacement for the tokenizer: the old block rules give identical blocks on it, on every document checked. What the old code adds above the tree is line assembly, the layout-table reading, typing, table reading and section rules. EdgarTools replaces the last two and nothing else, so the first three must be carried into the new index as general rules. EX-21 lists, which produce two thirds of the stored assertions, depend mostly on the layout-table reading, so the index must reproduce it exactly before any rule is dropped. Sections have agreement data on 10-Ks only. EdgarTools tables and facts have no measurement at all.

## 4. Scope: what happens to each module

Line counts are from `wc -l`.

| Module | Lines | Fate |
| --- | --- | --- |
| `sources/sec/` | 921 | **Keep.** Ingestion. One SEC rate budget; EdgarTools never fetches. Gains the listing of a filing's documents, moved from `loader.py`, because that is discovery, not parsing |
| `documents/blocks/` with the vendored `_html_parser.py` | 2,142 | **Delete.** Replaced by the lxml source index. Kept until the differential test of section 9 passes |
| `documents/blocks/text.py` (`plaintext_v5`) | 665 | **Delete** (D3). A line-by-line index replaces the blocks; the column reading is dropped |
| `documents/passages/` | 803 | **Delete.** Sections come from EdgarTools; grouping is rewritten on the new model (about 60 lines today) |
| `documents/loader.py` | 958 | **Delete.** Document listing moves to `sources/sec`; exhibit loading moves to the new pipeline; 8-K item linking is not carried over (D4) |
| `tables/` | 5,365 | **Delete.** Replaced by EdgarTools table structure over index cell text, behind a small reader with today's four functions |
| `xbrl/` | 1,260 | **Delete.** Replaced by EdgarTools' inline and instance readers behind the adapter |
| `core/evidence_ids.py` schemes `html_cell_v1`, `xbrl_fact_v1` | — | **Retire** with the readers they describe. New schemes are named in Phase 2 |
| `structured/edgartools.py` | 214 | **Extend.** Still the only importer. Adds section boundaries, tables, facts and the guards of section 7 |
| `structured/sections.py`, `audit.py` | 540 | **Rewrite.** The join's method (anchor, then opening text, confirmed in the source) is kept; its code maps to old blocks and is rewritten against the new index. Its worker pool moves to a shared module |
| `structured/compare_facts.py` | 152 | **Use, then delete.** It is the fact comparison of Phase 1 |
| `filing.py` | 355 | **Rewrite** as the stable interface: `load`, `exhibits`, `read_table`, `verify_citations` keep their names and meanings |
| `checks/source.py`, `questions/` | — | **Keep the logic.** They read passage text and table lines. The location they return changes shape (D2) |
| `search/` | — | **Keep.** Reads passages. `dense.py`'s encoder is reused for recovery (D7) |
| `extract/`, `annotation/` | — | **Keep the rules.** Their imports of `documents` and `tables` move to the new interface. `subsidiaries.py` and `extract/tables.py` are the callers most at risk |
| `benchmarks/parsing/` | 390 | **Rewrite** for byte-independent truth and the four baselines |
| `tests/` | about 24 of 84 files | **Rewrite.** The cases stay as requirements; the fixtures are synthetic HTML and carry over |

**Four things EdgarTools cannot do, and what happens to each**

1. **Plain-text exhibits.** Indexed, not interpreted (D3). A subsidiary list in a typed exhibit is still found as lines by `subsidiaries.py`; a typed table is no longer read into columns.
2. **Exhibits and EX-21.** An exhibit has no items. It is indexed like any document and placed under one section named for its type, as now. Its lines come from the index and its data tables from the table adapter. This path carries 65% of the assertions and is measured first.
3. **Layout tables.** EdgarTools has no layout decision. The index makes it and turns layout rows into lines (section 5).
4. **Following a 10-K item into an EX-13.** Today a short item that only points elsewhere is followed to its title in the EX-13 (`sections.py:294-350`). EdgarTools reads one document. In the new design this is a completeness finding, and recovery looks for the target among the EX-13's headings. If recovery cannot do it on truth filings that have an EX-13, the item is reported as unresolved; the old rule is not kept.

Not in scope: scheduled incremental ingestion, PDFs, Docling, and any change to extraction rules or the store schema.

One gap against the architecture's section 4: the HTTP cache drops a response 30 days after its last fetch. Only `annotation/filings/`, pinned by SHA-256 in the manifests, is an immutable archive. Every processed filing must be in a manifest-pinned archive; that is a small addition to the fetchers in Phase 2.

## 5. Target design

```text
original bytes (sources/sec, manifest-pinned)
    │
    ├── source index        parsing/index      lxml on the original bytes: blocks, cells, anchors, exclusions
    │
    ├── EdgarTools adapter  structured/        on a decoded copy: sections, table structure, facts, header metadata
    │        │
    │        └── mapped to the index by anchors, element ids, order and text; never by EdgarTools' own ids or text
    │
    ├── validator           parsing/validate   deterministic checks against the index only
    ├── recovery            parsing/recover    embeddings and structure, only on the validator's targets
    └── document            parsing/model      sections, passages, tables, facts, report; the one interface for consumers
```

The package name `parsing/` is a proposal.

**The source index**

- **Parse.** `lxml.html` with `huge_tree` and `recover`, on the bytes after SEC's delivery script is removed, with the encoding decided as now (UTF-8, then cp1252, then latin-1). The lxml and libxml2 versions are part of the index version.
- **Text stream.** The tree's text nodes joined in document order. It depends on the bytes and the pinned lxml alone, so a position in it can be checked without the block rules. Comments and processing instructions hold none of it and are recorded apart.
- **Block.** A run of text between breaks, where a break is a `<br>`, a block element, a table or a page break. This is the old parser's unit. Its fields: order, start and end in the text stream, the path of the element that holds its first text, text, text hash, kind and properties.
- **Text.** The run's text nodes joined with nothing between them, entities decoded by lxml, invisible characters removed, whitespace runs made one space, ends trimmed. No punctuation or dash rewriting. An inline element adds no space; a `<br>` ends the block. This is `normalise` of `unstructured_v3`, restated, so that the rules arm's patterns and the whole-word test of `checks/source.py` meet the text they were written for. The differential test of section 9 holds the index to it, spaces included.
- **Properties.** Bold, italic, underline, centred, font size relative to the document's body text, heading tag, list item, inside a layout table.
- **Tables.** Every `table` element the filing shows is indexed with its rows and cells: each cell with its text, its place in the stream, its spans, whether it is a header cell, and how many characters the filing hides in it. A cell's text is read as the block rules read it, so a footnote mark stays where the filing sets it and hidden text is left out. The old table reader differs on both points; which reading the new table reader gives is decided at the table adapter. **The index decides data or layout,** because EdgarTools does not, by the old parser's general rule: figures outside the first cell in at least two rows, or three cells in at least two rows, and short cells. A data table is one block of kind `table` with empty text, as consumers expect. A layout table's rows become lines: a row of one-line cells is one block, its cells joined by a space. This is what reads 80% of the EX-21 entries today.
- **Kind.** The index gives each block one of today's kinds, because kept consumers filter on it. Three are read from the source alone: `table`, `list_item` (an `li`, or a bullet cell beside a text cell) and `caption`. `heading` is decided from properties by one general rule: a short block set apart by a heading tag or by bold, underline, centring or size against the body text. The old parser's patterns for item and note headings (`rules.py:42-43`) are carried in stage one and removed in stage two (below). `footnote` and `page_artifact` are decided by the general rules for a marker line and for a short block whose shape repeats through the document. Everything else is `paragraph`.
- **Two stages.** First the index reproduces the old blocks, on every HTML file on disk. This stage is built: it holds on 2,059 of 2,079 files. The other 20 are still to be read one by one; the four read so far differ because the two tree builders repair damaged markup differently, which no change to the rules can remove (section 3). In this stage the envelope's own lines (`EX-21`, `5`, the file name, the description) are still blocks, as they were. Only then are the filer-specific rules removed, one at a time, each with its effect on blocks and links counted: the envelope's lines as blocks (its sequence number is read as a page number today, which marks text near the top as page furniture), the patterns for item and note headings, the joining of printed lines written for one filer's 20-F (`rules.py:441-465`), and the splitting of note rows out of data tables (`:332-359`). A rule whose removal loses links stays, recorded as a general rule or as a known exception. **Stage two is done** (section 0): the first two rules are removed in `source_index_v2`, and the other two are kept as general rules.
- **Anchors and links.** Every `id`, every `name` on an `<a>`, and every `href`, each placed in the stream, with a mark on those inside hidden text, where the facts of an Inline XBRL header sit. The old blocks dropped all of these.
- **Exclusions.** Hidden content (`ix:header`, `hidden`, `display:none`, script, style) is recorded with its path and character count, apart from the blocks.
- **Identity.** `block_id = sha256(content_sha256 | index name | start | end)[:16]`, the old recipe with stream offsets in place of byte offsets. The index name was `source_index_v1` in stage one and is `source_index_v2` since stage two.
- **Invariants.** `build_index` itself refuses a document that lxml read only in part. The rest are checks to call, as the old ones were, and the pipeline is to run them on every document and record what they find: every visible character of the stream is in exactly one block, table or exclusion; blocks follow the stream in order and do not overlap; no id repeats; the stream between a block's offsets, less exclusions, is the block's text; each block's path names an element that holds the block's start. They rebuild the tree from the bytes and do not use the block rules.

**What EdgarTools decides, and how each decision reaches the index**

| EdgarTools gives | Mapped to the index by | Checked by |
| --- | --- | --- |
| Section names with a source anchor id, or with opening text | The anchor's element in the index; then opening text near it; then opening text alone. The method of `section_join_v2` | The mapping method is recorded; weak methods are recovery targets |
| `signatures` and `exhibit_index` sections | The same | They must be mapped too, or the last item absorbs them |
| Tables: rows, header rows, spans, caption | Table order in the document, confirmed by the cell texts under one normalisation | Every cell EdgarTools reports must match an index cell; a table that does not match is unresolved and its index rows are still citable as lines |
| Inline XBRL facts | The fact's source element `id` | The element exists in the index, and its displayed text is taken from there |
| Instance and linkbase facts | Not located in a displayed document | Reported as facts with no display location |
| Header metadata from the full submission | — | Filing-scoped only; checked on real submissions before use (the reader has run on a made-up one only) |

**Passages.** One block is one passage, with the two joins of `grouping.py`: two pieces of a sentence split by a page break, when both sides show it and only page artifacts lie between; and a heading broken across two lines. A page artifact is left out of the passages with its reason recorded. A passage's kind is its first block's. Its id is the hash of its block ids and does not depend on sections.

**What this means.** The index is the old block rules rewritten on an lxml tree, with paths in place of byte spans, the filer-specific parts removed and anchors and cells added. That is what "an independent source index" costs once the old one is deleted. As built, the package is 1,328 lines, of which the carried rules are 554 (`lines.py` and `kinds.py`); it replaces the 2,142 lines of `documents/blocks/`. The project keeps owning those rules. The old rules give identical blocks on an lxml tree on every document checked for this plan (section 3), so the approach is known to work; the rewrite is what the tests of section 9 check.

**Sections** tile each document. Every block is in exactly one top-level section. A stretch with no label is an explicit `unclassified` section. Section keys keep today's spelling (`item_7a`, `part_i_item_2`, `item_2_02`, `front_matter`, `signatures`, `exhibit_21`). The subsection path under a section comes from relative prominence in the index, because EdgarTools has no hierarchy.

**Rules the design keeps**

- EdgarTools gets a decoded copy and makes no request. No text, offset or node id from it is stored.
- A section label never removes a passage from extraction or search.
- A form with no EdgarTools sections keeps every passage and gets no items, as `unsupported_form` does now.
- A disagreement is recorded, never silently resolved.

## 6. Identity and migration

**Everything changes.** `unstructured_v3`, `narrative_v3` and `plaintext_v5` retire. Every `block_id` and `narrative_id` is new, because the ids hash byte offsets and ruleset names that no longer exist. `linkgraph/README.md:74` says these names must not change; that rule is amended, not worked around.

**Versions.** The index has one version (its rules, lxml, libxml2). The structure stage has another (EdgarTools and its pinned dependencies, adapter, schema data, validator, model revision, configuration). Passage ids depend only on the first, so a later EdgarTools upgrade changes no passage id.

**Old-to-new map.** Written at stage one of the index. Where the new blocks equal the old ones, which is 2,059 of the 2,079 files on disk, each `narrative_v3` passage maps to the new passage made of the same blocks in the same order, one to one. In the files where blocks differ, and above all the five where they are divided differently, passages are joined by text and containment and listed. When a filer-specific rule is later removed, the passages it changes are joined by text and containment and listed. The map is kept with the corpus.

**What is rebuilt**

| Artefact | Effect | Action |
| --- | --- | --- |
| Stores under `annotation/graph/` | Every `narrative_id` is void | Rebuild. They already need a rebuild to gain `check_outcomes` and `document_extractions` (`linkgraph/README.md:136`) |
| `semis*_links*.json` | The same | Regenerate; compare with the old links (section 9) |
| Gate 1 sheets and frozen predictions | Rows carry their own text and are keyed by `row_id`; still valid | Do not redraw. Score them before cutover (D5), or through the map |
| LLM cache (570 files) | The key holds section, heading and text; most keys will miss | Rerun. Estimate the cost from the cached records first |
| Dense vectors | Stored under the old digest | Rebuilt on first use |
| `tests/baseline/*.json.gz` | Every digest changes | Kept as the old parser's record until deletion; a new baseline is captured at each cutover |
| `semis_section_joins*.json` | Refer to old blocks | Historical |
| Freeze manifest | Pins every Python file of the package by digest, and the ruleset names | Nothing is frozen yet. The cutover must finish before the freeze |
| `linkgraph/README.md`, `SCHEMA.md`, `ANNOTATION.md`, `.env.example` | Describe the old parser | Rewritten at cutover |

## 7. Validation: checks and guards

The validator reads the index, the schema data and the adapter's mapped result. It never asks EdgarTools whether EdgarTools was right.

| Check (architecture, section 8) | Here |
| --- | --- |
| Schema | Each label is an item of the form on the filing date, including the 8-K numbering before 23 August 2004. The item tables move from `sections.py:31-50` to data |
| Boundaries | Each section start is an index block; sections tile the document |
| Hierarchy | Parents and children resolve; no cycle |
| Ordering | Item order follows the form; known exceptions are data, not code |
| Provenance | How each section, table and fact was mapped; every reported cell and fact element exists in the index with the same text |
| Coverage | The index invariants; per section, the share of prose and tables against size bands learned from the development set |
| Duplication | No block in two sections; an anchor shared by several sections is a finding |
| Completeness | Expected items missing, after optional items, amendments and incorporation by reference |
| Semantic consistency | A section far from its item's description is a finding, not a correction |

**Guards for EdgarTools as primary.** The library reports none of these itself.

- **Silent fallback.** The index shows a contents page (internal links to anchors) but sections came back as `pattern` or `html_fallback`, or with the anomalous confidence 0.5.
- **Depth.** The index tree is deeper than 256 at or after a section start, where EdgarTools' contents-page parse drops text.
- **Lost tables and facts.** The index has more `table` elements with numeric cells, or more `ix:` elements, than EdgarTools returned.
- **Determinism.** The same filing gives the same result with a cold and a warm anchor cache, and in one process and in many.
- **Cache isolation.** Each worker has its own EdgarTools directories inside the project cache, cleared per run. The pickle cache is never shared.
- **Time.** Each filing runs in a worker with a time limit, because the library has none.
- **Private attributes.** `_section_extractor`, `section_boundaries` and `_CRUMB_LINE_RE` are read or patched. A change of shape is an error, never "no sections". An upgrade reruns the whole regression suite before the pin moves.

**Recovery targets:** unresolved, anchor-only and ambiguous mappings; shared anchors; missing expected items; coverage outliers; ordering findings; unmatched tables.

## 8. Semantic recovery

- **Candidates** come from the index, not from EdgarTools: prominent short blocks, targets of contents-page links, blocks at the edges of unaccounted regions, and for a pointer, the headings of the EX-13.
- **Scoring** combines the similarity between a candidate (heading and following text) and each item's description with relative structure: prominence against the document's own body text, position, link targets, agreement with EdgarTools.
- **Abstention.** Thresholds come from the development truth only. Below them the section is `unresolved`, its blocks stay under `unclassified`, and the alternatives are recorded.
- **Limits.** Recovery edits only the targeted region, never an accepted result, records each edit with its evidence, and goes back through the same validator.
- **Model.** The pinned encoder of `search/dense.py`, loaded once per worker, descriptions cached, candidates batched across filings.
- **Not built unless the benchmark asks:** a learned heading classifier, a sequence decoder over the whole document, or a larger model.

## 9. Evaluation

Three instruments. Since decision D9 none of them is a gate: each gives a report. The first two need the old code, so each is run once on a part before that part's old code is deleted.

**1. Differential text test.** For each of the 2,079 HTML files on disk, two comparisons of the new index with the old blocks. Every difference is listed and explained. This tests the index alone and needs no labels.

- **Document level.** All visible text in document order, with whitespace removed, character by character, and the exclusions apart. This finds text lost, duplicated or moved.
- **Block level.** Each old block against the new block at the same place: the same text with its spaces, and the same kind. This finds words joined or split at a `<br>` or an inline boundary, a layout row read differently, and a changed kind. At stage one of the index the two must be equal on every file. At stage two, blocks that differ are counted under the rule that was removed.

**2. Link oracle.** Run the unchanged extraction rules through both pipelines at the same commit, over the 741 10-Ks and their exhibits, and compare the two sets of links by filing, method, counterparty and quote, ignoring whitespace. The baseline is regenerated, not read from a store, because the stores on disk differ from each other. The sizes below, from `semis_all.sqlite`, show what is at stake.

| Method | Assertions | Reads through |
| --- | --- | --- |
| `ex21` | 21,998 | Exhibit blocks as lines (80% of entries), table rows (20%) |
| `text` | 10,460 | Passages |
| `table` | 1,081 | Table rows in the filing |
| `xbrl` | 275 | Inline fact dimensions |

Every lost link is listed. A lost link may be a fault the old parser had, so losses are read, in full where they are few and by a drawn sample where they are many. New links are sampled the same way.

**3. Section truth.** Labels that neither parser produced.

- **Unit.** For each filing: where each item and the signatures start, the item's label, and which items are absent or incorporated by reference. A start is recorded two ways: the opening words of the heading with its occurrence number in the document, and its byte offset. The first depends on neither parser's blocks; the second lets the old parser be scored on the same labels while it exists.
- **Method.** A person marks each start in the filing as a browser shows it. The viewer shows neither parser's sections. A model may propose marks; a person confirms every one in the holdout, and a tenth of the filings are labelled twice.
- **Sample (proposal).** 40 development and 60 holdout filings, split by company. Holdout: about 25 10-K (at least 5 with an EX-13 that holds the discussion or the statements), 15 10-Q, 15 8-K (5 filed before 23 August 2004), 5 20-F, with amendments among them, from companies in none of the existing manifests, spread over 2001 to 2026 and over sectors. The semiconductor corpus is development data.
- **Status.** Not started, and no longer required before cutover. Without these labels there will be no accuracy figure for sections, only agreement with the old parser on the forms it has rules for. Decided on 28 November 2026: they are not labelled (`PLAN.md`, second amendment). This is a standing limit, not pending work.

**Baselines** (the architecture's section 14.2), all on the same local bytes: the existing parser; EdgarTools alone through the guarded adapter with the form passed; with validation; with validation and recovery.

**What is reported, in place of acceptance (D9)**

| Measure | Reported as |
| --- | --- |
| Index refusals and invariants | Counts by kind, on every run |
| Differential text | Files that differ from the old blocks, and how |
| Links, by method | Links lost and gained against the old pipeline at the same commit, each listed |
| Sections | Agreement with the old parser where it has rules; accuracy only if the truth labels are made |
| Tables and facts | Rows, cells and facts that differ from the old readers |
| Throughput | Sequential and `--jobs N` timings |

**What triggers deleting a part.** Its replacement is built and tested, the comparison with the old part has been run once and its report written, and every consumer of the old part has moved to the new interface. No threshold has to be met. A report that shows a large loss is put to the owner before the deletion, not after.

**What is never overwritten.** The stores under `annotation/graph/`, the links files and the Gate 1 sheets are untracked, so Git cannot restore them. New output is written beside them under a new name.

## 10. Phases

Work marked ∥ can run in parallel with the item before it.

**Phase 0. Decisions.** D2, D8 and D9 are settled. D1, the amendment of `PLAN.md`, is the owner's and is still open.

**Phase 1. Baseline, with nothing replaced yet.**
- **Done:** the old block rules on an lxml tree over the 725 EX-21 exhibits and 116 primary documents (section 3).
- **Skipped by the owner (D8):** EdgarTools tables against `tables/reader`, and `compare_facts.py` on the Inline XBRL filings. Both comparisons now happen in Phase 3, on the adapter.
- **Optional since D9:** the truth filings and their labels, and `benchmarks/parsing/` rewritten to score them.

There is no stop point before the index, and nothing in this phase holds up the phases below.

**Phase 2. Source index and model.**
- **Built on 28 November 2026, uncommitted:** `linkgraph/parsing/` holds the lxml tree with its guards (`tree.py`), the block rules carried over (`lines.py`, `kinds.py`), the model (`model.py`), the builder (`index.py`) and seven invariants (`invariants.py`). `tests/test_source_index.py` has 28 tests. `benchmarks/parsing/index_equality.py` is the block-level differential test, with `--jobs`; its result on all 2,079 HTML files is in section 3.
- **Built on 28 November 2026, uncommitted:** anchors, links and table cells in the index (`parts.py`), and passages on its blocks (`passages.py`, ruleset `passages_v1`). `benchmarks/parsing/index_parts.py` compares them with the old code, and `benchmarks/parsing/passage_map.py` writes the old-to-new passage map. 14 more tests, and an eighth invariant: each cell reproduces from its offsets. Results in section 3. On 40 of the 10-Ks (115 MB) the new index with all of this took 19.8 s against 19.9 s for the old blocks alone, in one sequential run.
- **To do:** read the five files whose block counts differ, line by line, and decide for each of the 20 whether the new reading stands.
- **To do:** the schema data.
- The line index for `.txt` documents.
- **To do:** write the passage map of each corpus to a file kept with the corpus, before the old parser is deleted. The run for the 741 10-Ks is 31 MB and was written to a scratch directory only.
- Document listing moved into `sources/sec`; manifest-pinned archive for every processed filing.

Done when: the index holds cells and anchors, passages are built on it, and the map exists for every corpus filing.

**Phase 3. Adapter.**
- **Built on 28 November 2026, uncommitted:** `structured/edgartools.table_hints` reads EdgarTools' tables from the text the index parsed (`parsing.tree.document_text`), and `structured/tables.py` (`table_join_v1`) pairs them with the index's tables and names each row a header, body or footer row. Tables are paired in order between tables whose text is unique on both sides; a table EdgarTools runs together with its neighbours or splits, or shows with text the filing hides (by no more than the index counts as hidden), is still paired; a table paired by place alone has no row named. A row takes the role of EdgarTools' row with the same text wherever that row is listed, since its header rows are not always leading rows. 16 tests, one with the library. `benchmarks/parsing/table_join.py` is the report; results in section 3.
- **Decided on 28 November 2026 (D10):** the new table reader shows EdgarTools' header rows. Where EdgarTools has no table, or names every row a header, every row is a row and no header is named.
- **Built on 28 November 2026, uncommitted:** `structured/table_view.py`. It lays the index's cells out in columns by the old reader's rule, carried over unchanged, and sets apart the leading rows the join names headers as header lines and column labels; a header named partway down stays a row and is pointed out. `table_at` finds a passage's table by its place in the stream. 12 tests. `benchmarks/parsing/table_view_report.py` compares it with the old reader three ways, running the consumers' own code; results in section 3.
- **For the owner to confirm as dropped:** the old view's scales, scale source and exceptions, currency, label blocks, columns outside a scale and warnings, none of which EdgarTools gives; and `first_row_as_labels`, `first_row_as_data_labels` and `carry_labels`, the old rules for an exhibit's header row, which go with the header decision. The question layer's `read_table` returns all of the first group today.
- **To decide:** whether the rules should also read the rows EdgarTools names headers. It names some customer rows headers, and the rules read body rows only: 40 of the 90 customer names lost are in those rows (section 3).
- **To do:** switch the consumers of `tables/reader` to the view, behind the stable `filing` interface. Not started.
- The rest of this phase. Tables first, then sections, then facts, each mapped to the index; `structured/edgartools.py` extended; the new `filing.py` interface and table reader. Tables come first because they have no evidence at all and, since D8 and D9, no fallback. Done when: the link comparison runs end to end on the new pipeline and its report is written.

**Phase 4. Validation.** The checks and guards of section 7. Done when: known failures are detected (unresolved mappings, seeded faults, the depth and fallback cases, a dropped table).

**Phase 5. Recovery.** Section 8. Without truth labels its effect cannot be scored, so it is built only as far as abstention is safe: a section it cannot place stays unresolved.

**Phase 6. Performance.** A shared worker pool with `--jobs`, a time limit and per-worker directories; a persistent result cache keyed by content hash and both versions; batched embedding. Done when: sequential and parallel timings on the 741 10-Ks are recorded, output order is deterministic, and one failed filing never stops a run.

**Phase 7. Cutover.**
- Both pipelines run once on every corpus, and the reports of section 9 are written.
- For each part (blocks and passages, then tables and exhibits, sections, XBRL): switch consumers to the new interface, rebuild the artefacts of section 6, capture a new baseline, delete the old code and its tests for that part.
- Rewrite `linkgraph/README.md` and `SCHEMA.md`.

Done when: `documents/`, `tables/` and `xbrl/` are gone.

**Phase 8. Monitoring.** Each run writes one report: counts by status, mapping method, finding and form; coverage; recovery rate; time and memory. Unresolved cases are collected. The improvements of the architecture's section 10 are considered only when these reports or a new audit show a systematic limit.

## 11. Tests

| Kind | Here |
| --- | --- |
| Unit | Index blocks, cells, exclusions and properties; each mapping method; each validator check; schema dates; recovery scoring and abstention |
| Carried cases | The synthetic cases of the 24 test files being rewritten stay as requirements. A case the new pipeline cannot pass is a recorded finding, not a deleted test |
| Property (Hypothesis) | Index invariants on generated HTML; sections tile; passage ids independent of sections; validation idempotent |
| Perturbation | Whitespace, case, punctuation, nesting and style changes leave block text and section labels unchanged |
| Provenance | Every path resolves on a re-parse to the same text; `verify_citations` passes on the old baseline's citations after the id map |
| Concurrency and determinism | One process against many; cold cache against warm; the same digests |
| Dependency | An upgrade of EdgarTools or lxml reruns everything above and the differential test before a pin moves |
| End to end | A filing through `load`, `exhibits`, `read_table`, `verify_citations` and the rules arm |

## 12. Proposed amendment to `PLAN.md`

For the owner to make; this plan does not edit the frozen file. Line numbers are those of the file today.

- **Diagram (`:262-282`) and tech stack table.** "Parse and chunk: Existing EDGAR parser on the original bytes" becomes: "A source index on lxml reads the original bytes. edgartools gives sections, table structure and XBRL facts, each mapped to the index and validated, with semantic recovery where validation fails." The dotted "advisory" edge goes.
- **Two-branch section (`:304-332`).** The branch "original HTML bytes → existing parser" becomes "original HTML bytes → source index", and "exact byte spans" becomes "exact offsets into the document's text stream, under pinned lxml" (D2).
- **Condition 1 (`:336`).** "The existing parser reads the original bytes" becomes "The source index reads the original bytes". The rest of the condition stands: edgartools' rendered output never reaches the index.
- **Condition 4 (`:339`).** Decided by D9: edgartools' facts become canonical under a new identity scheme when the fact adapter is built. The comparison with `linkgraph/xbrl` is run once and reported.
- **Precedence table (`:344-351`).** Narrative text: the source index. Displayed tables: edgartools' structure over the index's cell text. Sections: edgartools, validated, with recovery or an explicit unresolved label. Citation locations: the source index.
- **The sentence at `:353`.** "No edgartools result creates, changes, validates or replaces a source assertion" becomes "No edgartools result supplies the text, the location or the validation of a source assertion. It supplies structure only."
- **Risks table.** Add: edgartools fails silently on some filings (independent validation and guards; no holdout since D9); locations depend on a pinned lxml (versions recorded with every result; the upgrade test).
- **The freeze sentence (`:538`).** It allows one exception. This work adds a source index, validation, embedding-based recovery and Hypothesis, so it needs a second exception that names this document.
- **`linkgraph/README.md:74`.** "Ruleset names … and `narrative_id` must not change" is replaced at cutover by the new names.
- **Unchanged:** one SEC rate budget, the pin, filing-scoped data only, every passage eligible whatever its section, and no disagreement silently resolved.

## 13. Risks

| Risk | Handling |
| --- | --- |
| The new index reads layout-table rows differently, and EX-21 lists (65% of the assertions, 80% of them from lines) change | The tree itself changes nothing on the 725 exhibits (section 3). The rewrite must first equal the old blocks on every file, then the link oracle |
| EdgarTools reads data tables worse than the table reader | Measured now (section 3): with no error it lost every table of one 10-K in 741, most tables of another, and the whole subsidiary list of one EX-21 in 725, which the join reports as tables with no partner; and its header rows differ from the old reader's on one table in three. No handling beyond those reports (D8, D9). The source check still refuses a quote that is not in the row as read |
| The index is a second hand-written parser in all but name | Its rules are general and listed in section 5; filer-specific ones are dropped and their effect counted; Hypothesis and perturbation tests |
| lxml repairs malformed HTML differently from the old tokenizer | Measured: 20 of 2,079 files, signals and a few kinds, no text lost (section 3). Each is to be read and decided |
| libxml2 drops part of a document with no error | Three cases found and guarded, and the stream-share check for any other (section 3). It fails the document, never passes it short |
| Locations cannot be checked without the pinned lxml | Versions recorded with every result; the text hash still proves the content. D2 offers byte spans instead |
| Block typing by rule is gone, and passages or page-break joins change | The link oracle counts the effect on extraction; the carried test cases |
| EdgarTools is worse on 8-K or 10-Q, where nothing is measured | No handling beyond the agreement report against the old rules (D8, D9). The carried test cases for 8-K and signatures still have to pass or be recorded as findings |
| Truth labels lean towards one parser | Labels by heading words, a viewer that shows neither parser, human confirmation, double labelling |
| Reliance on private attributes of a pinned library | Errors on any change of shape; upgrades gated by the regression suite; one importer |
| The id change breaks a join that was missed | The old-to-new map, and the link oracle |
| The work lands during Gate 1 or after the freeze | D5 |
| A long period with two parsers in the repository | Cutover per part; each deletion is its own change |

## 14. What this plan has not verified

- The join and the parsing benchmark were not re-executed. The test suite was: 1,089 tests pass with the new package in place, 4 skipped.
- The cause of each of the 20 differing files. Four were read; the five with other block counts were not.
- The new index on a document that is not on disk. The three ways libxml2 dropped content were each found by the comparison with the old parser, which will not exist after cutover; the stream-share check is what stands in for it.
- Whether the links come out the same from the new index. The link oracle has not been run, because no consumer reads the new index yet.
- EdgarTools tables against `tables/reader`, and its facts against `xbrl/`. Both are Phase 1 work.
- The pinned libxml2 is the one this machine's lxml wheel carries. A wheel for another platform may carry another, and the index would then refuse every document until the comparison is rerun there.
- The latin-1 path on a real filing. No file on disk takes it; one unit test does.
- The 302 tables with a cell spanning rows and the 6 set inside another table: their cells were not compared with the old reader.
- Anchors have no invariant of their own yet; cells have one.
- How many tables EdgarTools names all header, where the view falls back to every row being a row.
- Why EdgarTools returns no table for Monolithic Power's 10-K of 2016 and for Maxim's EX-21 of 2009.
- Section hints still read the whole content with its envelope, while table hints read the text the index parsed. Both should read the same text, from one parse.
- How EdgarTools treats a table set inside another, and the old `tables/parser.py`, are still unread.
- The table join has no time limit per file, though EdgarTools has none of its own. The report ran to the end on 825 files.
- `tables/_cell_text.py` and the rest of the old table parser were not read; only `tables/reader.py` was. They must be read before the table adapter.
- EdgarTools on 10-Q, 8-K, 20-F and amendments; where it starts the signatures; its cost per filing.
- Whether EdgarTools exposes a fact's dimensions in the form `measure_semis.xbrl_customers` needs.
- Whether table order survives EdgarTools' preprocessing well enough to map tables by order.
- That element paths stay reproducible on malformed HTML across the whole corpus; the probe covered two files.
- Whether recovery can follow a pointer into an EX-13.
- The 54-filing comparison behind today's amendment has no artefact on disk.
- Consumers outside this repository.

# U3 `documents/passages/`

Date: 2026-11-04. **`narrative_v2` is frozen and passed its one-time holdout, with defects recorded below.** `narrative_v1` failed its holdout
and is superseded.

## `narrative_v2` holdout result

Ten new filings (13 documents) from issuers not used anywhere else: United Technologies, Northern Trust and Wells Fargo (each with an EX-13),
Caterpillar (2008), Morgan Stanley, Costco, ConocoPhillips, Intuit, Nike and Art's-Way. Labels were written without running the rules and locked
before the single run: 48 section boundaries and 40 placed paragraphs, sha256 `e2d644d9…`. Source sha256 `c2473103…`. No rule changed afterwards.

| Metric | Pass mark | `narrative_v1` holdout | `narrative_v2` holdout |
|---|---|---|---|
| Labelled section starts | >= 0.95 | 34 of 47 (0.723) | **46 of 48 (0.958)** |
| Labelled passages in the right section | >= 0.95 | 37 of 41 (0.902) | **39 of 40 (0.975)** |
| Invariants | 0 problems | 0 | 0 |
| Digests on six Python versions | identical | identical | identical |

**All pass marks are met, narrowly.** One more missed section start would have failed the mark, so this does not show the rate is securely above
0.95. The aim of `narrative_v2` was met: MD&A in an exhibit was found in all three EX-13 filings, and pointers worded in ways I had not seen
resolved. Morgan Stanley's index-style filing also scored 4 of 4 from titles, better than Citigroup did.

### What the labels missed

Read after the run, by checking resolved sections no label covered. These are real defects, and they are recorded, not fixed.

| Defect | Effect | Cause |
|---|---|---|
| **Caterpillar's Item 8 takes Item 9A's content** | It resolves to "Management's Report on Internal Control" just after the Item 9A heading in the primary document. The statements are in an annual report that was not fetched | The title pattern added for Lowe's matches a section that belongs to another item |
| **Wells Fargo's Item 8 starts at the Notes** | Its statements stay under Item 7 | The pointer quotes several captions, and the first that matches wins, not the earliest in the document |
| **"Items 1 and 2" is not read as a label** | ConocoPhillips's business description, 212 of 1,563 passages, stays in `front_matter`, costing the one placement miss and one section miss | The item pattern expects one number |

So **2 of the 4 resolved Item 8s here are wrong.** Treat `pointer_resolved` on Item 8 as unreliable. Resolved Item 7s were right in all three EX-13 filings.

The other labelled miss is arguable: United Technologies's Item 8 starts at the management report, just before the auditor's report I labelled.

### Recommendation

**Accept `narrative_v2` and start U4,** because it met its pass marks and finds MD&A, and U4 can expose `method` and `notes` so callers can see how a section was found. The three defects
are small and belong in a later `narrative_v3`, which would need new holdout filings. Repeating that now would hold up U4 for a modest gain.

## `narrative_v2` development

The scores in this section show fit, because the rules were corrected against these 34 filings, which include `narrative_v1`'s holdout.

### What changed

| Change | Why |
|---|---|
| A pointer is recognised by shape: at most 800 characters of prose, no table, and first text that names another place | The phrase list missed "See" in four of the holdout's filings |
| Legal references such as "Item 408 of Regulation S-K" or "Section 16" do not count as naming a place | Found by reading a sample of what was called a pointer |
| A quoted caption in the pointer is searched first | The filing is saying exactly where to look |
| Title patterns widened: "Results of Operations", "Statement of Consolidated Income", "Management's Report on Internal Control" | Deere and Lowe's |
| "Business" as a fallback title must be the whole title | "Business Environment, Including Competition" was taken for Item 1 at Citigroup |
| The last item ends at the signatures | A short pointer there looked long because its range ran to the end of the document |

### Results

| Check | Pass mark | `v1` on its holdout | `v2` on seen filings |
|---|---|---|---|
| Labelled section starts | >= 0.95 | 34 of 47 (0.723) | 121 of 125 (0.968), supported forms |
| Labelled passages in the right section | >= 0.95 | 37 of 41 (0.902) | 40 of 41 (0.976) |
| Invariants | 0 problems | 0 | 0, on all 34 filings |

The `v2` figures include the same 47 and 41 labels that `v1` failed on. They were written before `v2` existed, but I then wrote `v2` having read
those failures, so the improvement shows the fix works on those filings and nothing more.

The four remaining misses: three are Citigroup, which is read from titles, and one is Lowe's, where Item 8 starts at the report its pointer
quotes, rather than the management report just before it.

In a sample of 24 sections called pointers, 21 were real before I excluded legal references, which addressed two of the three errors.

### Known limits

- **Index-only filings are partial.** Citigroup and Intel list items in a table, and `documents/blocks/` exposes no table text, by design. They are
  read from titles, so they get few sections and the output says so.
- **Annual reports not in the filing's fetched documents stay unresolved.** IBM's stays a pointer, with a note.
- **Everything under "Known limits" below still applies.**

### How the holdout was chosen

Issuers were named in `HOLDOUT_SLOTS_N2` in `annotation/fetch_corpus.py` before any were fetched, weighted toward what had failed. The first six EX-13 tickers I chose had no HTML EX-13
in those years, so I replaced them, before reading any filing. The pass marks were unchanged from `narrative_v1`.

# `narrative_v1`

Frozen, and it failed its one-time holdout on both accuracy pass marks. The other scores in the sections below show fit only.

## Holdout result

Nine new filings (10 documents) from issuers not used anywhere else: Home Depot, UnitedHealth, Citigroup, NextEra, Amazon, Goldman
Sachs, Envela, Deere (2007) and Lowe's (2011, with its EX-13). Labels were written without running the rules and locked before the
single run: 47 section boundaries and 41 placed paragraphs, sha256 `c0c87e97…`. Source sha256 `ec312ab5…`.

| Metric | Pass mark | Seen filings | Holdout |
|---|---|---|---|
| **Labelled section starts** | >= 0.95 | 78 of 78 | **34 of 47 (0.723)** |
| **Labelled passages in the right section** | >= 0.95 | no labels | **37 of 41 (0.902)** |
| Invariants | 0 problems | 0 | 0 |

Of the 47 labels, 45 had a section with the right key, so the sections mostly exist. The failures are in roles and starts.

**The main cause is one missing word.** The pointer pattern lists the wordings seen in development and does not include "See". Lowe's,
Deere, NextEra and Amazon all begin their pointers that way. Those sections stayed `content`, so nothing resolved them. Lowe's MD&A,
which sits in its EX-13, stayed in `exhibit_other`, and Deere's stayed in `item_15`. This one gap touches 11 of the 13 section misses
and 3 of the 4 placement misses.

**Fixing that word would not clear everything.** Deere titles its statements "STATEMENT OF CONSOLIDATED INCOME" and has no
"Management's Discussion and Analysis" heading I could see, and Lowe's Item 8 begins "MANAGEMENT'S REPORT ON INTERNAL CONTROL". None of
these match the title patterns. Citigroup, read from titles, gets Item 1 wrong and leaves its history in `front_matter`. One of its
misses is arguable: Item 7 starts at the MD&A title directly above my labelled "EXECUTIVE SUMMARY".

**What held:** filings with ordinary item headings were exact. Home Depot, UnitedHealth, Envela and Goldman Sachs scored 19 of 19 on
section starts and 20 of 20 on placement, and the invariants held everywhere.

**The lesson:** both failures come from listing wordings seen in development. 78 of 78 on seen filings said little about this. The next
ruleset should recognise a pointer by what it is, a short section with no table of its own that names somewhere else, rather than by
a phrase list.

## What it does

`extract_narrative(documents, form=...)` takes one filing's `UnstructuredDocument`s, primary first, and returns sections and
readable passages. A filing is the unit, because the content an item describes can sit in an exhibit.

| Output | Meaning |
|---|---|
| `Section` | `key` such as `item_7`, `part_ii_item_1a` or, in an 8-K, `item_2_02` (`item_5` before August 2004); `role`, `method`, title, and where it starts |
| `role` | `content`, or `pointer` when the text only says where the content is |
| `method` | `item_heading`, `pointer_resolved`, `title_fallback` or `structural` |
| `NarrativeBlock` | a passage: text, kind, section, `heading_path`, source block IDs and byte span |
| `status` | `ok` for 10-K, 10-Q, 8-K and their amendments; `unsupported_form` keeps every passage and assigns no items |
| `notes` | what the reader should know, such as a pointer that could not be resolved |

Text is never reworded, and every passage traces to blocks, then to byte spans, then to the SEC document's SHA-256. A data table
appears as a passage with empty text, so prose keeps its place around it.

## How sections are found

1. **Labels by shape:** "Item 7", in any of the forms filings use, such as `ITEM 1.BUSINESS` or `Item 1 — Financial statements`.
   A title starting in lower case is a mention, and "continued" lines are not sections.
2. **Contents pages removed:** four or more labels with next to no prose between them are a contents page or a cross-reference
   index.
3. **Canonical order:** the longest run of labels in the form's order is kept, so a stray label cannot start a section. In a
   10-Q this also keeps Part I and Part II apart when numbers repeat.
4. **Pointers:** a short section with no table, whose first text says the content is elsewhere, becomes a pointer.
5. **Resolving pointers:** exhibits are searched first, then later in the primary document. A title often exists only as a running
   page header, so its first occurrence counts. Statements must appear as a cluster of statement headings, because a lone one can
   sit inside a discussion.
6. **Nesting:** a market-risk or risk-factor section inside a resolved discussion stays there and is noted, so it does not cut the
   discussion short.
7. **Fallback:** with fewer than three item labels, sections are read from titles, and the output says so.
8. **8-K:** labels are decimal, such as `Item 2.02` or `ITEM 9.01.`, and only numbers in Form 8-K's item list count. A
   sub-item such as `Item 9.01(d)` is read as its item. A label may run into its first paragraph, or leave its caption to the
   next block. There are no parts, and the longest run in
   ascending order is kept, as above. A label with no prose is a list of items, not a start, when its item comes again later or
   came earlier in a label with prose, so one label of each item stays. This takes the place of step 2, because several short 8-K items in a row would look like a contents page. Form 8-K
   asks for numerical order, but some filings put an item elsewhere, such as Item 8.01 before Item 7.01, or Item 9.01 before
   the last item. A label outside the ascending run is also a start when its item is not already one, it has a caption, it has
   at least 40 characters of prose of its own outside table cells, the label just before it has text of its own, so the two are
   not a list, and it comes before the signatures. An Item 9.01, or old Item 7, whose only content is a list of exhibits needs
   no prose: its caption must say "exhibits", since a table's `Exhibit No.` header can be taken for a caption, and less than 40
   characters of prose may come before a table row that starts with an exhibit number, such as `99.1`, `104`, `Exhibit 99 -`
   or `EX-3.1:`, or holds one alone. Otherwise its text stays in the
   section before it, and a note names the item. Every item is
   `content`: most name an exhibit, which this ruleset does not search, so steps 4 to 7 do not apply. Passages and their
   `narrative_id`s are the same as when 8-K was unsupported; only `status` and the sections changed. With no signatures
   heading after the items, the signatures start at the first block after the last item placed that opens with Form 8-K's
   signing sentence, "Pursuant to the requirements of the Securities Exchange Act of 1934, the registrant has duly caused this
   report to be signed", and is at most 400 characters long. "Section 13 or 15(d) of", "Securities and Exchange Act", "as
   amended", "registrants have" and any report name are accepted. A sentence quoted inside a paragraph, inside quotation
   marks or before a later item is not the start, but a short paragraph opening with it inside the last item, with no heading
   after it, would be. 10-Ks and 10-Qs are not read this way: every development filing prints the heading.
9. **8-K before 23 August 2004:** items were numbered 1 to 12, such as `Item 5. Other Events` or `Item 7(c). Exhibits`. The
   rules have no filing date, so the document decides: any decimal label means step 8 alone, exactly as before, and a document
   with none is read by the old numbering. A whole number is common in other text, so an old label also needs a caption that
   names its item, such as "exhibits" or "financial statements" for Item 7; an annual report's `Item 7. Management's
   Discussion` recast into an 8-K is not a label. Keys are `item_5` and `item_12`, which no decimal item can have, and
   `Section.item` is the filing's own number. 10-K keys look the same, but keys are read per form. The rest of step 8 applies
   unchanged.

Heading paths come from styling alone: a style first seen below the current heading nests, and a style already on the stack closes
what is beneath it. Pieces are joined only across page furniture, with an open sentence and a lower-case continuation, or when a
heading is broken across two lines.

## Results on filings already seen

25 filings: development plus the second holdout, which `unstructured_v2` has already used.

| Check | Result |
|---|---|
| Coverage, text, provenance and structure invariants | 0 problems on all 25 |
| Labelled section starts, supported forms | 78 of 78 |
| Labelled section starts, including TSMC's unsupported 20-F | 78 of 81 |
| Item 7 pointers resolved to their content | all except IBM, whose annual report was not fetched, which is correct |

### Bugs found by reading output

| Found by | Bug |
|---|---|
| Running seen filings | Titles set only as running page headers were invisible, so MD&A was not found in five filings |
| Tracing the design | A market-risk section inside MD&A would have cut the discussion short |
| Reading where labelled paragraphs landed | Chevron's Item 8 began inside MD&A at a lone statement heading |
| The same audit | Walmart's Item 8 was missed, because statements are followed by tables, not prose |
| An existing project test | Literal strings appended to a `warnings` list; these are `notes`, which are not registry warnings |

## Known limits

- **Headings are candidates.** Section detection reads shapes and order, but `heading_path` inherits the roughly 80% heading
  precision from `unstructured_v2`, so some paths contain non-headings.
- **Heading depth is approximate.** Paths come from style order, so depth can be wrong when a filing reuses a style. Their
  correctness is only spot-checked by reading samples, with no labels behind it.
- **Index-only filings are partial.** Intel gets five sections from titles, and everything else stays in `front_matter`.
- **Section ends are simply the next section's start.** A resolved section runs until the next section starts in that document.
- **20-F is unsupported,** by design.
- **8-K items come from the primary document.** On 48 recent 8-Ks from twelve large issuers, every item in SEC's list was
  found (94 of 94). Three more were found: an Item 9.01 that the filing has and SEC's list leaves out. On 11 8-K/As, filed
  2012 to 2026 and all decimal, 20 of 20 matched both ways. On 20 8-Ks filed 2003 to 2004, 32 of SEC's 33 items were found,
  and 32 of the 33 sections found are in SEC's list. Both differences are in SEC's list: JPMorgan's 0000950123-04-008604
  lists Item 9, which its document does not have, and Pfizer's 0000078003-03-000014 has an `Item 7. Exhibits` that the list
  leaves out. By reading, every item the documents have was found, and none was false.
- **An 8-K item out of order needs prose or an exhibit table.** 15 recent 8-Ks that a rough text scan of 675 found out of
  order were read: four have labelled items out of order (Xerox 0001193125-26-026118, Exelon 0001109357-26-000046 and
  Sempra 0001032208-25-000070 put Item 8.01 before 7.01, and Sempra 0001032208-26-000057 puts 8.01 before 5.02), and every
  item in them is placed. The other eleven have their labels in order and were picked by prose naming an item, such as
  "Exhibit 99.1 in Item 9.01". 48 of SEC's 48 items were found, and none more. No sample has an Item 9.01 or old Item 7 out
  of order, so the exhibit-table rule was checked on hand-made shapes, and on the 92 in-order ones in all seven sample groups
  (two filings are in two groups): 67 are recognised, including Hershey's and Coca-Cola's exhibit numbers in cells of their
  own; 24 more have 40 characters of prose or more, often a sentence before the table, so the prose rule would place them;
  and QUALCOMM's 0000936392-02-000149 holds pro forma statements, not a list of exhibits. A data table's rows have no text, so an item listing exhibits in one
  is still noted. Any other out-of-order item with no prose, such as one whose only content is a table, stays in the item
  before it, or in `front_matter`, and a note names it. A label after the signatures is never placed this way.
- **An old 8-K label needs a caption.** `Item 5.` alone, with the prose below it, is not a label: its text stays in the section
  before it. Only a filing whose labels are all missed gets the gap for no item section.
- **Old 8-Ks with rarer items** were measured on 10 HTML 8-Ks from 1999 to 2004 that SEC lists under Items 1, 3, 4, 6, 10 or
  11. 13 of SEC's 17 items were found, and 13 of the 20 sections found are in SEC's list. GE wrote Item 4 as "Changes in
  Registrant's Certifying Auditors", which is now accepted. Every other difference is in SEC's list: three Pfizer 8-Ks that
  SEC lists under Item 1 or 3, and Bank of America's 0000895527-03-000090 under Item 11, label their text `Item 5. Other
  Events`, and Item 7 exhibits that SEC leaves out are found in GE's 0000040545-04-000031 and Pfizer's
  0000078003-01-500008 and 0000078003-99-000034. Items 1, 2, 4, 5, 6, 7 and 10 were seen labelled.
- **Old 8-Ks with the rarest items** were measured on 7 HTML 8-Ks from 1999 to 2004 that SEC lists under Items 3, 8 or 11. 12
  of SEC's 15 items were found, and 12 of the 16 sections found are in SEC's list. Item 3 "Bankruptcy or Receivership" was
  found in United's and NRG's, and Item 11 "Temporary Suspension of Trading Under Registrant's Employee Benefit Plans" in
  Goodyear's and PG&E's; PG&E writes "Benefits Plans", which an Item 11 caption now accepts without "suspension". Every
  difference is in SEC's list: Pfizer's 0000078003-99-000034 (Item 3), Bank of America's 0000895527-03-000090 (Item 11) and
  Hershey's 0000891836-02-000459 (Item 8) label their text `Item 5. Other Events`, and Pfizer's `Item 7` is not in the
  list.
- **Old 8-Ks under Item 8** were searched for in the 8-Ks of the first 600 companies in SEC's ticker file, and only 3 HTML
  8-Ks filed before 23 August 2004 have Item 8 in SEC's list. 2 of SEC's 4 items were found, and 2 of the 7 sections found
  are in SEC's list. Only Roper's 0000882835-03-000008 labels Item 8, as `ITEM 8. CHANGE IN FISCAL YEAR`, and it is found;
  its Items 9, 12 and 7 are labelled but not in SEC's list. Emerson's 0000950138-02-000132 labels only `Item 9. Regulation
  FD Disclosure` and says nothing of a fiscal year, and Hershey's 0000891836-02-000459 labels Items 5 and 7. 5 more, from
  companies 600 to 2,500, were measured: 7 of SEC's 9 items were found, and 7 of the 10 sections found are in SEC's list.
  ViaSat's 0000936392-03-001135, Rambus's 0001012870-03-001922 and Avnet's 0000950153-03-001839 label `Item 8. Change in
  Fiscal Year`, and each is found. Dillard's 0000028917-02-000027 labels only Items 7 and 9, and Gap's
  0001193125-04-098237 only Items 5 and 7; neither says "fiscal year". So Item 8 was seen labelled four times, always in
  Form 8-K's own wording, and no other caption for it was seen.
- **Old 8-K/As** were measured on 6 filed 2002 to 2004: 10 of 10 items matched both ways.
- **A signatures heading may be spaced apart.** In every form it is also read with its first letter set apart, as
  `S IGNATURES`, or with every letter apart, as `S I G N A T U R E S`. No other split counts, so `S I GNATURES` and
  `SIGNA TURES` are not the heading. Amazon's 0001193125-08-015472 prints `S IGNATURES`, so its signatures and exhibit index
  fell in Item 9.01 and now start the signatures section. It is the only split heading in the 137 8-K sample documents and the
  16 development filings, so no other output changed. No 8-K item label was seen split, such as `I TEM 9.01`, so none is read.
  A first letter in a block of its own, `S` then `IGNATURES`, is read as one heading when the two adjacent heading or text
  blocks join to one; no sample has it.
- **Signatures with no heading start at the signing sentence, in 8-Ks only.** Seven sample 8-Ks print none: Caterpillar's
  0000018230-04-000494 goes straight to the sentence, and six PG&E 8-Ks in the out-of-order group set `SIGNATURES` and their
  signers inside a data table, with the sentence as a note between its parts. Their signature blocks were in the last item
  and now start the signatures section at the sentence, as does Rambus's 0001012870-03-001922; PG&E's heading stays in
  Item 9.01's table passage. No item section moved, and no passage text or `narrative_id` changed; only the passages from
  the sentence on moved from the last item to `signatures`. Dillard's 0000028917-02-000027 sets Item 9, the
  signatures and its exhibit index in one block, so they stay in Item 9.
- **Labels are mine and unreviewed.** There are 78 section labels across the supported filings here.

## How the holdout was set up

Issuers were named in `HOLDOUT_SLOTS_U3` in `annotation/fetch_corpus.py` before the rules were frozen. Citigroup was included deliberately,
because it uses a cross-reference index, as Intel does.

Pass marks, set before any of these filings was fetched:

| Metric | Pass mark |
|---|---|
| Labelled section starts | >= 0.95 |
| Labelled passages in the right section | >= 0.95 |
| Invariants | 0 problems |
| Digests on six Python versions | identical |

The procedure is the same as before: fetch, label without running the rules, lock the labels, and run once.
The U3 holdout script refuses any source other than the frozen hash, and refuses a second run.

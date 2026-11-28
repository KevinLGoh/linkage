# Relationship annotation

Started 27 November 2026 · KG

**Labelling stopped on 28 November 2026** ([`PLAN.md`](PLAN.md), second amendment). This file is kept as the definition of the labels already made: the three relationship sheets and the resolution sheet scored in [`FEASIBILITY.md`](FEASIBILITY.md). Nothing more is labelled under it.

This file defines the relationships that Phase 0 and Phase 1 label, and how to label them. The labels measure extraction
precision and recall (see [`PLAN.md`](PLAN.md), Annotation). The first set is about 150 passages from the semiconductor
corpus in [`FEASIBILITY.md`](FEASIBILITY.md): 167 rows.

## What a label says

A label records what **the passage itself** says about one relationship between the filing's issuer and one counterparty.
It never uses outside knowledge. If the passage says "our largest customer" without a name, the counterparty is unknown,
even if you know who it is.

| Field | Values | Meaning |
| --- | --- | --- |
| counterparty | Name as written | The other company, copied from the passage, such as `Apple Inc.` or `WT Microelectronics`. Write `unnamed` when the passage gives no name, such as "one customer" or "Customer A". |
| role | `customer`, `supplier`, `subsidiary`, `parent`, `competitor`, `partner` | What the counterparty is **to the issuer**. `customer` means the counterparty buys from the issuer: issuer supplies-to counterparty. `supplier` means the counterparty sells to the issuer: counterparty supplies-to issuer. |
| status | `current`, `past`, `terminated`, `proposed`, `negated`, `unclear` | As of the period the filing covers. `past` means the passage reports an earlier period only. `terminated` means it says the relationship ended. `proposed` covers agreements not yet completed. `negated` means the passage says there is no such relationship. |
| exposure | `12% revenue`, `35% receivables`, `10-15% revenue`, `major`, `named`, or blank | The strongest weight the passage gives. Give the base, revenue or receivables, as the passage states it. Use `major` for qualitative importance ("a significant customer"), `named` for a name with no weight, and leave it blank when nothing is said. |
| quote | Exact words from the passage | The shortest stretch of the passage that supports the label. It is checked against the filing. |

Customer-of is not a separate relationship: a `customer` label and a `supplier` label in the other firm's filing are the
same link seen from its two ends. Label each filing from its own issuer's point of view.

**Contract manufacturers and distributors.** Foxconn, Pegatron, Avnet, Arrow and the like are labelled as `customer` when the
passage says they buy from the issuer. If the passage names the end customer they buy for, label that firm as a second
`customer` with its own quote, and say in the notes that it is the end customer.

**Several percentages.** Label the most recent period the passage gives. If it gives a figure only for an earlier year and
makes no separate present-tense claim about that firm, the status is `past`. If it separately confirms the current
relationship, label it `current | named`; an earlier year's figure is not the current relationship's exposure.

**Groups.** "Customers A and B together accounted for 30%" is two `unnamed` labels with exposure blank and the shared figure in
the notes.

- One share split across several named firms is also a group: label each firm, but leave each exposure blank unless the
  passage assigns a figure to it with wording such as `respectively` or `each`.
- A group followed by a threshold such as "A, B and C accounted for more than 10%" gives that threshold to every firm,
  unless wording such as `together`, `collectively`, `combined` or `aggregate` makes it a shared figure.
- When a group is followed by figures paired with years, the figures describe the group in those years; they are not
  assigned to the firms in order. Label every firm with blank exposure, and use the most recent year to date the claim.

## The sheet

`linkgraph/annotation/labels/relations_dev.csv` has one row per passage. Fill in only the last two columns.

| Column | Filled by | Meaning |
| --- | --- | --- |
| `row_id` … `text` | Sampler | Where the passage comes from, and its text. What the rules proposed is left out, so it cannot steer the label. |
| `relationships` | You | One entry per relationship, separated by ` ;; `. Each entry is `counterparty | role | status | exposure | quote`. Write `none` when the passage states no relationship. Leave it blank only for a row you have not labelled yet. |
| `notes` | You | Anything unusual: an end customer, a shared figure, or a passage you found ambiguous |

Example entry: `Apple Inc. | customer | current | 25% revenue | Apple Inc. accounted for 25%`.

For table rows (frame `tables`), label one entry per firm a row names, and quote the row as it appears between the `||`
separators, such as `Lam Research Corporation 55.1 % 59.8 % 53.3 %`. Rows such as "Customer A" are `unnamed`.

For subsidiary-list rows (frame `ex21`), write one entry, `subsidiaries | subsidiary | current | | <count>`, where the count
is how many entities the list names, and add a note if the list gives ownership percentages.

Check a finished sheet with:

```bash
python3 -m linkgraph.annotation.check_relations
```

It checks the syntax and the allowed values, and that every quote is in its passage and every passage is in the pinned
filing. It does not check whether a label is right.

## Frames

The sheet mixes seven frames, because each measures something different.

| Frame | Rows | Drawn from | Measures |
| --- | --- | --- | --- |
| `rule_named` | 40 | Concentration passages where the text rules found a name | Precision of the rules |
| `rule_unnamed` | 25 | Concentration passages where the rules found no name | Names the rules miss, and anonymous disclosures |
| `hard` | 30 | Passages with words for ended, proposed, negated or supplier-side relationships | The plan's hard cases |
| `random` | 40 | The remainder: passages in Items 1, 1A, 7 and 8 that none of the frames above caught | Recall: relationships no filter looks for |
| `ex21` | 10 | Whole subsidiary lists | The owns relationship |
| `rules_v2` | 12 | Passages where only the extractor in `extract/rules.py` finds a candidate, added after it gained supplier and list patterns | Precision of those patterns |
| `tables` | 10 | Customer tables: the sentence that introduces the table, then each row, separated by `||` | Names read from table rows |

The frames are strata of very different sizes: the 40 `rule_named` rows stand for 58 passages, the 40 `random` rows for
19,865, and the 10 `tables` rows for 23 tables. `labels/relations_dev_pools.json` keeps each stratum's size, and `score_relations` weights its pooled figures by them;
figures by frame are unweighted. The `random` frame is small, so its recall figure is rough. The plan's end-to-end recall
set, whole documents labelled independently, comes in Phase 1.

## Holdout

Five of the 23 businesses are held out, drawn from the business list with seed 20261127 before any passage was sampled:
see `HOLDOUT_SEED` in `relations_sheet.py`. Registrants of one business stay together, so Avago, Broadcom Ltd and
Broadcom Inc. are one business, and so are both Marvell registrants. No row in the development sheet comes from a holdout
business, and no rule or prompt may be tuned on one.

The holdout sheet, `labels/relations_holdout.csv` (103 rows, `h001` onwards), was drawn on 27 November 2026 with
`relations_sheet --draw-holdout`, from the same frames, after the rules were frozen. Its pool sizes and the frozen rules'
hash are in `labels/relations_holdout_pools.json`. The frozen rules' predictions on the development sheet are in
`labels/predictions_rules_frozen.json`. Nobody had read its passages before it was labelled. Label it exactly like the
development sheet, then score it once. A rule changed after that needs a new holdout. While the rules were being finished, extraction output from the whole corpus, holdout filings included, was
inspected for faults. No rule was changed on what only holdout filings showed; those faults are listed in `FEASIBILITY.md`
and wait until the holdout has been scored. It was scored once on 27 November 2026, with the owner's labels; it is now used.

The text rules in `measure_semis.py` were written while reading candidate strings from all 69 filings, the holdout ones
included. So was one change to `extract/rules.py`: dropping "revenue from", after a count of candidates over the whole
corpus. Later filter changes looked at development filings only. The first holdout score is therefore slightly optimistic.
Rules changed from now on are tuned on development rows only.

## Second annotator

The plan asked for a second annotator on a subset. Its second amendment removed that, and none reviewed any row. Had there been one: labels by anyone else go in a separate file with the same columns, and
`check_relations --compare OTHER.csv` reports where the two disagree. Disagreements are kept, not resolved silently.

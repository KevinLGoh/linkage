# Plain-text exhibits: ruleset plaintext_v2

Exhibits filed before about 2001 are often typed text (`.txt`) inside SEC's SGML wrapper. `documents/blocks/text.py` reads
them with block rules of their own, under the ruleset name `plaintext_v2`. The HTML rules (`unstructured_v3`) and the passage
rules (`narrative_v3`) are not changed, and no HTML output changes.

`plaintext_v2` replaces `plaintext_v1`, which was in use for one week and whose identifiers nothing stored. The fixes below give
other blocks for the same bytes: a signature label that was a `page_artifact` is now content at the same span, a table read
as one column now has two, and a paragraph split at a page break is now one block. A change in rules is a new ruleset, so that
a `block_id` never names two different blocks.

## Where it is used

Only on the opt-in exhibit path: `load_exhibits`, `load_exhibit` and `exhibit_narrative` choose `extract_text` for a document
whose listed name ends in `.txt`, and `extract` for any other. The choice is made by name, because the old EDGAR table markup
in a text file would pass for HTML. `load` never reads a plain-text document: a plain-text EX-13 is not listed for it, and a
filing with no primary HTML document is still refused. PDF exhibits and any other kind are not read; `load_exhibits` names
each one in a note, and `load_exhibit` refuses it.

## Rules

The rules read the shape of the text only, and are deterministic.

- **Decoding and spans.** The bytes are decoded as for HTML (`tree.decode`: UTF-8, else cp1252, else Latin-1). Lines are split
  on the bytes, so each span is an exact byte range in the document's content. A line ends at LF, with any CRs before it, or
  at a lone CR, so CRLF, LF and CR-only files give the same blocks. A form feed starts a new page.
- **Not content.** SEC's wrapper (`<DOCUMENT>`, `<TYPE>`, `<SEQUENCE>`, `<FILENAME>`, `<DESCRIPTION>`, `<TEXT>`, `<PAGE>`, with
  the header fields' values) and the old EDGAR table markup (`<TABLE>`, `<CAPTION>`, `<S>`, `<C>`, `<FN>`, `<R>`) are excluded
  as `non_content`. So are ruling lines of dashes, equals signs or underscores.
- **Paragraphs.** Blank lines, page breaks and ruling lines separate chunks. In a chunk, a line that reaches the measure (the
  90th percentile of where lines end, less 15 columns, and at least column 50) goes on into the next line, and so does a line
  reaching column 50 whose open sentence the next line takes up in lower case. In a list, where most lines are short, a full
  line goes on only into an indented line under it, so each name of a subsidiary list is its own block. A rule in pieces under
  column labels stays with its table. A paragraph, line or list item that leaves a sentence open at a page break with nothing
  printed at it, and a chunk that takes it up in lower case at the top of the next page, are one block with the signal
  `across_page_break`, as two passages are joined across a printed page number.
- **Headings.** A single line of at most 100 characters is a heading when it is underlined by a ruling line that ends where
  its words end, starts like "ARTICLE I" or "Section 2", is centred, or is all capitals (in a list, only its first line).
- **Page artifacts.** A page number such as `1`, `A-1`, `- 3 -` or `iv` at a page's top or bottom, and a short line repeated
  at the top or bottom of at least half the pages (and at least four times), are `page_artifact` blocks. A line to fill in is
  never a repeated header: one ending in `:` or `_`, or one that is only "By", "Name", "Printed Name", "Title", "Its", "Date",
  "Signature", "Witness" or "Attest" before a colon, as on the signature pages of a long contract.
- **Tables.** Everything between `<TABLE>` and `</TABLE>` is one `table` block. Outside that markup, three or more lines
  whose fields share a gutter of two or more spaces are one too (two spaces after a sentence do not count). Unlike an HTML
  table, a plain-text table keeps its words in its block, so its passage can be quoted.
- **Other blocks.** A line starting with `*` is a footnote, and so is a note such as `(1)` or `(A)` straight under a table; a
  bullet starts a list item; the rest are paragraphs, or `text` for short lines.

A block's text is its span less the exclusions inside it, with every run of white space made one space. The block invariants
(`blocks/invariants.py`) check plain text without stripping markup or entities, include table blocks in the round trip, and
count each table's characters once, in its text.

## Tables and citations

`verify_citations` checks a quote against a plain-text table passage's text, as for prose. `read_table` with `exhibit`
splits a plain-text table into columns where every row leaves a gutter of two or more spaces, and takes lines above a ruling
line at its top as the column labels. A dot leader, a run of two or more dots or of dots and spaces, counts as gutter, since it
often runs straight into a page number; a single period after a word is kept. Where a leader is typed straight after one of a
few abbreviations ("Inc", "Ltd", "Co", "Corp", "Pty", "Bhd", "Etc" and the like) or after a word with a period inside, such as
"B.V", its first dot is kept as the word's own. A name wrapped onto more lines is one row: a line with only its first column
filled goes on into the indented lines under it until one fills the other columns, or else ends the row above when it is
indented further or the row's name is left open (after "of", "de", "and", a comma or a hyphen). A label ending in `:` is a
row of its own, and two lines that both fill another column are never joined. Scales, currencies and warnings are not read.

## Measured on the saved samples

The 41 plain-text EX-21 and EX-10 documents of 12 10-Ks filed before 2002 give 6,709 passages and 74 table blocks, and every
block and passage invariant holds. Under `plaintext_v1` they gave 6,635: 76 signature labels ("Title:", "Printed Name:",
"By:") were left out as page headers and are now passages, and the 2 paragraphs split by a page break with no page number are
now one each. Of the 31,098 printed lines, 749 lie in page numbers and repeated page headers (825 before), and every other line
is found whole in the passage that holds it. Of 23,989 pairs of adjacent lines, 910 fall in two passages: nearly all are two
entries of a list, an address or a signature block. Of 9 pairs of adjacent blocks that leave a sentence open and go on in
lower case, all are on one page, as under `plaintext_v1`: 5 are a sentence split in two, the rest list entries, an address and
a blank to fill in.

`read_table` gives rows for 73 of the 74 tables (72 before): a contents table whose leaders run into the page numbers is now
two columns. The last is a notice address set in `<TABLE>` markup, whose "Attention:  General Counsel" covers the gap between
its two columns; it is not a grid, so it has no rows. Of the 46 printed lines with only the first column filled, 42 are now
joined into the row of their name, leaving 1,843 rows. The other 4 are 2 labels, one subsidiary with no jurisdiction printed,
and one wrapped name, "Farmaceuticos, Limitada", whose first line does not show it goes on. 68 cells keep a final period that
`plaintext_v1` dropped with the leader, such as "Apple Japan Inc.", "IBM Australia Ltd." and "Apple Computer B.V."; every
word that loses one is an ordinary word such as "Loans" or "Agent". The 8-K samples from before 2004 hold no plain-text
EX-99.

## Limits

- Whether a period belongs to the word or to a leader typed straight after it is read from the short list of abbreviations
  above, so an abbreviation not on it, such as "Pvt", loses its period when a leader is typed straight after it.
- A child row of an indented list of subsidiaries that prints no jurisdiction is joined into its parent's row, as a wrapped
  name would be; a parent printing none takes the indented child under it. Neither is in the samples.
- In a contents table whose section numbers are a column of their own, a title wrapped onto a second line stays two rows.
- A paragraph split at a printed page number is joined only in its passage, by `documents/passages/`; one split at a page break
  with nothing printed is joined in its block. A short footer that is not repeated enough to be a page header, with a sentence
  taken up in lower case after the break, would be joined to it.
- A signature label set in the middle of the page is a centred heading, as any other centred line is.
- A sentence the source splits within a page, at a line short of column 50 or across a blank line, stays two blocks and two
  passages.

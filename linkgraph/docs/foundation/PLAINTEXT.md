# Plain-text exhibits: ruleset plaintext_v3

Exhibits filed before about 2001 are often typed text (`.txt`) inside SEC's SGML wrapper. `documents/blocks/text.py` reads
them with block rules of their own, under the ruleset name `plaintext_v3`. The HTML rules (`unstructured_v3`) and the passage
rules (`narrative_v3`) are not changed, and no HTML output changes.

`plaintext_v3` replaces `plaintext_v2`, which was in use for one day and whose identifiers nothing stored. Its fixes give
other blocks for the same bytes: a sentence the typist broke early inside a paragraph, and one left visibly open across a
blank line, are now one block where they were two. `plaintext_v2` had replaced `plaintext_v1` for the same reason: a signature
label that was a `page_artifact` became content at the same span, a table read as one column got two, and a paragraph split
at a page break became one block. A change in rules is a new ruleset, so that a `block_id` never names two different blocks.
The fixes to reading a table's rows (`read_table`) give no other blocks, so they alone would not need a new name.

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
  reaching column 50 whose open sentence the next line takes up in lower case. Outside a list, so does a shorter line straight
  after a full one, which the typist broke early. In a list, where most lines are short, a full line goes on only into an
  indented line under it, so each name of a subsidiary list is its own block. A rule in pieces under column labels stays with
  its table. A paragraph, line or list item that leaves a sentence open at a page break with nothing printed at it, and a chunk
  that takes it up in lower case at the top of the next page, are one block with the signal `across_page_break`, as two
  passages are joined across a printed page number. On one page, a block left visibly open (after a comma, a word in lower case
  or a blank to fill in) and a chunk that takes it up in lower case after blank lines only are one block with the signal
  `across_blank_line`, unless the chunk starts with a lettered entry such as "d." or "iv)".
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
often runs straight into a page number; a single period after a word is kept. Where a leader is typed straight after an
abbreviation, its first dot is kept as the word's own: after one of a few common ones ("Inc", "Ltd", "Co", "Corp", "Pty",
"Etc" and the like), a word with a period inside, such as "B.V", or a capitalised word of two to four letters with no vowel,
such as "Pvt", "Kft" or "Srl", which no English word is. Letter case keeps "LLC" and "GmbH" bare. A name wrapped onto more
lines is one row: a line with only its first column filled goes on into the indented lines under it until one fills the other
columns, or else ends the row above when it is indented further, the row's name is left open (after "of", "de", "and", a comma
or a hyphen), or, in a table whose rows are mostly set apart by blank lines, it is set solid under the row. In a table of
three or more columns, a row whose last column is empty, as a contents entry whose title wraps before its page number, takes
the lines under it that go on in the column it ended in with the first column empty, until the last column fills; lines above
the first row to fill the first column are column labels and are left as printed. A label ending in `:` is a row of its own,
and otherwise two lines that both fill another column are never joined. Scales, currencies and warnings are not read.

## Measured on the saved samples

The 41 plain-text EX-21 and EX-10 documents of 12 10-Ks filed before 2002 give 6,705 passages and 74 table blocks, and every
block and passage invariant holds. Under `plaintext_v2` they gave 6,709: 4 sentences split in two on one page are now one block
each, 2 broken early inside a paragraph and 2 left open across a blank line, one of them before a blank to fill in. Under
`plaintext_v1` they gave 6,635, with 76 signature labels left out as page headers. Of the 31,098 printed lines, 749 lie in page
numbers and repeated page headers, and every other line is found whole in the passage that holds it. Of 23,989 pairs of
adjacent lines, 908 fall in two passages (910 before): nearly all are two entries of a list, an address or a signature block.
Of the 5 pairs of adjacent blocks left that leave a sentence open and go on in lower case, all on one page, none is a sentence
split in two: 3 are entries of a list (one a lettered entry "d."), and 2 are an address followed by "or to the Executive:" or
"with a copy to:".

`read_table` gives rows for 73 of the 74 tables, 1,833 rows in all (1,843 under `plaintext_v2`). The last is a notice address
set in `<TABLE>` markup, whose "Attention:  General Counsel" covers the gap between its two columns. It is left with no rows:
its lines are two labels, the executive's address and a line of the company's address, not a grid, and reading them as label
and value would make "Attention:" a peer of "IF TO THE COMPANY:" when it is part of that address. Its passage holds every word,
so it can be quoted. Of the printed lines with only the first column filled, 3 are left as rows of their own: 2 labels and one
subsidiary with no jurisdiction printed. "Farmaceuticos, Limitada", set solid under its name in a table spaced by blank lines,
is now joined. 7 entries wrapped in a column with the last column empty are now one row each: 4 contents titles (one of them a
lettered item with no section number) and 3 periods of a covenant schedule, one of them over four lines. 76 leader runs typed
straight after a word keep its period (74 before): "IBM Romania Srl." and "Magyarorszagi Kft." are new. The 559 that lose one
follow an ordinary word such as "Loans" or "Agent", a figure, or a name not written with a period, such as "GmbH", "AB", "A/S"
or "FZE". The 8-K samples from before 2004 hold no plain-text EX-99.

## Limits

- Whether a period belongs to the word or to a leader typed straight after it is read from the shape of the word, as above. An
  abbreviation with a vowel that is not on the list, such as "Ind" or "Intl", or one in capitals that is not on it, such as
  "PVT" or "KFT", loses its period when a leader is typed straight after it, and a capitalised word with no vowel that a name
  writes without a period gains one.
- A child row of an indented list of subsidiaries that prints no jurisdiction is joined into its parent's row, as a wrapped
  name would be; a parent printing none takes the indented child under it. Neither is in the samples.
- A wrapped name set solid under its row is joined only where most rows are set apart by blank lines; in a table set solid
  throughout, one whose first line does not show it goes on stays a row of its own. Where rows are set apart, an entry with
  only its first column printed and set solid under another row is joined to it.
- In a table of three or more columns, a line with the first column empty that fills the column where the row above, with no
  last column, ended is joined to it, even where it is a row of its own with nothing printed in its first column.
- An entry of a list left open after a comma or a word in lower case, or a line ending in a blank to fill in, such as a line
  to sign on, is joined to a chunk set after a blank line that starts in lower case with no lettered mark such as "d.", as a
  sentence would be. In the samples it joins only the 2 sentences counted below.
- A paragraph split at a printed page number is joined only in its passage, by `documents/passages/`; one split at a page break
  with nothing printed is joined in its block. A short footer that is not repeated enough to be a page header, with a sentence
  taken up in lower case after the break, would be joined to it.
- A signature label set in the middle of the page is a centred heading, as any other centred line is.
- A sentence the source splits within a page stays two blocks and two passages where the line before the split is short and not
  straight after a full line, as the first line of a paragraph, where it is left open across a blank line in a way that does
  not show (after a figure or a capitalised word), or where it goes on in a lettered entry such as "d.".

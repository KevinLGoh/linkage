# Plain-text exhibits: ruleset plaintext_v1

Exhibits filed before about 2001 are often typed text (`.txt`) inside SEC's SGML wrapper. `documents/blocks/text.py` reads
them with block rules of their own, under the ruleset name `plaintext_v1`. The HTML rules (`unstructured_v3`) are not changed,
and no HTML output changes.

## Where it is used

Only on the opt-in exhibit path: `load_exhibits`, `load_exhibit` and `exhibit_narrative` choose `extract_text` for a document
whose listed name ends in `.txt`, and `extract` for any other. The choice is made by name, because the old EDGAR table markup
in a text file would pass for HTML. `load` never reads a plain-text document: a plain-text EX-13 is not listed for it, and a
filing with no primary HTML document is still refused. PDF exhibits and any other kind are not read; `load_exhibits` names
each one in a note, and `load_exhibit` refuses it.

## Rules

The rules read the shape of the text only, and are deterministic.

- **Decoding and spans.** The bytes are decoded as for HTML (`tree.decode`: UTF-8, else cp1252, else Latin-1). Lines are split
  on the bytes, so each span is an exact byte range in the document's content. CRLF and LF give the same blocks. A form feed
  starts a new page.
- **Not content.** SEC's wrapper (`<DOCUMENT>`, `<TYPE>`, `<SEQUENCE>`, `<FILENAME>`, `<DESCRIPTION>`, `<TEXT>`, `<PAGE>`, with
  the header fields' values) and the old EDGAR table markup (`<TABLE>`, `<CAPTION>`, `<S>`, `<C>`, `<FN>`, `<R>`) are excluded
  as `non_content`. So are ruling lines of dashes, equals signs or underscores.
- **Paragraphs.** Blank lines, page breaks and ruling lines separate chunks. In a chunk, a line that reaches the measure (the
  90th percentile of where lines end, less 15 columns, and at least column 50) goes on into the next line, and so does a line
  reaching column 50 whose open sentence the next line takes up in lower case. In a list, where most lines are short, a full
  line goes on only into an indented line under it, so each name of a subsidiary list is its own block. A rule in pieces under
  column labels stays with its table.
- **Headings.** A single line of at most 100 characters is a heading when it is underlined by a ruling line that ends where
  its words end, starts like "ARTICLE I" or "Section 2", is centred, or is all capitals (in a list, only its first line).
- **Page artifacts.** A page number such as `1`, `A-1`, `- 3 -` or `iv` at a page's top or bottom, and a short line repeated
  at the top or bottom of at least half the pages (and at least four times), are `page_artifact` blocks.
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
splits a plain-text table into columns where every row leaves a gutter of two or more spaces, takes lines above a ruling
line at its top as the column labels, and drops dot leaders. Each printed line is a row, so a name wrapped onto two lines is
two rows. Scales, currencies and warnings are not read.

## Measured on the saved samples

The 41 plain-text EX-21 and EX-10 documents of 12 10-Ks filed before 2002 give 6,635 passages and 74 table blocks, and every
block and passage invariant holds. `read_table` gives rows for 72 of the 74 tables. Of their 31,098 printed lines, all but 229,
which are page numbers and repeated page headers, are found whole in one passage. Of 23,989 pairs of adjacent lines, 910 fall
in two passages: nearly all are two entries of a list, an address or a signature block, and 7 are a sentence split in two,
2 of them by a page break with no page number. The 8-K samples from before 2004 hold no plain-text EX-99.

# U4 narrative tools

Date: 2026-11-04. Three tools, on `unstructured_v3` and `narrative_v3`, whose rules are those of `unstructured_v2` and `narrative_v2`.

## The tools

| Tool | Purpose |
|---|---|
| Section list | List sections, and how each was found, before reading |
| Passage pages | Return passages in filing order, for one section or the whole filing, a page at a time |
| Passage read | Return one passage by ID with the passages around it |

Search is U5. Passages are exact text. A data table appears as a passage of kind `table` with empty text, marking its place, and
figures remain the job of the facts extraction step.

## How a filing is loaded

`documents/loader.py` takes the filing record from `sources/sec/filings.py`, fetches the primary document and the filing's index page, fetches any
HTML EX-13 the page lists, and runs both pipelines.

- **It sits outside `documents/passages/`** because that source is frozen and hash-checked, and loading is not a ruleset concern.
- **Failure is partial and reported.** If the index page or an exhibit cannot be read, the primary document is still served, and `notes`
  says what is missing.
- **Results are cached in-process for 4 filings,** because parsing a large filing takes seconds and a reader asks for many passages.

## Safety

- **Filing text is data.** Issuers write it, so it can contain text addressed to a model. Every result carries a `content_notice`, and the
  text is returned unchanged. The notice is advice to the model and cannot enforce anything, so an agent using these tools still needs its own
  handling of untrusted text.
- **No URLs or paths.** Tools take an accession and identifiers. Documents come only from the filing's own index, and an exhibit name that is
  not a plain file name is ignored. A test checks the parameter names.
- **Output is bounded.** Pages hold at most 500 passages and about 60,000 characters, and context is at most 25 passages each way. A page always
  returns at least one passage, so paging cannot get stuck.

## Showing how far to trust a section

`narrative_v2` passed its holdout with recorded defects, so results expose what a caller needs to judge them. Each section gives `role` and `method`,
`notes` lists what could not be resolved, and the Item 8 limit is stated in the tool description.

## Surface changes

The tool table grows from four tools to seven, and the package exports them. The tool schema is regenerated from the function signatures. The old tests
pinning exactly four tools now pin the seven: an intended change, and these still fail on any unplanned one.
The architecture test classifies `documents/loader.py` so it can read `sources/sec/`, `documents/blocks/` and `documents/passages/` but not `tables/` or `xbrl/`.

## Tests

The tools' test runs offline against a fake SEC, and also serves Sherwin-Williams from corpus bytes through the tools, which must give the
frozen pipeline's exact digest and find MD&A in its exhibit.

**Live check:** on 2026-11-04 the section list ran against SEC for Sherwin-Williams, through the real filing lookup and index page. It found both documents and resolved MD&A to the exhibit. The first run exposed that
SEC's responses differ per fetch, which led to [V3_IDENTITY.md](V3_IDENTITY.md). After that fix, the live digest matched the pin. This is one filing, and the passage pages and passage read have run only through the offline route, not against SEC.

## Known limits

- Everything recorded for `narrative_v2` applies, because the rules are unchanged: resolved Item 8 starts are unreliable, "Items 1 and 2" is not read as a label, and index-only
  filings get few sections.
- `narrative_id` changes with the ruleset, by design. A stored ID from an older ruleset is refused with the reason, not silently matched.
- The cache lives in one process and holds parsed filings, so a large filing uses memory until it is evicted.
- `annotation/fetch_corpus.py` and `documents/loader.py` each have an index-page reader. They are kept apart because the product must not import tooling.

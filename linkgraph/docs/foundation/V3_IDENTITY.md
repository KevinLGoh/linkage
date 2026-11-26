# `unstructured_v3` and `narrative_v3`: identity only

Date: 2026-11-04. These rulesets change what identifies a filing, and nothing else. Their accuracy results are those of `unstructured_v2` and
`narrative_v2`, because every block and passage is identical.

## The problem

The first live run of the U4 tools read different bytes from the pinned corpus. A read-only comparison found the cause: **SEC's servers put one
`<script>` element with a random path near the end of every response.** All 51 pinned documents carry exactly one, within 200 bytes of the end.

So the SHA-256 of the received bytes identifies a response, not a filing. Block and passage IDs were built on it, with three consequences:

| Consequence | Effect |
|---|---|
| Passage IDs were not stable | An ID saved today could be refused once the cache expired and the filing was fetched again |
| Digests did not reproduce | "Same filing, same digest" held only within one fetch |
| The corpus could not be rebuilt | `fetch_corpus.py` refused any refetched file, since its bytes never match the pin |

## The fix

`sources/sec/delivery.py` defines `content_sha256`: the hash of the document without that script.

- **Two hashes, both kept.** `sources` still records the raw SHA-256 of the bytes received, which is true provenance. `content_sha256` is the identity.
- **IDs and digests use content.** Documents are parsed without the script, so its random path cannot reach anything derived from them.
- **Removal is strict.** It takes exactly one element in exactly this form, followed only by closing tags and whitespace. Anything else leaves the bytes untouched, so a
  change in what SEC serves cannot remove content. `delivery_script_removed` records the outcome, and the tools add a note when no script was recognised.
- **Corpus checks compare content.** `manifest.json` keeps the first response's raw hash as a record and adds `content_sha256`, so a filing can be fetched again.

## Why no new holdout

A holdout tests whether rules generalise, and no rule changed. That is a claim to prove, so I compared `narrative_v3` and `unstructured_v3` with a snapshot of the previous code:

| Check | Result |
|---|---|
| Blocks: order, type, text, span, DOM path, signals, tables | identical on all 51 documents (72,407 blocks) |
| Exclusions, apart from the delivery script's own empty entry | identical on all 51 |
| Passages: text, kind, section, role, heading path, span, source blocks | identical on all 44 filings (61,857 passages) |
| Sections and notes | identical on all 44 |
| Simulated second fetch of every document, with a different random path | same digest, block IDs and narrative digest on all 51 |

The holdout runners stay pinned to their `v2` results and source hashes, and they refuse to run again.

## What is not proved

- **Stability over time** is not yet shown. The live recheck below matched, using raw bytes that differ from the corpus's, but those bytes came from one response. A run after the cache has expired, against a new response, is still the stronger test.
- **SEC could change this script at any time.** The strict match would then leave it in place, and the note says so. IDs would then vary per fetch again until the pattern is updated. That failure is visible and safe,
  but it is still a failure.
- **Other per-response differences** could exist in documents I have not fetched twice. Only Sherwin-Williams has a compared pair, and its first difference was inside this script. A difference in any other document would show as a
  changed digest.

## Other things this touches

- **The provenance of extracted facts** records raw hashes too. They are accurate as records of what was received, but they should not be used to decide two fetches are the same filing. This has not been reviewed, and is out of scope here.
- **The real-filings test** now accepts a re-fetched corpus file, but its own lock on other SEC responses still compares raw hashes, and asks for a repin when one differs.
- Stored IDs from `v2` are refused with a reason, as any ID from another ruleset is.

## Live recheck

Run on 2026-11-04 for Sherwin-Williams, through the real filing lookup and index page:

| Field | Result |
|---|---|
| `digest` | `18129ba7…`, matching the pinned `narrative_v3` digest |
| `content_sha256`, 10-K | `1ff26671…`, matching the manifest |
| `content_sha256`, EX-13 | `8a39cdcd…`, matching the manifest |
| `sha256`, 10-K | `b3d96481…`, against `e6cb5d03…` in the manifest, so the received bytes really do differ |
| `notes` | empty |

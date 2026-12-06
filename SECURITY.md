# Security policy

## Supported versions

Only the latest commit on `main` gets security fixes. Linkage has no tagged releases yet.

## Reporting a vulnerability

Please do not open a public issue. Report it privately through
[GitHub's vulnerability reporting](https://github.com/KevinLGoh/linkage/security/advisories/new) instead.

Include what you found, how to reproduce it and what an attacker could do with it. You should get a reply within a week.
If the report is confirmed, the fix lands on `main` and you are credited in the advisory unless you would rather not be.

## Scope

Linkage runs on your own machine. It reads public SEC filings, calls the model providers you configure and builds the
viewer as a static page. These are in scope:

- Code in this repository that fetches, parses or stores filings
- The viewer in `frontend/`
- Ways the tool could leak your API keys or `SEC_USER_AGENT` contact

Bugs in third-party services (SEC EDGAR, GLEIF, model providers) belong with those services. Wrong or missing links in
the graph are data quality issues, so please open a normal issue for those.

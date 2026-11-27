"""The structured branch of the filing pipeline: what edgartools reads from a filing, beside the project's own parser.

The two branches are never mixed. `edgartools.py` is the only module that imports the library, and it is given text the
project's own SEC fetcher already holds, so the library makes no request of its own: one client, one rate budget, and only
sec.gov is ever fetched. Nothing it returns creates, changes, validates or replaces a source assertion. Its section names
are advisory; `sections.py` joins them to the local parser's blocks, and every location in the result is a local byte span.
A disagreement between the two branches is recorded as a warning, and neither result is chosen."""

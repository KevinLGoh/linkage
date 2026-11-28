"""What edgartools reads from a filing, joined to the source index.

`edgartools.py` is the only module that imports the library, and it is given text the project's own SEC fetcher already
holds, so the library makes no request of its own: one client, one rate budget, and only sec.gov is ever fetched. It
gives structure: where an item starts, which rows of a table are headers, a document's facts. `section_join.py` and
`tables.py` place that structure on the blocks and tables of the source index, `table_view.py` shows a table to a reader,
and `facts.py` gives a filing's facts. Every word a consumer reads, and every place it is found, is the index's."""

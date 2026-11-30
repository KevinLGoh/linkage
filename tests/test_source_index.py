"""The source index on lxml: text assembly, tables, exclusions, positions in the text stream, identity and refusals."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from linkgraph.core.errors import LinkgraphError
from linkgraph.parsing import INDEX, build_index, invariants, tree
from linkgraph.parsing.tree import MAX_DEPTH, build_tree, resolve, text_stream

PROSE = "The Company designs and sells widgets to customers in many markets, and it describes them in the paragraphs below."


def page(body: str) -> bytes:
    return f"<html><head><title>Not content</title></head><body>{body}</body></html>".encode()


def texts(raw: bytes) -> list[str]:
    return [block.text for block in build_index(raw, "document.htm").blocks]


class TextAssembly(unittest.TestCase):
    def test_an_inline_element_adds_no_space(self):
        self.assertEqual(texts(page("<p>Wid<b>gets</b> are <i>sold</i>.</p>")), ["Widgets are sold."])

    def test_a_break_ends_the_block(self):
        self.assertEqual(texts(page("<p>First line<br>Second line</p>")), ["First line", "Second line"])

    def test_entities_are_decoded_and_whitespace_is_squeezed(self):
        self.assertEqual(texts(page("<p>  Smith&nbsp;&amp;\n  Jones   Ltd. </p>")), ["Smith & Jones Ltd."])

    def test_text_is_never_rewritten(self):
        self.assertEqual(texts(page("<p>Sales rose 5% ,net — see “Note 3” .</p>")), ["Sales rose 5% ,net — see “Note 3” ."])

    def test_cp1252_bytes_are_read_as_cp1252(self):
        index = build_index(b"<html><body><p>Caf\xe9 \x93quoted\x94</p></body></html>", "document.htm")
        self.assertEqual((index.encoding, index.blocks[0].text), ("cp1252", "Café “quoted”"))

    def test_bytes_that_are_neither_are_read_as_latin_1(self):
        # 0x81 is no character in cp1252.
        index = build_index(b"<html><body><p>Caf\xe9 \x81 and more text here</p></body></html>", "document.htm")
        self.assertEqual((index.encoding, index.blocks[0].text), ("latin-1", "Café \x81 and more text here"))


class Tables(unittest.TestCase):
    def test_a_layout_row_is_one_line_with_its_cells_joined_by_a_space(self):
        index = build_index(page("<table><tr><td>Acme Holdings Ltd.</td><td>Delaware</td></tr></table>"), "ex21.htm")
        self.assertEqual([(b.kind, b.text, b.signals.get("layout_table")) for b in index.blocks],
                         [("text", "Acme Holdings Ltd. Delaware", True)])

    def test_a_data_table_is_one_block_with_no_text(self):
        rows = "".join(f"<tr><td>Customer {name}</td><td>{share}%</td><td>{share + 1}%</td></tr>" for name, share in (("A", 12), ("B", 11)))
        index = build_index(page(f"<p>{PROSE}</p><table>{rows}</table>"), "document.htm")
        table = index.blocks[1]
        self.assertEqual((table.kind, table.text, table.table.rows, table.table.columns), ("table", "", 2, 3))
        self.assertEqual(table.table.text_characters, len("CustomerA12%13%CustomerB11%12%"))

    def test_figures_after_any_currency_sign_make_a_data_table(self):
        for sign in ("$", "₩", "₹", "(₪"):
            rows = "".join(f"<tr><td>Customer {name}</td><td>{sign}1,200</td></tr>" for name in "AB")
            index = build_index(page(f"<p>{PROSE}</p><table>{rows}</table>"), "document.htm")
            self.assertEqual(index.blocks[1].kind, "table", sign)


class Envelope(unittest.TestCase):
    DOCUMENT = (b'<html><head><title>Subsidiaries</title></head><body style="font-size:10pt">'
                b"<p><b>Exhibit 21</b></p><p>" + PROSE.encode() + b"</p></body></html>")
    RAW = b"<DOCUMENT>\n<TYPE>EX-21\n<SEQUENCE>5\n<FILENAME>ex21.htm\n<DESCRIPTION>EXHIBIT 21\n<TEXT>\n" + DOCUMENT + b"\n</TEXT>\n</DOCUMENT>\n"

    def test_the_documents_own_body_keeps_its_styles(self):
        # Given the envelope and the document as one, libxml2 discards this <body> tag and the size it sets.
        index = build_index(self.RAW, "ex21.htm")
        heading = next(block for block in index.blocks if block.text == "Exhibit 21")
        self.assertEqual(dict(heading.signals), {"bold": True, "font_size": "10pt"})

    def test_the_envelope_lines_are_left_out_as_secs_own_words(self):
        index = build_index(self.RAW, "ex21.htm")
        self.assertEqual([block.text for block in index.blocks], ["Exhibit 21", PROSE])
        self.assertEqual(sorted((e.reason, e.characters) for e in index.excluded),
                         sorted([("non_content", len("Subsidiaries")), ("sec_envelope", 1), ("sec_envelope", len("EX-21")),
                                 ("sec_envelope", len("EXHIBIT21")), ("sec_envelope", len("ex21.htm"))]))
        self.assertEqual({check: found for check, found in invariants.all_problems(index, self.RAW).items() if found}, {})

    def test_an_envelope_in_another_form_is_refused(self):
        with self.assertRaisesRegex(LinkgraphError, "envelope"):
            build_index(b"<DOCUMENT>\n<SEQUENCE>5\n<TEXT>\n" + self.DOCUMENT + b"\n</TEXT>\n</DOCUMENT>\n", "ex21.htm")

    def test_the_document_alone_gives_the_same_blocks(self):
        with_envelope = [(b.kind, b.text, dict(b.signals)) for b in build_index(self.RAW, "ex21.htm").blocks]
        alone = [(b.kind, b.text, dict(b.signals)) for b in build_index(self.DOCUMENT, "ex21.htm").blocks]
        self.assertEqual(with_envelope, alone)


class TheIndexBefore(unittest.TestCase):
    """source_index_v1 can still be built by name, so that ids stored under it can be mapped."""
    ITEM = page(f"<p>Item 7. Management's discussion and analysis of the year's results, which follows below here</p><p>{PROSE}</p>")

    def test_v1_reads_the_envelope_lines_as_blocks_and_v2_does_not(self):
        old = build_index(Envelope.RAW, "ex21.htm", index="source_index_v1")
        new = build_index(Envelope.RAW, "ex21.htm")
        self.assertEqual((old.index, new.index), ("source_index_v1", INDEX))
        self.assertEqual([b.text for b in old.blocks][:4], ["EX-21", "5", "ex21.htm", "EXHIBIT 21"])
        self.assertEqual([(b.start, b.end, b.text) for b in old.blocks[4:]], [(b.start, b.end, b.text) for b in new.blocks])
        self.assertTrue({b.block_id for b in old.blocks}.isdisjoint({b.block_id for b in new.blocks}))

    def test_a_line_is_no_longer_a_heading_for_opening_with_an_item_label(self):
        self.assertEqual(build_index(self.ITEM, "a.htm", index="source_index_v1").blocks[0].kind, "heading")
        self.assertEqual(build_index(self.ITEM, "a.htm").blocks[0].kind, "paragraph")

    def test_building_as_v1_leaves_the_next_index_as_v2(self):
        build_index(self.ITEM, "a.htm", index="source_index_v1")
        self.assertEqual(build_index(self.ITEM, "a.htm").blocks[0].kind, "paragraph")
        with self.assertRaisesRegex(LinkgraphError, "not an index"):
            build_index(self.ITEM, "a.htm", index="source_index_v0")


class WholeDocument(unittest.TestCase):
    AFTER = "The rest of the report follows the cover page and holds everything else that the filer wrote in it."
    RAW = f"<html><body><p>{PROSE}</p></body></html><p>{AFTER}</p><div><p>{PROSE} Again.</p></div></body></html>".encode()

    def test_text_after_an_early_end_of_the_document_is_read(self):
        # libxml2 reads nothing after the first </html>, and reports nothing.
        self.assertEqual(texts(self.RAW), [PROSE, self.AFTER, f"{PROSE} Again."])
        self.assertEqual({check: found for check, found in invariants.all_problems(build_index(self.RAW, "a.htm"), self.RAW).items() if found}, {})

    def test_a_stream_that_holds_too_little_of_the_bytes_is_reported(self):
        stream = text_stream(build_tree(self.RAW))
        self.assertEqual(invariants.source_problems("utf-8", stream, self.RAW), [])
        self.assertTrue(invariants.source_problems("utf-8", stream[:len(PROSE)], self.RAW))

    def test_a_document_read_in_part_is_refused(self):
        cut_short = text_stream(build_tree(self.RAW))[:len(PROSE)]
        with mock.patch("linkgraph.parsing.index.text_stream", return_value=cut_short), self.assertRaisesRegex(LinkgraphError, "not read"):
            build_index(self.RAW, "a.htm")


class Exclusions(unittest.TestCase):
    def test_hidden_text_is_left_out_and_counted(self):
        index = build_index(page(f'<p>{PROSE}</p><div style="display:none">secret</div><ix:header>context</ix:header>'), "document.htm")
        self.assertEqual(texts(page(f'<p>{PROSE}</p><div style="display:none">secret</div>')), [PROSE])
        counted = {e.reason: e.characters for e in index.excluded}
        self.assertEqual((counted["hidden"], counted["ixbrl_header"], counted["non_content"]), (6, 7, len("Notcontent")))

    def test_a_comment_holds_none_of_the_stream(self):
        index = build_index(page("<p>Before<!-- a note -->after</p>"), "document.htm")
        self.assertEqual(index.blocks[0].text, "Beforeafter")
        self.assertEqual([(e.reason, e.characters) for e in index.excluded if e.reason == "comment"], [("comment", 5)])


class Positions(unittest.TestCase):
    RAW = page(f'<h1>Business</h1><p>{PROSE}</p><p>Second <b>para</b>graph of prose that is long enough to be a paragraph, not a heading.</p>')

    def test_a_block_is_the_stream_between_its_offsets(self):
        index = build_index(self.RAW, "document.htm")
        stream = text_stream(build_tree(self.RAW))
        self.assertEqual(index.characters, len(stream))
        self.assertEqual([stream[b.start:b.end] for b in index.blocks], [b.text for b in index.blocks])

    def test_the_invariants_hold(self):
        index = build_index(self.RAW, "document.htm")
        self.assertEqual({check: found for check, found in invariants.all_problems(index, self.RAW).items() if found}, {})

    def test_a_moved_offset_is_reported(self):
        index = build_index(self.RAW, "document.htm")
        moved = index.blocks[1].__class__(**{**index.blocks[1].__dict__, "end": index.blocks[1].end - 3})
        broken = index.__class__(**{**index.__dict__, "blocks": (index.blocks[0], moved, index.blocks[2])})
        self.assertTrue(invariants.all_problems(broken, self.RAW)["round_trip"])

    def test_a_path_resolves_under_a_tag_with_a_colon(self):
        raw = page(f'<p>{PROSE}</p><div><ix:nonnumeric name="dei:EntityRegistrantName">Acme Holdings Ltd. is the registrant named here.</ix:nonnumeric></div>')
        index = build_index(raw, "document.htm")
        block = index.blocks[1]
        self.assertEqual(block.path, "/html[1]/body[1]/div[1]/ix:nonnumeric[1]")
        self.assertEqual(resolve(build_tree(raw), block.path).tag, "ix:nonnumeric")
        self.assertEqual(invariants.all_problems(index, raw)["path"], [])


class Identity(unittest.TestCase):
    def test_the_same_bytes_give_the_same_index(self):
        raw = page(f"<p>{PROSE}</p>")
        self.assertEqual(build_index(raw, "a.htm").digest, build_index(raw, "b.htm").digest)
        self.assertEqual(build_index(raw, "a.htm").index, INDEX)

    def test_the_delivery_script_changes_nothing(self):
        raw = page(f"<p>{PROSE}</p>")
        served = raw.replace(b"</body>", b'<script type="text/javascript"  src="/abc123/x.js"></script></body>')
        index = build_index(served, "a.htm")
        self.assertTrue(index.delivery_script_removed)
        self.assertEqual(index.digest, build_index(raw, "a.htm").digest)

    def test_other_content_gives_other_ids(self):
        first = build_index(page(f"<p>{PROSE}</p>"), "a.htm").blocks[0]
        second = build_index(page(f"<p>{PROSE} More.</p>"), "a.htm").blocks[0]
        self.assertNotEqual(first.block_id, second.block_id)


class Refusals(unittest.TestCase):
    def test_a_pdf_and_plain_text_are_refused(self):
        for raw in (b"%PDF-1.7 ...", b"SUBSIDIARIES OF THE REGISTRANT\n\nAcme Holdings Ltd.    Delaware\n"):
            with self.assertRaises(LinkgraphError):
                build_index(raw, "exhibit")

    def test_a_document_nested_too_deep_is_refused_not_cut_short(self):
        # libxml2 would drop "deep" and "after" without an error somewhere past 2,000 levels.
        raw = page("<font>" * (MAX_DEPTH + 600) + "<p>deep</p>" + "</font>" * (MAX_DEPTH + 600) + "<p>after</p>")
        with self.assertRaisesRegex(LinkgraphError, "deep"):
            build_index(raw, "document.htm")

    def test_another_parser_version_is_refused(self):
        with mock.patch.object(tree, "PINNED_LIBXML2", (0, 0, 0)), self.assertRaisesRegex(LinkgraphError, "pinned"):
            build_index(page(f"<p>{PROSE}</p>"), "document.htm")

    def test_the_lxml_pin_is_the_requirements_files_and_the_parser_name_keeps_its_spelling(self):
        # PARSER is in every index's digest: a new spelling of the same versions would change every stored id.
        self.assertEqual(tree.PARSER, f"lxml {tree.pinned_version('lxml')}, libxml2 2.14.6")
        self.assertEqual(tree.PINNED_LXML[:3], tuple(int(part) for part in tree.pinned_version("lxml").split(".")))
        self.assertEqual(len(tree.PINNED_LXML), 4)

    def test_a_requirements_file_without_the_pin_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            requirements = Path(folder) / "requirements.txt"
            requirements.write_text("# lxml==1.0.0 in a comment is no pin\nlxml>=6\nlxml-stubs==1.0.0\n")
            with self.assertRaisesRegex(LinkgraphError, "pins no version of lxml"):
                tree.pinned_version("lxml", requirements)
            with self.assertRaisesRegex(LinkgraphError, "cannot be read"):
                tree.pinned_version("lxml", Path(folder) / "missing.txt")

    def test_deep_markup_is_read_in_a_process_that_loads_nothing_else(self):
        # The old parser raises the interpreter's limit on calls when it is imported; the index must not rely on that.
        script = ("import sys\nfrom linkgraph.parsing import build_index\n"
                  f"depth = {MAX_DEPTH - 100}\n"
                  "raw = ('<html><body>' + '<font>' * depth + '<p>deep text</p>' + '</font>' * depth + '<p>after</p></body></html>').encode()\n"
                  "before = sys.getrecursionlimit()\n"
                  "blocks = build_index(raw, 'deep.htm').blocks\n"
                  "assert 'linkgraph.documents' not in sys.modules\n"
                  "assert sys.getrecursionlimit() == before\n"
                  "print([b.text for b in blocks])\n")
        root = Path(__file__).resolve().parents[1]
        done = subprocess.run([sys.executable, "-c", script], cwd=root, capture_output=True, text=True,
                              env={**os.environ, "PYTHONPATH": str(root)})
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "['deep text', 'after']"), done.stderr[-500:])


if __name__ == "__main__":
    unittest.main()

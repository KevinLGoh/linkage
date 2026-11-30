"""The ISO 20275 list: fetched page by page, pinned only when it reads as expected, and read as forms by country."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from linkgraph.core.errors import LinkgraphError
from linkgraph.reference import legal_forms
from linkgraph.sources import pinned
from tests import elf_fixture


class Fetch(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())

    def test_every_page_is_followed_and_saved_as_one_sorted_file(self):
        shuffled = list(reversed(elf_fixture.RECORDS))
        legal_forms.save(self.folder, get=elf_fixture.pages(shuffled).__getitem__)
        saved = json.loads(pinned.read(self.folder / legal_forms.FILE))["data"]
        self.assertEqual([r["id"] for r in saved], sorted(r["id"] for r in elf_fixture.RECORDS))

    def test_the_same_list_fetched_again_keeps_its_pin_and_a_revision_needs_repin(self):
        first = legal_forms.save(self.folder, get=elf_fixture.pages().__getitem__)
        again = legal_forms.save(self.folder, get=elf_fixture.pages(size=4).__getitem__)
        self.assertEqual(again["sha256"], first["sha256"])
        revised = elf_fixture.RECORDS + [elf_fixture.record("IT01", "IT", "Società per azioni", "S.p.A.")]
        with self.assertRaisesRegex(LinkgraphError, "changed it"):
            legal_forms.save(self.folder, get=elf_fixture.pages(revised).__getitem__)
        legal_forms.save(self.folder, repin=True, get=elf_fixture.pages(revised).__getitem__)

    def test_pages_that_miss_records_are_refused(self):
        pages = elf_fixture.pages()
        last = list(pages)[-1]
        pages[last] = json.dumps({"data": [], "meta": {"pagination": {"total": len(elf_fixture.RECORDS)}}}).encode()
        with self.assertRaisesRegex(LinkgraphError, "pages held"):
            legal_forms.save(self.folder, get=pages.__getitem__)
        self.assertFalse((self.folder / legal_forms.FILE).exists())

    def test_a_response_of_another_shape_is_never_pinned(self):
        renamed = [{"id": r["id"], "attributes": {"elfCode": r["id"]}} for r in elf_fixture.RECORDS]
        with self.assertRaisesRegex(LinkgraphError, "expected shape"):
            legal_forms.save(self.folder, get=elf_fixture.pages(renamed).__getitem__)
        unabbreviated = [elf_fixture.record(r["id"], "US", "Corporation") for r in elf_fixture.RECORDS]
        with self.assertRaisesRegex(LinkgraphError, "misread"):
            legal_forms.save(self.folder, get=elf_fixture.pages(unabbreviated).__getitem__)
        self.assertFalse((self.folder / legal_forms.FILE).exists())

    def test_a_list_of_abbreviations_reads_as_well_as_a_separated_string(self):
        form = legal_forms.parse({"id": "X", "attributes": {"code": "X", "countryCode": "us", "names": [
            {"localName": "Corporation", "localAbbreviations": ["Corp.", "Inc."]}]}})
        self.assertEqual((form.country, form.names, form.abbreviations), ("US", ("Corporation",), ("Corp.", "Inc.")))


class Read(unittest.TestCase):
    def test_abbreviations_are_name_words_spelled_with_and_without_their_dots(self):
        found = legal_forms.abbreviations()
        for form in (("inc",), ("co", "ltd"), ("n", "v"), ("nv",), ("k", "k"), ("pte", "ltd"), ("gmbh",)):
            self.assertIn(form, found)
        self.assertNotIn(("corporation",), found)
        self.assertIn(("corporation",), legal_forms.endings())

    def test_a_form_with_letters_outside_a_to_z_is_left_out_rather_than_cut_to_a_fragment(self):
        for fragment in (("o",), ("a",), ("osa", "hing"), ("anonim", "irket")):
            self.assertNotIn(fragment, legal_forms.endings())

    def test_the_family_is_the_country_of_every_form_using_it(self):
        self.assertEqual(legal_forms.family(("inc",)), "us")
        self.assertEqual(legal_forms.family(("gmbh",)), "foreign")
        self.assertEqual(legal_forms.family(("k", "k")), "foreign")
        self.assertIsNone(legal_forms.family(("co",)))           # US and China
        self.assertIsNone(legal_forms.family(("holdings",)))

    def test_a_missing_list_names_the_command_that_fetches_it(self):
        with mock.patch.object(legal_forms, "FOLDER", Path(tempfile.mkdtemp())):
            with self.assertRaisesRegex(LinkgraphError, "python -m linkgraph.reference.legal_forms"):
                legal_forms.abbreviations()

    def test_an_edited_list_is_not_read(self):
        folder = Path(tempfile.mkdtemp())
        legal_forms.save(folder, get=elf_fixture.pages().__getitem__)
        (folder / legal_forms.FILE).write_text('{"data": []}', encoding="utf-8")
        with mock.patch.object(legal_forms, "FOLDER", folder):
            with self.assertRaisesRegex(LinkgraphError, "changed after it was fetched"):
                legal_forms.table()


if __name__ == "__main__":
    unittest.main()

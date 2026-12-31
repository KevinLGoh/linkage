"""GLEIF lookups: searches are paged and pinned, and a name gets an LEI only by an exact legal name in one record."""

import json
import tempfile
import unittest
from pathlib import Path

from linkgraph.reference import gleif
from linkgraph.reference.names import words

FIXTURES = Path(__file__).parent / "fixtures" / "gleif"
HON_HAI = "30030004CM3GSZXX7O56"
FOXCONN_TECHNOLOGY = "3003003OO8QC88ZHCE44"


def reply(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def found(*records: dict) -> dict:
    return {"name": "", "published": None, "total": len(records), "too_wide": False, "records": list(records)}


def record(lei: str, legal_name: str, *other_names: str, registration: str = "ISSUED") -> dict:
    return {"lei": lei, "legal_name": legal_name, "other_names": [{"name": n, "type": None} for n in other_names],
            "transliterated_names": [], "status": "ACTIVE", "jurisdiction": None, "registration": registration}


def pages(records: list[dict], size: int, total: int | None = None):
    """A fake GLEIF that answers each page number with `size` of `records`, and the URLs it was asked."""
    asked: list[str] = []

    def get(url: str) -> bytes:
        asked.append(url)
        page = int(url.rsplit("page[number]=", 1)[1])
        data = records[(page - 1) * size:page * size]
        meta = {"pagination": {"total": len(records) if total is None else total}, "goldenCopy": {"publishDate": "x"}}
        return json.dumps({"meta": meta, "data": data}).encode()
    return get, asked


class MatchTest(unittest.TestCase):
    def test_a_name_in_another_language_field_matches_its_lei(self):
        hon_hai = found(*map(gleif.trimmed, reply("hon_hai.json")["data"]))
        self.assertEqual(gleif.match("Hon Hai Precision Industry Co., Ltd.", hon_hai),
                         {"basis": gleif.MATCHED, "lei": HON_HAI, "candidates": [HON_HAI],
                          "legal_name": hon_hai["records"][0]["legal_name"]})

    def test_a_brand_alone_matches_nothing_and_case_does_not_matter(self):
        foxconn = found(*map(gleif.trimmed, reply("foxconn.json")["data"]))
        self.assertEqual(gleif.match("Foxconn", foxconn)["basis"], gleif.NONE)
        self.assertEqual(gleif.match("Foxconn Technology Co., Ltd.", foxconn)["lei"], FOXCONN_TECHNOLOGY)

    def test_the_legal_form_must_agree(self):
        hon_hai = found(*map(gleif.trimmed, reply("hon_hai.json")["data"]))
        self.assertEqual(gleif.match("Hon Hai Precision Industry Inc.", hon_hai)["basis"], gleif.NONE)

    def test_a_name_with_no_latin_words_matches_nothing(self):
        hon_hai = found(*map(gleif.trimmed, reply("hon_hai.json")["data"]))
        self.assertEqual(gleif.match("鸿海精密工业股份有限公司", hon_hai)["basis"], gleif.NONE)

    def test_two_leis_with_the_name_abstain(self):
        both = found(record("A", "Acme Inc."), record("B", "Acme Holdings", "Acme Inc."))
        self.assertEqual(gleif.match("Acme Inc.", both), {"basis": gleif.AMBIGUOUS, "lei": None, "candidates": ["A", "B"]})

    def test_a_duplicate_or_annulled_registration_is_not_a_second_candidate(self):
        for status in ("DUPLICATE", "ANNULLED"):
            both = found(record("A", "Acme Inc.", registration=status), record("B", "ACME INC."))
            self.assertEqual(gleif.match("Acme Inc.", both)["lei"], "B")
        retired = found(record("A", "Acme Inc.", registration="RETIRED"), record("B", "ACME INC."))
        self.assertEqual(gleif.match("Acme Inc.", retired)["basis"], gleif.AMBIGUOUS)

    def test_unfetched_and_too_wide_searches_abstain(self):
        self.assertEqual(gleif.match("Acme Inc.", None)["basis"], gleif.NOT_FETCHED)
        self.assertEqual(gleif.match("Acme Inc.", {**found(), "too_wide": True})["basis"], gleif.TOO_WIDE)

    def test_merges_list_only_leis_that_join_separate_node_keys(self):
        matches = {"Acme Inc.": {"lei": "A"}, "Acme Incorporated": {"lei": "A"},
                   "Old Acme Corp.": {"lei": "B"}, "New Acme Corp.": {"lei": "B"}, "Other": {"lei": None}}
        self.assertEqual(gleif.merges(matches, words), {"B": ["New Acme Corp.", "Old Acme Corp."]})


class SearchTest(unittest.TestCase):
    def test_every_page_is_read_until_the_total(self):
        records = reply("foxconn.json")["data"]
        get, asked = pages(records, size=2)
        result = gleif.search("Foxconn", get, pause=0)
        self.assertEqual(len(asked), 3)
        self.assertEqual([r["lei"] for r in result["records"]], [r["attributes"]["lei"] for r in records])
        self.assertFalse(result["too_wide"])

    def test_a_comma_is_not_sent_but_the_name_is_still_matched_whole(self):
        get, asked = pages([], size=2)
        gleif.search("Advanced Micro Devices, Inc.", get, pause=0)
        self.assertNotIn(",", asked[0])
        self.assertIn("filter[entity.names]=Advanced%20Micro%20Devices%20%20Inc.", asked[0])

    def test_a_search_wider_than_the_limit_keeps_nothing(self):
        get, asked = pages(reply("foxconn.json")["data"], size=2, total=gleif.MAX_RECORDS + 1)
        result = gleif.search("Foxconn", get, pause=0)
        self.assertEqual((result["too_wide"], result["records"], len(asked)), (True, [], 1))

    def test_a_reply_that_is_not_lei_records_is_refused(self):
        with self.assertRaises(gleif.LinkgraphError):
            gleif.search("Foxconn", lambda url: b"<html>", pause=0)


class FetchTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.get, self.asked = pages(reply("hon_hai.json")["data"], size=200)

    def test_a_saved_search_is_matched_from_disk_and_not_fetched_again(self):
        name = "Hon Hai Precision Industry Co., Ltd."
        self.assertEqual(gleif.fetch([name, name], self.folder, get=self.get, pause=0), 1)
        self.assertEqual(gleif.fetch([name], self.folder, get=self.get, pause=0), 0)
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(gleif.matched([name], self.folder)[name]["lei"], HON_HAI)
        self.assertEqual(gleif.fetch([name], self.folder, repin=True, get=self.get, pause=0), 1)

    def test_a_lookup_made_with_another_query_is_not_read_and_is_fetched_again(self):
        name = "Hon Hai Precision Industry Co., Ltd."
        gleif.pinned.record(self.folder, gleif.file_of(name), b'{"old": true}', "https://api.gleif.org/old-query")
        self.assertIsNone(gleif.saved(name, self.folder))
        self.assertEqual(gleif.fetch([name], self.folder, get=self.get, pause=0), 1)
        self.assertEqual(gleif.matched([name], self.folder)[name]["lei"], HON_HAI)

    def test_entity_names_skip_links_without_a_business(self):
        run = {"entities": {"a": {"1": {"entity": "Acme Inc."}, "2": {"entity": ""}}, "b": {"3": {"entity": "Beta"}}}}
        self.assertEqual(gleif.entity_names(run), {"Acme Inc.", "Beta"})


def parent(lei: str, name: str) -> dict:
    return {"lei": lei, "name": name}


class ParentTest(unittest.TestCase):
    def reply(self, url: str) -> bytes:
        self.asked.append(url)
        if url.startswith("link:"):
            _, target, status = url.split(":")
            return json.dumps({"data": {"attributes": {"relationship": {
                "status": status, "endNode": {"id": target}}}}}).encode()
        records = []
        for lei in url.split("filter[lei]=")[1].split("&")[0].split(","):
            links = {f"{kind}-parent": {"links": {"relationship-record": link}} for kind, link in self.links.get(lei, {}).items()}
            entity = {"legalName": {"name": "親会社" if lei == "P" else f"{lei} Inc."},
                      "transliteratedOtherNames": [{"name": "Parent K.K."}] if lei == "P" else []}
            records.append({"id": lei, "attributes": {"lei": lei, "entity": entity}, "relationships": links})
        return json.dumps({"data": records}).encode()

    def test_only_active_parents_are_saved_and_no_lei_is_asked_about_twice(self):
        folder, self.asked = Path(tempfile.mkdtemp()), []
        self.links = {"A": {"direct": "link:P:ACTIVE", "ultimate": "link:U:INACTIVE"}}
        self.assertEqual(gleif.fetch_parents(["A", "B"], folder, get=self.reply, pause=0), 2)
        self.assertEqual(gleif.saved_parents(folder), {"A": {"direct": parent("P", "Parent K.K.")}, "B": {}})
        asked = len(self.asked)
        self.assertEqual(gleif.fetch_parents(["A", "B"], folder, get=self.reply, pause=0), 0)
        self.assertEqual(len(self.asked), asked)
        self.assertEqual(gleif.fetch_parents(["A", "C"], folder, get=self.reply, pause=0), 1)
        self.assertEqual(set(gleif.saved_parents(folder)), {"A", "B", "C"})

    def test_the_owner_is_the_nearest_parent_that_is_a_company_here(self):
        parents = {"A": {"direct": parent("P", "Parent Inc."), "ultimate": parent("U", "Top Inc.")},
                   "B": {"direct": parent("X", "Shell LLC"), "ultimate": parent("U", "Top Inc.")},
                   "C": {"direct": parent("X", "Shell LLC"), "ultimate": parent("Y", "Elsewhere AG")}}
        self.assertEqual(gleif.current_owners({"a": {"A"}, "b": {"B"}, "c": {"C"}, "p": {"P"}, "top": {"U"}}, parents),
                         {"a": {"name": "Parent Inc.", "id": "p"}, "b": {"name": "Top Inc.", "id": "top"},
                          "c": {"name": "Elsewhere AG"}})

    def test_an_owner_two_companies_here_match_is_the_filer_among_them(self):
        parents = {"A": {"direct": parent("P", "Parent Inc.")}}
        self.assertEqual(gleif.current_owners({"a": {"A"}, "name:p": {"P"}, "business:p": {"P"}}, parents)["a"]["id"], "business:p")
        self.assertEqual(gleif.current_owners({"a": {"A"}, "name:p": {"P"}, "name:q": {"P"}}, parents)["a"], {"name": "Parent Inc."})

    def test_a_companys_own_units_do_not_make_it_owned_and_two_owners_are_none(self):
        parents = {"UNIT": {"direct": parent("HEAD", "Head Inc."), "ultimate": parent("U", "Top Inc.")},
                   "HEAD": {"direct": parent("U", "Top Inc.")}, "Q": {"direct": parent("V", "Other Inc.")}}
        self.assertEqual(gleif.current_owners({"n": {"UNIT", "HEAD"}}, parents), {"n": {"name": "Top Inc."}})
        self.assertEqual(gleif.current_owners({"n": {"HEAD", "Q"}}, parents), {})
        self.assertEqual(gleif.current_owners({"n": {"HEAD", "FREE"}}, parents), {})

    def test_an_owner_takes_a_name_in_latin_letters_where_gleif_has_one(self):
        self.assertEqual(gleif.readable(["LG전자(주)", "LG ELECTRONICS INC."]), "LG ELECTRONICS INC.")
        self.assertEqual(gleif.readable(["マレリ"]), "マレリ")


if __name__ == "__main__":
    unittest.main()

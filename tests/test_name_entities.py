"""Naming the business behind each counterparty, and the loader putting that name in place of the written one."""

import json
import tempfile
import unittest
from pathlib import Path

from linkgraph.annotation import name_entities
from linkgraph.reference import gleif
from linkgraph.llm.model import END, TOOL_CALLS, ModelTurn, Tokens, ToolCall
from linkgraph.store import Store
from linkgraph.store.load import load, read_entities

from tests.test_store_load import INGESTED, link


class ByPass:
    """A model that answers each pass of the question from its own table, as a sampling model may. A name's nth request is
    taken as its nth pass."""
    provider = "fake"

    def __init__(self, *tables: dict[str, tuple[str, str]]):
        self.clients = [Client(table) for table in tables]
        self.passes: list[int] = []
        self.seen: dict[str, int] = {}

    def turn(self, request, callbacks):
        names = [json.loads(line.removeprefix("Name: ")) for line in request.history[0]["text"].splitlines()
                 if line.startswith("Name: ")]
        attempt = 1 + max(self.seen.get(name, 0) for name in names)
        for name in names:
            self.seen[name] = self.seen.get(name, 0) + 1
        self.passes.append(attempt)
        return self.clients[attempt - 1].turn(request, callbacks)


class Client:
    provider = "fake"

    def __init__(self, entities: dict[str, tuple[str, str]], call: bool = True, alone_only: frozenset = frozenset()):
        self.entities, self.call, self.requests, self.alone_only = entities, call, 0, alone_only

    def turn(self, request, callbacks):
        self.requests += 1
        if not self.call:
            return ModelTurn("no tool", [], END, Tokens(input=50, output=5))
        answer, name = [], None
        for line in request.history[0]["text"].splitlines():
            if line.startswith("Name: "):
                name = json.loads(line.removeprefix("Name: "))
            elif line.lstrip().startswith("[") and name in self.entities and not (
                    name in self.alone_only and request.history[0]["text"].count("Name: ") > 1):
                number = int(line.lstrip()[1:line.lstrip().index("]")])
                answer.append({"number": number, "name": name, "kind": self.entities[name][0], "entity": self.entities[name][1]})
        return ModelTurn("", [ToolCall("1", "record_entities", {"names": answer})], TOOL_CALLS, Tokens(input=50, output=5))


def slots_of(*links: dict) -> dict:
    slots: dict[str, dict] = {}
    for item in links:
        slots.setdefault(item["slot"], {"links": []})["links"].append(item)
    return slots


FOXCONN = ("company", "Hon Hai Precision Industry Co., Ltd.")
ANSWERS = {"Foxconn": FOXCONN, "Hon Hai Precision Industry Co., Ltd./Foxconn": FOXCONN,
           "Sony PlayStation®4": ("product", "Sony Computer Entertainment Inc."),
           "OEMs in China": ("several", ""), "Customer A": ("unnamed", "")}


class RequestsTest(unittest.TestCase):
    def test_a_name_is_asked_once_with_its_filings_oldest_first_without_subsidiaries_or_unnamed(self):
        slots = slots_of(link("qualcomm_2024", "Foxconn"), link("qualcomm_2014", "Foxconn"), link("qualcomm_2014", "Foxconn"),
                         link("qualcomm_2014", "OEMs in China"), link("qualcomm_2014", "Qualcomm Sub", "subsidiary"),
                         link("qualcomm_2014", "unnamed"))
        ((text, owners, names),) = name_entities.requests(slots)
        self.assertEqual(names, ["Foxconn", "Foxconn", "OEMs in China"])
        self.assertEqual(owners, [[("qualcomm_2014", 0), ("qualcomm_2014", 1)], [("qualcomm_2024", 0)], [("qualcomm_2014", 2)]])
        self.assertLess(text.index("[1] QUALCOMM INC/DE, filed 2014-02-20"), text.index("[2] QUALCOMM INC/DE, filed 2024-02-20"))
        self.assertEqual(text.count('Name: "Foxconn"'), 1)
        self.assertEqual(text.count('quote: "Foxconn quote"'), 2)

    def test_names_fill_a_request_and_a_long_one_goes_on_in_the_next(self):
        slots = slots_of(link("amd_2014", "Firm"), *(link(f"amd_{2000 + n}", "Other") for n in range(name_entities.USES + 1)))
        self.assertEqual([len(owners) for _, owners, _ in name_entities.requests(slots)], [1, name_entities.USES, 1])


class ParseTest(unittest.TestCase):
    def test_a_missing_malformed_contradicted_nameless_or_misnumbered_answer_is_none(self):
        answer = {"names": [{"number": 1, "name": "Apple", "kind": "company", "entity": " Apple Inc. "},
                            {"number": 2, "name": "Acme", "kind": "company", "entity": ""},
                            {"number": 3, "name": "OEMs", "kind": "several", "entity": "ignored"},
                            {"number": 4, "name": "Beta", "kind": "company", "entity": "A"},
                            {"number": 4, "name": "Beta", "kind": "company", "entity": "B"},
                            {"number": 5, "name": "Gamma", "kind": "maybe", "entity": "X"},
                            {"number": 6, "name": "Nokia", "kind": "company", "entity": "NETGEAR, Inc."},
                            {"number": 7, "kind": "company", "entity": "No Name Given Inc."}, "junk"]}
        names = ["Apple", "Acme", "OEMs", "Beta", "Gamma", "Netgear", "Delta"]
        self.assertEqual(name_entities.parse(answer, names), [{"kind": "company", "entity": "Apple Inc."}, None,
                                                              {"kind": "several", "entity": ""}, None, None, None, None])
        self.assertEqual(name_entities.parse(None, ["Apple"]), [None])


class NameTest(unittest.TestCase):
    def test_answers_go_back_to_every_link_and_are_cached(self):
        slots = slots_of(link("qualcomm_2014", "Foxconn"), link("qualcomm_2014", "Foxconn"))
        cache = Path(tempfile.mkdtemp())
        first = name_entities.asked_once(slots, Client(ANSWERS), "m", cache)
        self.assertEqual(first["entities"], {"qualcomm_2014": {"0": {"kind": "company", "entity": FOXCONN[1]},
                                                               "1": {"kind": "company", "entity": FOXCONN[1]}}})
        self.assertEqual((first["requests"], first["missing"]), (1, 0))
        again = name_entities.asked_once(slots, Client({}, call=False), "m", cache)
        self.assertEqual((again["entities"], again["requests"]), (first["entities"], 0))

    def test_a_reply_that_leaves_a_name_out_is_used_but_asked_again_next_run(self):
        slots = slots_of(link("qualcomm_2014", "Foxconn"), link("qualcomm_2014", "Mystery"))
        cache = Path(tempfile.mkdtemp())
        first = name_entities.asked_once(slots, Client(ANSWERS), "m", cache)
        self.assertEqual((list(first["entities"]["qualcomm_2014"]), first["missing"]), (["0"], 1))
        again = name_entities.asked_once(slots, Client({**ANSWERS, "Mystery": ("company", "Mystery Inc.")}), "m", cache)
        self.assertEqual((again["requests"], again["missing"]), (1, 0))

    def test_a_request_left_part_answered_is_asked_again_one_name_at_a_time(self):
        slots = slots_of(link("qualcomm_2014", "Foxconn"), link("qualcomm_2014", "OEMs in China"))
        cache = Path(tempfile.mkdtemp())
        client = Client(ANSWERS, alone_only=frozenset({"Foxconn"}))
        first = name_entities.asked_once(slots, client, "m", cache)
        self.assertEqual((first["requests"], first["missing"]), (3, 0))
        self.assertEqual(first["entities"]["qualcomm_2014"]["0"]["entity"], FOXCONN[1])
        again = name_entities.asked_once(slots, Client({}, call=False), "m", cache)
        self.assertEqual((again["requests"], again["entities"]), (0, first["entities"]))

    def test_two_passes_that_agree_settle_a_name_without_a_third(self):
        slots = slots_of(link("qualcomm_2014", "Foxconn"))
        respelled = {"Foxconn": ("company", "HON HAI PRECISION INDUSTRY CO LTD")}
        client = ByPass(ANSWERS, respelled)
        result = name_entities.name(slots, client, "m", Path(tempfile.mkdtemp()))
        self.assertEqual(client.passes, [1, 2])
        self.assertEqual(result["entities"]["qualcomm_2014"]["0"]["entity"], FOXCONN[1])

    def test_a_third_pass_asks_only_the_names_the_first_two_disagree_on_and_the_majority_wins(self):
        slots = slots_of(link("qualcomm_2014", "Foxconn"), link("qualcomm_2014", "OEMs in China"))
        wavering = {**ANSWERS, "Foxconn": ("company", "Foxconn Technology Co., Ltd.")}
        client = ByPass(ANSWERS, wavering, wavering)
        cache = Path(tempfile.mkdtemp())
        result = name_entities.name(slots, client, "m", cache)
        self.assertEqual(client.passes, [1, 2, 3])
        third = client.clients[2]
        self.assertEqual(third.requests, 1)
        self.assertEqual(result["entities"]["qualcomm_2014"]["0"]["entity"], "Foxconn Technology Co., Ltd.")
        self.assertEqual(result["entities"]["qualcomm_2014"]["1"]["kind"], "several")
        again = name_entities.name(slots, Client({}, call=False), "m", cache)
        self.assertEqual((again["requests"], again["entities"]), (0, result["entities"]))

    def test_three_different_answers_leave_a_link_undecided(self):
        slots = slots_of(link("qualcomm_2014", "Foxconn"))
        client = ByPass(ANSWERS, {"Foxconn": ("company", "Foxconn Technology Co., Ltd.")}, {"Foxconn": ("several", "")})
        result = name_entities.name(slots, client, "m", Path(tempfile.mkdtemp()))
        self.assertEqual(result["entities"], {"qualcomm_2014": {"0": {"kind": "undecided", "entity": "", "candidates": [
            {"kind": "company", "entity": FOXCONN[1]}, {"kind": "company", "entity": "Foxconn Technology Co., Ltd."},
            {"kind": "several", "entity": ""}]}}})
        self.assertEqual((result["undecided"], result["missing"]), (1, 0))

    def undecided(self, *names: str) -> dict:
        return {"s": {"0": {"kind": "undecided", "entity": "", "candidates": [{"kind": "company", "entity": n} for n in names]}}}

    def saved(self, *records: tuple[str, str]) -> Path:
        folder = Path(tempfile.mkdtemp())
        for name, lei in records:
            found = {"name": name, "published": None, "total": int(bool(lei)), "too_wide": False, "records": [
                {"lei": lei, "legal_name": name, "other_names": [], "transliterated_names": [], "status": "ACTIVE",
                 "jurisdiction": None, "registration": "ISSUED"}] if lei else []}
            gleif.pinned.record(folder, gleif.file_of(name), json.dumps(found).encode(), gleif.url_of(name))
        return folder

    def test_two_names_of_one_lei_agree_however_spelt(self):
        folder = self.saved(("Tianjin Haiguang Advanced Technology Investment Co., Ltd.", "LEI1"))
        gleif.pinned.record(folder, gleif.file_of("THATIC Co., Ltd."), json.dumps(
            {"name": "THATIC Co., Ltd.", "published": None, "total": 1, "too_wide": False, "records": [
                {"lei": "LEI1", "legal_name": "Tianjin Haiguang Advanced Technology Investment Co., Ltd.",
                 "other_names": [{"name": "THATIC Co., Ltd.", "type": None}], "transliterated_names": [], "status": "ACTIVE",
                 "jurisdiction": None, "registration": "ISSUED"}]}).encode(), gleif.url_of("THATIC Co., Ltd."))
        thatic = self.undecided("THATIC JV", "THATIC Co., Ltd.", "Tianjin Haiguang Advanced Technology Investment Co., Ltd.")
        entities, counts, unfetched = name_entities.settled(thatic, folder)
        self.assertEqual(entities["s"]["0"], {"kind": "company", "entity": "THATIC Co., Ltd.", "lei": "LEI1",
                                              "settled_by": "gleif", "candidates": thatic["s"]["0"]["candidates"]})
        self.assertEqual((counts, unfetched), ({"gleif": 1, "first pass": 0}, {"THATIC JV"}))

    def test_one_name_with_an_lei_against_names_without_is_not_agreement(self):
        folder = self.saved(("GLOBALFOUNDRIES Singapore Pte. Ltd.", "LEI1"), ("Silicon Manufacturing Partners Pte. Ltd.", ""))
        smp = self.undecided("Silicon Manufacturing Partners Pte. Ltd.", "GLOBALFOUNDRIES Singapore Pte. Ltd.")
        entities, counts, _ = name_entities.settled(smp, folder)
        self.assertEqual((entities["s"]["0"]["entity"], counts),
                         ("Silicon Manufacturing Partners Pte. Ltd.", {"gleif": 0, "first pass": 1}))

    def test_passes_that_match_two_leis_take_the_first_pass_answer(self):
        folder = self.saved(("Hua Hong Semiconductor Limited", "LEI1"), ("Hua Hong Grace Semiconductor Co., Ltd.", "LEI2"))
        two = self.undecided("Hua Hong Semiconductor Limited", "Hua Hong Grace Semiconductor Co., Ltd.")
        entities, counts, _ = name_entities.settled(two, folder)
        self.assertEqual((entities["s"]["0"]["entity"], counts), ("Hua Hong Semiconductor Limited", {"gleif": 0, "first pass": 1}))

    def test_a_first_pass_that_named_no_business_makes_no_node(self):
        answers = {"s": {"0": {"kind": "undecided", "entity": "", "candidates": [
            {"kind": "several", "entity": ""}, {"kind": "company", "entity": "A Inc."}, {"kind": "company", "entity": "B Inc."}]}}}
        entities, _, _ = name_entities.settled(answers, self.saved())
        self.assertEqual((entities["s"]["0"]["kind"], entities["s"]["0"]["entity"]), ("several", ""))



    def test_answers_that_name_no_business_agree_whatever_their_kind(self):
        slots = slots_of(link("qualcomm_2014", "OEMs in China"))
        client = ByPass({"OEMs in China": ("unnamed", "")}, ANSWERS)
        result = name_entities.name(slots, client, "m", Path(tempfile.mkdtemp()))
        self.assertEqual((client.passes, result["entities"]["qualcomm_2014"]["0"]["kind"]), ([1, 2], "unnamed"))

    def test_a_written_name_given_two_businesses_is_reported(self):
        slots = slots_of(link("amd_2014", "Sony"), link("amd_2024", "Sony"), link("amd_2024", "Foxconn"))
        entities = {"amd_2014": {"0": {"kind": "company", "entity": "Sony Corporation"}},
                    "amd_2024": {"0": {"kind": "company", "entity": "Sony Group Corporation"}, "1": {"kind": "company",
                                                                                                    "entity": FOXCONN[1]}}}
        self.assertEqual(name_entities.spellings_split(slots, entities),
                         {"Sony": {"Sony Corporation", "Sony Group Corporation"}})

    def test_a_reply_without_the_tool_answers_nothing(self):
        result = name_entities.name(slots_of(link("amd_2014", "Foxconn")), Client(ANSWERS, call=False), "m",
                                    Path(tempfile.mkdtemp()))
        self.assertEqual((result["entities"], result["missing"]), ({}, 1))


class LoadTest(unittest.TestCase):
    def build(self, *links: dict) -> None:
        slots = slots_of(*links, link("amd_2014", "amd sub one", "subsidiary"))
        acceptance = {slot: f"{slot[-4:]}-02-20T21:00:00.000Z" for slot in slots}
        entities = name_entities.name(slots, Client(ANSWERS), "m", Path(tempfile.mkdtemp()))["entities"]
        self.store = Store()
        self.counts = load(self.store, slots, acceptance, INGESTED, entities=entities)

    def targets(self) -> set[str]:
        return {row[0] for row in self.store.db.execute("SELECT target FROM relationships WHERE type = 'supplies_to'")}

    def test_every_spelling_of_one_firm_is_one_node(self):
        self.build(link("qualcomm_2014", "Foxconn"), link("qualcomm_2014", "Hon Hai Precision Industry Co., Ltd./Foxconn"),
                   link("amd_2014", "Foxconn"))
        self.assertEqual(self.targets(), {"name:hon-hai-precision-industry"})
        written = {row[0] for row in self.store.db.execute("SELECT raw_counterparty FROM assertions")}
        self.assertIn("Hon Hai Precision Industry Co., Ltd./Foxconn", written)

    def test_a_product_is_its_maker_and_a_description_makes_no_node(self):
        self.build(link("amd_2014", "Sony PlayStation®4"), link("qualcomm_2014", "OEMs in China"),
                   link("qualcomm_2014", "Customer A"))
        self.assertEqual(self.targets(), {"name:sony-computer-entertainment"})
        self.assertEqual((self.counts["skipped as several"], self.counts["skipped as unnamed"]), (1, 1))

    def test_a_name_never_asked_about_loads_as_written(self):
        self.build(link("qualcomm_2014", "Mystery Corp"))
        self.assertEqual(self.targets(), {"name:mystery"})

    def test_answers_for_other_links_are_refused(self):
        path = Path(tempfile.mkdtemp()) / "entities.json"
        path.write_text(json.dumps({"links": "x.json", "links_sha256": "abc", "entities": {}}), encoding="utf-8")
        self.assertEqual(read_entities(path, "abc"), {})
        with self.assertRaises(SystemExit):
            read_entities(path, "def")


if __name__ == "__main__":
    unittest.main()

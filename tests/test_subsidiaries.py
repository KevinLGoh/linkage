"""EX-21 extraction: CLDR place names pinned from a fetch, endings and title lines judged once and read from cache, structure
for titles, every line kind read, and leading marks known by their Unicode category."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from linkgraph.core.errors import LinkgraphError
from linkgraph.extract import ex21_judge
from linkgraph.extract import subsidiaries as ex21
from linkgraph.llm.model import LENGTH, TOOL_CALLS, ModelTurn, Tokens, ToolCall
from linkgraph.reference import places

TERRITORIES = {"main": {"en": {"localeDisplayNames": {"territories": {
    "001": "world", "150": "Europe", "BM": "Bermuda", "GB": "United Kingdom", "GB-alt-short": "UK", "KR": "South Korea",
    "CZ": "Czechia", "CZ-alt-variant": "Czech Republic", "NL": "Netherlands", "SG": "Singapore", "MT": "Malta"}}}}}
SUBDIVISIONS = {"subdivisions": {"localeDisplayNames": {"subdivisions": {
    "usde": "Delaware", "usca": "California", "usny": "New York", "usdc": "District of Columbia", "cabc": "British Columbia"}}}}
KNOWN = ["Bermuda", "United Kingdom", "UK", "Singapore", "Malta", "Netherlands", "Delaware", "California", "New York"]


def read_of(lines=(), tables=()):
    blocks = [SimpleNamespace(kind=kind, text=text) for kind, text in lines]
    views = [SimpleNamespace(rows=tuple(rows)) for rows in tables]
    return SimpleNamespace(views=lambda: iter(views), index=SimpleNamespace(blocks=blocks))


def reading(extra=(), unlisted=None):
    return ex21.Reading(ex21.Places([*KNOWN, *extra]), unlisted or {})


def found(read, **kwargs):
    return [(s.name, s.jurisdiction) for s in ex21.subsidiaries(read, **kwargs)]


class PlacesTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())

    def get(self, documents):
        def get(url):
            self.asked.append(url)
            return json.dumps({"package.json": {"version": "50.0.0"}, **documents}[url.rsplit("/", 1)[1]]).encode("utf-8")
        self.asked = []
        return get

    def test_territories_keep_countries_and_their_alternates_but_not_regions(self):
        names = places.territory_names(json.dumps(TERRITORIES).encode())
        self.assertIn("UK", names)
        self.assertIn("Czech Republic", names)
        self.assertNotIn("Europe", names)
        self.assertNotIn("world", names)

    def test_only_us_subdivisions_are_states(self):
        self.assertEqual(places.us_state_names(json.dumps(SUBDIVISIONS).encode()),
                         ["California", "Delaware", "District of Columbia", "New York"])

    def test_a_file_in_another_layout_is_refused(self):
        with self.assertRaisesRegex(LinkgraphError, "layout"):
            places.territory_names(b'{"main": {"en": {}}}')

    def test_save_pins_both_files_and_names_reads_them(self):
        get = self.get({"territories.json": {"main": {"en": {"localeDisplayNames": {"territories": {
            f"{chr(65 + i // 26)}{chr(65 + i % 26)}": f"Land {i}" for i in range(220)}}}}},
            "en.json": {"subdivisions": {"localeDisplayNames": {"subdivisions": {
                f"us{chr(97 + i // 26)}{chr(97 + i % 26)}": f"State {i}" for i in range(55)}}}}})
        written = places.save(self.folder, get=get)
        self.assertEqual(set(written), {places.TERRITORIES_FILE, places.SUBDIVISIONS_FILE})
        self.assertIn("State 3", places.names(self.folder))
        self.assertIn("Land 200", places.names(self.folder))
        self.assertTrue(all(entry["url"].startswith(places.REPOSITORY + "50.0.0/") for entry in written.values()))
        self.asked.clear()
        places.save(self.folder, get=get)
        self.assertEqual(self.asked, [entry["url"] for entry in written.values()])      # the pinned release, not a newer one

    def test_a_file_with_too_few_names_is_not_pinned(self):
        with self.assertRaisesRegex(LinkgraphError, "misread"):
            places.save(self.folder, get=self.get({"territories.json": TERRITORIES, "en.json": SUBDIVISIONS}))
        self.assertFalse((self.folder / places.TERRITORIES_FILE).exists())

    def test_missing_files_name_the_command(self):
        with self.assertRaisesRegex(LinkgraphError, "python -m linkgraph.reference.places"):
            places.names(self.folder)


class SplitTest(unittest.TestCase):
    def test_an_aside_gives_a_jurisdiction_whatever_it_calls_the_company(self):
        known = ex21.Places(["Kingdom", "United Kingdom", "Singapore"])
        for aside, place in (("(a Singapore company)", "Singapore"), ("(A Branch of a Singapore Company)", "Singapore"),
                             ("(a United Kingdom société anonyme)", "United Kingdom"), ("(a Chinese joint venture)", "Chinese")):
            self.assertEqual(ex21._split(f"Foo Ltd. {aside}", known), ("Foo Ltd", place), aside)
        self.assertEqual(ex21._split("Foo Ltd. (a wholly owned subsidiary of the Company)", known)[1], "")

    def test_a_known_place_is_split_off_longest_first(self):
        known = ex21.Places(["Kingdom", "United Kingdom"])
        self.assertEqual(ex21._split("Foo Ltd United Kingdom", known), ("Foo Ltd", "United Kingdom"))

    def test_an_unjudged_ending_is_no_place(self):
        self.assertEqual(ex21._split("Foo Co., Ltd. PRC", reading().places), ("Foo Co., Ltd. PRC", ""))
        self.assertEqual(ex21._split("Foo Co., Ltd. PRC", reading(["PRC"]).places), ("Foo Co., Ltd", "PRC"))

    def test_a_state_before_a_judged_country(self):
        self.assertEqual(ex21._split("NVIDIA International, Inc. Delaware, U.S.", reading(["U.S."]).places),
                         ("NVIDIA International, Inc", "Delaware, U.S."))

    def test_marks_are_punctuation_or_symbols(self):
        for line in ("• Foo Ltd", "** Foo Ltd", "➢ Foo Ltd", "(*) Foo Ltd", "i Foo Ltd", "(a) Foo Ltd", "† Foo Ltd"):
            self.assertEqual(ex21.unmarked(line), "Foo Ltd", line)
        self.assertEqual(ex21.unmarked("Ø Foo Ltd"), "Ø Foo Ltd")
        self.assertEqual(ex21.unmarked("A Foo Ltd"), "A Foo Ltd")


class SubsidiariesTest(unittest.TestCase):
    def test_lines_before_the_first_with_a_place_are_titles(self):
        read = read_of([("heading", "Exhibit 21.1"), ("heading", "SUBSIDIARIES OF ACME"), ("text", "Acme Ltd Bermuda"),
                        ("text", "Acme Pte Singapore")])
        self.assertEqual(found(read, reading=reading()), [("Acme Ltd", "Bermuda"), ("Acme Pte", "Singapore")])

    def test_a_list_of_names_with_one_place_keeps_the_names_before_it(self):
        read = read_of([("text", "Acme Ltd"), ("text", "Acme GmbH"), ("text", "Acme Ireland Ltd Bermuda"), ("text", "Acme SA"),
                        ("text", "Acme AB")])
        self.assertEqual(len(found(read, reading=reading())), 5)

    def test_a_list_of_names_only_keeps_every_named_line(self):
        read = read_of([("text", "d123dex21.htm"), ("text", "Acme Ltd"), ("text", "Acme GmbH"), ("text", "12")])
        self.assertEqual(found(read, reading=reading()), [("Acme Ltd", ""), ("Acme GmbH", "")])

    def test_bulleted_and_footnoted_lines_are_read(self):
        read = read_of([("text", "Acme Ltd Bermuda"), ("list_item", "• Acme Pte Singapore"), ("footnote", "(1) Acme BV Netherlands"),
                        ("footnote", "(1) 100% owned by Acme Ltd")])
        self.assertEqual(found(read, reading=reading()), [("Acme Ltd", "Bermuda"), ("Acme Pte", "Singapore"), ("Acme BV", "Netherlands")])

    def test_rows_before_the_first_with_a_place_are_column_labels(self):
        read = read_of(tables=[[("Name", "Jurisdiction"), ("Acme Ltd", "Bermuda"), ("Acme LLC", "USA (Delaware)"), ("1", "As of 2024")]])
        self.assertEqual(found(read, reading=reading()), [("Acme Ltd", "Bermuda"), ("Acme LLC", "USA (Delaware)")])

    def test_a_table_row_keeps_a_place_in_its_name_cell(self):
        read = read_of(tables=[[("Xilinx Ireland", "Ireland"), ("Benchmarq Corporation of South Korea", "Delaware"),
                                ("UCT Ltd. (a Bermuda company)", "Delaware")]])
        self.assertEqual(found(read, reading=reading(["Ireland", "South Korea"])),
                         [("Xilinx Ireland", "Ireland"), ("Benchmarq Corporation of South Korea", "Delaware"), ("UCT Ltd", "Bermuda")])

    def test_a_list_going_on_in_another_table_keeps_its_first_row_but_not_repeated_labels(self):
        read = read_of(tables=[[("Name", "Jurisdiction"), ("Acme Ltd", "Bermuda")],
                               [("Acme Korea Branch", "Korea, Republic Of"), ("Acme Pte", "Singapore")],
                               [("Name", "Jurisdiction"), ("Acme BV", "Netherlands")]])
        self.assertEqual(found(read, reading=reading()), [("Acme Ltd", "Bermuda"), ("Acme Korea Branch", "Korea, Republic Of"),
                                                          ("Acme Pte", "Singapore"), ("Acme BV", "Netherlands")])

    def test_only_headings_before_the_first_place_are_titles(self):
        read = read_of([("heading", "LIST OF SUBSIDIARIES"), ("text", "1. Acme (U.K.) Limited"), ("text", "2. Acme KK (Japan)"),
                        ("text", "3. Acme Pte (Singapore)"), ("text", "The following are subsidiaries:")])
        self.assertEqual(found(read, reading=reading(["Japan"])),
                         [("Acme (U.K.) Limited", ""), ("Acme KK", "Japan"), ("Acme Pte", "Singapore")])

    def test_a_marked_line_without_a_place_is_a_note_in_a_list_with_places(self):
        read = read_of([("text", "Acme Ltd Bermuda"), ("text", "(*) Inactive"), ("text", "Acme Pte Singapore")])
        self.assertEqual(found(read, reading=reading()), [("Acme Ltd", "Bermuda"), ("Acme Pte", "Singapore")])

    def test_a_group_heading_among_the_lines_does_not_outweigh_the_table(self):
        lines = [("text", "Acme Ltd Bermuda"), ("heading", "Foreign Subsidiaries"), ("text", "Acme Pte Singapore")]
        read = read_of(lines, tables=[[("Acme Ltd", "Bermuda"), ("Acme Pte", "Singapore")]])
        self.assertEqual([s.line for s in ex21.subsidiaries(read, reading=reading())], ["Acme Ltd Bermuda", "Acme Pte Singapore"])
        self.assertEqual(found(read, reading=reading()), [("Acme Ltd", "Bermuda"), ("Acme Pte", "Singapore")])

    def test_the_lines_judgement_drops_what_structure_keeps(self):
        read = read_of([("text", "Acme Ltd Bermuda"), ("heading", "FOREIGN SUBSIDIARIES"), ("text", "Acme Pte Singapore")])
        text, lines = ex21.judged_text(read)
        self.assertEqual(lines, ["Acme Ltd Bermuda", "FOREIGN SUBSIDIARIES", "Acme Pte Singapore"])
        self.assertEqual(len(found(read, reading=reading())), 3)
        self.assertEqual(found(read, reading=reading(unlisted={text: frozenset({2})})), [("Acme Ltd", "Bermuda"), ("Acme Pte", "Singapore")])

    def test_a_garbled_lines_answer_is_no_answer(self):
        text = "1. Acme Ltd\n2. Exhibit 21"
        self.assertEqual(ex21.unlisted_numbers(text, {"not_listed": [2]}), frozenset({2}))
        self.assertIsNone(ex21.unlisted_numbers(text, {"not_listed": [3]}))
        self.assertIsNone(ex21.unlisted_numbers(text, {"not_listed": ["2"]}))


class Client:
    provider = "fake"

    def __init__(self):
        self.seen = []

    def turn(self, request, callbacks):
        text = request.history[0]["text"]
        self.seen.append(text)
        tool = request.tools[0]["name"]
        if tool == "record_jurisdiction":
            answer = {"jurisdiction": text in ("PRC", "England and Wales"), "name": ""}
        else:
            answer = {"not_listed": [n for n, line in enumerate(text.splitlines(), 1) if "SUBSIDIARIES" in line]}
        return ModelTurn("", [ToolCall("1", tool, answer)], TOOL_CALLS, Tokens(input=50, output=5))


class JudgeTest(unittest.TestCase):
    FORMS = frozenset({("ltd",), ("co",), ("inc",), ("limited",)})

    def test_the_ending_is_what_follows_the_last_legal_form(self):
        known = reading().places
        self.assertEqual(ex21_judge.endings("Foo (Shanghai) Co., Ltd. PRC", known, self.FORMS, 1), ["PRC"])
        self.assertEqual(ex21_judge.endings("Foo Limited England and Wales", known, self.FORMS, 1), ["England and Wales"])
        self.assertEqual(ex21_judge.endings("Foo Ltd Bermuda", known, self.FORMS, 1), [])
        self.assertEqual(ex21_judge.endings("Foo Ltd", known, self.FORMS, 1), [])
        self.assertEqual(ex21_judge.endings("Foo Holdings Labuan", known, self.FORMS, 1),
                         ["Labuan", "Holdings Labuan"])

    def test_answers_are_asked_once_and_read_back_from_cache_only(self):
        folder = Path(tempfile.mkdtemp())
        read = read_of([("heading", "SUBSIDIARIES"), ("text", "Acme Ltd Bermuda"), ("text", "Acme Co., Ltd. PRC"),
                        ("text", "Acme Limited England and Wales"), ("heading", "FOREIGN SUBSIDIARIES"), ("text", "Acme Inc. Ohio")])
        endings, texts = ex21_judge.to_ask([read], reading().places, self.FORMS, 1)
        self.assertEqual(endings, ["PRC", "England and Wales", "SUBSIDIARIES", "Ohio"])
        client = Client()
        ex21_judge.ask_both(endings, texts, client, "m", folder)
        self.assertEqual(len(client.seen), 5)
        ex21_judge.ask_both(endings, texts, client, "m", folder)
        self.assertEqual(len(client.seen), 5)
        judged = ex21.reading_of(KNOWN, folder)
        self.assertEqual(found(read, reading=judged),
                         [("Acme Ltd", "Bermuda"), ("Acme Co., Ltd", "PRC"), ("Acme Limited", "England and Wales"), ("Acme Inc. Ohio", "")])

    def test_a_run_with_no_answer_leaves_the_model_read(self):
        folder = Path(tempfile.mkdtemp())
        ex21_judge.ask_both(["PRC"], [], Client(), "m", folder)
        with mock.patch.object(Client, "turn", lambda self, request, callbacks: ModelTurn("", [], LENGTH, Tokens())):
            ex21_judge.ask_both(["PRC"], [], Client(), "other", folder)
        self.assertEqual(ex21.judged(ex21.JURISDICTION_QUESTION, folder), {"PRC": {"jurisdiction": True, "name": ""}})

    def test_only_the_named_models_answers_are_read(self):
        folder = Path(tempfile.mkdtemp())
        ex21_judge.ask_both(["PRC"], [], Client(), "m", folder)
        (folder / ex21.JURISDICTION_QUESTION.family / ex21.MODEL_FILE).write_text("other\n")
        self.assertEqual(ex21.judged(ex21.JURISDICTION_QUESTION, folder), {})


if __name__ == "__main__":
    unittest.main()

"""Fixed-prompt judgements: versions follow the prompt, answers are cached by digest, failures are asked again, and the
budget is kept."""

import tempfile
import unittest
from pathlib import Path

from linkgraph.llm import judge
from linkgraph.llm.model import END, PROFILES, TOOL_CALLS, ModelTurn, Tokens, ToolCall

TOOL = {"name": "record_answer", "description": "Record the answer.",
        "input_schema": {"type": "object", "required": ["named"], "properties": {"named": {"type": "boolean"}}}}
QUESTION = judge.Question("named_firm", "Say whether the text names a firm.", TOOL)


class Client:
    provider = "fake"

    def __init__(self, answer=None, call=True):
        self.answer, self.call, self.seen = answer, call, []

    def turn(self, request, callbacks):
        text = request.history[0]["text"]
        self.seen.append(text)
        if not self.call:
            return ModelTurn("no tool", [], END, Tokens(input=50, output=5))
        return ModelTurn("", [ToolCall("1", "record_answer", self.answer(text))], TOOL_CALLS, Tokens(input=50, output=5))


class JudgeTest(unittest.TestCase):
    def setUp(self):
        self.cache = Path(tempfile.mkdtemp())
        self.price = PROFILES["claude-haiku-5-5"]

    def test_the_version_follows_the_prompt_and_the_tool(self):
        self.assertEqual(QUESTION.version, judge.Question("named_firm", QUESTION.system, TOOL).version)
        self.assertNotEqual(QUESTION.version, judge.Question("named_firm", QUESTION.system + " Be brief.", TOOL).version)
        self.assertRegex(QUESTION.version, r"^named_firm-[0-9a-f]{12}$")

    def test_answers_are_cached_and_not_asked_again(self):
        client = Client(lambda text: {"named": text == "Apple Inc."})
        first = judge.ask(QUESTION, ["Apple Inc.", "Customer A", "Apple Inc."], client, "m", self.price, 1.0, self.cache)
        self.assertEqual(first.answers, {"Apple Inc.": {"named": True}, "Customer A": {"named": False}})
        self.assertEqual(first.requests, 2)
        again = judge.ask(QUESTION, ["Apple Inc."], Client(lambda text: {"named": False}), "m", self.price, 1.0, self.cache)
        self.assertEqual((again.answers, again.requests), ({"Apple Inc.": {"named": True}}, 0))

    def test_a_reply_without_the_tool_is_not_cached(self):
        failed = judge.ask(QUESTION, ["Apple Inc."], Client(call=False), "m", self.price, 1.0, self.cache)
        self.assertEqual(failed.answers, {"Apple Inc.": None})
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_the_budget_stops_before_a_request_that_could_pass_it(self):
        client = Client(lambda text: {"named": True})
        result = judge.ask(QUESTION, ["Apple Inc."], client, "m", self.price, 0.0, self.cache)
        self.assertEqual((result.answers, result.unasked, client.seen), ({"Apple Inc.": None}, 1, []))


if __name__ == "__main__":
    unittest.main()

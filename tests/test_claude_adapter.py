"""The Claude adapter in linkgraph/llm/providers/claude.py, driven through the real SDK over a scripted HTTP transport."""

from __future__ import annotations

import json
import unittest

from linkgraph.llm import model
from linkgraph.llm.model import CONTEXT_FULL, LENGTH, REFUSED, TOOL_CALLS, Callbacks, ModelError, TurnRequest

try:
    import anthropic
    import httpx2
except ImportError:
    anthropic = None

TOOLS = [{"name": "find", "description": "Find passages", "input_schema": {"type": "object", "properties": {"q": {"type": "string"}}}}]


def sse(*events: dict) -> bytes:
    return "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events).encode()


def reply(blocks: list[tuple[dict, list[dict]]], stop: str, model_id: str = "claude-sonnet-5-5", stop_details: dict | None = None) -> bytes:
    """A streamed message: each block's start and deltas, then the stop reason and usage."""
    events: list[dict] = [{"type": "message_start", "message": {
        "id": "msg_1", "type": "message", "role": "assistant", "content": [], "model": model_id, "stop_reason": None,
        "stop_sequence": None, "usage": {"input_tokens": 100, "output_tokens": 1, "cache_read_input_tokens": 40,
                                         "cache_creation_input_tokens": 10}}}]
    for index, (start, deltas) in enumerate(blocks):
        events.append({"type": "content_block_start", "index": index, "content_block": start})
        events += [{"type": "content_block_delta", "index": index, "delta": delta} for delta in deltas]
        events.append({"type": "content_block_stop", "index": index})
    events.append({"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None, "stop_details": stop_details},
                   "usage": {"output_tokens": 7}})
    events.append({"type": "message_stop"})
    return sse(*events)


TEXT_AND_CALL = reply([({"type": "thinking", "thinking": "", "signature": ""},
                        [{"type": "thinking_delta", "thinking": "hmm"}, {"type": "signature_delta", "signature": "sig"}]),
                       ({"type": "text", "text": ""}, [{"type": "text_delta", "text": "Looking"}]),
                       ({"type": "tool_use", "id": "toolu_1", "name": "find", "input": {}},
                        [{"type": "input_json_delta", "partial_json": '{"q": '}, {"type": "input_json_delta", "partial_json": '"tsmc"}'}])],
                      "tool_use")


def described(model_id: str, **changes) -> dict:
    """A model as the Models API describes it."""
    return {"type": "model", "id": model_id, "display_name": model_id, "created_at": "2026-01-01T00:00:00Z", "max_input_tokens": 1_000_000,
            "max_tokens": 128_000, "allowed_fallback_models": ["claude-other"], **changes}


@unittest.skipIf(anthropic is None, "needs linkgraph/requirements-anthropic.txt")
class ClaudeAdapterTests(unittest.TestCase):
    def client(self, *replies: tuple[int, bytes], info: dict | None = None, counted: int = 10):
        from linkgraph.llm.providers.claude import Claude

        self.sent: list[tuple[dict, dict]] = []
        self.asked: list[str] = []
        queue = list(replies)

        def handle(request):
            if "/models/" in request.url.path:
                self.asked.append(request.url.path)
                found = info if info is not None else described("claude-sonnet-5-5")
                return httpx2.Response(200 if found else 404, json=found or {"type": "error", "error": {"type": "not_found_error", "message": "no"}})
            if request.url.path.endswith("/count_tokens"):
                return httpx2.Response(200, json={"input_tokens": counted})
            self.sent.append((dict(request.headers), json.loads(request.content)))
            status, body = queue.pop(0)
            kind = "text/event-stream" if status == 200 else "application/json"
            return httpx2.Response(status, content=body, headers={"content-type": kind})

        sdk = anthropic.Anthropic(api_key="key", max_retries=0, http_client=httpx2.Client(transport=httpx2.MockTransport(handle)))
        return Claude(sdk)

    def request(self, model_id: str = "claude-sonnet-5-5", **changes) -> TurnRequest:
        return TurnRequest(**{"model": model_id, "system": "sys", "tools": TOOLS, "history": [model.user("hi")],
                              "max_output_tokens": 1000, **changes})

    def test_text_a_tool_call_and_what_was_sent(self):
        shown: dict[str, list] = {"text": [], "reasoning": [], "tool": []}
        callbacks = Callbacks(on_text=shown["text"].append, on_reasoning=shown["reasoning"].append,
                              on_tool_input=lambda *args: shown["tool"].append(args))
        turn = self.client((200, TEXT_AND_CALL)).turn(self.request(effort="high"), callbacks)

        self.assertEqual((turn.text, turn.stop), ("Looking", TOOL_CALLS))
        self.assertEqual([(call.id, call.name, call.input) for call in turn.tool_calls], [("toolu_1", "find", {"q": "tsmc"})])
        self.assertEqual((turn.tokens.input, turn.tokens.cache_read, turn.tokens.cache_write, turn.tokens.output), (100, 40, 10, 7))
        self.assertEqual(shown, {"text": ["Looking"], "reasoning": ["hmm"], "tool": [(0, "find", '{"q": '), (0, "find", '{"q": "tsmc"}')]})
        self.assertEqual([block["type"] for block in turn.native["content"]], ["thinking", "text", "tool_use"])

        headers, body = self.sent[0]
        self.assertIn("server-side-fallback-2026-07-01", headers["anthropic-beta"])
        self.assertEqual((body["fallbacks"], body["output_config"], body["cache_control"]), ("default", {"effort": "high"}, {"type": "ephemeral"}))
        self.assertNotIn("eager_input_streaming", body["tools"][0])     # so the server checks a tool call's JSON
        self.assertEqual(body["max_tokens"], 1000 + 16_000)             # room for thinking on top of the answer
        self.assertNotIn("tool_choice", body)
        self.assertNotIn("thinking", body)

    def test_a_model_without_a_fallback_asks_for_none(self):
        for info in (described("claude-a", allowed_fallback_models=None), {}):      # {}: the Models API does not know it
            model_id = "claude-a"
            done = reply([({"type": "text", "text": ""}, [{"type": "text_delta", "text": "ok"}])], "end_turn", model_id)
            self.client((200, done), info=info).turn(self.request(model_id, tools=[]), Callbacks())
            headers, body = self.sent[0]
            self.assertNotIn("fallbacks", body)
            self.assertNotIn("server-side-fallback", headers.get("anthropic-beta", ""))
            self.assertNotIn("tools", body)

    def test_a_model_is_described_once_and_never_asked_for_more_than_it_writes(self):
        done = reply([({"type": "text", "text": ""}, [{"type": "text_delta", "text": "ok"}])], "end_turn")
        client = self.client((200, done), (200, done), info=described("claude-sonnet-5-5", max_tokens=8_000))
        for _ in range(2):
            client.turn(self.request(), Callbacks())
        self.assertEqual([body["max_tokens"] for _, body in self.sent], [8_000, 8_000])
        self.assertEqual(len(self.asked), 1)

    def test_history_goes_back_whole_to_the_same_model_and_rebuilt_for_another(self):
        done = reply([({"type": "text", "text": ""}, [{"type": "text_delta", "text": "done"}])], "end_turn")
        client = self.client((200, TEXT_AND_CALL), (200, done), (200, done))
        first = client.turn(self.request(), Callbacks())
        results = {"role": "tool", "results": [{"id": "toolu_1", "name": "find", "content": "found", "is_error": False}]}
        history = [model.user("hi"), model.assistant(first, "anthropic", "claude-sonnet-5-5"), results]

        client.turn(self.request(history=history), Callbacks())
        client.turn(self.request("claude-opus-5-5", history=history), Callbacks())

        same, other = self.sent[1][1]["messages"], self.sent[2][1]["messages"]
        self.assertEqual([block["type"] for block in same[1]["content"]], ["thinking", "text", "tool_use"])
        self.assertEqual(same[1]["content"][0]["signature"], "sig")
        self.assertEqual(other[1]["content"], [{"type": "text", "text": "Looking"},
                                               {"type": "tool_use", "id": "toolu_1", "name": "find", "input": {"q": "tsmc"}}])
        self.assertEqual(same[2], {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "found",
                                                                 "is_error": False}]})

    def test_a_call_cut_off_at_the_limit_is_length(self):
        cut = reply([({"type": "tool_use", "id": "toolu_1", "name": "find", "input": {}},
                      [{"type": "input_json_delta", "partial_json": '{"q": "ts'}])], "max_tokens")
        self.assertEqual(self.client((200, cut)).turn(self.request(), Callbacks()).stop, LENGTH)

    def test_a_refusal_and_a_fallback_are_noted(self):
        refused = reply([], "refusal", "claude-sonnet-5", {"type": "refusal", "category": "cyber", "explanation": "declined"})
        with self.assertLogs("linkgraph.llm.providers", "WARNING"):
            turn = self.client((200, refused)).turn(self.request(), Callbacks())
        self.assertEqual((turn.stop, turn.notes["refusal"], turn.notes["served_by"]), (REFUSED, "declined", "claude-sonnet-5"))

    def test_errors(self):
        def error(kind: str, message: str) -> bytes:
            return json.dumps({"type": "error", "error": {"type": kind, "message": message}}).encode()

        refused = (400, error("invalid_request_error", "in any words"))
        self.assertEqual(self.client(refused, counted=1_200_000).turn(self.request(), Callbacks()).stop, CONTEXT_FULL)
        self.assertEqual(self.client((413, error("request_too_large", "no"))).turn(self.request(), Callbacks()).stop, CONTEXT_FULL)
        for status, kind in ((400, "rejected"), (401, "rejected"), (529, "busy"), (429, "busy")):
            with self.assertRaises(ModelError) as caught:
                self.client((status, error("error", "no"))).turn(self.request(), Callbacks())
            self.assertEqual(caught.exception.kind, kind)

    def test_client_for_picks_this_adapter(self):
        from linkgraph.extract import llm_arm
        from linkgraph.llm.providers.claude import Claude

        for spec in ("anthropic:claude-sonnet-5-5", "claude-sonnet-5-5"):
            client, name, profile = llm_arm.client_for(spec)
            self.assertIsInstance(client, Claude)
            self.assertEqual((name, profile), ("claude-sonnet-5-5", None))
        with self.assertRaises(SystemExit):
            llm_arm.client_for("openrouterr:openai/gpt-5.6-sol")


if __name__ == "__main__":
    unittest.main()

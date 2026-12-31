"""The model interface in linkgraph/llm: profiles, and the Chat Completions client over a scripted transport."""

from __future__ import annotations

import copy
import email.message
import io
import json
import os
import unittest
import urllib.error
import urllib.request
import urllib.response
from unittest import mock

from linkgraph.llm import model
from linkgraph.llm.model import (
    CONTEXT_FULL, END, ERROR, LENGTH, REFUSED, TOOL_CALLS, Callbacks, ModelConfigError, ModelError, ModelTurn,
    Profile, Tokens, ToolCall, TurnRequest,
)
from linkgraph.llm.providers import openai_compatible as oc
from linkgraph.llm.providers.openai_compatible import OpenAICompatible

TOOLS = [{"name": "find", "description": "Find passages", "input_schema": {"type": "object", "properties": {"q": {"type": "string"}}}}]


def chunk(delta: dict | None = None, finish: str | None = None, usage: dict | None = None) -> str:
    body: dict = {"choices": [{"delta": delta or {}, "finish_reason": finish}]}
    if usage is not None:
        body["usage"] = usage
    return json.dumps(body)


class Script:
    """A transport that records each request and plays the next scripted reply: payloads, or an error after them."""

    def __init__(self, *replies: list[str] | tuple[list[str], ModelError]) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[str, dict, dict]] = []

    def __call__(self, url, headers, body):
        self.calls.append((url, dict(headers), copy.deepcopy(body)))
        reply = self.replies.pop(0)
        payloads, error = reply if isinstance(reply, tuple) else (reply, None)
        return self._play(payloads, error)

    @staticmethod
    def _play(payloads, error):
        yield from payloads
        if error is not None:
            raise error

    @property
    def bodies(self) -> list[dict]:
        return [body for _, _, body in self.calls]


DONE = [chunk({"content": "ok"}, "stop"), "[DONE]"]


def request(model_id: str = "m", **changes) -> TurnRequest:
    return TurnRequest(**{"model": model_id, "system": "sys", "tools": [], "history": [model.user("hi")], "max_output_tokens": 1000,
                          **changes})


def client(dialect: str, script: Script, api_key: str = "key", waits: list | None = None) -> OpenAICompatible:
    return OpenAICompatible(dialect, base_url="http://example.test/v1/", api_key=api_key, transport=script,
                            wait=(waits if waits is not None else []).append)


class OutputLimitTests(unittest.TestCase):
    def test_output_limit(self):
        self.assertEqual(model.output_limit(Profile("x", 100_000), 50_000), 25_000)
        self.assertEqual(model.output_limit(Profile("x", 400_000), 50_000), 32_000)
        self.assertEqual(model.output_limit(Profile("x", 400_000, max_output=8_000), 50_000), 8_000)
        self.assertEqual(model.output_limit(Profile("x", 400_000), 1_000), 1_000)


class ResolveTests(unittest.TestCase):
    def resolve(self, spec: str, context: int | None = None, **env: str):
        clean = {"LINKGRAPH_LLM_CONTEXT_TOKENS": "", "LINKGRAPH_LLM_OUTPUT_TOKENS": "", **env}
        with mock.patch.dict(os.environ, clean):
            return model.resolve(spec, context)

    def test_a_bare_id(self):
        self.assertEqual(self.resolve("claude-x"), ("anthropic", "claude-x", None))
        self.assertEqual(self.resolve("gpt-x"), ("openai", "gpt-x", Profile("openai", 128_000)))
        self.assertEqual(self.resolve("gpt-x"), self.resolve("openai:gpt-x"))
        self.assertEqual(self.resolve("nobody:model"), ("anthropic", "nobody:model", None))

    def test_the_anthropic_prefix_names_the_same_model(self):
        self.assertEqual(self.resolve("anthropic:claude-sonnet-5-5"), self.resolve("claude-sonnet-5-5"))
        self.assertEqual(self.resolve("anthropic:claude-x"), ("anthropic", "claude-x", None))

    def test_a_local_model_needs_its_context(self):
        with self.assertRaises(ModelConfigError):
            self.resolve("ollama:qwen3:32b")
        provider, name, profile = self.resolve("ollama:qwen3:32b", LINKGRAPH_LLM_CONTEXT_TOKENS="100000")
        self.assertEqual((provider, name, profile.window, profile.max_output), ("ollama", "qwen3:32b", 100_000, None))
        self.assertEqual(self.resolve("vllm:m", 70_000, LINKGRAPH_LLM_CONTEXT_TOKENS="100000")[2].window, 70_000)

    def test_a_hosted_model_without_a_window_is_assumed(self):
        provider, name, profile = self.resolve("openrouter:qwen/qwen3-max")
        self.assertEqual((provider, name, profile.window), ("openrouter", "qwen/qwen3-max", 128_000))

    def test_limits(self):
        with self.assertRaises(ModelConfigError):
            self.resolve("ollama:m", 32_000)
        with self.assertRaises(ModelConfigError):
            self.resolve("openrouter:m", LINKGRAPH_LLM_OUTPUT_TOKENS="2000")
        self.assertEqual(self.resolve("openrouter:m", LINKGRAPH_LLM_OUTPUT_TOKENS="8000")[2].max_output, 8_000)


class ConversationTests(unittest.TestCase):
    def test_entries_and_what_goes_back_to_whom(self):
        self.assertEqual(model.user("hi"), {"role": "user", "text": "hi"})
        turn = ModelTurn("said", [ToolCall("c1", "find", {"q": "x"})], TOOL_CALLS, Tokens(), native={"reasoning": "r"})
        entry = model.assistant(turn, "ollama", "m")
        self.assertEqual(entry, {"role": "assistant", "text": "said", "tool_calls": [{"id": "c1", "name": "find", "input": {"q": "x"}, "raw": ""}],
                                 "native": {"provider": "ollama", "model": "m", "data": {"reasoning": "r"}}})
        self.assertEqual(model.native_for(entry, "ollama", "m"), {"reasoning": "r"})
        self.assertEqual(model.native_for(entry, "ollama", "other"), {})
        self.assertEqual(model.native_for(entry, "vllm", "m"), {})
        self.assertIsNone(model.assistant(ModelTurn("", [], END, Tokens()), "ollama", "m")["native"])

    def test_callbacks_do_nothing_by_default(self):
        callbacks = Callbacks()
        callbacks.on_text("x"), callbacks.on_reasoning("x"), callbacks.on_tool_input(0, "find", "{")


class RequestTests(unittest.TestCase):
    def test_address_headers_and_key(self):
        script = Script(DONE, DONE)
        client("openrouter", script).turn(request(), Callbacks())
        url, headers, _ = script.calls[0]
        self.assertEqual(url, "http://example.test/v1/chat/completions")
        self.assertEqual(headers, {"Content-Type": "application/json", "Accept": "text/event-stream", "Authorization": "Bearer key"})
        client("ollama", script, api_key="").turn(request(), Callbacks())
        self.assertNotIn("Authorization", script.calls[1][1])

    def test_a_keyed_endpoint_without_a_key_is_refused_before_sending(self):
        script = Script()
        with self.assertRaises(ModelError) as caught:
            client("openai", script, api_key="").turn(request(), Callbacks())
        self.assertEqual(caught.exception.kind, "rejected")
        self.assertEqual(script.calls, [])

    def body(self, dialect: str, **changes) -> dict:
        script = Script(DONE)
        client(dialect, script).turn(request(**changes), Callbacks())
        return script.bodies[0]

    def test_body_by_dialect(self):
        self.assertEqual(self.body("ollama", tools=TOOLS, effort="xhigh"), {
            "model": "m", "stream": True, "max_tokens": 1000, "stream_options": {"include_usage": True}, "reasoning_effort": "high",
            "messages": [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}],
            "tools": [{"type": "function", "function": {"name": "find", "description": "Find passages", "parameters": TOOLS[0]["input_schema"]}}]})
        openai = self.body("openai", effort="low")
        self.assertEqual((openai["max_completion_tokens"], openai["reasoning_effort"]), (1000, "low"))
        self.assertNotIn("max_tokens", openai)
        self.assertNotIn("tools", openai)
        openrouter = self.body("openrouter", effort="xhigh")
        self.assertEqual(openrouter["reasoning"], {"effort": "xhigh"})
        self.assertNotIn("stream_options", openrouter)
        deepseek = self.body("deepseek", effort="high")
        self.assertFalse({"reasoning", "reasoning_effort"} & deepseek.keys())
        self.assertNotIn("reasoning_effort", self.body("ollama", effort="extreme"))

    def test_a_model_that_refuses_tools_with_reasoning_gets_effort_none_from_then_on(self):
        refusal = ([], ModelError("rejected", 'HTTP 400: {"error": {"message": "no", "param": "reasoning_effort"}}', status=400))
        for effort in (None, "high"):
            script = Script(refusal, DONE, DONE, DONE)
            openai = client("openai", script)
            with self.assertLogs("linkgraph.llm.providers", "WARNING"):
                openai.turn(request(tools=TOOLS, effort=effort), Callbacks())
            openai.turn(request(tools=TOOLS, effort=effort), Callbacks())
            openai.turn(request(effort="high"), Callbacks())        # no tools
            self.assertEqual([body.get("reasoning_effort") for body in script.bodies], [effort, "none", "none", "high"])

    def test_a_refusal_that_no_change_answers_is_raised(self):
        refusal = ([], ModelError("rejected", "reasoning_effort is not taken", status=400))
        script = Script(refusal, refusal, refusal)
        with self.assertLogs("linkgraph.llm.providers", "WARNING"), self.assertRaises(ModelError):
            client("openai", script).turn(request(tools=TOOLS, effort="high"), Callbacks())
        self.assertEqual([body.get("reasoning_effort") for body in script.bodies], ["high", "none", None])

    def history(self, provider: str) -> list[dict]:
        native = {"provider": provider, "model": "m", "data": {"reasoning": "thought", "reasoning_details": [{"type": "t", "text": "d"}]}}
        return [model.user("q"),
                {"role": "assistant", "text": "", "native": native, "tool_calls": [
                    {"id": "c1", "name": "find", "input": {"q": "x"}, "raw": ""}, {"id": "c2", "name": "find", "input": None, "raw": "{bad"}]},
                {"role": "tool", "results": [{"id": "c1", "name": "find", "content": "found", "is_error": False},
                                             {"id": "c2", "name": "find", "content": "unreadable", "is_error": True}]},
                {"role": "assistant", "text": "", "tool_calls": [], "native": None},
                {"role": "assistant", "text": "answer", "tool_calls": [], "native": native}]

    def test_messages_and_what_is_sent_back(self):
        messages = self.body("deepseek", history=self.history("deepseek"))["messages"]
        self.assertEqual(messages, [
            {"role": "system", "content": "sys"}, {"role": "user", "content": "q"},
            {"role": "assistant", "content": None, "reasoning_content": "thought", "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "find", "arguments": '{"q": "x"}'}},
                {"id": "c2", "type": "function", "function": {"name": "find", "arguments": "{bad"}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "found"}, {"role": "tool", "tool_call_id": "c2", "content": "unreadable"},
            {"role": "assistant", "content": ""},
            {"role": "assistant", "content": "answer", "reasoning_content": "thought"}])
        openrouter = self.body("openrouter", history=self.history("openrouter"))["messages"]
        self.assertEqual(openrouter[-1], {"role": "assistant", "content": "answer", "reasoning_details": [{"type": "t", "text": "d"}]})
        litellm = self.body("litellm", history=self.history("litellm"))["messages"]
        self.assertEqual(litellm[-1], {"role": "assistant", "content": "answer", "thinking_blocks": [{"type": "t", "text": "d"}]})
        other = self.body("deepseek", history=self.history("openrouter"))["messages"]
        self.assertEqual(other[-1], {"role": "assistant", "content": "answer"})


class ReplyTests(unittest.TestCase):
    def turn(self, payloads: list[str], dialect: str = "ollama", callbacks: Callbacks | None = None) -> ModelTurn:
        return client(dialect, Script(payloads)).turn(request(), callbacks or Callbacks())

    def test_text_reasoning_tool_calls_and_tokens(self):
        seen: list = []
        callbacks = Callbacks(on_text=lambda t: seen.append(("text", t)), on_reasoning=lambda t: seen.append(("reasoning", t)),
                              on_tool_input=lambda i, n, j: seen.append(("tool", i, n, j)))
        usage = {"prompt_tokens": 100, "completion_tokens": 20, "prompt_tokens_details": {"cached_tokens": 30, "cache_write_tokens": 10},
                 "completion_tokens_details": {"reasoning_tokens": 5}}
        turn = self.turn([
            chunk({"reasoning": "hm"}), chunk({"content": "Hel"}), chunk({"content": "lo"}),
            chunk({"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "find", "arguments": '{"q":'}}]}),
            chunk({"tool_calls": [{"index": 0, "id": "", "function": {"arguments": ' "x"}'}}]}),
            chunk({"tool_calls": [{"index": 1, "function": {"name": "bad", "arguments": "{oops"}}]}),
            chunk({"tool_calls": [{"index": 2, "id": "c3", "function": {"name": "none"}}]}),
            chunk(finish="tool_calls"), json.dumps({"choices": [], "usage": usage}), "[DONE]", "not read"], callbacks=callbacks)
        self.assertEqual(turn.text, "Hello")
        self.assertEqual(turn.tool_calls, [ToolCall("c1", "find", {"q": "x"}, '{"q": "x"}'), ToolCall("call_1", "bad", None, "{oops"),
                                           ToolCall("c3", "none", {}, "")])
        self.assertEqual(turn.stop, TOOL_CALLS)
        self.assertEqual(turn.tokens, Tokens(input=60, cache_read=30, cache_write=10, output=20, reasoning=5))
        self.assertEqual((turn.native, turn.notes), ({"reasoning": "hm"}, {"finish_reason": "tool_calls"}))
        self.assertEqual(seen, [("reasoning", "hm"), ("text", "Hel"), ("text", "lo"), ("tool", 0, "find", '{"q":'),
                                ("tool", 0, "find", '{"q": "x"}'), ("tool", 1, "bad", "{oops")])

    def test_stop_reasons(self):
        self.assertEqual(self.turn([chunk({"content": "a"}, "stop")]).stop, END)
        self.assertEqual(self.turn([chunk({"content": "a"}, "length")]).stop, LENGTH)
        self.assertEqual(self.turn([chunk({"content": "a"}, "content_filter")]).stop, REFUSED)
        self.assertEqual(self.turn([chunk({"content": "a"}, "insufficient_system_resource")]).stop, ERROR)
        self.assertEqual(self.turn([chunk({"content": "a"}, "something_new")]).stop, ERROR)
        self.assertEqual(self.turn([chunk({"content": "a"})]).stop, END)
        refused = self.turn([chunk({"refusal": "no"}, "stop")])
        self.assertEqual((refused.stop, refused.notes), (REFUSED, {"finish_reason": "stop", "refusal": "no"}))

    def test_reasoning_details_are_joined_and_shown(self):
        seen: list = []
        turn = self.turn([chunk({"reasoning_details": [{"type": "reasoning.text", "index": 0, "text": "a"}]}),
                          chunk({"reasoning_details": [{"type": "reasoning.text", "index": 0, "text": "b", "signature": "s"}]}),
                          chunk({"content": "x"}, "stop")], dialect="openrouter", callbacks=Callbacks(on_reasoning=seen.append))
        self.assertEqual(turn.native, {"reasoning": "ab", "reasoning_details": [{"type": "reasoning.text", "index": 0, "text": "ab", "signature": "s"}]})
        self.assertEqual(seen, ["a", "b"])
        self.assertEqual(oc.joined([{"type": "a", "index": 0, "text": "x"}, "junk", {"type": "b", "index": 0, "text": "y"}]),
                         [{"type": "a", "index": 0, "text": "x"}, {"type": "b", "index": 0, "text": "y"}])

    def test_tokens_as_providers_report_them(self):
        self.assertEqual(oc.tokens_from({"prompt_tokens": 50, "prompt_cache_hit_tokens": 20, "completion_tokens": 3}), Tokens(input=30, cache_read=20, output=3))
        self.assertEqual(oc.tokens_from(None), Tokens())

    def test_unreadable_replies(self):
        for payloads in ([], ["[DONE]"], ["{not json"]):
            with self.assertRaises(ModelError) as caught:
                self.turn(payloads)
            self.assertEqual(caught.exception.kind, "unreadable")


class ErrorTests(unittest.TestCase):
    def fail(self, script: Script, dialect: str = "openrouter", waits: list | None = None) -> ModelError:
        with self.assertRaises(ModelError) as caught:
            client(dialect, script, waits=waits).turn(request(), Callbacks())
        return caught.exception

    def test_errors_inside_a_reply(self):
        def error(body: dict) -> Script:
            return Script([json.dumps({"error": body})])
        self.assertEqual(self.fail(error({"code": 401, "message": "bad key"})).kind, "rejected")
        blocked = self.fail(error({"code": 403, "message": "Request blocked", "metadata": {"patterns": ["ignore previous"]}}))
        self.assertEqual((blocked.kind, blocked.patterns), ("blocked", ("ignore previous",)))
        self.assertEqual(self.fail(error({"code": 403, "message": "budget"})).kind, "rejected")
        refused = {"code": 400, "message": "maximum context length is 8192"}
        self.assertEqual(self.fail(error(refused)).kind, "rejected")
        full = OpenAICompatible("openrouter", api_key="key", transport=error(refused), window=10).turn(request(), Callbacks())
        self.assertEqual((full.stop, full.text, full.tool_calls, full.tokens, full.notes["finish_reason"]), (CONTEXT_FULL, "", [], Tokens(), None))
        self.assertIn("maximum context length", full.notes["error"])

    def test_a_busy_endpoint_is_asked_again_three_times(self):
        waits: list = []
        busy = ([], ModelError("busy", "HTTP 503"))
        with self.assertLogs("linkgraph.llm.providers", "WARNING"):
            self.assertEqual(self.fail(Script(busy, busy, busy, busy), waits=waits).kind, "busy")
        self.assertEqual(waits, [5.0, 15.0, 45.0])
        script = Script([json.dumps({"error": {"code": 429, "message": "slow"}})], DONE)
        with self.assertLogs("linkgraph.llm.providers", "WARNING"):
            self.assertEqual(client("openrouter", script, waits=waits).turn(request(), Callbacks()).text, "ok")
        self.assertEqual(len(script.calls), 2)

    def test_when_a_busy_endpoint_is_not_asked_again(self):
        waits: list = []
        script = Script(([], ModelError("busy", "x", retry_after=2.0)), DONE)
        with self.assertLogs("linkgraph.llm.providers", "WARNING"):
            client("openrouter", script, waits=waits).turn(request(), Callbacks())
        self.assertEqual(waits, [2.0])
        self.assertEqual(self.fail(Script(([], ModelError("busy", "x", retry_after=3600.0))), waits=waits).retry_after, 3600.0)
        self.assertEqual(self.fail(Script(([chunk({"content": "half"})], ModelError("busy", "x")))).kind, "busy")
        self.assertEqual(waits, [2.0])
        self.assertEqual(self.fail(Script(([], ModelError("unreachable", "x")))).kind, "unreachable")

    def test_reasoning_before_a_busy_refusal_does_not_stop_a_retry(self):
        script = Script(([chunk({"reasoning": "hm"})], ModelError("busy", "x")), DONE)
        with self.assertLogs("linkgraph.llm.providers", "WARNING"):
            self.assertEqual(client("ollama", script).turn(request(), Callbacks()).text, "ok")

    def test_a_setting_the_model_does_not_take_is_left_out_from_then_on(self):
        unsupported = ModelError("rejected", "HTTP 400: litellm.UnsupportedParamsError: m does not support parameters: ['reasoning_effort']")
        script = Script(([], unsupported), DONE, DONE)
        litellm = client("litellm", script)
        with self.assertLogs("linkgraph.llm.providers", "WARNING"):
            litellm.turn(request(effort="high"), Callbacks())
        litellm.turn(request(effort="high"), Callbacks())
        self.assertEqual([body.get("reasoning_effort") for body in script.bodies], ["high", None, None])
        self.assertTrue(all("stream_options" in body for body in script.bodies))
        self.assertEqual(self.fail(Script(([], ModelError("rejected", "does not support parameters: ['temperature']"))), "litellm").kind, "rejected")

    def test_a_long_request_refused_for_the_account_is_still_an_error(self):
        for said in (ModelError("rejected", "bad key", status=401), ModelError("rejected", "no status")):
            with self.assertRaises(ModelError):
                OpenAICompatible("openai", api_key="key", transport=Script(([], said)), window=10).turn(request(), Callbacks())

    def test_a_context_full_error_from_the_transport_is_a_turn(self):
        turn = client("ollama", Script(([], ModelError("context_full", "too long")))).turn(request(), Callbacks())
        self.assertEqual((turn.stop, turn.notes), (CONTEXT_FULL, {"finish_reason": None, "error": "too long"}))


class TransportTests(unittest.TestCase):
    def test_retry_after_and_filter_patterns(self):
        self.assertEqual(oc.retry_after({"Retry-After": "3"}), 3.0)
        self.assertEqual(oc.retry_after({"X-RateLimit-Reset": "1700000010000"}, now=1_700_000_000.0), 10.0)
        self.assertEqual(oc.retry_after(said='{"X-RateLimit-Reset": "1700000005"}', now=1_700_000_000.0), 5.0)
        self.assertEqual(oc.retry_after({"X-RateLimit-Reset": "1600000000"}, now=1_700_000_000.0), 0.0)
        self.assertIsNone(oc.retry_after({"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}))
        self.assertIsNone(oc.retry_after())
        said = json.dumps({"error": {"message": "Request blocked", "metadata": {"patterns": ["a", 1]}}})
        self.assertEqual(oc.filter_patterns(403, said), ("a", "1"))
        self.assertEqual(oc.filter_patterns(403, "Request blocked (cut sh"), ())
        self.assertIsNone(oc.filter_patterns(403, "over budget"))
        self.assertIsNone(oc.filter_patterns(400, said))
        flagged = json.dumps({"message": "Invalid prompt: your prompt was flagged", "code": "invalid_prompt"})
        self.assertEqual((oc.filter_patterns(400, flagged), oc.filter_patterns("invalid_prompt", flagged)), ((), ()))
        self.assertIsNone(oc.filter_patterns(400, json.dumps({"message": "Invalid value", "code": "invalid_value"})))

    def http_error(self, code: int, said: str, headers: dict | None = None) -> ModelError:
        error = urllib.error.HTTPError("http://example.test", code, "error", headers or {}, io.BytesIO(said.encode()))
        with mock.patch.object(oc._OPENER, "open", side_effect=error), self.assertRaises(ModelError) as caught:
            list(oc.http_transport()("http://example.test", {}, {}))
        return caught.exception

    def test_http_errors_by_kind(self):
        busy = self.http_error(429, "slow down", {"Retry-After": "7"})
        self.assertEqual((busy.kind, busy.retry_after), ("busy", 7.0))
        self.assertIn("HTTP 429 from the model endpoint: slow down", str(busy))
        self.assertEqual(self.http_error(502, "").kind, "busy")
        self.assertEqual(self.http_error(413, "").kind, "context_full")
        rejected = self.http_error(400, "bad field")
        self.assertEqual((rejected.kind, rejected.status), ("rejected", 400))
        blocked = self.http_error(403, json.dumps({"error": {"message": "Request blocked", "metadata": {"patterns": ["p"]}}}))
        self.assertEqual((blocked.kind, blocked.patterns), ("blocked", ("p",)))
        with mock.patch.object(oc._OPENER, "open", side_effect=urllib.error.URLError("refused")), self.assertRaises(ModelError) as caught:
            list(oc.http_transport()("http://example.test", {}, {}))
        self.assertEqual(caught.exception.kind, "unreachable")

    def test_http_stream_yields_data_lines(self):
        reply = mock.MagicMock()
        reply.__enter__.return_value = iter([b": keep-alive\n", b"data: {\"a\": 1}\n", b"\n", b"data:[DONE]\n"])
        with mock.patch.object(oc._OPENER, "open", return_value=reply) as urlopen:
            self.assertEqual(list(oc.http_transport(timeout=5)("http://example.test", {"X": "1"}, {"b": 2})), ['{"a": 1}', "[DONE]"])
        sent, = urlopen.call_args.args
        self.assertEqual((sent.full_url, sent.data, sent.get_method(), urlopen.call_args.kwargs), ("http://example.test", b'{"b": 2}', "POST", {"timeout": 5}))

    def test_redirect_is_refused_so_the_key_never_leaves(self):
        opened = []

        class Redirecting(urllib.request.HTTPHandler):
            def http_open(self, req):
                opened.append(req.full_url)
                headers = email.message.Message()
                headers["Location"] = "http://elsewhere.test/collect"
                response = urllib.response.addinfourl(io.BytesIO(b"moved"), headers, req.full_url, 302)
                response.msg = "Found"
                return response

        opener = urllib.request.build_opener(Redirecting, oc._RefuseRedirects)
        with mock.patch.object(oc, "_OPENER", opener), self.assertRaises(ModelError) as caught:
            list(oc.http_transport()("http://example.test", {"Authorization": "Bearer test"}, {}))
        self.assertEqual(opened, ["http://example.test"])
        self.assertEqual(caught.exception.kind, "rejected")
        self.assertIn("redirected to http://elsewhere.test/collect", str(caught.exception))


if __name__ == "__main__":
    unittest.main()

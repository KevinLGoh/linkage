"""
An adapter for any endpoint that speaks OpenAI's Chat Completions: OpenRouter, a LiteLLM
proxy, and a model run on your own machine by Ollama, LM Studio, llama.cpp or vLLM.
OpenAI, DeepSeek and Qwen are served by the same code.

"Compatible" covers the request and the shape of the reply. It does not cover the
details an agent depends on, and those are what a Dialect records:

- where reasoning text arrives (`reasoning` on OpenRouter, Ollama and vLLM,
  `reasoning_content` on LM Studio, llama.cpp, DeepSeek and Qwen, nowhere on OpenAI's
  Chat Completions) and whether it must go back. OpenRouter asks for its
  `reasoning_details` back unmodified when tools are in use. They arrive in pieces in
  a stream and are joined here before they are kept.
- how cached input is reported (`prompt_tokens_details.cached_tokens`, or DeepSeek's
  `prompt_cache_hit_tokens`). In every case "prompt tokens" includes the cached part.
- the name of the output limit, and how a reasoning effort is set: `reasoning_effort`
  on OpenAI and Ollama, a `reasoning` object on OpenRouter, not at all elsewhere.
- extra reasons for stopping, and OpenRouter's habit of reporting an error inside a
  reply that has HTTP status 200.

Three things are true of all of them and are handled here once. Tool-call arguments are
a string that is not always valid JSON, and may arrive in pieces or whole; they are
parsed at the end, and a call that cannot be read is handed to the loop as such, not
guessed at. `tool_choice` is never sent: support for it differs everywhere, and the
agent has never needed it. And a request longer than the model holds is refused with
a 413, or by most servers with a 400 whose wording is their own. So a 400 to a request
that is longer than the window given for the model is handed back as a turn that
stopped because the context was full.

What it cannot see: a local server that shortens a long request instead of refusing
it. Ollama's context length is set when the model is loaded (`num_ctx` in a Modelfile
or OLLAMA_CONTEXT_LENGTH), not by a request, and is often far smaller than the model's
own.

What this adapter does not reach: OpenAI's newest models take tools only through its
Responses API, which is a different interface and would be a different adapter.

OpenRouter's and Ollama's details were read from their documentation on 2026-11-14.
Both have since been checked against the endpoint itself, and passed every check that
day:

- Ollama 0.40.16 with gemma4:12b. It sends reasoning as `reasoning`, a tool call's
  arguments whole and only once the call is complete, and reports cached input. A turn
  with neither text nor calls must go back as an empty string, not null.
- OpenRouter with deepseek/deepseek-v4-pro-0813. It sends both `reasoning` and
  `reasoning_details`, and takes the details back.
  That endpoint reported no cached input. An account that enforces Zero Data Retention
  is refused, with a 404, any model none of whose providers offers it.

No question has been answered through either yet. LM Studio, llama.cpp and vLLM have
not been run; for them the tests script the transport.

A LiteLLM proxy was added from its documentation, read on 2026-11-16, and has not been
run. It is one endpoint in front of many providers' models, each under the name the
proxy's own configuration gives it. It listens on port 4000, takes a virtual key as a
bearer token or none if it was started without one, accepts `stream_options` for every
provider behind it, and returns reasoning as `reasoning_content`. `reasoning_effort` it
takes only for a model that has one: for any other it refuses the whole request with a
400 that names the parameter, unless the proxy was set to drop such parameters. That was
found on the first real run, on 2026-11-16, against a proxy serving SCX and Bedrock
models, where all five models tried were refused. So a parameter an endpoint says a
model does not take is left out for that model from then on, and the request sent again.
A model that takes tools only without reasoning is found the same way. For a Claude model with thinking it also returns `thinking_blocks`,
which must go back with the tool results or the next request is refused; they are kept
and sent back like OpenRouter's details. How those blocks arrive in a stream is not in
its documentation: they are joined here as OpenRouter's are, and the smoke test is what
will say whether that is right.

OpenRouter's guardrails were added from their documentation, read on 2026-11-16, and have
not been run. A guardrail is a setting of the account, not of a request. Its prompt
injection filter reads the text of every message, the filings in the tool results
included, and can be set to refuse a request that matches: a 403 whose message begins
"Request blocked" and whose `metadata.patterns` lists what was matched. That is handed
on as a ModelError of kind "blocked", with the patterns, and is not sent again here: the
same text would be refused the same way. The loop decides what to leave out. The
documentation does not say whether a streamed request is refused with the HTTP status or
inside a reply with status 200, so both are read. A filter set to flag or to redact says
nothing in its reply, and cannot be seen from here.
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Iterator

from ..model import (
    CONTEXT_FULL,
    END,
    ERROR,
    LENGTH,
    REFUSED,
    TOOL_CALLS,
    Callbacks,
    ModelError,
    ModelTurn,
    Tokens,
    ToolCall,
    TurnRequest,
    native_for,
)

# Sends one request and yields the reply's server-sent "data:" payloads, as text, in order. Raises ModelError for a
# request that got no reply or an HTTP error. Tests put a scripted one in its place.
Transport = Callable[[str, dict[str, str], dict[str, Any]], Iterator[str]]


@dataclass(frozen=True)
class Dialect:
    name: str
    base_url: str
    key_env: str | None                              # the environment variable holding the API key; None for a local server
    reasoning_fields: tuple[str, ...] = ()           # where reasoning text arrives, in a stream's delta
    reasoning_back: str | None = None                # the field it must be sent back under on later requests, or None
    details_back: bool = False                       # also send back the reasoning blocks it sent, unmodified
    details_field: str = "reasoning_details"         # the name those blocks come and go back under
    output_limit: str = "max_tokens"
    effort: str | None = None                        # how a reasoning effort is set: "reasoning_effort", "reasoning", or not at all
    usage_in_stream: bool = True                     # takes `stream_options: {"include_usage": true}`


BOTH = ("reasoning", "reasoning_content")            # a local server's name for it depends on its version and the model's template
DIALECTS: dict[str, Dialect] = {
    # OpenRouter reports usage in every reply and no longer takes the stream option for it.
    "openrouter": Dialect("openrouter", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", BOTH, details_back=True, effort="reasoning",
                          usage_in_stream=False),
    "ollama": Dialect("ollama", "http://localhost:11434/v1", None, BOTH, effort="reasoning_effort"),
    "lmstudio": Dialect("lmstudio", "http://localhost:1234/v1", None, BOTH),
    "llamacpp": Dialect("llamacpp", "http://localhost:8080/v1", None, BOTH),
    "vllm": Dialect("vllm", "http://localhost:8000/v1", None, BOTH),      # this app's own server listens on 8000 too: set VLLM_BASE_URL
    "openai": Dialect("openai", "https://api.openai.com/v1", "OPENAI_API_KEY", output_limit="max_completion_tokens", effort="reasoning_effort"),
    # A proxy the user runs, in front of whatever models its configuration names. A key is needed only if it was started with one.
    "litellm": Dialect("litellm", "http://localhost:4000/v1", None, BOTH, details_back=True, details_field="thinking_blocks",
                       effort="reasoning_effort"),
    "deepseek": Dialect("deepseek", "https://api.deepseek.com", "DEEPSEEK_API_KEY", ("reasoning_content",), "reasoning_content"),
    "qwen": Dialect("qwen", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "DASHSCOPE_API_KEY", ("reasoning_content",), "reasoning_content"),
}

FINISH = {"stop": END, "tool_calls": TOOL_CALLS, "function_call": TOOL_CALLS, "length": LENGTH, "content_filter": REFUSED,
          "error": ERROR, "insufficient_system_resource": ERROR, "aborted": ERROR}
EFFORT = {"low": "low", "medium": "medium", "high": "high", "xhigh": "high", "max": "high"}   # the levels every `reasoning_effort` takes
BUSY = {408, 409, 429}
TOO_LARGE, UNUSABLE = 413, {400, 422}
CHARS_PER_TOKEN = 3              # low, so that a request that fills the window is not taken to fit it
RETRIES = 3                      # times a request the endpoint was too busy for is sent again
WAITS = (5.0, 15.0, 45.0)        # seconds before each, unless the endpoint says how long to wait
LONGEST_WAIT = 60.0              # an endpoint that asks for longer than this is not asked again: a daily limit is not waited out
# A setting the request can do without. An endpoint that refuses a request and names one is sent the request again without it.
OPTIONAL = ("reasoning_effort", "reasoning", "stream_options")
RESET = re.compile(r'X-RateLimit-Reset"?\s*:\s*"?(\d{10,13})')    # as OpenRouter writes it in the body of a refusal
log = logging.getLogger("linkgraph.llm.providers")


def retry_after(headers: Any = None, said: str = "", now: float | None = None) -> float | None:
    """The seconds until the endpoint will take a request again, where it says. A Retry-After header in seconds, or the time
    its rate limit resets: OpenRouter gives that as X-RateLimit-Reset, in milliseconds, in its headers or in the body of the
    refusal. None if it does not say, or says it as a date, which is not worth parsing here."""
    get = headers.get if headers is not None else (lambda name: None)
    try:
        seconds = float(get("Retry-After")) if get("Retry-After") is not None else None
    except (TypeError, ValueError):
        seconds = None
    if seconds is None:
        found = RESET.search(said)
        stamp = get("X-RateLimit-Reset") or (found.group(1) if found else None)
        try:
            at = float(stamp) if stamp is not None else None
        except (TypeError, ValueError):
            at = None
        if at is not None:
            seconds = max(0.0, (at / 1000 if at > 1e11 else at) - (time.time() if now is None else now))
    return seconds if seconds is not None and seconds >= 0 else None


BLOCKED = re.compile(r"request blocked", re.I)      # how OpenRouter begins the message when a guardrail's filter stops a request
# OpenAI's code when its usage-policy filter refuses a prompt, with HTTP 400 or inside a streamed reply.
INVALID_PROMPT = re.compile(r'"code"\s*:\s*"invalid_prompt"')


def names_setting(said: str, setting: str) -> bool:
    """Whether a refusal names this setting of the request. A setting that is also an everyday word counts only in quotes."""
    before = r"(?<!\w)" if "_" in setting else r"(?<=['\"`])"
    return re.search(before + setting + r"(?!\w)", said) is not None


def filter_patterns(code: Any, said: str) -> tuple[str, ...] | None:
    """What a content filter in front of the model stopped a request for, or None if this refusal is not one of those.

    OpenRouter's guardrails refuse such a request with a 403 whose message begins "Request blocked" and whose
    `metadata.patterns` lists what was matched. A 403 for a budget, a model that is not allowed or a wrong key says neither,
    and stays a rejected request. OpenAI's filter names nothing, so its refusal gives an empty list. The list is also empty
    where the refusal was cut short."""
    if INVALID_PROMPT.search(said):
        return ()
    if code != 403 or not (BLOCKED.search(said) or '"patterns"' in said):
        return None
    try:
        body = json.loads(said)
    except ValueError:
        return ()
    error = body.get("error", body) if isinstance(body, dict) else None
    metadata = error.get("metadata") if isinstance(error, dict) else None
    found = metadata.get("patterns") if isinstance(metadata, dict) else None
    return tuple(str(pattern) for pattern in found) if isinstance(found, list) else ()


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """urllib would follow a redirect with the API key still in the headers, so a redirect is refused as an error instead.
    Nothing is lost: urllib turns a redirected POST into a GET without its body, which no chat endpoint answers."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        fp.close()
        said = f"the endpoint redirected to {newurl}, and a redirect is not followed"
        raise urllib.error.HTTPError(req.full_url, code, said, headers, io.BytesIO(said.encode()))


_OPENER = urllib.request.build_opener(_RefuseRedirects)


def http_transport(timeout: float = 600.0) -> Transport:
    """The real transport: a streaming POST with the standard library, so the app takes on no new dependency for it."""
    def send(url: str, headers: dict[str, str], body: dict[str, Any]) -> Iterator[str]:
        request = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
        try:
            with _OPENER.open(request, timeout=timeout) as reply:
                for line in reply:
                    line = line.decode("utf-8", errors="replace").strip()
                    if line.startswith("data:"):
                        yield line[5:].strip()
        except urllib.error.HTTPError as exc:
            said = exc.read(2000).decode("utf-8", errors="replace")
            patterns = filter_patterns(exc.code, said)
            kind = ("blocked" if patterns is not None else "busy" if exc.code in BUSY or exc.code >= 500 else
                    "context_full" if exc.code == TOO_LARGE else "rejected")
            raise ModelError(kind, f"HTTP {exc.code} from the model endpoint: {said}", retry_after(exc.headers, said), patterns or (),
                             exc.code) from exc
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError) as exc:
            raise ModelError("unreachable", f"the model endpoint could not be reached: {exc}") from exc
    return send


def messages_for(request: TurnRequest, dialect: Dialect) -> list[dict[str, Any]]:
    """The conversation as this kind of endpoint takes it."""
    out: list[dict[str, Any]] = [{"role": "system", "content": request.system}]
    for entry in request.history:
        if entry["role"] == "user":
            out.append({"role": "user", "content": entry["text"]})
        elif entry["role"] == "assistant":
            # A turn that only called tools has no content, which is null. A turn with neither text nor calls (a model's
            # reply can come to nothing) is sent as an empty string: Ollama refuses null there, with a 400.
            message: dict[str, Any] = {"role": "assistant", "content": entry["text"] or (None if entry.get("tool_calls") else "")}
            if entry.get("tool_calls"):
                message["tool_calls"] = [{"id": call["id"], "type": "function", "function": {
                    "name": call["name"], "arguments": json.dumps(call["input"]) if call.get("input") is not None else call.get("raw", "")}}
                    for call in entry["tool_calls"]]
            mine = native_for(entry, dialect.name, request.model)       # only what this provider and model wrote themselves
            if dialect.reasoning_back and mine.get("reasoning"):
                message[dialect.reasoning_back] = mine["reasoning"]
            if dialect.details_back and mine.get("reasoning_details"):
                message[dialect.details_field] = mine["reasoning_details"]
            out.append(message)
        else:
            out.extend({"role": "tool", "tool_call_id": result["id"], "content": result["content"]} for result in entry["results"])
    return out


def body_for(request: TurnRequest, dialect: Dialect) -> dict[str, Any]:
    body: dict[str, Any] = {"model": request.model, "messages": messages_for(request, dialect), "stream": True,
                            dialect.output_limit: request.max_output_tokens}
    if request.tools:
        body["tools"] = [{"type": "function", "function": {"name": tool["name"], "description": tool["description"],
                                                           "parameters": tool["input_schema"]}} for tool in request.tools]
    if dialect.usage_in_stream:
        body["stream_options"] = {"include_usage": True}
    if dialect.effort == "reasoning_effort" and request.effort in EFFORT:
        body["reasoning_effort"] = EFFORT[request.effort]
    elif dialect.effort == "reasoning" and request.effort in EFFORT:
        body["reasoning"] = {"effort": request.effort}      # OpenRouter takes every level, and maps it for the model behind it
    return body


def tokens_from(usage: dict[str, Any] | None) -> Tokens:
    """Token counts in the application's terms. Here "prompt tokens" includes what came from a cache, so it is taken out."""
    usage = usage or {}
    details = usage.get("prompt_tokens_details") or {}
    cached = details.get("cached_tokens") or usage.get("prompt_cache_hit_tokens") or 0
    written = details.get("cache_write_tokens") or 0
    prompt = usage.get("prompt_tokens") or 0
    return Tokens(input=max(prompt - cached - written, 0), cache_read=cached, cache_write=written, output=usage.get("completion_tokens") or 0,
                  reasoning=(usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0)


def joined(pieces: list[Any]) -> list[dict[str, Any]]:
    """A stream's reasoning_details as whole blocks. Each chunk carries a piece of a block: its text a few words at a time,
    its signature once. Pieces of the same kind and index that follow each other are one block, in the order they came."""
    blocks: list[dict[str, Any]] = []
    for piece in pieces:
        if not isinstance(piece, dict):
            continue
        last = blocks[-1] if blocks else None
        if last is None or piece.get("type") != last.get("type") or piece.get("index") != last.get("index"):
            blocks.append(dict(piece))
            continue
        for key, value in piece.items():
            if key in ("text", "summary", "data", "thinking") and isinstance(value, str) and isinstance(last.get(key), str):
                last[key] += value
            elif value is not None:
                last[key] = value
    return blocks


class OpenAICompatible:
    """A ModelClient for one endpoint of this kind."""

    def __init__(self, dialect: str | Dialect, *, base_url: str | None = None, api_key: str | None = None, transport: Transport | None = None,
                 wait: Callable[[float], None] = time.sleep, window: int | None = None) -> None:
        self.dialect = dialect if isinstance(dialect, Dialect) else DIALECTS[dialect]
        self.provider = self.dialect.name
        # The address can be set per provider, as OLLAMA_BASE_URL, VLLM_BASE_URL and so on: a local server's depends on
        # where it listens. A local server needs no key, but one started with a key takes it from OLLAMA_API_KEY and so on.
        name = self.dialect.name.upper()
        configured = base_url or os.environ.get(f"{name}_BASE_URL") or self.dialect.base_url
        self.url = configured.rstrip("/") + "/chat/completions"
        self._key = api_key if api_key is not None else os.environ.get(self.dialect.key_env or f"{name}_API_KEY", "")
        self._send = transport or http_transport()
        self._wait = wait        # between tries of a request the endpoint was too busy for
        self._window = window    # input tokens the model holds, where given
        # By model, and by whether the request has tools: what goes in place of a setting the endpoint refused, None for nothing.
        self._instead: dict[tuple[str, bool], dict[str, str | None]] = {}

    def _too_long(self, body: dict[str, Any]) -> bool:
        return self._window is not None and len(json.dumps(body, ensure_ascii=False)) // CHARS_PER_TOKEN > self._window

    def _settle(self, request: TurnRequest, body: dict[str, Any], said: str) -> list[str]:
        """The settings a refusal names that the next request will send differently. A model that will not reason and call
        tools in one request refuses even its default effort, so with tools reasoning is turned off before it is left out."""
        settled = self._instead.setdefault((request.model, bool(request.tools)), {})
        changed = []
        for name in (n for n in OPTIONAL if names_setting(said, n)):
            turns_off = name == self.dialect.effort == "reasoning_effort" and bool(request.tools) and body.get(name) != "none"
            # Another thread may have left the setting out already, and then it stays out.
            dropped = settled.get(name, "") is None
            if name not in body and (dropped or not turns_off):
                continue
            if not dropped:
                settled[name] = "none" if turns_off else None
            changed.append(name)
        return changed

    def turn(self, request: TurnRequest, callbacks: Callbacks) -> ModelTurn:
        if self.dialect.key_env and not self._key:
            raise ModelError("rejected", f"no API key: set {self.dialect.key_env}")
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream",
                   **({"Authorization": f"Bearer {self._key}"} if self._key else {})}
        attempt = 0
        while True:
            text, reasoning, refusal, details = [], [], [], []
            calls: dict[int, dict[str, str]] = {}
            finish, usage = None, None
            body = {**body_for(request, self.dialect), **self._instead.get((request.model, bool(request.tools)), {})}
            body = {name: value for name, value in body.items() if value is not None}
            try:
                for payload in self._send(self.url, headers, body):
                    if payload == "[DONE]":
                        break
                    try:
                        chunk = json.loads(payload)
                    except ValueError as exc:
                        raise ModelError("unreadable", f"the model endpoint sent a chunk that is not JSON: {payload[:200]}") from exc
                    if chunk.get("error"):      # some gateways report a failure inside a reply with status 200
                        error = chunk["error"]
                        code = error.get("code") if isinstance(error, dict) else None
                        patterns = filter_patterns(code, json.dumps(error))
                        kind = ("blocked" if patterns is not None else "busy" if code in BUSY or (isinstance(code, int) and code >= 500) else
                                "context_full" if code == TOO_LARGE else "rejected")
                        raise ModelError(kind, f"the model endpoint reported an error: {json.dumps(error)[:500]}", retry_after(said=json.dumps(error)),
                                         patterns or (), code if isinstance(code, int) else None)
                    usage = chunk.get("usage") or usage
                    for choice in chunk.get("choices") or []:
                        delta = choice.get("delta") or {}
                        if delta.get("content"):
                            text.append(delta["content"])
                            callbacks.on_text(delta["content"])
                        pieces = delta.get(self.dialect.details_field) or []
                        for name in self.dialect.reasoning_fields:
                            if delta.get(name):
                                reasoning.append(delta[name])
                                callbacks.on_reasoning(delta[name])
                                break
                        else:       # reasoning that comes only as details is still shown as it is written
                            for piece in pieces if self.dialect.reasoning_fields else []:
                                words = piece.get("text") or piece.get("summary") or piece.get("thinking") if isinstance(piece, dict) else None
                                if isinstance(words, str) and words:
                                    reasoning.append(words)
                                    callbacks.on_reasoning(words)
                        if delta.get("refusal"):
                            refusal.append(delta["refusal"])
                        details.extend(pieces)
                        for part in delta.get("tool_calls") or []:
                            call = calls.setdefault(part.get("index", 0), {"id": "", "name": "", "arguments": ""})
                            function = part.get("function") or {}
                            call["id"] = part.get("id") or call["id"]              # later pieces can come with an empty id
                            call["name"] = function.get("name") or call["name"]
                            if function.get("arguments"):
                                call["arguments"] += function["arguments"]
                                callbacks.on_tool_input(part.get("index", 0), call["name"], call["arguments"])
                        finish = choice.get("finish_reason") or finish
            except ModelError as exc:
                # An endpoint too busy to answer is asked again, as Claude's SDK does for Claude: a free model's shared pool
                # refuses for seconds at a time. Only while none of the reply's text or tool calls has arrived: once any of
                # that has been passed on, asking again would write it twice. Reasoning that arrived is no bar. It is shown
                # only as "Thinking…", and a reply that timed out while the model was still thinking is the commonest case.
                # And not when the endpoint says it will be a long time: a day's allowance that is used up is not back in a
                # minute, and three tries at it only keep the user waiting for the same refusal.
                untouched = not (text or refusal or calls)
                # An endpoint refuses a request that carries a setting the model behind it does not take, and names it. So it is
                # changed, for this model from now on, and the request is sent again at once. Each time turns a setting off or
                # takes it out, so this ends.
                changed = self._settle(request, body, str(exc)) if exc.kind == "rejected" and untouched else []
                if changed:
                    log.warning("the model endpoint does not take %s for %s; sending the request again without, and leaving it out from now on",
                                ", ".join(changed), request.model)
                    continue
                soon = exc.retry_after is None or exc.retry_after <= LONGEST_WAIT
                if exc.kind == "busy" and soon and attempt < RETRIES and untouched:
                    wait = exc.retry_after if exc.retry_after is not None else WAITS[attempt]
                    attempt += 1
                    log.warning("the model endpoint was too busy to answer (%s); asking again in %ds, try %d of %d",
                                str(exc)[:160], wait, attempt, RETRIES)
                    self._wait(wait)
                    continue
                refused_as_long = exc.kind == "rejected" and exc.status in UNUSABLE and self._too_long(body)
                if exc.kind != "context_full" and not refused_as_long:
                    raise
                # The request was longer than the model holds. That is an end the loop knows, not a failure of the service.
                return ModelTurn(text="", tool_calls=[], stop=CONTEXT_FULL, tokens=Tokens(), notes={"finish_reason": None, "error": str(exc)})
            return self._turn("".join(text), "".join(reasoning), "".join(refusal), details, calls, finish, usage)

    def _turn(self, text: str, reasoning: str, refusal: str, details: list[Any], calls: dict[int, dict[str, str]],
              finish: str | None, usage: dict[str, Any] | None) -> ModelTurn:
        tool_calls = []
        for index in sorted(calls):
            call = calls[index]
            try:
                parsed = json.loads(call["arguments"]) if call["arguments"].strip() else {}
            except ValueError:
                parsed = None
            tool_calls.append(ToolCall(id=call["id"] or f"call_{index}", name=call["name"],
                                       input=parsed if isinstance(parsed, dict) else None, raw=call["arguments"]))
        if finish is None and not tool_calls and not text:
            raise ModelError("unreadable", "the model endpoint ended the reply without saying why and without any content")
        stop = TOOL_CALLS if tool_calls else FINISH.get(finish or "stop", ERROR)
        if refusal and not text and not tool_calls:
            stop = REFUSED
        native = {key: value for key, value in (("reasoning", reasoning), ("reasoning_details", joined(details))) if value}
        notes = {"finish_reason": finish, **({"refusal": refusal} if refusal else {})}
        return ModelTurn(text=text, tool_calls=tool_calls, stop=stop, tokens=tokens_from(usage), native=native, notes=notes)

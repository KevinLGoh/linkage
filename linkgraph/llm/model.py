"""
The seam between the agent and a model provider.

The agent decides the route, the tools on offer, what a tool call may do and whether
an answer's citations hold. None of that depends on whose model writes the words. What
does depend on it is one exchange: send the instructions, the tools and the
conversation so far; get back text, tool calls, a reason for stopping and a token
count. This module names that exchange in the application's own terms, so a provider
is an adapter and the loop is written once.

Three things are the application's and are kept in its own shape:

- The conversation. Each entry is a user's text, an assistant's text with its tool
  calls, or the results of those calls. A provider's adapter turns it into that
  provider's messages on every request.
- What a provider needs back and no other can read: Claude's thinking blocks,
  OpenRouter's reasoning_details. It rides on the assistant entry it came with, marked
  with the provider and model, and is sent back only to them. Change the model between
  questions and it is left behind.
- Tokens, counted one way: input not served from a cache, input read from a cache,
  input written to one, and output. Providers disagree on whether "prompt tokens"
  includes the cached part; the adapter settles it.

What a provider does for itself, and another may not do at all (a task budget,
server-side clearing of old tool results, a fallback on refusal), is passed through in
`options` for the adapter that understands it and ignored by the rest.

A model is named by a spec. A Claude model is its id, as ever. Any other is
`provider:model`, split at the first colon because model names hold colons too:
`openrouter:qwen/qwen3-max`, `ollama:qwen3:32b`. Such a model needs no entry here. What
the application must know about it is how much it holds, and a model run on this
machine holds what its server was started with, which only whoever started it knows:
that is LINKGRAPH_LLM_CONTEXT_TOKENS. A model with a small window gets old tool results
cleared by the application (make_room), since no server does it for it.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

# Why a turn ended, in the application's words.
END, TOOL_CALLS, LENGTH, REFUSED, CONTEXT_FULL, PAUSED, ERROR = "end", "tool_calls", "length", "refused", "context_full", "paused", "error"
STOPS = (END, TOOL_CALLS, LENGTH, REFUSED, CONTEXT_FULL, PAUSED, ERROR)


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    input: dict[str, Any] | None    # None when the arguments were not a JSON object: the loop refuses the call and says why
    raw: str = ""                   # the arguments as the model wrote them, kept when they could not be read


@dataclass
class Tokens:
    input: int = 0          # read at full price: not served from a cache and not written to one
    cache_read: int = 0
    cache_write: int = 0
    output: int = 0         # includes any reasoning the provider bills as output
    reasoning: int = 0      # the part of `output` that was reasoning, where the provider says
    cost: float | None = None   # what the provider says it charged for the request, in US$, where it says (OpenRouter does)


@dataclass
class ModelTurn:
    text: str
    tool_calls: list[ToolCall]
    stop: str                                             # one of STOPS
    tokens: Tokens
    native: dict[str, Any] = field(default_factory=dict)  # what this provider needs back to carry on; opaque to the loop
    notes: dict[str, Any] = field(default_factory=dict)   # for logs and evaluations: the provider's own stop reason, a refusal's text


@dataclass
class TurnRequest:
    model: str
    system: str
    tools: list[dict[str, Any]]            # each {"name", "description", "input_schema"}: JSON Schema, as the agent already holds them
    history: list[dict[str, Any]]          # entries made by user(), assistant() and tool_results()
    max_output_tokens: int
    effort: str | None = None              # "low" to "max", for a provider with such a setting
    options: dict[str, Any] = field(default_factory=dict)


@dataclass
class Callbacks:
    """What the page is shown while a turn is written. An adapter that cannot stream a part simply never calls it."""
    on_text: Callable[[str], None] = lambda text: None
    on_reasoning: Callable[[str], None] = lambda text: None
    on_tool_input: Callable[[int, str, str], None] = lambda index, name, partial_json: None   # for the answer as it is drafted


class ModelError(Exception):
    """A model request that did not produce a turn. `kind` says whether asking again later can help."""

    def __init__(self, kind: str, message: str, retry_after: float | None = None, patterns: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        # "unreachable", "busy" (both worth trying again), "rejected" (the request or the account), "unreadable",
        # "context_full" (the request was longer than the model holds), "blocked" (a filter in front of the model stopped
        # the request for something in its text, before the model saw it)
        self.kind = kind
        self.retry_after = retry_after      # seconds the endpoint asked to be left alone for, where it said
        self.patterns = patterns            # what a filter said it stopped the request for, where it said


class ModelClient(Protocol):
    provider: str

    def turn(self, request: TurnRequest, callbacks: Callbacks) -> ModelTurn: ...


# ------------------------------------------------------------------ the conversation, in the application's shape


def user(text: str) -> dict[str, Any]:
    return {"role": "user", "text": text}


def assistant(turn: ModelTurn, provider: str, model: str) -> dict[str, Any]:
    """An assistant entry for the history: what it said, what it called, and what its provider needs back."""
    return {"role": "assistant", "text": turn.text,
            "tool_calls": [{"id": call.id, "name": call.name, "input": call.input, "raw": call.raw} for call in turn.tool_calls],
            "native": {"provider": provider, "model": model, "data": turn.native} if turn.native else None}


def tool_results(results: list[dict[str, Any]]) -> dict[str, Any]:
    """The results of one assistant entry's tool calls, each {"id", "name", "content", "is_error"}, in the order they were called."""
    return {"role": "tool", "results": results}


def native_for(entry: dict[str, Any], provider: str, model: str) -> dict[str, Any]:
    """What an assistant entry holds for this provider and model, or nothing if another wrote it."""
    native = entry.get("native") or {}
    return native.get("data") or {} if native.get("provider") == provider and native.get("model") == model else {}


# ------------------------------------------------------------------ what a model costs and holds


@dataclass(frozen=True)
class Profile:
    """What the application needs to know about one model. Prices are US$ per million tokens."""
    provider: str
    window: int                          # input tokens it can hold
    price_input: float
    price_cache_read: float
    price_cache_write: float
    price_output: float
    long_prompt_over: int | None = None  # a request with more input tokens than this is billed at the multipliers below
    long_input_x: float = 1.0
    long_output_x: float = 1.0
    verified: str = ""                   # how the figures are known: a measured run, or the page they were read from and when
    priced: bool = True                  # False: the prices are not known here, and a cost is known only if the provider reports it
    max_output: int | None = None        # output tokens it can write in one reply, where known
    # Whether the model has passed the depth evaluation and may be given analyses. Until it has, every question it is
    # asked is answered as a lookup. A model earns lookups first (U7 and the short questions) and analyses after.
    analyses: bool = False
    # Whether a request to it may ask Anthropic's server for its fallback model on a refusal. False for a Claude model
    # that has no fallback there: with the parameter, a declined request stays declined, so it would only say that
    # something is there which is not.
    refusal_fallback: bool = True


def cost_usd(profile: Profile, tokens: Tokens) -> float | None:
    """What one request cost: what the provider said it charged, or else the tokens at the profile's prices, or None when
    neither is known. A provider that bills long prompts at a higher rate does so for the whole request."""
    if tokens.cost is not None:
        return tokens.cost
    if not profile.priced:
        return None
    prompt = tokens.input + tokens.cache_read + tokens.cache_write
    long = profile.long_prompt_over is not None and prompt > profile.long_prompt_over
    scale_in, scale_out = (profile.long_input_x, profile.long_output_x) if long else (1.0, 1.0)
    return ((tokens.input * profile.price_input + tokens.cache_read * profile.price_cache_read
             + tokens.cache_write * profile.price_cache_write) * scale_in + tokens.output * profile.price_output * scale_out) / 1e6


def clear_at(profile: Profile, wanted: int) -> int:
    """The input tokens at which the application should start clearing old tool results for this model: what was asked
    for, but never past 60% of what the model holds, and never into a dearer price band if it has one."""
    limits = [wanted, int(profile.window * 0.6)] + ([profile.long_prompt_over] if profile.long_prompt_over else [])
    return min(limits)


READ = "read from the provider's pricing page on 2026-11-14, not yet checked against a bill"
PROFILES: dict[str, Profile] = {
    "claude-sonnet-5-5": Profile("anthropic", 1_000_000, 2.00, 0.10, 2.50, 10.00, verified="the prices every evaluation run here was costed at",
                                 analyses=True),
    "claude-opus-5-5": Profile("anthropic", 1_000_000, 4.00, 0.20, 5.00, 20.00, verified="the prices the judge is costed at", analyses=True),
    # Two rate cards, by the length of the prompt: these up to 100,000 tokens, and five times as much for a longer one.
    # Lookups, yes: on 2026-11-16 it answered the four short questions and U7's twelve with every citation verified, for
    # about a sixth of what claude-sonnet-5-5 cost. Analyses, no: the same day it was given the Intel liquidity question
    # three times (run_depth --analyses) and handled 4, 0 and 0 of 21 disclosures, where Sonnet handles 11 to 16. Two runs
    # used all 60 requests without submitting. Its tool results are cleared at 100,000 tokens to stay out of the dearer
    # band, so it wrote with most of what it had read gone (up to 292,000 tokens cleared), and giving it Sonnet's room
    # would cost five times the rate. So `analyses` stays unset.
    "claude-haiku-5-5": Profile("anthropic", 1_000_000, 0.10, 0.01, 0.125, 0.50, long_prompt_over=100_000, long_input_x=5.0, long_output_x=5.0,
                                verified="read from Anthropic's pricing page on 2026-11-15, not yet checked against a bill",
                                refusal_fallback=False),
    "gpt-5.6-sol": Profile("openai", 1_050_000, 4.00, 0.40, 5.00, 20.00, long_prompt_over=272_000, long_input_x=2.0, long_output_x=1.5, verified=READ),
}

# This table is the one place a model's prices, window and limits are written down. The rest of the application asks
# it, here and through the functions below, so a new model or a changed price is a change to this file alone.
DEFAULT_MODEL = "claude-sonnet-5-5"   # answers every question unless LINKGRAPH_LLM_MODEL names another
LOOKUP_MODEL = "claude-haiku-5-5"     # answers the questions routed as lookups unless LINKGRAPH_LLM_LOOKUP_MODEL says otherwise


def flat_rate(model: str) -> Profile | None:
    """The profile of a Claude model billed at one rate whatever the prompt's length, or None for any other model.

    For such a model a question's cost is its token totals at the profile's prices. Any other model is costed request
    by request (cost_usd): one with a dearer band for long prompts is charged by each request's own length, and another
    provider may report the charge itself."""
    profile = PROFILES.get(model)
    return profile if profile and profile.provider == "anthropic" and profile.priced and profile.long_prompt_over is None else None


def refusal_fallback(model: str) -> bool:
    """Whether a request to this Claude model may ask for the server's fallback on a refusal. True for a model with no
    profile here."""
    profile = PROFILES.get(model)
    return profile is None or profile.refusal_fallback


# ------------------------------------------------------------------ a model named by a spec

# Servers run on this machine, or one the user runs: no key and no charge per token. And the hosted ones the adapter serves.
LOCAL = ("ollama", "lmstudio", "llamacpp", "vllm")
HOSTED = ("openrouter", "openai", "deepseek", "qwen", "litellm")     # a LiteLLM proxy is the user's, but the models behind it are not
CONTEXT_ENV = "LINKGRAPH_LLM_CONTEXT_TOKENS"
# The most output tokens the model writes in one reply, for a model with no profile here whose limit is under the 32,000
# asked for otherwise. A host can serve a model with a smaller limit than the model's own: SCX serves Gemma 4 31B with 8,000.
OUTPUT_ENV = "LINKGRAPH_LLM_OUTPUT_TOKENS"
# The agent's instructions and tools are about 10,000 tokens, one read of a filing is up to 10,000, and the answer needs
# room to be written. Below this a model cannot hold a question's work, and what it wrote would be from a fraction of it.
MIN_WINDOW = 64_000
UNSTATED_HOSTED_WINDOW = 128_000     # for a hosted model whose window nobody gave: cautious, since most hold more
UNPROFILED_OUTPUT = 32_000           # the most output asked of a model whose own limit is not known
MIN_OUTPUT = 4_000                   # less than this cannot hold a short answer, its citations and the thinking before them


class ModelConfigError(ValueError):
    """The model as configured cannot be used. The message says what to set, for whoever starts the server or an evaluation."""


def resolve(spec: str, context: int | None = None) -> tuple[str, str, Profile | None]:
    """The provider, the model's id as that provider knows it, and its profile. `context` is the input tokens the model
    holds, for a model with no profile here; left out, it is read from LINKGRAPH_LLM_CONTEXT_TOKENS."""
    if spec in PROFILES:
        return PROFILES[spec].provider, spec, PROFILES[spec]
    provider, _, name = spec.partition(":")
    if not name or provider not in LOCAL + HOSTED:
        return "anthropic", spec, None
    stated = context or int(os.environ.get(CONTEXT_ENV) or 0)
    writes = int(os.environ.get(OUTPUT_ENV) or 0) or None
    if writes is not None and writes < MIN_OUTPUT:
        raise ModelConfigError(f"{spec}: {OUTPUT_ENV}={writes:,} is too little for an answer with its citations. Give at least {MIN_OUTPUT:,}, "
                               "or leave it out if the model's limit is 32,000 or more.")
    if provider in LOCAL:
        if not stated:
            raise ModelConfigError(
                f"{spec}: set {CONTEXT_ENV} to the context length your server loads this model with. It is the server's setting, "
                "not the model's maximum, and a server may shorten a longer request without saying so.")
        profile = Profile(provider, stated, 0.0, 0.0, 0.0, 0.0, verified="runs on your own server: no charge per token", max_output=writes)
    else:
        profile = Profile(provider, stated or UNSTATED_HOSTED_WINDOW, 0.0, 0.0, 0.0, 0.0, priced=False, max_output=writes,
                          verified=f"window from {CONTEXT_ENV}" if stated else "window assumed; no prices known here")
    if profile.window < MIN_WINDOW:
        raise ModelConfigError(
            f"{spec}: a context of {profile.window:,} tokens is too small for this agent, which needs at least {MIN_WINDOW:,}. "
            "Its instructions and tools take about 10,000 and one read of a filing up to 10,000.")
    return provider, name, profile


def output_limit(profile: Profile, wanted: int) -> int:
    """The output tokens to ask for: what was wanted, but within the model's own limit and a quarter of what it holds."""
    return min(wanted, profile.max_output or UNPROFILED_OUTPUT, profile.window // 4)


def file_name(spec: str) -> str:
    """A model's spec as part of a file name: `openrouter:qwen/qwen3-max` holds a colon and a slash."""
    return re.sub(r"[^A-Za-z0-9._-]+", "-", spec).strip("-")


# ------------------------------------------------------------------ making room in a small window

CLEARED = "[This tool result was cleared to make room. Call the tool again if you need it.]"
KEEP_RESULTS = 6                     # the newest results are never cleared: as many as Claude's server keeps
CHARACTERS_PER_TOKEN = 3.5           # before an endpoint has reported a count to measure it by


def characters(system: str, tools: list[dict[str, Any]], history: list[dict[str, Any]]) -> int:
    """The size of a request in characters, by which its tokens are estimated before it is sent."""
    total = len(system) + len(json.dumps(tools))
    for entry in history:
        total += len(entry.get("text") or "")
        total += sum(len(call["name"]) + len(json.dumps(call["input"]) if call.get("input") is not None else call.get("raw", ""))
                     for call in entry.get("tool_calls") or [])
        total += sum(len(result["content"]) for result in entry.get("results") or [])
    return total


def make_room(history: list[dict[str, Any]], cleared: set[str], *, system: str, tools: list[dict[str, Any]], threshold: int,
              per_token: float = CHARACTERS_PER_TOKEN, exempt: frozenset[str] = frozenset()) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """The conversation with old tool results cleared, for a model no server does it for.

    Results whose ids are in `cleared` are replaced by a line saying so. If the request is still estimated to be over
    `threshold` input tokens, more are cleared, oldest first, and their ids added to `cleared`: enough to get under it
    with a margin, so that it does not happen again at the next request. Every clearing changes the start of the
    conversation, which a provider's cache, or a local server's, then has to read again. The newest results are kept, and
    so are those of the tools named in `exempt`. Returns the conversation to send and what was done: how many results
    are cleared in it, about how many tokens that saved, and the estimated size of what is sent.
    """
    names = {call["id"]: call["name"] for entry in history for call in entry.get("tool_calls") or []}
    results = [result for entry in history for result in entry.get("results") or []]
    keep = max(2, min(KEEP_RESULTS, threshold // 20_000))        # a small window cannot keep six reads of a filing
    size = lambda result: 0 if result["id"] in cleared else len(result["content"]) - len(CLEARED)   # noqa: E731
    total = characters(system, tools, history) - sum(len(result["content"]) - len(CLEARED) for result in results if result["id"] in cleared)
    over = total / per_token - threshold
    if over > 0:
        wanted = (over + min(30_000, threshold // 4)) * per_token
        for result in results[:-keep]:
            if wanted <= 0:
                break
            if size(result) > 0 and names.get(result["id"]) not in exempt:
                wanted, total = wanted - size(result), total - size(result)
                cleared.add(result["id"])
    saved = sum(len(result["content"]) - len(CLEARED) for result in results if result["id"] in cleared)
    sent = [entry if entry["role"] != "tool" else
            {**entry, "results": [{**result, "content": CLEARED} if result["id"] in cleared else result for result in entry["results"]]}
            for entry in history]
    return sent, {"cleared_tool_uses": sum(1 for result in results if result["id"] in cleared),
                  "cleared_input_tokens": int(saved / per_token), "characters": total, "input_tokens": int(total / per_token)}

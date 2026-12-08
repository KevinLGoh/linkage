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

A model is named by a spec: `provider:model`, split at the first colon because model
names hold colons too. A Claude model may also be named by its bare id, as before, so
`anthropic:claude-sonnet-5-5` and `claude-sonnet-5-5` are the same model. Others:
`openrouter:qwen/qwen3-max`, `ollama:qwen3:32b`. Such a model needs no entry here. What
the application must know about it is how much it holds, and a model run on this
machine holds what its server was started with, which only whoever started it knows:
that is LINKGRAPH_LLM_CONTEXT_TOKENS.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

# Why a turn ended, in the application's words.
END, TOOL_CALLS, LENGTH, REFUSED, CONTEXT_FULL, ERROR = "end", "tool_calls", "length", "refused", "context_full", "error"


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    input: dict[str, Any] | None    # None when the arguments were not a JSON object: the loop refuses the call and says why
    raw: str = ""                   # the arguments as the model wrote them, kept when they could not be read


@dataclass
class Tokens:
    input: int = 0          # not served from a cache and not written to one
    cache_read: int = 0
    cache_write: int = 0
    output: int = 0         # includes any reasoning the provider counts as output
    reasoning: int = 0      # the part of `output` that was reasoning, where the provider says


@dataclass
class ModelTurn:
    text: str
    tool_calls: list[ToolCall]
    stop: str                                             # one of the reasons above
    tokens: Tokens
    native: dict[str, Any] = field(default_factory=dict)  # what this provider needs back to carry on; opaque to the loop
    notes: dict[str, Any] = field(default_factory=dict)   # for logs and evaluations: the provider's own stop reason, a refusal's text


@dataclass
class TurnRequest:
    model: str
    system: str
    tools: list[dict[str, Any]]            # each {"name", "description", "input_schema"}: JSON Schema, as the agent already holds them
    # Entries made by user() and assistant(), and the results of an assistant entry's tool calls, in the order they were
    # called: {"role": "tool", "results": [{"id", "name", "content", "is_error"}, ...]}.
    history: list[dict[str, Any]]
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


def native_for(entry: dict[str, Any], provider: str, model: str) -> dict[str, Any]:
    """What an assistant entry holds for this provider and model, or nothing if another wrote it."""
    native = entry.get("native") or {}
    return native.get("data") or {} if native.get("provider") == provider and native.get("model") == model else {}


# ------------------------------------------------------------------ what a model holds


@dataclass(frozen=True)
class Profile:
    """What the application needs to know about one model."""
    provider: str
    window: int                          # input tokens it can hold
    max_output: int | None = None        # output tokens it can write in one reply, where known
    # Whether the model has passed the depth evaluation and may be given analyses. Until it has, every question it is
    # asked is answered as a lookup. A model earns lookups first (U7 and the short questions) and analyses after.
    analyses: bool = False
    # Whether a request to it may ask Anthropic's server for its fallback model on a refusal. False for a Claude model
    # that has no fallback there: with the parameter, a declined request stays declined, so it would only say that
    # something is there which is not.
    refusal_fallback: bool = True
    # Whether, on Chat Completions, a request with tools must turn reasoning off. gpt-6-luna takes function tools there only
    # with reasoning_effort "none", and refuses a request that leaves it to its default; its reasoning works with tools only
    # through the Responses API, which this application has no adapter for.
    tools_without_reasoning: bool = False


PROFILES: dict[str, Profile] = {
    "claude-sonnet-5-5": Profile("anthropic", 1_000_000, analyses=True),
    "claude-opus-5-5": Profile("anthropic", 1_000_000, analyses=True),
    # On a question needing 21 disclosures it handled 4 or fewer, where claude-sonnet-5-5 handles 11 to 16, so `analyses`
    # stays unset.
    "claude-haiku-5-5": Profile("anthropic", 1_000_000, refusal_fallback=False),
    "gpt-5.6-sol": Profile("openai", 1_050_000),
    "gpt-6-luna": Profile("openai", 1_050_000, max_output=128_000, tools_without_reasoning=True),
}

# This table is the one place a model's window and limits are written down. The rest of the application asks
# it, here and through the functions below, so a new model is a change to this file alone.


def refusal_fallback(model: str) -> bool:
    """Whether a request to this Claude model may ask for the server's fallback on a refusal. True for a model with no
    profile here."""
    profile = PROFILES.get(model)
    return profile is None or profile.refusal_fallback


# ------------------------------------------------------------------ a model named by a spec

# Servers run on this machine, or one the user runs: no key. And the hosted ones the adapter serves.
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
    """The model as configured cannot be used. The message says what to set, for whoever configures the model."""


def resolve(spec: str, context: int | None = None) -> tuple[str, str, Profile | None]:
    """The provider, the model's id as that provider knows it, and its profile. `context` is the input tokens the model
    holds, for a model with no profile here; left out, it is read from LINKGRAPH_LLM_CONTEXT_TOKENS."""
    provider, _, name = spec.partition(":")
    if provider == "anthropic" and name:
        return "anthropic", name, PROFILES.get(name)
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
        profile = Profile(provider, stated, max_output=writes)
    else:
        profile = Profile(provider, stated or UNSTATED_HOSTED_WINDOW, max_output=writes)
    if profile.window < MIN_WINDOW:
        raise ModelConfigError(
            f"{spec}: a context of {profile.window:,} tokens is too small for this agent, which needs at least {MIN_WINDOW:,}. "
            "Its instructions and tools take about 10,000 and one read of a filing up to 10,000.")
    return provider, name, profile


def output_limit(profile: Profile, wanted: int) -> int:
    """The output tokens to ask for: what was wanted, but within the model's own limit and a quarter of what it holds."""
    return min(wanted, profile.max_output or UNPROFILED_OUTPUT, profile.window // 4)

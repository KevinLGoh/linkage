"""Fixed-prompt judgements, cached by digest: the one way the pipeline asks a model a closed question instead of keeping a
list by hand.

A question is a system prompt and a tool whose input is the answer. Its version is a digest of both (`prompt_version`),
so editing either can never reuse an answer to the old wording. Each answer is cached under the digest of that version,
the model and the input, and only once it parses, so a failed reply is asked again on the next run. Spending stops
before a request that could pass the budget, at the prices the caller gives, as `extract/verify.py` does.

Labelling has stopped, so no judgement made here can be scored: an answer is only ever compared with what it replaces.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .model import END, TOOL_CALLS, Callbacks, ModelClient, Profile, Tokens, TurnRequest, cost_usd, user

CHARS_PER_TOKEN = 4
MAX_OUTPUT = 1200


def prompt_version(family: str, system: str, tool: dict[str, Any]) -> str:
    """`family` and 12 hex digits of the SHA-256 over the prompt and the tool, which change together with either."""
    digest = hashlib.sha256((system + "\0" + json.dumps(tool, sort_keys=True)).encode("utf-8")).hexdigest()
    return f"{family}-{digest[:12]}"


@dataclass(frozen=True)
class Question:
    family: str
    system: str
    tool: dict[str, Any]

    @property
    def version(self) -> str:
        return prompt_version(self.family, self.system, self.tool)


@dataclass
class Asked:
    answers: dict[str, dict[str, Any] | None]   # by input; None where the model gave no usable answer or was not asked
    requests: int = 0
    spent_usd: float = 0.0
    unasked: int = 0                            # inputs left for lack of budget


def cache_key(question: Question, model: str, text: str) -> str:
    return hashlib.sha256(f"{question.version}\0{model}\0{text}".encode("utf-8")).hexdigest()


def cached(question: Question, model: str, text: str, cache: Path) -> dict[str, Any] | None:
    path = cache / f"{cache_key(question, model, text)}.json"
    return json.loads(path.read_text(encoding="utf-8"))["answer"] if path.exists() else None


def ask(question: Question, inputs: Iterable[str], client: ModelClient, model: str, price: Profile, budget: float,
        cache: Path) -> Asked:
    """One request per input not already answered in the cache.

    Raises:
        SystemExit: `price` has no prices, so the budget cannot be enforced.
    """
    if not price.priced:
        raise SystemExit(f"{model}: no prices known, so the budget cannot be enforced; pass prices for it")
    cache.mkdir(parents=True, exist_ok=True)
    fixed = (len(question.system) + len(json.dumps(question.tool))) // CHARS_PER_TOKEN
    result = Asked(answers={})
    for text in dict.fromkeys(inputs):
        found = cached(question, model, text, cache)
        if found is not None:
            result.answers[text] = found
            continue
        estimate = Tokens(input=fixed + len(text) // CHARS_PER_TOKEN, output=MAX_OUTPUT)
        if result.spent_usd + (cost_usd(price, estimate) or 0.0) > budget:
            result.answers[text] = None
            result.unasked += 1
            continue
        turn = client.turn(TurnRequest(model=model, system=question.system, tools=[question.tool], history=[user(text)],
                                       max_output_tokens=MAX_OUTPUT), Callbacks())
        result.requests += 1
        result.spent_usd += cost_usd(price, turn.tokens) or 0.0
        call = next((c for c in turn.tool_calls if c.name == question.tool["name"]), None)
        answer = call.input if call is not None and turn.stop in (END, TOOL_CALLS) else None
        result.answers[text] = answer
        if answer is not None:
            entry = {"version": question.version, "model": model, "input": text, "answer": answer, "tokens": vars(turn.tokens)}
            (cache / f"{cache_key(question, model, text)}.json").write_text(json.dumps(entry, indent=1) + "\n", encoding="utf-8")
    return result

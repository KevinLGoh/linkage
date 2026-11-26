"""
Lets the agent loop, which was written around Claude's message shapes, run on another provider's adapter unchanged.

The loop keeps its history as Claude-shaped messages (text, tool_use and tool_result
blocks) and reads a response as a list of blocks with a stop reason and a usage count.
Rewriting it to speak the provider-neutral shapes of model.py directly is the cleaner
end state, and a larger change. This is the smaller one: two conversions, so that the
path a Claude request takes is not touched at all.

- history_from turns the loop's messages into the application's conversation.
- response_from turns an adapter's ModelTurn back into the blocks the loop reads.

What a provider needs back (its reasoning) is carried in the history as one extra
block of type "provider_native", marked with the provider and model. Claude's own
thinking blocks are left out on the way to another provider, and this block is left
out on the way to Claude: each is meaningless to the other.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

from .. import model as m

NATIVE = "provider_native"
STOP_REASON = {m.END: "end_turn", m.TOOL_CALLS: "tool_use", m.LENGTH: "max_tokens", m.REFUSED: "refusal",
               m.CONTEXT_FULL: "model_context_window_exceeded", m.PAUSED: "pause_turn"}


class Block(SimpleNamespace):
    """A content block as the loop reads one, with the one method it uses to save a history."""

    def to_dict(self) -> dict[str, Any]:
        return dict(vars(self))


def _get(block: Any, name: str) -> Any:
    return block.get(name) if isinstance(block, dict) else getattr(block, name, None)


def history_from(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The loop's messages as the application's conversation: user text, assistant turns with their calls, and results."""
    history: list[dict[str, Any]] = []
    for message in messages:
        content = message["content"]
        if isinstance(content, str):
            history.append(m.user(content))
            continue
        if message["role"] == "assistant":
            text = "".join(_get(b, "text") or "" for b in content if _get(b, "type") == "text")
            calls = [{"id": _get(b, "id"), "name": _get(b, "name"),
                      "input": _get(b, "input") if isinstance(_get(b, "input"), dict) else None,
                      "raw": "" if isinstance(_get(b, "input"), dict) else str(_get(b, "input") or "")}
                     for b in content if _get(b, "type") == "tool_use"]
            native = next(({"provider": _get(b, "provider"), "model": _get(b, "model"), "data": _get(b, "data")}
                           for b in content if _get(b, "type") == NATIVE), None)
            history.append({"role": "assistant", "text": text, "tool_calls": calls, "native": native})
            continue
        results = [{"id": _get(b, "tool_use_id"), "name": "", "is_error": bool(_get(b, "is_error")),
                    "content": _get(b, "content") if isinstance(_get(b, "content"), str) else json.dumps(_get(b, "content"), default=str)}
                   for b in content if _get(b, "type") == "tool_result"]
        if results:
            history.append(m.tool_results(results))
        said = "".join(_get(b, "text") or "" for b in content if _get(b, "type") == "text")
        if said:
            history.append(m.user(said))
    return history


def response_from(turn: m.ModelTurn, provider: str, model: str) -> SimpleNamespace:
    """An adapter's turn as the response the loop reads: blocks, a stop reason in Claude's words, and a usage count."""
    content: list[Block] = []
    if turn.text:
        content.append(Block(type="text", text=turn.text))
    for call in turn.tool_calls:
        # Arguments that could not be read are passed on as the text they were, which the loop refuses as invalid JSON.
        content.append(Block(type="tool_use", id=call.id, name=call.name, input=call.input if call.input is not None else call.raw))
    if turn.native:
        content.append(Block(type=NATIVE, provider=provider, model=model, data=turn.native))
    usage = SimpleNamespace(input_tokens=turn.tokens.input, output_tokens=turn.tokens.output,
                            cache_read_input_tokens=turn.tokens.cache_read, cache_creation_input_tokens=turn.tokens.cache_write)
    return SimpleNamespace(content=content, stop_reason=STOP_REASON[turn.stop], usage=usage, context_management=None,
                           tokens=turn.tokens, notes=turn.notes)


def without_native(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The messages with every provider_native block taken out, for a conversation carried on with Claude."""
    return [message if isinstance(message["content"], str) else
            {**message, "content": [b for b in message["content"] if _get(b, "type") != NATIVE]} for message in messages]

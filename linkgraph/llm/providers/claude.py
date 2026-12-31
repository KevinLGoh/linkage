"""
An adapter for Claude models on Anthropic's Messages API, through the official `anthropic` SDK.

It is the adapter for `anthropic:claude-sonnet-5-5`, or the bare `claude-sonnet-5-5`, which `model.resolve` names
provider "anthropic". The SDK (linkgraph/requirements-anthropic.txt) is part of the default install,
but is imported only when this adapter is used.

What differs from the OpenAI-compatible adapter:

- Credentials come from the SDK's own chain: ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN or an `ant auth login` profile.
- The SDK retries a busy or failed request itself, so there is no retry loop here.
- An assistant turn goes back exactly as it came, thinking blocks and fallback blocks included, when the same model is
  asked again. Another model's turn is rebuilt from its text and tool calls.
- The Models API says how much a model writes and holds, and which models may answer for it. One that has such a
  fallback asks for it on a refusal, so a declined request is
  answered by another model in the same call. `notes["served_by"]` says when that happened, and a warning is logged,
  because the arms report results per model.
- Thinking is left at each model's default and `tool_choice` is never sent. Current Claude models refuse a forced tool.
  Thinking counts towards `max_tokens`, so THINKING_ROOM is added to the output the caller asked for. Only tokens
  written are billed, so the extra room costs nothing unless it is used.
"""

from __future__ import annotations

import logging
from typing import Any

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

PROVIDER = "anthropic"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_RETRIES = 3
THINKING_ROOM = 16_000
EFFORTS = ("low", "medium", "high", "xhigh", "max")
log = logging.getLogger("linkgraph.llm.providers")
STOPS = {"end_turn": END, "stop_sequence": END, "tool_use": TOOL_CALLS, "max_tokens": LENGTH, "refusal": REFUSED,
         "model_context_window_exceeded": CONTEXT_FULL}


def messages_for(request: TurnRequest) -> list[dict[str, Any]]:
    """The conversation as the Messages API takes it."""
    out: list[dict[str, Any]] = []
    for entry in request.history:
        if entry["role"] == "user":
            out.append({"role": "user", "content": entry["text"]})
        elif entry["role"] == "assistant":
            content = native_for(entry, PROVIDER, request.model).get("content") or rebuilt(entry)
            # A reply that came to nothing has no block the API accepts, and leaving it out loses nothing.
            if content:
                out.append({"role": "assistant", "content": content})
        else:
            out.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": result["id"], "content": result["content"], "is_error": bool(result.get("is_error"))}
                for result in entry["results"]]})
    return out


def rebuilt(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """Another model's turn as plain blocks: its thinking cannot be read here, so only its text and calls go."""
    blocks: list[dict[str, Any]] = [{"type": "text", "text": entry["text"]}] if entry.get("text") else []
    blocks += [{"type": "tool_use", "id": call["id"], "name": call["name"], "input": call.get("input") or {}}
               for call in entry.get("tool_calls") or []]
    return blocks


def params_for(request: TurnRequest, info: Any = None) -> dict[str, Any]:
    """`info` is what the Models API says of the model, or None when it could not say."""
    limit = request.max_output_tokens + THINKING_ROOM
    if info is not None and info.max_tokens:
        limit = min(limit, info.max_tokens)
    params: dict[str, Any] = {"model": request.model, "max_tokens": limit, "system": request.system,
                              "messages": messages_for(request), "cache_control": {"type": "ephemeral"}}
    if request.tools:
        params["tools"] = [{"name": tool["name"], "description": tool["description"], "input_schema": tool["input_schema"]}
                           for tool in request.tools]
    if request.effort in EFFORTS:
        params["output_config"] = {"effort": request.effort}
    if info is not None and info.allowed_fallback_models:
        params["betas"] = [FALLBACK_BETA]
        params["fallbacks"] = "default"
    return params


def tokens_from(usage: Any) -> Tokens:
    """The Messages API already counts uncached input apart from cache reads and writes."""
    return Tokens(input=usage.input_tokens or 0, cache_read=usage.cache_read_input_tokens or 0,
                  cache_write=usage.cache_creation_input_tokens or 0, output=usage.output_tokens or 0)


class Claude:
    """A ModelClient for Claude models. One instance is shared by the arms' worker threads, as the SDK's client allows.
    Pass `client` to use a configured `anthropic.Anthropic`, as the tests do."""

    provider = PROVIDER

    def __init__(self, client: Any = None) -> None:
        if client is None:
            try:
                import anthropic
            except ImportError as exc:
                raise SystemExit("Claude models need the anthropic package: "
                                 "python -m pip install -r linkgraph/requirements-anthropic.txt") from exc
            client = anthropic.Anthropic(max_retries=MAX_RETRIES)
        self._client = client
        self._infos: dict[str, Any] = {}     # by model: what the Models API says of it

    def _info(self, model: str) -> Any:
        import anthropic

        if model not in self._infos:
            try:
                self._infos[model] = self._client.beta.models.retrieve(model, betas=[FALLBACK_BETA])
            except anthropic.APIError as exc:
                log.warning("the Models API did not describe %s (%s), so its limits and fallback are not used", model, exc)
                # A failure that may pass is asked about again on the next request.
                if not isinstance(exc, anthropic.APIStatusError) or exc.status_code == 429 or exc.status_code >= 500:
                    return None
                self._infos[model] = None
        return self._infos[model]

    def _too_long(self, params: dict[str, Any]) -> bool:
        """Whether a request the API refused has more input than the model holds, by the API's own count."""
        import anthropic

        info = self._info(params["model"])
        if info is None or not info.max_input_tokens:
            return False
        try:
            counted = self._client.messages.count_tokens(
                **{name: params[name] for name in ("model", "system", "messages", "tools") if name in params})
        except anthropic.APIError:
            return False
        return counted.input_tokens > info.max_input_tokens

    def turn(self, request: TurnRequest, callbacks: Callbacks) -> ModelTurn:
        import anthropic

        params = params_for(request, self._info(request.model))
        try:
            message = self._stream(params, callbacks)
        except anthropic.APIConnectionError as exc:
            raise ModelError("unreachable", f"the Anthropic API could not be reached: {exc}") from exc
        except anthropic.APIStatusError as exc:
            said = str(exc)
            if exc.status_code == 413 or (exc.status_code == 400 and self._too_long(params)):
                return ModelTurn(text="", tool_calls=[], stop=CONTEXT_FULL, tokens=Tokens(), notes={"finish_reason": None, "error": said})
            kind = "busy" if exc.status_code in (408, 409, 429) or exc.status_code >= 500 else "rejected"
            raise ModelError(kind, f"HTTP {exc.status_code} from the Anthropic API: {said}", retry_after(exc.response)) from exc
        except anthropic.AnthropicError as exc:
            raise ModelError("rejected", f"the Anthropic client could not send the request: {exc}. "
                             "Run `ant auth login` or set ANTHROPIC_API_KEY") from exc
        return turn_from(message, request.model)

    def _stream(self, params: dict[str, Any], callbacks: Callbacks) -> Any:
        calls: dict[int, tuple[int, str]] = {}       # block index -> (call number, tool name)
        inputs: dict[int, str] = {}
        with self._client.beta.messages.stream(**params) as stream:
            for event in stream:
                if event.type == "content_block_start" and event.content_block.type == "tool_use":
                    calls[event.index] = (len(calls), event.content_block.name)
                elif event.type == "content_block_delta":
                    delta = event.delta
                    if delta.type == "text_delta":
                        callbacks.on_text(delta.text)
                    elif delta.type == "thinking_delta" and delta.thinking:
                        callbacks.on_reasoning(delta.thinking)
                    elif delta.type == "input_json_delta" and event.index in calls:
                        inputs[event.index] = inputs.get(event.index, "") + delta.partial_json
                        number, name = calls[event.index]
                        callbacks.on_tool_input(number, name, inputs[event.index])
            return stream.get_final_message()


def retry_after(response: Any) -> float | None:
    try:
        return float(response.headers.get("retry-after"))
    except (AttributeError, TypeError, ValueError):
        return None


def turn_from(message: Any, model: str) -> ModelTurn:
    text = "".join(block.text for block in message.content if block.type == "text")
    tool_calls = [ToolCall(id=block.id, name=block.name, input=block.input if isinstance(block.input, dict) else None,
                           raw=str(block.input)) for block in message.content if block.type == "tool_use"]
    reason = message.stop_reason
    # A tool call cut off at the output limit is only part of its input, so that turn ends as "length", not as calls.
    stop = STOPS.get(reason or "", ERROR)
    notes: dict[str, Any] = {"finish_reason": reason}
    if reason == "refusal" and message.stop_details is not None:
        notes["refusal"] = message.stop_details.explanation or message.stop_details.category or ""
    if message.model != model:
        notes["served_by"] = message.model
        log.warning("%s declined a request, and %s answered it in its place", model, message.model)
    native = {"content": [block.to_dict(mode="json") for block in message.content]} if message.content else {}
    return ModelTurn(text=text, tool_calls=tool_calls, stop=stop, tokens=tokens_from(message.usage), native=native, notes=notes)

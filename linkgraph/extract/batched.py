"""The prompt that reads several passages in one request, so the fixed instructions are sent once per batch."""

from __future__ import annotations

import json

from ..llm.judge import prompt_version
from . import llm_arm

BATCH_MAX_OUTPUT = 8000          # many models write at most this much in one reply
SYSTEM = llm_arm.SYSTEM.replace("You read one passage", "You read several numbered passages").replace(
    "Call record_relationships once.",
    "Give each relationship the number of the passage it comes from, and quote only that passage. Call record_relationships once, "
    "for all the passages together.")
TOOL = json.loads(json.dumps(llm_arm.TOOL))
_item = TOOL["input_schema"]["properties"]["relationships"]["items"]
_item["properties"]["passage"] = {"type": "integer"}
_item["required"] = ["passage", *_item["required"]]
# The prompt and the tool name the version, so an edit to either can never reuse answers given to the old wording.
PROMPT_VERSION = prompt_version("relations_batch", SYSTEM, TOOL)


def batch_text(batch: list[dict[str, str]]) -> str:
    return "\n\n".join(f"[{i}] {llm_arm.prompt_text(row)}" for i, row in enumerate(batch, 1))


def fixed_tokens() -> int:
    return llm_arm.estimate_tokens(SYSTEM) + llm_arm.estimate_tokens(json.dumps(TOOL))

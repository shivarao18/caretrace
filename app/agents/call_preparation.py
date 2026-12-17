"""Call-preparation agent. Writes the script from the review, then the task from the script."""

from __future__ import annotations

from app.agents.llm import FIXED_DECODING, FIXED_MODEL, LLMRequest
from app.agents.prompts import CALL_PREPARATION_PROMPT, prompt_hash

NAME = "call_preparation"


def request(manifest: dict, logical_id: str) -> LLMRequest:
    return LLMRequest(
        agent=NAME,
        logical_id=logical_id,
        model=FIXED_MODEL,
        prompt_template=CALL_PREPARATION_PROMPT,
        prompt_hash=prompt_hash(NAME),
        decoding=dict(FIXED_DECODING),
        manifest=manifest,
    )

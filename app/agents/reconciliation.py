"""Reconciliation agent. Reviews the intake artifact and preserves uncertainty."""

from __future__ import annotations

from app.agents.llm import FIXED_DECODING, FIXED_MODEL, LLMRequest
from app.agents.prompts import RECONCILIATION_PROMPT, prompt_hash

NAME = "reconciliation"


def request(manifest: dict, logical_id: str) -> LLMRequest:
    return LLMRequest(
        agent=NAME,
        logical_id=logical_id,
        model=FIXED_MODEL,
        prompt_template=RECONCILIATION_PROMPT,
        prompt_hash=prompt_hash(NAME),
        decoding=dict(FIXED_DECODING),
        manifest=manifest,
    )

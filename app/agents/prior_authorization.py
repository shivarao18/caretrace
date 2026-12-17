"""Prior-authorization agent. Sees the payer allowlist and nothing clinical."""

from __future__ import annotations

from app.agents.llm import FIXED_DECODING, FIXED_MODEL, LLMRequest
from app.agents.prompts import PRIOR_AUTHORIZATION_PROMPT, prompt_hash

NAME = "prior_authorization"


def request(manifest: dict, logical_id: str) -> LLMRequest:
    return LLMRequest(
        agent=NAME,
        logical_id=logical_id,
        model=FIXED_MODEL,
        prompt_template=PRIOR_AUTHORIZATION_PROMPT,
        prompt_hash=prompt_hash(NAME),
        decoding=dict(FIXED_DECODING),
        manifest=manifest,
    )

"""Dispatch for the four role agents."""

from __future__ import annotations

from app.agents import call_preparation, intake, prior_authorization, reconciliation
from app.agents.llm import LLMRequest

_AGENTS = {
    intake.NAME: intake,
    reconciliation.NAME: reconciliation,
    call_preparation.NAME: call_preparation,
    prior_authorization.NAME: prior_authorization,
}


def build_request(agent: str, manifest: dict, logical_id: str) -> LLMRequest:
    return _AGENTS[agent].request(manifest, logical_id)

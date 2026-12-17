"""Server-side role to datapack mapping. Clients cannot widen it."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.core.errors import BrokerDenied

PAYER_FIELDS = ("case_alias", "request_id", "service_code", "status")

_ROLES = {
    "intake": ("ct-clinical", "ct-learnings"),
    "reconciliation": ("ct-clinical", "ct-learnings"),
    "call_preparation": ("ct-clinical", "ct-learnings"),
    "prior_authorization": ("ct-payer",),
    "reviewer": ("ct-clinical", "ct-learnings"),
}

_ALIASES = {
    "intake": "intake",
    "reconciliation": "reconciliation",
    "call preparation": "call_preparation",
    "call_preparation": "call_preparation",
    "prior authorization": "prior_authorization",
    "prior_authorization": "prior_authorization",
    "reviewer": "reviewer",
}


@dataclass(frozen=True)
class Actor:
    role: str
    subject: str
    assigned_case_ids: frozenset[str] = field(default_factory=frozenset)

    def normalized_role(self) -> str:
        return normalize_role(self.role)


def normalize_role(role: str) -> str:
    key = _ALIASES.get(role.strip()) or _ALIASES.get(role.strip().lower())
    if key is None:
        raise BrokerDenied("unknown_role")
    return key


def packs_for(role: str) -> tuple[str, ...]:
    return _ROLES[normalize_role(role)]

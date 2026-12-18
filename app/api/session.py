"""Demo session. The role is a server-side cookie or header, never a datapack override."""

from __future__ import annotations

from uuid import UUID

from fastapi import Request

from app.context.packs import Actor


def actor_from_request(request: Request) -> Actor:
    case_id = getattr(request.app.state, "demo_case_id", None)
    if case_id:
        # The loopback role switch is a simulation. Never accept case lists from the client.
        payer = request.cookies.get("caretrace_role") == "prior_authorization"
        return Actor(role="prior_authorization" if payer else "reviewer",
                     subject="payer-1" if payer else "maria",
                     assigned_case_ids=frozenset({str(case_id)}))
    role = request.headers.get("x-caretrace-role") or request.cookies.get("caretrace_role") or ""
    subject = request.headers.get("x-caretrace-subject") or request.cookies.get("caretrace_subject") or ""
    assigned = request.headers.get("x-caretrace-assigned") or request.cookies.get("caretrace_assigned") or ""
    ids = frozenset(part.strip() for part in assigned.split(",") if part.strip())
    return Actor(role=role or "anonymous", subject=subject or "anonymous", assigned_case_ids=ids)


def parse_uuid(value: str) -> UUID:
    try:
        return UUID(str(value))
    except ValueError as exc:
        raise KeyError(value) from exc

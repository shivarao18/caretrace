"""Application contracts. Denial bodies stay empty."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from app.api.session import actor_from_request, parse_uuid
from app.api.views import decision_view, recall_view
from app.context.broker import AccessBroker
from app.context.packs import Actor
from app.core.errors import (
    BrokerDenied,
    ConfirmationRequired,
    HashMismatch,
    ResourceNotFound,
    StaleRevision,
)
from app.core.learning import approve_rule, revoke_rule
from app.core.replay import request_replay
from app.core.review import review_item
from app.core.sources import accept_source

router = APIRouter()


class EvidenceIn(BaseModel):
    kind: str
    reported_subject: str
    body_text: str
    received_at: str
    facts: list[dict] = Field(default_factory=list)


class SourceIn(BaseModel):
    source_ref: str
    hash: str
    event_key: str
    run_id: UUID
    evidence: EvidenceIn


class ReplayIn(BaseModel):
    expected_revision: int
    idempotency_key: str


class ReviewIn(BaseModel):
    disposition: str
    reason: str
    expected_version: int


class ApproveIn(BaseModel):
    version: int
    confirmation: bool = False


def _conn(request: Request):
    return request.app.state.connect()


def _meko(request: Request):
    return request.app.state.meko


@router.post("/cases/{case_id}/sources")
def post_source(case_id: str, body: SourceIn, request: Request):
    actor = _actor(request)
    with _conn(request) as conn:
        _require_case(conn, actor, case_id)
        try:
            if actor.normalized_role() == "prior_authorization":
                raise BrokerDenied("role_forbidden")
            payload = accept_source(
                conn,
                case_id=parse_uuid(case_id),
                source_ref=body.source_ref,
                digest=body.hash,
                event_key=body.event_key,
                run_id=body.run_id,
                evidence=body.evidence.model_dump(),
                actor=f"{actor.normalized_role()}:{actor.subject}",
            )
        except HashMismatch as exc:
            return JSONResponse(status_code=exc.status_code, content=exc.body)
        return payload


@router.get("/recalls/{recall_id}")
def get_recall(recall_id: str, request: Request):
    actor = _actor(request)
    with _conn(request) as conn:
        try:
            return recall_view(conn, parse_uuid(recall_id), actor)
        except KeyError:
            return JSONResponse(status_code=404, content={})


@router.get("/decisions/{decision_id}")
def get_decision(decision_id: str, request: Request):
    actor = _actor(request)
    with _conn(request) as conn:
        try:
            return decision_view(conn, parse_uuid(decision_id), actor)
        except KeyError:
            return JSONResponse(status_code=404, content={})


@router.post("/recalls/{recall_id}/replay")
def post_replay(recall_id: str, body: ReplayIn, request: Request):
    actor = _actor(request)
    if actor.normalized_role() != "reviewer":
        raise BrokerDenied("role_forbidden")
    if not body.idempotency_key.strip():
        return JSONResponse(status_code=422, content={"error": "idempotency_key"})
    with _conn(request) as conn:
        recall = conn.execute(
            "SELECT case_id FROM recalls WHERE id = %s",
            (parse_uuid(recall_id),),
        ).fetchone()
        if recall is None:
            return JSONResponse(status_code=404, content={})
        _require_case(conn, actor, str(recall["case_id"]))
        try:
            return request_replay(
                conn,
                recall_id=parse_uuid(recall_id),
                expected_revision=body.expected_revision,
                idempotency_key=body.idempotency_key.strip(),
            )
        except StaleRevision:
            return JSONResponse(status_code=409, content={"error": "stale_revision"})


@router.post("/items/{item_id}/review")
async def post_review(item_id: str, request: Request):
    form = await _is_form(request)
    payload = await _payload(request)
    try:
        body = ReviewIn.model_validate(payload)
    except Exception:
        return _fail(form, 422, {"error": "review_rejected"})
    actor = _actor(request)
    with _conn(request) as conn:
        try:
            result = review_item(
                conn,
                item_id=parse_uuid(item_id),
                actor_role=actor.normalized_role(),
                actor_subject=actor.subject,
                assigned_case_ids=set(actor.assigned_case_ids),
                disposition=body.disposition,
                reason=body.reason,
                expected_version=body.expected_version,
            )
        except KeyError:
            return _fail(form, 404, {})
        except BrokerDenied:
            return _fail(form, 403, {})
        except ValueError:
            return _fail(form, 422, {"error": "review_rejected"})
        except StaleRevision:
            return _fail(form, 409, {"error": "stale_revision"})
    if form:
        return RedirectResponse("/queue", status_code=303)
    return result


@router.post("/rules/{rule_id}/approve")
async def post_approve(rule_id: str, request: Request):
    form = await _is_form(request)
    payload = await _payload(request)
    try:
        body = ApproveIn.model_validate(payload)
    except Exception:
        return _fail(form, 422, {"error": "confirmation_required"})
    actor = _actor(request)
    if actor.normalized_role() != "reviewer":
        raise BrokerDenied("role_forbidden")
    with _conn(request) as conn:
        try:
            result = approve_rule(
                conn,
                rule_id=parse_uuid(rule_id),
                version=body.version,
                reviewer=actor.subject,
                confirmed=body.confirmation,
            )
        except ConfirmationRequired as exc:
            return _fail(form, exc.status_code, exc.body)
        except StaleRevision:
            return _fail(form, 409, {"error": "stale_revision"})
        except KeyError:
            return _fail(form, 404, {})
    if form:
        return RedirectResponse("/queue", status_code=303)
    return result


@router.post("/rules/{rule_id}/revoke")
async def post_revoke(rule_id: str, request: Request):
    form = await _is_form(request)
    actor = _actor(request)
    if actor.normalized_role() != "reviewer":
        raise BrokerDenied("role_forbidden")
    with _conn(request) as conn:
        try:
            result = revoke_rule(
                conn, meko=request.app.state.meko,
                rule_id=parse_uuid(rule_id),
                reviewer=actor.subject,
            )
        except KeyError:
            return _fail(form, 404, {})
    if form:
        return RedirectResponse("/queue", status_code=303)
    return result


@router.get("/cases/{case_id}/notes/{source_ref}")
def get_note(case_id: str, source_ref: str, request: Request):
    actor = _actor(request)
    with _conn(request) as conn:
        _require_case(conn, actor, case_id)
        broker = AccessBroker(_meko(request), conn)
        try:
            return broker.read_note(actor, case_id=parse_uuid(case_id), source_ref=source_ref)
        except ResourceNotFound as exc:
            return JSONResponse(status_code=404, content=exc.body)


@router.get("/cases/{case_id}/eligibility")
def get_eligibility(case_id: str, request: Request):
    actor = _actor(request)
    with _conn(request) as conn:
        _require_case(conn, actor, case_id)
        broker = AccessBroker(_meko(request), conn)
        return broker.read_eligibility(actor, case_id=parse_uuid(case_id))


def _actor(request: Request) -> Actor:
    return actor_from_request(request)


def _require_case(conn, actor: Actor, case_id: str) -> None:
    actor.normalized_role()
    if case_id not in set(actor.assigned_case_ids):
        raise BrokerDenied("case_not_assigned")


async def _is_form(request: Request) -> bool:
    return "application/json" not in request.headers.get("content-type", "")


async def _payload(request: Request) -> dict:
    if not await _is_form(request):
        return await request.json()
    form = await request.form()
    data = {key: form.get(key) for key in form.keys()}
    if "confirmation" in data:
        data["confirmation"] = str(data["confirmation"]).lower() in {"true", "on", "1"}
    else:
        data["confirmation"] = False
    for key in ("expected_version", "expected_revision", "version"):
        if data.get(key) not in (None, ""):
            data[key] = int(data[key])
    return data


def _fail(form: bool, status: int, body: dict):
    if form:
        return RedirectResponse(f"/queue?error={status}", status_code=303)
    return JSONResponse(status_code=status, content=body)

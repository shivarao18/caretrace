"""HTML workspace. API clients keep using the JSON routes."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app import SYNTHETIC_NOTICE
from app.api.session import actor_from_request, parse_uuid
from app.config import get_settings
from app.context.broker import AccessBroker
from app.context.packs import Actor
from app.core.errors import BrokerDenied, ResourceNotFound
from app.ui import render_page
from app.ui.pages import dependency_context, queue_context, timeline_context

router = APIRouter()


def _conn(request: Request):
    return request.app.state.connect()


def _page(request: Request, name: str, case_id: str | None, **context) -> HTMLResponse:
    actor = context.pop("actor")
    title = context.pop("title", None) or "CareTrace"
    role = actor.normalized_role() if _known(actor) else "reviewer"
    html = render_page(
        name,
        notice=SYNTHETIC_NOTICE,
        title=title,
        role=role,
        role_label=_label(actor),
        case_id=case_id,
        request_path=request.url.path,
        **context,
    )
    response = HTMLResponse(html)
    response.set_cookie("caretrace_role", role, httponly=True, samesite="lax")
    response.set_cookie("caretrace_subject", actor.subject, httponly=True, samesite="lax")
    response.set_cookie(
        "caretrace_assigned",
        ",".join(sorted(actor.assigned_case_ids)),
        httponly=True,
        samesite="lax",
    )
    return response


@router.get("/", response_class=HTMLResponse)
def home(request: Request):
    with _conn(request) as conn:
        row = conn.execute(
            """
            SELECT id FROM cases
            WHERE EXISTS (SELECT 1 FROM recalls WHERE recalls.case_id = cases.id)
            ORDER BY created_at DESC
            LIMIT 1
            """
        ).fetchone()
        if row is None:
            row = conn.execute("SELECT id FROM cases ORDER BY created_at DESC LIMIT 1").fetchone()
    if row is None:
        return _page(request, "empty.html", None, actor=_demo_actor(request, []), title="CareTrace")
    return RedirectResponse(f"/cases/{row['id']}/timeline", status_code=303)


@router.post("/session")
async def set_session(request: Request):
    form = await request.form()
    role = str(form.get("role") or "reviewer")
    if role not in {"reviewer", "prior_authorization"}:
        role = "reviewer"
    subject = "maria" if role == "reviewer" else "payer-1"
    nxt = str(form.get("next") or "/")
    if not nxt.startswith("/"):
        nxt = "/"
    with _conn(request) as conn:
        ids = [str(row["id"]) for row in conn.execute("SELECT id FROM cases").fetchall()]
    response = RedirectResponse(nxt, status_code=303)
    response.set_cookie("caretrace_role", role, httponly=True, samesite="lax")
    response.set_cookie("caretrace_subject", subject, httponly=True, samesite="lax")
    response.set_cookie("caretrace_assigned", ",".join(ids), httponly=True, samesite="lax")
    return response


@router.get("/cases/{case_id}/timeline", response_class=HTMLResponse)
def timeline(case_id: str, request: Request):
    with _conn(request) as conn:
        actor = _ui_actor(request, conn)
        ctx = timeline_context(conn, parse_uuid(case_id), actor, get_settings().demo_timezone)
    return _page(request, "timeline.html", case_id, actor=actor, title="Case timeline", **ctx)


@router.get("/cases/{case_id}/dependencies", response_class=HTMLResponse)
def dependencies(case_id: str, request: Request, select: str | None = None):
    with _conn(request) as conn:
        actor = _ui_actor(request, conn)
        ctx = dependency_context(conn, parse_uuid(case_id), actor, get_settings().demo_timezone, select)
    return _page(request, "dependencies.html", case_id, actor=actor, title="Dependency view", **ctx)


@router.get("/cases/{case_id}/access", response_class=HTMLResponse)
def access(case_id: str, request: Request, note: str | None = None, eligibility: str | None = None):
    with _conn(request) as conn:
        actor = _ui_actor(request, conn)
        case = conn.execute("SELECT * FROM cases WHERE id = %s", (parse_uuid(case_id),)).fetchone()
        broker = AccessBroker(request.app.state.meko, conn)
        note_denied = False
        note_text = None
        eligibility_body = None
        eligibility_denied = False
        if note:
            try:
                payload = broker.read_note(
                    actor,
                    case_id=case["id"],
                    source_ref="NOTE-RESTRICTED",
                )
                note_text = payload.get("text")
            except BrokerDenied:
                note_denied = True
            except ResourceNotFound:
                note_denied = True
        if eligibility:
            try:
                eligibility_body = broker.read_eligibility(actor, case_id=case["id"])
            except BrokerDenied:
                eligibility_denied = True
    return _page(
        request,
        "access.html",
        case_id,
        actor=actor,
        title="Access check",
        case={"id": str(case["id"]), "case_ref": case["case_ref"], "public_alias": case["public_alias"]},
        note_denied=note_denied,
        note_text=note_text,
        eligibility=eligibility_body,
        eligibility_denied=eligibility_denied,
    )


@router.get("/queue", response_class=HTMLResponse)
def queue(request: Request):
    with _conn(request) as conn:
        actor = _ui_actor(request, conn)
        ctx = queue_context(conn, actor)
        case_id = next(iter(actor.assigned_case_ids), None)
    return _page(request, "queue.html", case_id, actor=actor, title="Review queue", **ctx)


def _ui_actor(request: Request, conn) -> Actor:
    ids = [str(row["id"]) for row in conn.execute("SELECT id FROM cases").fetchall()]
    explicit = request.headers.get("x-caretrace-role") or request.cookies.get("caretrace_role")
    if explicit:
        actor = actor_from_request(request)
        if actor.assigned_case_ids:
            return actor
        return Actor(role=actor.role, subject=actor.subject, assigned_case_ids=frozenset(ids))
    return _demo_actor(request, ids)


def _demo_actor(request: Request, ids: list[str]) -> Actor:
    return Actor(role="reviewer", subject="maria", assigned_case_ids=frozenset(ids))


def _known(actor: Actor) -> bool:
    try:
        actor.normalized_role()
    except BrokerDenied:
        return False
    return True


def _label(actor: Actor) -> str:
    try:
        role = actor.normalized_role()
    except BrokerDenied:
        return "Reviewer"
    if role == "prior_authorization":
        return "Prior-auth payer"
    return "Reviewer"

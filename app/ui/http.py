"""HTML workspace. API clients keep using the JSON routes."""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app import SYNTHETIC_NOTICE
from app.api.session import actor_from_request, parse_uuid
from app.config import get_settings
from app.context.broker import AccessBroker
from app.context.packs import Actor
from app.core.errors import BrokerDenied, ResourceNotFound, ConfirmationRequired
from app.core.learning import publish_rule, evaluate_record, load_records
from app.core.cases import create_case, new_id
from app.core.recovery import run_recovery
from app.core.evidence import clinical_summary, rule_summary, submitted, publish_summary
from app.context.http import MekoClientError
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
        mode=getattr(request.app.state, "mode", "Local demo"),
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
    demo_id = getattr(request.app.state, "demo_case_id", None)
    if demo_id:
        view = "access" if actor_from_request(request).normalized_role() == "prior_authorization" else "timeline"
        return RedirectResponse(f"/cases/{demo_id}/{view}", status_code=303)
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
    if not nxt.startswith("/") or nxt.startswith("//") or "\\" in nxt:
        nxt = "/"
    with _conn(request) as conn:
        ids = [str(row["id"]) for row in conn.execute("SELECT id FROM cases").fetchall()]
    if getattr(request.app.state, "demo_case_id", None):
        ids = [str(request.app.state.demo_case_id)]
    if role == "prior_authorization":
        current_id = nxt.split("/")[2] if nxt.startswith("/cases/") else None
        target = current_id if current_id in ids else next(iter(ids), None)
        nxt = f"/cases/{target}/access" if target else "/"
    response = RedirectResponse(nxt, status_code=303)
    response.set_cookie("caretrace_role", role, httponly=True, samesite="lax")
    response.set_cookie("caretrace_subject", subject, httponly=True, samesite="lax")
    response.set_cookie("caretrace_assigned", ",".join(ids), httponly=True, samesite="lax")
    return response


@router.get("/cases/{case_id}/timeline", response_class=HTMLResponse)
def timeline(case_id: str, request: Request):
    with _conn(request) as conn:
        actor = _ui_actor(request, conn)
        _reviewer_only(actor, case_id)
        ctx = timeline_context(conn, parse_uuid(case_id), actor, get_settings().demo_timezone)
    return _page(request, "timeline.html", case_id, actor=actor, title="Case timeline", **ctx)


@router.get("/cases/{case_id}/dependencies", response_class=HTMLResponse)
def dependencies(case_id: str, request: Request, select: str | None = None):
    with _conn(request) as conn:
        actor = _ui_actor(request, conn)
        _reviewer_only(actor, case_id)
        ctx = dependency_context(conn, parse_uuid(case_id), actor, get_settings().demo_timezone, select)
    ctx["interactive"] = hasattr(request.app.state, "refresh_llm")
    return _page(request, "dependencies.html", case_id, actor=actor, title="Dependency view", **ctx)


@router.get("/cases/{case_id}/workbench", response_class=HTMLResponse)
def workbench(case_id: str, request: Request):
    with _conn(request) as conn:
        actor = _ui_actor(request, conn)
        _reviewer_only(actor, case_id)
        recall = conn.execute(
            "SELECT id, case_id, run_id, state FROM recalls WHERE case_id=%s ORDER BY created_at DESC LIMIT 1",
            (parse_uuid(case_id),),
        ).fetchone()
        rule = conn.execute(
            "SELECT id, status FROM rules WHERE rule_key='R1' AND version=1"
        ).fetchone()
        clinical = clinical_summary(conn, recall) if recall else None
        lifecycle = rule_summary(conn, rule["id"]) if rule else None
        uploaded = (submitted(conn, clinical), submitted(conn, lifecycle))
    return _page(request, "workbench.html", case_id, actor=actor, title="WorkbenchLM",
                 recall=recall, rule=rule, clinical=clinical, lifecycle=lifecycle, uploaded=uploaded,
                 live=getattr(request.app.state, "mode", "").startswith("Live Meko"))


@router.post("/cases/{case_id}/workbench/{operation}")
def evidence_action(case_id: str, operation: str, request: Request, subject: str = Form()):
    if case_id != getattr(request.app.state, "demo_case_id", None):
        raise BrokerDenied("not_assigned")
    _reviewer_only(actor_from_request(request), case_id)
    meko = request.app.state.meko
    with _conn(request) as conn:
        if operation == "clinical":
            recall = conn.execute(
                "SELECT * FROM recalls WHERE case_id=%s AND run_id=%s ORDER BY created_at DESC LIMIT 1",
                (parse_uuid(case_id), parse_uuid(subject))).fetchone()
            summary = clinical_summary(conn, recall) if recall else None
        elif operation in ("rules", "check"):
            rule = conn.execute(
                "SELECT id FROM rules WHERE id=%s AND rule_key='R1' AND version=1 AND status='revoked'",
                (parse_uuid(subject),)).fetchone()
            if not rule:
                return HTMLResponse("A revoked R1 instance is required.", 409)
            summary = rule_summary(conn, rule["id"])
            if operation == "check" and not summary:
                record = next(r for r in load_records() if r["record"] == "D")
                token = new_id().hex[:12]
                case = create_case(conn, case_ref=f"D8-check-{token}", patient_id="P-D8-D",
                                   public_alias=f"alias-{token}")
                try:
                    evaluate_record(conn, meko, record=record, case_id=case["id"],
                                    agent_id=f"intake-{token}")
                except MekoClientError:
                    return HTMLResponse("Memory check failed. No reuse was authorized.", 503)
                summary = rule_summary(conn, rule["id"])
        else:
            return HTMLResponse("Unknown check.", 404)
        if not summary:
            return HTMLResponse("Incomplete evidence. Check the ledger and matching rule memory.", 409)
        if operation != "check":
            publish_summary(conn, meko, summary)
    return RedirectResponse(f"/cases/{case_id}/workbench", status_code=303)


@router.post("/cases/{case_id}/refresh")
def refresh(case_id: str, request: Request, recall: str = Form(), revision: int = Form()):
    # Accept no agent list or model choice from the browser. Only the seeded
    # case and its existing recovery job may be replayed by the demo reviewer.
    if case_id != getattr(request.app.state, "demo_case_id", None):
        raise BrokerDenied("not_assigned")
    _reviewer_only(actor_from_request(request), case_id)
    with _conn(request) as conn:
        job = conn.execute(
            """
            SELECT r.id, c.revision, j.payload
            FROM cases c JOIN recalls r ON r.case_id = c.id
            JOIN jobs j ON j.recall_id = r.id AND j.payload ? 'origin_fact_ids'
            WHERE c.id = %s AND r.state = 'open' AND j.state = 'queued'
            ORDER BY r.created_at DESC LIMIT 1 FOR UPDATE OF j SKIP LOCKED
            """, (parse_uuid(case_id),)
        ).fetchone()
        # Lock through worker selection so a double click cannot spend twice.
        # Publication still checks the revision if evidence changes mid-run.
        if (not job or recall != str(job["id"]) or revision != job["revision"]
                or job["payload"]["case_revision"] != revision):
            return HTMLResponse("Case changed or refresh already started. Reload the dependency view.", 409)
        run_recovery(conn, request.app.state.refresh_llm, recall_id=job["id"], meko=request.app.state.meko)
    return RedirectResponse(f"/cases/{case_id}/dependencies", status_code=303)


@router.get("/cases/{case_id}/access", response_class=HTMLResponse)
def access(case_id: str, request: Request, note: str | None = None, eligibility: str | None = None):
    with _conn(request) as conn:
        actor = _ui_actor(request, conn)
        if case_id not in actor.assigned_case_ids:
            raise BrokerDenied("not_assigned")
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
        _reviewer_only(actor)
        ctx = queue_context(conn, actor)
        case_id = next((item["case_id"] for item in ctx["items"]), None)
    return _page(request, "queue.html", case_id, actor=actor, title="Review queue", **ctx)


@router.post("/rules/{rule_id}/demonstrate")
def demonstrate(request: Request, rule_id: str):
    """Publish only an approved rule, then exercise two independent intake reads."""
    outcomes = []
    with _conn(request) as conn:
        actor = _ui_actor(request, conn)
        if actor.normalized_role() != "reviewer":
            raise BrokerDenied("role_forbidden")
        meko = request.app.state.meko
        message = "Memory unavailable. No verified result."
        try:
            rule = publish_rule(conn, meko, rule_id=parse_uuid(rule_id), reviewer=actor.subject)
            if rule["active"]:
                for record in load_records():
                    key = record["record"]
                    if key not in ("D", "E"):
                        continue
                    token = new_id().hex
                    case = create_case(conn, case_ref=f"D8-{key}-{token[:8]}",
                                       patient_id=f"P-D8-{key}", public_alias=f"alias-{token[:8]}")
                    outcome = evaluate_record(conn, meko, record=record, case_id=case["id"],
                                              agent_id=f"intake-{token[:12]}")
                    outcomes.append({"record": key, **outcome})
                message = "Rule retrieval checked separately for each record."
        except (ConfirmationRequired, KeyError):
            return HTMLResponse("Approved rule required.", status_code=409)
        except MekoClientError:
            message = "Meko request failed. Check the configured packs before retrying."
        _reviewer_only(actor)
        ctx = queue_context(conn, actor)
    return _page(request, "queue.html", None, actor=actor, title="Review queue",
                 outcomes=outcomes, rule_message=message, **ctx)


def _reviewer_only(actor, case_id=None):
    if actor.normalized_role() != "reviewer" or (case_id and case_id not in actor.assigned_case_ids):
        raise BrokerDenied("reviewer_only")


def _ui_actor(request: Request, conn) -> Actor:
    if getattr(request.app.state, "demo_case_id", None):
        return actor_from_request(request)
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

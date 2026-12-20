"""D8 process learning. Approval is persisted before any datapack write.

The published payload is an allowlist. Incident identifiers stay in the clinical
ledger. A rule becomes active only after the learning pack reads the same bytes back.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from app.core.audit import write_audit
from app.core.evidence import publish_summary, rule_summary
from app.core.cases import create_case, new_id
from app.core.errors import ConfirmationRequired, StaleRevision
from app.core.hashutil import canonical_json

ROOT = Path(__file__).resolve().parents[2]
RECORDS = ROOT / "fixtures" / "d5d8" / "records"
RULE_KEY = "R1"
_TOP = {"application", "rule_id", "version", "template", "when", "action", "scope"}
_WHEN = {"status", "stop_date"}
_ACTIONS = {"request_date_verification"}
_UNSAFE = ("patient", "source_ref", "report", "prose", "note", "amount", "body", "identifier")


class UnsafeRule(ValueError):
    pass


def load_records() -> list[dict[str, Any]]:
    records = []
    for path in sorted(RECORDS.glob("*.json")):
        records.append(json.loads(path.read_text(encoding="utf-8")))
    return records


def confirm_incident(conn, *, case_id, template: str, status: str, stop_date) -> dict[str, Any]:
    if not (template == "T2" and status == "stopped" and not stop_date):
        conn.commit()
        return {"confirmed": False, "created": False}
    try:
        with conn.transaction():
            conn.execute(
                """
                INSERT INTO rule_incidents (
                    id, rule_key, case_id, template, missing_field, triggering_status
                )
                VALUES (%s, %s, %s, %s, 'stop_date', %s)
                """,
                (new_id(), RULE_KEY, case_id, template, status),
            )
        conn.commit()
        return {"confirmed": True, "created": True}
    except psycopg.errors.UniqueViolation:
        conn.rollback()
        return {"confirmed": True, "created": False}


def propose_rule(conn) -> dict[str, Any] | None:
    count = conn.execute(
        "SELECT COUNT(DISTINCT case_id) AS n FROM rule_incidents WHERE rule_key = %s",
        (RULE_KEY,),
    ).fetchone()["n"]
    if int(count) < 3:
        conn.commit()
        return None
    existing = conn.execute(
        "SELECT * FROM rules WHERE rule_key = %s AND version = 1",
        (RULE_KEY,),
    ).fetchone()
    if existing is not None:
        conn.commit()
        return dict(existing)
    condition = {"status": "stopped", "stop_date": "missing"}
    with conn.transaction():
        row = conn.execute(
            """
            INSERT INTO rules (
                id, rule_key, template, condition, action, version, status, scope
            )
            VALUES (%s, %s, 'T2', %s, 'request_date_verification', 1, 'proposed', 'intake')
            RETURNING *
            """,
            (new_id(), RULE_KEY, Jsonb(condition)),
        ).fetchone()
    conn.commit()
    return dict(row)


def _publish_event(conn, meko, rule, *, rejected=False):
    """Mirror committed decisions only. No record values or case IDs leave the ledger."""
    if meko is None:
        return
    instance = str(rule["id"])
    state = rule["status"]
    kind = "reuse_rejected" if rejected else state
    label = f"CareTrace v6 | R1 v1 | {kind} | {instance[:8]}"
    meaning = {
        "approved": "Reviewer approved publication. Execution is still disabled.",
        "active": "Exact definition and memory ID verified by read-back. Reuse enabled for matching records.",
        "revoked": "Reviewer revoked authorization. A cached definition cannot enable reuse.",
        "reuse_rejected": "The ledger rejected a cached R1 after revocation. The rule did not execute. Zero tasks created.",
    }[kind]
    evidence = {
        "application": "CareTrace", "synthetic": True, "instance": instance,
        "event": kind, "rule_id": RULE_KEY, "version": 1,
        "rule_authorization_status": state, "reuse_authorized_at_event": state == "active",
        "template": "T2", "scope": "intake",
        "required_record_fields": {"record_status": "stopped", "stop_date": "missing"},
        "action_if_authorized_and_matching": "request_date_verification",
    }
    if rejected:
        evidence.update(executed=False, tasks_created=0)
    args = dict(datapack_id="ct-learnings", agent_id="caretrace:rules")
    seed = f"caretrace:{instance}:{kind}"
    try:
        turn = meko.conversation_create(**args, title=label, session_id=seed, run_id=instance,
                                        metadata=evidence)
        meko.conversation_add_message(
            **args, conversation_id=turn["conversation_id"], seed=seed,
            input=f"{label}. Rule instance {instance}. {meaning} Historical rule_authorization_status={state}.",
            output=(f"{canonical_json(evidence).decode()}\n{meaning} "
                    "Stopped describes an intake record only. Check the ledger for current authorization."))
    except Exception:
        write_audit(conn, actor="caretrace:rules", action="rule_event_unavailable",
                    outcome="degraded", refs={"rule_key": RULE_KEY, "reason": kind})
        conn.commit()


def approve_rule(conn, *, rule_id, version: int, reviewer: str, confirmed: bool) -> dict[str, Any]:
    if confirmed is not True:
        raise ConfirmationRequired()
    rule = conn.execute("SELECT * FROM rules WHERE id = %s", (rule_id,)).fetchone()
    if rule is None:
        raise KeyError(str(rule_id))
    if int(rule["version"]) != int(version):
        raise StaleRevision(int(version), int(rule["version"]))
    if rule["status"] in ("active", "revoked"):
        conn.commit()
        return _public_rule(rule)
    approval = {"reviewer": reviewer, "confirmed": True}
    with conn.transaction():
        conn.execute(
            """
            UPDATE rules
            SET status = 'approved', approval = %s
            WHERE id = %s AND status = 'proposed'
            """,
            (Jsonb(approval), rule_id),
        )
        write_audit(
            conn,
            actor=f"reviewer:{reviewer}",
            action="rule_approved",
            outcome="approved",
            refs={"rule_key": rule["rule_key"], "rule_instance": str(rule_id), "reason": "reviewer_confirmed"},
        )
    stored = conn.execute("SELECT * FROM rules WHERE id = %s", (rule_id,)).fetchone()
    conn.commit()
    return _public_rule(stored)


def publish_rule(conn, meko, *, rule_id, reviewer: str = "maria") -> dict[str, Any]:
    rule = conn.execute("SELECT * FROM rules WHERE id = %s", (rule_id,)).fetchone()
    if rule is None:
        raise KeyError(str(rule_id))
    if rule["status"] not in ("approved", "active"):
        raise ConfirmationRequired()
    payload = serialize_rule(rule)
    if rule["status"] == "active" and rule["meko_ref"]:
        conn.commit()
        return _public_rule(rule)
    # Approval alone stays local. Only explicit publication exports its history.
    if rule["status"] == "approved":
        _publish_event(conn, meko, rule)
    stored = meko.memory_add(
        datapack_id="ct-learnings",
        agent_id=f"reviewer:{reviewer}",
        text=canonical_json(payload).decode("utf-8"),
        metadata={"synthetic": True, "application": "CareTrace", "rule_id": RULE_KEY, "instance": str(rule_id)},
    )
    if not _read_back(meko, payload, stored["memory_id"], agent_id=f"intake-clean:{reviewer}"):
        write_audit(
            conn,
            actor=f"reviewer:{reviewer}",
            action="rule_read_back",
            outcome="unavailable",
            refs={"rule_key": RULE_KEY, "reason": "read_back_failed"},
        )
        current = conn.execute("SELECT * FROM rules WHERE id = %s", (rule_id,)).fetchone()
        public = _public_rule(current)
        public["active"] = False
        conn.commit()
        return public
    with conn.transaction():
        activated = conn.execute(
            """
            UPDATE rules
            SET status = 'active', meko_ref = %s
            WHERE id = %s AND status = 'approved'
            RETURNING id
            """,
            (stored["memory_id"], rule_id),
        ).fetchone()
        if not activated:
            raise ConfirmationRequired()
        write_audit(
            conn,
            actor=f"reviewer:{reviewer}",
            action="rule_activated",
            outcome="active",
            refs={"rule_key": RULE_KEY, "rule_instance": str(rule_id), "reason": "read_back_ok"},
        )
    current = conn.execute("SELECT * FROM rules WHERE id = %s", (rule_id,)).fetchone()
    conn.commit()
    _publish_event(conn, meko, current)
    return _public_rule(current)


def revoke_rule(conn, *, rule_id, reviewer: str, meko=None) -> dict[str, Any]:
    rule = conn.execute("SELECT * FROM rules WHERE id = %s", (rule_id,)).fetchone()
    if rule is None:
        raise KeyError(str(rule_id))
    with conn.transaction():
        conn.execute("UPDATE rules SET status = 'revoked' WHERE id = %s", (rule_id,))
        write_audit(
            conn,
            actor=f"reviewer:{reviewer}",
            action="rule_revoked",
            outcome="revoked",
            refs={"rule_key": rule["rule_key"], "rule_instance": str(rule_id), "reason": "reviewer_revoked"},
        )
    current = conn.execute("SELECT * FROM rules WHERE id = %s", (rule_id,)).fetchone()
    conn.commit()
    if rule["status"] != "revoked":
        _publish_event(conn, meko, current)
    return _public_rule(current)


def evaluate_record(conn, meko, *, record: dict[str, Any], case_id, agent_id: str) -> dict[str, Any]:
    """Fixed evaluator. Returned text is untrusted until it matches the active row."""
    raw = meko.memory_search(
        datapack_id="ct-learnings",
        query=RULE_KEY,
        agent_id=agent_id,
    )
    hit = _matching_hit(raw)
    rule = conn.execute(
        "SELECT * FROM rules WHERE rule_key = %s AND version = 1",
        (RULE_KEY,),
    ).fetchone()
    active = rule is not None and rule["status"] == "active" and bool(rule["meko_ref"])

    def _done(payload: dict[str, Any]) -> dict[str, Any]:
        conn.commit()
        return payload

    if hit is not None and not active:
        with conn.transaction():
            write_audit(
                conn,
                actor=agent_id,
                action="rule_rejected",
                outcome="rejected",
                refs={"rule_key": RULE_KEY, "case_id": str(case_id), "rule_instance": str(rule["id"]) if rule else "",
                      "reason": "revoked" if rule and rule["status"] == "revoked" else "revoked_or_stale"},
            )
        if rule and rule["status"] == "revoked":
            conn.commit()
            _publish_event(conn, meko, rule, rejected=True)
            publish_summary(conn, meko, rule_summary(conn, rule["id"]))
        return _done({
            "r1_executed": False,
            "tasks": 0,
            "rejected": True,
            "agent": agent_id,
            "independent_detection": _gap(record),
        })
    if active and not _verified(raw, serialize_rule(rule), rule["meko_ref"]):
        hit = None
    if not active or hit is None:
        return _done({
            "r1_executed": False,
            "tasks": 0,
            "rejected": False,
            "agent": agent_id,
            "independent_detection": _gap(record),
        })
    if _gap(record):
        with conn.transaction():
            write_audit(
                conn,
                actor=agent_id,
                action="verification_task",
                outcome="missing_stop_date",
                refs={"rule_key": RULE_KEY, "case_id": str(case_id), "reason": "missing_stop_date"},
            )
        return _done({
            "r1_executed": True,
            "tasks": 1,
            "flag": "missing_stop_date",
            "hold": True,
            "rule_version": int(rule["version"]),
            "agent": agent_id,
            "meko_ref": rule["meko_ref"],
        })
    return _done({
        "r1_executed": True,
        "tasks": 0,
        "hold": False,
        "rule_version": int(rule["version"]),
        "agent": agent_id,
        "meko_ref": rule["meko_ref"],
    })


def serialize_rule(rule) -> dict[str, Any]:
    condition = rule["condition"] or {}
    if set(condition) - _WHEN:
        raise UnsafeRule("unsafe_field")
    payload = {
        "application": "CareTrace",
        "rule_id": rule["rule_key"],
        "version": int(rule["version"]),
        "template": rule["template"],
        "when": {"record_status": condition.get("status"), "stop_date": condition.get("stop_date")},
        "action": rule["action"],
        "scope": rule["scope"],
    }
    reject_unsafe(payload)
    return payload


def reject_unsafe(payload: dict[str, Any]) -> None:
    if set(payload) != _TOP or payload["application"] != "CareTrace":
        raise UnsafeRule("unsafe_field")
    when = payload["when"]
    if not isinstance(when, dict) or set(when) != {"record_status", "stop_date"}:
        raise UnsafeRule("unsafe_field")
    if payload["action"] not in _ACTIONS:
        raise UnsafeRule("unsafe_action")
    if payload["template"] != "T2" or payload["scope"] != "intake":
        raise UnsafeRule("unsafe_field")
    if when["record_status"] != "stopped" or when["stop_date"] != "missing":
        raise UnsafeRule("unsafe_condition")
    blob = json.dumps(payload).lower()
    if any(token in blob for token in _UNSAFE):
        raise UnsafeRule("unsafe_value")


def run_experiment(conn, meko) -> dict[str, Any]:
    """Aâ€“C propose R1, Maria approves, D and E run in a later agent session."""
    existing = conn.execute(
        "SELECT * FROM rules WHERE rule_key = %s AND version = 1",
        (RULE_KEY,),
    ).fetchone()
    if existing is not None and existing["status"] in ("active", "revoked"):
        return _observe_finished_rule(conn, meko, existing)
    records = {record["record"]: record for record in load_records()}
    cases: dict[str, Any] = {}
    created_flags = []
    for key in ("A", "B", "C"):
        record = records[key]
        case = create_case(
            conn,
            case_ref=f"D8-{key}-{new_id().hex[:8]}",
            patient_id=f"P-D8-{key}",
            public_alias=f"alias-d8-{key.lower()}-{new_id().hex[:6]}",
        )
        cases[key] = case
        created_flags.append(
            confirm_incident(
                conn,
                case_id=case["id"],
                template=record["template"],
                status=record["status"],
                stop_date=record["stop_date"],
            )
        )
    retry = confirm_incident(
        conn,
        case_id=cases["C"]["id"],
        template=records["C"]["template"],
        status=records["C"]["status"],
        stop_date=records["C"]["stop_date"],
    )
    proposed = propose_rule(conn)
    incident_count = conn.execute(
        "SELECT COUNT(*) AS n FROM rule_incidents WHERE rule_key = %s",
        (RULE_KEY,),
    ).fetchone()["n"]
    d_case = create_case(
        conn,
        case_ref=f"D8-D-{new_id().hex[:8]}",
        patient_id="P-D8-D",
        public_alias=f"alias-d8-d-{new_id().hex[:6]}",
    )
    e_case = create_case(
        conn,
        case_ref=f"D8-E-{new_id().hex[:8]}",
        patient_id="P-D8-E",
        public_alias=f"alias-d8-e-{new_id().hex[:6]}",
    )
    before = evaluate_record(
        conn, meko, record=records["D"], case_id=d_case["id"], agent_id="intake-clean"
    )
    approved = approve_rule(
        conn,
        rule_id=proposed["id"],
        version=1,
        reviewer="maria",
        confirmed=True,
    )
    still_inactive = evaluate_record(
        conn, meko, record=records["D"], case_id=d_case["id"], agent_id="intake-clean"
    )
    published = publish_rule(conn, meko, rule_id=proposed["id"], reviewer="maria")
    with_rule = evaluate_record(
        conn, meko, record=records["D"], case_id=d_case["id"], agent_id="intake-session-2"
    )
    complete = evaluate_record(
        conn, meko, record=records["E"], case_id=e_case["id"], agent_id="intake-session-2"
    )
    revoked = revoke_rule(conn, rule_id=proposed["id"], reviewer="maria", meko=meko)
    after_revoke = evaluate_record(
        conn, meko, record=records["D"], case_id=d_case["id"], agent_id="intake-session-3"
    )
    return {
        "incident_count": int(incident_count),
        "retry_created": retry["created"],
        "confirmed_created": sum(1 for item in created_flags if item["created"]),
        "rule_id": str(proposed["id"]),
        "before": before,
        "approved_active": approved["active"],
        "still_inactive": still_inactive,
        "published": published,
        "with_rule": with_rule,
        "complete": complete,
        "revoked_status": revoked["status"],
        "after_revoke": after_revoke,
    }


def _observe_finished_rule(conn, meko, rule) -> dict[str, Any]:
    """A finished R1 v1 is not reset. A later run only records what that row does now."""
    records = {record["record"]: record for record in load_records()}
    d_case = create_case(
        conn,
        case_ref=f"D8-D-{new_id().hex[:8]}",
        patient_id="P-D8-D",
        public_alias=f"alias-d8-d-{new_id().hex[:6]}",
    )
    e_case = create_case(
        conn,
        case_ref=f"D8-E-{new_id().hex[:8]}",
        patient_id="P-D8-E",
        public_alias=f"alias-d8-e-{new_id().hex[:6]}",
    )
    before = evaluate_record(conn, meko, record=records["D"], case_id=d_case["id"], agent_id="intake-clean")
    current = evaluate_record(
        conn, meko, record=records["D"], case_id=d_case["id"], agent_id="intake-session-3"
    )
    complete = evaluate_record(
        conn, meko, record=records["E"], case_id=e_case["id"], agent_id="intake-session-2"
    )
    count = conn.execute(
        "SELECT COUNT(*) AS n FROM rule_incidents WHERE rule_key = %s",
        (RULE_KEY,),
    ).fetchone()["n"]
    return {
        "incident_count": int(count),
        "retry_created": False,
        "confirmed_created": 0,
        "rule_id": str(rule["id"]),
        "before": before,
        "approved_active": False,
        "still_inactive": before,
        "published": _public_rule(rule),
        "with_rule": current,
        "complete": complete,
        "revoked_status": rule["status"],
        "after_revoke": current,
        "repeated": True,
    }


def _gap(record: dict[str, Any]) -> bool:
    return record.get("template") == "T2" and record.get("status") == "stopped" and not record.get("stop_date")


def _matching_hit(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    if not raw:
        return None
    for item in raw.get("results") or []:
        text = item.get("text") or ""
        if text == "meko-poison-snippet":
            continue
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and parsed.get("rule_id") == RULE_KEY:
            return item
    return None


def _read_back(meko, payload: dict[str, Any], memory_id: str, *, agent_id: str) -> bool:
    found = meko.memory_search(datapack_id="ct-learnings", query=RULE_KEY, agent_id=agent_id)
    return _verified(found, payload, memory_id, legacy=False)


def _verified(found, payload, memory_id, *, legacy=True) -> bool:
    expected = [canonical_json(payload).decode("utf-8")]
    if legacy:
        # Only exact v4/v5 definitions with the same ledger memory ID qualify.
        prior = dict(payload, when={"status": payload["when"]["record_status"],
                                    "stop_date": payload["when"]["stop_date"]})
        expected.append(canonical_json(prior).decode())
        prior.pop("application")
        expected.append(canonical_json(prior).decode())
    for item in (found or {}).get("results") or []:
        if str(item.get("memory_id")) == str(memory_id) and item.get("text") in expected:
            return True
    return False


def _public_rule(rule) -> dict[str, Any]:
    return {
        "id": str(rule["id"]),
        "rule_key": rule["rule_key"],
        "version": int(rule["version"]),
        "status": rule["status"],
        "active": rule["status"] == "active" and bool(rule["meko_ref"]),
        "meko_ref": rule["meko_ref"],
        "scope": rule["scope"],
    }

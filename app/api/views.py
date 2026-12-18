"""Role-scoped recall and decision projections. Hidden nodes are omitted, not counted."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.context.packs import Actor
from app.core.errors import BrokerDenied
from app.core.graph import TRAVERSAL_RELATIONS


def recall_view(conn, recall_id, actor: Actor) -> dict[str, Any]:
    recall = conn.execute("SELECT * FROM recalls WHERE id = %s", (recall_id,)).fetchone()
    if recall is None:
        raise KeyError(str(recall_id))
    _assigned(actor, recall["case_id"])
    case = conn.execute("SELECT * FROM cases WHERE id = %s", (recall["case_id"],)).fetchone()
    role = actor.normalized_role()
    artifacts = list(
        conn.execute(
            """
            SELECT a.*, d.agent, d.case_revision, d.conversation_id, d.trace_ref, d.created_at AS decided_at
            FROM artifacts a
            JOIN decisions d ON d.id = a.decision_id
            WHERE a.case_id = %s AND d.run_id = %s
            ORDER BY a.logical_id, a.version
            """,
            (recall["case_id"], recall["run_id"]),
        ).fetchall()
    )
    latest: dict[str, Any] = {}
    for artifact in artifacts:
        current = latest.get(artifact["logical_id"])
        if current is None or artifact["version"] > current["version"]:
            latest[artifact["logical_id"]] = artifact
    edges = list(
        conn.execute(
            """
            SELECT * FROM edges
            WHERE case_id = %s AND run_id = %s AND relation = ANY(%s)
            """,
            (recall["case_id"], recall["run_id"], list(TRAVERSAL_RELATIONS)),
        ).fetchall()
    )
    fact_ids = [edge["parent_id"] for edge in edges if edge["parent_type"] == "fact"]
    facts = []
    origin_keys: dict[Any, str] = {}
    if fact_ids:
        for row in conn.execute(
            "SELECT id, fact_key FROM fact_versions WHERE id = ANY(%s)",
            (fact_ids,),
        ).fetchall():
            origin_keys[row["id"]] = row["fact_key"]
        facts = list(
            conn.execute(
                """
                SELECT * FROM fact_versions
                WHERE case_id = %s AND fact_key = ANY(%s) AND known_to IS NULL
                ORDER BY fact_key, known_from
                """,
                (recall["case_id"], list(set(origin_keys.values()))),
            ).fetchall()
        )
    nodes = []
    labels: dict[Any, str] = {}
    visible_keys = {fact["fact_key"] for fact in facts if _fact_visible(fact, role)}
    for origin_id, fact_key in origin_keys.items():
        if fact_key in visible_keys:
            labels[("fact", origin_id)] = fact_key
    seen_facts: set[str] = set()
    for fact in facts:
        if fact["fact_key"] not in visible_keys:
            continue
        label = fact["fact_key"]
        labels[("fact", fact["id"])] = label
        if label in seen_facts:
            continue
        seen_facts.add(label)
        nodes.append(
            {
                "id": label,
                "kind": "fact",
                "status": fact["state"],
                "action_state": None,
                "review_state": None,
                "version": None,
                "agent": None,
            }
        )
    traced: dict[str, Any] = {}
    for artifact in artifacts:
        if artifact["trace_ref"] or artifact["conversation_id"]:
            traced[artifact["logical_id"]] = artifact
    evidence = []
    for artifact in latest.values():
        if not _artifact_visible(artifact, role):
            continue
        label = artifact["logical_id"]
        labels[("artifact", artifact["id"])] = label
        nodes.append(
            {
                "id": label,
                "kind": "artifact",
                "status": artifact["action_state"],
                "action_state": artifact["action_state"],
                "review_state": artifact["review_state"],
                "version": artifact["version"],
                "agent": _agent_label(artifact["agent"]),
                "frozen": artifact["frozen"],
                "input_revision": artifact["case_revision"] if role == "reviewer" else None,
            }
        )
        source = traced.get(label) or artifact
        evidence.append(
            {
                "id": label,
                "trace_ref": source["trace_ref"],
                "conversation_id": source["conversation_id"],
                "decided_at": _iso(source["decided_at"]),
            }
        )
    # Map every artifact version id so edges can resolve to the logical label.
    for artifact in artifacts:
        if ("artifact", artifact["id"]) not in labels and artifact["logical_id"] in {
            node["id"] for node in nodes if node["kind"] == "artifact"
        }:
            labels[("artifact", artifact["id"])] = artifact["logical_id"]
    decision_labels: dict[Any, str] = {}
    for artifact in artifacts:
        if ("artifact", artifact["id"]) in labels:
            decision_labels[artifact["decision_id"]] = labels[("artifact", artifact["id"])]
    visible_edges = []
    seen = set()
    for edge in edges:
        parent = _endpoint_label(edge["parent_type"], edge["parent_id"], labels, decision_labels)
        child = _endpoint_label(edge["child_type"], edge["child_id"], labels, decision_labels)
        if parent is None or child is None or parent == child:
            continue
        key = (parent, child, edge["relation"])
        if key in seen:
            continue
        seen.add(key)
        visible_edges.append({"from": parent, "to": child, "relation": edge["relation"]})
    nodes.sort(key=lambda node: (node["kind"], node["id"]))
    visible_edges.sort(key=lambda edge: (edge["from"], edge["to"], edge["relation"]))
    return {
        "recall_id": str(recall["id"]),
        "state": recall["state"],
        "case_ref": case["public_alias"] if role == "prior_authorization" else case["case_ref"],
        "public_alias": case["public_alias"],
        "reason": None if role == "prior_authorization" else "identity_mismatch",
        "nodes": nodes,
        "edges": visible_edges,
        "counts": {"nodes": len(nodes), "edges": len(visible_edges)},
        "evidence": evidence,
    }


def decision_view(conn, decision_id, actor: Actor) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT d.*, a.logical_id, a.version, a.action_state, a.content_json
        FROM decisions d
        JOIN artifacts a ON a.decision_id = d.id
        WHERE d.id = %s
        ORDER BY a.version
        LIMIT 1
        """,
        (decision_id,),
    ).fetchone()
    if row is None:
        raise KeyError(str(decision_id))
    _assigned(actor, row["case_id"])
    role = actor.normalized_role()
    if role == "prior_authorization" and (
        row["agent"] != "prior_authorization" or row["action_state"] != "unaffected"
    ):
        raise BrokerDenied("pack_forbidden")
    if role not in {"reviewer", "prior_authorization", "intake", "reconciliation", "call_preparation"}:
        raise BrokerDenied("role_forbidden")
    if role not in {"reviewer", "prior_authorization"} and role != row["agent"]:
        raise BrokerDenied("pack_forbidden")
    manifest = row["input_manifest"] or {}
    refs = [fact.get("fact_key") for fact in manifest.get("facts") or [] if fact.get("fact_key")]
    refs.extend(
        artifact.get("logical_id")
        for artifact in manifest.get("artifacts") or []
        if artifact.get("logical_id")
    )
    prose = (row["content_json"] or {}).get("prose") or ""
    if role == "prior_authorization":
        prose = _payer_rationale(row["content_json"] or {})
    return {
        "id": str(row["id"]),
        "agent": row["agent"],
        "created_at": _iso(row["created_at"]),
        "input_refs": refs,
        "public_rationale": prose,
        "trace_ref": row["trace_ref"],
        "conversation_id": row["conversation_id"],
        "output_version": row["version"],
        "logical_id": row["logical_id"],
    }


def _assigned(actor: Actor, case_id) -> None:
    try:
        actor.normalized_role()
    except BrokerDenied:
        raise
    if str(case_id) not in set(actor.assigned_case_ids):
        raise BrokerDenied("case_not_assigned")


def _fact_visible(fact, role: str) -> bool:
    if fact["suppressed"]:
        return role == "reviewer"
    if role == "prior_authorization":
        return str(fact["concept"]).startswith("eligibility:")
    if role == "reviewer":
        return True
    return not fact["suppressed"]


def _artifact_visible(artifact, role: str) -> bool:
    if role == "prior_authorization":
        return artifact["agent"] == "prior_authorization" and artifact["action_state"] == "unaffected"
    return True


def _endpoint_label(kind: str, identifier, labels, decision_labels) -> str | None:
    if kind == "decision":
        return decision_labels.get(identifier)
    return labels.get((kind, identifier))


def _agent_label(agent: str) -> str:
    return {
        "intake": "Intake",
        "reconciliation": "Reconciliation",
        "call_preparation": "Call preparation",
        "prior_authorization": "Prior authorization",
        "search": "Search",
    }.get(agent, agent)


def _iso(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _payer_rationale(content: dict[str, Any]) -> str:
    fields = content.get("fields") or {}
    allowed = ("case_alias", "request_id", "service_code", "status")
    parts = [f"{key}={fields.get(key)}" for key in allowed]
    return "Synthetic eligibility " + " ".join(parts) + "."

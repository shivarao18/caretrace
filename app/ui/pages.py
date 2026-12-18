"""Reviewer workspace pages. The SVG and the table describe the same graph."""

from __future__ import annotations

from collections import defaultdict, deque
from typing import Any

from markupsafe import Markup

from app.api.views import recall_view
from app.context.packs import Actor
from app.ui.timefmt import render_demo, render_utc

STATUS_TEXT = {
    "draft": "draft",
    "approved": "approved",
    "queued": "queued",
    "delivered": "delivered",
    "completed": "completed",
    "unaffected": "unchanged",
    "paused": "paused",
    "invalidated": "invalidated",
    "unresolved": "unresolved",
    "active": "active",
    "superseded": "superseded",
    "stale": "stale",
    "approval_suspended": "approval suspended",
    "delivered_pending_follow_up": "follow-up open",
    "escalated": "escalated",
    "recorded": "recorded",
    "proposed": "proposed",
    "needs_approval": "needs approval",
    "suggested_correction": "suggested correction",
}


def timeline_context(conn, case_id, actor: Actor, zone: str) -> dict[str, Any]:
    case = conn.execute("SELECT * FROM cases WHERE id = %s", (case_id,)).fetchone()
    sources = []
    for row in conn.execute(
        """
        SELECT source_ref, kind, received_at, suppressed
        FROM sources WHERE case_id = %s ORDER BY received_at, source_ref
        """,
        (case_id,),
    ).fetchall():
        sources.append(
            {
                "source_ref": "quarantined" if row["suppressed"] else row["source_ref"],
                "kind": "quarantined source" if row["suppressed"] else row["kind"],
                "received_demo": render_demo(row["received_at"], zone),
                "received_utc": render_utc(row["received_at"]),
                "status": "quarantined" if row["suppressed"] else "accepted",
            }
        )
    facts = []
    for row in conn.execute(
        """
        SELECT fact_key, state, effective_from, known_from, suppressed, unit_review
        FROM fact_versions
        WHERE case_id = %s
        ORDER BY known_from, fact_key
        """,
        (case_id,),
    ).fetchall():
        if row["suppressed"] and actor.normalized_role() != "reviewer":
            continue
        facts.append(
            {
                "fact_key": row["fact_key"],
                "state": row["state"],
                "status": "quarantined" if row["suppressed"] else STATUS_TEXT.get(row["state"], row["state"]),
                "effective": render_demo(row["effective_from"], zone),
                "known": render_demo(row["known_from"], zone),
                "known_utc": render_utc(row["known_from"]),
                "unit_review": row["unit_review"],
            }
        )
    return {"case": _case_public(case), "sources": sources, "facts": facts, "zone": zone}


def dependency_context(conn, case_id, actor: Actor, zone: str, selected: str | None) -> dict[str, Any]:
    recall = conn.execute(
        """
        SELECT id FROM recalls WHERE case_id = %s ORDER BY created_at DESC LIMIT 1
        """,
        (case_id,),
    ).fetchone()
    view = recall_view(conn, recall["id"], actor) if recall else _empty_view(case_id, conn)
    nodes = view["nodes"]
    for node in nodes:
        node["status_text"] = STATUS_TEXT.get(node["status"], node["status"] or "recorded")
    if selected is None:
        selected = "A3" if any(node["id"] == "A3" for node in nodes) else (nodes[0]["id"] if nodes else "")
    path = _path(view["edges"], selected)
    versions = _versions(conn, case_id, selected) if selected else []
    evidence = next((item for item in view["evidence"] if item["id"] == selected), None)
    selected_node = next((node for node in nodes if node["id"] == selected), None)
    return {
        "case": _case_public(conn.execute("SELECT * FROM cases WHERE id = %s", (case_id,)).fetchone()),
        "view": view,
        "freshness": _freshness(conn, case_id, view) if recall else None,
        "selected": selected,
        "path": path,
        "path_text": " → ".join(path),
        "svg": Markup(_svg(nodes, path, selected)),
        "versions": versions,
        "evidence": evidence,
        "selected_node": selected_node,
        "zone": zone,
        "unchanged": bool(selected_node and selected_node.get("action_state") == "unaffected"),
    }


def queue_context(conn, actor: Actor) -> dict[str, Any]:
    ids = list(actor.assigned_case_ids)
    items = []
    rules = []
    if ids:
        for row in conn.execute(
            """
            SELECT ri.id, ri.disposition, ri.owner, a.logical_id, a.version, a.action_state,
                   c.case_ref, c.id AS case_id
            FROM recall_items ri
            JOIN artifacts a ON a.id = ri.artifact_id
            JOIN cases c ON c.id = a.case_id
            WHERE c.id::text = ANY(%s)
            ORDER BY c.case_ref, a.logical_id
            """,
            (ids,),
        ).fetchall():
            items.append(
                {
                    "id": str(row["id"]),
                    "logical_id": row["logical_id"],
                    "version": row["version"],
                    "disposition": row["disposition"],
                    "owner": row["owner"] or "unowned",
                    "action_state": row["action_state"],
                    "status": STATUS_TEXT.get(row["disposition"], row["disposition"]),
                    "case_ref": row["case_ref"],
                    "case_id": str(row["case_id"]),
                    "owned_by_subject": row["owner"] == actor.subject,
                }
            )
        for row in conn.execute(
            """
            SELECT id, rule_key, version, status, template, action, meko_ref
            FROM rules
            ORDER BY rule_key, version
            """
        ).fetchall():
            rules.append(
                {
                    "id": str(row["id"]),
                    "rule_key": row["rule_key"],
                    "version": row["version"],
                    "status": row["status"],
                    "template": row["template"],
                    "action": row["action"],
                    "active": row["status"] == "active" and bool(row["meko_ref"]),
                }
            )
    return {"items": items, "rules": rules}


def _case_public(case) -> dict[str, str]:
    return {
        "id": str(case["id"]),
        "case_ref": case["case_ref"],
        "public_alias": case["public_alias"],
        "revision": str(case["revision"]),
    }


def _empty_view(case_id, conn) -> dict[str, Any]:
    case = conn.execute("SELECT * FROM cases WHERE id = %s", (case_id,)).fetchone()
    return {
        "recall_id": None,
        "state": "none",
        "case_ref": case["case_ref"],
        "public_alias": case["public_alias"],
        "nodes": [],
        "edges": [],
        "counts": {"nodes": 0, "edges": 0},
        "evidence": [],
    }


def _path(edges: list[dict[str, str]], target: str) -> list[str]:
    outgoing: dict[str, list[str]] = defaultdict(list)
    incoming: dict[str, int] = defaultdict(int)
    nodes: set[str] = set()
    for edge in edges:
        outgoing[edge["from"]].append(edge["to"])
        incoming[edge["to"]] += 1
        nodes.add(edge["from"])
        nodes.add(edge["to"])
    if target not in nodes and target:
        return [target]
    starts = [node for node in nodes if incoming[node] == 0] or list(nodes)
    for start in sorted(starts):
        came: dict[str, str | None] = {start: None}
        queue: deque[str] = deque([start])
        while queue:
            node = queue.popleft()
            if node == target:
                chain = []
                cursor: str | None = target
                while cursor is not None:
                    chain.append(cursor)
                    cursor = came[cursor]
                chain.reverse()
                return chain
            for child in outgoing.get(node, []):
                if child not in came:
                    came[child] = node
                    queue.append(child)
    return [target] if target else []


def _versions(conn, case_id, logical_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT version, action_state, review_state, content_json, content_hash, frozen
        FROM artifacts
        WHERE case_id = %s AND logical_id = %s
        ORDER BY version
        """,
        (case_id, logical_id),
    ).fetchall()
    versions = []
    for row in rows:
        content = row["content_json"] or {}
        versions.append(
            {
                "version": row["version"],
                "action_state": row["action_state"],
                "review_state": row["review_state"],
                "status": STATUS_TEXT.get(row["action_state"], row["action_state"]),
                "prose": content.get("prose") or "",
                "content_hash": row["content_hash"],
                "frozen": row["frozen"],
            }
        )
    return versions


def _svg(nodes: list[dict[str, Any]], path: list[str], selected: str) -> str:
    ordered: list[dict[str, Any]] = []
    seen: set[str] = set()
    by_id = {node["id"]: node for node in nodes}
    for node_id in path:
        if node_id in by_id and node_id not in seen:
            ordered.append(by_id[node_id])
            seen.add(node_id)
    for node in nodes:
        if node["id"] not in seen:
            ordered.append(node)
            seen.add(node["id"])
    width = max(240, 150 * max(len(ordered), 1))
    positions = {node["id"]: (24 + index * 150, 48) for index, node in enumerate(ordered)}
    lines = []
    for index, node_id in enumerate(path[:-1]):
        if node_id not in positions or path[index + 1] not in positions:
            continue
        x1, y1 = positions[node_id]
        x2, y2 = positions[path[index + 1]]
        lines.append(f'<line x1="{x1 + 128}" y1="{y1 + 36}" x2="{x2}" y2="{y2 + 36}" class="edge"/>')
    body = []
    for node in ordered:
        x, y = positions[node["id"]]
        on_path = "1" if node["id"] in path else "0"
        current = "1" if node["id"] == selected else "0"
        status = STATUS_TEXT.get(node["status"], node["status"] or "recorded")
        body.append(
            f'<a href="?select={_esc(node["id"])}" data-node="{_esc(node["id"])}" '
            f'data-on-path="{on_path}" data-selected="{current}" tabindex="0">'
            f'<rect x="{x}" y="{y}" width="128" height="72" rx="8" class="node"/>'
            f'<text x="{x + 64}" y="{y + 28}" text-anchor="middle" class="node-label">{_esc(node["id"])}</text>'
            f'<text x="{x + 64}" y="{y + 50}" text-anchor="middle" class="node-status">{_esc(status)}</text>'
            "</a>"
        )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} 180" role="img" '
        'aria-label="Dependency graph. Status text is included on every node.">'
        "<title>Dependency graph</title>"
        + "".join(lines)
        + "".join(body)
        + "</svg>"
    )


def _esc(value: str) -> str:
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _freshness(conn, case_id, view):
    # The case clock advances on every publication. Comparing numbers alone
    # would mark A5 stale even though the recalled fact never reached it.
    # The graph worker freezes exactly the output versions in the recall.
    job = conn.execute(
        """
        SELECT c.revision, j.state, j.payload
        FROM cases c JOIN recalls r ON r.case_id = c.id
        JOIN jobs j ON j.recall_id = r.id AND j.payload ? 'origin_fact_ids'
        WHERE c.id = %s AND r.id = %s
        """, (case_id, view["recall_id"])
    ).fetchone()
    if not job:
        return None
    affected = {r["logical_id"] for r in conn.execute(
        """SELECT a.logical_id FROM recall_items i JOIN artifacts a ON a.id=i.artifact_id
           WHERE i.recall_id=%s""", (view["recall_id"],)
    )}
    agents = {}
    stale = 0
    for node in view["nodes"]:
        if node["kind"] != "artifact" or node["agent"] == "Search":
            continue
        # A3 and A4 share one agent. Preserve both input revisions and make
        # a partial failure visible until every affected output is rebuilt.
        row = agents.setdefault(node["agent"], {"reads": [], "status": "Unaffected"})
        row["reads"].append(f"{node['id']} · r{node['input_revision']}")
        if node["frozen"]:
            row["status"] = "Stale"
            stale += 1
        elif node["id"] in affected and row["status"] != "Stale":
            row["status"] = "Refreshed"
    return dict(revision=job["revision"], agents=agents, stale=stale,
                ready=job["state"] == "queued" and job["payload"]["case_revision"] == job["revision"])

"""Compact synthetic evidence for WorkbenchLM. Never feed summaries into the decision engine."""
from dataclasses import dataclass
from uuid import UUID

from app.core.audit import write_audit
from app.core.hashutil import content_hash, sha256_bytes


@dataclass(frozen=True)
class Summary:
    pack: str
    subject: UUID
    text: str

    @property
    def filename(self):
        kind = {"ct-clinical": "clinical", "ct-learnings": "R1"}[self.pack]
        return f"CareTrace-v7-{kind}-{self.subject}.txt"

    @property
    def digest(self):
        return sha256_bytes(self.text.encode())


def clinical_summary(conn, recall):
    """Only emit the D4 claim when the graph, snapshots and all four replacements agree."""
    run = recall["run_id"]
    proof = conn.execute("""
        SELECT refs FROM audit_events WHERE action='a5_verified' AND outcome='unchanged'
        AND refs->>'run_id'=%s AND refs->>'recall_id'=%s
    """, (str(run), str(recall["id"]))).fetchone()
    if not proof:
        return None
    rows = conn.execute("""
        SELECT a.logical_id, a.version, a.content_hash, a.content_json, i.disposition,
               i.owner, d.input_manifest, d.agent, p.action_state
        FROM recall_items i JOIN artifacts p ON p.id=i.artifact_id
        JOIN artifacts a ON a.predecessor_id=p.id AND a.logical_id=p.logical_id
        JOIN decisions d ON d.id=a.decision_id
        WHERE i.recall_id=%s AND a.case_id=%s AND d.run_id=%s
        AND a.logical_id IN ('A1','A2','A3','A4') ORDER BY a.logical_id
    """, (recall["id"], recall["case_id"], run)).fetchall()
    if [r["logical_id"] for r in rows] != ["A1", "A2", "A3", "A4"]:
        return None
    lines = [f"CareTrace v7 clinical evidence | synthetic run {run}",
             "Trigger: source correction removed F1. Verify the source before relying on it."]
    for n, row in enumerate(rows, 1):
        if row["agent"] not in ("intake", "reconciliation", "call_preparation"):
            return None
        changes = row["input_manifest"].get("substitutions", {})
        parent = "F1" if n == 1 else f"A{n-1}"
        field = "removed_facts" if n == 1 else "replaced_artifacts"
        if parent not in changes.get(field, []) or content_hash(row["content_json"]) != row["content_hash"]:
            return None
        relation = "removed" if n == 1 else "replaced input"
        lines.append(f"A{n}-v{row['version']} | {relation} {parent} | {row['disposition']} | SHA-256 {row['content_hash']}")
        if row["disposition"] == "follow_up_open" and row["owner"] == "reviewer" and row["action_state"] == "delivered":
            lines.append(f"A{n} was already delivered. A human reviewer must follow up.")
    lines.append(f"A5-v{proof['refs']['version']} unchanged. Evidence 1: independent eligibility was outside the impact graph. "
                 "Evidence 2: ID, version and SHA-256 matched before and after recovery.")
    return Summary("ct-clinical", run, "\n".join(lines))


def rule_summary(conn, rule_id):
    """Use only this instance's audit rows, in the order of committed lifecycle stages."""
    rule = conn.execute("SELECT * FROM rules WHERE id=%s AND rule_key='R1' AND version=1 AND status='revoked'",
                        (rule_id,)).fetchone()
    if not rule or not rule["meko_ref"]:
        return None
    events = conn.execute("""
        SELECT action, outcome, min(occurred_at) AS at FROM audit_events
        WHERE refs->>'rule_instance'=%s AND
            (action <> 'rule_rejected' OR refs->>'reason'='revoked')
        GROUP BY action, outcome
    """, (str(rule_id),)).fetchall()
    times = {(r["action"], r["outcome"]): r["at"] for r in events}
    steps = [
        ("rule_approved", "approved", "Approved. Execution disabled."),
        ("rule_activated", "active", "Active after exact read-back. Matching records eligible."),
        ("rule_revoked", "revoked", "Revoked. Execution disabled."),
        ("rule_rejected", "rejected", "Reuse rejected. Cached definition did not run. Zero tasks. Still revoked."),
    ]
    if any((action, outcome) not in times for action, outcome, _ in steps):
        return None
    ordered = [times[a, o] for a, o, _ in steps]
    if ordered != sorted(ordered):
        return None
    lines = [f"CareTrace v7 R1 lifecycle | synthetic instance {rule_id}",
             "Intake T2 requires record_status=stopped AND stop_date=missing. Stopped describes the record only.",
             "Only active authorization and verified memory permit request_date_verification."]
    for i, ((_, _, label), at) in enumerate(zip(steps, ordered), 1):
        lines.append(f"{i}. {at.isoformat()} {label}")
    lines.append("At rejection: rule_authorization_status=revoked. Consult the ledger for current authority.")
    return Summary("ct-learnings", rule["id"], "\n".join(lines))


def submitted(conn, summary):
    return summary is not None and bool(conn.execute("""
        SELECT 1 FROM audit_events WHERE action='summary_upload' AND outcome='submitted'
          AND refs->>'event_key'=%s AND refs->>'pack'=%s
    """, (summary.digest, summary.pack)).fetchone())


def publish_summary(conn, meko, summary):
    """Upload once per digest. A provider failure never reverses a committed decision."""
    if not summary or meko is None or submitted(conn, summary):
        return
    conn.commit()
    try:
        result = meko.knowledge_upload(datapack_id=summary.pack, agent_id="caretrace:evidence",
                                       filename=summary.filename, content=summary.text.encode())
        ok = result.get("content_hash") == summary.digest and result.get("state") not in ("failed", "error")
    except Exception:
        ok = False
    write_audit(conn, actor="caretrace:evidence", action="summary_upload",
                outcome="submitted" if ok else "failed",
                refs={"event_key": summary.digest, "pack": summary.pack})
    conn.commit()

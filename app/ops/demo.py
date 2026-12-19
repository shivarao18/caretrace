"""Fresh demo seed. Existing rows stay. A new run id is inserted beside them."""

from __future__ import annotations

import uuid
from typing import Any

from app.agents.llm import OfflineLLM
from app.context.memory import InMemoryMeko
from app.core.cases import create_case, new_id
from app.core.facts import ingest_source, parse_ts
from app.core.learning import confirm_incident, load_records, propose_rule
from app.core.migrate import apply_migrations
from app.core.recovery import run_recovery
from app.core.scenario import load_scenario, play_scenario

def prepare_fresh(conn, *, fixtures_root, llm=None, meko=None, pause_for_review=False) -> dict[str, Any]:
    apply_migrations(conn)
    before = conn.execute("SELECT COUNT(*) AS n FROM cases").fetchone()["n"]
    run_token = uuid.uuid4()
    scenario = load_scenario(fixtures_root / "d4" / "scenario.json")
    scenario["case_ref"] = f"RC-{run_token.hex[:8]}"
    scenario["public_alias"] = f"alias-{run_token.hex[:6]}"
    scenario["run_key"] = f"demo-{run_token.hex}"
    for event in scenario["events"]:
        if event.get("event_key"):
            event["event_key"] = f"{event['event_key']}-{run_token.hex[:8]}"
    meko = meko or InMemoryMeko()
    played = play_scenario(conn, scenario, llm=llm or OfflineLLM(), meko=meko)
    recall_id = None
    opened = (played["recalls"][-1].get("recall") or {}) if played["recalls"] else {}
    if opened.get("recall_id"):
        recall_id = opened["recall_id"]
        # The report already froze its dependents and queued exactly one graph replay.
        # Pausing here exposes that real intermediate state without inventing stale flags.
        if not pause_for_review:
            run_recovery(conn, llm or OfflineLLM(), recall_id=recall_id, meko=meko)
    _seed_note(conn, played["case_id"])
    records = {record["record"]: record for record in load_records()}
    for key in ("A", "B", "C"):
        record = records[key]
        case = create_case(
            conn,
            case_ref=f"D8-{key}-{new_id().hex[:8]}",
            patient_id=f"P-D8-{key}",
            public_alias=f"alias-demo-{key.lower()}-{new_id().hex[:4]}",
        )
        confirm_incident(
            conn,
            case_id=case["id"],
            template=record["template"],
            status=record["status"],
            stop_date=record["stop_date"],
        )
    rule = propose_rule(conn)
    after = conn.execute("SELECT COUNT(*) AS n FROM cases").fetchone()["n"]
    seeded = {
        "run_id": str(played["run_id"]),
        "case_id": str(played["case_id"]),
        "case_ref": scenario["case_ref"],
        "recall_id": None if recall_id is None else str(recall_id),
        "rule_id": None if rule is None else str(rule["id"]),
        "cases_before": int(before),
        "cases_after": int(after),
        "notice": "Synthetic data only. Not for clinical use.",
    }
    conn.commit()
    return seeded


def _seed_note(conn, case_id) -> None:
    existing = conn.execute(
        "SELECT id FROM sources WHERE case_id = %s AND source_ref = 'NOTE-RESTRICTED'",
        (case_id,),
    ).fetchone()
    if existing:
        return
    case = conn.execute("SELECT patient_id FROM cases WHERE id = %s", (case_id,)).fetchone()
    ingest_source(
        conn,
        case_id=case_id,
        source_ref="NOTE-RESTRICTED",
        reported_subject=case["patient_id"],
        received_at=parse_ts("2026-06-10T09:04:00-04:00"),
        kind="note",
        body_text="Synthetic restricted note SN-77: fictional headache after demo compound CT-NULL. Not for clinical use.",
    )

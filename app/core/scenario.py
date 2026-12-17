"""Play a frozen synthetic scenario. Expected answers stay in separate files."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from app.agents.llm import FIXED_MODEL, OfflineLLM
from app.agents.runtime import run_agent_step
from app.context.broker import AccessBroker
from app.context.memory import InMemoryMeko
from app.core.cases import create_case, get_case
from app.core.facts import ingest_source, parse_ts
from app.core.graph import record_edge
from app.core.publish import publish_draft
from app.core.recall import arrive_cited_report
from app import SYNTHETIC_NOTICE

NS = uuid.UUID("c3a1e6b0-7d24-4f1a-9c55-6e0b1a2d3f40")


def load_scenario(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    data["_dir"] = str(path.parent)
    return data


def play_scenario(
    conn,
    scenario: dict[str, Any],
    *,
    llm=None,
    meko=None,
) -> dict[str, Any]:
    llm = llm or OfflineLLM()
    meko = meko or InMemoryMeko()
    broker = AccessBroker(meko, conn)
    case = create_case(
        conn,
        case_ref=scenario["case_ref"],
        patient_id=scenario["patient_id"],
        public_alias=scenario["public_alias"],
    )
    run_id = uuid.uuid5(NS, scenario["run_key"])
    context: dict[str, Any] = {
        "case_id": case["id"],
        "run_id": run_id,
        "facts": {},
        "artifacts": {},
        "sources": {},
        "recalls": [],
        "meko": meko,
        "llm": llm,
    }
    base = Path(scenario["_dir"])
    for event in scenario["events"]:
        kind = event["type"]
        at = parse_ts(event["at"])
        if kind == "ingest_source":
            body = event.get("body_text")
            if event.get("body_file"):
                body = (base / event["body_file"]).read_text(encoding="utf-8")
            result = ingest_source(
                conn,
                case_id=case["id"],
                source_ref=event["source_ref"],
                reported_subject=event["reported_subject"],
                received_at=at,
                kind=event["kind"],
                body_text=body or "",
                facts=event.get("facts") or [],
                body_json=event.get("body_json") or {},
            )
            context["sources"][event["source_ref"]] = result["source_id"]
            for fact in result["facts"]:
                context["facts"][fact["fact_key"]] = fact
        elif kind == "agent":
            published = run_agent_step(
                conn,
                broker=broker,
                llm=llm,
                case_id=case["id"],
                run_id=run_id,
                agent=event["agent"],
                logical_id=event["logical_id"],
                action_state=event["action_state"],
                attempt_key=event.get("attempt_key") or event["logical_id"],
                fact_keys=list(event.get("fact_keys") or []),
                artifact_logical_ids=list(event.get("artifact_logical_ids") or []),
                input_relation=event.get("input_relation") or "supplied",
                at=at,
            )
            if published:
                context["artifacts"][event["logical_id"]] = published
        elif kind == "arrive_report":
            result = arrive_cited_report(
                conn,
                case_id=case["id"],
                run_id=run_id,
                source_ref=event["source_ref"],
                reported_subject=event["reported_subject"],
                received_at=at,
                kind=event.get("kind") or "report",
                body_text=_body(base, event),
                event_key=event["event_key"],
                body_json=event.get("body_json") or {},
            )
            context["recalls"].append(result)
        elif kind == "decoy_retrieved":
            context["artifacts"][event["logical_id"]] = _decoy(
                conn,
                case_id=case["id"],
                run_id=run_id,
                fact_id=context["facts"][event["from_fact"]]["origin_id"],
                logical_id=event["logical_id"],
                at=at,
            )
        else:
            raise ValueError(f"unknown event type {kind}")
    conn.commit()
    return context


def _body(base: Path, event: dict[str, Any]) -> str:
    if event.get("body_file"):
        return (base / event["body_file"]).read_text(encoding="utf-8")
    return event.get("body_text") or ""


def _decoy(conn, *, case_id, run_id, fact_id, logical_id: str, at) -> dict[str, Any]:
    case = get_case(conn, case_id)
    published = publish_draft(
        conn,
        case_id=case_id,
        run_id=run_id,
        agent="search",
        attempt_key=logical_id,
        expected_revision=int(case["revision"]),
        logical_id=logical_id,
        action_state="draft",
        content={
            "prose": "Search hit not supplied to the model.",
            "fields": {},
            "citations": [],
            "notice": SYNTHETIC_NOTICE,
        },
        manifest={"facts": [], "artifacts": [], "source_refs": [], "decoy": True, "decoding": {"temperature": 0, "top_p": 1}},
        model=FIXED_MODEL,
        prompt_hash="decoy",
        created_at=at,
    )
    record_edge(
        conn,
        case_id=case_id,
        run_id=run_id,
        parent_type="fact",
        parent_id=fact_id,
        child_type="artifact",
        child_id=published["artifact_id"],
        relation="retrieved",
    )
    return published

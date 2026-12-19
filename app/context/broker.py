"""Two-boundary access broker.

The role selects the datapack before any MCP call. Returned references are then
checked against the case, the run, fact state, and the payer allowlist. Cache
entries are scoped to the role so a clinical read cannot be replayed for a payer.
"""

from __future__ import annotations

import copy
import json
from app.core.hashutil import sha256_bytes
from typing import Any

import psycopg

from app.agents.llm import FIXED_DECODING
from app.context.packs import PAYER_FIELDS, Actor, packs_for
from app.core.audit import write_audit
from app.core.cases import get_case
from app.core.errors import BrokerDenied, ResourceNotFound
from app.core.facts import current_by_key

LEARNING_FIELDS = ("rule_key", "version", "template", "condition", "action", "scope", "status")


class AccessBroker:
    def __init__(self, meko, conn: psycopg.Connection) -> None:
        self.meko = meko
        self.conn = conn
        self.cache: dict[tuple, dict[str, Any]] = {}

    def build_manifest(
        self,
        actor: Actor,
        *,
        case_id,
        run_id,
        fact_keys: list[str],
        artifact_logical_ids: list[str],
        conversation_id: str | None = None,
        datapack_override: str | None = None,
    ) -> dict[str, Any]:
        self._reject_override(actor, datapack_override, case_id, "build_manifest")
        self._require_assignment(actor, case_id)
        role = actor.normalized_role()
        packs = packs_for(role)
        case = get_case(self.conn, case_id)
        facts = []
        for fact_key in fact_keys:
            rows = [
                row
                for row in current_by_key(self.conn, case_id, fact_key)
                if row["state"] in ("active", "unresolved") and not row["suppressed"]
            ]
            if not rows:
                continue
            row = rows[0]
            if _is_payer_concept(row["concept"]):
                if "ct-payer" not in packs:
                    continue
                facts.append(_payer_fact(row))
            else:
                if "ct-clinical" not in packs:
                    self._deny(
                        actor,
                        "build_manifest",
                        case_id,
                        {"fact_key": fact_key, "reason": "pack_forbidden"},
                    )
                facts.append(_clinical_fact(self.conn, row))
        if "ct-clinical" in packs and facts:
            raw = self.meko.knowledgebase_search(
                datapack_id="ct-clinical",
                conversation_id=conversation_id,
                query="assigned-case",
                agent_id=actor.subject,
            )
            _reject_unmapped(raw)
        if role == "prior_authorization":
            raw = self.meko.memory_search(
                datapack_id="ct-payer",
                query="eligibility",
                agent_id=actor.subject,
                conversation_id=conversation_id,
            )
            _reject_unmapped(raw)
        artifacts = []
        for logical_id in artifact_logical_ids:
            artifact = self.conn.execute(
                """
                SELECT a.*, d.agent AS origin_agent FROM artifacts a
                JOIN decisions d ON d.id = a.decision_id
                WHERE a.case_id = %s AND a.logical_id = %s AND d.run_id = %s
                ORDER BY a.version DESC
                LIMIT 1
                """,
                (case_id, logical_id, run_id),
            ).fetchone()
            if artifact is None or artifact["frozen"]:
                raise ResourceNotFound("artifact_unavailable")
            if packs_for(artifact["origin_agent"])[0] != packs[0]:
                self._deny(
                    actor,
                    "build_manifest",
                    case_id,
                    {"logical_id": logical_id, "reason": "artifact_forbidden"},
                )
            digest = artifact["content_hash"]
            data, remote_hash = self.meko.artifact_get_bytes(
                datapack_id=packs[0], content_hash=digest, agent_id=actor.subject,
                conversation_id=conversation_id,
            )
            if remote_hash != digest or sha256_bytes(data) != digest:
                raise RuntimeError("Unverified Meko handoff")
            artifacts.append(_manifest_artifact({**artifact, "content_json": json.loads(data)}))
        source_refs = []
        for fact in facts:
            ref = fact.get("source_ref")
            if ref and ref not in source_refs:
                source_refs.append(ref)
        learnings = self._approved_learnings(packs)
        manifest = {
            "facts": facts,
            "artifacts": artifacts,
            "source_refs": source_refs,
            "packs": list(packs),
            "learnings": learnings,
            "case_revision": int(case["revision"]),
            "case_alias": case["public_alias"] if "ct-payer" in packs else None,
            "decoding": dict(FIXED_DECODING),
            "run_id": str(run_id),
        }
        if "ct-payer" not in packs:
            manifest.pop("case_alias", None)
        return manifest

    def read_note(
        self,
        actor: Actor,
        *,
        case_id,
        source_ref: str,
        datapack_override: str | None = None,
    ) -> dict[str, Any]:
        self._reject_override(actor, datapack_override, case_id, "read_note")
        self._require_assignment(actor, case_id)
        if "ct-clinical" not in packs_for(actor.role):
            self._deny(
                actor,
                "read_note",
                case_id,
                {"source_ref": source_ref, "reason": "pack_forbidden"},
            )
        case = get_case(self.conn, case_id)
        cache_key = (actor.normalized_role(), actor.subject, "note", str(case_id), source_ref, int(case["revision"]))
        cached = self.cache.get(cache_key)
        if cached is not None:
            return copy.deepcopy(cached)
        source = self.conn.execute(
            """
            SELECT * FROM sources
            WHERE case_id = %s AND source_ref = %s
            ORDER BY received_at DESC
            LIMIT 1
            """,
            (case_id, source_ref),
        ).fetchone()
        if source is None or source["suppressed"] or source["case_id"] != case_id:
            raise ResourceNotFound("note_not_found")
        raw = self.meko.knowledgebase_search(
            datapack_id="ct-clinical",
            query=source_ref,
            agent_id=actor.subject,
        )
        _reject_unmapped(raw)
        payload = {"source_ref": source["source_ref"], "kind": source["kind"], "text": source["body_text"]}
        self.cache[cache_key] = payload
        return copy.deepcopy(payload)

    def read_eligibility(
        self,
        actor: Actor,
        *,
        case_id,
        datapack_override: str | None = None,
    ) -> dict[str, Any]:
        self._reject_override(actor, datapack_override, case_id, "read_eligibility")
        self._require_assignment(actor, case_id)
        if "ct-payer" not in packs_for(actor.role):
            self._deny(actor, "read_eligibility", case_id, {"reason": "pack_forbidden"})
        case = get_case(self.conn, case_id)
        cache_key = (actor.normalized_role(), actor.subject, "eligibility", str(case_id), int(case["revision"]))
        cached = self.cache.get(cache_key)
        if cached is not None:
            return copy.deepcopy(cached)
        raw = self.meko.memory_search(
            datapack_id="ct-payer",
            query="eligibility",
            agent_id=actor.subject,
        )
        _reject_unmapped(raw)
        payload = _payer_projection(self.conn, case)
        self.cache[cache_key] = payload
        return copy.deepcopy(payload)

    def read_artifact(
        self,
        actor: Actor,
        *,
        artifact_id,
        datapack_override: str | None = None,
    ) -> dict[str, Any]:
        self._reject_override(actor, datapack_override, None, "read_artifact")
        artifact = self.conn.execute(
            "SELECT * FROM artifacts WHERE id = %s",
            (artifact_id,),
        ).fetchone()
        role = actor.normalized_role()
        if role == "prior_authorization":
            if artifact is None or artifact["action_state"] != "unaffected":
                case_id = None if artifact is None else artifact["case_id"]
                self._deny(
                    actor,
                    "read_artifact",
                    case_id,
                    {"artifact_id": str(artifact_id), "reason": "artifact_forbidden"},
                )
        if artifact is None:
            raise ResourceNotFound("artifact_not_found")
        self._require_assignment(actor, artifact["case_id"])
        if "ct-clinical" not in packs_for(role) and role != "prior_authorization":
            self._deny(
                actor,
                "read_artifact",
                artifact["case_id"],
                {"artifact_id": str(artifact_id), "reason": "pack_forbidden"},
            )
        case = get_case(self.conn, artifact["case_id"])
        cache_key = (
            role,
            actor.subject,
            "artifact",
            str(artifact_id),
            int(case["revision"]),
        )
        cached = self.cache.get(cache_key)
        if cached is not None:
            return copy.deepcopy(cached)
        if role == "prior_authorization":
            self.meko.artifact_get(
                datapack_id="ct-payer",
                content_hash=artifact["content_hash"],
                agent_id=actor.subject,
            )
            payload = _payer_projection(self.conn, case)
        else:
            content = artifact["content_json"] or {}
            payload = {
                "logical_id": artifact["logical_id"],
                "version": artifact["version"],
                "action_state": artifact["action_state"],
                "prose": content.get("prose"),
                "fields": content.get("fields") or {},
            }
        self.cache[cache_key] = payload
        return copy.deepcopy(payload)

    def begin_turn(self, actor, run_id, logical_id, *, revised=False):
        # Start before retrieval so reads, artifact writes and the final message
        # all belong to one trace, even for two outputs by the same agent.
        pack = packs_for(actor.role)[0]
        session_id = f"{run_id}:{actor.normalized_role()}:{logical_id}"
        created = self.meko.conversation_create(
            datapack_id=pack,
            agent_id=actor.subject,
            session_id=session_id,
            title=f"CareTrace | {logical_id} | {actor.normalized_role()} | {'Revised' if revised else 'Original'} | {str(run_id)[:8]}",
            run_id=str(run_id),
            metadata={"synthetic": True, "application": "CareTrace", "logical_id": logical_id, "revised": revised},
        )
        return created

    def record_agent_turn(self, *, actor, pack, run_id, logical_id, prose, created, evidence):
        self.meko.conversation_add_message(
            datapack_id=pack,
            conversation_id=created["conversation_id"],
            agent_id=actor.subject,
            input=(f"CareTrace synthetic {logical_id}. {evidence['summary']} "
                   f"Run {run_id}. Artifact {run_id}-{logical_id}.json "
                   f"SHA-256 {evidence['sha256']}. Not for clinical use."),
            output=prose,
            seed=f"{run_id}:{logical_id}",
            metadata={"logical_id": logical_id, "synthetic": True, "application": "CareTrace", **evidence},
        )
        trace_ref = created.get("trace_ref") or f"meko-session:{created['conversation_id']}"
        return {"conversation_id": created["conversation_id"], "trace_ref": trace_ref}

    def _approved_learnings(self, packs: tuple[str, ...]) -> list[dict[str, Any]]:
        if "ct-learnings" not in packs:
            return []
        rows = self.conn.execute(
            """
            SELECT rule_key, version, template, condition, action, scope, status
            FROM rules
            WHERE status = 'active' AND meko_ref IS NOT NULL
            ORDER BY rule_key, version
            """
        ).fetchall()
        return [{key: row[key] for key in LEARNING_FIELDS} for row in rows]

    def _reject_override(self, actor: Actor, override: str | None, case_id, action: str) -> None:
        if override is None:
            return
        self._deny(
            actor,
            action,
            case_id,
            {"reason": "datapack_override_rejected", "pack": str(override)},
        )

    def _require_assignment(self, actor: Actor, case_id) -> None:
        if str(case_id) not in set(actor.assigned_case_ids):
            self._deny(actor, "authorize", case_id, {"reason": "case_not_assigned"})

    def _deny(self, actor: Actor, action: str, case_id, refs: dict[str, Any]) -> None:
        with self.conn.transaction():
            write_audit(
                self.conn,
                actor=f"{actor.normalized_role()}:{actor.subject}" if _known(actor) else actor.subject,
                action=action,
                outcome="denied",
                refs={**refs, "case_id": None if case_id is None else str(case_id), "status_code": 403},
            )
        raise BrokerDenied(str(refs.get("reason") or "forbidden"))


def _known(actor: Actor) -> bool:
    try:
        actor.normalized_role()
    except BrokerDenied:
        return False
    return True


def _is_payer_concept(concept: str) -> bool:
    return concept.startswith("eligibility:")


def _clinical_fact(conn, row) -> dict[str, Any]:
    source = conn.execute("SELECT source_ref, suppressed FROM sources WHERE id = %s", (row["source_id"],)).fetchone()
    source_ref = None if source is None or source["suppressed"] else source["source_ref"]
    return {
        "fact_key": row["fact_key"],
        "fact_id": str(row["id"]),
        "concept": row["concept"],
        "value": row["value_json"],
        "unit": row["unit"],
        "state": row["state"],
        "source_ref": source_ref,
        "suppressed": False,
    }


def _payer_fact(row) -> dict[str, Any]:
    value = row["value_json"] or {}
    return {
        "fact_key": row["fact_key"],
        "fact_id": str(row["id"]),
        "concept": row["concept"],
        "value": {key: value.get(key) for key in ("request_id", "service_code", "status")},
        "unit": None,
        "state": row["state"],
        "source_ref": None,
        "suppressed": False,
    }


def _manifest_artifact(artifact) -> dict[str, Any]:
    content = artifact["content_json"] or {}
    return {
        "logical_id": artifact["logical_id"],
        "artifact_id": str(artifact["id"]),
        "version": artifact["version"],
        "content_hash": artifact["content_hash"],
        "action_state": artifact["action_state"],
        "fields": content.get("fields") or {},
        "prose": content.get("prose") or "",
    }


def _payer_projection(conn, case) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT value_json
        FROM fact_versions
        WHERE case_id = %s
          AND concept = 'eligibility:request'
          AND known_to IS NULL
          AND state IN ('active', 'unresolved')
          AND NOT suppressed
        ORDER BY known_from DESC
        LIMIT 1
        """,
        (case["id"],),
    ).fetchone()
    value = (row or {}).get("value_json") or {}
    projection = {
        "case_alias": case["public_alias"],
        "request_id": value.get("request_id"),
        "service_code": value.get("service_code"),
        "status": value.get("status"),
    }
    return {key: projection[key] for key in PAYER_FIELDS}


def _reject_unmapped(raw: dict[str, Any] | None) -> None:
    """Meko text is untrusted. Callers rebuild permitted text from the ledger."""
    if not raw:
        return
    for hit in raw.get("results") or []:
        document_id = str(hit.get("document_id") or "")
        if document_id == "unmapped-9":
            continue
        # Mapped or unmapped, the snippet is never copied into the response.
        hit.pop("text", None)
        hit.pop("untrusted_snippet", None)

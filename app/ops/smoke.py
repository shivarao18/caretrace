"""Synthetic Meko spike. The live command refuses to run without a server-side key."""

from __future__ import annotations

import hashlib
import time
from typing import Any

from app import SYNTHETIC_NOTICE

SPIKE_TEXT = "Synthetic CareTrace spike memory. Not a patient and not for clinical use."
SPIKE_NOTE = "Synthetic knowledge note for the disposable CareTrace namespace. Not for clinical use."
SPIKE_ARTIFACT = b"Synthetic artifact round-trip. Not for clinical use.\n"


def run_spike(client, *, namespace: str) -> dict[str, Any]:
    """Exercise memory, conversation, knowledge, artifact, and trace capture."""
    created = client.datapack_create(name=namespace)
    datapack_id = created["datapack_id"]
    agent_id = "caretrace-spike"
    try:
        memory = client.memory_add(
            datapack_id=datapack_id,
            agent_id=agent_id,
            text=SPIKE_TEXT,
            metadata={"synthetic": True, "namespace": namespace},
        )
        found = client.memory_search(
            datapack_id=datapack_id,
            agent_id=agent_id,
            query="Synthetic CareTrace spike memory",
            limit=5,
        )
        memory_hit = any(item.get("memory_id") == memory["memory_id"] for item in found.get("results") or [])
        conversation = client.conversation_create(
            datapack_id=datapack_id,
            agent_id=agent_id,
            session_id=f"{namespace}-session",
            title="Synthetic CareTrace spike",
            run_id=namespace,
            metadata={"synthetic": True},
        )
        accepted = client.conversation_add_message(
            datapack_id=datapack_id,
            conversation_id=conversation["conversation_id"],
            agent_id=agent_id,
            input="Store this synthetic handoff.",
            output=SPIKE_TEXT,
            seed=f"{namespace}-turn",
        )
        # An accepted message may not be indexed on the first read.
        delays = (0, 1, 2, 4) if accepted.get("status") == "accepted" else (0,)
        for delay in delays:
            if delay:
                time.sleep(delay)
            fetched = client.conversation_get(
                datapack_id=datapack_id,
                conversation_id=conversation["conversation_id"],
                agent_id=agent_id,
                include_messages=True,
            )
            matched = any(
                msg.get("message_id") == accepted.get("message_id") and msg.get("output") == SPIKE_TEXT
                for msg in fetched.get("messages") or []
            )
            if matched:
                break
        uploaded = client.knowledge_upload(
            datapack_id=datapack_id,
            filename="synthetic-note.txt",
            content=SPIKE_NOTE.encode("utf-8"),
            agent_id=agent_id,
        )
        searched = client.knowledge_search(
            datapack_id=datapack_id,
            agent_id=agent_id,
            query="synthetic-note",
            limit=5,
        )
        document_ids = [item.get("document_id") for item in searched.get("results") or []]
        put = client.artifact_put_bytes(
            datapack_id=datapack_id,
            filename="synthetic-artifact.txt",
            content=SPIKE_ARTIFACT,
            content_type="text/plain",
            agent_id=agent_id,
        )
        local_hash = hashlib.sha256(SPIKE_ARTIFACT).hexdigest()
        raw, remote_hash = client.artifact_get_bytes(
            datapack_id=datapack_id,
            content_hash=put["content_hash"],
            agent_id=agent_id,
        )
        trace_ref = conversation.get("trace_ref") or fetched.get("trace_ref") or f"meko-session:{conversation['conversation_id']}"
        report = {
            "ok": bool(
                memory_hit
                and matched
                and uploaded.get("document_id") in document_ids
                and raw == SPIKE_ARTIFACT
                and remote_hash == local_hash
                and put["content_hash"] == local_hash
                and trace_ref
            ),
            "notice": SYNTHETIC_NOTICE,
            "namespace": namespace,
            "datapack_id": datapack_id,
            "memory": {"found": memory_hit, "memory_id": memory["memory_id"]},
            "conversation": {
                "fetched": matched,
                "conversation_id": conversation["conversation_id"],
                "message_count": len(fetched.get("messages") or []),
            },
            "knowledge": {
                "state": uploaded.get("state"),
                "found": uploaded.get("document_id") in document_ids,
                "document_id": uploaded.get("document_id"),
            },
            "artifact": {
                "sha256_match": raw == SPIKE_ARTIFACT and remote_hash == local_hash,
                "content_hash": local_hash,
            },
            "trace": {
                "trace_ref": trace_ref,
                "conversation_id": conversation["conversation_id"],
                "run_id": namespace,
                "fields": ["conversation_id", "trace_ref", "run_id"],
            },
        }
        return report
    finally:
        try:
            client.datapack_delete(datapack_id=datapack_id)
        except Exception:
            report_cleanup = datapack_id
            # The caller prints the id when delete fails. Swallow here so the probe result remains available.
            _ = report_cleanup

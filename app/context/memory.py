"""In-memory Meko double, and the factory for the configured live client."""

from __future__ import annotations

import base64
import hashlib
import uuid
from typing import Any

from app.config import Settings, get_settings


class InMemoryMeko:
    """Offline stand-in for MCP tool calls. Every call is recorded for isolation tests."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.memories: list[dict[str, Any]] = []
        self.conversations: dict[str, dict[str, Any]] = {}
        self.documents: dict[str, dict[str, Any]] = {}
        self.artifacts: dict[tuple[str, str], dict[str, Any]] = {}
        self.datapacks: dict[str, dict[str, Any]] = {}
        self._pending: dict[str, dict[str, Any]] = {}

    def clinical_calls(self) -> list[dict[str, Any]]:
        return [call for call in self.calls if call.get("datapack_id") in {"ct-clinical", "ct-learnings"}]

    def datapack_create(self, *, name: str, **kwargs: Any) -> dict[str, Any]:
        self._record("datapack_create", {"name": name, **kwargs})
        datapack_id = str(uuid.uuid4())
        self.datapacks[datapack_id] = {"datapack_id": datapack_id, "name": name}
        return {"datapack_id": datapack_id, "name": name}

    def datapack_delete(self, *, datapack_id: str, **kwargs: Any) -> dict[str, Any]:
        self._record("datapack_delete", {"datapack_id": datapack_id, **kwargs})
        self.datapacks.pop(datapack_id, None)
        return {"datapack_id": datapack_id, "stage": "queued"}

    def memory_add(self, **kwargs: Any) -> dict[str, Any]:
        self._record("memory_add", kwargs)
        memory_id = str(uuid.uuid4())
        self.memories.append({**kwargs, "memory_id": memory_id})
        return {"memory_id": memory_id, "datapack_id": kwargs.get("datapack_id")}

    def memory_search(self, **kwargs: Any) -> dict[str, Any]:
        self._record("memory_search", kwargs)
        query = str(kwargs.get("query") or "").lower()
        datapack_id = kwargs.get("datapack_id")
        hits = []
        for memory in self.memories:
            if memory.get("datapack_id") != datapack_id:
                continue
            if query and query not in str(memory.get("text") or "").lower():
                continue
            hits.append({"memory_id": memory["memory_id"], "text": memory.get("text"), "score": 1})
        return {"results": hits, "untrusted_snippet": "meko-poison-snippet"}

    def conversation_create(self, **kwargs: Any) -> dict[str, Any]:
        self._record("conversation_create", kwargs)
        session_id = kwargs.get("session_id")
        datapack_id = kwargs.get("datapack_id")
        for existing in self.conversations.values():
            if existing.get("session_id") == session_id and existing.get("datapack_id") == datapack_id:
                return {
                    "conversation_id": existing["conversation_id"],
                    "reconnected": True,
                    "trace_ref": existing["trace_ref"],
                }
        conversation_id = str(uuid.uuid4())
        trace_ref = f"meko-session:{conversation_id}"
        self.conversations[conversation_id] = {
            **kwargs,
            "conversation_id": conversation_id,
            "trace_ref": trace_ref,
            "messages": [],
        }
        return {"conversation_id": conversation_id, "trace_ref": trace_ref, "reconnected": False}

    def conversation_add_message(self, **kwargs: Any) -> dict[str, Any]:
        self._record("conversation_add_message", kwargs)
        conversation = self.conversations[kwargs["conversation_id"]]
        if kwargs.get("agent_id") and conversation.get("agent_id") not in (None, kwargs.get("agent_id")):
            raise PermissionError("agent does not own the conversation")
        seed = kwargs.get("seed")
        if seed:
            for message in conversation["messages"]:
                if message.get("seed") == seed:
                    return {"message_id": message["message_id"], "conversation_id": conversation["conversation_id"]}
        message_id = str(seed or uuid.uuid4())
        conversation["messages"].append({**kwargs, "message_id": message_id})
        return {"message_id": message_id, "conversation_id": conversation["conversation_id"]}

    def conversation_get(self, **kwargs: Any) -> dict[str, Any]:
        self._record("conversation_get", kwargs)
        conversation = self.conversations[kwargs["conversation_id"]]
        if kwargs.get("agent_id") and conversation.get("agent_id") not in (None, kwargs["agent_id"]):
            raise PermissionError("agent does not own the conversation")
        messages = conversation["messages"] if kwargs.get("include_messages", True) else []
        return {
            "conversation_id": conversation["conversation_id"],
            "trace_ref": conversation["trace_ref"],
            "run_id": conversation.get("run_id"),
            "agent_id": conversation.get("agent_id"),
            "messages": messages,
            "metadata": conversation.get("metadata") or {},
        }

    def knowledge_upload(self, *, datapack_id: str, filename: str, content: bytes, agent_id: str, **kwargs: Any) -> dict[str, Any]:
        digest = hashlib.sha256(content).hexdigest()
        created = self.knowledgebase_upload_document(
            datapack_id=datapack_id,
            filename=filename,
            size=len(content),
            content_hash=digest,
            content_head_base64=base64.b64encode(content[:3072]).decode("ascii"),
            agent_id=agent_id,
        )
        if not created.get("already_uploaded"):
            self.accept_upload(created["key"], content)
        status = self.knowledgebase_document_status(datapack_id=datapack_id, document_key=created["key"])
        return {
            "document_id": status["document_id"],
            "content_hash": digest,
            "state": status["state"],
            "filename": filename,
        }

    def knowledgebase_upload_document(self, **kwargs: Any) -> dict[str, Any]:
        self._record("knowledgebase_upload_document", kwargs)
        digest = kwargs.get("content_hash")
        for document in self.documents.values():
            if document["datapack_id"] == kwargs.get("datapack_id") and document["content_hash"] == digest:
                return {"already_uploaded": True, "document_id": document["document_id"], "key": document["key"]}
        key = f"upload-{uuid.uuid4()}"
        self._pending[key] = {**kwargs, "key": key}
        return {
            "already_uploaded": False,
            "key": key,
            "upload_url": f"https://uploads.test/{key}",
            "document_id": key,
        }

    def accept_upload(self, key: str, content: bytes) -> None:
        pending = self._pending.pop(key)
        document_id = pending.get("document_id") or key
        self.documents[document_id] = {
            "document_id": document_id,
            "key": key,
            "datapack_id": pending.get("datapack_id"),
            "filename": pending.get("filename"),
            "content_hash": hashlib.sha256(content).hexdigest(),
            "text": content.decode("utf-8"),
            "state": "completed",
        }

    def knowledgebase_document_status(self, **kwargs: Any) -> dict[str, Any]:
        self._record("knowledgebase_document_status", kwargs)
        key = kwargs["document_key"]
        for document in self.documents.values():
            if document["key"] == key:
                return {"state": "completed", "document_id": document["document_id"], "key": key}
        if key in self._pending:
            return {"state": "awaiting_upload", "key": key}
        return {"state": "failed", "key": key}

    def knowledge_search(self, **kwargs: Any) -> dict[str, Any]:
        return self.knowledgebase_search(**kwargs)

    def knowledgebase_search(self, **kwargs: Any) -> dict[str, Any]:
        self._record("knowledgebase_search", kwargs)
        query = str(kwargs.get("query") or "").lower()
        datapack_id = kwargs.get("datapack_id")
        hits = []
        for document in self.documents.values():
            if document["datapack_id"] != datapack_id:
                continue
            haystack = f"{document['filename']}\n{document['text']}".lower()
            if query and query not in haystack:
                continue
            hits.append(
                {
                    "document_id": document["document_id"],
                    "source_ref": document["filename"],
                    "text": "meko-poison-snippet",
                }
            )
        if not hits:
            hits.append({"document_id": "unmapped-9", "text": "meko-poison-snippet"})
        return {"results": hits}

    def artifact_put_bytes(
        self,
        *,
        datapack_id: str,
        filename: str,
        content: bytes,
        content_type: str = "text/plain",
        agent_id: str,
        **kwargs: Any,
    ) -> dict[str, Any]:
        encoded = base64.b64encode(content).decode("ascii")
        return self.artifact_put(
            datapack_id=datapack_id,
            filename=filename,
            content_base64=encoded,
            content_type=content_type,
            agent_id=agent_id,
            **kwargs,
        )

    def artifact_put(self, **kwargs: Any) -> dict[str, Any]:
        self._record("artifact_put", {key: value for key, value in kwargs.items() if key != "content_base64"})
        raw = base64.b64decode(kwargs["content_base64"])
        digest = hashlib.sha256(raw).hexdigest()
        self.artifacts[(kwargs["datapack_id"], digest)] = {
            "content": raw,
            "filename": kwargs.get("filename"),
            "content_type": kwargs.get("content_type"),
        }
        return {"content_hash": digest, "size_bytes": len(raw), "stored_in": "db", "filename": kwargs.get("filename")}

    def artifact_get_bytes(self, *, datapack_id: str, content_hash: str, agent_id: str, **kwargs: Any) -> tuple[bytes, str]:
        payload = self.artifact_get(
            datapack_id=datapack_id,
            content_hash=content_hash,
            agent_id=agent_id,
            **kwargs,
        )
        raw = base64.b64decode(payload["content_base64"])
        return raw, payload["content_hash"]

    def artifact_get(self, **kwargs: Any) -> dict[str, Any]:
        self._record("artifact_get", kwargs)
        stored = self.artifacts[(kwargs["datapack_id"], kwargs["content_hash"])]
        return {
            "content_hash": kwargs["content_hash"],
            "content_base64": base64.b64encode(stored["content"]).decode("ascii"),
            "stored_in": "db",
            "filename": stored["filename"],
            "untrusted_snippet": "meko-poison-snippet",
        }

    def _record(self, tool: str, arguments: dict[str, Any]) -> None:
        safe = {}
        for key, value in arguments.items():
            if key in {"content_base64", "content_head_base64"}:
                safe[key] = f"<{len(value)} chars>"
            else:
                safe[key] = value
        self.calls.append(
            {
                "tool": tool,
                "arguments": safe,
                "datapack_id": arguments.get("datapack_id"),
            }
        )


def build_meko(settings: Settings | None = None):
    """Return the live Meko HTTP client. The key is required and is not logged."""
    settings = settings or get_settings()
    if not settings.meko_api_key:
        raise RuntimeError(
            "MEKO_API_KEY is not configured. Set it in the environment or .env before a live run."
        )
    from app.context.http import MekoHttpClient

    return MekoHttpClient(
        mcp_url=settings.meko_mcp_url,
        rest_url=settings.meko_rest_url,
        api_key=settings.meko_api_key,
        pack_ids=settings.pack_ids(),
    )

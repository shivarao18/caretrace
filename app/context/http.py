"""Meko MCP and REST client. Authorization headers are never copied into errors."""

from __future__ import annotations

import base64
import hashlib
import json
import uuid
from typing import Any

import httpx

from app import __version__

USER_AGENT = f"caretrace/{__version__}"


class MekoClientError(Exception):
    pass


class MekoHttpClient:
    def __init__(
        self,
        *,
        mcp_url: str,
        rest_url: str,
        api_key: str,
        http: httpx.Client | None = None,
        pack_ids: dict[str, str] | None = None,
    ) -> None:
        if not api_key:
            raise MekoClientError("Meko API key is not configured")
        self._mcp_url = mcp_url
        self._rest_url = rest_url.rstrip("/")
        self._api_key = api_key
        self._http = http or httpx.Client(timeout=30.0)
        self._session_id: str | None = None
        self._rpc_id = 1
        self._standalone = {}
        self._pack_ids = pack_ids

    @property
    def tool_calls(self) -> int:
        return self._rpc_id - 1

    def close(self) -> None:
        self._http.close()

    def health(self) -> int:
        response = self._http.get(f"{self._rest_url}/health", headers={"User-Agent": USER_AGENT})
        return response.status_code

    def datapack_create(self, *, name: str, **kwargs: Any) -> dict[str, Any]:
        return self.call_tool("datapack_create", {"name": name})

    def datapack_delete(self, *, datapack_id: str, **kwargs: Any) -> dict[str, Any]:
        return self.call_tool("datapack_delete", {"datapack_id": datapack_id})

    def memory_add(self, **kwargs: Any) -> dict[str, Any]:
        return self.call_tool("memory_add", kwargs)

    def memory_search(self, **kwargs: Any) -> dict[str, Any]:
        return self.call_tool("memory_search", kwargs)

    def conversation_create(self, **kwargs: Any) -> dict[str, Any]:
        return self.call_tool("conversation_create", kwargs)

    def conversation_add_message(self, **kwargs: Any) -> dict[str, Any]:
        return self.call_tool("conversation_add_message", kwargs)

    def conversation_get(self, **kwargs: Any) -> dict[str, Any]:
        return self.call_tool("conversation_get", kwargs)

    def knowledgebase_search(self, **kwargs: Any) -> dict[str, Any]:
        return self.call_tool("knowledgebase_search", kwargs)

    def knowledge_search(self, **kwargs: Any) -> dict[str, Any]:
        return self.knowledgebase_search(**kwargs)

    def knowledgebase_upload_document(self, **kwargs: Any) -> dict[str, Any]:
        return self.call_tool("knowledgebase_upload_document", kwargs)

    def knowledgebase_document_status(self, **kwargs: Any) -> dict[str, Any]:
        return self.call_tool("knowledgebase_document_status", kwargs)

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
            upload_url = created.get("url") or created.get("upload_url")
            if not upload_url or not upload_url.startswith("https://"):
                raise MekoClientError("Expected an HTTPS upload URL")
            fields = created.get("fields")
            try:
                if fields:
                    # S3 requires the ordered policy fields before the file.
                    put = self._http.post(upload_url, data=fields,
                                          files={"file": (filename, content, "text/plain")})
                else:
                    put = self._http.post(upload_url, content=content,
                                          headers={"Content-Type": "text/plain; charset=utf-8"})
            except httpx.HTTPError:
                raise MekoClientError("Knowledge upload transport error") from None
            if put.status_code >= 400:
                raise MekoClientError(f"knowledge upload failed with status {put.status_code}")
        key = created.get("key") or created.get("document_key")
        if not key:
            raise MekoClientError("Missing knowledge document key")
        status = self.knowledgebase_document_status(datapack_id=datapack_id, document_key=key, agent_id=agent_id)
        return {
            "document_id": status.get("document_id") or created.get("document_id"),
            "content_hash": digest,
            "state": status.get("state") or status.get("status"),
            "key": key,
            "filename": filename,
        }

    def artifact_put(self, **kwargs: Any) -> dict[str, Any]:
        return self.call_tool("artifact_put", kwargs)

    def artifact_get(self, **kwargs: Any) -> dict[str, Any]:
        return self.call_tool("artifact_get", kwargs)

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
        return self.artifact_put(
            datapack_id=datapack_id,
            filename=filename,
            content_base64=base64.b64encode(content).decode("ascii"),
            content_type=content_type,
            agent_id=agent_id,
            **kwargs,
        )

    def artifact_get_bytes(self, *, datapack_id: str, content_hash: str, agent_id: str, **kwargs: Any) -> tuple[bytes, str]:
        payload = self.artifact_get(datapack_id=datapack_id, content_hash=content_hash, agent_id=agent_id, **kwargs)
        encoded = payload.get("content_base64") or payload.get("content_base64_large")
        if not encoded:
            raise MekoClientError("artifact response did not include bytes")
        return base64.b64decode(encoded), payload.get("content_hash") or content_hash

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        arguments = dict(arguments)
        # Standalone D8 and access checks also need a trace parent. Keep it
        # isolated by actor and logical pack, before resolving physical IDs.
        if name in {"artifact_put", "artifact_get", "memory_add", "memory_search",
                    "knowledgebase_upload_document", "knowledgebase_document_status",
                    "knowledgebase_search", "datapack_list", "datapack_search"} and not arguments.get("conversation_id"):
            pack, agent = arguments.get("datapack_id"), arguments.get("agent_id")
            key = (pack, agent)
            if key not in self._standalone:
                created = self.conversation_create(datapack_id=pack, agent_id=agent,
                                                   session_id=uuid.uuid4().hex)
                self._standalone[key] = created["conversation_id"]
            arguments["conversation_id"] = self._standalone[key]
        # These MCP parameters are JSON strings, even though the domain layer
        # and local test double work with structured Python values.
        for field in ("metadata", "messages"):
            if isinstance(arguments.get(field), (dict, list)):
                arguments[field] = json.dumps(arguments[field], separators=(",", ":"))
        if self._pack_ids is not None:
            pack = arguments.get("datapack_id")
            if pack not in self._pack_ids:
                raise MekoClientError("Unmapped datapack")
            arguments = {**arguments, "datapack_id": self._pack_ids[pack]}
        self._ensure_session()
        self._rpc_id += 1
        message = {
            "jsonrpc": "2.0",
            "id": self._rpc_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
        response = self._post_mcp(message)
        parsed = _parse_mcp_body(response.headers.get("content-type", ""), response.text)
        if "error" in parsed:
            raise MekoClientError(f"meko tool {name} failed")
        result = parsed.get("result") or {}
        if result.get("isError"):
            raise MekoClientError(f"meko tool {name} returned an error")
        data = _tool_payload(result)
        if data.get("error"):
            raise MekoClientError(f"meko tool {name} returned an application error")
        if name == "conversation_create":
            # The service can normalize session_id. Only its returned ID is authoritative.
            cid = data.get("conversation_id") or data.get("id")
            if not isinstance(cid, str) or not cid:
                raise MekoClientError("Missing conversation ID")
            data["conversation_id"] = cid
        if name == "memory_add":
            # A rule must reference a single durable write, never an arbitrary
            # first match from a split extraction or a deletion event.
            row = data
            if "results" in data:
                rows = data["results"]
                if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
                    raise MekoClientError("Expected one memory write")
                row = rows[0]
            ref = row.get("memory_id") or row.get("id")
            if row.get("event", "ADD") not in ("ADD", "UPDATE") or not isinstance(ref, str) or not ref.strip():
                raise MekoClientError("Unconfirmed memory write")
            data["memory_id"] = ref
        if name == "memory_search":
            for hit in data.get("results") or []:
                if not isinstance(hit, dict):
                    raise MekoClientError("Invalid memory search result")
                if "memory_id" not in hit and hit.get("id"):
                    hit["memory_id"] = hit["id"]
                if "text" not in hit and isinstance(hit.get("memory"), str):
                    hit["text"] = hit["memory"]
        return data

    def _ensure_session(self) -> None:
        if self._session_id:
            return
        opened = self._post_mcp(
            {
                "jsonrpc": "2.0",
                "id": self._rpc_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "caretrace", "version": __version__},
                },
            }
        )
        self._session_id = opened.headers.get("mcp-session-id")
        self._post_mcp({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _post_mcp(self, payload: dict[str, Any]) -> httpx.Response:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": USER_AGENT,
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        try:
            response = self._http.post(self._mcp_url, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            raise MekoClientError(f"meko transport failed: {type(exc).__name__}") from None
        if response.status_code >= 400:
            raise MekoClientError(f"meko http status {response.status_code}")
        return response


def _parse_mcp_body(content_type: str, text: str) -> dict[str, Any]:
    if "text/event-stream" in content_type:
        for line in text.splitlines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data or data == "[DONE]":
                continue
            parsed = json.loads(data)
            if "result" in parsed or "error" in parsed:
                return parsed
        raise MekoClientError("empty meko event stream")
    if not text:
        return {}
    return json.loads(text)


def _tool_payload(result: dict[str, Any]) -> dict[str, Any]:
    if isinstance(result.get("structuredContent"), dict):
        return result["structuredContent"]
    if "content" not in result and ("datapack_id" in result or "content_hash" in result or "results" in result):
        return result
    texts = []
    for block in result.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "text":
            texts.append(block.get("text") or "")
    combined = "\n".join(texts).strip()
    if not combined:
        return result
    try:
        parsed = json.loads(combined)
    except json.JSONDecodeError:
        return {"text": combined}
    if isinstance(parsed, dict):
        return parsed
    return {"result": parsed}

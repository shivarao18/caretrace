"""Environment doctor. Reports status without printing credentials."""

from __future__ import annotations

from zoneinfo import ZoneInfo

import httpx

from app import SYNTHETIC_NOTICE
from app.context.http import USER_AGENT
from app.config import KNOWN_PACKS, Settings, get_settings
from app.core.db import connect, database_identity

FREE_TIER_REFERENCE = {
    "context_searches": 1000,
    "memory_searches": 1000,
    "knowledgebase_searches": 1000,
    "memory_adds": 10000,
    "conversation_turns": 1000,
}


def run_doctor(settings: Settings | None = None, probe=None) -> tuple[int, str]:
    settings = settings or get_settings()
    lines = ["CareTrace doctor", f"notice: {SYNTHETIC_NOTICE}"]
    exit_code = 0
    lines.append(f"llm: {settings.caretrace_llm or 'offline'}")
    if settings.caretrace_llm == "openai" and not settings.openai_api_key:
        lines.append("openai: not_configured")
    packs = settings.pack_list()
    unknown = [pack for pack in packs if pack not in KNOWN_PACKS]
    if unknown or not packs:
        lines.append("packs: invalid")
        exit_code = 1
    else:
        lines.append("packs: " + ",".join(packs))
    try:
        ZoneInfo(settings.demo_timezone)
        lines.append(f"timezone: {settings.demo_timezone}")
    except Exception:
        lines.append("timezone: invalid")
        exit_code = 1
    if not settings.database_url:
        lines.append("database: not_configured")
        exit_code = 1
    else:
        identity = database_identity(settings.database_url)
        lines.append(
            "database: "
            f"host={identity['host'] or 'local'} "
            f"db={identity['database']} "
            f"user={identity['user']}"
        )
        try:
            conn = connect(settings.database_url)
            conn.execute("SELECT 1")
            reg = conn.execute("SELECT to_regclass('schema_migrations') AS name").fetchone()
            if reg["name"]:
                applied = [
                    row["version"]
                    for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version")
                ]
                lines.append("database_connect: ok")
                lines.append("migrations: " + ",".join(applied))
            else:
                lines.append("database_connect: ok")
                lines.append("migrations: pending")
                exit_code = 1
            conn.close()
        except Exception as exc:
            lines.append(f"database_connect: failed {type(exc).__name__}")
            exit_code = 1
    probe_fn = probe or probe_meko
    meko = probe_fn(settings)
    lines.append(f"meko_configured: {'yes' if meko.get('configured') else 'no'}")
    lines.append(f"meko_connectivity: {meko.get('connectivity')}")
    quota = meko.get("quota")
    if isinstance(quota, dict):
        lines.append("meko_quota: " + ",".join(f"{key}={value}" for key, value in sorted(quota.items())))
    else:
        lines.append(f"meko_quota: {quota}")
    text = "\n".join(lines) + "\n"
    for secret in (settings.meko_api_key, settings.openai_api_key):
        if secret:
            text = text.replace(secret, "[redacted]")
    return exit_code, text


def probe_meko(settings: Settings) -> dict:
    if not settings.meko_api_key:
        return {"configured": False, "connectivity": "not_configured", "quota": "unknown"}
    try:
        with httpx.Client(timeout=5.0) as http:
            health = http.get(
                settings.meko_rest_url.rstrip("/") + "/health",
                headers={"User-Agent": USER_AGENT},
            )
            quota = _read_quota(http, settings)
        return {
            "configured": True,
            "connectivity": f"health_{health.status_code}",
            "quota": quota,
        }
    except httpx.HTTPError as exc:
        return {
            "configured": True,
            "connectivity": "unreachable",
            "error": type(exc).__name__,
            "quota": "unknown",
        }


def _read_quota(http: httpx.Client, settings: Settings) -> dict:
    response = http.get(
        settings.meko_rest_url.rstrip("/") + "/usage",
        headers={
            "Authorization": f"Bearer {settings.meko_api_key}",
            "User-Agent": USER_AGENT,
        },
    )
    if response.status_code == 404:
        return {"status": "endpoint_unavailable", "free_tier_reference": "see_docs"}
    if response.status_code >= 400:
        return {"status": f"http_{response.status_code}", "free_tier_reference": "see_docs"}
    payload = response.json()
    numeric = {
        key: value
        for key, value in payload.items()
        if isinstance(value, (int, float)) and key in FREE_TIER_REFERENCE
    }
    if not numeric:
        return {"status": "no_numeric_quota", "free_tier_reference": "see_docs"}
    return numeric

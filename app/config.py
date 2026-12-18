"""Runtime settings. Credentials stay in the environment and are never logged."""

from __future__ import annotations

from uuid import UUID

from pydantic_settings import BaseSettings, SettingsConfigDict

KNOWN_PACKS = ("ct-clinical", "ct-payer", "ct-learnings")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = ""
    meko_clinical_id: str = ""
    meko_payer_id: str = ""
    meko_learnings_id: str = ""

    def pack_ids(self) -> dict[str, str]:
        ids = [v.strip() for v in (self.meko_clinical_id, self.meko_payer_id, self.meko_learnings_id)]
        if not all(ids) or len({v.lower() for v in ids}) != 3 or set(self.pack_list()) != set(KNOWN_PACKS):
            raise RuntimeError("Configure three distinct Meko datapack IDs and the three allowed packs.")
        try:
            ids = [str(UUID(value)) for value in ids]
        except ValueError as exc:
            raise RuntimeError("Use Meko datapack UUIDs from the portal, not names.") from exc
        if len(set(ids)) != 3:
            raise RuntimeError("Use three distinct Meko datapack UUIDs.")
        return dict(zip(KNOWN_PACKS, ids))

    meko_api_key: str = ""
    meko_mcp_url: str = "https://mcp.mekodata.ai/mcp"
    meko_rest_url: str = "https://api.mekodata.ai/api/v1"
    openai_api_key: str = ""
    openai_model: str = ""
    allowed_packs: str = "ct-clinical,ct-payer,ct-learnings"
    demo_timezone: str = "America/New_York"
    caretrace_llm: str = "offline"

    def pack_list(self) -> list[str]:
        return [part.strip() for part in self.allowed_packs.split(",") if part.strip()]


def get_settings() -> Settings:
    return Settings()

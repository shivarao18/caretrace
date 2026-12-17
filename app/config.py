"""Runtime settings. Credentials stay in the environment and are never logged."""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict

KNOWN_PACKS = ("ct-clinical", "ct-payer", "ct-learnings")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = ""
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

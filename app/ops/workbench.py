"""Explicitly publish the two synthetic Workbench guides to their respective packs."""
from pathlib import Path
from app.context.memory import build_meko

GUIDES = Path(__file__).resolve().parents[2] / "docs" / "workbench"


def publish_guides(client):
    for name in ("clinical", "learnings"):
        path = GUIDES / f"CareTrace-{name}-v5.txt"
        pack = "ct-" + name
        result = client.knowledge_upload(datapack_id=pack, agent_id="caretrace:guides",
                                         filename=path.name, content=path.read_bytes())
        yield pack, result


if __name__ == "__main__":
    client = build_meko()
    try:
        for pack, result in publish_guides(client):
            print(pack, result["filename"], result.get("state") or "Check indexing in Meka")
    finally:
        client.close()

"""Four-arm runner.

`python -m eval.run --suite final --offline` stays on the local doubles.
`python -m eval.run --suite final --live` uses the configured Meko client and model adapter.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.config import Settings, get_settings
from app.core.db import connect
from eval.budget import BudgetExceeded
from eval.suite import execute

ROOT = Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m eval.run")
    parser.add_argument("--suite", required=True)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--output", default=str(ROOT / "eval" / "results"))
    args = parser.parse_args(argv)
    if args.suite != "final":
        sys.stdout.write("only --suite final is defined\n")
        return 2
    if args.live and args.offline:
        sys.stdout.write("Pass either --offline or --live, not both.\n")
        return 2
    settings = get_settings()
    if args.live:
        refusal = _live_readiness(settings)
        if refusal:
            sys.stdout.write(refusal)
            return 2
    elif not settings.database_url:
        sys.stdout.write("DATABASE_URL is empty\n")
        return 1
    conn = connect(settings.database_url)
    label = "live" if args.live else "offline"
    try:
        try:
            result = execute(conn, Path(args.output), offline=not args.live)
        except BudgetExceeded as exc:
            sys.stdout.write(
                f"{label} suite stopped: measured Meko calls {exc.estimate} exceed usable {exc.usable}.\n"
            )
            return 1
        except Exception as exc:
            sys.stdout.write(f"{label} suite stopped: {type(exc).__name__}.\n")
            return 1
    finally:
        conn.close()
    blocked = " blocked=yes" if result.get("blocked") else ""
    sys.stdout.write(
        f"{label} suite {result['run_id']} rows={len(result['rows'])} "
        f"csv={result['csv']} summary={result['summary']}{blocked}\n"
    )
    return 0


def _live_readiness(settings: Settings) -> str | None:
    """Return an actionable refusal before any database, Meko, or model call."""
    missing = []
    if not settings.database_url:
        missing.append("DATABASE_URL")
    if not settings.meko_api_key:
        missing.append("MEKO_API_KEY")
    provider = (settings.caretrace_llm or "offline").strip().lower()
    if provider == "openai" and not settings.openai_api_key:
        missing.append("OPENAI_API_KEY")
    if provider not in {"", "offline", "openai"}:
        return (
            f"CARETRACE_LLM={provider} is not supported. "
            "Set CARETRACE_LLM=openai or CARETRACE_LLM=offline. No Meko or OpenAI call was made.\n"
        )
    if not missing:
        return None
    return (
        "Live eval was not started. Set "
        + ", ".join(missing)
        + " and rerun `python -m eval.run --suite final --live`. "
        "No Meko or OpenAI call was made.\n"
    )


if __name__ == "__main__":
    raise SystemExit(main())

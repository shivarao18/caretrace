"""Four-arm runner. `python -m eval.run --suite final --offline` stays on the local double."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.config import get_settings
from app.core.db import connect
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
    if args.live:
        sys.stdout.write(
            "Live eval is not started from this command. The free-tier rehearsal reserve stays unused.\n"
        )
        return 2
    settings = get_settings()
    if not settings.database_url:
        sys.stdout.write("DATABASE_URL is empty\n")
        return 1
    conn = connect(settings.database_url)
    try:
        result = execute(conn, Path(args.output), offline=True)
    finally:
        conn.close()
    sys.stdout.write(
        f"offline suite {result['run_id']} rows={len(result['rows'])} "
        f"csv={result['csv']} summary={result['summary']}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

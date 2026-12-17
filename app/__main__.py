"""Command line. `demo` and `eval` arrive in Build Pass 2."""

from __future__ import annotations

import argparse
import json
import sys
import uuid

from pathlib import Path

import uvicorn

from app.api.app import create_app
from app.config import get_settings
from app.context.http import MekoHttpClient
from app.core.db import connect
from app.ops.demo import prepare_fresh
from app.ops.doctor import run_doctor
from app.ops.smoke import run_spike

ROOT = Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="Validate environment, database, packs, and Meko status")
    demo = sub.add_parser("demo", help="Seed a new synthetic run and start the reviewer workspace")
    demo.add_argument("--fresh", action="store_true", help="Migrate and seed a new run id without clearing existing rows")
    smoke = sub.add_parser("smoke", help="Run the synthetic Meko integration spike")
    smoke.add_argument("--live", action="store_true", help="Call Meko with the server-side API key")
    args = parser.parse_args(argv)
    if args.command == "doctor":
        code, text = run_doctor()
        sys.stdout.write(text)
        return code
    if args.command == "demo":
        if not args.fresh:
            sys.stdout.write("demo requires --fresh\n")
            return 2
        settings = get_settings()
        if not settings.database_url:
            sys.stdout.write("DATABASE_URL is empty\n")
            return 1
        conn = connect(settings.database_url)
        try:
            seeded = prepare_fresh(conn, fixtures_root=ROOT / "fixtures")
        finally:
            conn.close()
        sys.stdout.write(json.dumps(seeded, indent=2, sort_keys=True) + "\n")
        sys.stdout.write("CareTrace demo at http://127.0.0.1:8000\n")
        uvicorn.run(create_app(), host="127.0.0.1", port=8000)
        return 0
    if args.command == "smoke":
        if not args.live:
            sys.stdout.write("smoke requires --live\n")
            return 2
        settings = get_settings()
        if not settings.meko_api_key:
            sys.stdout.write("Meko API key is not configured. Refusing live smoke.\n")
            return 2
        namespace = f"caretrace-smoke-{uuid.uuid4().hex[:12]}"
        client = MekoHttpClient(
            mcp_url=settings.meko_mcp_url,
            rest_url=settings.meko_rest_url,
            api_key=settings.meko_api_key,
        )
        try:
            report = run_spike(client, namespace=namespace)
        finally:
            client.close()
        sys.stdout.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
        return 0 if report.get("ok") else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

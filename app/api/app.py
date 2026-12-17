"""FastAPI shell. Case, recall, and review routes arrive in Build Pass 2."""

from __future__ import annotations

from fastapi import FastAPI

from app import SYNTHETIC_NOTICE, __version__


def create_app() -> FastAPI:
    app = FastAPI(title="CareTrace", version=__version__)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "notice": SYNTHETIC_NOTICE, "pass": "1"}

    return app

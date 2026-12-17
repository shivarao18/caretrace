"""FastAPI application. The demo session never receives a Meko credential."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app import SYNTHETIC_NOTICE, __version__
from app.api.routes import router as api_router
from app.config import get_settings
from app.context.memory import InMemoryMeko
from app.core.db import connect
from app.core.errors import BrokerDenied, StaleRevision
from app.ui.http import router as ui_router

STATIC = Path(__file__).resolve().parents[1] / "ui" / "static"


def create_app(meko=None) -> FastAPI:
    app = FastAPI(title="CareTrace", version=__version__)
    app.state.meko = meko if meko is not None else InMemoryMeko()
    app.state.connect = _connect

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "notice": SYNTHETIC_NOTICE, "pass": "2"}

    app.include_router(api_router)
    app.include_router(ui_router)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.exception_handler(BrokerDenied)
    async def denied(_request, _exc: BrokerDenied):
        return JSONResponse(status_code=403, content={})

    @app.exception_handler(StaleRevision)
    async def stale(_request, _exc: StaleRevision):
        return JSONResponse(status_code=409, content={"error": "stale_revision"})

    return app


@contextmanager
def _connect():
    settings = get_settings()
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL is empty")
    conn = connect(settings.database_url)
    try:
        yield conn
    except BrokerDenied:
        conn.commit()
        raise
    except Exception:
        conn.rollback()
        raise
    else:
        conn.commit()
    finally:
        conn.close()

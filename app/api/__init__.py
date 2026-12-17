"""HTTP contracts. Routes beyond health arrive in Build Pass 2."""

from app.api.app import create_app

__all__ = ["create_app"]

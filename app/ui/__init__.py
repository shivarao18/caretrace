"""Reviewer interface package. The SVG graph arrives in Build Pass 2."""

from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app import SYNTHETIC_NOTICE

_ENV = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    autoescape=select_autoescape(["html"]),
)


def render_notice() -> str:
    return _ENV.get_template("notice.html").render(notice=SYNTHETIC_NOTICE)

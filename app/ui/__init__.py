"""Reviewer workspace. Jinja pages, one SVG graph, and the synthetic-data notice."""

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


def render_page(name: str, **context: object) -> str:
    context.setdefault("notice", SYNTHETIC_NOTICE)
    return _ENV.get_template(name).render(**context)

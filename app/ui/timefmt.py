"""Stored timestamps are UTC. The demo renders one labeled zone."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from app.core.facts import parse_ts


def render_demo(value, zone: str = "America/New_York") -> str:
    if value is None or value == "":
        return "—"
    moment = parse_ts(value) if not isinstance(value, datetime) else value
    local = moment.astimezone(ZoneInfo(zone))
    label = "ET" if zone == "America/New_York" else zone
    return f"{local.strftime('%Y-%m-%d %H:%M')} {label}"


def render_utc(value) -> str:
    if value is None or value == "":
        return "—"
    moment = parse_ts(value) if not isinstance(value, datetime) else value
    return moment.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%d %H:%M UTC")

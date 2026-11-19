"""Scheduled local bank holidays during FX-Talanta's nominal center hours."""

import json
from datetime import UTC, date, datetime
from functools import cache
from pathlib import Path

from fx_talanta.research.market_sessions import DEFINITIONS, zone


@cache
def _calendar():
    path = Path(__file__).resolve().parents[2] / "docs/evidence/context-center-holidays.json"
    bundle = json.loads(path.read_text(encoding="utf-8"))
    return bundle["years"], {
        center: frozenset(map(date.fromisoformat, dates))
        for center, dates in bundle["dates"].items()
    }


def open_center_holiday(at_ms):
    years, calendars = _calendar()
    at = datetime.fromtimestamp(at_ms / 1000, UTC)
    if at.year not in years:
        return None
    for center, (timezone, opening, closing) in DEFINITIONS.items():
        local = at.astimezone(zone(timezone))
        if local.weekday() < 5 and opening <= local.hour < closing:
            if local.year not in years:
                return None
            if local.date() in calendars[center]:
                return 1.0
    return 0.0

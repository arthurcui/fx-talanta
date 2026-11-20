"""Independently count January decision windows and the maximum possible warmup.

This audit uses the source clock and calendar records but no primary eligibility
code or price data. Union coverage is tested directly for each requested span.
"""

import json
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo

EVIDENCE = Path(__file__).resolve().parents[2] / "docs/evidence"
SOURCES = {
    "clock": "stable-clock-january-2024.json",
    "calendar": "stable-calendar-january-2024.json",
    "holidays": "context-center-holidays.json",
    "plan": "stable-session-plan-20261119.json",
}
STEP = timedelta(minutes=5)
CENTERS = [
    ("TOKYO", ZoneInfo("Asia/Tokyo"), 9, 18),
    ("LONDON", ZoneInfo("Europe/London"), 8, 17),
    ("NEW_YORK", ZoneInfo("America/New_York"), 8, 17),
]


def ranges(rows):
    return sorted((datetime.fromisoformat(a), datetime.fromisoformat(b)) for a, b in rows)


def spans(start, end, opens, blocked=()):
    """Can a union cover every point of [start, end) without touching a veto?"""
    if any(a < end and start < b for a, b in blocked):
        return False
    cursor = start
    for a, b in opens:
        if a > cursor:
            break
        cursor = max(b, cursor)
        if cursor >= end:
            return True
    return False


def independent_counts():
    inputs = {name: json.loads((EVIDENCE / file).read_bytes()) for name, file in SOURCES.items()}
    holidays = {
        center: set(map(date.fromisoformat, days))
        for center, days in inputs["holidays"]["dates"].items()
    }
    for center, days in {
        "TOKYO": ["2023-11-03", "2023-11-23"],
        "LONDON": ["2023-12-25", "2023-12-26"],
        "NEW_YORK": ["2023-11-23", "2023-12-25"],
    }.items():
        holidays[center].update(map(date.fromisoformat, days))

    january, stop = map(datetime.fromisoformat, inputs["plan"]["score_utc"])
    slots = {}
    t = datetime(2023, 11, 1, tzinfo=UTC)
    while t < stop:
        local_slot = []
        holiday = False
        for name, zone, opening, closing in CENTERS:
            local = t.astimezone(zone)
            if local.weekday() < 5 and opening <= local.hour < closing:
                local_slot.append((name, local.hour, local.minute))
                holiday |= local.date() in holidays[name]
        if local_slot:
            slots[t] = tuple(local_slot), holiday
        t += STEP

    results = {}
    for symbol, params in inputs["plan"]["pairs"].items():
        h = params["maximum_hold_minutes"]
        dates = defaultdict(set)
        counters = dict.fromkeys(
            (
                "evaluated_cutoffs",
                "clock_covers_holding_window",
                "calendar_clear_for_holding_window",
                "jointly_covered_cutoffs",
                "max_prior_comparable_dates_upper_bound_at_calendar_clock_covered_bars",
            ),
            0,
        )
        pair = inputs["calendar"]["pairs"][symbol]
        calendar, blocked = ranges(pair["covered_utc"]), ranges(pair["excluded_utc"])
        clock = ranges(inputs["clock"]["pairs"][symbol]["verified_utc"])
        for t, (key, holiday) in slots.items():
            if t >= january:
                at = t + timedelta(milliseconds=250)
                right = at + timedelta(minutes=h, microseconds=1)
                clock_ok, cal_ok = spans(at, right, clock), spans(at, right, calendar, blocked)
                hours_ok = all(
                    mark in slots and not slots[mark][1]
                    for mark in (t + STEP * i for i in range(h // 5 + 1))
                )
                counters["evaluated_cutoffs"] += 1
                counters["clock_covers_holding_window"] += clock_ok
                counters["calendar_clear_for_holding_window"] += cal_ok
                counters["jointly_covered_cutoffs"] += clock_ok and cal_ok and hours_ok
            if not holiday and spans(t, t + STEP, clock) and spans(t, t + STEP, calendar, blocked):
                if t >= january:
                    k = "max_prior_comparable_dates_upper_bound_at_calendar_clock_covered_bars"
                    counters[k] = max(counters[k], min(len(dates[key]), 20))
                dates[key].add(t.date())
        results[symbol] = counters
    return results


def verify():
    expected = independent_counts()
    actual = json.loads((EVIDENCE / "stable-session-eligibility.json").read_bytes())
    for source in ("clock", "calendar", "plan"):
        if (
            actual[source + "_sha256"]
            != sha256((EVIDENCE / SOURCES[source]).read_bytes()).hexdigest()
        ):
            raise ValueError(f"The eligibility receipt references a different {source} source")
    for symbol, counters in expected.items():
        observed = actual["pairs"][symbol]
        if any(observed[name] != value for name, value in counters.items()):
            raise ValueError(f"Independent and original cutoff counts disagree for {symbol}")
        if counters["max_prior_comparable_dates_upper_bound_at_calendar_clock_covered_bars"] < 20:
            if observed["eligible_cutoffs"] != 0 or observed["eligible_intervals_utc"]:
                raise ValueError(f"Unexpected positive admission for {symbol}")
    return expected


if __name__ == "__main__":
    print(json.dumps(verify(), indent=2))

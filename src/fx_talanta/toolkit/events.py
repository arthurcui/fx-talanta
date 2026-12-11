"""Scheduled high-impact events for EUR/USD and USD/JPY, from official calendars.

Read on 2026-12-10 from the issuers' own pages:

- FOMC: federalreserve.gov/monetarypolicy/fomccalendars.htm (last update 2026-12-09).
  "Each meeting date is tentative until confirmed at the meeting immediately preceding
  it." The page gives no statement time; 14:00 New York with a 14:30 press conference
  is the Fed's practice, assumed here.
- ECB: ecb.europa.eu/press/calendars/mgcgc (monetary policy meetings, day 2). The page
  gives no time; 14:15 Frankfurt with a 14:45 press conference is assumed.
- BoJ: boj.or.jp/en/mopo/mpmsche_minu (second day of each meeting). The decision has
  no fixed time, so the whole Tokyo late morning and afternoon is blocked.
- BLS: bls.gov/schedule/news_release/empsit.htm and cpi.htm, 08:30 New York.

The list ends with 2027. After CALENDAR_THROUGH the check says so instead of
pretending the calendar is clear. Add other events (speeches, holidays, extra
releases) in a CSV file; see `load_extra`.
"""

import csv
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from fx_talanta.toolkit.market import pair

NEW_YORK = ZoneInfo("America/New_York")
FRANKFURT = ZoneInfo("Europe/Berlin")
TOKYO = ZoneInfo("Asia/Tokyo")
READ_ON = "2026-12-10"
CALENDAR_THROUGH = date(2027, 12, 17)


@dataclass(frozen=True)
class Event:
    name: str
    currency: str
    start: datetime  # aware
    end: datetime  # aware; equal to start for a release at a fixed time
    note: str = ""


def _at(day, start, end, zone):
    d = date.fromisoformat(day)
    return (
        datetime.combine(d, time.fromisoformat(start), zone),
        datetime.combine(d, time.fromisoformat(end), zone),
    )


CPI = (
    "2026-12-10 2027-01-13 2027-02-11 2027-03-10 2027-04-13 2027-05-12 2027-06-10 "
    "2027-07-14 2027-08-11 2027-09-14 2027-10-14 2027-11-10 2027-12-10"
).split()
NFP = (
    "2027-01-08 2027-02-05 2027-03-05 2027-04-02 2027-05-07 2027-06-04 2027-07-02 "
    "2027-08-06 2027-09-03 2027-10-08 2027-11-05 2027-12-03"
).split()
FOMC = "2027-01-27 2027-03-17 2027-04-28 2027-06-09 2027-07-28 2027-09-15 2027-10-27 2027-11-17"
ECB = (
    "2026-12-17 2027-02-04 2027-03-18 2027-04-29 2027-06-10 2027-07-22 2027-09-09 "
    "2027-10-28 2027-12-16"
).split()
BOJ = (
    "2026-12-18 2027-01-22 2027-03-18 2027-04-28 2027-06-11 2027-07-22 2027-09-22 "
    "2027-10-29 2027-12-17"
).split()


def _build():
    out = []
    for day in CPI:
        out.append(Event("US CPI", "USD", *_at(day, "08:30", "08:30", NEW_YORK)))
    for day in NFP:
        out.append(Event("US jobs report (NFP)", "USD", *_at(day, "08:30", "08:30", NEW_YORK)))
    for day in FOMC.split():
        out.append(
            Event(
                "FOMC decision and press conference",
                "USD",
                *_at(day, "14:00", "15:30", NEW_YORK),
                "date tentative until confirmed at the previous meeting",
            )
        )
    for day in ECB:
        out.append(
            Event(
                "ECB decision and press conference",
                "EUR",
                *_at(day, "14:15", "15:45", FRANKFURT),
            )
        )
    for day in BOJ:
        out.append(
            Event(
                "BoJ decision (no fixed time) and press conference",
                "JPY",
                *_at(day, "10:30", "16:30", TOKYO),
                "announcement time is not fixed; window covers the usual range",
            )
        )
    return tuple(sorted(out, key=lambda e: e.start))


EVENTS = _build()


def load_extra(path):
    """Extra events from a CSV with columns date,start,end,timezone,currency,name.

    Times are local to the IANA timezone, for example
    2027-01-20,10:00,11:00,America/New_York,USD,Fed chair testimony
    """
    path = Path(path)
    if not path.exists():
        return ()
    out = []
    with path.open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            zone = ZoneInfo(row["timezone"].strip())
            start, end = _at(row["date"].strip(), row["start"].strip(), row["end"].strip(), zone)
            if end < start:
                raise ValueError(f"event ends before it starts: {row}")
            out.append(Event(row["name"].strip(), row["currency"].strip().upper(), start, end))
    return tuple(out)


@dataclass(frozen=True)
class Hit:
    event: Event
    minutes: float  # negative: starts in that many minutes; positive: ended that long ago
    status: str  # "upcoming", "now" or "just passed"


def check(symbol, at, *, before=30, after=30, extra=()):
    """Events on the pair's currencies within `before` minutes ahead or `after` minutes
    behind `at` (or under way). Empty means nothing scheduled in that window."""
    currencies = set(pair(symbol).currencies)
    hits = []
    for e in sorted((*EVENTS, *extra), key=lambda e: e.start):
        if e.currency not in currencies:
            continue
        if e.start - timedelta(minutes=before) <= at < e.start:
            hits.append(Hit(e, -(e.start - at).total_seconds() / 60, "upcoming"))
        elif e.start <= at <= e.end:
            hits.append(Hit(e, 0.0, "now"))
        elif e.end < at <= e.end + timedelta(minutes=after):
            hits.append(Hit(e, (at - e.end).total_seconds() / 60, "just passed"))
    return hits


def upcoming(symbol, at, *, days=7, extra=()):
    currencies = set(pair(symbol).currencies)
    horizon = at + timedelta(days=days)
    return [
        e
        for e in sorted((*EVENTS, *extra), key=lambda e: e.start)
        if e.currency in currencies and e.end >= at and e.start <= horizon
    ]


def expired(at):
    return at.date() > CALENDAR_THROUGH

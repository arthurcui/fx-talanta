"""Fetch historical calendar snapshots indexed during the registered development window."""

import argparse
import base64
import hashlib
import json
import re
import time
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

DIR = Path(".local/stable-session-calendar/ff-vintages")
URL = "www.forexfactory.com/calendar"
AGENT = {"User-Agent": "FX-Talanta calendar research (github.com/arthurcui/fx-talanta)"}


def obtain(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=AGENT), timeout=35) as r:
        if r.status != 200:
            raise ValueError(f"HTTP {r.status}")
        return r.read(3_000_000)


def index():
    q = urllib.parse.urlencode(
        dict(
            url=URL,
            **{"from": "20231101", "to": "20240131"},
            fl="timestamp,original,digest",
            filter="statuscode:200",
            output="json",
            collapse="digest",
            limit=1500,
        )
    )
    return obtain("https://web.archive.org/cdx/search/cdx?" + q)


def one(row):
    stamp, url, _ = row
    if not re.fullmatch(r"(?:202311|202312|202401)\d{8}", stamp):
        raise ValueError("snapshot outside development")
    if url.rstrip("/") not in {
        "https://www.forexfactory.com/calendar",
        "https://forexfactory.com/calendar",
    }:
        return None
    path = DIR / f"{stamp}.html"
    if path.exists():
        return None
    time.sleep(0.35)
    try:
        data = obtain(f"https://web.archive.org/web/{stamp}id_/{url}")
        if len(data) >= 3_000_000 or b"calendar" not in data.lower():
            raise ValueError("snapshot truncated or missing calendar")
        path.write_bytes(data)
        print(stamp, len(data), hashlib.sha256(data).hexdigest()[:12], flush=True)
    except (OSError, ValueError) as exc:
        print(stamp, str(exc)[:130], flush=True)


def parsed_snapshot(path, expected):
    data = path.read_bytes()
    actual = base64.b32encode(hashlib.sha1(data).digest()).decode()
    if actual != expected:
        raise ValueError("snapshot differs from the archived CDX payload digest")
    text = data.decode("utf-8")
    start = re.search(r"window\.calendarComponentStates\[1\]\s*=\s*\{\s*days\s*:\s*", text)
    if not start:
        raise ValueError("calendar JSON not present")
    days = json.JSONDecoder().raw_decode(text[start.end() :])[0]
    labels = [int(d["dateline"]) for d in days]
    if len(labels) != 7 or any(
        not 23 * 3600 <= b - a <= 25 * 3600 for a, b in zip(labels, labels[1:], strict=False)
    ):
        raise ValueError("incomplete calendar week")
    return days


def family(event):
    name = event["name"].lower()
    if re.search(r"cpi|inflation|pce price|price index|\bppi\b|\bimport prices", name):
        return "prices"
    if re.search(
        r"employ|payroll|jobless|claim|jolts|job openings|hourly earnings|"
        r"labou?r cost|jobs.to.applications|wage",
        name,
    ):
        return "labor"
    if re.search(
        r"\bfed\b|fomc|federal funds|\becb\b|\bboj\b|monetary policy|press conference|policy rate|"
        r"overnight call rate|refinancing rate|bank lending survey|outlook report|\bbuba\b",
        name,
    ):
        return "central_bank"
    return None


def receipt():
    entries = json.loads((DIR / "cdx.json").read_bytes())[1:]
    rows = {r[0]: r for r in entries}
    captures, observed, refused = {}, {}, {}
    jan_bowman = []
    for path in sorted(DIR.glob("*.html")):
        stamp = path.stem
        try:
            days = parsed_snapshot(path, rows[stamp][2])
        except (KeyError, ValueError) as exc:
            refused[stamp] = str(exc)
            continue
        captured = datetime.strptime(stamp, "%Y%m%d%H%M%S").replace(tzinfo=UTC)
        dtime = int(captured.timestamp())
        captures[stamp] = rows[stamp][2]
        for day in days:
            for event in day["events"]:
                ccy = event["currency"]
                if ccy not in {"USD", "EUR", "JPY"}:
                    continue
                group = family(event)
                when = int(event["dateline"])
                if not group or when <= dtime or when >= 1706745600:
                    continue
                key = (int(event["id"]), when, event["timeLabel"])
                observed.setdefault(
                    key,
                    {
                        "id": event["id"],
                        "currency": ccy,
                        "name": event["name"],
                        "category": group,
                        "time_label": event["timeLabel"],
                        "scheduled_utc": datetime.fromtimestamp(when, UTC).isoformat(),
                        "seen_utc": captured.isoformat(),
                        "capture": stamp,
                    },
                )
        # The Jan 8 Bowman speech was at 21:30 UTC. Only pre-speech snapshots
        # displaying the week of January 7 may test whether it was advertised.
        if dtime < 1704749400 and any(d["dateline"] == 1704603600 for d in days):
            jan_bowman.append(
                {
                    "stamp": stamp,
                    "listed": any(
                        "bowman" in e["name"].lower()
                        for d in days
                        for e in d["events"]
                        if e["date"] == "Jan 8, 2024"
                    ),
                }
            )
    selected = {}
    for row in entries:
        selected.setdefault(row[0][:8], row[0])
    records = list(observed.values())
    private = DIR / "advance-items.json"
    data = (json.dumps(records, indent=2, sort_keys=True) + "\n").encode()
    private.write_bytes(data)
    counts = Counter((r["currency"], r["category"]) for r in records)
    return {
        "basis": "Supplemental contemporaneous coverage check; no absence guarantees. "
        "Only the event name, date/time and currency as seen in an earlier captured "
        "response are used. Tentative/day-only datelines are placeholders. Distinct "
        "versions of rescheduled events can count more than once.",
        "period": "2023-11-01 through 2024-01-31; only periods preceding both holdouts",
        "original_url": "https://www.forexfactory.com/calendar/",
        "archive_url_template": "https://web.archive.org/web/{timestamp}id_/https://www.forexfactory.com/calendar/",
        "cdx_rows": len(entries),
        "verified_captures": len(captures),
        "selected_utc_dates": len(selected),
        "first_capture_each_date_not_verified": sorted(set(selected.values()) - captures.keys()),
        "downloaded_but_unverifiable": refused,
        "digest_by_capture_utc": captures,
        "by_currency_category_advance_versions": {
            "/".join(k): v for k, v in sorted(counts.items())
        },
        "january_8_bowman_appearance_pre_event_snapshot_check": jan_bowman,
        "private_advance_items_sha256": hashlib.sha256(data).hexdigest(),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=1)
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--from-date", default="20231101")
    args = parser.parse_args()
    DIR.mkdir(parents=True, exist_ok=True)
    if args.report:
        target = Path("docs/evidence/stable-calendar-vintage-crosscheck.json")
        target.write_bytes((json.dumps(receipt(), indent=2) + "\n").encode())
        return
    filename = DIR / "cdx.json"
    if not filename.exists():
        filename.write_bytes(index())
    rows = json.loads(filename.read_bytes())[1:]
    if len(rows) >= 1500:
        raise ValueError("index truncated")
    # Keep the first capture in each UTC day, plus any near-time additional captures
    # in the manifest for later inspection.
    selected = {}
    for row in rows:
        if row[0][:8] >= args.from_date:
            selected.setdefault(row[0][:8], row)
    if args.limit:
        selected = dict(list(selected.items())[: args.limit])
    print("indexed", len(rows), "selected", len(selected), flush=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(one, selected.values()))


if __name__ == "__main__":
    main()

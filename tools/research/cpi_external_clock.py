"""Check the historical EUR/USD quote clock against independently timed Kraken fiat trades."""

import argparse
import csv
import gzip
import hashlib
import json
import math
import time
from bisect import bisect_left
from datetime import datetime
from pathlib import Path
from statistics import correlation, median
from urllib.error import HTTPError
from urllib.request import urlopen
from zoneinfo import ZoneInfo

from tools.research.cpi_release_price_paths import CASES, EVIDENCE, PANELS
from tools.research.discovery_extract import save, sha

ORIGIN = "https://api.kraken.com/0/public/Trades"
OFFSETS = (-60, 0, 60)
START, END = -15, 75
PIP = 0.0001


def schedule():
    panels = {}
    for panel, (start, end) in PANELS.items():
        receipt = EVIDENCE / f"data-driven-cpi-results-{panel}-20261119.json"
        data = json.loads(receipt.read_bytes())
        if data["trading_enabled"] or data["development"] != {
            "start": start + "T00:00:00Z",
            "end": end + "T00:00:00Z",
        }:
            raise ValueError("unexpected development panel")
        pair = next(p for p in data["pair_results"] if p["symbol"] == "EURUSD")
        dates = [datetime.fromisoformat(r["release_utc"]) for r in pair["forecasts"]]
        if not all(start < d.date().isoformat() < end for d in dates):
            raise ValueError("out-of-panel release")
        panels[panel] = (dates, pair["input_sha256"]["EURUSD-minutes.csv.gz"], sha(receipt))
    return panels


def read_page(cache, since, fetch):
    path = cache / f"EURUSD-{since}.json"
    if not path.exists():
        if not fetch:
            raise FileNotFoundError(path)
        url = f"{ORIGIN}?pair=EURUSD&since={since}&count=1000"
        for attempt in range(4):
            try:
                with urlopen(url, timeout=20) as response:
                    raw = response.read(1_000_001)
                if len(raw) > 1_000_000:
                    raise ValueError("unexpectedly large trade page")
                msg = json.loads(raw)
                if not msg.get("error"):
                    break
                if not any("rate limit" in x.lower() for x in msg["error"]):
                    raise ValueError(msg["error"])
            except HTTPError as exc:
                if exc.code not in {429, 502, 503, 504}:
                    raise
            time.sleep(2 ** (attempt + 1))
        else:
            raise RuntimeError("public trade archive unavailable after bounded retries")
        with path.open("xb") as out:
            out.write(raw)
        time.sleep(1.05)
    raw = path.read_bytes()
    page = json.loads(raw)
    if page["error"] or set(page["result"]) != {"ZEURZUSD", "last"}:
        raise ValueError("unexpected public market payload")
    return page["result"], hashlib.sha256(raw).hexdigest()


def trades(cache, clock, fetch):
    start, stop = clock + (START - 3) * 60, clock + END * 60
    cursor = start * 10**9
    seen = {}
    sources = []
    for _ in range(40):
        page, digest = read_page(cache, cursor, fetch)
        rows = page["ZEURZUSD"]
        if not rows or int(page["last"]) <= cursor:
            raise ValueError("incomplete time-and-sales page")
        sources.append({"since": str(cursor), "response_sha256": digest})
        for row in rows:
            t = float(row[2])
            if not start <= t < stop:
                continue
            price = float(row[0])
            if not math.isfinite(price) or price <= 0:
                raise ValueError("invalid EUR/USD trade")
            key = (t, int(row[6]))
            if key in seen and seen[key] != price:
                raise ValueError("conflicting duplicate trade")
            seen[key] = price
        if float(rows[-1][2]) >= stop:
            break
        cursor = int(page["last"])
    else:
        raise ValueError("bounded pagination ended before requested window")
    points = sorted(seen)
    times = [k[0] for k in points]
    marks = {}
    for j in range(START, END + 1):
        cutoff = clock + j * 60 - 0.250
        i = bisect_left(times, cutoff) - 1
        if i >= 0 and cutoff - times[i] <= 120:
            marks[j] = seen[points[i]]
    return marks, len(seen), sources


def quote_marks(path, expected, dates):
    if sha(path) != expected:
        raise ValueError("prepared EUR/USD quote fingerprint mismatch")
    wanted = {
        int(d.timestamp()) + 60 * (j + lag)
        for d in dates
        for j in range(START, END + 1)
        for lag in OFFSETS
    }
    marks = {}
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            t = int(row["at_ms"])
            if t // 1000 in wanted and t % 1000 == 0 and 250 <= t - int(row["last_ms"]) <= 60_000:
                marks[t // 1000] = (float(row["bid"]) + float(row["ask"])) / 2
    return marks


def compare(clock, external, vendor, nonannouncement):
    # Identical matched minutes for all candidate offsets. Excluding the event jump
    # checks whether the rest of the path agrees with the same source-clock offset.
    sample = [
        j
        for j in range(START + 1, END + 1)
        if not (nonannouncement and 0 <= j <= 5)
        and all(k in external for k in (j - 1, j))
        and all(clock + (k + lag) * 60 in vendor for k in (j - 1, j) for lag in OFFSETS)
    ]
    result = {}
    for lag in OFFSETS:
        a = [(external[j] - external[j - 1]) / PIP for j in sample]
        b = [
            (vendor[clock + (j + lag) * 60] - vendor[clock + (j - 1 + lag) * 60]) / PIP
            for j in sample
        ]
        levels = [abs(external[j] - vendor[clock + (j + lag) * 60]) / PIP for j in sample]
        result[str(lag)] = {
            "matched_minutes": len(sample),
            "return_correlation": correlation(a, b)
            if len(set(a)) > 1 and len(set(b)) > 1
            else None,
            "median_absolute_price_difference_pips": median(levels) if levels else None,
        }
    return result


def run(args):
    cache = args.cache
    cache.mkdir(exist_ok=True, parents=True)
    report = dict(
        schema="external-fiat-clock-audit/1",
        program_sha256=sha(__file__),
        trade_source=ORIGIN,
        pair="ZEURZUSD",
        trading_enabled=False,
        panels={},
        events=[],
    )
    for panel, (dates, fingerprint, source) in schedule().items():
        vendor = (
            {}
            if args.fetch
            else quote_marks(getattr(args, panel) / "EURUSD-minutes.csv.gz", fingerprint, dates)
        )
        report["panels"][panel] = {"score_receipt_sha256": source, "quote_file_sha256": fingerprint}
        for dt in dates:
            clock = int(dt.timestamp())
            k, n, urls = trades(cache, clock, args.fetch)
            if args.fetch:
                print(dt.date(), n, flush=True)
                continue

            def movement(a, b, k=k):
                return (k[b] - k[a]) / PIP if a in k and b in k else None

            vendor_legs = {}
            for lag in OFFSETS:
                at = {j: vendor.get(clock + (j + lag) * 60) for j in (0, 15, 75)}
                vendor_legs[str(lag)] = {
                    "first_15m_pips": (at[15] - at[0]) / PIP
                    if at[0] is not None and at[15] is not None
                    else None,
                    "following_60m_pips": (at[75] - at[15]) / PIP
                    if at[15] is not None and at[75] is not None
                    else None,
                }

            report["events"].append(
                dict(
                    release_utc=dt.isoformat(),
                    panel=panel,
                    public_trades_in_window=n,
                    pages=urls,
                    european_summer=bool(dt.astimezone(ZoneInfo("Europe/London")).dst()),
                    focal=dt.date().isoformat() in CASES,
                    external_first_15m_pips=movement(0, 15),
                    external_following_60m_pips=movement(15, 75),
                    quote_midpoint_legs_by_candidate_offset=vendor_legs,
                    offsets_all=compare(clock, k, vendor, False),
                    offsets_excluding_first_five_minutes=compare(clock, k, vendor, True),
                )
            )
    if not args.fetch:
        if not args.output:
            raise ValueError("new output path required")
        save(args.output, report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--fetch", action="store_true")
    for name in ("earlier", "primary", "output"):
        parser.add_argument("--" + name, type=Path)
    run(parser.parse_args())

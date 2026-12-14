"""Write an explicitly SYNTHETIC M1 history folder in the fetcher's format.

For tests and pipeline development only. Prices are a seeded random walk with
weekend closures, a 21:00-23:00 UTC rollover spread widening and a few injected
gaps. Never use its output as market evidence.
"""

import argparse
import hashlib
import json
import random
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from tools.research import fetch_history as fh

START_POINTS = {
    "EURUSD": 110_000,
    "USDJPY": 140_000,
    "GBPUSD": 127_000,
    "AUDUSD": 67_000,
    "NZDUSD": 61_000,
    "USDCAD": 135_000,
    "USDCHF": 90_000,
    "XAUUSD": 2_000_000,
}
BASE_SPREAD = {"EURUSD": 6, "USDJPY": 8, "GBPUSD": 9, "AUDUSD": 8, "XAUUSD": 300}
STEP = {"EURUSD": 4.0, "USDJPY": 5.0, "XAUUSD": 150.0}  # points per minute, standard deviation


def trading(moment):
    weekday, hour = moment.weekday(), moment.hour
    if weekday == 5:
        return False
    if weekday == 6:
        return hour >= 22
    if weekday == 4:
        return hour < 21
    return True


def generate(symbol, start, end, seed, persistence=0.999):
    rng = random.Random(f"{seed}/{symbol}")
    price = float(START_POINTS[symbol])
    moment = datetime(start.year, start.month, start.day, tzinfo=UTC)
    stop = datetime(end.year, end.month, end.day, tzinfo=UTC) + timedelta(days=1)
    rows, drift, gap_until = [], 0.0, None
    while moment < stop:
        if trading(moment):
            if gap_until and moment < gap_until:
                moment += timedelta(minutes=1)
                continue
            if rng.random() < 0.00002:
                gap_until = moment + timedelta(minutes=rng.randint(5, 90))
            drift = persistence * drift + (rng.gauss(0, 0.02) if persistence else 0.0)
            path = [price]
            for _ in range(4):
                path.append(path[-1] + rng.gauss(drift, STEP.get(symbol, 4.0) / 2))
            o, c = round(path[0]), round(path[-1])
            h, lo = round(max(path)), round(min(path))
            spread = BASE_SPREAD.get(symbol, 10) + rng.randint(0, 3)
            if 21 <= moment.hour < 23:
                spread *= 4
            minute = int(moment.timestamp())
            rows.append(
                (minute, o, h, lo, c, o + spread, h + spread, lo + spread, c + spread, 1.0, 1.0)
            )
            price = path[-1]
        moment += timedelta(minutes=1)
    return rows


def write(out, start, end, symbols=("EURUSD", "USDJPY"), seed=7, persistence=0.999):
    out = Path(out)
    manifest = {
        "schema": fh.SCHEMA,
        "files": {},
        "provenance": "SYNTHETIC",
        "columns": list(fh.COLUMNS),
        "fetcher_sha256": None,
    }
    for symbol in symbols:
        rows = generate(symbol, start, end, seed, persistence)
        for first, last in fh.months(start, end):
            lo = int(datetime(first.year, first.month, first.day, tzinfo=UTC).timestamp())
            hi = int(datetime(last.year, last.month, last.day, tzinfo=UTC).timestamp()) + 86_400
            part = [r for r in rows if lo <= r[0] < hi]
            payload = fh.encode(part)
            key = f"synthetic/{symbol}/{first:%Y-%m}.csv.gz"
            (out / key).parent.mkdir(parents=True, exist_ok=True)
            (out / key).write_bytes(payload)
            manifest["files"][key] = {
                "source": "synthetic",
                "symbol": symbol,
                "first_day": date(first.year, first.month, 1).isoformat(),
                "last_day": last.isoformat(),
                "rows": len(part),
                "first_minute_utc": part[0][0] if part else None,
                "last_minute_utc": part[-1][0] if part else None,
                "ask_basis": "SYNTHETIC",
                "sha256": hashlib.sha256(payload).hexdigest(),
                "bytes": len(payload),
            }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", required=True)
    p.add_argument("--start", type=date.fromisoformat, default=date(2018, 1, 1))
    p.add_argument("--end", type=date.fromisoformat, default=date(2018, 3, 31))
    p.add_argument("--seed", type=int, default=7)
    args = p.parse_args()
    write(args.out, args.start, args.end, seed=args.seed)


if __name__ == "__main__":
    main()

"""Independent civil-clock comparison with GMO Coin's historical fiat FX bid candles."""

import argparse
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.request import urlopen

import numpy as np

ORIGIN = "https://forex-api.coin.z.com/public/v1/klines"
CACHE = Path(".local/stable-session-clock")
LAGS = (-3600000, -60000, 0, 60000, 3600000)
HOURS = (2, 9, 15)


def read_day(symbol, day, fetch=False):
    if symbol not in {"EURUSD", "USDJPY"} or not date(2023, 11, 1) <= day < date(2024, 2, 1):
        raise ValueError("outside locked research sources")
    name = symbol[:3] + "_" + symbol[3:]
    path = CACHE / f"gmo-bid-{symbol}-{day.isoformat()}.json"
    source = f"{ORIGIN}?symbol={name}&priceType=BID&interval=1min&date={day:%Y%m%d}"
    if fetch and not path.exists():
        with urlopen(source, timeout=25) as response:
            raw = response.read(500001)
        payload = json.loads(raw)
        if len(raw) > 500000 or payload.get("status") != 0:
            raise ValueError(f"unexpected GMO response for {symbol} {day}")
        with path.open("xb") as stream:
            stream.write(raw)
        time.sleep(0.45)
    raw = path.read_bytes()
    payload = json.loads(raw)
    if payload.get("status") != 0:
        raise ValueError("unusable saved quote data")
    rows = payload["data"]
    times = np.array([int(r["openTime"]) + 60000 for r in rows], dtype="i8")
    closes = np.array([float(r["close"]) for r in rows])
    midnight = int(datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp()) * 1000
    if len(rows) and (
        np.any(times % 60000)
        or np.any(np.diff(times) <= 0)
        or times[0] <= midnight - 3 * 3600000
        or times[-1] > midnight + 21 * 3600000
        or not np.isfinite(closes).all()
        or np.any(closes <= 0)
    ):
        raise ValueError("invalid GMO public BID candle day or price")
    return times, closes, {"url": source, "sha256": hashlib.sha256(raw).hexdigest()}


def civil_check(symbol, day, native_time, native_bid):
    times, closes, src = read_day(symbol, day)
    start = int(datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp()) * 1000
    pieces = []
    for hour in HOURS:
        grid = start + hour * 3600000 + np.arange(0, 3600000, 60000)
        # GMO's openTime denotes candle start. A close belongs to the NEXT edge;
        # the native sample is strictly before that edge.
        ref = np.full(len(grid), np.nan)
        if len(times):
            ix = np.searchsorted(times, grid).clip(max=len(times) - 1)
            equal = times[ix] == grid
            ref[equal] = closes[ix[equal]]
        paths = [ref]
        for lag in LAGS:
            ix = np.searchsorted(native_time, grid + lag, side="left") - 1
            ready = (ix >= 0) & (grid + lag - native_time[ix] <= 60000)
            paths.append(np.where(ready, native_bid[ix], np.nan))
        levels = np.asarray(paths)
        change = np.diff(levels, axis=1)
        pieces.append(change[:, np.isfinite(change).all(axis=0)])
    sample = np.hstack(pieces)
    corr = [
        round(float(np.corrcoef(sample[0], row)[0, 1]), 6)
        if sample.shape[1] >= 3 and min(np.std(sample[0]), np.std(row)) > 1e-14
        else None
        for row in sample[1:]
    ]
    passed = (
        all(c is not None for c in corr)
        and sample.shape[1] >= 40
        and min(p.shape[1] for p in pieces) >= 10
        and corr[2] >= 0.4
        and corr[2] >= max(corr[:2] + corr[3:]) + 0.15
    )
    return {
        **src,
        "matched": sample.shape[1],
        "return_correlations": corr,
        "matched_per_hour": [p.shape[1] for p in pieces],
        "passed": passed,
    }


def fetch_pair(symbol):
    start = date(2023, 11, 1)
    for i in range((date(2024, 2, 1) - start).days):
        day = start + timedelta(days=i)
        if day.weekday() < 5:
            read_day(symbol, day, True)
    print(symbol, "download complete", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", required=True)
    parser.parse_args()
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(fetch_pair, ("EURUSD", "USDJPY")))

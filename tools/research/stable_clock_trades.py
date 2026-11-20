"""Check ordinary-date native quote civil labels against separately published Kraken trades."""

import argparse
import hashlib
import json
import time
from datetime import UTC, datetime
from urllib.request import urlopen

import numpy as np

from tools.research.stable_clock import CACHE, EVIDENCE, HASHES, marks, native

ORIGIN = "https://api.kraken.com/0/public/Trades"
DAYS = (9, 16, 30)  # Tuesdays not selected by P&L; only Jan 2024.
IDS = {"EURUSD": "ZEURZUSD", "USDJPY": "ZUSDZJPY"}


def page(symbol, cursor, fetch):
    source = f"{ORIGIN}?pair={symbol}&since={cursor}&count=500"
    path = CACHE / f"kraken-{symbol}-{cursor}.json"
    if not path.exists() and fetch:
        with urlopen(source, timeout=25) as response:
            raw = response.read(500001)
        if len(raw) > 500000 or json.loads(raw)["error"]:
            raise ValueError("unexpected public trade page")
        with path.open("xb") as stream:
            stream.write(raw)
        time.sleep(1.1)
    raw = path.read_bytes()
    payload = json.loads(raw)
    if payload["error"] or set(payload["result"]) != {IDS[symbol], "last"}:
        raise ValueError("unexpected pair")
    return payload["result"], hashlib.sha256(raw).hexdigest()


def aligned_returns(trades, quotes, grid, lags, trade_age, quote_age):
    paths = [marks(trades, grid, trade_age)]
    paths.extend(marks(quotes, grid + delta, quote_age) for delta in lags)
    changes = np.diff(np.asarray(paths), axis=1)
    changes = changes[:, np.isfinite(changes).all(axis=0)]
    return changes.shape[1], [
        round(float(np.corrcoef(changes[0], row)[0, 1]), 6)
        if len(row) >= 3 and min(np.std(changes[0]), np.std(row)) > 1e-14
        else None
        for row in changes[1:]
    ]


def compare(symbol, day, quotes, fetch):
    start = int(datetime(2024, 1, day, 9, tzinfo=UTC).timestamp()) * 1000
    stop = start + 7200000
    cursor = (start - 120000) * 1000000
    trades, pages = {}, []
    for _ in range(15):
        data, digest = page(symbol, cursor, fetch)
        pages.append({"since": str(cursor), "sha256": digest})
        rows = data[IDS[symbol]]
        if not rows or int(data["last"]) <= cursor:
            raise ValueError("incomplete Kraken history")
        for row in rows:
            ms = int(float(row[2]) * 1000)
            if start - 120000 <= ms < stop:
                key = (ms, int(row[6]))
                price = float(row[0])
                if price <= 0 or not np.isfinite(price) or trades.get(key, price) != price:
                    raise ValueError("invalid or conflicting trade")
                trades[key] = price
        if float(rows[-1][2]) * 1000 >= stop:
            break
        cursor = int(data["last"])
    else:
        raise ValueError("pagination limit")
    keys = sorted(trades)
    correlations = [None] * 3
    fine_lags = (-2000, -1000, -500, 0, 500, 1000, 2000)
    second_count, second_scores = 0, [None] * len(fine_lags)
    n = 0
    if keys:
        tape = np.array([x[0] for x in keys]), np.array([trades[k] for k in keys])
        n, correlations = aligned_returns(
            tape, quotes, np.arange(start, stop + 1, 60000), (-3600000, 0, 3600000), 120000, 60000
        )
        second_count, second_scores = aligned_returns(
            tape, quotes, np.arange(start, stop + 1, 1000), fine_lags, 2000, 2000
        )
    return {
        "date": f"2024-01-{day:02}",
        "unique_trades_including_warmup": len(keys),
        "common_minute_returns": n,
        "return_correlation_by_lag": correlations,
        "common_second_returns": second_count,
        "second_return_lags_ms": fine_lags,
        "second_return_correlations": second_scores,
        "pages": pages,
    }


def run(fetch):
    results = {}
    for symbol in HASHES:
        (ts, bid, ask), _ = native(symbol, "202401", False)
        quotes = ts, (bid + ask) / 2
        results[symbol] = [compare(symbol, day, quotes, fetch) for day in DAYS]
    return {
        "source": ORIGIN,
        "pairs": results,
        "utc_hours": [9, 11],
        "candidate_native_quote_shifts_minutes": [-60, 0, 60],
        "description": (
            "Separate exchange fiat time-and-sales vs native quote midpoints. Same matched minute "
            "changes at every shift; quote age <=1 minute, trade age <=2 minutes. "
            "The one-second sensitivity requires both source ages <=2 seconds. "
            "A sparse or weak result is inconclusive. This check does not verify subsecond "
            "execution or time when a historical subscriber received a quote."
        ),
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--fetch", action="store_true")
    obj = run(cli.parse_args().fetch)
    out = EVIDENCE / "stable-clock-fiat-tape-january-2024.json"
    out.write_bytes((json.dumps(obj, indent=2, allow_nan=False) + "\n").encode())

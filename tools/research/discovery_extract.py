"""Read-only extraction of exposed training, independent of cached chart bars.

No broker imports, credentials or network calls. A fresh output directory is required.
Minute buckets end 250 ms before a decision boundary, so even their final quote
has the declared modeled availability delay. Missing minutes stay missing.
"""

import argparse
import csv
import gzip
import hashlib
import json
import math
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path


def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def ms(value):
    return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000)


def save(path, value):
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write("\n")


def extract(history, plan_path, output):
    plan = json.loads(plan_path.read_text())
    output.mkdir(parents=True, exist_ok=False)
    receipts = []
    found = set()
    for descriptor in sorted(history.glob("*/acquired-index.json")):
        spec = json.loads(descriptor.read_text())
        symbol = spec["experiment"]["symbol"]
        if symbol not in plan["symbols"]:
            continue
        if symbol in found:
            raise ValueError("ambiguous source for symbol")
        found.add(symbol)
        index = descriptor.parent / spec["index_file"]
        before = sha(index)
        if before != plan["symbols"][symbol] or before != spec["index_sha256"]:
            raise ValueError("source fingerprint changed")
        start, end = ms(plan["start"]), ms(plan["end"])
        if (
            not ms(spec["experiment"]["start"])
            <= start
            < end
            <= ms(spec["experiment"]["training_end"])
        ):
            raise ValueError("discovery must stay inside exposed training")
        db = sqlite3.connect(index.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA cache_size=-8192")
        target = output / f"{symbol}-minutes.csv.gz"
        stats = Counter()
        delay = plan["availability_delay_ms"]
        previous = None
        bucket = None
        row = None
        minute_rows, first_quotes = [], {}
        with gzip.open(target, "xt", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(
                [
                    "at_ms",
                    "last_ms",
                    "bid",
                    "ask",
                    "mid_high",
                    "mid_low",
                    "rows",
                    "exit_first_ms",
                    "exit_bid",
                    "exit_ask",
                ]
            )
            for seq, at, bid, ask in db.execute(
                "SELECT seq,at_ms,bid,ask FROM ticks WHERE at_ms>=? AND at_ms<? ORDER BY at_ms,seq",
                (start, end),
            ):
                b, a = float(bid), float(ask)
                if not (math.isfinite(b) and math.isfinite(a) and 0 < b <= a):
                    raise ValueError("invalid source quote")
                if previous is not None and (at, seq) <= previous:
                    raise ValueError("source order violation")
                stats["rows"] += 1
                stats["timestamp_ties"] += previous is not None and at == previous[0]
                previous = (at, seq)
                first_quotes.setdefault(at // 60000 * 60000, (at, b, a))
                key = (at + delay) // 60000
                if key != bucket:
                    if row is not None:
                        minute_rows.append(row)
                        stats["observed_minutes"] += 1
                    bucket = key
                    row = [(key + 1) * 60000, at, b, a, (b + a) / 2, (b + a) / 2, 1]
                else:
                    row[1:4] = [at, b, a]
                    row[4] = max(row[4], (b + a) / 2)
                    row[5] = min(row[5], (b + a) / 2)
                    row[6] += 1
            if row is not None:
                minute_rows.append(row)
                stats["observed_minutes"] += 1
            for minute in minute_rows:
                writer.writerow(minute + list(first_quotes.get(minute[0], (0, 0, 0))))
        db.close()
        if sha(index) != before:
            raise ValueError("source changed during read")
        receipt = dict(
            symbol=symbol,
            index_sha256=before,
            descriptor_sha256=sha(descriptor),
            minute_file_sha256=sha(target),
            source_unchanged=True,
            **stats,
        )
        receipts.append(receipt)
        print(json.dumps(receipt), flush=True)
    if found != set(plan["symbols"]):
        raise ValueError("missing required source")
    save(
        output / "extraction.json",
        dict(
            plan_sha256=sha(plan_path),
            sources=receipts,
            extractor_sha256=sha(__file__),
            trading_enabled=False,
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--history", type=Path, required=True)
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    extract(a.history, a.plan, a.output)

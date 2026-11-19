"""Independent single-pass bucket verification of every retained path window.

No extractor imports; exact Decimal quote conversion, no rolling deque. Read-only
SQLite and no networking. This verifies all available path windows, including
missing states, rather than a hindsight-selected profitable sample.
"""

import argparse
import csv
import gzip
import hashlib
import json
import math
import sqlite3
from decimal import Decimal
from pathlib import Path


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def verify(history, features, plan_path, output):
    plan = json.loads(plan_path.read_text())
    receipt = json.loads((features / "extraction.json").read_text())
    assert receipt["plan_sha256"] == digest(plan_path)
    result = dict(
        schema="raw-quote-path-verification/1",
        verifier_sha256=digest(Path(__file__)),
        extraction_sha256=digest(features / "extraction.json"),
        trading_enabled=False,
        checks=[],
    )
    for descriptor in sorted(history.glob("*/acquired-index.json")):
        spec = json.loads(descriptor.read_text())
        symbol = spec["experiment"]["symbol"]
        if symbol not in plan["source_sha256"]:
            continue
        source = descriptor.parent / spec["index_file"]
        assert digest(source) == plan["source_sha256"][symbol]
        feature_file = features / f"{symbol}-path.csv.gz"
        ref = next(r for r in receipt["sources"] if r["symbol"] == symbol)
        assert digest(feature_file) == ref["file_sha256"]
        with gzip.open(feature_file, "rt", encoding="utf-8") as stream:
            expected = {int(r["at_ms"]): r for r in csv.DictReader(stream)}
        start = min(expected)
        end = max(expected) + 900000
        buckets = {}
        count = 0
        previous = None
        db = sqlite3.connect(source.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA cache_size=-8192")
        for seq, at, bid, ask in db.execute(
            "SELECT seq,at_ms,bid,ask FROM ticks WHERE at_ms>=? AND at_ms<? ORDER BY at_ms,seq",
            (start, end),
        ):
            assert previous is None or (at, seq) > previous
            previous = (at, seq)
            b, a = Decimal(str(bid)), Decimal(str(ask))
            assert 0 < b <= a
            twice_mid = (b + a) * 100000000
            assert twice_mid == int(twice_mid)
            mid = int(twice_mid)
            target = ((at + 250) // 900000 + 1) * 900000
            lower = target - 250 - 900000
            slot = (at - lower) // 60000
            if target not in buckets:
                buckets[target] = dict(
                    first=at,
                    last=at,
                    first_mid=mid,
                    last_mid=mid,
                    count=1,
                    travel=0,
                    changes=0,
                    reversals=0,
                    sign=0,
                    mask=1 << slot,
                    gap=0,
                )
            else:
                r = buckets[target]
                delta = mid - r["last_mid"]
                if delta:
                    sign = 1 if delta > 0 else -1
                    r["changes"] += 1
                    r["reversals"] += r["sign"] != 0 and sign != r["sign"]
                    r["sign"] = sign
                    r["travel"] += abs(delta)
                r["gap"] = max(r["gap"], at - r["last"])
                r["last"], r["last_mid"] = at, mid
                r["count"] += 1
                r["mask"] |= 1 << slot
            count += 1
        db.close()
        valid = 0
        for at, expect in expected.items():
            r = buckets.get(at)
            if r is None or r["count"] < 3:
                state = "too_few_quotes"
            elif r["mask"] != (1 << 15) - 1:
                state = "missing_minute"
            elif max(r["gap"], r["first"] - (at - 250 - 900000), at - 250 - r["last"]) > 60000:
                state = "quote_gap"
            elif r["changes"] < 2:
                state = "too_few_price_changes"
            else:
                state = "valid"
            assert state == expect["state"], (symbol, at, state, expect["state"])
            if state == "valid":
                valid += 1
                assert math.isclose(
                    (r["last_mid"] - r["first_mid"]) / r["travel"],
                    float(expect["efficiency"]),
                    abs_tol=1e-14,
                )
                assert math.isclose(
                    r["reversals"] / (r["changes"] - 1),
                    float(expect["reversal_frequency"]),
                    abs_tol=1e-14,
                )
                for key, field in (
                    ("count", "quotes"),
                    ("changes", "changes"),
                    ("reversals", "reversals"),
                    ("first", "first_ms"),
                    ("last", "last_ms"),
                ):
                    assert r[key] == int(expect[field])
        assert count == ref["counts"]["source_rows"]
        assert digest(source) == plan["source_sha256"][symbol]
        result["checks"].append(
            dict(
                symbol=symbol,
                source_rows=count,
                windows_checked=len(expected),
                valid_windows=valid,
                rejected_windows=len(expected) - valid,
                source_unchanged=True,
            )
        )
        print(json.dumps(result["checks"][-1]), flush=True)
    assert len(result["checks"]) == 2
    with output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--history", type=Path, required=True)
    p.add_argument("--features", type=Path, required=True)
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    verify(a.history, a.features, a.plan, a.output)

"""Causal quote-path extraction from read-only original SQLite history."""

import argparse
import csv
import gzip
import json
import math
import sqlite3
from collections import Counter, deque
from pathlib import Path

from tools.research.discovery_extract import ms, save, sha


def path_features(quotes, cutoff, window=900000):
    """quotes: sorted (at_ms, sequence, twice-mid integer) strictly inside window."""
    lower = cutoff - window
    if any(not lower <= q[0] < cutoff for q in quotes):
        raise ValueError("quote outside available window")
    if any(quotes[i][:2] >= quotes[i + 1][:2] for i in range(len(quotes) - 1)):
        raise ValueError("unstable quote ordering")
    if len(quotes) < 3:
        return None, "too_few_quotes"
    if len({(q[0] - lower) // 60000 for q in quotes}) != 15:
        return None, "missing_minute"
    gaps = [quotes[0][0] - lower, cutoff - quotes[-1][0]]
    gaps += [b[0] - a[0] for a, b in zip(quotes, quotes[1:], strict=False)]
    if max(gaps) > 60000:
        return None, "quote_gap"
    changes = [b[2] - a[2] for a, b in zip(quotes, quotes[1:], strict=False) if b[2] != a[2]]
    if len(changes) < 2:
        return None, "too_few_price_changes"
    travel = sum(abs(d) for d in changes)
    reversals = sum((a > 0) != (b > 0) for a, b in zip(changes, changes[1:], strict=False))
    return dict(
        efficiency=(quotes[-1][2] - quotes[0][2]) / travel,
        reversal_frequency=reversals / (len(changes) - 1),
        quotes=len(quotes),
        changes=len(changes),
        reversals=reversals,
        max_gap_ms=max(gaps),
        first_ms=quotes[0][0],
        last_ms=quotes[-1][0],
    ), "valid"


def extract(history, plan_path, output):
    plan = json.loads(plan_path.read_text())
    output.mkdir(parents=True, exist_ok=False)
    start, end = ms(plan["start"]), ms(plan["end"])
    targets = range(start, end, plan["cadence_minutes"] * 60000)
    found = set()
    receipts = []
    for descriptor in sorted(history.glob("*/acquired-index.json")):
        spec = json.loads(descriptor.read_text())
        symbol = spec["experiment"]["symbol"]
        if symbol not in plan["horizons_minutes"]:
            continue
        if symbol in found:
            raise ValueError("ambiguous source")
        found.add(symbol)
        index = descriptor.parent / spec["index_file"]
        before = sha(index)
        if before != plan["source_sha256"][symbol] or before != spec["index_sha256"]:
            raise ValueError("source fingerprint changed")
        assert (
            ms(spec["experiment"]["start"]) <= start < end <= ms(spec["experiment"]["training_end"])
        )
        db = sqlite3.connect(index.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA cache_size=-8192")
        queue = deque()
        target_iter = iter(targets)
        target = next(target_iter, None)
        delay = plan["availability_delay_ms"]
        previous = None
        stats = Counter()
        path = output / f"{symbol}-path.csv.gz"
        with gzip.open(path, "xt", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(
                [
                    "at_ms",
                    "efficiency",
                    "reversal_frequency",
                    "quotes",
                    "changes",
                    "reversals",
                    "max_gap_ms",
                    "first_ms",
                    "last_ms",
                    "state",
                ]
            )

            def flush(at, delay=delay, queue=queue, stats=stats, writer=writer):
                cutoff = at - delay
                while queue and queue[0][0] < cutoff - plan["path_window_ms"]:
                    queue.popleft()
                feature, state = path_features(list(queue), cutoff, plan["path_window_ms"])
                stats[state] += 1
                writer.writerow(
                    [
                        at,
                        *(
                            [
                                feature[k]
                                for k in (
                                    "efficiency",
                                    "reversal_frequency",
                                    "quotes",
                                    "changes",
                                    "reversals",
                                    "max_gap_ms",
                                    "first_ms",
                                    "last_ms",
                                )
                            ]
                            if feature
                            else [""] * 8
                        ),
                        state,
                    ]
                )

            for seq, at, bid, ask in db.execute(
                "SELECT seq,at_ms,bid,ask FROM ticks WHERE at_ms>=? AND at_ms<? ORDER BY at_ms,seq",
                (start, end),
            ):
                while target is not None and at >= target - delay:
                    flush(target)
                    target = next(target_iter, None)
                b, a = float(bid), float(ask)
                if not all(math.isfinite(p) for p in (b, a)) or not 0 < b <= a:
                    raise ValueError("invalid quote")
                scale = plan["quote_integer_scale"]
                ib, ia = round(b * scale), round(a * scale)
                if abs(ib / scale - b) > 1e-12 * max(1, b) or abs(ia / scale - a) > 1e-12 * max(
                    1, a
                ):
                    raise ValueError("quote precision exceeds pinned integer scale")
                if previous is not None and (at, seq) <= previous:
                    raise ValueError("source order violation")
                previous = (at, seq)
                queue.append((at, seq, ib + ia))
                while queue and queue[0][0] < at - plan["path_window_ms"]:
                    queue.popleft()
                stats["source_rows"] += 1
            while target is not None:
                flush(target)
                target = next(target_iter, None)
        db.close()
        assert sha(index) == before
        receipts.append(
            dict(
                symbol=symbol,
                index_sha256=before,
                file_sha256=sha(path),
                source_unchanged=True,
                counts=dict(stats),
            )
        )
        print(json.dumps(receipts[-1]), flush=True)
    assert found == set(plan["horizons_minutes"])
    save(
        output / "extraction.json",
        dict(
            plan_sha256=sha(plan_path),
            program_sha256=sha(__file__),
            sources=receipts,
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

"""Build development minutes and 15-minute path features from monthly quote ZIPs.

All source archives remain private. HistData times use fixed EST. The split is
enforced on the timestamp field before parsing prices from the boundary archive.
"""

import argparse
import csv
import gzip
import io
import json
import tempfile
import zipfile
from datetime import UTC, datetime, timedelta
from itertools import islice
from pathlib import Path

import numpy as np

from tools.research.discovery_extract import sha

MINUTE = 60_000
WINDOW = 15 * MINUTE
DELAY = 250
START = datetime(2024, 1, 1, tzinfo=UTC)
END = datetime(2025, 10, 1, tzinfo=UTC)
FIRST = int(START.timestamp() * 1000)
STOP = int(END.timestamp() * 1000)
SOURCE_CUT = (END - timedelta(hours=5)).strftime("%Y%m%d %H%M%S000").encode("ascii")
MINUTE_HEADER = (
    "at_ms last_ms bid ask mid_high mid_low rows exit_first_ms exit_bid exit_ask".split()
)
PATH_HEADER = (
    "at_ms efficiency reversal_frequency quotes changes reversals max_gap_ms first_ms last_ms state"
).split()
TIME_DTYPE = np.dtype(
    [
        ("day", "S8"),
        ("space", "S1"),
        ("hour", "S2"),
        ("minute", "S2"),
        ("second", "S2"),
        ("ms", "S3"),
    ]
)


def month_ticks(path, symbol, month, receipt):
    if (receipt["symbol"], receipt["month"], receipt["sha256"]) != (symbol, month, sha(path)):
        raise ValueError(f"source identity or fingerprint mismatch for {path.name}")
    expected = f"DAT_ASCII_{symbol}_T_{month}.csv"
    first_day = datetime.strptime(month + "01", "%Y%m%d").replace(tzinfo=UTC)
    month_clock = int((first_day + timedelta(hours=5)).timestamp() * 1000)
    days_in_month = (
        (first_day.replace(day=28) + timedelta(days=4)).replace(day=1) - first_day
    ).days
    columns = ([], [], [])
    cut_rows = 0
    with zipfile.ZipFile(path) as archive:
        if [n for n in archive.namelist() if n.lower().endswith(".csv")] != [expected]:
            raise ValueError(f"unexpected archive member in {path.name}")
        with archive.open(expected) as stream:
            while lines := list(islice(stream, 150000)):
                if month == "202509":
                    keep = [line for line in lines if line[:18] < SOURCE_CUT]
                    cut_rows += len(lines) - len(keep)
                    lines = keep
                if not lines:
                    continue
                raw = np.loadtxt(
                    io.BytesIO(b"".join(lines)),
                    delimiter=",",
                    ndmin=1,
                    dtype=[("t", "S18"), ("b", "f8"), ("a", "f8"), ("v", "f8")],
                )
                parts = np.ascontiguousarray(raw["t"]).view(TIME_DTYPE)
                date = parts["day"].astype("i8")
                if np.any(date // 100 != int(month)):
                    raise ValueError("timestamp month mismatch")
                day = date % 100
                hour, minute, second, subsecond = (
                    parts[k].astype("i8") for k in ("hour", "minute", "second", "ms")
                )
                if (
                    np.any(parts["space"] != b" ")
                    or np.any((day < 1) | (day > days_in_month))
                    or np.any((hour < 0) | (hour > 23))
                    or np.any((minute < 0) | (minute > 59))
                    or np.any((second < 0) | (second > 59))
                    or np.any((subsecond < 0) | (subsecond > 999))
                ):
                    raise ValueError("timestamp fields invalid")
                at = (
                    month_clock
                    + ((((day - 1) * 24 + hour) * 60 + minute) * 60 + second) * 1000
                    + subsecond
                )
                if np.any((at < FIRST) | (at >= STOP)):
                    raise ValueError("timestamp outside predeclared development slice")
                if not all(np.isfinite(raw[k]).all() for k in ("b", "a", "v")):
                    raise ValueError("nonfinite source")
                if np.any((raw["b"] <= 0) | (raw["a"] < raw["b"]) | (raw["v"] < 0)):
                    raise ValueError("invalid historical quote")
                for store, value in zip(columns, (at, raw["b"], raw["a"]), strict=True):
                    store.append(value.copy())
    at, bid, ask = (np.concatenate(c) for c in columns)
    reverse_count = int(np.count_nonzero(np.diff(at) < 0))
    if reverse_count:
        indices = np.argsort(at, kind="stable")
        at, bid, ask = at[indices], bid[indices], ask[indices]
    return (at, bid, ask), cut_rows, reverse_count


def boundaries(groups):
    return np.r_[0, np.flatnonzero(np.diff(groups)) + 1]


def path_rows(arrays, writer):
    at, bid, ask = arrays
    changes_checked = []
    for price in (bid, ask):
        integer = np.rint(price * 10**8).astype("i8")
        if np.any(np.abs(integer / 10**8 - price) > 1e-12 * np.maximum(1, price)):
            raise ValueError("source precision exceeds price scale")
        changes_checked.append(integer)
    twice_mid = changes_checked[0] + changes_checked[1]
    window = (at + DELAY) // WINDOW
    starts = boundaries(window)
    count = valid = 0
    for lo, hi in zip(starts, np.r_[starts[1:], len(at)], strict=True):
        decision = int((window[lo] + 1) * WINDOW)
        if decision >= STOP:
            continue
        count += 1
        lower = decision - DELAY - WINDOW
        times, mids = at[lo:hi], twice_mid[lo:hi]
        bucket_ids = (times - lower) // MINUTE
        if len(times) < 3:
            state = "too_few_quotes"
        elif np.unique(bucket_ids).size != 15:
            state = "missing_minute"
        else:
            gap = max(times[0] - lower, decision - DELAY - times[-1], np.diff(times).max())
            differences = np.diff(mids)
            changes = differences[differences != 0]
            if gap > MINUTE:
                state = "quote_gap"
            elif len(changes) < 2:
                state = "too_few_price_changes"
            else:
                signs = changes > 0
                reversals = np.count_nonzero(signs[1:] != signs[:-1])
                writer.writerow(
                    [
                        decision,
                        (mids[-1] - mids[0]) / np.abs(changes).sum(),
                        reversals / (len(changes) - 1),
                        len(times),
                        len(changes),
                        reversals,
                        gap,
                        times[0],
                        times[-1],
                        "valid",
                    ]
                )
                valid += 1
                continue
        writer.writerow([decision, *([""] * 8), state])
    return count, valid


def aggregate(arrays, writer):
    at, bid, ask = arrays
    keys = (at + DELAY) // MINUTE
    lo = boundaries(keys)
    hi = np.r_[lo[1:], len(at)]
    last = hi - 1
    midpoint = (bid + ask) / 2
    # Keep endpoint quotes separate until both adjacent archives have been processed.
    minute = np.column_stack(
        (
            (keys[lo] + 1) * MINUTE,
            at[last],
            bid[last],
            ask[last],
            np.maximum.reduceat(midpoint, lo),
            np.minimum.reduceat(midpoint, lo),
            hi - lo,
        )
    )
    return minute, path_rows(arrays, writer)


def prepare_symbol(cache, destination, symbol, months):
    minute_out = destination / f"{symbol}-minutes.csv.gz"
    path_out = destination / f"{symbol}-path.csv.gz"
    minutes, endpoints, sources = [], [], []
    carry = None
    tick_count = path_count = valid = reverse_count = excluded = 0
    first = last = None
    with gzip.open(path_out, "xt", encoding="utf-8", newline="", compresslevel=3) as stream:
        writer = csv.writer(stream)
        writer.writerow(PATH_HEADER)
        for month in months:
            archive = cache / f"{symbol}-{month}.zip"
            receipt = json.loads(archive.with_suffix(".json").read_text())
            arrays, cut, reversals = month_ticks(archive, symbol, month, receipt)
            at, bid, ask = arrays
            if last is not None and last >= int(at[0]):
                raise ValueError("source archive chronology")
            first = int(at[0]) if first is None else first
            last = int(at[-1])
            tick_count += len(at)
            excluded += cut
            reverse_count += reversals
            raw_minute = at // MINUTE
            lo = boundaries(raw_minute)
            endpoints.append(np.column_stack((raw_minute[lo] * MINUTE, at[lo], bid[lo], ask[lo])))
            if carry is not None:
                arrays = tuple(np.concatenate((a, b)) for a, b in zip(carry, arrays, strict=True))
            all_at = arrays[0]
            last_window = ((all_at[-1] + DELAY) // WINDOW) * WINDOW - DELAY
            split = int(np.searchsorted(all_at, last_window))
            carry = tuple(x[split:].copy() for x in arrays)
            minute, (n, v) = aggregate(tuple(x[:split] for x in arrays), writer)
            minutes.append(minute)
            path_count += n
            valid += v
            sources.append(
                dict(
                    month=month,
                    archive_sha256=receipt["sha256"],
                    bytes=receipt["bytes"],
                    source_url=receipt["source_url"],
                    dev_ticks=len(at),
                    timestamp_reversals=reversals,
                    cut_rows=cut,
                )
            )
            print(f"{symbol} {month} prepared", flush=True)
        minute, (n, v) = aggregate(carry, writer)
        minutes.append(minute)
        path_count += n
        valid += v
    minutes, exits = np.concatenate(minutes), np.concatenate(endpoints)
    if np.any(np.diff(minutes[:, 0]) <= 0) or np.any(np.diff(exits[:, 0]) <= 0):
        raise ValueError("duplicate minute label or endpoint across archives")
    minutes = minutes[minutes[:, 0] < STOP]
    positions = np.minimum(np.searchsorted(exits[:, 0], minutes[:, 0]), len(exits) - 1)
    selected = exits[positions, 1:].copy()
    selected[exits[positions, 0] != minutes[:, 0], :] = 0
    with gzip.open(minute_out, "xt", encoding="utf-8", newline="", compresslevel=3) as stream:
        writer = csv.writer(stream)
        writer.writerow(MINUTE_HEADER)
        for m, e in zip(minutes, selected, strict=True):
            writer.writerow([int(m[0]), int(m[1]), *m[2:6], int(m[6]), int(e[0]), *e[1:]])
    return dict(
        symbol=symbol,
        months=months,
        archives=sources,
        first_ms=first,
        last_ms=last,
        ticks=tick_count,
        timestamp_reversals_stably_sorted=reverse_count,
        boundary_rows_skipped_before_prices=excluded,
        minute_rows=len(minutes),
        observed_path_windows=path_count,
        valid_paths=valid,
        minute_sha256=sha(minute_out),
        path_sha256=sha(path_out),
    )


def main(root, destination, last_month):
    if destination.exists():
        raise FileExistsError(destination)
    months = [
        f"{y}{m:02}" for y in (2024, 2025) for m in range(1, 13) if f"{y}{m:02}" <= last_month
    ]
    if last_month not in months or last_month > "202509":
        raise ValueError("invalid development end")
    destination.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="preparing-", dir=destination.parent))
    receipt = dict(
        schema="context-histdata-preparation/1",
        program_sha256=sha(__file__),
        source_clock="fixed EST (UTC-5)",
        prices="historical top of book",
        release_cut_utc=END.isoformat(),
        gap_filled=False,
        scope="Development only, timestamp cut before parsing boundary prices",
        sources={},
    )
    for symbol in ("EURUSD", "USDJPY"):
        receipt["sources"][symbol] = prepare_symbol(root / "cache", work, symbol, months)
    (work / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    work.rename(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--last-month", default="202509")
    args = parser.parse_args()
    main(args.root, args.output, args.last_month)

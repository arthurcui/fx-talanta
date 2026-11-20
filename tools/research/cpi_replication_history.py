"""Acquire and validate the frozen 2020–2023 HistData CPI replication panel."""

import argparse
import csv
import gzip
import io
import json
import math
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from itertools import islice
from pathlib import Path
from zipfile import ZipFile

import numpy as np

from fx_talanta.research.acquisition import download
from tools.research.context_walk_forward import validate_timestamps
from tools.research.discovery_extract import save, sha
from tools.research.prepare_context_history import (
    DELAY,
    MINUTE,
    MINUTE_HEADER,
    PATH_HEADER,
    TIME_DTYPE,
    WINDOW,
    aggregate,
    boundaries,
)
from tools.research.verify_context_history import expected_at, probe, read_boundaries

MONTHS = tuple(f"{year}{month:02}" for year in range(2020, 2024) for month in range(1, 13))
SYMBOLS = ("EURUSD", "USDJPY")
START = datetime(2020, 1, 1, tzinfo=UTC)
END = datetime(2024, 1, 1, tzinfo=UTC)
FIRST, STOP = (int(t.timestamp() * 1000) for t in (START, END))
LOW, HIGH = ((t - timedelta(hours=5)).strftime("%Y%m%d %H%M%S000").encode() for t in (START, END))


def fetch_one(root, item):
    symbol, month = item
    archive = root / "cache" / f"{symbol}-{month}.zip"
    for attempt in range(3):
        try:
            receipt = download(symbol, month, archive, max_archive=64 * 1024 * 1024)
            print(f"{symbol} {month} {receipt['bytes']} bytes", flush=True)
            return
        except Exception as exc:
            print(f"{symbol} {month} {type(exc).__name__}: {exc}", flush=True)
            if attempt == 2:
                raise
            time.sleep(3 + 2 * attempt)


def fetch(root):
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = [pool.submit(fetch_one, root, (s, m)) for m in MONTHS for s in SYMBOLS]
        for task in tasks:
            task.result()


def source_arrays(path, symbol, month, receipt):
    if (
        month not in MONTHS
        or symbol not in SYMBOLS
        or (symbol, month, sha(path), path.stat().st_size)
        != (receipt["symbol"], receipt["month"], receipt["sha256"], receipt["bytes"])
    ):
        raise ValueError("unexpected source identity or digest")
    expected = f"DAT_ASCII_{symbol}_T_{month}.csv"
    first = datetime.strptime(month, "%Y%m").replace(tzinfo=UTC)
    offset = int((first + timedelta(hours=5)).timestamp() * 1000)
    days = ((first.replace(day=28) + timedelta(days=4)).replace(day=1) - first).days
    outputs = [[], [], []]
    excluded = 0
    with ZipFile(path) as archive:
        if [n for n in archive.namelist() if n.lower().endswith(".csv")] != [expected]:
            raise ValueError("unexpected quote member")
        with archive.open(expected) as stream:
            while lines := list(islice(stream, 100_000)):
                # Authorize each timestamp before parsing any of the chunk's prices.
                stamps = np.fromiter((s[:18] for s in lines), dtype="S18", count=len(lines))
                parts = stamps.view(TIME_DTYPE)
                dates = parts["day"].astype("i8")
                day = dates % 100
                h, m, s, f = (parts[k].astype("i8") for k in ("hour", "minute", "second", "ms"))
                if (
                    np.any(dates // 100 != int(month))
                    or np.any((day < 1) | (day > days))
                    or np.any(parts["space"] != b" ")
                    or np.any(
                        (h < 0)
                        | (h > 23)
                        | (m < 0)
                        | (m > 59)
                        | (s < 0)
                        | (s > 59)
                        | (f < 0)
                        | (f > 999)
                    )
                ):
                    raise ValueError("malformed source timestamp")
                at = offset + ((((day - 1) * 24 + h) * 60 + m) * 60 + s) * 1000 + f
                allowed = (at >= FIRST) & (at < STOP)
                if not np.all(allowed):
                    if month != "202312" or np.any(stamps[~allowed] < HIGH):
                        raise ValueError("unexpected boundary rows")
                    excluded += len(at) - int(allowed.sum())
                    lines = [line for line, valid in zip(lines, allowed, strict=True) if valid]
                    at = at[allowed]
                if not len(at):
                    continue
                raw = np.loadtxt(
                    io.BytesIO(b"".join(lines)), delimiter=",", usecols=(1, 2, 3), ndmin=2
                )
                if not np.isfinite(raw).all() or np.any(
                    (raw[:, 0] <= 0) | (raw[:, 1] < raw[:, 0]) | (raw[:, 2] < 0)
                ):
                    raise ValueError("invalid quote")
                for store, chunk in zip(outputs, (at, raw[:, 0], raw[:, 1]), strict=True):
                    store.append(chunk.copy())
    at, bid, ask = (np.concatenate(chunks) for chunks in outputs)
    reversals = int((np.diff(at) < 0).sum())
    if reversals:
        order = np.argsort(at, kind="stable")
        at, bid, ask = at[order], bid[order], ask[order]
    return (at, bid, ask), excluded, reversals


class BoundedPathWriter:
    def __init__(self, stream):
        self.writer = csv.writer(stream)
        self.writer.writerow(PATH_HEADER)
        self.total = self.valid = 0

    def writerow(self, row):
        if FIRST <= row[0] < STOP:
            self.writer.writerow(row)
            self.total += 1
            self.valid += row[-1] == "valid"


def prepare_symbol(root, work, symbol, months=MONTHS):
    paths = work / f"{symbol}-path.csv.gz"
    minutes = work / f"{symbol}-minutes.csv.gz"
    archives, entries, exits = [], [], []
    carry = None
    last = None
    with gzip.open(paths, "xt", encoding="utf-8", newline="", compresslevel=3) as stream:
        writer = BoundedPathWriter(stream)
        for month in months:
            source = root / "cache" / f"{symbol}-{month}.zip"
            receipt = json.loads(source.with_suffix(".json").read_bytes())
            tick, cut, backward = source_arrays(source, symbol, month, receipt)
            at, bid, ask = tick
            if last is not None and not last < at[0]:
                raise ValueError("monthly data overlap")
            last = int(at[-1])
            first_rows = boundaries(at // MINUTE)
            exits.append(
                np.column_stack(
                    (
                        at[first_rows] // MINUTE * MINUTE,
                        at[first_rows],
                        bid[first_rows],
                        ask[first_rows],
                    )
                )
            )
            archives.append(
                dict(
                    month=month,
                    ticks=len(at),
                    first_ms=int(at[0]),
                    last_ms=last,
                    archive_sha256=receipt["sha256"],
                    bytes=receipt["bytes"],
                    source_url=receipt["source_url"],
                    excluded_before_price_parse=cut,
                    stably_sorted_reversals=backward,
                )
            )
            if carry is not None:
                tick = tuple(
                    np.concatenate((left, right)) for left, right in zip(carry, tick, strict=True)
                )
            finish = ((tick[0][-1] + DELAY) // WINDOW) * WINDOW - DELAY
            split = int(np.searchsorted(tick[0], finish))
            carry = tuple(a[split:].copy() for a in tick)
            if split:
                chunk, _ = aggregate(tuple(a[:split] for a in tick), writer)
                entries.append(chunk)
            print(f"{symbol} {month} prepared", flush=True)
        tail, _ = aggregate(carry, writer)
        entries.append(tail)
    entry, endpoint = np.concatenate(entries), np.concatenate(exits)
    if np.any(np.diff(entry[:, 0]) <= 0) or np.any(np.diff(endpoint[:, 0]) <= 0):
        raise ValueError("duplicate minute or endpoint")
    entry = entry[entry[:, 0] < STOP]
    pos = np.minimum(np.searchsorted(endpoint[:, 0], entry[:, 0]), len(endpoint) - 1)
    joined = endpoint[pos, 1:].copy()
    joined[endpoint[pos, 0] != entry[:, 0]] = 0
    with gzip.open(minutes, "xt", encoding="utf-8", newline="", compresslevel=3) as stream:
        csvout = csv.writer(stream)
        csvout.writerow(MINUTE_HEADER)
        for row, end in zip(entry, joined, strict=True):
            csvout.writerow(
                [int(row[0]), int(row[1]), *row[2:6], int(row[6]), int(end[0]), *end[1:]]
            )
    validate_timestamps(minutes, "minute", FIRST, STOP)
    validate_timestamps(paths, "path", FIRST, STOP)
    return dict(
        symbol=symbol,
        months=list(months),
        archives=archives,
        minute_rows=len(entry),
        observed_path_windows=writer.total,
        valid_paths=writer.valid,
        ticks=sum(r["ticks"] for r in archives),
        minute_sha256=sha(minutes),
        path_sha256=sha(paths),
    )


def verify_symbol(root, work, symbol, months=MONTHS):
    dates = []
    for month in months:
        t = datetime.strptime(month, "%Y%m").replace(tzinfo=UTC, hour=14)
        dates.append(t + timedelta(days=(1 - t.weekday()) % 7))
    times = [int(t.timestamp() * 1000) for t in dates]
    minutes = read_boundaries(work / f"{symbol}-minutes.csv.gz", set(times))
    paths = read_boundaries(work / f"{symbol}-path.csv.gz", set(times))
    checks = []
    for month, t, at in zip(months, dates, times, strict=True):
        archive = root / "cache" / f"{symbol}-{month}.zip"
        quotes = probe(archive, t)
        feature, state, minute = expected_at(quotes, at)
        if (minute is None) != (at not in minutes):
            raise ValueError("raw spot check: minute availability differs")
        if minute and not all(
            math.isclose(float(obj), float(value), abs_tol=1e-10, rel_tol=0)
            for obj, value in zip(minutes[at].values(), minute, strict=True)
        ):
            raise ValueError("raw spot check: value differs")
        if at in paths:
            if paths[at]["state"] != state:
                raise ValueError("raw spot check: path state differs")
        elif any(at - 900250 <= v[0] < at - 250 for v in quotes):
            raise ValueError("raw spot check: missing path")
        if feature and not all(
            math.isclose(float(paths[at][k]), v, abs_tol=1e-11, rel_tol=0)
            for k, v in feature.items()
        ):
            raise ValueError("raw spot check: path features differ")
        checks.append(
            dict(month=month, utc=t.isoformat(), path_state=state, minute_present=bool(minute))
        )
    return checks


def prepare(root):
    destination = root / "prepared"
    if destination.exists():
        raise FileExistsError(destination)
    root.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="preparing-", dir=root))
    result = dict(
        schema="cpi-replication-history/1",
        start=START.isoformat(),
        end=END.isoformat(),
        clock="UTC from fixed EST",
        program_sha256=sha(__file__),
        sources={},
        raw_monthly_checks={},
    )
    for symbol in SYMBOLS:
        result["sources"][symbol] = prepare_symbol(root, work, symbol)
        result["raw_monthly_checks"][symbol] = verify_symbol(root, work, symbol)
    save(work / "receipt.json", result)
    work.rename(destination)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["fetch", "prepare"])
    p.add_argument("root", type=Path)
    args = p.parse_args()
    {"fetch": fetch, "prepare": prepare}[args.action](args.root)

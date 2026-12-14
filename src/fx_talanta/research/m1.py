"""Columnar M1 bid/ask history in integer points, with causal resampling.

Reads files produced by ``tools/research/fetch_history.py``. Pure standard library:
columns are ``array('q')`` so multi-year series fit comfortably in memory and load
from a binary cache in well under a second after the first parse.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
from array import array
from dataclasses import dataclass
from pathlib import Path

SCHEMA = "fx-talanta-m1-history/1"
SCALES = {"EURUSD": 100_000, "USDJPY": 1_000, "XAUUSD": 1_000}
PRICE_FIELDS = (
    "bid_open",
    "bid_high",
    "bid_low",
    "bid_close",
    "ask_open",
    "ask_high",
    "ask_low",
    "ask_close",
)
FIELDS = ("minute", *PRICE_FIELDS)
CACHE_VERSION = "m1-cache/1"


@dataclass(frozen=True)
class Series:
    """Per-minute columns; ``minute`` is the UTC epoch second of the minute open."""

    symbol: str
    minute: array
    bid_open: array
    bid_high: array
    bid_low: array
    bid_close: array
    ask_open: array
    ask_high: array
    ask_low: array
    ask_close: array

    @property
    def scale(self):
        return SCALES[self.symbol]

    def __len__(self):
        return len(self.minute)

    def slice(self, start, end):
        """Rows with start <= minute < end (epoch seconds)."""
        lo, hi = bisect(self.minute, start), bisect(self.minute, end)
        return Series(self.symbol, *(getattr(self, f)[lo:hi] for f in FIELDS))


def bisect(values, target):
    lo, hi = 0, len(values)
    while lo < hi:
        mid = (lo + hi) // 2
        if values[mid] < target:
            lo = mid + 1
        else:
            hi = mid
    return lo


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_manifest(root):
    root = Path(root)
    manifest = json.loads((root / "manifest.json").read_text())
    if manifest.get("schema") != SCHEMA:
        raise ValueError("unsupported history manifest schema")
    return manifest


def verify_files(root, manifest):
    """Return {key: sha256}; raise if any listed file is missing or altered."""
    root = Path(root)
    hashes = {}
    for key, entry in sorted(manifest["files"].items()):
        path = (root / key).resolve()
        if not path.is_relative_to(root.resolve()):
            raise ValueError(f"manifest path escapes the data root: {key}")
        if not path.is_file():
            raise ValueError(f"missing history file: {key}")
        actual = sha256_file(path)
        if actual != entry["sha256"]:
            raise ValueError(f"history file hash mismatch: {key}")
        hashes[key] = actual
    return hashes


def parse_month(payload):
    text = gzip.decompress(payload).decode()
    reader = csv.reader(io.StringIO(text))
    header = next(reader)
    if header[:9] != ["minute_utc", *PRICE_FIELDS]:
        raise ValueError("unexpected history columns")
    columns = [array("q") for _ in FIELDS]
    for row in reader:
        for column, value in zip(columns, row[:9], strict=True):
            column.append(int(value))
    return columns


def load(root, symbol, files, *, cache_dir=None):
    """Load and concatenate the given manifest keys (already hash-verified) for one symbol."""
    # Order by date, not key: keys start with the source name, so a folder that
    # fills gaps from a second source would otherwise sort out of time order.
    keys = sorted(
        (k for k, entry in files.items() if entry["symbol"] == symbol),
        key=lambda k: (files[k]["first_day"], k),
    )
    if not keys:
        raise ValueError(f"no history files for {symbol}")
    sources = {k: files[k]["sha256"] for k in keys}
    fingerprint = hashlib.sha256(
        json.dumps([CACHE_VERSION, symbol, sources], sort_keys=True).encode()
    ).hexdigest()
    cache = Path(cache_dir) / f"{symbol}-{fingerprint[:24]}.bin" if cache_dir else None
    if cache and cache.is_file():
        return read_cache(cache, symbol)
    columns = [array("q") for _ in FIELDS]
    for key in keys:
        part = parse_month((Path(root) / key).read_bytes())
        if part[0] and columns[0] and part[0][0] <= columns[0][-1]:
            raise ValueError(f"{key} overlaps or precedes earlier history")
        for column, values in zip(columns, part, strict=True):
            column.extend(values)
    series = Series(symbol, *columns)
    check(series)
    if cache:
        write_cache(cache, series)
    return series


def check(series):
    m = series.minute
    for i in range(len(m)):
        if m[i] % 60 or (i and m[i] <= m[i - 1]):
            raise ValueError(f"{series.symbol}: minutes not strictly increasing at row {i}")


def write_cache(path, series):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    with tmp.open("wb") as stream:
        stream.write(len(series).to_bytes(8, "little"))
        for field in FIELDS:
            getattr(series, field).tofile(stream)
    tmp.replace(path)


def read_cache(path, symbol):
    with path.open("rb") as stream:
        count = int.from_bytes(stream.read(8), "little")
        columns = []
        for _ in FIELDS:
            column = array("q")
            column.fromfile(stream, count)
            columns.append(column)
    return Series(symbol, *columns)


@dataclass(frozen=True)
class Bars:
    """Resampled BID and ASK OHLC; ``close_at`` is the epoch second the bar completes."""

    symbol: str
    minutes: int
    close_at: array
    open: array
    high: array
    low: array
    close: array
    ask_close: array
    count: array

    def __len__(self):
        return len(self.close_at)


def resample(series, minutes):
    """Aggregate M1 rows into fixed UTC buckets. Empty buckets produce no bar.

    A bar is available only once its bucket has closed, i.e. at ``close_at``. Bars
    built from BID prices match the B01 convention.
    """
    width = minutes * 60
    out = Bars(series.symbol, minutes, *(array("q") for _ in range(7)))
    current = None  # [close_at, open, high, low, close, ask_close, count]

    def flush():
        if current is not None:
            for column, value in zip(
                (out.close_at, out.open, out.high, out.low, out.close, out.ask_close, out.count),
                current,
                strict=True,
            ):
                column.append(value)

    for i in range(len(series)):
        close_at = series.minute[i] - series.minute[i] % width + width
        if current is None or close_at != current[0]:
            flush()
            current = [close_at, series.bid_open[i], series.bid_high[i], series.bid_low[i], 0, 0, 0]
        current[2] = max(current[2], series.bid_high[i])
        current[3] = min(current[3], series.bid_low[i])
        current[4] = series.bid_close[i]
        current[5] = series.ask_close[i]
        current[6] += 1
    flush()
    return out

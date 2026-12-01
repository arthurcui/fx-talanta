"""Offline checks for the standalone history fetcher (no network)."""

import csv
import gzip
import hashlib
import io
import json
import lzma
from datetime import UTC, date, datetime

import pytest

from tools.research import fetch_history as fh


def candles(rows):
    return lzma.compress(b"".join(fh.CANDLE.pack(*row) for row in rows))


class FakeDukascopy(fh.Dukascopy):
    """Serves deterministic BID/ASK candle files from memory."""

    def __init__(self):
        super().__init__(workers=2, interval=0, retries=0)
        self.requests = []

    def get(self, url):
        self.requests.append(url)
        side = "ASK" if "ASK_" in url else "BID"
        parts = url.split("/")
        day = date(int(parts[-4]), int(parts[-3]) + 1, int(parts[-2]))
        if day.weekday() == 6:  # Sunday: only the evening open trades.
            minutes = range(22 * 60, 24 * 60)
        elif day.weekday() == 4:
            minutes = range(0, 21 * 60)
        else:
            minutes = range(0, 24 * 60)
        spread = 8 if side == "ASK" else 0
        rows = []
        for m in range(1440):
            base = 110_000 + (m % 50) + spread
            volume = 1.5 if m in minutes else 0.0
            rows.append((m * 60, base, base + 2, base - 1, base + 3, volume))
        return candles(rows)


def test_parse_candles_decodes_points_and_rejects_bad_records():
    day = date(2024, 1, 3)
    rows = fh.parse_candles(candles([(60, 10, 12, 9, 13, 2.0)]), day)
    minute = int(datetime(2024, 1, 3, 0, 1, tzinfo=UTC).timestamp())
    assert rows == {minute: (10, 13, 9, 12, 2.0)}
    assert fh.parse_candles(b"", day) == {}
    with pytest.raises(ValueError, match="invalid OHLC"):
        fh.parse_candles(candles([(0, 10, 12, 11, 13, 1.0)]), day)
    with pytest.raises(ValueError, match="misaligned"):
        fh.parse_candles(candles([(30, 10, 12, 9, 13, 1.0)]), day)


def test_merge_drops_zero_volume_filler_and_unmatched_minutes():
    bid = {60: (1, 2, 1, 2, 0.0), 120: (1, 2, 1, 2, 1.0), 180: (1, 2, 1, 2, 1.0)}
    ask = {60: (3, 4, 3, 4, 0.0), 120: (3, 4, 3, 4, 1.0)}
    assert fh.merge_sides(bid, ask) == [(120, 1, 2, 1, 2, 3, 4, 3, 4, 1.0, 1.0)]


def test_run_writes_deterministic_resumable_month_files(tmp_path):
    source = FakeDukascopy()
    argv = ["--out", str(tmp_path), "--start", "2024-01-01", "--end", "2024-02-02"]
    args = fh.parse_args(argv + ["--symbols", "EURUSD"])
    fh.run(args, source)
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    assert manifest["schema"] == fh.SCHEMA
    assert set(manifest["files"]) == {
        "dukascopy/EURUSD/2024-01.csv.gz",
        "dukascopy/EURUSD/2024-02.csv.gz",
    }
    entry = manifest["files"]["dukascopy/EURUSD/2024-01.csv.gz"]
    payload = (tmp_path / "dukascopy/EURUSD/2024-01.csv.gz").read_bytes()
    assert entry["sha256"] == hashlib.sha256(payload).hexdigest()
    rows = list(csv.reader(io.StringIO(gzip.decompress(payload).decode())))
    assert tuple(rows[0]) == fh.COLUMNS
    assert entry["rows"] == len(rows) - 1
    # No Saturday requests; Saturday/Sunday-day minutes absent.
    assert not any("/2024/00/06/" in url for url in source.requests)
    weekdays = {datetime.fromtimestamp(int(r[0]), UTC).weekday() for r in rows[1:]}
    assert 5 not in weekdays
    assert int(rows[1][5]) - int(rows[1][1]) == 8  # ask - bid open, in points

    # Resume: complete months are skipped; partial month is refetched when extended.
    source.requests.clear()
    fh.run(args, source)
    assert source.requests == []
    extended = fh.parse_args(
        ["--out", str(tmp_path), "--start", "2024-01-01", "--end", "2024-02-05"]
        + ["--symbols", "EURUSD"]
    )
    fh.run(extended, source)
    assert source.requests and all("/2024/01/" in url for url in source.requests)
    again = json.loads((tmp_path / "manifest.json").read_text())
    assert again["files"]["dukascopy/EURUSD/2024-01.csv.gz"]["sha256"] == entry["sha256"]
    assert again["files"]["dukascopy/EURUSD/2024-02.csv.gz"]["last_day"] == "2024-02-05"


def test_tampered_file_is_refetched(tmp_path):
    source = FakeDukascopy()
    args = fh.parse_args(
        ["--out", str(tmp_path), "--start", "2024-01-02", "--end", "2024-01-03"]
        + ["--symbols", "USDJPY"]
    )
    fh.run(args, source)
    target = tmp_path / "dukascopy/USDJPY/2024-01.csv.gz"
    target.write_bytes(b"corrupt")
    source.requests.clear()
    fh.run(args, source)
    assert source.requests == []  # rebuilt from the day cache, no refetch
    assert gzip.decompress(target.read_bytes()).startswith(b"minute_utc,")
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    entry = manifest["files"]["dukascopy/USDJPY/2024-01.csv.gz"]
    assert entry["sha256"] == hashlib.sha256(target.read_bytes()).hexdigest()


def test_argument_guards():
    with pytest.raises(SystemExit):
        fh.parse_args(["--out", "x", "--source", "mt5"])
    with pytest.raises(SystemExit):
        fh.parse_args(["--out", "x", "--start", "2024-02-01", "--end", "2024-01-01"])


def test_us_dst_boundaries():
    assert not fh.us_dst(datetime(2024, 3, 10, 6, 59, tzinfo=UTC))
    assert fh.us_dst(datetime(2024, 3, 10, 7, 0, tzinfo=UTC))
    assert fh.us_dst(datetime(2024, 11, 3, 5, 59, tzinfo=UTC))
    assert not fh.us_dst(datetime(2024, 11, 3, 6, 0, tzinfo=UTC))
    # Before 2007: first Sunday of April to last Sunday of October.
    assert not fh.us_dst(datetime(2006, 3, 20, 12, tzinfo=UTC))
    assert not fh.us_dst(datetime(2006, 4, 2, 6, 59, tzinfo=UTC))
    assert fh.us_dst(datetime(2006, 4, 2, 7, 0, tzinfo=UTC))
    assert fh.us_dst(datetime(2006, 10, 29, 5, 59, tzinfo=UTC))
    assert not fh.us_dst(datetime(2006, 10, 29, 6, 0, tzinfo=UTC))


class FlakyDukascopy(FakeDukascopy):
    """Fails every request for one day until ``healed``."""

    def __init__(self, bad_day):
        super().__init__()
        self.bad_day = bad_day
        self.healed = False

    def get(self, url):
        if not self.healed and self.bad_day in url:
            self.requests.append(url)
            return None
        return super().get(url)


def test_failed_day_skips_month_without_losing_cached_days(tmp_path):
    source = FlakyDukascopy("/2024/00/10/")
    args = fh.parse_args(
        ["--out", str(tmp_path), "--start", "2024-01-01", "--end", "2024-02-02"]
        + ["--symbols", "EURUSD"]
    )
    assert fh.run(args, source) is False
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    assert list(manifest["files"]) == ["dukascopy/EURUSD/2024-02.csv.gz"]
    assert "completed_at" not in manifest
    cached = list((tmp_path / ".cache/dukascopy/EURUSD").glob("2024-01-*_BID.bi5"))
    assert len(cached) > 20  # every other January day was kept

    source.healed = True
    source.requests.clear()
    assert fh.run(args, source) is True
    # Only the failed day is fetched again; cached days and finished months are reused.
    assert source.requests and all("/2024/00/10/" in url for url in source.requests)
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    assert set(manifest["files"]) == {
        "dukascopy/EURUSD/2024-01.csv.gz",
        "dukascopy/EURUSD/2024-02.csv.gz",
    }


def test_throttle_backs_off_and_recovers():
    throttle = fh.Throttle(0.5, ceiling=4)
    for _ in range(5):
        throttle.penalize()
    assert throttle.interval == 4
    for _ in range(50):
        throttle.reward()
    assert throttle.interval == 0.5

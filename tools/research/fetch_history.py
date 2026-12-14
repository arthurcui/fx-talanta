"""Download multi-year M1 bid/ask history for offline research.

Standalone and standard-library only, so it runs on the owner's laptop without
installing FX-Talanta. Output is research input, not qualification evidence:
it carries no FX-Talanta receipt times or revision history.

Sources
  dukascopy  Public daily M1 BID and ASK candle files (default).
  mt5        The local MetaTrader 5 terminal's M1 history (requires the
             MetaTrader5 package on Windows). ASK is approximated from the bar
             spread and server time must be mapped to UTC explicitly.

Layout written under --out:
  <source>/<SYMBOL>/<YYYY-MM>.csv.gz   one file per pair-month (deterministic gzip)
  manifest.json                         per-file rows, coverage and SHA-256

Prices are stored as integer points (EURUSD 0.00001, USDJPY 0.001, XAUUSD 0.001), as
Dukascopy publishes them, so no floating-point rounding is introduced.

Examples
  python tools/research/fetch_history.py --out fx-history --start 2018-01-01
  python tools/research/fetch_history.py --out fx-history --self-check
  python tools/research/fetch_history.py --out fx-history --diagnose
  python tools/research/fetch_history.py --out fx-history --self-check --ipv4
  python tools/research/fetch_history.py --source mt5 --server-tz nyclose --out fx-history
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import lzma
import os
import platform
import socket
import struct
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

SCHEMA = "fx-talanta-m1-history/1"
SYMBOLS = {  # points per price unit
    "EURUSD": 100_000,
    "USDJPY": 1_000,
    # Added for research batch R-05 (carry across eight currencies); opt-in.
    "GBPUSD": 100_000,
    "AUDUSD": 100_000,
    "NZDUSD": 100_000,
    "USDCAD": 100_000,
    "USDCHF": 100_000,
    # Added for research batch R-06 (gold session split); opt-in. Dukascopy quotes
    # XAUUSD with three decimals.
    "XAUUSD": 1_000,
}
DEFAULT_SYMBOLS = ("EURUSD", "USDJPY")
COLUMNS = (
    "minute_utc",
    "bid_open",
    "bid_high",
    "bid_low",
    "bid_close",
    "ask_open",
    "ask_high",
    "ask_low",
    "ask_close",
    "bid_volume",
    "ask_volume",
)
DUKASCOPY = "https://datafeed.dukascopy.com/datafeed"
CANDLE = struct.Struct(">IIIIIf")  # seconds, open, close, low, high, volume
USER_AGENT = "fx-talanta-research-fetch/1 (offline research; throttled)"


class Throttle:
    """Global request pacing shared by worker threads.

    The interval doubles (up to ``ceiling``) when the server pushes back and eases
    back toward the base interval after successes.
    """

    def __init__(self, interval, ceiling=20.0):
        self.base = self.interval = interval
        self.ceiling = ceiling
        self.lock = threading.Lock()
        self.next = 0.0

    def wait(self):
        with self.lock:
            now = time.monotonic()
            delay = self.next - now
            self.next = max(now, self.next) + self.interval
        if delay > 0:
            time.sleep(delay)

    def penalize(self):
        with self.lock:
            self.interval = min(self.ceiling, max(self.interval * 2, 1.0))

    def reward(self):
        with self.lock:
            self.interval = max(self.base, self.interval * 0.9)


def parse_candles(payload, day):
    """Decode one Dukascopy daily M1 candle file into {minute_epoch: (o, h, l, c, v)}."""
    if not payload:
        return {}
    raw = lzma.decompress(payload)
    if len(raw) % CANDLE.size:
        raise ValueError(f"{day}: candle payload length {len(raw)} is not a record multiple")
    start = int(datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp())
    rows = {}
    for seconds, open_, close, low, high, volume in CANDLE.iter_unpack(raw):
        if seconds % 60 or seconds >= 86_400:
            raise ValueError(f"{day}: misaligned candle offset {seconds}")
        if not low <= min(open_, close) <= max(open_, close) <= high:
            raise ValueError(f"{day}: invalid OHLC at offset {seconds}")
        rows[start + seconds] = (open_, high, low, close, volume)
    return rows


def merge_sides(bid, ask):
    """Join BID and ASK candles; drop filler minutes where neither side traded."""
    out = []
    for minute in sorted(bid.keys() & ask.keys()):
        b, a = bid[minute], ask[minute]
        if b[4] <= 0 and a[4] <= 0:
            continue  # Dukascopy repeats the previous close with zero volume.
        out.append((minute, *b[:4], *a[:4], round(b[4], 4), round(a[4], 4)))
    return out


class Dukascopy:
    """Daily M1 candle files with an on-disk day cache.

    Every successfully downloaded file is kept under ``<out>/.cache`` so a re-run
    never refetches it. A day that still fails after retries is skipped; its month
    is left unwritten and a later run fills the gap.
    """

    name = "dukascopy"
    ask_basis = "ASK_CANDLES"

    def __init__(self, workers, interval, retries):
        self.workers = workers
        self.throttle = Throttle(interval)
        self.retries = retries
        self.cache_dir = None
        self.failures = 0
        self.consecutive_failures = 0
        self.lock = threading.Lock()

    def get(self, url):
        """Return file bytes, b"" when the file does not exist, or None on failure."""
        for attempt in range(self.retries + 1):
            self.throttle.wait()
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    payload = response.read()
                self.throttle.reward()
                with self.lock:
                    self.consecutive_failures = 0
                return payload
            except urllib.error.HTTPError as error:
                if error.code == 404:
                    return b""
                if error.code not in {429, 500, 502, 503, 504}:
                    print(f"  HTTP {error.code} for {url}; skipping", file=sys.stderr)
                    with self.lock:
                        self.failures += 1
                    return None
                problem = f"HTTP {error.code}"
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as error:
                problem = str(getattr(error, "reason", error))
            self.throttle.penalize()
            with self.lock:
                self.consecutive_failures += 1
                cool = self.consecutive_failures >= 8
                if cool:
                    self.consecutive_failures = 0
            pause = 300 if cool else min(120, 5 * 2**attempt)
            note = " (server is throttling; cooling down)" if cool else ""
            print(
                f"  {problem}; waiting {pause}s{note}; pace {self.throttle.interval:.1f}s",
                file=sys.stderr,
            )
            time.sleep(pause)
        with self.lock:
            self.failures += 1
        print(f"  gave up for now on {'/'.join(url.rsplit('/', 5)[-5:])}", file=sys.stderr)
        return None

    def cached(self, symbol, day, side):
        name = f"{side}_candles_min_1.bi5"
        path = None
        if self.cache_dir is not None:
            path = self.cache_dir / symbol / f"{day:%Y-%m-%d}_{side}.bi5"
            if path.exists():
                return path.read_bytes()
        url = f"{DUKASCOPY}/{symbol}/{day.year}/{day.month - 1:02d}/{day.day:02d}/{name}"
        payload = self.get(url)
        if payload is not None and path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            part = path.with_suffix(".part")
            part.write_bytes(payload)
            os.replace(part, path)
        return payload

    def day(self, symbol, day):
        bid = self.cached(symbol, day, "BID")
        ask = self.cached(symbol, day, "ASK") if bid is not None else None
        if bid is None or ask is None:
            return None
        return merge_sides(parse_candles(bid, day), parse_candles(ask, day))

    def month(self, symbol, first, last):
        """Rows for the month, or None if any day is still missing."""
        days = [first + timedelta(n) for n in range((last - first).days + 1)]
        days = [d for d in days if d.weekday() != 5]  # Saturday has no FX session.
        with ThreadPoolExecutor(self.workers) as pool:
            parts = list(pool.map(lambda d: self.day(symbol, d), days))
        missing = sum(part is None for part in parts)
        if missing:
            print(f"  {symbol} {first:%Y-%m}: {missing} day(s) not yet downloaded", flush=True)
            return None
        return [row for part in parts for row in part]


class MetaTrader5Source:
    name = "mt5"
    ask_basis = "BID_PLUS_BAR_SPREAD_APPROX"

    def __init__(self, server_tz, offset_hours, symbol_map, terminal_path=None):
        try:
            import MetaTrader5 as mt5
        except ImportError as error:
            raise SystemExit("MetaTrader5 package missing: pip install MetaTrader5") from error
        # Without a path the package attaches to whichever terminal answers, which
        # is ambiguous when several MT5 terminals are running.
        ok = mt5.initialize(path=terminal_path) if terminal_path else mt5.initialize()
        if not ok:
            raise SystemExit(f"MT5 initialize failed: {mt5.last_error()}")
        info = mt5.terminal_info()
        print(f"MT5 terminal: {info.path} (max bars {info.maxbars})", flush=True)
        self.mt5 = mt5
        self.server_tz = server_tz
        self.offset_hours = offset_hours
        self.symbol_map = symbol_map

    def offset(self, server_epoch):
        if self.server_tz == "fixed":
            return self.offset_hours * 3600
        # "nyclose": UTC+2, or UTC+3 while US daylight saving time is in effect.
        moment = datetime.fromtimestamp(server_epoch - 2 * 3600, UTC)
        return (3 if us_dst(moment) else 2) * 3600

    def month(self, symbol, first, last):
        mt5 = self.mt5
        broker = self.symbol_map.get(symbol, symbol)
        mt5.symbol_select(broker, True)
        info = mt5.symbol_info(broker)
        if info is None:
            raise SystemExit(f"MT5 symbol {broker} not available")
        scale = round(1 / info.point)
        if scale != SYMBOLS[symbol]:
            raise SystemExit(f"{broker} point {info.point} differs from research scale")
        # Request a padded server-time window, then filter on UTC.
        start = datetime(first.year, first.month, first.day, tzinfo=UTC) - timedelta(hours=4)
        end = datetime(last.year, last.month, last.day, tzinfo=UTC) + timedelta(days=1, hours=4)
        rates = mt5.copy_rates_range(broker, mt5.TIMEFRAME_M1, start, end)
        if rates is None:
            raise SystemExit(f"MT5 copy_rates_range failed: {mt5.last_error()}")
        # A terminal whose history is capped by "Max bars in chart" answers a request
        # for older data with its earliest bar instead of nothing. Refuse to record
        # that as an empty month.
        window = (int(start.timestamp()) - 86_400, int(end.timestamp()) + 86_400)
        if len(rates) and not any(window[0] <= int(r["time"]) <= window[1] for r in rates):
            raise SystemExit(
                f"MT5 returned bars outside {first}..{last} for {broker}; the terminal's "
                "history does not reach this date (raise Tools > Options > Charts > "
                "Max bars in chart, or pass --mt5-path for the right terminal)"
            )
        lo = int(datetime(first.year, first.month, first.day, tzinfo=UTC).timestamp())
        hi = lo + ((last - first).days + 1) * 86_400
        out = []
        for r in rates:
            minute = int(r["time"]) - self.offset(int(r["time"]))
            if not lo <= minute < hi or r["tick_volume"] <= 0:
                continue
            bid = [round(float(r[k]) * scale) for k in ("open", "high", "low", "close")]
            spread = int(r["spread"])
            out.append((minute, *bid, *(p + spread for p in bid), int(r["tick_volume"]), 0))
        out.sort()
        return out


def us_dst(moment):
    """US daylight saving, 02:00 local: from 2007 the second Sunday of March to the
    first Sunday of November; before 2007 the first Sunday of April to the last
    Sunday of October."""
    year = moment.year
    if year >= 2007:
        start = datetime(year, 3, 8, 7, tzinfo=UTC)
        end = datetime(year, 11, 1, 6, tzinfo=UTC)
    else:
        start = datetime(year, 4, 1, 7, tzinfo=UTC)
        end = datetime(year, 10, 25, 6, tzinfo=UTC)
    start += timedelta((6 - start.weekday()) % 7)
    end += timedelta((6 - end.weekday()) % 7)
    return start <= moment < end


def configure_network(ipv4, proxy):
    """Optionally force IPv4 and/or an explicit HTTPS proxy.

    Browsers fall back from a broken IPv6 route automatically and may use a system
    PAC proxy; Python's urllib does neither, which shows up as connection timeouts.
    """
    if ipv4:
        original = socket.getaddrinfo

        def ipv4_only(host, port, family=0, *args, **kwargs):
            return original(host, port, socket.AF_INET, *args, **kwargs)

        socket.getaddrinfo = ipv4_only
    if proxy:
        handler = urllib.request.ProxyHandler({"https": proxy, "http": proxy})
        urllib.request.install_opener(urllib.request.build_opener(handler))


def diagnose():
    host = "datafeed.dukascopy.com"
    print(f"Python {platform.python_version()} on {platform.system()}")
    proxies = {k: v for k, v in urllib.request.getproxies().items() if k in {"http", "https"}}
    print(f"System proxies seen by Python: {proxies or 'none'}")
    try:
        addresses = sorted({a[4][0] for a in socket.getaddrinfo(host, 443)})
    except OSError as error:
        print(f"DNS lookup failed: {error}")
        return
    print(f"{host} resolves to: {', '.join(addresses)}")
    for address in addresses:
        family = socket.AF_INET6 if ":" in address else socket.AF_INET
        try:
            with socket.socket(family, socket.SOCK_STREAM) as probe:
                probe.settimeout(10)
                probe.connect((address, 443))
            print(f"  {address}: TCP 443 reachable")
        except OSError as error:
            print(f"  {address}: FAILED ({error})")


def months(start, end):
    cursor = date(start.year, start.month, 1)
    while cursor <= end:
        nxt = date(cursor.year + cursor.month // 12, cursor.month % 12 + 1, 1)
        yield max(cursor, start), min(nxt - timedelta(1), end)
        cursor = nxt


def encode(rows):
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(COLUMNS)
    writer.writerows(rows)
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0, compresslevel=9) as stream:
        stream.write(text.getvalue().encode())
    return buffer.getvalue()


def validate(rows, symbol):
    previous = None
    for row in rows:
        minute, bo, bh, bl, bc, ao, ah, al, ac = row[:9]
        if minute % 60 or (previous is not None and minute <= previous):
            raise ValueError(f"{symbol}: minutes not strictly increasing at {minute}")
        if not (bl <= min(bo, bc) <= max(bo, bc) <= bh and al <= min(ao, ac) <= max(ao, ac) <= ah):
            raise ValueError(f"{symbol}: invalid OHLC at {minute}")
        previous = minute


def load_manifest(path):
    if path.exists():
        data = json.loads(path.read_text())
        if data.get("schema") != SCHEMA:
            raise SystemExit(f"{path} has an unexpected schema")
        return data
    return {"schema": SCHEMA, "files": {}}


def save_manifest(path, manifest):
    manifest["files"] = dict(sorted(manifest["files"].items()))
    tmp = path.with_suffix(".json.part")
    tmp.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, path)


def run(args, source):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    manifest_path = out / "manifest.json"
    manifest = load_manifest(manifest_path)
    if hasattr(source, "cache_dir"):
        source.cache_dir = out / ".cache" / source.name
    incomplete = []
    manifest.update(
        {
            "fetcher_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "price_units": {s: f"1/{scale}" for s, scale in SYMBOLS.items()},
            "columns": list(COLUMNS),
            "time_basis": "UTC minute open (epoch seconds)",
            "provenance": "HISTORICAL_UNQUALIFIED",
            "receipt_times": "absent; not FX-Talanta observations",
        }
    )
    for symbol in args.symbols:
        for first, last in months(args.start, args.end):
            key = f"{source.name}/{symbol}/{first:%Y-%m}.csv.gz"
            entry = manifest["files"].get(key)
            target = out / key
            if (
                entry
                and entry["last_day"] >= last.isoformat()
                and target.exists()
                and hashlib.sha256(target.read_bytes()).hexdigest() == entry["sha256"]
            ):
                continue
            began = time.monotonic()
            month_start = date(first.year, first.month, 1)
            rows = source.month(symbol, month_start, last)
            if rows is None:
                incomplete.append(key)
                continue
            validate(rows, symbol)
            payload = encode(rows)
            target.parent.mkdir(parents=True, exist_ok=True)
            part = target.with_suffix(".gz.part")
            part.write_bytes(payload)
            os.replace(part, target)
            manifest["files"][key] = {
                "source": source.name,
                "symbol": symbol,
                "first_day": month_start.isoformat(),
                "last_day": last.isoformat(),
                "rows": len(rows),
                "first_minute_utc": rows[0][0] if rows else None,
                "last_minute_utc": rows[-1][0] if rows else None,
                "ask_basis": source.ask_basis,
                "sha256": hashlib.sha256(payload).hexdigest(),
                "bytes": len(payload),
                "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
            }
            save_manifest(manifest_path, manifest)
            print(
                f"{key}: {len(rows):>6} minutes in {time.monotonic() - began:5.1f}s",
                flush=True,
            )
    manifest["completed_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    manifest["host"] = {"python": platform.python_version(), "system": platform.system()}
    save_manifest(manifest_path, manifest)
    total = sum(f["rows"] for f in manifest["files"].values())
    if incomplete:
        manifest.pop("completed_at", None)
        save_manifest(manifest_path, manifest)
        print(
            f"Incomplete: {len(incomplete)} month file(s) still missing days "
            f"({', '.join(incomplete[:6])}{', ...' if len(incomplete) > 6 else ''}).\n"
            "Downloaded days are cached; run the same command again to fill the gaps."
        )
        return False
    print(f"Done: {len(manifest['files'])} files, {total:,} minutes -> {manifest_path}")
    return True


def self_check(source, symbols=DEFAULT_SYMBOLS):
    day = date(2024, 1, 3)
    for symbol in symbols:
        rows = source.month(symbol, day, day)
        if rows is None:
            raise SystemExit(f"self-check: could not download {symbol} {day}; try again later")
        validate(rows, symbol)
        if len(rows) < 1000:
            raise SystemExit(f"self-check: only {len(rows)} minutes for {symbol} on {day}")
        first = rows[0]
        scale = SYMBOLS[symbol]
        print(
            f"{symbol} {day}: {len(rows)} minutes; first "
            f"{datetime.fromtimestamp(first[0], UTC):%H:%M} UTC bid {first[4] / scale} "
            f"ask {first[8] / scale} (spread {first[8] - first[4]} points)"
        )
    print("Self-check passed. Sanity-check the prices above against a chart if unsure.")


def parse_args(argv):
    yesterday = datetime.now(UTC).date() - timedelta(1)
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--out", required=True, help="output folder (created if missing)")
    p.add_argument("--source", choices=("dukascopy", "mt5"), default="dukascopy")
    p.add_argument("--symbols", nargs="+", choices=sorted(SYMBOLS), default=list(DEFAULT_SYMBOLS))
    p.add_argument("--start", type=date.fromisoformat, default=date(2018, 1, 1))
    p.add_argument("--end", type=date.fromisoformat, default=yesterday)
    p.add_argument("--workers", type=int, default=1, help="parallel requests (dukascopy)")
    p.add_argument("--interval", type=float, default=0.5, help="seconds between requests")
    p.add_argument("--retries", type=int, default=4)
    p.add_argument("--self-check", action="store_true", help="fetch one day per pair and exit")
    p.add_argument("--diagnose", action="store_true", help="test DNS/TCP reachability and exit")
    p.add_argument("--ipv4", action="store_true", help="force IPv4 (fixes broken IPv6 routes)")
    p.add_argument("--proxy", help="explicit proxy URL, e.g. http://127.0.0.1:7890")
    p.add_argument("--server-tz", choices=("nyclose", "fixed"), help="mt5: server clock to UTC")
    p.add_argument("--server-utc-offset", type=int, default=0, help="mt5 with --server-tz fixed")
    p.add_argument("--mt5-symbol", action="append", default=[], metavar="EURUSD=EURUSD.x")
    p.add_argument("--mt5-path", help="mt5: terminal64.exe to attach to (when several run)")
    args = p.parse_args(argv)
    if args.end > yesterday or args.start > args.end:
        p.error("need start <= end <= yesterday (UTC)")
    if not 1 <= args.workers <= 8:
        p.error("--workers must be between 1 and 8")
    if args.source == "mt5" and not args.server_tz:
        p.error("--source mt5 requires --server-tz (nyclose or fixed); broker time is not UTC")
    return args


def main(argv=None):
    args = parse_args(argv)
    configure_network(args.ipv4, args.proxy)
    if args.diagnose:
        diagnose()
        return
    if args.source == "dukascopy":
        source = Dukascopy(args.workers, args.interval, args.retries)
    else:
        mapping = dict(item.split("=", 1) for item in args.mt5_symbol)
        source = MetaTrader5Source(args.server_tz, args.server_utc_offset, mapping, args.mt5_path)
    if args.self_check:
        self_check(source, args.symbols)
    else:
        if not run(args, source):
            sys.exit(2)


if __name__ == "__main__":
    main()

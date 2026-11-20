"""Compare EUR/USDT traded minutes with the EUR/USD vendor clock on five development dates."""

import argparse
import csv
import gzip
import hashlib
import io
import json
import math
from datetime import datetime
from pathlib import Path
from statistics import correlation
from urllib.request import urlopen
from zipfile import ZipFile

from tools.research.discovery_extract import save, sha

ROOT = Path(__file__).resolve().parents[2]
SOURCE = "https://data.binance.vision/data/spot/daily/klines/EURUSDT/1m/"
SAMPLE = {
    "earlier": ("2022-08-10", "2022-09-13", "2022-12-13"),
    "primary": ("2025-03-12", "2025-06-11"),
}
SHIFTS = (-60, 0, 60)
WINDOW = range(-14, 76)
PIP = 0.0001


def cache_files(cache, date, fetch):
    filename = f"EURUSDT-1m-{date}.zip"
    cache.mkdir(exist_ok=True, parents=True)
    for name in (filename + ".CHECKSUM", filename):
        path = cache / name
        if fetch and not path.exists():
            with urlopen(SOURCE + name, timeout=20) as response:
                body = response.read(300001)
            if not 0 < len(body) <= 300000:
                raise ValueError("unexpected public archive size")
            with path.open("xb") as out:
                out.write(body)
    raw = (cache / filename).read_bytes()
    digest, named = (cache / (filename + ".CHECKSUM")).read_text().split()
    if digest != hashlib.sha256(raw).hexdigest() or named.lstrip("*") != filename:
        raise ValueError("invalid publisher checksum")
    return filename, digest, raw


def minute_closes(raw, name, date):
    first = int(datetime.fromisoformat(date + "T00:00:00+00:00").timestamp())
    ticks_per_sec = 1_000_000 if date >= "2025-01-01" else 1000
    closes = {}
    with ZipFile(io.BytesIO(raw)) as z:
        if z.namelist() != [name.removesuffix(".zip") + ".csv"]:
            raise ValueError("unexpected archive member")
        with z.open(z.namelist()[0]) as packed:
            for row in csv.reader(io.TextIOWrapper(packed, encoding="utf-8")):
                opening, last = int(row[0]), int(row[6])
                seconds, fraction = divmod(opening, ticks_per_sec)
                if (
                    fraction
                    or seconds % 60
                    or not first <= seconds < first + 86400
                    or last != opening + 60 * ticks_per_sec - 1
                    or seconds + 60 in closes
                ):
                    raise ValueError("UTC minute or timestamp unit mismatch")
                count = int(row[8])
                close = float(row[4])
                if count < 0 or not math.isfinite(close) or close <= 0:
                    raise ValueError("invalid trade count or close")
                if count:
                    closes[seconds + 60] = close
    return closes


def source_marks(panel, prepared):
    receipt_path = ROOT / "docs/evidence" / f"data-driven-cpi-results-{panel}-20261119.json"
    receipt = json.loads(receipt_path.read_bytes())
    pair = next(p for p in receipt["pair_results"] if p["symbol"] == "EURUSD")
    minute_path = prepared / "EURUSD-minutes.csv.gz"
    if sha(minute_path) != pair["input_sha256"][minute_path.name]:
        raise ValueError("market source hash mismatch")
    events = {
        row["release_utc"][:10]: int(datetime.fromisoformat(row["release_utc"]).timestamp())
        for row in pair["forecasts"]
        if row["release_utc"][:10] in SAMPLE[panel]
    }
    if set(events) != set(SAMPLE[panel]):
        raise ValueError("unscored or missing development event")
    wanted = {clock + k * 60 for clock in events.values() for k in range(-76, 137)}
    mids = {}
    with gzip.open(minute_path, "rt", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            t, fraction = divmod(int(row["at_ms"]), 1000)
            if t in wanted and not fraction and 250 <= t * 1000 - int(row["last_ms"]) <= 60_000:
                mids[t] = (float(row["bid"]) + float(row["ask"])) / 2
    return events, mids, sha(receipt_path)


def window_returns(marks, clock, j):
    at = clock + 60 * j
    return (marks[at] - marks[at - 60]) / PIP


def compare(closes, mids, clock, omit_first_five):
    js = [
        j
        for j in WINDOW
        if not (omit_first_five and 1 <= j <= 5)
        and all(clock + 60 * k in closes for k in (j - 1, j))
        and all(clock + 60 * (k + shift) in mids for shift in SHIFTS for k in (j - 1, j))
    ]
    a = [window_returns(closes, clock, j) for j in js]
    return dict(
        matched_returns=len(js),
        return_correlations={
            shift: round(correlation(a, [window_returns(mids, clock, j + shift) for j in js]), 6)
            for shift in SHIFTS
        },
    )


def run(args):
    rows, inputs = [], {}
    for panel, dates in SAMPLE.items():
        events, mids, inputs[panel] = source_marks(panel, getattr(args, panel))
        for date in dates:
            name, digest, raw = cache_files(args.cache, date, args.fetch)
            closes = minute_closes(raw, name, date)
            clock = events[date]
            rows.append(
                dict(
                    date=date,
                    panel=panel,
                    source_url=SOURCE + name,
                    sha256=digest,
                    archive_timestamp_unit="microsecond" if date >= "2025-01-01" else "millisecond",
                    observed_first_minute_move_pips=round(window_returns(closes, clock, 1), 6)
                    if clock in closes and clock + 60 in closes
                    else None,
                    full=compare(closes, mids, clock, False),
                    excluding_first_five=compare(closes, mids, clock, True),
                )
            )
    save(
        args.output,
        dict(
            program_sha256=sha(__file__),
            score_receipts=inputs,
            source_specification="https://github.com/binance/binance-public-data",
            interpretation=(
                "Compare signed EUR/USDT 1m returns at UTC t with EUR/USD midpoint returns at "
                "vendor-labeled t+shift. A +60 match means the vendor labels the same movement "
                "one hour later. The proxy is a traded stablecoin pair, not a fiat fill, and "
                "closes include up to 250ms more activity than the modeled quote boundary. "
                "Only intervals with transactions in both Binance candles enter correlation. "
                "Five cases test the clock, not directional returns."
            ),
            observations=rows,
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true")
    for key in ("earlier", "primary", "cache", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    run(parser.parse_args())

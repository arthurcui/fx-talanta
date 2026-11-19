"""Verify one UTC decision boundary per source month against original HistData quotes."""

import argparse
import csv
import gzip
import math
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile

from tools.research.discovery_extract import save, sha
from tools.research.extract_quote_path import path_features


def probe(archive, target):
    # Parse only the target window. HistData timestamps use fixed EST year round.
    low, high = target - timedelta(minutes=16), target + timedelta(minutes=1)
    est_offset = timedelta(hours=5)
    left = (low - est_offset).strftime("%Y%m%d %H%M%S").encode()
    right = (high - est_offset).strftime("%Y%m%d %H%M%S").encode()
    quotes = []
    with ZipFile(archive) as zipped:
        (member,) = [entry for entry in zipped.namelist() if entry.lower().endswith(".csv")]
        with zipped.open(member) as stream:
            for line in stream:
                stamp = line.split(b",", 1)[0]
                if stamp >= right:
                    break
                if stamp < left:
                    continue
                time = datetime.strptime(stamp.decode(), "%Y%m%d %H%M%S%f").replace(tzinfo=UTC)
                milliseconds = round((time + est_offset).timestamp() * 1000)
                _, bid, ask, _ = line.decode().split(",")
                quotes.append((milliseconds, Decimal(bid), Decimal(ask)))
    return sorted(quotes, key=lambda q: q[0])


def expected_at(quotes, at):
    cutoff = at - 250
    path = [
        (t, i, int((b + a) * 100000000))
        for i, (t, b, a) in enumerate(quotes)
        if cutoff - 900000 <= t < cutoff
    ]
    feature, state = path_features(path, cutoff)
    current = [(t, b, a) for t, b, a in quotes if cutoff - 60000 <= t < cutoff]
    minute = None
    if current:
        t, bid, ask = current[-1]
        mids = [(a + b) / 2 for _, b, a in current]
        endpoint = next(((t, b, a) for t, b, a in quotes if at <= t < at + 60000), (0, 0, 0))
        minute = [at, t, bid, ask, max(mids), min(mids), len(current), *endpoint]
    return feature, state, minute


def read_boundaries(file, targets):
    with gzip.open(file, "rt", newline="") as stream:
        return {
            int(row["at_ms"]): row for row in csv.DictReader(stream) if int(row["at_ms"]) in targets
        }


def verify(cache_dir, minute_dir, path_dir, output):
    receipt = []
    for symbol in ("EURUSD", "USDJPY"):
        files = {}
        for archive in sorted(cache_dir.glob(f"{symbol}-*.zip")):
            month = archive.stem.split("-")[1]
            if not "202401" <= month <= "202509":
                raise ValueError("unexpected month in expanded development input")
            first = datetime.strptime(month, "%Y%m").replace(tzinfo=UTC, hour=14)
            probe_date = first + timedelta(days=(1 - first.weekday()) % 7)
            files[round(probe_date.timestamp() * 1000)] = (archive, probe_date)
        if len(files) != 21:
            raise ValueError("expected 21 development archives per symbol")
        minutes = read_boundaries(minute_dir / f"{symbol}-minutes.csv.gz", files)
        paths = read_boundaries(path_dir / f"{symbol}-path.csv.gz", files)
        for at, (archive, target) in files.items():
            quotes = probe(archive, target)
            feature, state, minute = expected_at(quotes, at)
            # An unrecorded market minute must stay missing.
            assert (minute is None) == (at not in minutes)
            if minute:
                for actual, expected in zip(minutes[at].values(), minute, strict=True):
                    assert math.isclose(float(actual), float(expected), rel_tol=0, abs_tol=1e-10)
            if at in paths:
                assert paths[at]["state"] == state, (symbol, target, state, paths[at])
            else:
                assert not any(at - 900250 <= t < at - 250 for t, _, _ in quotes)
            if feature:
                for k, value in feature.items():
                    assert math.isclose(float(paths[at][k]), value, rel_tol=0, abs_tol=1e-11)
            receipt.append(
                dict(
                    symbol=symbol,
                    archive=archive.name,
                    sha256=sha(archive),
                    utc=target.isoformat(),
                    path_state=state,
                    minute_present=bool(minute),
                )
            )
    save(
        output,
        {
            "sampling": "First Tuesday at 14:00 UTC per month per symbol",
            "minute_fields": 10,
            "path_reference": "Previously raw-verified path_features",
            "boundaries": receipt,
            "passed": True,
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("cache", "minutes", "paths", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    verify(args.cache, args.minutes, args.paths, args.output)

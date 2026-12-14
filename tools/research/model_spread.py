"""Derive a history folder whose missing spreads are filled with a modeled spread.

Some broker MT5 histories store spread=0 on older M1 bars, so the fetcher's
ask (bid + bar spread) equals bid there. This tool writes a NEW folder:

- files of --source whose first_day is before --cutoff get, on every row whose
  ask_close <= bid_close, ask = bid + the median spread for that symbol and UTC
  hour; their ask_basis becomes MODELED_ASK;
- every other file is copied byte for byte.

The hourly medians come only from --source rows with a positive spread inside
[--profile-start, --profile-end). Keep that window before the holdout so the
holdout never shapes earlier periods. The source folder is never modified.

    python tools/research/model_spread.py --src fx-history-mt5 --out fx-history-modeled
"""

import argparse
import csv
import gzip
import hashlib
import json
import os
import shutil
from collections import Counter, defaultdict
from datetime import UTC, date, datetime
from pathlib import Path

from tools.research import fetch_history as fh

MODELED_ASK = "BID_PLUS_MODELED_HOURLY_MEDIAN_SPREAD"
BID = slice(1, 5)
ASK = slice(5, 9)


def read_rows(path):
    with gzip.open(path, "rt", newline="") as stream:
        reader = csv.reader(stream)
        header = next(reader)
        if header != list(fh.COLUMNS):
            raise ValueError(f"{path}: unexpected columns")
        return list(reader)


def epoch(day):
    return int(datetime.combine(date.fromisoformat(day), datetime.min.time(), UTC).timestamp())


def median(counter):
    total, seen = sum(counter.values()), 0
    for value in sorted(counter):
        seen += counter[value]
        if 2 * seen >= total:
            return value
    raise ValueError("empty profile")


def profile(src, manifest, source, start, end):
    lo, hi = epoch(start), epoch(end)
    counts = defaultdict(Counter)
    for key, entry in sorted(manifest["files"].items()):
        if entry["source"] != source or not entry["rows"]:
            continue
        if entry["last_day"] < start or entry["first_day"] >= end:
            continue
        for row in read_rows(src / key):
            minute = int(row[0])
            spread = int(row[8]) - int(row[4])
            if lo <= minute < hi and spread > 0:
                hour = datetime.fromtimestamp(minute, UTC).hour
                counts[(entry["symbol"], hour)][spread] += 1
    result = {}
    for symbol in sorted({s for s, _ in counts}):
        hours = [counts.get((symbol, h)) for h in range(24)]
        if not all(hours):
            raise ValueError(f"{symbol}: profile window lacks spreads for some UTC hours")
        result[symbol] = [median(c) for c in hours]
    if not result:
        raise ValueError("profile window has no positive spreads")
    return result


def model_rows(rows, spreads):
    modeled = 0
    out = []
    for row in rows:
        values = [int(v) for v in row[:9]]
        if values[8] <= values[4]:
            add = spreads[datetime.fromtimestamp(values[0], UTC).hour]
            values[ASK] = [b + add for b in values[BID]]
            modeled += 1
        out.append((*values, *row[9:]))
    return out, modeled


def derive(
    src,
    out,
    source="mt5",
    cutoff="2022-10-01",
    start="2022-10-01",
    end="2025-07-01",
    profile_src=None,
):
    """``profile_src`` (default ``src``) is the folder whose spreads form the profile,
    for histories such as 2005-2017 broker bars that carry no spreads at all."""
    src, out = Path(src), Path(out)
    profile_src = src if profile_src is None else Path(profile_src)
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty; choose a new folder")
    manifest = json.loads((src / "manifest.json").read_text())
    profile_manifest = json.loads((profile_src / "manifest.json").read_text())
    spreads = profile(profile_src, profile_manifest, source, start, end)
    files = {}
    for key, entry in sorted(manifest["files"].items()):
        target = out / key
        target.parent.mkdir(parents=True, exist_ok=True)
        if entry["source"] == source and entry["first_day"] < cutoff and entry["rows"]:
            rows, modeled = model_rows(read_rows(src / key), spreads[entry["symbol"]])
            payload = fh.encode(rows)
            target.write_bytes(payload)
            entry = {
                **entry,
                "ask_basis": MODELED_ASK,
                "modeled_rows": modeled,
                "sha256": hashlib.sha256(payload).hexdigest(),
                "bytes": len(payload),
            }
        else:
            shutil.copyfile(src / key, target)
        files[key] = entry
    derived = {
        **manifest,
        "files": files,
        "derived_from": {
            "manifest_sha256": hashlib.sha256((src / "manifest.json").read_bytes()).hexdigest(),
            "tool_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "modeled_source": source,
            "modeled_before": cutoff,
            "profile_window": [start, end],
            "profile_manifest_sha256": hashlib.sha256(
                (profile_src / "manifest.json").read_bytes()
            ).hexdigest(),
            "profile_points": spreads,
            "rule": "ask = bid + median(spread | symbol, UTC hour) where ask_close <= bid_close",
        },
    }
    tmp = out / "manifest.json.part"
    tmp.write_text(json.dumps(derived, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, out / "manifest.json")
    return derived


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--src", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--source", default="mt5", help="manifest source whose spreads are missing")
    p.add_argument("--cutoff", default="2022-10-01", help="model files starting before this")
    p.add_argument("--profile-start", default="2022-10-01")
    p.add_argument("--profile-end", default="2025-07-01", help="keep at or before the holdout")
    p.add_argument("--profile-src", help="folder whose spreads form the profile (default --src)")
    args = p.parse_args(argv)
    derived = derive(
        args.src,
        args.out,
        args.source,
        args.cutoff,
        args.profile_start,
        args.profile_end,
        args.profile_src,
    )
    modeled = sum(e.get("modeled_rows", 0) for e in derived["files"].values())
    print(f"Modeled {modeled:,} rows; profile points by UTC hour:")
    for symbol, points in derived["derived_from"]["profile_points"].items():
        print(f"  {symbol}: {points}")


if __name__ == "__main__":
    main()

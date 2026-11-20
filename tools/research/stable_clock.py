"""Cross-check native Dukascopy quote timestamps on exposed FX development history."""

import argparse
import calendar
import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.request import urlopen

import numpy as np
import pyarrow.parquet as pq

from tools.research.cpi_replication_history import source_arrays
from tools.research.discovery_extract import sha
from tools.research.prepare_context_history import month_ticks
from tools.research.stable_clock_gmo import LAGS as GMO_LAGS
from tools.research.stable_clock_gmo import civil_check

CACHE = Path(".local/stable-session-clock")
EVIDENCE = Path("docs/evidence")
OUTPUT = EVIDENCE / "stable-clock-january-2024.json"
REV = "2c91278a85c3479b0c3453eb8f3f3402f3b2ecf3"
REPO = "https://huggingface.co/datasets/expected-value/dukascopy-ticks"
MONTHS = ("202311", "202312", "202401")
HASHES = {
    "EURUSD": (
        "e96a49b81032349e23e66bf4fb21b2f4c48cbbd782edcea9fe32db52da916044",
        "58fc4c51615c06d0b6b52ed32732d7d5ee670136c5e41dbf73e6ccb925052a14",
        "0310606f2f53283e68142337f9bfe7dc283b851f89a4d6ac0bbce08399911df2",
    ),
    "USDJPY": (
        "d6a3233c58af184988a73873c9704be0d7b94f9b9a95ba22396bc65f6207bb92",
        "3224877069c3e4f49acc400fb7100162fddd2774597c70c5a5cacc083c1228d9",
        "a8b533d072683ab58cc33d5699e99f0e0465b8b0c71331b62f01c94e39765cf5",
    ),
}
FINE = (-2000, -1000, -500, -250, 0, 250, 500, 1000, 2000)
CIVIL = (-3600000, 0, 3600000)
HOURS = (2, 9, 15)


def native(symbol, month, fetch):
    family = symbol[:3].lower() + "_" + symbol[3:].lower()
    partition = month[:4] + "_" + month[4:]
    url = f"{REPO}/resolve/{REV}/{family}/{partition}.parquet"
    path = CACHE / f"{family}-{partition}.parquet"
    digest = HASHES[symbol][MONTHS.index(month)]
    if not path.exists() and fetch:
        path.parent.mkdir(parents=True, exist_ok=True)
        with urlopen(url, timeout=90) as response:
            payload = response.read(65_000_001)
        if len(payload) > 65_000_000 or hashlib.sha256(payload).hexdigest() != digest:
            raise ValueError("unrecognized native source response")
        with path.open("xb") as dst:
            dst.write(payload)
    if sha(path) != digest:
        raise ValueError("unrecognized native source fingerprint")
    table = pq.read_table(path, columns=["timestamp", "bid", "ask"])
    times = table["timestamp"].to_numpy().astype("datetime64[us]").astype(np.int64)
    bid, ask = (table[k].to_numpy() for k in ("bid", "ask"))
    yr, mo = int(month[:4]), int(month[4:])
    first = int(datetime(yr, mo, 1, tzinfo=UTC).timestamp() * 1000)
    end = first + 86400000 * calendar.monthrange(yr, mo)[1]
    if (
        not len(times)
        or np.any(times % 1000)
        or np.any(np.diff(times) <= 0)
        or times[0] < first * 1000
        or times[-1] >= end * 1000
        or not np.isfinite(bid).all()
        or not np.isfinite(ask).all()
        or np.any((ask < bid) | (bid <= 0))
    ):
        raise ValueError(f"unexpected native timestamp, ordering or bid/ask: {path}")
    return (times // 1000, bid, ask), {
        "path": path.as_posix(),
        "sha256": digest,
        "url": url,
        "ticks": len(times),
        "first_ms": int(times[0] // 1000),
        "last_ms": int(times[-1] // 1000),
    }


def historical(symbol, month):
    earlier = month < "202401"
    if earlier:
        base = Path(".local/cpi-surprise-20261119/earlier-history/cache")
        document = EVIDENCE / "data-driven-cpi-history-earlier-20261119.json"
    else:
        base = Path(".local/context-history-20261119/cache")
        document = EVIDENCE / "data-driven-context-history-20261119.json"
    pins = json.loads(document.read_bytes())["sources"][symbol]["archives"]
    pin = next(row for row in pins if row["month"] == month)
    archive = base / f"{symbol}-{month}.zip"
    metadata = json.loads(archive.with_suffix(".json").read_bytes())
    if metadata["sha256"] != pin["archive_sha256"]:
        raise ValueError("historical cross-check source mismatch")
    arrays, _, _ = (source_arrays if earlier else month_ticks)(archive, symbol, month, metadata)
    return arrays, {"path": archive.as_posix(), "sha256": pin["archive_sha256"]}


def marks(series, grid, max_age):
    times, values = series
    ix = np.searchsorted(times, grid, side="right") - 1
    use = (ix >= 0) & (grid - times[ix] <= max_age)
    return np.where(use, values[ix], np.nan)


def test_lags(native_series, historical_series, day_ms, lags, step, max_age):
    blocks = [day_ms + h * 3600000 + np.arange(0, 3600000, step) for h in HOURS]
    returns = []
    for grid in blocks:
        series = [marks(native_series, grid, max_age)]
        series.extend(marks(historical_series, grid + lag, max_age) for lag in lags)
        changes = np.diff(np.array(series), axis=1)
        returns.append(changes[:, np.all(np.isfinite(changes), axis=0)])
    samples = np.hstack(returns)
    correlations = []
    for row in samples[1:]:
        if len(row) < 3 or min(np.std(row), np.std(samples[0])) < 1e-14:
            correlations.append(None)
        else:
            correlations.append(round(float(np.corrcoef(samples[0], row)[0, 1]), 6))
    return {
        "matched_per_hour": [r.shape[1] for r in returns],
        "matched": samples.shape[1],
        "return_correlations": correlations,
    }


def pass_clock(coarse, fine):
    cs = coarse["return_correlations"]
    fs = fine["return_correlations"]
    if any(s is None for s in (*cs, *fs)):
        return False
    return (
        coarse["matched"] >= 40
        and cs[1] >= 0.4
        and cs[1] >= max(cs[0], cs[2]) + 0.15
        and fine["matched"] >= 300
        and min(fine["matched_per_hour"]) >= 20
        and fs[FINE.index(0)] >= 0.20
        and abs(FINE[np.argmax(fs)]) <= 500
        and fs[FINE.index(0)] >= max(fs[0], fs[-1]) + 0.05
    )


def run(fetch):
    result = {
        "schema": "stable-session-quote-clock/1",
        "source": "Dukascopy millisecond UTC bid/ask as converted by expected-value",
        "cross_source": "HistData raw bid/ask under documented fixed EST to UTC convention",
        "documentation": [
            f"{REPO}/blob/{REV}/README.md",
            "https://wiki.dukascopy.com/en/development/data-export",
            "https://www.histdata.com/f-a-q/data-files-detailed-specification/",
            "https://api.coin.z.com/fxdocs/en/#klines",
        ],
        "design": (
            "All nominal weekdays of the three development months. Sample 02, 09 and 15 UTC "
            "before considering strategy paths. For each lag compare same eligible midpoint "
            "changes without bridging sample blocks. Candidate shifts apply to HistData grid; "
            "source prices and times are never shifted for replay. A date passes at >=40 civil "
            "minute returns, zero correlation >=0.4 ahead of either +/-hour by 0.15; and >=300 "
            "paired one-second changes (>=20 per hour), zero correlation >=0.2 and >=0.05 ahead "
            "of either +/-2s, with best lag within 500ms. Fine endpoint quotes <=2000ms old. "
            "Clock evidence qualifies only the native, documented research clock on dated "
            "pass days; real venue latency and point-in-time receipt are unavailable. "
            "Nearly all native ticks are identical to HistData, so this proves archive agreement "
            "and not independent subsecond accuracy. Separately require GMO Coin FX BID candle "
            "close returns aligned to the right edge: >=40 matched minutes, >=10 per hour, "
            "zero correlation >=0.4 ahead of +/-1 minute and +/-1 hour by 0.15. The dated grade "
            "combines this independent civil check with the documented millisecond native clock. "
            "Every simulated entry must still enforce its own two-second quote-age rule."
        ),
        "civil_lags_ms": CIVIL,
        "fine_lags_ms": FINE,
        "independent_gmo_civil_lags_ms": GMO_LAGS,
        "pairs": {},
    }
    for symbol in HASHES:
        record = {"native_files": {}, "cross_check_files": {}, "days": [], "verified_utc": []}
        result["pairs"][symbol] = record
        for month in MONTHS:
            source, record["native_files"][month] = native(symbol, month, fetch)
            ref, record["cross_check_files"][month] = historical(symbol, month)
            series = [(t, (b + a) / 2) for t, b, a in (source, ref)]
            # Exact matching of timestamp, bid and ask across every source row indicates
            # shared feed lineage, even when the download publishers are separate.
            oi = np.searchsorted(ref[0], source[0], side="left")
            valid = oi < len(ref[0])
            j = oi[valid]
            exact = (
                (ref[0][j] == source[0][valid])
                & (ref[1][j] == source[1][valid])
                & (ref[2][j] == source[2][valid])
            )
            record["cross_check_files"][month]["identical_stamp_bid_ask_count"] = int(exact.sum())
            year, mo = int(month[:4]), int(month[4:])
            for number in range(1, calendar.monthrange(year, mo)[1] + 1):
                day = date(year, mo, number)
                if day.weekday() >= 5:
                    continue
                start = int(datetime(year, mo, number, tzinfo=UTC).timestamp()) * 1000
                civil = test_lags(*series, start, CIVIL, 60_000, 60_000)
                fine = test_lags(*series, start, FINE, 1000, 2000)
                independent = civil_check(symbol, day, source[0], source[1])
                same_stream = pass_clock(civil, fine)
                passed = same_stream and independent["passed"]
                record["days"].append(
                    {
                        "date": day.isoformat(),
                        "civil": civil,
                        "fine": fine,
                        "same_stream_integrity_passed": same_stream,
                        "independent_gmo": independent,
                        "passed": passed,
                    }
                )
                if passed:
                    record["verified_utc"].append(
                        [
                            day.isoformat() + "T00:00:00Z",
                            (day + timedelta(days=1)).isoformat() + "T00:00:00Z",
                        ]
                    )
            print(symbol, month, "clock checks finished", flush=True)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch", action="store_true", help="fetch missing pinned public partitions"
    )
    args = parser.parse_args()
    OUTPUT.write_bytes((json.dumps(run(args.fetch), indent=2, allow_nan=False) + "\n").encode())

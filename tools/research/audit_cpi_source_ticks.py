"""Check scored CPI observations directly against original development-only tick archives."""

import argparse
import hashlib
import json
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from itertools import pairwise
from pathlib import Path
from zipfile import ZipFile


def epoch(value):
    return round(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000)


def archive_clock(ms):
    est = timezone(-timedelta(hours=5))
    return datetime.fromtimestamp(ms / 1000, est).strftime("%Y%m%d %H%M%S%f")[:-3].encode()


def raw_event(args):
    cache, pair, audit, forecasts, lo, hi, archives = args
    sym, horizon = pair["symbol"], pair["horizon_minutes"]
    if (sym, horizon) not in {("EURUSD", 60), ("USDJPY", 30)}:
        raise ValueError("unexpected symbol or horizon")
    release = epoch(audit["release_utc"])
    boundary = epoch(audit["decision_utc"])
    if boundary - release != 15 * 60_000:
        raise ValueError("CPI first eligible decision must be 15 minutes after release")
    target = boundary + horizon * 60_000
    low = boundary - 62 * 60_000
    if not lo <= low < release < target + 60_000 < hi:
        raise ValueError("event window outside authorized development dates")
    month = audit["release_utc"][:7].replace("-", "")
    path = cache / f"{sym}-{month}.zip"
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if (
        archives[month]["archive_sha256"] != digest
        or path.stat().st_size != archives[month]["bytes"]
    ):
        raise ValueError("archive differs from the frozen acquisition receipt")
    lower, upper = archive_clock(low), archive_clock(target + 60_000)
    minute_closes = {}
    projected_exit = None
    prior_ref = None
    with ZipFile(path) as zipfile:
        member = f"DAT_ASCII_{sym}_T_{month}.csv"
        with zipfile.open(member) as rows:
            for line in rows:
                stamp = line[:18]
                if stamp >= upper:
                    break
                if stamp < lower:
                    continue
                moment = datetime.strptime(stamp.decode(), "%Y%m%d %H%M%S%f")
                moment = moment.replace(tzinfo=timezone(-timedelta(hours=5)))
                tick_ms = round(moment.timestamp() * 1000)
                _, bid, ask, _ = line.strip().split(b",")
                b, a = float(bid), float(ask)
                minute_close = ((tick_ms + 250) // 60_000 + 1) * 60_000
                minute_closes[minute_close] = (tick_ms, b, a)
                if release - 60_000 <= tick_ms < release - 250:
                    prior_ref = (tick_ms, b, a)
                if target <= tick_ms < target + 60_000 and projected_exit is None:
                    projected_exit = (tick_ms, b, a)
    if prior_ref is None or projected_exit is None:
        raise ValueError("original archive lacks the reference or selected exit")
    tick, b, a = minute_closes[boundary]
    entry_age = boundary - tick
    if not 250 <= entry_age <= 2000:
        raise ValueError("entry time fails native quote-age policy")
    _, xb, xa = projected_exit
    pip = 0.0001 if sym == "EURUSD" else 0.01
    if not 0 < b <= a or not 0 < xb <= xa or (a - b) / pip > 3 + 1e-9:
        raise ValueError("source quote fails spread or bid/ask checks")
    series = [
        sum(minute_closes[t][1:]) / 2 for t in range(boundary - 60 * 60_000, boundary + 1, 60_000)
    ]
    expected_scale = (
        math.sqrt(sum((y - x) ** 2 for x, y in pairwise(series))) * math.sqrt(horizon / 60) / pip
    )
    gross = ((xb + xa) - (b + a)) / (2 * pip)
    reaction = ((b + a) - (prior_ref[1] + prior_ref[2])) / (2 * pip)
    fees = 12 / (100_000 * pip) * ((xb + xa) / 2 if sym == "USDJPY" else 1.0)
    est_fees = 12 / (100_000 * pip) * ((b + a) / 2 if sym == "USDJPY" else 1.0)
    half_spread = (a - b + xa - xb) / (2 * pip)
    est_cost = (a - b) / (2 * pip) + audit["prior_exit_spread_allowance_pips"] / 2 + est_fees
    base = [(xb - a) / pip - fees, (b - xa) / pip - fees]
    stress = [n - fees - half_spread for n in base]
    comparisons = [
        (audit["scale_pips"], expected_scale),
        (audit["initial_reaction_pips"], reaction),
        (audit["remaining_mid_pips"], gross),
        (audit["prospective_cost_pips"], est_cost),
        *zip(audit["observed_net_pips"], base, strict=True),
        *zip(audit["observed_stressed_net_pips"], stress, strict=True),
    ]
    for arm in ("reaction", "reaction_plus_surprise"):
        prediction = forecasts[arm]
        side = prediction["action"]
        idx = int(side == "SHORT")
        comparisons.append((prediction["net_pips"], 0.0 if side == "WAIT" else base[idx]))
        comparisons.append(
            (prediction["stressed_net_pips"], 0.0 if side == "WAIT" else stress[idx])
        )
    for observed, expected in comparisons:
        if not math.isclose(observed, expected, abs_tol=2e-8, rel_tol=1e-9):
            raise ValueError(f"raw observation differs for {sym} on {audit['release_utc']}")
    return dict(
        symbol=sym,
        release_utc=audit["release_utc"],
        quote_age_ms=entry_age,
        archive_sha256=digest,
        comparisons=len(comparisons),
        largest_absolute_discrepancy=max(abs(x - y) for x, y in comparisons),
    )


def main(panel, results, market_receipt, cache, dest):
    bounds = {
        "primary": ("2024-01-01", "2025-10-01"),
        "earlier_replication": ("2020-01-01", "2024-01-01"),
    }
    lo, hi = bounds[panel]
    docs = json.loads(results.read_bytes())
    if (
        docs["panel"] != panel
        or docs["trading_enabled"] is not False
        or docs["development"] != {"start": lo + "T00:00:00Z", "end": hi + "T00:00:00Z"}
    ):
        raise ValueError("result is outside the frozen offline development panel")
    source = market_receipt.read_bytes()
    market_hash = hashlib.sha256(source).hexdigest()
    if panel == "earlier_replication" and market_hash != docs["quote_receipt_sha256"]:
        raise ValueError("market receipt differs from the one used in the result")
    manifest = json.loads(source)["sources"]
    lo, hi = [epoch(d + "T00:00:00Z") for d in (lo, hi)]
    tasks = []
    for pair in docs["pair_results"]:
        symbol = pair["symbol"]
        source_symbol = manifest[symbol]
        if pair["input_sha256"] != {
            f"{symbol}-minutes.csv.gz": source_symbol["minute_sha256"],
            f"{symbol}-path.csv.gz": source_symbol["path_sha256"],
        }:
            raise ValueError("market receipt and study cite different prepared inputs")
        by_month = {a["month"]: a for a in source_symbol["archives"]}
        eligible_rows = [x for x in pair["forecasts"] if x["remaining_mid_pips"] is not None]
        if not eligible_rows:
            raise ValueError("no resolved forward forecasts to audit")
        chosen = [
            eligible_rows[i] for i in sorted({0, len(eligible_rows) // 2, len(eligible_rows) - 1})
        ]
        audit = {v["release_utc"]: v for v in pair["audit"]}
        for event in chosen:
            t = event["release_utc"]
            if audit[t]["state"] != "FORECAST":
                raise ValueError("forecast record has unexpected audit status")
            tasks.append((cache, pair, audit[t], event, lo, hi, by_month))
    with ThreadPoolExecutor(max_workers=2) as pool:
        detail = list(pool.map(raw_event, tasks))
    out = dict(
        schema="cpi-raw-tick-audit/1",
        panel=panel,
        study_sha256=hashlib.sha256(results.read_bytes()).hexdigest(),
        raw_acquisition_receipt_sha256=market_hash,
        verifier_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        rule="First, middle and last resolved forward forecast by release date for each pair.",
        checked=(
            "Reconstruct pre-release and entry quotes, 60-minute scale and first exit from raw "
            "ticks. Verify both directions at base and doubled costs, projected fees and both "
            "models' realized actions."
        ),
        samples=detail,
        verified=True,
    )
    with dest.open("x", encoding="utf-8", newline="\n") as sink:
        sink.write(json.dumps(out, indent=2) + "\n")
    print(
        "Original tick comparisons verified:",
        panel,
        len(detail),
        sum(x["comparisons"] for x in detail),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--panel", choices=["primary", "earlier_replication"], required=True)
    p.add_argument("--results", type=Path, required=True)
    p.add_argument("--market-receipt", type=Path, required=True)
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    main(a.panel, a.results, a.market_receipt, a.cache, a.output)

"""Describe January 2024 development swings in sampled minute-end midquotes."""

import argparse
import gzip
import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[2]
RECEIPT = Path("docs/evidence/data-driven-context-history-20261119.json")
PREPARED = Path(".local/context-history-20261119/prepared")
OUTPUT = Path("docs/evidence/stabilized-session-swing-profile.json")
START = int(datetime(2024, 1, 1, tzinfo=UTC).timestamp() * 1000)
STOP = int(datetime(2024, 2, 1, tzinfo=UTC).timestamp() * 1000)
MINUTE = 60_000
PIPS = {"EURUSD": Decimal("0.0001"), "USDJPY": Decimal("0.01")}
THRESHOLDS = (5, 10)


def confirmed_legs(samples, threshold):
    """Yield excursion, extreme-to-extreme time, confirmation interval and lag.

    Inputs are (minute index, midpoint in pips) from one continuous segment.
    The first direction and the unfinished final move lack two confirmed turns.

    >>> list(confirmed_legs(enumerate([0, 5, 10, 6, 5, 2]), 5))
    []
    >>> list(confirmed_legs(enumerate([0, 5, 10, 6, 5, 2, 7, 9]), 5))
    [(8, 3, 2, 1)]
    """
    direction = 0
    high = low = previous = None
    for minute, price in samples:
        if high is None:
            high = low = (minute, price)
            continue
        if direction == 0:
            if price > high[1]:
                high = minute, price
            if price < low[1]:
                low = minute, price
            if price - low[1] >= threshold:
                direction = 1
            elif high[1] - price >= threshold:
                direction = -1
            continue
        if direction == 1:
            if price > high[1]:
                high = minute, price
            if high[1] - price < threshold:
                continue
            pivot = high
            low = minute, price
        else:
            if price < low[1]:
                low = minute, price
            if price - low[1] < threshold:
                continue
            pivot = low
            high = minute, price
        if previous is not None:
            prev_minute, prev_price, prev_confirmation = previous
            yield (
                abs(pivot[1] - prev_price),
                pivot[0] - prev_minute,
                minute - prev_confirmation,
                minute - pivot[0],
            )
        previous = (*pivot, minute)
        direction = -direction


def summarize(legs):
    return {
        "confirmed_legs": len(legs),
        **{
            key: float(median(leg[i] for leg in legs)) if legs else None
            for i, key in enumerate(
                (
                    "median_extreme_to_extreme_pips",
                    "median_extreme_to_extreme_minutes",
                    "median_confirmation_to_confirmation_minutes",
                    "median_terminal_extreme_to_confirmation_minutes",
                )
            )
        },
    }


def panel(samples, max_age):
    legs = {threshold: [] for threshold in THRESHOLDS}
    segment = []
    segments = accepted = 0

    def finish_segment():
        nonlocal segments
        if segment:
            segments += 1
            for threshold in THRESHOLDS:
                legs[threshold].extend(confirmed_legs(segment, threshold))
            segment.clear()

    for minute, age, mid in samples:
        if mid is None or (max_age is not None and age > max_age):
            finish_segment()
            continue
        if segment and segment[-1][0] + 1 != minute:
            finish_segment()
        accepted += 1
        segment.append((minute, mid))
    finish_segment()
    if not accepted:
        raise ValueError("no usable January samples")
    return {
        "accepted_minute_rows": accepted,
        "rejected_minute_rows": len(samples) - accepted,
        "contiguous_usable_segments": segments,
        "by_reversal_threshold_pips": {k: summarize(legs[k]) for k in THRESHOLDS},
    }


def profile(symbol, registered):
    file = PREPARED / f"{symbol}-minutes.csv.gz"
    with (ROOT / file).open("rb") as compressed:
        digest = hashlib.file_digest(compressed, "sha256").hexdigest()
    if digest != registered["minute_sha256"]:
        raise ValueError(f"unrecognized development input for {symbol}")
    samples = []
    gaps = 0
    prior_at = None
    with gzip.open(ROOT / file, "rt", encoding="ascii") as stream:
        if stream.readline().strip().split(",")[:4] != ["at_ms", "last_ms", "bid", "ask"]:
            raise ValueError("unexpected minute schema")
        for line in stream:
            label, _, remainder = line.partition(",")
            at = int(label)
            if at >= STOP:
                break
            if at < START:
                continue
            if at % MINUTE or (prior_at is not None and at <= prior_at):
                raise ValueError("minute labels must increase on whole-minute boundaries")
            if prior_at is not None and at - prior_at != MINUTE:
                gaps += 1
            prior_at = at
            last, bid_text, ask_text, _ = remainder.split(",", 3)
            age = at - int(last)
            if not 250 < age <= MINUTE + 250:
                raise ValueError("source quote outside prepared minute")
            mid = None
            if int(last) >= START:
                bid, ask = Decimal(bid_text), Decimal(ask_text)
                if not (bid.is_finite() and ask.is_finite() and 0 < bid <= ask):
                    raise ValueError("invalid bid/ask")
                mid = (bid + ask) / (2 * PIPS[symbol])
            samples.append((at // MINUTE, age, mid))
    return {
        "prepared_file": file.as_posix(),
        "verified_prepared_sha256": digest,
        "pip_size": str(PIPS[symbol]),
        "observed_minute_rows": len(samples),
        "missing_minute_discontinuities": gaps,
        "primary_age_at_most_2s": panel(samples, 2000),
        "sensitivity_every_observed_bucket": panel(samples, None),
    }


def report():
    receipt = json.loads((ROOT / RECEIPT).read_text())
    if receipt["release_cut_utc"] != "2025-10-01T00:00:00+00:00":
        raise ValueError("development preparation cutoff changed")
    return {
        "scope": "Descriptive measurement on exposed history. No event or session labels.",
        "period_source_labels": "[2024-01-01T00:00Z, 2024-02-01T00:00Z)",
        "method": (
            "Use the last bid/ask midpoint observed by each minute cutoff (boundary minus "
            "250 ms). Primary requires age at the boundary of at most 2,000 ms and resets "
            "on a stale sample. Sensitivity uses every actual in-window quote at bucket end, "
            "potentially up to 60,250 ms old, solely for descriptive measurement. Both reset "
            "at missing minutes. Highs/lows refer only to sampled midpoints. A threshold "
            "reversal confirms a pivot at the current boundary. Retain the earliest tied "
            "extreme and count a leg only after both pivots have confirmed. Drop both "
            "segment edges. Durations are differences between minute-grid labels."
        ),
        "limitations": (
            "Includes release and non-release periods. Sampling misses intraminute moves "
            "and fragmentation favors periods with frequent fresh quotes. Absolute UTC, "
            "session stabilization, tradability and predictive value are unverified."
        ),
        "development_receipt": RECEIPT.as_posix(),
        "reproduce": "python -m tools.research.session_swing_profile --write",
        "pairs": {symbol: profile(symbol, receipt["sources"][symbol]) for symbol in PIPS},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="Write the tracked JSON receipt")
    args = parser.parse_args()
    result = json.dumps(report(), indent=2) + "\n"
    if args.write:
        (ROOT / OUTPUT).write_text(result, encoding="utf-8")
    else:
        print(result, end="")

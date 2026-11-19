"""Describe release timing at the earliest scheduled research decision on development data."""

import argparse
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from statistics import median

import numpy as np

from fx_talanta.research.market_sessions import DEFINITIONS, zone
from tools.research.context_walk_forward import validate_segment
from tools.research.data_driven_discovery import samples
from tools.research.discovery_extract import ms, save, sha
from tools.research.market_context import MarketContext
from tools.research.quote_path_walk_forward import load_paths

EVIDENCE = Path("docs/evidence")
MINUTE = 60_000
WEEK = 7 * 24 * 60 * MINUTE


def offsets(t):
    dt = datetime.fromtimestamp(t / 1000, UTC)
    return tuple(dt.astimezone(zone(tz)).utcoffset() for tz, _, _ in DEFINITIONS.values())


def earliest_boundary(release, snapshot):
    available = (
        release + snapshot["availability_lag_seconds"] * 1000 + snapshot["quote_decision_lag_ms"]
    )
    return -(-available // (15 * MINUTE)) * 15 * MINUTE


def signed_move(row):
    return (row["net"][0] - row["net"][1]) / 2


def summary(records, key):
    initial = [r[key]["initial"] for r in records]
    later = [r[key]["later"] for r in records]
    return dict(
        events=len(records),
        median_initial_absolute_pips=median(map(abs, initial)) if records else None,
        median_remaining_absolute_pips=median(map(abs, later)) if records else None,
        same_direction=sum(a * b > 0 for a, b in zip(initial, later, strict=True)),
        opposite_direction=sum(a * b < 0 for a, b in zip(initial, later, strict=True)),
        zero_legs=sum(a * b == 0 for a, b in zip(initial, later, strict=True)),
    )


def run(prepared, output):
    plan = json.loads((EVIDENCE / "data-driven-context-plan-20261119.json").read_bytes())
    original = json.loads((EVIDENCE / "data-driven-discovery-plan-20261119.json").read_bytes())
    segment = validate_segment(plan, "expanded")
    study = json.loads((EVIDENCE / "data-driven-context-expanded-20261119.json").read_bytes())
    release_file = EVIDENCE / "data-driven-context-releases.json"
    snapshot = json.loads(release_file.read_bytes())
    store = MarketContext(snapshot)
    report = dict(
        schema="context-release-timing/1",
        program_sha256=sha(__file__),
        release_file_sha256=sha(release_file),
        risk_invariants=plan["risk_invariants"],
        trading_enabled=False,
        pairs=[],
    )
    for pair in study["pairs"]:
        symbol = pair["symbol"]
        horizon = pair["horizon_minutes"]
        minute_file = prepared / f"{symbol}-minutes.csv.gz"
        path_file = prepared / f"{symbol}-path.csv.gz"
        for f in (minute_file, path_file):
            assert sha(f) == pair["input_sha256"][f.name]
        data = np.loadtxt(minute_file, delimiter=",", skiprows=1)
        times = data[:, 0]
        paths = load_paths(path_file)
        rows, _ = samples(
            data,
            symbol,
            horizon,
            original | segment | dict(fit_end=segment["end"], select_end=segment["end"]),
        )
        eligible = {r["at"]: r for r in rows if paths.get(r["at"]) is not None}
        pip = 0.0001 if symbol == "EURUSD" else 0.01

        def mid_before(time, times=times, data=data):
            i = int(np.searchsorted(times, time))
            if i == len(times) or times[i] != time or not 250 <= time - data[i, 1] <= MINUTE:
                return None
            return float((data[i, 2] + data[i, 3]) / 2)

        def measurements(clock, boundary, mid_before=mid_before, eligible=eligible, pip=pip):
            prior = mid_before(clock)
            if prior is None or boundary not in eligible:
                return None
            return dict(
                initial=(mid_before(boundary) - prior) / pip,
                later=signed_move(eligible[boundary])
                if eligible[boundary]["net"] is not None
                else None,
            )

        families = {"FED", "US_CPI", "ECB" if symbol == "EURUSD" else "BOJ"}
        weeks = [
            (ms(f["window"]["select_end"]), ms(f["window"]["end"]))
            for f in pair["folds"]
            if f["status"] == "EVALUATED"
        ]
        rejected = Counter()
        retained = []
        for e in snapshot["events"]:
            clock = ms(e["release_utc"])
            if e["family"] not in families or not any(a <= clock < b for a, b in weeks):
                continue
            boundary = earliest_boundary(clock, snapshot)
            if not any(a <= clock and boundary + (horizon + 1) * MINUTE < b for a, b in weeks):
                rejected["partition_purge"] += 1
                continue
            event = measurements(clock, boundary)
            if event is None:
                rejected["missing_event_reference_quote_or_ineligible_boundary"] += 1
                continue
            # Pick the nearest eligible earlier same-weekday, same-clock control.
            # Eligibility uses only information available by its decision boundary.
            for n in (1, 2, 3, 4):
                shift = n * WEEK
                context = store.at(symbol, boundary - shift)
                if (
                    context is None
                    or context["us_release_last_2h"]
                    or context["local_release_last_2h"]
                    or context["open_center_holiday"]
                    != store.at(symbol, boundary)["open_center_holiday"]
                    or offsets(boundary - shift) != offsets(boundary)
                ):
                    continue
                control = measurements(clock - shift, boundary - shift)
                if control is not None:
                    break
            else:
                rejected["no_matching_control"] += 1
                continue
            if event["later"] is None or control["later"] is None:
                rejected["unresolved_fixed_pair"] += 1
                continue
            retained.append(
                dict(
                    family=e["family"],
                    release=e["release_utc"],
                    decision_lag_minutes=(boundary - clock) / MINUTE,
                    control_weeks_prior=n,
                    event=event,
                    control=control,
                )
            )
        report["pairs"].append(
            dict(
                symbol=symbol,
                horizon_minutes=horizon,
                excluded=dict(rejected),
                releases_in_forward_weeks=len(retained) + sum(rejected.values()),
                retained=retained,
                event_summary=summary(retained, "event"),
                control_summary=summary(retained, "control"),
                by_family={
                    f: summary([r for r in retained if r["family"] == f], "event")
                    for f in sorted(families)
                },
            )
        )
    json.dumps(report, allow_nan=False)
    save(output, report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepared", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.prepared, args.output)

"""Offline paired comparison of US CPI surprises on predeclared FX development dates."""

import argparse
import json
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from statistics import mean
from urllib.parse import urlparse

import numpy as np

from tools.research.context_walk_forward import validate_segment
from tools.research.data_driven_discovery import samples
from tools.research.diagnose_context_timing import MINUTE, earliest_boundary
from tools.research.discovery_extract import ms, save, sha
from tools.research.movement_cost_revision import decision, fit_cost_profile, prospective_cost
from tools.research.quote_path_walk_forward import fit_ridge, load_paths

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "docs/evidence"
ARMS = ("reaction", "reaction_plus_surprise")
MIN_FIT_EVENTS = 6


def utc_ms(value):
    time = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if time.tzinfo is None:
        raise ValueError("vintage and release times must specify the timezone")
    return int(time.timestamp() * 1000)


def event_inventory(catalog, snapshot, segment):
    start, end = ms(segment["start"]), ms(segment["end"])
    inventory = {
        ms(e["release_utc"]): e["release_utc"]
        for e in snapshot["events"]
        if e["family"] == "US_CPI" and start <= ms(e["release_utc"]) < end
    }
    verified = {}
    for e in catalog["events"]:
        clock = utc_ms(e["release_utc"])
        if clock not in inventory or clock in verified:
            raise ValueError(f"unexpected or duplicate decision date: {e['release_utc']}")
        if utc_ms(e["vintage_utc"]) >= clock:
            raise ValueError("release consensus is not verifiably available beforehand")
        if any(
            urlparse(e[key]).scheme != "https" or not urlparse(e[key]).netloc
            for key in ("source_url", "actual_url")
        ):
            raise ValueError("both archive links are required")
        actual, expected = (Decimal(str(e[k])) for k in ("actual_pct", "consensus_pct"))
        if not (actual.is_finite() and expected.is_finite()):
            raise ValueError("invalid CPI actual or consensus")
        verified[clock] = float(actual - expected)
    return inventory, verified


def verify_actuals(events, snapshot, actuals):
    official_urls = {
        ms(r["release_utc"]): r["source"] for r in snapshot["events"] if r["family"] == "US_CPI"
    }
    values = {
        r["source"]: Decimal(str(r["initial_cpi_u_all_items_yoy_percent"])) for r in actuals["rows"]
    }
    for event in events:
        url = official_urls[utc_ms(event["release_utc"])]
        if event["actual_url"] != url or values[url] != Decimal(str(event["actual_pct"])):
            raise ValueError("CPI actual differs from the archived first-release headline series")


def rolling_cost_profile(clock, rows, times, lookup, symbol, horizon):
    stop = datetime.fromtimestamp(clock / 1000, UTC).replace(hour=0, minute=0, second=0)
    start = stop
    weekdays = 0
    while weekdays < 30:
        start -= timedelta(days=1)
        weekdays += start.weekday() < 5
    left, right = (int(t.timestamp() * 1000) for t in (start, stop))
    fit = [
        r for r in rows[bisect_left(times, left) : bisect_left(times, right)] if r["end"] < right
    ]
    if sum(r["net"] is not None for r in fit) < 500:
        return None
    return fit_cost_profile(fit, lookup, symbol, horizon, right)


def observed_prediction(fit, event, entry, profile, symbol, width):
    prior = [r | {"x": r["x"][:width]} for r in fit]
    model = fit_ridge(prior, 1.0, minimum=MIN_FIT_EVENTS)
    current = event | {"x": event["x"][:width]}
    d = decision(model, current, entry, profile, symbol)
    if d["reason"] == "INVALID_INPUT":
        raise ValueError("invalid prediction or prospective cost")
    gross = None if event["net"] is None else (event["net"][0] - event["net"][1]) / 2
    selected = d["action"] != "WAIT"
    if selected:
        side = 0 if d["action"] == "LONG" else 1
        net = None if gross is None else event["net"][side]
        stress = None if gross is None else event["stress"][side]
    else:
        net = stress = 0.0
    return {
        "action": d["action"],
        "forecast_pips": d["movement_pips"],
        "forecast_error_squared": None
        if gross is None
        else ((d["movement_pips"] - gross) / event["scale"]) ** 2,
        "net_pips": net,
        "stressed_net_pips": stress,
        "fit_mean": model["mean"],
        "fit_sd": model["std"],
        "weights": model["weights"],
    }


def avg(values):
    return mean(values) if values else None


def summaries(rows):
    summary = {}
    for arm in ARMS:
        values = [r[arm] for r in rows]
        selected = [p for p in values if p["action"] != "WAIT"]
        closed = [p for p in selected if p["net_pips"] is not None]
        resolved = [p for p in values if p["forecast_error_squared"] is not None]
        summary[arm] = dict(
            forecasts=len(values),
            resolved_forecasts=len(resolved),
            mse=avg([p["forecast_error_squared"] for p in resolved]),
            zero_movement_mse=avg(
                [
                    (r["remaining_mid_pips"] / r["scale_pips"]) ** 2
                    for r in rows
                    if r["remaining_mid_pips"] is not None
                ]
            ),
            selected=len(selected),
            actions=dict(Counter(p["action"] for p in values)),
            resolved_signals=len(closed),
            unresolved_signals=len(selected) - len(closed),
            net_per_resolved_signal_pips=avg([p["net_pips"] for p in closed]),
            stress_per_resolved_signal_pips=avg([p["stressed_net_pips"] for p in closed]),
            net_per_resolved_forecast_pips=avg([p["net_pips"] for p in resolved]),
            stress_per_resolved_forecast_pips=avg([p["stressed_net_pips"] for p in resolved]),
            total_observed_net_pips=sum(p["net_pips"] for p in closed),
            total_observed_stressed_pips=sum(p["stressed_net_pips"] for p in closed),
        )
    paired = [r for r in rows if r[ARMS[0]]["forecast_error_squared"] is not None]
    delta = {}
    for metric in ("forecast_error_squared", "net_pips", "stressed_net_pips"):
        differences = [r[ARMS[1]][metric] - r[ARMS[0]][metric] for r in paired]
        by_quarter = defaultdict(list)
        for row, value in zip(paired, differences, strict=True):
            t = datetime.fromisoformat(row["release_utc"])
            by_quarter[f"{t.year}-Q{(t.month - 1) // 3 + 1}"].append(value)
        delta[metric] = dict(
            n=len(differences),
            mean=avg(differences),
            by_quarter={q: dict(events=len(v), mean=mean(v)) for q, v in by_quarter.items()},
            leave_one_date_out_mean_range=(
                [
                    (sum(differences) - max(differences)) / (len(differences) - 1),
                    (sum(differences) - min(differences)) / (len(differences) - 1),
                ]
                if len(differences) > 1
                else None
            ),
        )
    return summary, delta


def study_pair(
    symbol, horizon, fingerprint, prepared, segment, original, schedule, known, snapshot
):
    files = [prepared / f"{symbol}-{key}.csv.gz" for key in ("minutes", "path")]
    for f in files:
        if sha(f) != fingerprint[f.name]:
            raise ValueError("development file differs from the previously verified input")
    data = np.loadtxt(files[0], delimiter=",", skiprows=1, ndmin=2)
    paths = load_paths(files[1])
    rows, _ = samples(
        data,
        symbol,
        horizon,
        original | segment | dict(fit_end=segment["end"], select_end=segment["end"]),
    )
    rows = [row for row in rows if paths.get(row["at"]) is not None]
    eligible = {row["at"]: row for row in rows}
    times = list(eligible)
    lookup = {int(r[0]): r for r in data}
    pip = 0.0001 if symbol == "EURUSD" else 0.01
    events = []
    for clock, label in sorted(schedule.items()):
        record = {"release_utc": label}
        events.append(record)
        if clock not in known:
            record["state"] = "NO_VERIFIED_CONSENSUS"
            continue
        boundary = earliest_boundary(clock, snapshot)
        reference = lookup.get(clock)
        if reference is None or not 250 <= clock - reference[1] <= MINUTE:
            record["state"] = "MISSING_PRE_RELEASE_REFERENCE"
            continue
        if boundary not in eligible:
            record["state"] = "INELIGIBLE_FIRST_DECISION"
            continue
        entry = lookup[boundary]
        reaction = float((sum(entry[2:4]) - sum(reference[2:4])) / (2 * pip))
        record.update(
            state="ELIGIBLE",
            sample=eligible[boundary],
            initial_reaction_pips=reaction,
            surprise_percentage_points=known[clock],
            entry=entry,
            profile=rolling_cost_profile(clock, rows, times, lookup, symbol, horizon),
        )
    return dict(
        symbol=symbol,
        horizon_minutes=horizon,
        input_sha256=fingerprint,
        **score_events(symbol, events),
    )


def score_events(symbol, events):
    """Score chronological event records using only earlier resolved releases for fitting."""
    prior, forecasts, audit = [], [], []
    last_clock = None
    for item in events:
        label = item["release_utc"]
        clock = utc_ms(label)
        if last_clock is not None and last_clock >= clock:
            raise ValueError("release dates must be strictly chronological")
        last_clock = clock
        record = dict(release_utc=label, state=item["state"])
        audit.append(record)
        if record["state"] != "ELIGIBLE":
            continue
        sample, entry, profile = item["sample"], item["entry"], item["profile"]
        reaction, surprise = item["initial_reaction_pips"], item["surprise_percentage_points"]
        boundary = sample["at"]
        event = sample | {"x": [reaction / sample["scale"], surprise]}
        if (
            prior
            and prior[-1]["end"] >= clock
            or profile
            and profile["fit_endpoint_max_ms"] >= clock
            or not clock < boundary < event["end"]
        ):
            raise ValueError("training or forecast clock crosses release date")
        estimated = prospective_cost(entry, profile, symbol) if profile else {}
        record.update(
            prior_resolved_events=len(prior),
            decision_utc=datetime.fromtimestamp(boundary / 1000, UTC).isoformat(),
            target_end_ms=sample["end"],
            initial_reaction_pips=reaction,
            surprise_percentage_points=surprise,
            scale_pips=sample["scale"],
            remaining_mid_pips=(sample["net"][0] - sample["net"][1]) / 2
            if sample["net"] is not None
            else None,
            observed_net_pips=sample["net"],
            observed_stressed_net_pips=sample["stress"],
            prior_exit_spread_allowance_pips=profile["exit_spread_allowance_pips"]
            if profile
            else None,
            cost_fit_end_max_ms=profile["fit_endpoint_max_ms"] if profile else None,
            prospective_cost_pips=estimated.get("total_pips"),
            prospective_entry_half_spread_pips=estimated.get("entry_half_spread_pips"),
            prospective_fee_slippage_pips=estimated.get("fees_slippage_pips"),
        )
        if len(prior) < MIN_FIT_EVENTS:
            record["state"] = "FIT_WARMUP"
        elif profile is None:
            record["state"] = "INSUFFICIENT_PRIOR_COST_HISTORY"
        else:
            record["state"] = "FORECAST"
            predictions = {
                arm: observed_prediction(prior, event, entry, profile, symbol, width)
                for width, arm in enumerate(ARMS, 1)
            }
            forecasts.append(record | predictions)
        if event["net"] is not None:
            prior.append(event)
    summary, delta = summaries(forecasts)
    return dict(
        state_counts=dict(Counter(r["state"] for r in audit)),
        audit=audit,
        forecasts=forecasts,
        summary=summary,
        surprise_minus_reaction=delta,
    )


def run(args):
    plan = json.loads(args.plan.read_bytes())
    catalog = json.loads(args.events.read_bytes())
    base = json.loads((EVIDENCE / "data-driven-context-plan-20261119.json").read_bytes())
    if catalog["plan_sha256"] != sha(args.plan) or catalog["panel"] != args.panel:
        raise ValueError("consensus archive does not match this frozen plan and panel")
    source = json.loads((EVIDENCE / "data-driven-context-expanded-20261119.json").read_bytes())
    original = json.loads((EVIDENCE / "data-driven-discovery-plan-20261119.json").read_bytes())
    snapshot = json.loads((EVIDENCE / "data-driven-context-releases.json").read_bytes())
    if any(p["trading_enabled"] for p in (plan, base, source, original)):
        raise ValueError("offline research only")
    if plan["risk_invariants"] != base["risk_invariants"] or (
        base["risk_invariants"] != source["risk_invariants"]
    ):
        raise ValueError("risk settings changed")
    source_receipt = EVIDENCE / "data-driven-context-expanded-20261119.json"
    pairs = source["pairs"]
    start, end = plan["panels"][args.panel]
    expected = {
        "primary": ("2024-01-01", "2025-10-01"),
        "earlier_replication": ("2020-01-01", "2024-01-01"),
    }
    if (start, end) != expected[args.panel]:
        raise ValueError("development dates changed")
    segment = {"start": start + "T00:00:00Z", "end": end + "T00:00:00Z"}
    validate_segment(base | {"segments": {args.panel: segment}}, args.panel)
    if args.panel == "primary":
        bls = EVIDENCE / "context-cpi-first-release.json"
        actuals = json.loads(bls.read_bytes())
    else:
        bls = EVIDENCE / "data-driven-cpi-bls-older-20261119.json"
        releases = json.loads(bls.read_bytes())["events"]
        snapshot = snapshot | {
            "events": [
                dict(family="US_CPI", release_utc=r["release_utc"], source=r["actual_url"])
                for r in releases
            ]
        }
        actuals = {
            "rows": [
                dict(source=r["actual_url"], initial_cpi_u_all_items_yoy_percent=r["actual_pct"])
                for r in releases
            ]
        }
        source_receipt = args.prepared / "receipt.json"
        quote_receipt = json.loads(source_receipt.read_bytes())
        if ms(quote_receipt["start"]) != ms(segment["start"]) or ms(quote_receipt["end"]) != ms(
            segment["end"]
        ):
            raise ValueError("earlier source does not match the designated panel")
        pairs = []
        for symbol, horizon in base["horizons_minutes"].items():
            v = quote_receipt["sources"][symbol]
            months = [f"{y}{m:02}" for y in range(2020, 2024) for m in range(1, 13)]
            if v["months"] != months or len(quote_receipt["raw_monthly_checks"][symbol]) != len(
                months
            ):
                raise ValueError("incomplete earlier sources or raw monthly checks")
            pairs.append(
                dict(
                    symbol=symbol,
                    horizon_minutes=horizon,
                    input_sha256={
                        f"{symbol}-minutes.csv.gz": v["minute_sha256"],
                        f"{symbol}-path.csv.gz": v["path_sha256"],
                    },
                )
            )
    inventory, verified = event_inventory(catalog, snapshot, segment)
    registered = [
        datetime.fromtimestamp(t / 1000, UTC).date().isoformat() for t in sorted(inventory)
    ]
    if catalog["official_release_dates"] != registered:
        raise ValueError("calendar date coverage differs from the official inventory")
    verify_actuals(catalog["events"], snapshot, actuals)
    result = dict(
        schema="cpi-surprise-diagnostic/1",
        program_sha256=sha(__file__),
        plan_sha256=sha(args.plan),
        events_sha256=sha(args.events),
        official_actuals_sha256=sha(bls),
        quote_receipt_sha256=sha(source_receipt),
        panel=args.panel,
        development=segment,
        risk_invariants=base["risk_invariants"],
        trading_enabled=False,
        pair_results=[],
    )
    for p in pairs:
        symbol = p["symbol"]
        if p["horizon_minutes"] != {"EURUSD": 60, "USDJPY": 30}[symbol]:
            raise ValueError("horizon differs from frozen policy")
        result["pair_results"].append(
            study_pair(
                symbol,
                p["horizon_minutes"],
                p["input_sha256"],
                args.prepared,
                segment,
                original,
                inventory,
                verified,
                snapshot,
            )
        )
    json.dumps(result, allow_nan=False)
    save(args.output, result)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--panel", choices=("primary", "earlier_replication"), default="primary")
    for name in ("plan", "events", "prepared", "output"):
        p.add_argument("--" + name, type=Path, required=True)
    run(p.parse_args())

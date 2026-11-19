"""Matched walk-forward study of signed-return interactions with historical context."""

import argparse
import csv
import gzip
import json
import math
from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from tools.research.data_driven_discovery import FEATURES, samples
from tools.research.discovery_extract import ms, save, sha
from tools.research.movement_cost_revision import evaluate_policy, fit_cost_profile
from tools.research.quote_path_walk_forward import (
    PATH_FEATURES,
    aggregate,
    fit_ridge,
    folds,
    forecast_quality,
    load_paths,
    select,
)

ARMS = (
    "current_19",
    "current_19_plus_path_2",
    "current_21_plus_return15_x_centered_reversal",
    "previous_plus_context_levels_and_return15_interactions",
)
ROOT = Path(__file__).resolve().parents[2]
BENCHMARK = ROOT / "docs/evidence/data-driven-path-plan-20261119.json"
ORIGINAL = ROOT / "docs/evidence/data-driven-discovery-plan-20261119.json"


def validate_segment(plan, name):
    segment = plan["segments"][name]
    start, end = ms(segment["start"]), ms(segment["end"])
    if start >= end:
        raise ValueError("invalid development interval")
    for key in ("historical_holdout", "holdout"):
        protected = plan[key]
        if max(start, ms(protected["start"])) < min(end, ms(protected["end"])):
            raise ValueError(f"development interval overlaps {key}")
    return segment


def validate_timestamps(path, kind, start, end):
    """Read timestamp columns before permitting the model to parse quote values."""
    with gzip.open(path, "rt", encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            at = int(row["at_ms"])
            if kind == "minute":
                # Last shifted bucket may carry an end label just beyond the slice.
                if not start <= at <= end + 60_000:
                    raise ValueError("minute label outside development slice")
                times = [int(row["last_ms"]), int(row["exit_first_ms"])]
            else:
                if not start <= at < end:
                    raise ValueError("path label outside development slice")
                times = [int(row[k]) for k in ("first_ms", "last_ms") if row[k]]
            if any(t and not start <= t < end for t in times):
                raise ValueError("observed quote outside development slice")


def feature_names(context_fields):
    names = [*FEATURES, *PATH_FEATURES, "return_15m_x_centered_reversal"]
    names.extend(context_fields)
    names.extend("return_15m_x_" + field for field in context_fields)
    return names


def matched_features(row, path, context, fields):
    if path is None:
        return None, "missing_path"
    if context is None:
        return None, "missing_context"
    values = [context.get(name) for name in fields]
    if any(v is None or not math.isfinite(v) for v in values):
        return None, "missing_context"
    previous_return = row["x"][FEATURES.index("return_15m")]
    return (
        [*row["x"], *path, previous_return * (path[1] - 0.5), *values]
        + [previous_return * value for value in values],
        "matched",
    )


def assign_partition(row, bounds):
    at = row["at"]
    i = bisect_right(bounds, at) - 1
    if 0 <= i < 3 and row["end"] < bounds[i + 1]:
        return ("fit", "selection", "later")[i]
    return None


def fold_inputs(rows, times, window):
    bounds = [ms(window[k]) for k in ("start", "fit_end", "select_end", "end")]
    coverage = {k: Counter() for k in ("fit", "selection", "later")}
    matched = []
    for row in rows[bisect_left(times, bounds[0]) : bisect_left(times, bounds[-1])]:
        part = assign_partition(row, bounds)
        if part is None:
            continue
        state = row["coverage"]
        coverage[part][state] += 1
        if state == "matched":
            matched.append(row | {"part": part})
    return matched, coverage


def months_in_window(window):
    start = datetime.fromisoformat(window["start"])
    end = datetime.fromisoformat(window["end"])
    return {(start + timedelta(days=i)).strftime("%Y-%m") for i in range((end - start).days)}


def calibration_summary(rows, observations, decisions):
    row_at = {r["at"]: r for r in rows}
    decision_at = {d["at"]: d for d in decisions}
    values = []
    for obs in observations:
        if obs["net_pips"] is None:
            continue
        row = row_at[obs["at"]]
        gross = (row["net"][0] - row["net"][1]) / 2
        sign = 1 if obs["direction"] == "LONG" else -1
        decision = decision_at[obs["at"]]
        values.append(
            (
                sign * decision["movement_pips"],
                sign * gross,
                decision["cost"]["total_pips"],
                sign * gross - obs["net_pips"],
            )
        )
    return dict(
        resolved=len(values),
        sums=dict(
            zip(
                (
                    "predicted_gross_pips",
                    "observed_gross_pips",
                    "predicted_cost_pips",
                    "observed_cost_pips",
                ),
                np.sum(values, axis=0).tolist() if values else [0.0] * 4,
                strict=True,
            )
        ),
    )


def evaluate_arm(symbol, arm, rows, lookup, profile, protocol, names, window, policy_file):
    width = dict(zip(ARMS, (19, 21, 22, len(names)), strict=True))[arm]
    partitions = {k: [] for k in ("fit", "selection", "later")}
    for row in rows:
        partitions[row["part"]].append(row | {"x": row["x"][:width]})
    fit, selection, forward = (partitions[k] for k in ("fit", "selection", "later"))
    selected, admitted, grid = select(fit, selection, lookup, profile, symbol, protocol)
    model = selected["model"]
    fixed = model if model["penalty"] == 1.0 else fit_ridge(fit, 1.0)
    save(
        policy_file,
        dict(
            arm=arm,
            symbol=symbol,
            window=window,
            features=names[:width],
            selected_model=model,
            fixed_penalty_model=fixed,
            qualifying_selection=admitted,
            selection_grid=grid,
            cost_profile=profile,
            effective="CANDIDATE" if admitted else "WAIT",
            trading_enabled=False,
            risk_invariants=protocol["risk_invariants"],
        ),
    )
    diagnostic, observations, decisions = evaluate_policy(
        model, forward, lookup, profile, symbol, "later"
    )
    if admitted:
        effective = diagnostic
    else:
        effective, _, _ = evaluate_policy(model, forward, lookup, profile, symbol, "later", False)
    return dict(
        selection_qualified=admitted,
        selected_penalty=model["penalty"],
        forward_quality=forecast_quality(model, forward),
        fixed_penalty_quality=forecast_quality(fixed, forward),
        policy_sha256=sha(policy_file),
        diagnostic=diagnostic,
        effective=effective,
        calibration=calibration_summary(forward, observations, decisions),
    )


def summary(completed):
    if not completed:
        return {}
    result = {}
    for arm in ARMS:
        items = [fold["arms"][arm] for fold in completed]
        n = sum(i["forward_quality"]["resolved"] for i in items)
        zero_sse = sum(i["forward_quality"]["zero_sse"] for i in items)
        sse = sum(i["forward_quality"]["sse"] for i in items)
        economics = aggregate(items, "effective")
        total_cal = sum(i["calibration"]["resolved"] for i in items)
        result[arm] = dict(
            qualified_folds=sum(i["selection_qualified"] for i in items),
            forward_resolved=n,
            mse=sse / n if n else None,
            zero_mse=zero_sse / n if n else None,
            improvement_over_zero=1 - sse / zero_sse if zero_sse else None,
            fixed_penalty_mse=sum(i["fixed_penalty_quality"]["sse"] for i in items) / n
            if n
            else None,
            diagnostic=aggregate(items, "diagnostic"),
            effective=economics,
            mean_per_resolved_diagnostic={
                key: sum(i["calibration"]["sums"][key] for i in items) / total_cal
                if total_cal
                else None
                for key in items[0]["calibration"]["sums"]
            },
        )
    comparisons = {}
    for reference in ARMS[:-1]:
        diffs = []
        counts = []
        for f in completed:
            a, b = (f["arms"][k]["forward_quality"] for k in (reference, ARMS[-1]))
            if (a["resolved"], a["zero_sse"]) != (b["resolved"], b["zero_sse"]):
                raise ValueError("unmatched evaluation rows")
            diffs.append(b["sse"] - a["sse"])
            counts.append(a["resolved"])
        rng = np.random.default_rng(20261119)
        ix = rng.integers(len(counts), size=(2000, len(counts)))
        ns = np.sum(np.array(counts)[ix], axis=1)
        draws = np.sum(np.array(diffs)[ix], axis=1)[ns > 0] / ns[ns > 0]
        comparisons[reference] = dict(
            mse_delta=sum(diffs) / sum(counts) if sum(counts) else None,
            folds_better=sum(d < 0 for d in diffs),
            descriptive_week_resampling_interval=np.quantile(draws, [0.025, 0.975]).tolist()
            if len(draws)
            else None,
        )
    result["context_minus_reference"] = comparisons
    return result


def coverage_statistics(values_by_field):
    return {
        name: dict(
            matched=len(values),
            nonzero=sum(v != 0 for v in values),
            minimum=min(values, default=None),
            maximum=max(values, default=None),
        )
        for name, values in values_by_field.items()
    }


def run_pair(symbol, segment, plan, protocol, minutes_dir, paths_dir, store, output, months):
    minute = minutes_dir / f"{symbol}-minutes.csv.gz"
    path = paths_dir / f"{symbol}-path.csv.gz"
    start, end = ms(segment["start"]), ms(segment["end"])
    for file, kind in ((minute, "minute"), (path, "path")):
        validate_timestamps(file, kind, start, end)
    inputs = {p.name: sha(p) for p in (minute, path)}
    data = np.loadtxt(minute, delimiter=",", skiprows=1, ndmin=2)
    if data.shape[1] != 10 or np.any(np.diff(data[:, 0]) <= 0) or not np.all(np.isfinite(data)):
        raise ValueError("invalid minute input")
    paths = load_paths(path)
    fields = plan["context_fields"]
    names = feature_names(fields)
    horizon = protocol["horizons_minutes"][symbol]
    # Compute causal rows once. Each fold reapplies its own strict endpoint purge.
    sample_plan = (
        json.loads(ORIGINAL.read_text())
        | segment
        | dict(fit_end=segment["end"], select_end=segment["end"])
    )
    rows, availability = samples(data, symbol, horizon, sample_plan)
    context_values = {name: [] for name in fields}
    for row in rows:
        context = store.at(symbol, row["at"])  # The context store applies the availability delay.
        row["x"], row["coverage"] = matched_features(row, paths.get(row["at"]), context, fields)
        if row["coverage"] == "matched":
            for name in fields:
                context_values[name].append(context[name])
    times = [r["at"] for r in rows]
    lookup = {int(r[0]): r for r in data}
    details = []
    forward_times = set()
    forward_context = {name: [] for name in fields}
    for window in folds(protocol | segment):
        number = window["number"]
        matched, coverage = fold_inputs(rows, times, window)
        fold = dict(window=window, coverage=coverage, arms={})
        details.append(fold)
        if months is not None and (missing := months_in_window(window) - months):
            fold["unavailable_months"] = sorted(missing)
            fold["status"] = "INCOMPLETE_SOURCE"
            continue
        known = Counter(r["part"] for r in matched if r["net"] is not None)
        if (
            known["fit"] < protocol["minimum_fit_complete"]
            or not coverage["selection"]["matched"]
            or not coverage["later"]["matched"]
        ):
            fold["status"] = "INSUFFICIENT_MATCHED_ROWS"
            continue
        for row in matched:
            if row["part"] != "later":
                continue
            if row["at"] in forward_times:
                raise ValueError("overlapping outer evaluation timestamps")
            forward_times.add(row["at"])
            for index, name in enumerate(fields, start=22):
                forward_context[name].append(row["x"][index])
        profile = fit_cost_profile(matched, lookup, symbol, horizon, ms(window["fit_end"]))
        for arm in ARMS:
            filename = output / f"{symbol}-{number:03d}-{arm}.json"
            fold["arms"][arm] = evaluate_arm(
                symbol, arm, matched, lookup, profile, protocol, names, window, filename
            )
        fold["status"] = "EVALUATED"
        if number % 10 == 0:
            print(f"{symbol} finished fold {number}", flush=True)
    if inputs != {p.name: sha(p) for p in (minute, path)}:
        raise ValueError("development inputs changed")
    completed = [f for f in details if f["status"] == "EVALUATED"]
    return dict(
        symbol=symbol,
        horizon_minutes=horizon,
        input_sha256=inputs,
        causal_eligibility=availability,
        context_coverage=coverage_statistics(context_values),
        matched_forward_timestamps=len(forward_times),
        forward_context_coverage=coverage_statistics(forward_context),
        folds=details,
        evaluated=len(completed),
        summary=summary(completed),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("plan", "minutes", "paths", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--segment", required=True)
    parser.add_argument("--evidence", type=Path, help="New compact research receipt")
    parser.add_argument(
        "--months",
        type=Path,
        help="Expansion receipt with acquired YYYYMM archives per symbol",
    )
    args = parser.parse_args()
    from tools.research.market_context import CONTEXT_FIELDS, MarketContext

    plan = json.loads(args.plan.read_text())
    segment = validate_segment(plan, args.segment)
    protocol = json.loads(BENCHMARK.read_text())
    if tuple(plan["context_fields"]) != tuple(CONTEXT_FIELDS):
        raise ValueError("context fields differ from frozen protocol")
    for key in (
        "horizons_minutes",
        "risk_invariants",
        "native_quote_ceiling_ms",
        "availability_delay_ms",
        "source_spread_ceiling_pips",
        "fit_weekdays",
        "selection_weekdays",
        "forward_weekdays",
        "step_weekdays",
        "ridge_mean_loss_penalties",
        "minimum_fit_complete",
        "cadence_minutes",
        "minimum_selection_resolved",
        "selection_missing_allowed",
    ):
        if protocol[key] != plan[key]:
            raise ValueError(f"benchmark and comparison disagree on {key}")
    if plan["feature_arms"] != list(ARMS) or plan["fixed_penalty_sensitivity"] != 1.0:
        raise ValueError("comparison arms differ from frozen protocol")
    if plan["trading_enabled"] or args.segment == "expanded" and not args.months:
        raise ValueError("expanded development needs acquisition receipt and offline mode")
    args.output.mkdir(parents=True, exist_ok=False)
    store = MarketContext.load()
    source_receipt = json.loads(args.months.read_text())["sources"] if args.months else None
    result = dict(
        segment=segment,
        plan_sha256=sha(args.plan),
        benchmark_sha256=sha(BENCHMARK),
        original_sha256=sha(ORIGINAL),
        program_sha256=sha(__file__),
        risk_invariants=protocol["risk_invariants"],
        trading_enabled=False,
        fixed_penalty=1.0,
        features=feature_names(plan["context_fields"]),
        pairs=[],
    )
    for symbol in protocol["horizons_minutes"]:
        months = None
        if source_receipt is not None:
            source = source_receipt[symbol]
            months = {month[:4] + "-" + month[4:] for month in source["months"]}
            for data_dir, suffix, key in (
                (args.minutes, "minutes", "minute_sha256"),
                (args.paths, "path", "path_sha256"),
            ):
                if sha(data_dir / f"{symbol}-{suffix}.csv.gz") != source[key]:
                    raise ValueError(f"{symbol} {suffix} fingerprint differs from source receipt")
        pair = run_pair(
            symbol,
            segment,
            plan,
            protocol,
            args.minutes,
            args.paths,
            store,
            args.output,
            months,
        )
        save(args.output / f"{symbol}-result.json", pair)
        result["pairs"].append(pair)
    save(args.output / "result.json", result)
    if args.evidence:
        # Retain source fingerprints, fold economics, model hashes and denominator
        # checks. Per-day diagnostics and frozen coefficients stay in the run folder.
        receipt = {k: v for k, v in result.items() if k != "pairs"}
        receipt.update(full_result_sha256=sha(args.output / "result.json"), pairs=[])
        for pair in result["pairs"]:
            reduced = {k: v for k, v in pair.items() if k != "folds"}
            reduced["folds"] = []
            for fold in pair["folds"]:
                detail = {k: v for k, v in fold.items() if k != "arms"}
                detail["arms"] = {}
                for arm, item in fold["arms"].items():
                    copy = {**item}
                    for path in ("effective", "diagnostic"):
                        copy[path] = {
                            k: v
                            for k, v in item[path].items()
                            if k not in ("daily_net_pips", "sessions")
                        }
                    detail["arms"][arm] = copy
                reduced["folds"].append(detail)
            receipt["pairs"].append(reduced)
        save(args.evidence, receipt)
    print(json.dumps({p["symbol"]: p["evaluated"] for p in result["pairs"]}))


if __name__ == "__main__":
    main()

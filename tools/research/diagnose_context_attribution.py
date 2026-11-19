"""Post-result attribution of the fixed 22- and 30-feature forecasts on development dates."""

import argparse
import json
from pathlib import Path

import numpy as np

from tools.research.context_walk_forward import (
    ARMS,
    ORIGINAL,
    fold_inputs,
    matched_features,
    validate_segment,
    validate_timestamps,
)
from tools.research.data_driven_discovery import samples
from tools.research.discovery_extract import ms, save, sha
from tools.research.market_context import CONTEXT_FIELDS, MarketContext
from tools.research.quote_path_walk_forward import load_paths

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "docs/evidence"
PLAN = EVIDENCE / "data-driven-context-plan-20261119.json"
MODES = {
    "selected": ("selected_model", "forward_quality"),
    "fixed_one": ("fixed_penalty_model", "fixed_penalty_quality"),
}
TERMS = [
    "shared_refit_including_intercept",
    *CONTEXT_FIELDS,
    *["return_x_" + k for k in CONTEXT_FIELDS],
]


def moments(target, base, changes):
    delta = changes.sum(axis=1)
    error = target - base
    full = base + delta
    return {
        "n": len(base),
        "sse_22": float(error @ error),
        "sse_30": float((target - full) @ (target - full)),
        "sum_delta": float(delta.sum()),
        "sum_baseline_error": float(error.sum()),
        "sum_baseline_error_squared": float(error @ error),
        "sum_delta_squared": float(delta @ delta),
        "sum_delta_times_baseline_error": float(delta @ error),
        "term_allocated_sse_delta": dict(
            zip(TERMS, ((delta - 2 * error) @ changes).tolist(), strict=True)
        ),
    }


def combine(items):
    valid = [m for m in items if m["n"]]
    if not valid:
        return {"n": 0}
    summed = {k: sum(v[k] for v in valid) for k in valid[0] if k != "term_allocated_sse_delta"}
    n = summed["n"]
    allocations = {k: sum(v["term_allocated_sse_delta"][k] for v in valid) / n for k in TERMS}
    sse_change = summed["sse_30"] - summed["sse_22"]
    energy = summed["sum_delta_squared"] / n
    alignment = summed["sum_delta_times_baseline_error"] / n
    mean_delta = summed["sum_delta"] / n
    mean_residual = summed["sum_baseline_error"] / n
    sd_delta = max(energy - mean_delta**2, 0) ** 0.5
    sd_residual = max(summed["sse_22"] / n - mean_residual**2, 0) ** 0.5
    covariance = alignment - mean_delta * mean_residual
    np.testing.assert_allclose(
        [sum(allocations.values()), energy - 2 * alignment], sse_change / n, atol=1e-10
    )
    return dict(
        n=n,
        sse_delta=sse_change,
        mse_delta=sse_change / n,
        mean_delta=mean_delta,
        delta_rms=energy**0.5,
        variance_delta=sd_delta**2,
        cov_delta_prior_error=covariance,
        corr_delta_prior_error=covariance / (sd_delta * sd_residual)
        if sd_delta * sd_residual
        else None,
        delta_energy=energy,
        alignment_credit=2 * alignment,
        term_allocated_mse_delta=allocations,
    )


def contributions(model, features):
    width = len(model["mean"])
    z = np.clip((features[:, :width] - model["mean"]) / model["std"], -10, 10)
    weights = np.asarray(model["weights"])
    return np.c_[np.full(len(features), weights[0]), z * weights[1:]]


def groups(features, fit_rates):
    active = features[:, 22:25] != 0
    state = np.array(
        [
            "+".join(np.array(["us", "local", "holiday"])[conditions]) or "ordinary"
            for conditions in active
        ]
    )
    return {
        **{"state_" + s: state == s for s in set(state)},
        "any_release": active[:, :2].any(axis=1),
        "outside_any_release": ~active[:, :2].any(axis=1),
        "rate_outside_fit_range": (features[:, 25] < fit_rates.min())
        | (features[:, 25] > fit_rates.max()),
    }


def analyse_pair(segment_name, plan, pair, store, mins, paths_dir, run_dir):
    symbol, horizon = pair["symbol"], pair["horizon_minutes"]
    segment = validate_segment(plan, segment_name)
    start, end = ms(segment["start"]), ms(segment["end"])
    original = json.loads(ORIGINAL.read_bytes())
    minute = mins / f"{symbol}-minutes.csv.gz"
    path = paths_dir / f"{symbol}-path.csv.gz"
    for f, kind in [(minute, "minute"), (path, "path")]:
        assert sha(f) == pair["input_sha256"][f.name]
        validate_timestamps(f, kind, start, end)
    data = np.loadtxt(minute, delimiter=",", skiprows=1)
    paths = load_paths(path)
    rows, _ = samples(
        data,
        symbol,
        horizon,
        original | segment | {"fit_end": segment["end"], "select_end": segment["end"]},
    )
    for row in rows:
        row["x"], row["coverage"] = matched_features(
            row, paths.get(row["at"]), store.at(symbol, row["at"]), CONTEXT_FIELDS
        )
    times = [r["at"] for r in rows]
    folds = []
    for fold in pair["folds"]:
        if fold["status"] != "EVALUATED":
            continue
        window = fold["window"]
        matched, _ = fold_inputs(rows, times, window)
        fit = np.array([r["x"] for r in matched if r["part"] == "fit" and r["net"] is not None])
        forward = [r for r in matched if r["part"] == "later" and r["net"] is not None]
        features = np.array([r["x"] for r in forward])
        target = np.array([(r["net"][0] - r["net"][1]) / (2 * r["scale"]) for r in forward])
        masks = groups(features, fit[:, 25])
        pols = []
        for arm in ARMS[-2:]:
            policy_path = run_dir / f"{symbol}-{window['number']:03d}-{arm}.json"
            assert sha(policy_path) == fold["arms"][arm]["policy_sha256"]
            pol = json.loads(policy_path.read_bytes())
            assert pol["risk_invariants"] == plan["risk_invariants"] and not pol["trading_enabled"]
            pols.append(pol)
        item = dict(
            number=window["number"],
            forward_start=window["select_end"],
            modes={},
            fit_known_rate_levels=len(set(fit[:, 25])),
            fit_corr_return_and_return_times_rate=float(np.corrcoef(fit[:, 2], fit[:, 29])[0, 1]),
            different_selected_penalties=pols[0]["selected_model"]["penalty"]
            != pols[1]["selected_model"]["penalty"],
        )
        for mode, (key, quality) in MODES.items():
            base_terms, full_terms = (contributions(p[key], features) for p in pols)
            base, full = base_terms.sum(axis=1), full_terms.sum(axis=1)
            changes = np.c_[full_terms[:, :23].sum(axis=1) - base, full_terms[:, 23:]]
            score = moments(target, base, changes)
            for arm, metric in zip(ARMS[-2:], ("sse_22", "sse_30"), strict=True):
                expected = fold["arms"][arm][quality]
                assert expected["resolved"] == len(target)
                np.testing.assert_allclose(score[metric], expected["sse"], rtol=1e-10, atol=1e-9)
            np.testing.assert_allclose(changes.sum(axis=1), full - base, atol=1e-10)
            item["modes"][mode] = {
                "aggregate": score,
                "groups": {k: moments(target[v], base[v], changes[v]) for k, v in masks.items()},
            }
        folds.append(item)
    summary = {}
    for mode in MODES:
        aggregate = combine([f["modes"][mode]["aggregate"] for f in folds])
        group_names = sorted({k for f in folds for k in f["modes"][mode]["groups"]})
        grouped = {
            k: combine([f["modes"][mode]["groups"].get(k, {"n": 0}) for f in folds])
            for k in group_names
        }
        states = [v for k, v in grouped.items() if k.startswith("state_")]
        assert sum(v["n"] for v in states) == aggregate["n"]
        np.testing.assert_allclose(
            sum(v.get("sse_delta", 0) for v in states), aggregate["sse_delta"], atol=1e-7
        )
        summary[mode] = {"aggregate": aggregate, "groups": grouped}
    return dict(
        symbol=symbol,
        summary=summary,
        constant_rate_fit_folds=sum(f["fit_known_rate_levels"] == 1 for f in folds),
        median_fit_corr_return_vs_return_times_rate=float(
            np.median([f["fit_corr_return_and_return_times_rate"] for f in folds])
        ),
        different_penalty_folds=sum(f["different_selected_penalties"] for f in folds),
        folds=[
            dict(
                number=f["number"],
                forward_start=f["forward_start"],
                fit_known_rate_levels=f["fit_known_rate_levels"],
                modes={mode: combine([f["modes"][mode]["aggregate"]]) for mode in MODES},
            )
            for f in folds
        ],
    )


def run(output):
    plan = json.loads(PLAN.read_bytes())
    store = MarketContext.load()
    expanded = ROOT / ".local/context-history-20261119/prepared"
    report = dict(
        program_sha256=sha(__file__),
        plan_sha256=sha(PLAN),
        trading_enabled=False,
        segments={},
        attribution=(
            "Full minus baseline prediction equals the shared-coefficient/intercept change "
            "plus four standardized context terms and four standardized interactions. "
            "Term j receives d_j * (full + base - 2*actual). This signed allocation splits "
            "cross terms equally in the frozen linear parameterization. Only state_ groups "
            "are mutually exclusive."
        ),
    )
    for name, (mins, paths) in {
        "expanded": (expanded, expanded),
        "exposed": (
            ROOT / ".local/discovery-20261119/inputs-v2",
            ROOT / ".local/path-walk-20261119/features",
        ),
    }.items():
        run_dir = ROOT / ".local/context-analysis-20261119" / name
        source = run_dir / "result.json"
        old = json.loads(source.read_bytes())
        receipt = json.loads((EVIDENCE / f"data-driven-context-{name}-20261119.json").read_bytes())
        assert sha(source) == receipt["full_result_sha256"] and old["plan_sha256"] == sha(PLAN)
        report["segments"][name] = dict(
            source_sha256=sha(source),
            pairs=[analyse_pair(name, plan, p, store, mins, paths, run_dir) for p in old["pairs"]],
        )
    save(output, report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
    run(parser.parse_args().output)

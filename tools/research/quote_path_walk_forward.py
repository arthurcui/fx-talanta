"""Pinned offline ablation: current features versus two causal quote-path features.

No broker authority. All windows are exposed development history. Model fitting
and selection see only the two earlier partitions; later outcomes cannot override
a selection-frozen WAIT. Cost, horizon, quote and risk rules stay unchanged.
"""

import argparse
import csv
import gzip
import json
import math
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from tools.research.data_driven_discovery import FEATURES, load_minutes, samples
from tools.research.discovery_extract import ms, save, sha
from tools.research.movement_cost_revision import (
    evaluate_policy,
    fit_cost_profile,
    movement_forecast,
    qualifies,
)

PATH_FEATURES = ["path_efficiency_15m", "reversal_frequency_15m"]
ARMS = ["current_19", "current_19_plus_path_2"]


def folds(plan):
    start = datetime.fromisoformat(plan["start"].replace("Z", "+00:00"))
    end = datetime.fromisoformat(plan["end"].replace("Z", "+00:00"))
    days = []
    while start < end:
        if start.weekday() < 5:
            days.append(start)
        start += timedelta(days=1)
    a, b, c = plan["fit_weekdays"], plan["selection_weekdays"], plan["forward_weekdays"]
    result = []
    for i in range(0, len(days) - a - b - c + 1, plan["step_weekdays"]):
        stop = days[i + a + b + c] if i + a + b + c < len(days) else end
        result.append(
            dict(
                number=len(result) + 1,
                start=days[i].isoformat(),
                fit_end=days[i + a].isoformat(),
                select_end=days[i + a + b].isoformat(),
                end=stop.isoformat(),
            )
        )
    return result


def load_paths(path):
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        rows = {}
        for r in csv.DictReader(stream):
            at = int(r["at_ms"])
            if at in rows:
                raise ValueError("duplicate path timestamp")
            if r["state"] == "valid":
                values = [float(r["efficiency"]), float(r["reversal_frequency"])]
                if not -1 <= values[0] <= 1 or not 0 <= values[1] <= 1:
                    raise ValueError("invalid path feature")
                rows[at] = values
            else:
                rows[at] = None
        return rows


def fit_ridge(rows, penalty, minimum=500):
    fitting = [r for r in rows if r["net"] is not None]
    if len(fitting) < minimum or any(r["part"] != "fit" for r in rows):
        raise ValueError("invalid fitting population")
    raw = np.array([r["x"] for r in fitting])
    means, sd = np.mean(raw, axis=0), np.std(raw, axis=0)
    sd[sd < 1e-10] = 1
    x = np.column_stack([np.ones(len(raw)), np.clip((raw - means) / sd, -10, 10)])
    y = np.array([(r["net"][0] - r["net"][1]) / (2 * r["scale"]) for r in fitting])
    regularizer = np.eye(x.shape[1]) * len(x) * penalty
    regularizer[0, 0] = 0
    weights = np.linalg.solve(x.T @ x + regularizer, x.T @ y)
    return dict(
        kind="gross_ridge_mean_loss",
        penalty=penalty,
        mean=means.tolist(),
        std=sd.tolist(),
        weights=weights.tolist(),
        fit_samples=len(x),
    )


def forecast_quality(model, rows):
    known = [r for r in rows if r["net"] is not None]
    prediction = np.array([movement_forecast(model, r) / r["scale"] for r in known])
    actual = np.array([(r["net"][0] - r["net"][1]) / (2 * r["scale"]) for r in known])
    sse = float(np.sum((prediction - actual) ** 2))
    zero = float(np.sum(actual**2))
    return dict(
        resolved=len(known),
        sse=sse,
        zero_sse=zero,
        mse=sse / len(known) if known else None,
        zero_mse=zero / len(known) if known else None,
        improvement_over_zero=1 - sse / zero if zero else None,
        correlation=float(np.corrcoef(prediction, actual)[0, 1])
        if len(actual) > 2 and np.std(prediction) > 0 and np.std(actual) > 0
        else None,
    )


def choose(candidates):
    passing = [c for c in candidates if c["qualified"]]
    selected = min(
        passing or candidates,
        key=lambda c: (
            c["quality"]["mse"] if c["quality"]["mse"] is not None else math.inf,
            -c["model"]["penalty"],
        ),
    )
    return selected, bool(passing)


def select(fitting, calibration, lookup, profile, symbol, plan):
    if any(r["part"] != "selection" for r in calibration):
        raise ValueError("selection must not see later observations")
    candidates = []
    for penalty in plan["ridge_mean_loss_penalties"]:
        model = fit_ridge(fitting, penalty, plan["minimum_fit_complete"])
        quality = forecast_quality(model, calibration)
        metrics, _, _ = evaluate_policy(model, calibration, lookup, profile, symbol, "selection")
        qualified = bool(
            qualifies(metrics)
            and quality["mse"] is not None
            and quality["mse"] < quality["zero_mse"]
        )
        candidates.append(
            dict(model=model, quality=quality, economics=metrics, qualified=qualified)
        )
    chosen, qualified = choose(candidates)
    return (
        chosen,
        qualified,
        [
            {k: v for k, v in c.items() if k != "model"} | {"penalty": c["model"]["penalty"]}
            for c in candidates
        ],
    )


def aggregate(items, field):
    metrics = [x[field] for x in items]
    count = sum(m["resolved"] for m in metrics)
    total = sum(m["sum_net_pips"] for m in metrics)
    stressed = sum(m["resolved"] * m["mean_stressed_net_pips"] for m in metrics if m["resolved"])
    missing = sum(m["unresolved"] for m in metrics)
    return dict(
        selected=sum(m["selected"] for m in metrics),
        resolved=count,
        unresolved=missing,
        mean_net_pips=total / count if count else None,
        sum_net_pips=total,
        mean_stressed_net_pips=stressed / count if count else None,
        passes_economic_screen=bool(count >= 30 and missing == 0 and total > 0 and stressed > 0),
    )


def summarize(pair):
    answer = {}
    for arm in ARMS:
        items = [f["arms"][arm] for f in pair["folds"]]
        n = sum(x["forward_quality"]["resolved"] for x in items)
        sse = sum(x["forward_quality"]["sse"] for x in items)
        zero = sum(x["forward_quality"]["zero_sse"] for x in items)
        answer[arm] = dict(
            qualified_folds=sum(x["selection_qualified"] for x in items),
            forward_resolved=n,
            forward_mse=sse / n,
            zero_mse=zero / n,
            improvement_over_zero=1 - sse / zero,
            diagnostic=aggregate(items, "diagnostic"),
            effective=aggregate(items, "effective"),
        )
    blocks = []
    for f in pair["folds"]:
        a, b = [f["arms"][arm]["forward_quality"] for arm in ARMS]
        assert a["resolved"] == b["resolved"] and math.isclose(
            a["zero_sse"], b["zero_sse"], abs_tol=1e-8
        )
        blocks.append((b["sse"] - a["sse"], a["resolved"]))
    rng = np.random.default_rng(20261119)
    draws = []
    for _ in range(2000):
        chosen = [blocks[i] for i in rng.integers(0, len(blocks), len(blocks))]
        draws.append(sum(x[0] for x in chosen) / sum(x[1] for x in chosen))
    answer["paired_feature_comparison"] = dict(
        mse_delta_path_minus_current=sum(x[0] for x in blocks) / sum(x[1] for x in blocks),
        path_better_folds=sum(x[0] < 0 for x in blocks),
        folds=len(blocks),
        descriptive_95pct_block_interval=np.quantile(draws, [0.025, 0.975]).tolist(),
        caveat="Seven exposed blocks; not independent strategy qualification",
    )
    return answer


def run(base, path_input, original_plan_path, plan_path, output):
    output.mkdir(parents=True, exist_ok=False)
    plan = json.loads(plan_path.read_text())
    original_plan = json.loads(original_plan_path.read_text())
    old = json.loads((base / "study-01/result.json").read_text())
    extraction = json.loads((path_input / "extraction.json").read_text())
    assert extraction["plan_sha256"] == sha(plan_path)
    assert plan["risk_invariants"] == original_plan["risk_invariants"]
    assert plan["native_quote_ceiling_ms"] == original_plan["native_quote_ceiling_ms"] == 2000
    protected = [
        p
        for directory in (base / "inputs-v2", base / "study-01", path_input)
        for p in directory.rglob("*")
        if p.is_file()
    ]
    protected.extend(
        [
            original_plan_path,
            plan_path,
            Path(__file__).with_name("data_driven_discovery.py"),
            Path(__file__).with_name("movement_cost_revision.py"),
        ]
    )
    fingerprints = {str(p.resolve()): sha(p) for p in protected}
    result = dict(
        schema="quote-path-walk-forward/1",
        program_sha256=sha(__file__),
        plan_sha256=sha(plan_path),
        extraction_sha256=sha(path_input / "extraction.json"),
        original_report_sha256=sha(base / "study-01/result.json"),
        risk_invariants=plan["risk_invariants"],
        trading_enabled=False,
        results=[],
    )
    allfolds = folds(plan)
    assert len(allfolds) == 7
    for symbol, horizon in plan["horizons_minutes"].items():
        receipt = next(r for r in old["sources"] if r["symbol"] == symbol)
        minute_path = base / "inputs-v2" / f"{symbol}-minutes.csv.gz"
        assert sha(minute_path) == receipt["minute_file_sha256"]
        path_file = path_input / f"{symbol}-path.csv.gz"
        path_receipt = next(r for r in extraction["sources"] if r["symbol"] == symbol)
        assert sha(path_file) == path_receipt["file_sha256"]
        data = load_minutes(minute_path)
        lookup = {int(r[0]): r for r in data}
        paths = load_paths(path_file)
        pair = dict(
            symbol=symbol, horizon_minutes=horizon, folds=[], source_sha256=receipt["index_sha256"]
        )
        for window in allfolds:
            number = window["number"]
            foldplan = original_plan | {k: v for k, v in window.items() if k != "number"}
            rows, reasons = samples(data, symbol, horizon, foldplan)
            exclusions = Counter(r["part"] for r in rows if paths.get(r["at"]) is None)
            matched = [r for r in rows if paths.get(r["at"]) is not None]
            fit = [r for r in matched if r["part"] == "fit"]
            profile = fit_cost_profile(matched, lookup, symbol, horizon, ms(window["fit_end"]))
            fold = dict(
                window=window,
                original_eligibility=reasons,
                path_exclusions=dict(exclusions),
                matched_counts=dict(Counter(r["part"] for r in matched)),
                cost_profile=profile,
                arms={},
            )
            for arm in ARMS:
                augmented = arm == ARMS[1]
                arm_rows = [
                    r | {"x": r["x"] + paths[r["at"]] if augmented else list(r["x"])}
                    for r in matched
                ]
                fit = [r for r in arm_rows if r["part"] == "fit"]
                calibration = [r for r in arm_rows if r["part"] == "selection"]
                forward = [r for r in arm_rows if r["part"] == "later"]
                selected, qualified, grid = select(fit, calibration, lookup, profile, symbol, plan)
                policy = dict(
                    schema="quote-path-fold-policy/1",
                    symbol=symbol,
                    arm=arm,
                    window=window,
                    features=FEATURES + (PATH_FEATURES if augmented else []),
                    model=selected["model"],
                    horizon_minutes=horizon,
                    threshold=0,
                    selection_quality=selected["quality"],
                    selection_economics=selected["economics"],
                    cost_profile=profile,
                    selection_qualified=qualified,
                    effective_policy="CANDIDATE" if qualified else "WAIT",
                    risk_invariants=plan["risk_invariants"],
                    execution_enabled=False,
                    plan_sha256=sha(plan_path),
                )
                prefix = f"{symbol}-fold-{number:02}-{arm}"
                policy_path = output / f"{prefix}-policy.json"
                save(policy_path, policy)  # Durable freeze BEFORE accessing forward metrics.
                diagnostic, observations, decisions = evaluate_policy(
                    selected["model"], forward, lookup, profile, symbol, "later"
                )
                effective, effective_obs, effective_dec = evaluate_policy(
                    selected["model"], forward, lookup, profile, symbol, "later", qualified
                )
                quality = forecast_quality(selected["model"], forward)
                fold["arms"][arm] = dict(
                    selection_grid=grid,
                    selection_qualified=qualified,
                    selected_penalty=selected["model"]["penalty"],
                    policy_sha256=sha(policy_path),
                    forward_quality=quality,
                    diagnostic=diagnostic,
                    effective=effective,
                )
                audit = dict(
                    rows=forward,
                    diagnostic_decisions=decisions,
                    diagnostic_observations=observations,
                    effective_decisions=effective_dec,
                    effective_observations=effective_obs,
                )
                save(output / f"{prefix}-audit.json", audit)
            pair["folds"].append(fold)
            print(
                json.dumps(
                    dict(
                        symbol=symbol,
                        fold=number,
                        matched=fold["matched_counts"],
                        qualified={k: v["selection_qualified"] for k, v in fold["arms"].items()},
                    )
                ),
                flush=True,
            )
        pair["summary"] = summarize(pair)
        result["results"].append(pair)
    assert fingerprints == {p: sha(p) for p in fingerprints}
    result["protected_files_verified_unchanged"] = len(fingerprints)
    result["limitations"] = [
        "Already exposed development history, not independent holdout.",
        "Both arms require quote-path coverage; exclusions retained.",
        "Uncalibrated costs; endpoint opportunities are not a risk-engine replay.",
        "No calendar/news labels, portfolio, live execution or profit qualification.",
        "Seven outer blocks; overlapping forecast targets are not independent observations.",
    ]
    save(output / "result.json", result)
    print(json.dumps({p["symbol"]: p["summary"] for p in result["results"]}), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--base", type=Path, required=True)
    p.add_argument("--path-input", type=Path, required=True)
    p.add_argument("--original-plan", type=Path, required=True)
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    run(a.base, a.path_input, a.original_plan, a.plan, a.output)

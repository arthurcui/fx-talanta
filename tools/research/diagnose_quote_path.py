"""Post-result explanation of the retained path-feature experiment.

No new strategy search, policy selection, data acquisition or execution. Auxiliary
fit-only least-squares projections measure feature redundancy, not trading skill.
One baseline fit reconstructs an already evaluated grid member to separate the
sixth EURUSD block's penalty choice from its feature change. It cannot replace
the selection-frozen policy or its WAIT verdict.
"""

import argparse
import json
import math
from pathlib import Path

import numpy as np

from tools.research.data_driven_discovery import FEATURES, load_minutes, samples
from tools.research.diagnose_data_driven_discovery import components
from tools.research.discovery_extract import save, sha
from tools.research.quote_path_walk_forward import (
    ARMS,
    PATH_FEATURES,
    fit_ridge,
    forecast_quality,
    load_paths,
)


def corr(a, b):
    if len(a) < 3 or min(np.std(a), np.std(b)) < 1e-12:
        return None
    return float(np.corrcoef(a, b)[0, 1])


def describe(values):
    return dict(
        minimum=float(np.min(values)),
        median=float(np.median(values)),
        maximum=float(np.max(values)),
    )


def target(rows):
    return np.array([(r["net"][0] - r["net"][1]) / (2 * r["scale"]) for r in rows])


def feature_diagnostics(rows, model):
    groups = {
        part: [r for r in rows if r["part"] == part and r["net"] is not None]
        for part in ("fit", "selection", "later")
    }
    fit = np.array([r["x"] for r in groups["fit"]])
    means, sd = np.array(model["mean"][:19]), np.array(model["std"][:19])

    def design(raw):
        return np.column_stack([np.ones(len(raw)), np.clip((raw[:, :19] - means) / sd, -10, 10)])

    result = {}
    for offset, name in enumerate(PATH_FEATURES, start=19):
        # No selection/forward feature or outcome enters this projection.
        weights, _, rank, _ = np.linalg.lstsq(design(fit), fit[:, offset], rcond=None)
        fit_mean = float(np.mean(fit[:, offset]))
        item = dict(projection_rank=int(rank), periods={})
        for part, subset in groups.items():
            raw = np.array([r["x"] for r in subset])
            value, y = raw[:, offset], target(subset)
            residual = value - design(raw) @ weights
            denominator = float(np.sum((value - fit_mean) ** 2))
            correlations = [(FEATURES[j], corr(value, raw[:, j])) for j in range(19)]
            correlations.sort(key=lambda v: abs(v[1] or 0), reverse=True)
            item["periods"][part] = dict(
                n=len(subset),
                quantiles=np.quantile(value, [0, 0.1, 0.5, 0.9, 1]).tolist(),
                std=float(np.std(value)),
                strongest_existing_correlations=[
                    dict(feature=k, correlation=v) for k, v in correlations[:3]
                ],
                return_15m_correlation=corr(value, raw[:, FEATURES.index("return_15m")]),
                projection_r2_vs_fit_mean=1 - float(np.sum(residual**2)) / denominator,
                raw_future_gross_correlation=corr(value, y),
                residual_future_gross_correlation=corr(residual, y),
            )
        item["selected_standardized_coefficient"] = model["weights"][offset + 1]
        result[name] = item
    return result


def economic_summary(rows):
    known = [r for r in rows if r["net"] is not None]
    fields = ("gross", "spread", "fees", "net", "predicted_gross", "predicted_cost")
    result = dict(
        selected=len(rows),
        resolved=len(known),
        unresolved=len(rows) - len(known),
        totals={k: sum(r[k] for r in known) for k in fields},
        means={k: float(np.mean([r[k] for r in known])) if known else None for k in fields},
        gross_direction_correct=sum(r["gross"] > 0 for r in known),
        net_winners=sum(r["net"] > 0 for r in known),
    )
    if known:
        result["mean_predicted_net"] = (
            result["means"]["predicted_gross"] - result["means"]["predicted_cost"]
        )
        result["mean_gross_prediction_error"] = (
            result["means"]["gross"] - result["means"]["predicted_gross"]
        )
        result["mean_actual_cost_minus_predicted"] = (
            result["means"]["spread"] + result["means"]["fees"] - result["means"]["predicted_cost"]
        )
    return result


def economic_rows(audit, lookup, symbol, horizon, fold):
    decisions = {r["at"]: r for r in audit["diagnostic_decisions"]}
    rows = []
    for obs in audit["diagnostic_observations"]:
        decision = decisions[obs["at"]]
        item = dict(
            fold=fold,
            at=obs["at"],
            direction=obs["direction"],
            predicted_gross=abs(decision["movement_pips"]),
            predicted_cost=decision["cost"]["total_pips"],
        )
        if obs["net_pips"] is None:
            item.update(gross=None, spread=None, fees=None, net=None)
        else:
            item.update(
                components(
                    lookup[obs["at"]],
                    lookup[obs["at"] + horizon * 60000],
                    obs["direction"],
                    0.0001 if symbol == "EURUSD" else 0.01,
                    symbol,
                )
            )
            assert math.isclose(item["net"], obs["net_pips"], abs_tol=1e-7)
        rows.append(item)
    return rows


def run(base, study, original_plan_path, output):
    output.mkdir(parents=True, exist_ok=False)
    comparison = study / "comparison"
    old = json.loads((comparison / "result.json").read_text())
    original = json.loads(original_plan_path.read_text())
    protected = [
        p
        for directory in (base, study, Path("docs/evidence"))
        for p in directory.rglob("*")
        if p.is_file()
    ]
    protected += list(Path("tools/research").glob("*.py"))
    fingerprints = {p: sha(p) for p in protected}
    report = dict(
        schema="quote-path-post-result-diagnosis/1",
        program_sha256=sha(__file__),
        comparison_sha256=sha(comparison / "result.json"),
        risk_invariants=old["risk_invariants"],
        trading_enabled=False,
        new_policy_selection=False,
        auxiliary_projections="Fit-only OLS of each path feature on existing 19; diagnostic only",
        reconstructed_grid_members=[],
        results=[],
    )
    for previous in old["results"]:
        symbol, horizon = previous["symbol"], previous["horizon_minutes"]
        data = load_minutes(base / "inputs-v2" / f"{symbol}-minutes.csv.gz")
        lookup = {int(r[0]): r for r in data}
        paths = load_paths(study / "features" / f"{symbol}-path.csv.gz")
        pair = dict(symbol=symbol, horizon_minutes=horizon, folds=[])
        all_economics = {arm: [] for arm in ARMS}
        same_penalty_sse, forward_n, zero_sse = 0, 0, 0
        for oldfold in previous["folds"]:
            window = oldfold["window"]
            number = window["number"]
            rows, _ = samples(data, symbol, horizon, original | window)
            matched = [
                r | {"x": r["x"] + paths[r["at"]]} for r in rows if paths.get(r["at"]) is not None
            ]
            policies, audits = {}, {}
            for arm in ARMS:
                prefix = f"{symbol}-fold-{number:02}-{arm}"
                policy_file = comparison / f"{prefix}-policy.json"
                assert sha(policy_file) == oldfold["arms"][arm]["policy_sha256"]
                policies[arm] = json.loads(policy_file.read_text())
                audits[arm] = json.loads((comparison / f"{prefix}-audit.json").read_text())
                assert policies[arm]["effective_policy"] == "WAIT"
                assert policies[arm]["risk_invariants"] == report["risk_invariants"]
                assert not policies[arm]["execution_enabled"]
                assert not audits[arm]["effective_observations"]
                forward = [
                    r | {"x": r["x"][: len(policies[arm]["features"])]}
                    for r in matched
                    if r["part"] == "later"
                ]
                assert forward == audits[arm]["rows"]
                quality = forecast_quality(policies[arm]["model"], forward)
                assert quality == oldfold["arms"][arm]["forward_quality"]
            baseline, augmented = [policies[a]["model"] for a in ARMS]
            details = feature_diagnostics(matched, augmented)
            fold = dict(window=window, features=details, economics={})
            for arm in ARMS:
                econ = economic_rows(audits[arm], lookup, symbol, horizon, number)
                all_economics[arm].extend(econ)
                fold["economics"][arm] = economic_summary(econ)
            baseline_quality = oldfold["arms"][ARMS[0]]["forward_quality"]
            if baseline["penalty"] != augmented["penalty"]:
                assert symbol == "EURUSD" and number == 6
                fitting = [r | {"x": r["x"][:19]} for r in matched if r["part"] == "fit"]
                reconstructed = fit_ridge(fitting, augmented["penalty"])
                calibration = [r | {"x": r["x"][:19]} for r in matched if r["part"] == "selection"]
                selection_quality = forecast_quality(reconstructed, calibration)
                expected = next(
                    g
                    for g in oldfold["arms"][ARMS[0]]["selection_grid"]
                    if g["penalty"] == augmented["penalty"]
                )
                assert selection_quality == expected["quality"]
                baseline_quality = forecast_quality(reconstructed, audits[ARMS[0]]["rows"])
                fold["same_penalty_counterfactual"] = dict(
                    existing_grid_penalty=augmented["penalty"],
                    original_baseline_quality=oldfold["arms"][ARMS[0]]["forward_quality"],
                    reconstructed_baseline_quality=baseline_quality,
                    augmented_quality=oldfold["arms"][ARMS[1]]["forward_quality"],
                    selection_quality_matches_retained_grid=True,
                    original_policy_replaced=False,
                )
                report["reconstructed_grid_members"].append(
                    dict(symbol=symbol, fold=number, penalty=augmented["penalty"])
                )
            same_penalty_sse += baseline_quality["sse"]
            forward_n += baseline_quality["resolved"]
            zero_sse += baseline_quality["zero_sse"]
            pair["folds"].append(fold)
            print(json.dumps(dict(symbol=symbol, diagnosed_fold=number)), flush=True)
        pair["economics"] = {arm: economic_summary(rows) for arm, rows in all_economics.items()}
        pair["same_penalty_diagnostic"] = dict(
            baseline_mse=same_penalty_sse / forward_n,
            augmented_mse=previous["summary"][ARMS[1]]["forward_mse"],
            mse_delta_path_minus_baseline=previous["summary"][ARMS[1]]["forward_mse"]
            - same_penalty_sse / forward_n,
            zero_mse=zero_sse / forward_n,
            caveat="Post-result attribution, not an alternative selection procedure or pass",
        )
        pair["feature_summary"] = {}
        for name in PATH_FEATURES:
            features = [f["features"][name] for f in pair["folds"]]
            pair["feature_summary"][name] = dict(
                forward_return15_correlation=describe(
                    [x["periods"]["later"]["return_15m_correlation"] for x in features]
                ),
                forward_projection_r2=describe(
                    [x["periods"]["later"]["projection_r2_vs_fit_mean"] for x in features]
                ),
                forward_raw_target_correlation=describe(
                    [x["periods"]["later"]["raw_future_gross_correlation"] for x in features]
                ),
                forward_residual_target_correlation=describe(
                    [x["periods"]["later"]["residual_future_gross_correlation"] for x in features]
                ),
                selected_coefficients=[x["selected_standardized_coefficient"] for x in features],
                forward_residual_correlation_sign_matches_fit=sum(
                    x["periods"]["fit"]["residual_future_gross_correlation"]
                    * x["periods"]["later"]["residual_future_gross_correlation"]
                    > 0
                    for x in features
                ),
            )
        pair["posthoc_worst_fold"] = {}
        for arm in ARMS:
            worst = min(pair["folds"], key=lambda f: f["economics"][arm]["totals"]["net"])
            pair["posthoc_worst_fold"][arm] = dict(
                window=worst["window"],
                economics=worst["economics"][arm],
                remaining=economic_summary(
                    [r for r in all_economics[arm] if r["fold"] != worst["window"]["number"]]
                ),
                exclusion_authorized=False,
            )
        baseline_keys = {(r["at"], r["direction"]): r for r in all_economics[ARMS[0]]}
        path_keys = {(r["at"], r["direction"]): r for r in all_economics[ARMS[1]]}
        pair["opportunity_changes"] = dict(
            common=economic_summary(
                [path_keys[k] for k in path_keys.keys() & baseline_keys.keys()]
            ),
            added=economic_summary([path_keys[k] for k in path_keys.keys() - baseline_keys.keys()]),
            removed=economic_summary(
                [baseline_keys[k] for k in baseline_keys.keys() - path_keys.keys()]
            ),
            caveat="Changed signals also affect later occupancy; not isolated feature causality",
        )
        report["results"].append(pair)
    assert fingerprints == {p: sha(p) for p in fingerprints}
    report["preservation"] = dict(
        files_unchanged=len(fingerprints),
        sha256={p.as_posix(): digest for p, digest in fingerprints.items()},
    )
    report["limitations"] = [
        "Post-result diagnostics on seven already exposed weeks, not new trading evidence.",
        "Correlations and projection R2 describe redundancy/association, not causation or an edge.",
        "Overlapping targets/fit windows invalidate independent-row significance claims.",
        "Worst-fold removal is explanatory only; no event labels establish why that week lost.",
        "Endpoint pips are not risk-engine, protective-exit or portfolio/account P&L.",
    ]
    save(output / "result.json", report)
    print(
        json.dumps(
            {
                r["symbol"]: {
                    k: r[k] for k in ("feature_summary", "economics", "same_penalty_diagnostic")
                }
                for r in report["results"]
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--study", type=Path, required=True)
    parser.add_argument("--original-plan", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.base, args.study, args.original_plan, args.output)

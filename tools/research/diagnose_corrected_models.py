"""Post-result attribution of frozen movement/cost policies; no model search.

Uses only the already exposed development history. Reconstructs the retained
comparison, decomposes costs and admission changes, and measures frozen forecast
skill. Session/bucket exclusions are explanatory, never a revised trading policy.
"""

import argparse
import json
import math
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np

from tools.research.data_driven_discovery import FEATURES, evaluate, load_minutes, predict, samples
from tools.research.diagnose_data_driven_discovery import components
from tools.research.discovery_extract import save, sha
from tools.research.movement_cost_revision import evaluate_policy, movement_forecast


def mean(values):
    return float(np.mean(values)) if len(values) else None


def corr(a, b):
    return float(np.corrcoef(a, b)[0, 1]) if len(a) > 2 and np.std(a) and np.std(b) else None


def summarize(rows):
    known = [r for r in rows if r["net"] is not None]
    fields = (
        "gross",
        "spread",
        "fees",
        "net",
        "predicted_gross",
        "predicted_cost",
        "predicted_net",
    )
    means = {k: mean([r[k] for r in known]) for k in fields}
    wins = [r["net"] for r in known if r["net"] > 0]
    losses = [r["net"] for r in known if r["net"] <= 0]
    daily = defaultdict(float)
    for row in known:
        daily[row["date"]] += row["net"]
    worst = min(daily, key=daily.get) if daily else None
    if known:
        means["movement_overprediction"] = means["predicted_gross"] - means["gross"]
        means["cost_underprediction"] = means["spread"] + means["fees"] - means["predicted_cost"]
        assert math.isclose(
            means["predicted_net"] - means["net"],
            means["movement_overprediction"] + means["cost_underprediction"],
            abs_tol=1e-8,
        )
    return dict(
        selected=len(rows),
        resolved=len(known),
        missing=len(rows) - len(known),
        means=means,
        net_sum=sum(r["net"] for r in known),
        wins=len(wins),
        mean_win=mean(wins),
        mean_loss=mean(losses),
        directions=dict(Counter(r["direction"] for r in rows)),
        gross_positive=sum(r["gross"] > 0 for r in known),
        worst_day=worst,
        worst_day_net=daily.get(worst),
        net_excluding_worst_day=sum(r["net"] for r in known if r["date"] != worst),
        predicted_net_outcome_correlation=corr(
            [r["predicted_net"] for r in known], [r["net"] for r in known]
        ),
        mean_without_fees=mean([r["gross"] - r["spread"] for r in known]),
    )


def quality(rows, model, fit_mean):
    known = [r for r in rows if r["net"] is not None]
    actual = np.array([(r["net"][0] - r["net"][1]) / (2 * r["scale"]) for r in known])
    forecast = np.array([movement_forecast(model, r) / r["scale"] for r in known])
    error = mean((forecast - actual) ** 2)
    zero_error = mean(actual**2)
    return dict(
        eligible=len(rows),
        resolved=len(known),
        missing=len(rows) - len(known),
        normalized_correlation=corr(forecast, actual),
        mse=error,
        zero_mse=zero_error,
        fit_mean_mse=mean((actual - fit_mean) ** 2),
        improvement_over_zero=1 - error / zero_error if zero_error else None,
        directional_hit_fraction=mean(np.sign(forecast) == np.sign(actual)),
        nonzero_actual_count=int(np.count_nonzero(actual)),
        forecast_mean=mean(forecast),
        actual_mean=mean(actual),
        forecast_sd=float(np.std(forecast)),
        actual_sd=float(np.std(actual)),
        calibration_slope=float(np.cov(forecast, actual, ddof=0)[0, 1] / np.var(forecast))
        if np.var(forecast)
        else None,
    )


def split_summary(rows, key):
    return {
        value: summarize([r for r in rows if key(r) == value])
        for value in sorted({key(r) for r in rows})
    }


def week(row):
    y, w, _ = datetime.fromisoformat(row["date"]).isocalendar()
    return f"{y}-W{w:02}"


def run(base, comparison, plan_path, output):
    output.mkdir(parents=True, exist_ok=False)
    protected = [
        p
        for directory in (base / "inputs-v2", base / "study-01", comparison)
        for p in directory.rglob("*")
        if p.is_file()
    ]
    protected += [
        plan_path,
        Path(__file__).with_name("data_driven_discovery.py"),
        Path(__file__).with_name("movement_cost_revision.py"),
    ]
    fingerprints = {str(p.resolve()): sha(p) for p in protected}
    original = json.loads((base / "study-01/result.json").read_text())
    comparison_result = json.loads((comparison / "result.json").read_text())
    plan = json.loads(plan_path.read_text())
    result = dict(
        schema="corrected-model-diagnosis/1",
        program_sha256=sha(__file__),
        comparison_sha256=sha(comparison / "result.json"),
        no_refit_or_search=True,
        analysis_plan=[
            "Reproduce every retained selection/later observation and frozen WAIT decision.",
            "Separate signed movement, observed spread, scenario fees and forecast error.",
            "Reconcile common, removed and added entries exactly; retain nonoverlap effects.",
            "Compare unchanged gross forecasts with zero and fit-only mean by period/week.",
            "Describe sessions, directions and fit-defined score buckets; no filters.",
            "Inspect standardized feature shifts/contributions; no causal macro/news attribution.",
        ],
        trading_enabled=False,
        risk_invariants=plan["risk_invariants"],
        results=[],
    )
    for expected in comparison_result["results"]:
        symbol = expected["symbol"]
        receipt = next(s for s in original["sources"] if s["symbol"] == symbol)
        minute_path = base / "inputs-v2" / f"{symbol}-minutes.csv.gz"
        assert sha(minute_path) == receipt["minute_file_sha256"]
        data = load_minutes(minute_path)
        lookup = {int(r[0]): r for r in data}
        old = json.loads((base / "study-01" / f"{symbol}-frozen-policy.json").read_text())
        policy = json.loads((comparison / f"{symbol}-frozen-policy.json").read_text())
        assert sha(comparison / f"{symbol}-frozen-policy.json") == expected["frozen_policy_sha256"]
        assert (
            policy["risk_invariants"] == plan["risk_invariants"] and not policy["execution_enabled"]
        )
        assert not policy["selection_qualified"] and policy["effective_policy"] == "WAIT"
        rows, _ = samples(data, symbol, policy["horizon_minutes"], plan)
        model = policy["model"]
        fit = [r for r in rows if r["part"] == "fit" and r["net"] is not None]
        fit_mean = mean([(r["net"][0] - r["net"][1]) / (2 * r["scale"]) for r in fit])
        cuts = np.quantile(
            [abs(movement_forecast(model, r)) / r["scale"] for r in fit], [0.5, 0.75, 0.9]
        ).tolist()
        pair = dict(symbol=symbol, partitions={}, fit_absolute_normalized_forecast_cutpoints=cuts)
        detailed = []
        for part in ("fit", "selection", "later"):
            subset = [r for r in rows if r["part"] == part]
            metrics, selected, decisions = evaluate_policy(
                model, subset, lookup, policy["cost_profile"], symbol, part
            )
            old_forecasts = predict(old["model"], subset)
            _, old_selected = evaluate(subset, old_forecasts, old["threshold"], part)
            by_at = {r["at"]: r for r in subset}
            dec = {r["at"]: r for r in decisions}
            pred = {r["at"]: v for r, v in zip(subset, old_forecasts, strict=True)}
            if part in ("selection", "later"):
                tag = "selection" if part == "selection" else "later-diagnostic"
                assert selected == json.loads(
                    (comparison / f"{symbol}-{tag}-observations.json").read_text()
                )
                expected_metric = expected[
                    "corrected_selection" if part == "selection" else "corrected_later_diagnostic"
                ]
                assert metrics == expected_metric
            if part == "later":
                assert old_selected == json.loads(
                    (base / "study-01" / f"{symbol}-later-observations.json").read_text()
                )
                effective = [
                    dict(at=r["at"], action="WAIT", reason="NO_QUALIFIED_SELECTION", scores=None)
                    for r in subset
                ]
                assert effective == json.loads(
                    (comparison / f"{symbol}-later-effective-decisions.json").read_text()
                )

            def details(
                observations,
                corrected,
                by_at=by_at,
                model=model,
                dec=dec,
                pred=pred,
                part=part,
                lookup=lookup,
                policy=policy,
                symbol=symbol,
            ):
                out = []
                for obs in observations:
                    row = by_at[obs["at"]]
                    direction = obs["direction"]
                    ix = 0 if direction == "LONG" else 1
                    gross = movement_forecast(model, row) * (1 if ix == 0 else -1)
                    cost = (
                        dec[row["at"]]["cost"]["total_pips"]
                        if corrected
                        else -float(np.sum(pred[row["at"]])) * row["scale"] / 2
                    )
                    item = dict(
                        at=row["at"],
                        date=row["date"],
                        part=part,
                        session=row["session"],
                        direction=direction,
                        predicted_gross=gross,
                        predicted_cost=cost,
                        predicted_net=gross - cost,
                        absolute_normalized_forecast=abs(gross) / row["scale"],
                    )
                    if obs["net_pips"] is None:
                        item.update(gross=None, spread=None, fees=None, net=None)
                    else:
                        item.update(
                            components(
                                lookup[row["at"]],
                                lookup[row["at"] + policy["horizon_minutes"] * 60000],
                                direction,
                                0.0001 if symbol == "EURUSD" else 0.01,
                                symbol,
                            )
                        )
                        assert math.isclose(item["net"], obs["net_pips"], abs_tol=1e-7)
                    out.append(item)
                return out

            detail = details(selected, True)
            before = details(old_selected, False)
            oldkeys = {(r["at"], r["direction"]) for r in before}
            newkeys = {(r["at"], r["direction"]) for r in detail}
            common = [r for r in detail if (r["at"], r["direction"]) in oldkeys]
            added = [r for r in detail if (r["at"], r["direction"]) not in oldkeys]
            removed = [r for r in before if (r["at"], r["direction"]) not in newkeys]
            added_reasons = Counter()
            removed_reasons = Counter()
            for item in added:
                if max(pred[item["at"]]) <= old["threshold"]:
                    added_reasons["old_cost_gate_wait"] += 1
                else:
                    assert any(o["at"] < item["at"] < o["end"] for o in old_selected)
                    added_reasons["old_interval_occupied"] += 1
            for item in removed:
                if dec[item["at"]]["action"] == "WAIT":
                    removed_reasons["corrected_cost_gate_wait"] += 1
                else:
                    assert any(o["at"] < item["at"] < o["end"] for o in selected)
                    removed_reasons["corrected_interval_occupied"] += 1
            delta = summarize(detail)["net_sum"] - summarize(before)["net_sum"]
            assert math.isclose(
                delta, summarize(added)["net_sum"] - summarize(removed)["net_sum"], abs_tol=1e-8
            )
            bounds = [-float("inf"), *cuts, float("inf")]
            buckets = {
                str(i): summarize(
                    [
                        r
                        for r in detail
                        if bounds[i] <= r["absolute_normalized_forecast"] < bounds[i + 1]
                    ]
                )
                for i in range(4)
            }
            standardized = (np.array([r["x"] for r in subset]) - model["mean"]) / model["std"]
            contributions = []
            for obs in selected:
                row = by_at[obs["at"]]
                z = np.clip((np.array(row["x"]) - model["mean"]) / model["std"], -10, 10)
                contributions.append(
                    z
                    * np.array(model["weights"][1:])
                    * row["scale"]
                    * (1 if obs["direction"] == "LONG" else -1)
                )
            pair["partitions"][part] = dict(
                corrected=summarize(detail),
                original=summarize(before),
                selection_change=dict(
                    common=summarize(common),
                    added=summarize(added),
                    removed=summarize(removed),
                    net_delta=delta,
                    added_reasons=dict(added_reasons),
                    removed_reasons=dict(removed_reasons),
                ),
                forecast_quality=quality(subset, model, fit_mean),
                weeks=split_summary(detail, week),
                sessions=split_summary(detail, lambda r: r["session"]),
                directions=split_summary(detail, lambda r: r["direction"]),
                fit_defined_score_buckets=buckets,
                forecast_quality_by_week={
                    w: quality([r for r in subset if week(r) == w], model, fit_mean)
                    for w in sorted({week(r) for r in subset})
                },
                feature_mean_shift_sd=dict(
                    zip(FEATURES, np.mean(standardized, axis=0).tolist(), strict=True)
                ),
                selected_mean_signed_feature_contribution_pips=dict(
                    zip(FEATURES, np.mean(contributions, axis=0).tolist(), strict=True)
                )
                if contributions
                else {},
                positive_edge_before_nonoverlap=sum(d["action"] != "WAIT" for d in decisions),
                volatility_scale_pips=dict(
                    all_eligible_mean=mean([r["scale"] for r in subset]),
                    selected_mean=mean([by_at[o["at"]]["scale"] for o in selected]),
                ),
            )
            detailed.extend(detail)
        save(output / f"{symbol}-components.json", detailed)
        result["results"].append(pair)
        print(
            json.dumps(
                dict(
                    symbol=symbol,
                    later=pair["partitions"]["later"]["corrected"],
                    changes=pair["partitions"]["later"]["selection_change"],
                )
            ),
            flush=True,
        )
    assert fingerprints == {p: sha(p) for p in fingerprints}
    result["protected_file_count"] = len(fingerprints)
    result["original_files_unchanged"] = True
    result["limitations"] = [
        "Already exposed development history; post-result attribution, not fresh validation.",
        "Eligible forecast outcomes overlap; counts are not independent samples.",
        "Session/score/feature cuts are descriptive and cannot justify post-hoc filters.",
        "Costs are an uncalibrated scenario; endpoint opportunities are not a risk-engine replay.",
        "No macro/event labels, independent holdout or portfolio/execution qualification.",
    ]
    save(output / "diagnosis.json", result)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--base", type=Path, required=True)
    p.add_argument("--comparison", type=Path, required=True)
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    run(a.base, a.comparison, a.plan, a.output)

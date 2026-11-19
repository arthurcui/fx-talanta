"""Post-result diagnostic of frozen learned policies; never refit or select again.

Decompose endpoint returns, check forecast calibration and sample concentration.
All source and original result files are fingerprinted before and after. This
does not estimate portfolio returns, implement a revision or open a new holdout.
"""

import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import numpy as np

from tools.research.data_driven_discovery import FEATURES, evaluate, load_minutes, predict, samples
from tools.research.discovery_extract import save, sha


def average(values):
    return float(np.mean(values)) if values else None


def components(entry, exit_row, direction, pip, symbol):
    # Independently use Decimal price arithmetic; the learner's outcomes function
    # is not used for this decomposition.
    eb, ea, xb, xa = [Decimal(str(x)) for x in (*entry[2:4], *exit_row[8:10])]
    pip = Decimal(str(pip))
    sign = Decimal(1 if direction == "LONG" else -1)
    gross = sign * ((xb + xa) - (eb + ea)) / (2 * pip)
    spread = ((ea - eb) + (xa - xb)) / (2 * pip)
    fees = Decimal(12) / (100000 * pip)
    if symbol == "USDJPY":
        fees *= (xb + xa) / 2
    return dict(
        gross=float(gross), spread=float(spread), fees=float(fees), net=float(gross - spread - fees)
    )


def summarize(rows):
    known = [r for r in rows if r["net"] is not None]
    means = {
        key: average([r[key] for r in known])
        for key in (
            "gross",
            "spread",
            "fees",
            "net",
            "predicted_net",
            "predicted_gross",
            "predicted_cost",
        )
    }
    wins = [r["net"] for r in known if r["net"] > 0]
    losses = [r["net"] for r in known if r["net"] <= 0]
    daily = defaultdict(list)
    weekly = defaultdict(list)
    for row in known:
        daily[row["date"]].append(row["net"])
        d = datetime.fromisoformat(row["date"])
        y, w, _ = d.isocalendar()
        weekly[f"{y}-W{w:02}"].append(row["net"])
    daily_sum = {day: sum(v) for day, v in daily.items()}
    worst = min(daily_sum, key=daily_sum.get) if daily_sum else None
    remaining = [r["net"] for r in known if r["date"] != worst]
    return dict(
        selected=len(rows),
        resolved=len(known),
        means=means,
        net_sum=sum(r["net"] for r in known),
        win_count=len(wins),
        mean_win=average(wins),
        mean_loss=average(losses),
        direction_counts=dict(Counter(r["direction"] for r in rows)),
        negative_predicted_cost=sum(r["predicted_cost"] < 0 for r in known),
        predicted_both_sides_positive=sum(r["both_sides_positive"] for r in known),
        below_entry_cost_floor=sum(r["predicted_cost"] < r["entry_cost_floor"] for r in known),
        worst_day=worst,
        worst_day_net=None if worst is None else daily_sum[worst],
        net_without_worst_day=sum(remaining),
        mean_without_worst_day=average(remaining),
        weekly={
            week: dict(n=len(v), net_sum=sum(v), mean_net=average(v)) for week, v in weekly.items()
        },
    )


def prediction_quality(rows, forecasts, model):
    good = [i for i, r in enumerate(rows) if r["net"] is not None]
    y = np.array([np.array(rows[i]["net"]) / rows[i]["scale"] for i in good])
    p = forecasts[good]
    actual_gross = (y[:, 0] - y[:, 1]) / 2
    pred_gross = (p[:, 0] - p[:, 1]) / 2
    # Correlation is diagnostic, not an estimate of trading profitability.
    corr = float(np.corrcoef(pred_gross, actual_gross)[0, 1])
    mse = float(np.mean((actual_gross - pred_gross) ** 2))
    zero_mse = float(np.mean(actual_gross**2))
    standardized = (np.array([r["x"] for r in rows]) - model["mean"]) / model["std"]
    return dict(
        n=len(good),
        normalized_gross_correlation=corr,
        normalized_gross_mse=mse,
        zero_forecast_mse=zero_mse,
        improvement_over_zero_forecast=1 - mse / zero_mse,
        negative_predicted_cost_all=int(np.sum(np.sum(p, axis=1) > 0)),
        feature_mean_shift_sd={
            name: float(v) for name, v in zip(FEATURES, np.mean(standardized, axis=0), strict=True)
        },
    )


def diagnose(base, plan_path, output):
    output.mkdir(parents=True, exist_ok=False)
    inputs, study = base / "inputs-v2", base / "study-01"
    originals = [p for folder in (inputs, study) for p in sorted(folder.rglob("*")) if p.is_file()]
    originals += [plan_path, Path(__file__).with_name("data_driven_discovery.py")]
    fingerprints = {str(p.resolve()): sha(p) for p in originals}
    plan = json.loads(plan_path.read_text())
    old_report = json.loads((study / "result.json").read_text())
    assert sha(plan_path) == old_report["plan_sha256"]
    result = dict(
        schema="frozen-policy-diagnosis/1",
        program_sha256=sha(__file__),
        original_report_sha256=sha(study / "result.json"),
        no_fit_or_reselection=True,
        trading_enabled=False,
        results=[],
    )
    for previous in old_report["results"]:
        symbol = previous["symbol"]
        receipt = next(r for r in old_report["sources"] if r["symbol"] == symbol)
        minute_path = inputs / f"{symbol}-minutes.csv.gz"
        assert sha(minute_path) == receipt["minute_file_sha256"]
        data = load_minutes(minute_path)
        lookup = {int(row[0]): row for row in data}
        policy_path = study / f"{symbol}-frozen-policy.json"
        assert sha(policy_path) == previous["frozen_policy_sha256"]
        policy = json.loads(policy_path.read_text())
        horizon = policy["horizon_minutes"]
        rows, _ = samples(data, symbol, horizon, plan)
        model = policy["model"]
        pair = dict(symbol=symbol, horizon_minutes=horizon, partitions={})
        detail = []
        for part in ("fit", "selection", "later"):
            subset = [r for r in rows if r["part"] == part]
            forecasts = predict(model, subset)
            metrics, selected = evaluate(subset, forecasts, policy["threshold"], part)
            row_lookup = {r["at"]: (r, p) for r, p in zip(subset, forecasts, strict=True)}
            if part in ("selection", "later"):
                original = previous["selected"][part] if part == "selection" else previous[part]
                assert abs(metrics["sum_net_pips"] - original["sum_net_pips"]) < 1e-8
                assert metrics["selected"] == original["selected"]
            if part == "later":
                retained = json.loads((study / f"{symbol}-later-observations.json").read_text())
                assert selected == retained
            detailed = []
            for obs in selected:
                row, pred = row_lookup[obs["at"]]
                pip = 0.0001 if symbol == "EURUSD" else 0.01
                entry = lookup[obs["at"]]
                ix = 0 if obs["direction"] == "LONG" else 1
                e = dict(
                    at=obs["at"],
                    date=obs["date"],
                    part=part,
                    session=obs["session"],
                    direction=obs["direction"],
                    predicted_net=float(pred[ix] * row["scale"]),
                    predicted_gross=float((pred[ix] - pred[1 - ix]) / 2 * row["scale"]),
                    predicted_cost=float(-np.sum(pred) / 2 * row["scale"]),
                    both_sides_positive=bool(np.all(pred > 0)),
                    scale=row["scale"],
                )
                entry_mid = (entry[2] + entry[3]) / 2
                entry_fees = 12 / (100000 * pip) * (entry_mid if symbol == "USDJPY" else 1)
                e["entry_cost_floor"] = float((entry[3] - entry[2]) / (2 * pip) + entry_fees)
                if obs["net_pips"] is None:
                    e.update(gross=None, spread=None, fees=None, net=None)
                else:
                    endpoint = lookup[obs["at"] + horizon * 60000]
                    e.update(components(entry, endpoint, obs["direction"], pip, symbol))
                    assert abs(e["net"] - obs["net_pips"]) < 1e-7
                detailed.append(e)
            part_result = summarize(detailed)
            part_result["forecast_quality_all_eligible"] = prediction_quality(
                subset, forecasts, model
            )
            part_result["sessions"] = {
                s: summarize([r for r in detailed if r["session"] == s])
                for s in sorted({r["session"] for r in detailed})
            }
            part_result["directions"] = {
                s: summarize([r for r in detailed if r["direction"] == s])
                for s in ("LONG", "SHORT")
            }
            # Compare predicted edge and realization in fixed tertiles of the
            # current frozen model's selected scores. This is post-hoc diagnosis,
            # never a new threshold search or a proposed filter.
            score_sorted = sorted(detailed, key=lambda r: r["predicted_net"])
            part_result["prediction_tertiles_posthoc"] = [
                summarize(list(chunk)) for chunk in np.array_split(score_sorted, 3)
            ]
            pair["partitions"][part] = part_result
            detail += detailed
        # Known selection already rejected all 24 configurations with observed outcomes.
        pair["selection_audit"] = dict(
            configurations=len(previous["selection_grid"]),
            passing=sum(
                c["selection"]["passes_predeclared_screen"] for c in previous["selection_grid"]
            ),
            all_resolved_means_negative=all(
                c["selection"]["mean_net_pips"] < 0
                for c in previous["selection_grid"]
                if c["selection"]["resolved"] > 0
            ),
            best_eligible_was_diagnostic_only=True,
        )
        result["results"].append(pair)
        save(output / f"{symbol}-components.json", detail)
        print(
            json.dumps(
                dict(
                    symbol=symbol,
                    partitions={
                        k: dict(
                            selected=v["selected"],
                            means=v["means"],
                            negative_predicted_cost=v["negative_predicted_cost"],
                            both_sides_positive=v["predicted_both_sides_positive"],
                            forecast=v["forecast_quality_all_eligible"],
                            worst_day=v["worst_day"],
                            worst_day_net=v["worst_day_net"],
                            net_without_worst_day=v["net_without_worst_day"],
                        )
                        for k, v in pair["partitions"].items()
                    },
                )
            ),
            flush=True,
        )
    assert fingerprints == {p: sha(p) for p in fingerprints}
    result["original_files_verified_unchanged"] = len(fingerprints)
    save(output / "diagnosis.json", result)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--base", type=Path, required=True)
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    diagnose(a.base, a.plan, a.output)

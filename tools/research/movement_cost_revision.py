"""Matched offline repair: one movement forecast, explicit costs and a WAIT gate.

No production execution imports or authority. Original data and reports are
immutable. Frozen gross predictions are preserved; there is no new alpha search.
"""

import argparse
import json
import math
from pathlib import Path

import numpy as np

from tools.research.data_driven_discovery import (
    FEATURES,
    evaluate,
    load_minutes,
    predict,
    samples,
)
from tools.research.discovery_extract import ms, save, sha


def movement_model(old):
    if old["kind"] != "ridge_alpha_1":
        raise ValueError("only frozen ridge policies are in this matched comparison")
    return dict(
        kind="gross_movement_ridge_alpha_1",
        mean=list(old["mean"]),
        std=list(old["std"]),
        weights=[(w[0] - w[1]) / 2 for w in old["weights"]],
        fit_samples=old["fit_samples"],
    )


def movement_forecast(model, row):
    if len(row["x"]) != len(model["mean"]) or len(model["weights"]) != len(row["x"]) + 1:
        raise ValueError("feature schema mismatch")
    if not math.isfinite(row["scale"]) or row["scale"] <= 0:
        raise ValueError("invalid volatility scale")
    z = [1.0]
    for value, mean, std in zip(row["x"], model["mean"], model["std"], strict=True):
        if not all(math.isfinite(x) for x in (value, mean, std)) or std <= 0:
            raise ValueError("invalid feature or scaler")
        z.append(max(-10, min(10, (value - mean) / std)))
    answer = math.fsum(x * w for x, w in zip(z, model["weights"], strict=True)) * row["scale"]
    if not math.isfinite(answer):
        raise ValueError("nonfinite movement forecast")
    return answer


def fit_cost_profile(rows, lookup, symbol, horizon, fit_end):
    """Exit allowance fitted once, exclusively from the declared fitting period."""
    pip = 0.0001 if symbol == "EURUSD" else 0.01
    spreads, at_times = [], []
    for row in rows:
        if row["part"] != "fit" or row["net"] is None:
            continue
        at = row["at"] + horizon * 60000
        endpoint = lookup[at]
        if not row["end"] < fit_end or not at <= endpoint[7] < min(at + 60000, fit_end):
            raise ValueError("cost training endpoint crosses fitting boundary")
        spread = (endpoint[9] - endpoint[8]) / pip
        if not math.isfinite(spread) or spread < 0:
            raise ValueError("invalid fitting spread")
        spreads.append(float(spread))
        at_times.append(int(endpoint[7]))
    if len(spreads) < 500:
        raise ValueError("insufficient fitting endpoints for the pinned cost allowance")
    return dict(
        symbol=symbol,
        horizon_minutes=horizon,
        fit_endpoint_count=len(spreads),
        fit_endpoint_max_ms=max(at_times),
        exit_spread_quantile=0.90,
        exit_spread_allowance_pips=float(np.quantile(spreads, 0.90, method="linear")),
        commission_usd_per_lot_per_side=4.0,
        slippage_usd_per_lot_per_side=2.0,
        basis="fitting-only empirical allowance; uncalibrated execution scenario",
    )


def prospective_cost(entry, profile, symbol):
    """Never inspects the future endpoint columns of entry or any later data."""
    if symbol not in ("EURUSD", "USDJPY") or profile["symbol"] != symbol:
        raise ValueError("cost symbol mismatch")
    bid, ask = float(entry[2]), float(entry[3])
    exit_spread = profile["exit_spread_allowance_pips"]
    commission = profile["commission_usd_per_lot_per_side"]
    slippage = profile["slippage_usd_per_lot_per_side"]
    values = (bid, ask, exit_spread, commission, slippage)
    if not all(math.isfinite(v) for v in values):
        raise ValueError("nonfinite cost input")
    if not 0 < bid <= ask or min(exit_spread, commission, slippage) < 0:
        raise ValueError("invalid negative price, spread or cost")
    pip = 0.0001 if symbol == "EURUSD" else 0.01
    entry_half = (ask - bid) / (2 * pip)
    fees = 2 * (commission + slippage) / (100000 * pip)
    if symbol == "USDJPY":
        fees *= (bid + ask) / 2
    return dict(
        entry_half_spread_pips=entry_half,
        exit_half_allowance_pips=exit_spread / 2,
        fees_slippage_pips=fees,
        total_pips=entry_half + exit_spread / 2 + fees,
    )


def decision(model, row, entry, profile, symbol, qualified=True):
    # Global admission is frozen from selection only. A failure cannot be
    # bypassed by a favourable later quote or a later-period observed profit.
    if not qualified:
        return dict(action="WAIT", reason="NO_QUALIFIED_SELECTION", scores=None)
    try:
        movement = movement_forecast(model, row)
        cost = prospective_cost(entry, profile, symbol)
        long_net, short_net = movement - cost["total_pips"], -movement - cost["total_pips"]
        if not all(math.isfinite(v) for v in (long_net, short_net, cost["total_pips"])):
            raise ValueError("nonfinite score")
    except (ValueError, KeyError, TypeError, OverflowError):
        return dict(action="WAIT", reason="INVALID_INPUT", scores=None)
    action = "LONG" if long_net > 0 else "SHORT" if short_net > 0 else "WAIT"
    return dict(
        action=action,
        reason="POSITIVE_ESTIMATED_NET"
        if action != "WAIT"
        else "ESTIMATED_EDGE_DOES_NOT_COVER_COSTS",
        movement_pips=movement,
        cost=cost,
        long_net_pips=long_net,
        short_net_pips=short_net,
        scores=[long_net / row["scale"], short_net / row["scale"]],
    )


def qualifies(metrics):
    # The prior study's same net/stress/count/completeness gates, made authoritative.
    count = metrics["resolved"]
    return (
        count >= 30
        and metrics["unresolved"] == 0
        and metrics["selected"] == count
        and metrics["mean_net_pips"] is not None
        and metrics["mean_net_pips"] > 0
        and math.isfinite(metrics["mean_net_pips"])
        and metrics["mean_stressed_net_pips"] is not None
        and math.isfinite(metrics["mean_stressed_net_pips"])
        and metrics["mean_stressed_net_pips"] > 0
    )


def evaluate_policy(model, rows, lookup, profile, symbol, part, qualified=True):
    decisions = [
        dict(at=r["at"], **decision(model, r, lookup[r["at"]], profile, symbol, qualified))
        for r in rows
    ]
    forecasts = np.array(
        [d["scores"] if d["scores"] is not None else [-np.inf, -np.inf] for d in decisions]
    )
    metrics, observations = evaluate(rows, forecasts, 0.0, part)
    metrics["eligible_decision_boundaries"] = len(rows)
    metrics["invalid_input_waits"] = sum(d["reason"] == "INVALID_INPUT" for d in decisions)
    return metrics, observations, decisions


def audit_gross_equivalence(rows, old_model, model):
    """Fit-only numerical audit, not a search/refit used to change the candidate."""
    fit = [r for r in rows if r["part"] == "fit" and r["net"] is not None]
    raw = np.array([r["x"] for r in fit])
    means, sd = np.mean(raw, axis=0), np.std(raw, axis=0)
    sd[sd < 1e-10] = 1
    assert np.allclose(means, old_model["mean"], rtol=0, atol=1e-12)
    assert np.allclose(sd, old_model["std"], rtol=0, atol=1e-12)
    x = np.column_stack([np.ones(len(raw)), np.clip((raw - means) / sd, -10, 10)])
    y = np.array([(r["net"][0] - r["net"][1]) / (2 * r["scale"]) for r in fit])
    penalty = np.eye(x.shape[1])
    penalty[0, 0] = 0
    fitted = np.linalg.solve(x.T @ x + penalty, x.T @ y)
    coefficient_error = float(np.max(np.abs(fitted - model["weights"])))
    old = predict(old_model, rows)
    new = np.array([movement_forecast(model, r) for r in rows])
    expected = (old[:, 0] - old[:, 1]) / 2 * np.array([r["scale"] for r in rows])
    prediction_error = float(np.max(np.abs(new - expected)))
    if coefficient_error > 1e-9 or prediction_error > 1e-9:
        raise ValueError("movement changed in the cost-only comparison")
    return dict(
        fit_samples=len(fit),
        coefficients_max_error=coefficient_error,
        all_periods_predictions_max_error_pips=prediction_error,
        compared_predictions=len(rows),
    )


def run(base, original_plan_path, revision_plan_path, output):
    output.mkdir(parents=True, exist_ok=False)
    original = json.loads(original_plan_path.read_text())
    revision = json.loads(revision_plan_path.read_text())
    study, inputs = base / "study-01", base / "inputs-v2"
    old_report = json.loads((study / "result.json").read_text())
    assert sha(original_plan_path) == old_report["plan_sha256"]
    assert original["risk_invariants"] == revision["risk_invariants"]
    assert revision["symbols"] == {"EURUSD": 60, "USDJPY": 30}
    protected = [p for d in (study, inputs) for p in d.rglob("*") if p.is_file()]
    protected += [original_plan_path, Path(__file__).with_name("data_driven_discovery.py")]
    fingerprints = {str(p.resolve()): sha(p) for p in protected}
    result = dict(
        schema="movement-cost-comparison/1",
        original_report_sha256=sha(study / "result.json"),
        revision_plan_sha256=sha(revision_plan_path),
        program_sha256=sha(__file__),
        trading_enabled=False,
        risk_invariants=revision["risk_invariants"],
        results=[],
    )
    for previous in old_report["results"]:
        symbol = previous["symbol"]
        file = inputs / f"{symbol}-minutes.csv.gz"
        receipt = next(r for r in old_report["sources"] if r["symbol"] == symbol)
        assert sha(file) == receipt["minute_file_sha256"]
        policy_path = study / f"{symbol}-frozen-policy.json"
        assert sha(policy_path) == previous["frozen_policy_sha256"]
        old_policy = json.loads(policy_path.read_text())
        assert old_policy["features"] == FEATURES
        assert old_policy["risk_invariants"] == revision["risk_invariants"]
        assert old_policy["horizon_minutes"] == revision["symbols"][symbol]
        assert old_policy["threshold"] == revision["threshold_normalized_net"] == 0.0
        data = load_minutes(file)
        lookup = {int(r[0]): r for r in data}
        rows, quality = samples(data, symbol, old_policy["horizon_minutes"], original)
        model = movement_model(old_policy["model"])
        profile = fit_cost_profile(
            rows, lookup, symbol, old_policy["horizon_minutes"], ms(original["fit_end"])
        )
        equivalence = audit_gross_equivalence(rows, old_policy["model"], model)
        selection = [r for r in rows if r["part"] == "selection"]
        selection_metrics, selection_obs, _ = evaluate_policy(
            model, selection, lookup, profile, symbol, "selection"
        )
        qualified = qualifies(selection_metrics)
        frozen = dict(
            schema="movement-cost-policy/1",
            symbol=symbol,
            features=FEATURES,
            horizon_minutes=old_policy["horizon_minutes"],
            threshold=0.0,
            model=model,
            cost_profile=profile,
            selection_metrics=selection_metrics,
            selection_qualified=qualified,
            effective_policy="CANDIDATE" if qualified else "WAIT",
            authority="OFFLINE_RESEARCH_ONLY",
            execution_enabled=False,
            risk_invariants=revision["risk_invariants"],
            original_policy_sha256=sha(policy_path),
            revision_plan_sha256=sha(revision_plan_path),
        )
        save(output / f"{symbol}-frozen-policy.json", frozen)
        save(output / f"{symbol}-selection-observations.json", selection_obs)
        # Selection permission is durably frozen BEFORE later outcomes are evaluated.
        later = [r for r in rows if r["part"] == "later"]
        diag, observations, decisions = evaluate_policy(
            model, later, lookup, profile, symbol, "later"
        )
        effective, effective_obs, effective_decisions = evaluate_policy(
            model, later, lookup, profile, symbol, "later", qualified
        )
        save(output / f"{symbol}-later-diagnostic-observations.json", observations)
        save(output / f"{symbol}-later-diagnostic-decisions.json", decisions)
        save(output / f"{symbol}-later-effective-observations.json", effective_obs)
        save(output / f"{symbol}-later-effective-decisions.json", effective_decisions)
        old_metrics, old_obs = evaluate(later, predict(old_policy["model"], later), 0.0, "later")
        assert old_obs == json.loads((study / f"{symbol}-later-observations.json").read_text())
        assert old_metrics == previous["later"]
        valid_decisions = [d for d in decisions if d["scores"] is not None]
        assert all(d["cost"]["total_pips"] >= 0 for d in valid_decisions)
        assert all(
            not (d["long_net_pips"] > 0 and d["short_net_pips"] > 0) for d in valid_decisions
        )
        pair = dict(
            symbol=symbol,
            horizon_minutes=old_policy["horizon_minutes"],
            movement_equivalence=equivalence,
            cost_profile=profile,
            original_selection=previous["selected"]["selection"],
            original_later=old_metrics,
            corrected_selection=selection_metrics,
            corrected_later_diagnostic=diag,
            effective_later=effective,
            selection_qualified=qualified,
            effective_policy=frozen["effective_policy"],
            verdict="WAIT_NO_QUALIFIED_CANDIDATE"
            if not qualified
            else "CANDIDATE_FOR_RISK_REPLAY"
            if qualifies(diag)
            else "REJECT_LATER_DEVELOPMENT",
            frozen_policy_sha256=sha(output / f"{symbol}-frozen-policy.json"),
            cost_identity_checks=len(valid_decisions),
            data_quality=quality,
        )
        result["results"].append(pair)
        print(
            json.dumps(
                dict(
                    symbol=symbol,
                    effective_policy=pair["effective_policy"],
                    corrected_selection=selection_metrics,
                    corrected_later_diagnostic=diag,
                    effective_later=effective,
                )
            ),
            flush=True,
        )
    assert fingerprints == {p: sha(p) for p in fingerprints}
    result["original_files_verified_unchanged"] = len(fingerprints)
    result["limitations"] = old_report["limitations"] + [
        "One frozen policy per pair revised; original 24-configuration search is not repeated.",
        "WAIT/no opportunities is not profitable strategy evidence or qualification.",
        "Exit-spread allowance is fitting-only, empirical and not a guaranteed upper bound.",
    ]
    save(output / "result.json", result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--original-plan", type=Path, required=True)
    parser.add_argument("--revision-plan", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.base, args.original_plan, args.revision_plan, args.output)

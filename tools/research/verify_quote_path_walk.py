"""Independent scalar decision/outcome reconciliation of the walk-forward result.

Reuses the original causal feature builder for calibration inputs, but not model
prediction, cost calculation, admission or performance aggregation functions.
"""

import argparse
import csv
import gzip
import hashlib
import json
import math
from decimal import Decimal as D
from pathlib import Path

from tools.research.data_driven_discovery import load_minutes, samples


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def close(a, b):
    if a is None or b is None:
        assert a is None and b is None
    else:
        assert math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-7), (a, b)


def scalar_eval(rows, policy, quotes):
    model = policy["model"]
    symbol = policy["symbol"]
    pip = D(".0001") if symbol == "EURUSD" else D(".01")
    selected = []
    forecasts = {}
    next_free = 0
    sse = zero = 0.0
    known = 0
    for row in rows:
        z = [
            max(-10, min(10, (x - m) / s))
            for x, m, s in zip(row["x"], model["mean"], model["std"], strict=True)
        ]
        normalized = math.fsum(x * w for x, w in zip([1, *z], model["weights"], strict=True))
        movement = normalized * row["scale"]
        entry = quotes[row["at"]]
        b, a = D(entry[2]), D(entry[3])
        entry_fee = D(12) / (100000 * pip) * ((b + a) / 2 if symbol == "USDJPY" else 1)
        cost = (
            float((a - b) / (2 * pip))
            + policy["cost_profile"]["exit_spread_allowance_pips"] / 2
            + float(entry_fee)
        )
        long_net, short_net = movement - cost, -movement - cost
        direction = "LONG" if long_net > 0 else "SHORT" if short_net > 0 else "WAIT"
        forecasts[row["at"]] = (movement, cost, direction)
        target = row["at"] + policy["horizon_minutes"] * 60000
        exit_row = quotes.get(target)
        valid = exit_row is not None and target <= int(exit_row[7]) < target + 60000
        net = stress = None
        if valid:
            xb, xa = D(exit_row[8]), D(exit_row[9])
            gross = ((xb + xa) - (b + a)) / (2 * pip)
            spread = ((a - b) + (xa - xb)) / (2 * pip)
            fee = D(12) / (100000 * pip) * ((xb + xa) / 2 if symbol == "USDJPY" else 1)
            actual = float(gross) / row["scale"]
            sse += (normalized - actual) ** 2
            zero += actual**2
            known += 1
            signed = gross if direction == "LONG" else -gross
            net = float(signed - spread - fee)
            stress = float(signed - 2 * (spread + fee))
        assert valid == (row["net"] is not None)
        if direction == "WAIT" or row["at"] < next_free:
            continue
        next_free = row["end"]
        selected.append(
            dict(at=row["at"], direction=direction, net_pips=net, stressed_net_pips=stress)
        )
    return (
        selected,
        forecasts,
        dict(resolved=known, sse=sse, zero_sse=zero, mse=sse / known if known else None),
    )


def check_metrics(selected, metrics):
    good = [r for r in selected if r["net_pips"] is not None]
    assert len(selected) == metrics["selected"] and len(good) == metrics["resolved"]
    assert len(selected) - len(good) == metrics["unresolved"]
    total = sum(r["net_pips"] for r in good)
    close(total, metrics["sum_net_pips"])
    close(total / len(good) if good else None, metrics["mean_net_pips"])
    close(
        sum(r["stressed_net_pips"] for r in good) / len(good) if good else None,
        metrics["mean_stressed_net_pips"],
    )


def verify(base, features, comparison, original_plan, output):
    report = json.loads((comparison / "result.json").read_text())
    original = json.loads(original_plan.read_text())
    old = json.loads((base / "study-01/result.json").read_text())
    assert (
        report["risk_invariants"] == original["risk_invariants"] and not report["trading_enabled"]
    )
    checks = []
    for pair in report["results"]:
        symbol = pair["symbol"]
        path = base / "inputs-v2" / f"{symbol}-minutes.csv.gz"
        assert digest(path) == next(
            r["minute_file_sha256"] for r in old["sources"] if r["symbol"] == symbol
        )
        data = load_minutes(path)
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            reader = csv.reader(stream)
            next(reader)
            quotes = {int(r[0]): r for r in reader}
        with gzip.open(features / f"{symbol}-path.csv.gz", "rt", encoding="utf-8") as stream:
            paths = {
                int(r["at_ms"]): [float(r["efficiency"]), float(r["reversal_frequency"])]
                for r in csv.DictReader(stream)
                if r["state"] == "valid"
            }
        checked = outcomes = missing = calibration_count = 0
        arm_totals = {}
        for fold in pair["folds"]:
            window = fold["window"]
            source_rows, _ = samples(
                data,
                symbol,
                pair["horizon_minutes"],
                original | {k: v for k, v in window.items() if k != "number"},
            )
            source_rows = [r for r in source_rows if r["at"] in paths]
            paired = None
            for arm, metrics in fold["arms"].items():
                prefix = f"{symbol}-fold-{window['number']:02}-{arm}"
                policy_path = comparison / f"{prefix}-policy.json"
                assert digest(policy_path) == metrics["policy_sha256"]
                policy = json.loads(policy_path.read_text())
                assert (
                    policy["risk_invariants"] == original["risk_invariants"]
                    and not policy["execution_enabled"]
                )
                grid = metrics["selection_grid"]
                passing = [c for c in grid if c["qualified"]]
                chosen = min(
                    passing or grid,
                    key=lambda c: (
                        c["quality"]["mse"] if c["quality"]["mse"] is not None else math.inf,
                        -c["penalty"],
                    ),
                )
                assert (
                    chosen["penalty"] == policy["model"]["penalty"]
                    and bool(passing) == policy["selection_qualified"]
                )
                cal = [
                    r | {"x": r["x"] + (paths[r["at"]] if arm.endswith("path_2") else [])}
                    for r in source_rows
                    if r["part"] == "selection"
                ]
                cal_obs, _, cal_quality = scalar_eval(cal, policy, quotes)
                check_metrics(cal_obs, policy["selection_economics"])
                close(cal_quality["mse"], policy["selection_quality"]["mse"])
                m = policy["selection_economics"]
                allowed = (
                    m["resolved"] >= 30
                    and m["unresolved"] == 0
                    and m["mean_net_pips"] > 0
                    and m["mean_stressed_net_pips"] > 0
                    and cal_quality["sse"] < cal_quality["zero_sse"]
                )
                assert allowed == policy["selection_qualified"]
                calibration_count += len(cal)
                audit = json.loads((comparison / f"{prefix}-audit.json").read_text())
                rows = audit["rows"]
                if paired is None:
                    paired = rows
                else:
                    assert [(r["at"], r["x"][:19], r["net"]) for r in rows] == [
                        (r["at"], r["x"], r["net"]) for r in paired
                    ]
                for r in rows:
                    if arm.endswith("path_2"):
                        assert r["x"][-2:] == paths[r["at"]]
                selected, predictions, quality = scalar_eval(rows, policy, quotes)
                assert [(r["at"], r["direction"]) for r in selected] == [
                    (r["at"], r["direction"]) for r in audit["diagnostic_observations"]
                ]
                for x, y in zip(selected, audit["diagnostic_observations"], strict=True):
                    close(x["net_pips"], y["net_pips"])
                    close(x["stressed_net_pips"], y["stressed_net_pips"])
                for decision in audit["diagnostic_decisions"]:
                    movement, cost, action = predictions[decision["at"]]
                    close(movement, decision["movement_pips"])
                    close(cost, decision["cost"]["total_pips"])
                    assert action == decision["action"]
                check_metrics(selected, metrics["diagnostic"])
                check_metrics(selected if allowed else [], metrics["effective"])
                if not allowed:
                    assert all(d["action"] == "WAIT" for d in audit["effective_decisions"])
                for key in ("sse", "zero_sse", "mse"):
                    close(quality[key], metrics["forward_quality"][key])
                checked += len(rows)
                outcomes += sum(r["net_pips"] is not None for r in selected)
                missing += sum(r["net_pips"] is None for r in selected)
                arm_totals.setdefault(arm, []).append((quality, selected))
        for arm, values in arm_totals.items():
            summary = pair["summary"][arm]
            n = sum(q["resolved"] for q, _ in values)
            close(sum(q["sse"] for q, _ in values) / n, summary["forward_mse"])
            close(sum(q["zero_sse"] for q, _ in values) / n, summary["zero_mse"])
            check_metrics([r for _, obs in values for r in obs], summary["diagnostic"])
        checks.append(
            dict(
                symbol=symbol,
                folds=7,
                forward_decisions=checked,
                calibration_decisions=calibration_count,
                diagnostic_outcomes_resolved=outcomes,
                diagnostic_outcomes_missing=missing,
                status="VERIFIED",
            )
        )
    receipt = dict(
        schema="quote-path-walk-verification/1",
        report_sha256=digest(comparison / "result.json"),
        verifier_sha256=digest(Path(__file__)),
        checks=checks,
        trading_enabled=False,
        scope="Independent scalar arithmetic; original feature construction shared",
    )
    with output.open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print(json.dumps(receipt))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--base", type=Path, required=True)
    p.add_argument("--features", type=Path, required=True)
    p.add_argument("--comparison", type=Path, required=True)
    p.add_argument("--original-plan", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    verify(a.base, a.features, a.comparison, a.original_plan, a.output)

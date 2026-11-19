"""Independent scalar prediction arithmetic and accounting checks for diagnosis.

Feature construction is shared with the frozen experiment; this is not a second
independent feature pipeline. Source endpoint returns were separately verified
against raw ticks in the retained original verification receipt.
"""

import argparse
import json
import math
from pathlib import Path

from tools.research.data_driven_discovery import load_minutes, samples
from tools.research.discovery_extract import save, sha


def check(base, diagnosis, plan_path, output):
    plan = json.loads(plan_path.read_text())
    result = json.loads((diagnosis / "diagnosis.json").read_text())
    checks = []
    for pair in result["results"]:
        symbol = pair["symbol"]
        policy = json.loads((base / "study-01" / f"{symbol}-frozen-policy.json").read_text())
        model = policy["model"]
        data = load_minutes(base / "inputs-v2" / f"{symbol}-minutes.csv.gz")
        rows, _ = samples(data, symbol, policy["horizon_minutes"], plan)
        lookup = {r["at"]: r for r in rows}
        detail = json.loads((diagnosis / f"{symbol}-components.json").read_text())
        tested = 0
        for observation in detail:
            row = lookup[observation["at"]]
            x = [1.0] + [
                max(-10, min(10, (v - mean) / sd))
                for v, mean, sd in zip(row["x"], model["mean"], model["std"], strict=True)
            ]
            pred = [
                math.fsum(v * w[side] for v, w in zip(x, model["weights"], strict=True))
                * row["scale"]
                for side in (0, 1)
            ]
            ix = 0 if observation["direction"] == "LONG" else 1
            assert abs(pred[ix] - observation["predicted_net"]) < 1e-8
            assert abs(-(pred[0] + pred[1]) / 2 - observation["predicted_cost"]) < 1e-8
            assert abs((pred[ix] - pred[1 - ix]) / 2 - observation["predicted_gross"]) < 1e-8
            if observation["net"] is not None:
                assert (
                    abs(
                        observation["gross"]
                        - observation["spread"]
                        - observation["fees"]
                        - observation["net"]
                    )
                    < 1e-8
                )
                assert observation["spread"] >= 0 and observation["fees"] > 0
            tested += 1
        later = [r for r in detail if r["part"] == "later" and r["net"] is not None]
        reported = pair["partitions"]["later"]
        assert sum(r["predicted_cost"] < 0 for r in later) == reported["negative_predicted_cost"]
        assert (
            sum(r["both_sides_positive"] for r in later)
            == reported["predicted_both_sides_positive"]
        )
        for name in ("gross", "spread", "fees", "net", "predicted_net", "predicted_cost"):
            assert (
                abs(math.fsum(r[name] for r in later) / len(later) - reported["means"][name]) < 1e-8
            )
        m = reported["means"]
        total_optimism = m["predicted_net"] - m["net"]
        direction_error = m["predicted_gross"] - m["gross"]
        cost_error = m["spread"] + m["fees"] - m["predicted_cost"]
        assert abs(total_optimism - direction_error - cost_error) < 1e-8
        checks.append(
            dict(
                symbol=symbol,
                scalar_predictions_verified=tested,
                later_components_verified=len(later),
                forecast_error_pips=total_optimism,
                directional_error_pips=direction_error,
                cost_error_pips=cost_error,
                predicted_negative_cost_later=reported["negative_predicted_cost"],
                actual_negative_cost_later=0,
            )
        )
    save(
        output,
        dict(
            diagnosis_sha256=sha(diagnosis / "diagnosis.json"),
            checks=checks,
            scope="Scalar prediction and accounting verification; shared feature inputs",
            trading_enabled=False,
            no_model_refit=True,
        ),
    )
    print(json.dumps(checks), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--base", type=Path, required=True)
    p.add_argument("--diagnosis", type=Path, required=True)
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    check(a.base, a.diagnosis, a.plan, a.output)

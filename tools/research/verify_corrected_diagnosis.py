"""Independent stdlib/Decimal arithmetic for the corrected-policy diagnosis.

Uses retained, fingerprinted minute extracts and the earlier frozen feature
bundle. Raw tick-to-minute/feature construction is shared, not requalified here.
"""

import argparse
import csv
import gzip
import hashlib
import json
import math
from decimal import Decimal as D
from pathlib import Path
from statistics import correlation, fmean, pvariance


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def equal(a, b):
    assert math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-8), (a, b)


def run(base, comparison, diagnosis):
    result_path = diagnosis / "diagnosis.json"
    report = json.loads(result_path.read_text())
    expected = json.loads((comparison / "result.json").read_text())
    assert report["comparison_sha256"] == digest(comparison / "result.json")
    assert not report["trading_enabled"]
    assert report["risk_invariants"] == expected["risk_invariants"]
    bundle = json.loads((comparison / "verification-inputs.json").read_text())
    assert bundle["comparison_sha256"] == report["comparison_sha256"]
    original = json.loads((base / "study-01/result.json").read_text())
    checks = []
    for pair in report["results"]:
        symbol = pair["symbol"]
        path = base / "inputs-v2" / f"{symbol}-minutes.csv.gz"
        source = next(r for r in original["sources"] if r["symbol"] == symbol)
        assert digest(path) == source["minute_file_sha256"]
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            reader = csv.reader(stream)
            next(reader)
            quotes = {int(r[0]): r for r in reader}
        policy = json.loads((comparison / f"{symbol}-frozen-policy.json").read_text())
        model = policy["model"]
        horizon = policy["horizon_minutes"] * 60000
        pip = D(".0001") if symbol == "EURUSD" else D(".01")
        detail = json.loads((diagnosis / f"{symbol}-components.json").read_text())
        checked = 0
        for row in detail:
            if row["net"] is None:
                continue
            entry = quotes[row["at"]]
            exit_row = quotes[row["at"] + horizon]
            eb, ea, xb, xa = map(D, (entry[2], entry[3], exit_row[8], exit_row[9]))
            gross = ((xb + xa) - (eb + ea)) / (2 * pip) * (1 if row["direction"] == "LONG" else -1)
            spread = ((ea - eb) + (xa - xb)) / (2 * pip)
            fees = D(12) / (100000 * pip) * ((xb + xa) / 2 if symbol == "USDJPY" else 1)
            for key, value in (
                ("gross", gross),
                ("spread", spread),
                ("fees", fees),
                ("net", gross - spread - fees),
            ):
                equal(float(value), row[key])
            checked += 1
        feature_rows = next(p["evaluation"] for p in bundle["pairs"] if p["symbol"] == symbol)
        scalar = {}
        for row in feature_rows:
            z = [
                max(-10, min(10, (x - m) / s))
                for x, m, s in zip(row["x"], model["mean"], model["std"], strict=True)
            ]
            normalized = math.fsum(x * w for x, w in zip([1, *z], model["weights"], strict=True))
            scalar[row["at"]] = (row, normalized)
        for part in ("selection", "later"):
            p = pair["partitions"][part]
            current = [r for r in detail if r["part"] == part]
            known = [r for r in current if r["net"] is not None]
            equal(p["corrected"]["net_sum"], sum(r["net"] for r in known))
            for key, value in p["corrected"]["means"].items():
                if key in known[0]:
                    equal(value, fmean(r[key] for r in known))
            for row in current:
                features, forecast = scalar[row["at"]]
                equal(
                    row["predicted_gross"],
                    forecast * features["scale"] * (1 if row["direction"] == "LONG" else -1),
                )
            forecasts = []
            outcomes = []
            for row, forecast in scalar.values():
                if row["part"] != part:
                    continue
                exit_row = quotes.get(row["at"] + horizon)
                target = row["at"] + horizon
                if exit_row is None or not target <= int(exit_row[7]) < target + 60000:
                    continue
                entry = quotes[row["at"]]
                movement = ((D(exit_row[8]) + D(exit_row[9])) - (D(entry[2]) + D(entry[3]))) / (
                    2 * pip
                )
                forecasts.append(forecast)
                outcomes.append(float(movement) / row["scale"])
            q = p["forecast_quality"]
            assert q["resolved"] == len(forecasts)
            equal(q["normalized_correlation"], correlation(forecasts, outcomes))
            equal(q["mse"], fmean((f - y) ** 2 for f, y in zip(forecasts, outcomes, strict=True)))
            equal(q["zero_mse"], fmean(y * y for y in outcomes))
            equal(
                q["calibration_slope"],
                sum(
                    (f - fmean(forecasts)) * (y - fmean(outcomes))
                    for f, y in zip(forecasts, outcomes, strict=True)
                )
                / len(outcomes)
                / pvariance(forecasts),
            )
            for dimension, key in (("sessions", "session"), ("directions", "direction")):
                for group, stats in p[dimension].items():
                    values = [r["net"] for r in known if r[key] == group]
                    assert stats["resolved"] == len(values)
                    equal(stats["net_sum"], sum(values))
                    if values:
                        equal(stats["means"]["net"], fmean(values))
            change = p["selection_change"]
            equal(
                p["corrected"]["net_sum"], change["common"]["net_sum"] + change["added"]["net_sum"]
            )
            equal(
                p["original"]["net_sum"], change["common"]["net_sum"] + change["removed"]["net_sum"]
            )
            equal(change["net_delta"], change["added"]["net_sum"] - change["removed"]["net_sum"])
        checks.append(
            dict(
                symbol=symbol,
                component_observations=checked,
                scalar_forecasts=len(scalar),
                verdict="VERIFIED",
            )
        )
    receipt = dict(
        schema="corrected-model-diagnosis-verification/1",
        diagnosis_sha256=digest(result_path),
        verifier_sha256=digest(Path(__file__)),
        checks=checks,
        trading_enabled=False,
        scope="Independent arithmetic; shared frozen minute extracts and features",
    )
    with (diagnosis / "verification.json").open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print(json.dumps(receipt))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--base", type=Path, required=True)
    p.add_argument("--comparison", type=Path, required=True)
    p.add_argument("--diagnosis", type=Path, required=True)
    a = p.parse_args()
    run(a.base, a.comparison, a.diagnosis)

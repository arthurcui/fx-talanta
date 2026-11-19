"""Check the post-result diagnosis without importing its calculation functions.

Shared original sample construction is explicitly retained. Correlations use
scalar sums, feature projections use normal equations, the reconstructed ridge
uses augmented least squares, and selected outcomes use independent arithmetic.
"""

import argparse
import json
import math
from pathlib import Path

import numpy as np

from tools.research.data_driven_discovery import load_minutes, samples
from tools.research.discovery_extract import save, sha
from tools.research.quote_path_walk_forward import ARMS, PATH_FEATURES, load_paths


def close(a, b):
    assert math.isclose(a, b, rel_tol=1e-8, abs_tol=1e-8), (a, b)


def correlation(a, b):
    am, bm = math.fsum(a) / len(a), math.fsum(b) / len(b)
    aa, bb = [x - am for x in a], [x - bm for x in b]
    return math.fsum(x * y for x, y in zip(aa, bb, strict=True)) / math.sqrt(
        math.fsum(x * x for x in aa) * math.fsum(y * y for y in bb)
    )


def run(base, study, diagnosis, original_plan_path, output):
    report = json.loads(diagnosis.read_text())
    old = json.loads((study / "comparison/result.json").read_text())
    original = json.loads(original_plan_path.read_text())
    assert report["comparison_sha256"] == sha(study / "comparison/result.json")
    assert report["program_sha256"] == sha(Path(__file__).with_name("diagnose_quote_path.py"))
    assert not report["trading_enabled"] and not report["new_policy_selection"]
    for path, fingerprint in report["preservation"]["sha256"].items():
        assert sha(path) == fingerprint, path
    checked_correlations = checked_outcomes = checked_decisions = 0
    reconstruction_count = 0
    for pair, prior in zip(report["results"], old["results"], strict=True):
        symbol, horizon = pair["symbol"], pair["horizon_minutes"]
        assert horizon == prior["horizon_minutes"]
        data = load_minutes(base / "inputs-v2" / f"{symbol}-minutes.csv.gz")
        lookup = {int(r[0]): r for r in data}
        paths = load_paths(study / "features" / f"{symbol}-path.csv.gz")
        totals = {arm: [] for arm in ARMS}
        equal_penalty_sse = count = 0
        for fold, oldfold in zip(pair["folds"], prior["folds"], strict=True):
            window = fold["window"]
            number = window["number"]
            rows, _ = samples(data, symbol, horizon, original | window)
            known = [r for r in rows if paths.get(r["at"]) is not None and r["net"] is not None]
            fitting = [r for r in known if r["part"] == "fit"]
            x = np.array([r["x"] for r in fitting])
            mean, sd = x.mean(axis=0), x.std(axis=0)
            sd[sd < 1e-10] = 1
            fit_design = np.c_[np.ones(len(x)), np.clip((x - mean) / sd, -10, 10)]
            for index, name in enumerate(PATH_FEATURES):
                z = np.array([paths[r["at"]][index] for r in fitting])
                weights = np.linalg.pinv(fit_design.T @ fit_design) @ fit_design.T @ z
                for part in ("fit", "selection", "later"):
                    subset = [r for r in known if r["part"] == part]
                    xx = np.array([r["x"] for r in subset])
                    zz = np.array([paths[r["at"]][index] for r in subset])
                    residual = (
                        zz - np.c_[np.ones(len(xx)), np.clip((xx - mean) / sd, -10, 10)] @ weights
                    )
                    y = [(r["net"][0] - r["net"][1]) / (2 * r["scale"]) for r in subset]
                    expected = fold["features"][name]["periods"][part]
                    close(correlation(zz, y), expected["raw_future_gross_correlation"])
                    close(correlation(residual, y), expected["residual_future_gross_correlation"])
                    close(correlation(zz, xx[:, 2]), expected["return_15m_correlation"])
                    close(
                        1 - sum(residual**2) / sum((zz - z.mean()) ** 2),
                        expected["projection_r2_vs_fit_mean"],
                    )
                    checked_correlations += 3
            for arm in ARMS:
                prefix = study / "comparison" / f"{symbol}-fold-{number:02}-{arm}"
                audit = json.loads(Path(str(prefix) + "-audit.json").read_text())
                policy = json.loads(Path(str(prefix) + "-policy.json").read_text())
                assert not policy["execution_enabled"] and policy["effective_policy"] == "WAIT"
                assert policy["risk_invariants"] == report["risk_invariants"]
                assert not audit["effective_observations"]
                assert all(d["action"] == "WAIT" for d in audit["effective_decisions"])
                checked_decisions += len(audit["effective_decisions"])
                decomposed = []
                for obs in audit["diagnostic_observations"]:
                    if obs["net_pips"] is None:
                        continue
                    entry, endpoint = lookup[obs["at"]], lookup[obs["at"] + horizon * 60000]
                    pip = 0.0001 if symbol == "EURUSD" else 0.01
                    start_mid, end_mid = (entry[2] + entry[3]) / 2, (endpoint[8] + endpoint[9]) / 2
                    gross = (end_mid - start_mid) / pip * (1 if obs["direction"] == "LONG" else -1)
                    spread = ((entry[3] - entry[2]) + (endpoint[9] - endpoint[8])) / (2 * pip)
                    fees = 12 / (100000 * pip) * (end_mid if symbol == "USDJPY" else 1)
                    net = gross - spread - fees
                    close(net, obs["net_pips"])
                    decomposed.append([gross, spread, fees, net])
                    checked_outcomes += 1
                for j, field in enumerate(("gross", "spread", "fees", "net")):
                    close(
                        math.fsum(r[j] for r in decomposed), fold["economics"][arm]["totals"][field]
                    )
                totals[arm].extend(decomposed)
            if "same_penalty_counterfactual" in fold:
                diagnostic = fold["same_penalty_counterfactual"]
                regularizer = np.eye(20) * math.sqrt(
                    len(fitting) * diagnostic["existing_grid_penalty"]
                )
                regularizer[0, 0] = 0
                y = np.array([(r["net"][0] - r["net"][1]) / (2 * r["scale"]) for r in fitting])
                weights = np.linalg.lstsq(
                    np.r_[fit_design, regularizer], np.r_[y, np.zeros(20)], rcond=None
                )[0]
                later = [r for r in known if r["part"] == "later"]
                xx = np.array([r["x"] for r in later])
                predictions = np.c_[np.ones(len(xx)), np.clip((xx - mean) / sd, -10, 10)] @ weights
                y = np.array([(r["net"][0] - r["net"][1]) / (2 * r["scale"]) for r in later])
                sse = float(sum((predictions - y) ** 2))
                close(sse, diagnostic["reconstructed_baseline_quality"]["sse"])
                reconstruction_count += 1
            else:
                sse = oldfold["arms"][ARMS[0]]["forward_quality"]["sse"]
            equal_penalty_sse += sse
            count += oldfold["arms"][ARMS[0]]["forward_quality"]["resolved"]
        for arm in ARMS:
            for j, field in enumerate(("gross", "spread", "fees", "net")):
                close(math.fsum(r[j] for r in totals[arm]), pair["economics"][arm]["totals"][field])
            changed = pair["opportunity_changes"]
            close(
                changed["added"]["totals"]["net"] - changed["removed"]["totals"]["net"],
                pair["economics"][ARMS[1]]["totals"]["net"]
                - pair["economics"][ARMS[0]]["totals"]["net"],
            )
        close(equal_penalty_sse / count, pair["same_penalty_diagnostic"]["baseline_mse"])
    assert reconstruction_count == 1
    receipt = dict(
        schema="quote-path-diagnosis-verification/1",
        diagnosis_sha256=sha(diagnosis),
        verifier_sha256=sha(__file__),
        scalar_correlations_checked=checked_correlations,
        selected_outcomes_checked=checked_outcomes,
        effective_wait_decisions_checked=checked_decisions,
        existing_grid_models_checked_by_augmented_least_squares=reconstruction_count,
        original_fingerprints_checked=report["preservation"]["files_unchanged"],
        passed=True,
        trading_enabled=False,
        shared_components="Original causal sample builder, minute/path loading and hash helpers",
    )
    save(output, receipt)
    print(json.dumps(receipt))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--study", type=Path, required=True)
    parser.add_argument("--diagnosis", type=Path, required=True)
    parser.add_argument("--original-plan", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.base, args.study, args.diagnosis, args.original_plan, args.output)

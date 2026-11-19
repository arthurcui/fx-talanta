"""Check frozen selections for every fold and replay sampled forward folds with scalar maths."""

import argparse
import json
from pathlib import Path

import numpy as np

from tools.research.data_driven_discovery import samples
from tools.research.discovery_extract import ms, save, sha
from tools.research.quote_path_walk_forward import load_paths
from tools.research.verify_quote_path_walk import check_metrics, close, scalar_eval


def verify(directory, minutes, paths, manifest, plan_path):
    from tools.research.market_context import MarketContext

    result = json.loads((directory / "result.json").read_text())
    plan = json.loads(plan_path.read_text())
    original = json.loads(
        Path("docs/evidence/data-driven-discovery-plan-20261119.json").read_text()
    )
    assert result["risk_invariants"] == original["risk_invariants"]
    assert not result["trading_enabled"] and result["plan_sha256"] == sha(plan_path)
    store = MarketContext.load()
    checks = []
    for pair in result["pairs"]:
        symbol, horizon = pair["symbol"], pair["horizon_minutes"]
        assert horizon == plan["horizons_minutes"][symbol]
        file = minutes / f"{symbol}-minutes.csv.gz"
        assert sha(file) == pair["input_sha256"][file.name]
        prices = np.loadtxt(file, delimiter=",", skiprows=1)
        if manifest:
            prior = json.loads(manifest.read_text())["sources"][symbol]
            assert prior["minute_sha256"] == sha(file)
        path_file = paths / f"{symbol}-path.csv.gz"
        assert sha(path_file) == pair["input_sha256"][path_file.name]
        features = load_paths(path_file)
        checked = dict(symbol=symbol, policies=0, sampled_folds=[], scalar_predictions=0)
        completed = [f for f in pair["folds"] if f["status"] == "EVALUATED"]
        selected = {0, len(completed) // 2, len(completed) - 1}
        for i, fold in enumerate(completed):
            w = fold["window"]
            for lock in ("historical_holdout", "holdout"):
                assert ms(w["end"]) <= ms(plan[lock]["start"]) or ms(w["start"]) >= ms(
                    plan[lock]["end"]
                )
            if i in selected:
                checked["sampled_folds"].append(w["number"])
                left = np.searchsorted(prices[:, 0], ms(w["select_end"])) - 121
                right = np.searchsorted(prices[:, 0], ms(w["end"]))
                data = prices[max(0, left) : right]
                rows, _ = samples(data, symbol, horizon, original | w)
                forward = []
                for row in rows:
                    path = features.get(row["at"])
                    if row["part"] != "later" or path is None:
                        continue
                    ctx = store.at(symbol, row["at"])
                    if ctx is None or any(ctx.get(k) is None for k in plan["context_fields"]):
                        continue
                    values = [ctx[k] for k in plan["context_fields"]]
                    r = row["x"][2]
                    x = row["x"] + path + [r * (path[1] - 0.5)] + values + [v * r for v in values]
                    forward.append(row | {"x": x})
                quotes = {
                    int(p[0]): [
                        str(int(x)) if j in (0, 1, 6, 7) else str(x) for j, x in enumerate(p)
                    ]
                    for p in data
                }
            for arm, metrics in fold["arms"].items():
                policy_file = directory / f"{symbol}-{w['number']:03d}-{arm}.json"
                assert sha(policy_file) == metrics["policy_sha256"]
                policy = json.loads(policy_file.read_text())
                assert (
                    policy["risk_invariants"] == result["risk_invariants"]
                    and not policy["trading_enabled"]
                )
                eligible = []
                for candidate in policy["selection_grid"]:
                    econ, q = candidate["economics"], candidate["quality"]
                    ok = (
                        econ["resolved"] >= 30
                        and econ["unresolved"] == 0
                        and econ["mean_net_pips"] > 0
                        and econ["mean_stressed_net_pips"] > 0
                        and q["mse"] < q["zero_mse"]
                    )
                    assert ok == candidate["qualified"]
                    if ok:
                        eligible.append(candidate)
                chosen = min(
                    eligible or policy["selection_grid"],
                    key=lambda c: (c["quality"]["mse"], -c["penalty"]),
                )
                assert chosen["penalty"] == metrics["selected_penalty"]
                assert bool(eligible) == metrics["selection_qualified"]
                if not eligible:
                    assert metrics["effective"]["selected"] == 0
                else:
                    assert metrics["diagnostic"] == metrics["effective"]
                checked["policies"] += 1
                if i in selected:
                    sliced = [r | {"x": r["x"][: len(policy["features"])]} for r in forward]
                    p = policy | {"model": policy["selected_model"], "horizon_minutes": horizon}
                    obs, _, quality = scalar_eval(sliced, p, quotes)
                    check_metrics(obs, metrics["diagnostic"])
                    close(quality["sse"], metrics["forward_quality"]["sse"])
                    close(quality["zero_sse"], metrics["forward_quality"]["zero_sse"])
                    assert quality["resolved"] == metrics["forward_quality"]["resolved"]
                    checked["scalar_predictions"] += len(sliced)
        checks.append(checked)
    return dict(result_sha256=sha(directory / "result.json"), checked=checks, passed=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("directory", "minutes", "paths", "plan", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args()
    save(args.output, verify(args.directory, args.minutes, args.paths, args.manifest, args.plan))

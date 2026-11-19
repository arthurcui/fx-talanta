"""Reconcile changes in selected opportunities using frozen development policies."""

import argparse
import json
import math
from pathlib import Path

import numpy as np

from tools.research.context_walk_forward import ARMS, ORIGINAL, matched_features, validate_segment
from tools.research.data_driven_discovery import samples
from tools.research.discovery_extract import ms, save, sha
from tools.research.market_context import MarketContext
from tools.research.movement_cost_revision import evaluate_policy
from tools.research.quote_path_walk_forward import load_paths


def describe(observations):
    resolved = [row for row in observations if row["net"] is not None]
    result = {
        "selected": len(observations),
        "resolved": len(resolved),
        "net_sum": math.fsum(row["net"] for row in resolved),
        "gross_direction_correct": sum(row["actual_gross"] > 0 for row in resolved),
    }
    for field in ("predicted_gross", "actual_gross", "estimated_cost", "actual_cost", "net"):
        result["mean_" + field] = (
            math.fsum(row[field] for row in resolved) / len(resolved) if resolved else None
        )
    return result


def replay_pair(pair, original, plan, segment, prepared, frozen, context):
    symbol, horizon = pair["symbol"], pair["horizon_minutes"]
    minute_path = prepared / f"{symbol}-minutes.csv.gz"
    path_file = prepared / f"{symbol}-path.csv.gz"
    for path in (minute_path, path_file):
        assert sha(path) == pair["input_sha256"][path.name]
    # Read only the hash-pinned development files after checking their identities.
    data = np.loadtxt(minute_path, delimiter=",", skiprows=1)
    paths = load_paths(path_file)
    full_rows = {arm: {} for arm in ARMS}
    for fold in pair["folds"]:
        if fold["status"] != "EVALUATED":
            continue
        w = fold["window"]
        start, end = ms(w["select_end"]), ms(w["end"])
        assert ms(segment["start"]) <= start < end <= ms(segment["end"])
        first = max(0, np.searchsorted(data[:, 0], start) - 121)
        view = data[first : np.searchsorted(data[:, 0], end)]
        lookup = {int(p[0]): p for p in view}
        rows, _ = samples(view, symbol, horizon, original | w)
        forward = []
        for r in rows:
            if r["part"] != "later":
                continue
            x, state = matched_features(
                r, paths.get(r["at"]), context.at(symbol, r["at"]), plan["context_fields"]
            )
            if state == "matched":
                forward.append(r | {"x": x})
        by_time = {r["at"]: r for r in forward}
        for arm in ARMS:
            metric = fold["arms"][arm]
            f = frozen / f"{symbol}-{w['number']:03d}-{arm}.json"
            assert sha(f) == metric["policy_sha256"]
            policy = json.loads(f.read_bytes())
            assert (
                not policy["trading_enabled"]
                and policy["risk_invariants"] == plan["risk_invariants"]
            )
            sliced = [r | {"x": r["x"][: len(policy["features"])]} for r in forward]
            diag, obs, dec = evaluate_policy(
                policy["selected_model"], sliced, lookup, policy["cost_profile"], symbol, "later"
            )
            assert diag["selected"] == metric["diagnostic"]["selected"]
            assert diag["resolved"] == metric["diagnostic"]["resolved"]
            assert math.isclose(
                diag["sum_net_pips"], metric["diagnostic"]["sum_net_pips"], abs_tol=1e-7
            )
            decisions = {d["at"]: d for d in dec}
            for o in obs:
                at, side = o["at"], o["direction"]
                assert (at, side) not in full_rows[arm]
                d, r = decisions[at], by_time[at]
                gross = None
                if r["net"] is not None:
                    gross = ((r["net"][0] - r["net"][1]) / 2) * (1 if side == "LONG" else -1)
                full_rows[arm][at, side] = {
                    "admitted": metric["selection_qualified"],
                    "net": o["net_pips"],
                    "event": bool(r["x"][22] or r["x"][23]),
                    "holiday": bool(r["x"][24]),
                    "predicted_gross": abs(d["movement_pips"]),
                    "actual_gross": gross,
                    "estimated_cost": d["cost"]["total_pips"],
                    "actual_cost": None if gross is None else gross - o["net_pips"],
                }
    pair_summary = {"symbol": symbol, "models": {}}
    for arm, records in full_rows.items():
        observations = list(records.values())
        effective = describe([r for r in observations if r["admitted"]])
        diagnostic = describe(observations)
        for key, result in (("effective", effective), ("diagnostic", diagnostic)):
            recorded = pair["summary"][arm][key]
            assert result["selected"] == recorded["selected"]
            assert result["resolved"] == recorded["resolved"]
            assert math.isclose(result["net_sum"], recorded["sum_net_pips"], abs_tol=1e-7)
        pair_summary["models"][arm] = {"effective": effective, "diagnostic": diagnostic}
    without, with_ctx = (full_rows[a] for a in ARMS[-2:])
    pair_summary["context_signal_changes"] = {
        "shared": describe([with_ctx[k] for k in sorted(with_ctx.keys() & without.keys())]),
        "added": describe([with_ctx[k] for k in sorted(with_ctx.keys() - without.keys())]),
        "removed": describe([without[k] for k in sorted(without.keys() - with_ctx.keys())]),
    }
    added = sorted(with_ctx.keys() - without.keys())
    pair_summary["added_signals_partition"] = {
        "covered_release": describe([with_ctx[k] for k in added if with_ctx[k]["event"]]),
        "holiday_only": describe(
            [with_ctx[k] for k in added if not with_ctx[k]["event"] and with_ctx[k]["holiday"]]
        ),
        "neither": describe(
            [with_ctx[k] for k in added if not with_ctx[k]["event"] and not with_ctx[k]["holiday"]]
        ),
    }
    return pair_summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    plan = json.loads(Path("docs/evidence/data-driven-context-plan-20261119.json").read_bytes())
    segment = validate_segment(plan, "expanded")
    private = Path(".local/context-analysis-20261119/expanded")
    frozen_result = private / "result.json"
    public = json.loads(
        Path("docs/evidence/data-driven-context-expanded-20261119.json").read_bytes()
    )
    assert sha(frozen_result) == public["full_result_sha256"]
    result = json.loads(frozen_result.read_bytes())
    assert result["segment"] == segment
    market = MarketContext.load()
    prepared = Path(".local/context-history-20261119/prepared")
    report = {
        "schema": "context-selected-signals-diagnosis/1",
        "result_sha256": sha(frozen_result),
        "scope": "Expanded development, frozen models. Diagnostic signals include WAIT weeks.",
        "pairs": [
            replay_pair(
                p, json.loads(ORIGINAL.read_bytes()), plan, segment, prepared, private, market
            )
            for p in result["pairs"]
        ],
    }
    save(args.output, report)

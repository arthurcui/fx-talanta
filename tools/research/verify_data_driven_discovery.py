"""Independently recompute selected later outcomes directly from immutable ticks.

Does not import the learner, minute features, outcome calculation or NumPy.
No future data outside the declared exposed-training interval is queried.
"""

import argparse
import json
import sqlite3
from decimal import Decimal
from pathlib import Path

from tools.research.discovery_extract import ms, save, sha


def verify(history, study, plan_path, output):
    plan = json.loads(plan_path.read_text())
    report = json.loads((study / "result.json").read_text())
    assert report["plan_sha256"] == sha(plan_path)
    descriptors = {}
    for p in history.glob("*/acquired-index.json"):
        spec = json.loads(p.read_text())
        symbol = spec["experiment"]["symbol"]
        if symbol in plan["symbols"]:
            assert symbol not in descriptors
            descriptors[symbol] = (p, spec)
    checks = []
    for result in report["results"]:
        symbol = result["symbol"]
        descriptor, spec = descriptors[symbol]
        path = descriptor.parent / spec["index_file"]
        expected = plan["symbols"][symbol]
        assert sha(path) == expected
        policy_path = study / f"{symbol}-frozen-policy.json"
        policy = json.loads(policy_path.read_text())
        assert sha(policy_path) == result["frozen_policy_sha256"]
        assert policy["risk_invariants"] == plan["risk_invariants"]
        assert policy["execution_enabled"] is False
        observations = json.loads((study / f"{symbol}-later-observations.json").read_text())
        db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        db.execute("PRAGMA query_only=ON")
        total = Decimal(0)
        stress_total = Decimal(0)
        resolved = wins = 0
        prior_end = 0
        pip = Decimal("0.0001" if symbol == "EURUSD" else "0.01")
        for row in observations:
            at = row["at"]
            target = at + policy["horizon_minutes"] * 60000
            assert ms(plan["select_end"]) <= at < target + 60000 < ms(plan["end"])
            assert at >= prior_end
            prior_end = row["end"]
            assert prior_end == target + 60000
            first = db.execute(
                "SELECT at_ms,bid,ask FROM ticks WHERE at_ms>=? AND at_ms<? "
                "ORDER BY at_ms DESC,seq DESC LIMIT 1",
                (at - 2000, at - 250),
            ).fetchone()
            assert first is not None
            last = db.execute(
                "SELECT at_ms,bid,ask FROM ticks WHERE at_ms>=? AND at_ms<? "
                "ORDER BY at_ms,seq LIMIT 1",
                (target, target + 60000),
            ).fetchone()
            if last is None:
                assert row["net_pips"] is None
                continue
            eb, ea, xb, xa = map(Decimal, (first[1], first[2], last[1], last[2]))
            assert (ea - eb) / pip <= 3
            # Recompute with Decimal and direct source endpoints, independently
            # of the model's float implementation and generated minute files.
            fee_pips = Decimal(12) / (Decimal(100000) * pip)
            if symbol == "USDJPY":
                fee_pips *= (xb + xa) / 2
            gross = xb - ea if row["direction"] == "LONG" else eb - xa
            net = gross / pip - fee_pips
            stress = net - fee_pips - ((ea - eb) + (xa - xb)) / (2 * pip)
            assert abs(float(net) - row["net_pips"]) < 1e-7
            assert abs(float(stress) - row["stressed_net_pips"]) < 1e-7
            total += net
            stress_total += stress
            wins += net > 0
            resolved += 1
        db.close()
        assert sha(path) == expected
        assert resolved == result["later"]["resolved"]
        assert wins == result["later"]["wins"]
        assert abs(float(total) - result["later"]["sum_net_pips"]) < 1e-7
        assert (
            abs(float(stress_total / resolved) - result["later"]["mean_stressed_net_pips"]) < 1e-7
        )
        checks.append(
            dict(
                symbol=symbol,
                selected=len(observations),
                directly_recomputed=resolved,
                wins=wins,
                net_pips_exact=str(total),
                source_unchanged=True,
                policy_fingerprint_matches=True,
                risk_invariants_unchanged=True,
                no_overlapping_selected_intervals=True,
                in_exposed_training=True,
            )
        )
    save(
        output,
        dict(
            plan_sha256=sha(plan_path),
            report_sha256=sha(study / "result.json"),
            verifier_sha256=sha(__file__),
            checks=checks,
            scope="Selected endpoint returns only; not risk-managed replay acceptance",
            trading_enabled=False,
        ),
    )
    print(json.dumps(checks), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--history", type=Path, required=True)
    p.add_argument("--study", type=Path, required=True)
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    verify(a.history, a.study, a.plan, a.output)

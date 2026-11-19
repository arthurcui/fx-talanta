"""Independent scalar admission/cost arithmetic and raw tick endpoint verification.

The preparation phase uses the frozen experiment's feature construction. Verification
uses no NumPy, learner prediction/evaluation, cost-profile or decision functions.
This verifies forecasts/accounting/admission, not an independent feature pipeline.
"""

import argparse
import json
import math
import sqlite3
from decimal import Decimal
from pathlib import Path

from tools.research.discovery_extract import ms, save, sha


def prepare(base, comparison, original_plan):
    from tools.research.data_driven_discovery import load_minutes, samples

    plan = json.loads(original_plan.read_text())
    result = json.loads((comparison / "result.json").read_text())
    bundle = dict(comparison_sha256=sha(comparison / "result.json"), pairs=[])
    for pair in result["results"]:
        symbol = pair["symbol"]
        data = load_minutes(base / "inputs-v2" / f"{symbol}-minutes.csv.gz")
        rows, _ = samples(data, symbol, pair["horizon_minutes"], plan)
        bundle["pairs"].append(
            dict(
                symbol=symbol,
                fit_at=[r["at"] for r in rows if r["part"] == "fit" and r["net"] is not None],
                evaluation=[
                    {k: r[k] for k in ("at", "end", "part", "x", "scale")}
                    for r in rows
                    if r["part"] != "fit"
                ],
            )
        )
    save(comparison / "verification-inputs.json", bundle)


def first_quote(db, at):
    return db.execute(
        "SELECT at_ms,bid,ask FROM ticks WHERE at_ms>=? AND at_ms<? ORDER BY at_ms,seq LIMIT 1",
        (at, at + 60000),
    ).fetchone()


def check(history, comparison, original_plan, revision_plan, output):
    plan = json.loads(original_plan.read_text())
    revision = json.loads(revision_plan.read_text())
    result = json.loads((comparison / "result.json").read_text())
    bundle = json.loads((comparison / "verification-inputs.json").read_text())
    assert bundle["comparison_sha256"] == sha(comparison / "result.json")
    assert result["revision_plan_sha256"] == sha(revision_plan)
    assert result["risk_invariants"] == plan["risk_invariants"] == revision["risk_invariants"]
    descriptors = {}
    for path in history.glob("*/acquired-index.json"):
        spec = json.loads(path.read_text())
        symbol = spec["experiment"]["symbol"]
        if symbol in plan["symbols"]:
            assert symbol not in descriptors
            descriptors[symbol] = (path, spec)
    verified = []
    for pair in result["results"]:
        symbol, horizon = pair["symbol"], pair["horizon_minutes"]
        p = comparison / f"{symbol}-frozen-policy.json"
        assert sha(p) == pair["frozen_policy_sha256"]
        policy = json.loads(p.read_text())
        assert policy["risk_invariants"] == plan["risk_invariants"]
        assert policy["execution_enabled"] is False
        supplied = next(r for r in bundle["pairs"] if r["symbol"] == symbol)
        descriptor, spec = descriptors[symbol]
        source = descriptor.parent / spec["index_file"]
        assert sha(source) == plan["symbols"][symbol]
        db = sqlite3.connect(source.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        db.execute("PRAGMA query_only=ON")
        pip = Decimal("0.0001" if symbol == "EURUSD" else "0.01")
        spreads, times = [], []
        for at in supplied["fit_at"]:
            target = at + horizon * 60000
            assert ms(plan["start"]) <= at < target + 60000 < ms(plan["fit_end"])
            quote = first_quote(db, target)
            assert quote is not None
            spreads.append((Decimal(quote[2]) - Decimal(quote[1])) / pip)
            times.append(quote[0])
        spreads.sort()
        rank = (len(spreads) - 1) * Decimal("0.90")
        low, high = math.floor(rank), math.ceil(rank)
        allowance = spreads[low] + (spreads[high] - spreads[low]) * (rank - low)
        profile = policy["cost_profile"]
        assert abs(float(allowance) - profile["exit_spread_allowance_pips"]) < 1e-8
        assert len(spreads) == profile["fit_endpoint_count"]
        assert max(times) == profile["fit_endpoint_max_ms"]
        assert profile["commission_usd_per_lot_per_side"] == 4
        assert profile["slippage_usd_per_lot_per_side"] == 2
        model = policy["model"]
        total_decisions = total_resolved = total_unresolved = 0
        independently_qualified = None
        for part in ("selection", "later"):
            rows = [r for r in supplied["evaluation"] if r["part"] == part]
            expected_obs, expected_decisions = [], []
            next_free = 0
            for row in rows:
                at = row["at"]
                entry = db.execute(
                    "SELECT at_ms,bid,ask FROM ticks WHERE at_ms>=? AND at_ms<? "
                    "ORDER BY at_ms DESC,seq DESC LIMIT 1",
                    (at - 2000, at - 250),
                ).fetchone()
                assert entry is not None
                eb, ea = Decimal(entry[1]), Decimal(entry[2])
                assert 0 <= (ea - eb) / pip <= 3
                z = [1.0] + [
                    max(-10, min(10, (v - mean) / sd))
                    for v, mean, sd in zip(row["x"], model["mean"], model["std"], strict=True)
                ]
                gross = (
                    math.fsum(v * w for v, w in zip(z, model["weights"], strict=True))
                    * row["scale"]
                )
                fee = Decimal(12) / (100000 * pip)
                if symbol == "USDJPY":
                    fee *= (eb + ea) / 2
                estimate = (ea - eb) / (2 * pip) + allowance / 2 + fee
                long_net, short_net = gross - float(estimate), -gross - float(estimate)
                assert estimate >= 0 and not (long_net > 0 and short_net > 0)
                total_decisions += 1
                expected_decisions.append(
                    dict(
                        at=at,
                        gross=gross,
                        cost=float(estimate),
                        long_net=long_net,
                        short_net=short_net,
                    )
                )
                if at < next_free or max(long_net, short_net) <= 0:
                    continue
                direction = "LONG" if long_net > short_net else "SHORT"
                next_free = row["end"]
                target = at + horizon * 60000
                assert next_free == target + 60000
                boundary = ms(plan["select_end"] if part == "selection" else plan["end"])
                assert target + 60000 < boundary
                exit_quote = first_quote(db, target)
                net = stress = None
                if exit_quote is not None:
                    xb, xa = Decimal(exit_quote[1]), Decimal(exit_quote[2])
                    actual_fees = Decimal(12) / (100000 * pip)
                    if symbol == "USDJPY":
                        actual_fees *= (xb + xa) / 2
                    raw = (xb - ea) / pip if direction == "LONG" else (eb - xa) / pip
                    net = raw - actual_fees
                    stress = net - actual_fees - ((ea - eb) + (xa - xb)) / (2 * pip)
                    total_resolved += 1
                else:
                    total_unresolved += 1
                expected_obs.append(
                    dict(at=at, end=next_free, direction=direction, net=net, stress=stress)
                )
            filename = (
                "selection-observations" if part == "selection" else "later-diagnostic-observations"
            )
            recorded = json.loads((comparison / f"{symbol}-{filename}.json").read_text())
            assert len(recorded) == len(expected_obs)
            for observed, expected in zip(recorded, expected_obs, strict=True):
                assert (observed["at"], observed["end"], observed["direction"]) == (
                    expected["at"],
                    expected["end"],
                    expected["direction"],
                )
                if expected["net"] is None:
                    assert observed["net_pips"] is None and observed["stressed_net_pips"] is None
                else:
                    assert abs(float(expected["net"]) - observed["net_pips"]) < 1e-7
                    assert abs(float(expected["stress"]) - observed["stressed_net_pips"]) < 1e-7
            known = [r for r in expected_obs if r["net"] is not None]
            metrics = pair[
                "corrected_selection" if part == "selection" else "corrected_later_diagnostic"
            ]
            assert len(known) == metrics["resolved"]
            assert len(expected_obs) - len(known) == metrics["unresolved"]
            assert abs(float(sum(r["net"] for r in known)) - metrics["sum_net_pips"]) < 1e-7
            if part == "selection":
                independently_qualified = (
                    len(known) >= 30
                    and len(known) == len(expected_obs)
                    and sum(r["net"] for r in known) > 0
                    and sum(r["stress"] for r in known) > 0
                )
                assert independently_qualified == policy["selection_qualified"]
            else:
                recorded_decisions = json.loads(
                    (comparison / f"{symbol}-later-diagnostic-decisions.json").read_text()
                )
                assert len(recorded_decisions) == len(expected_decisions)
                for recorded, expected in zip(recorded_decisions, expected_decisions, strict=True):
                    assert recorded["at"] == expected["at"]
                    assert abs(recorded["movement_pips"] - expected["gross"]) < 1e-8
                    assert abs(recorded["cost"]["total_pips"] - expected["cost"]) < 1e-8
                    assert abs(recorded["long_net_pips"] - expected["long_net"]) < 1e-8
                    assert abs(recorded["short_net_pips"] - expected["short_net"]) < 1e-8
                effective = json.loads(
                    (comparison / f"{symbol}-later-effective-observations.json").read_text()
                )
                if independently_qualified:
                    assert effective == json.loads(
                        (comparison / f"{symbol}-later-diagnostic-observations.json").read_text()
                    )
                else:
                    assert effective == []
                    effective_decisions = json.loads(
                        (comparison / f"{symbol}-later-effective-decisions.json").read_text()
                    )
                    assert [d["at"] for d in effective_decisions] == [r["at"] for r in rows]
                    assert all(
                        d["action"] == "WAIT" and d["reason"] == "NO_QUALIFIED_SELECTION"
                        for d in effective_decisions
                    )
                    assert pair["effective_later"]["selected"] == 0
                    assert pair["effective_later"]["sum_net_pips"] == 0
        db.close()
        assert sha(source) == plan["symbols"][symbol]
        verified.append(
            dict(
                symbol=symbol,
                raw_fitting_endpoints=len(spreads),
                exit_spread_allowance_pips=str(allowance),
                independent_decisions=total_decisions,
                raw_outcomes_resolved=total_resolved,
                raw_outcomes_missing=total_unresolved,
                effective_policy="CANDIDATE" if independently_qualified else "WAIT",
                source_unchanged=True,
                risk_limits_unchanged=True,
            )
        )
    save(
        output,
        dict(
            schema="movement-cost-verification/1",
            comparison_sha256=sha(comparison / "result.json"),
            verifier_sha256=sha(__file__),
            checks=verified,
            scope="Raw tick costs/outcomes and scalar admission; shared frozen features",
            trading_enabled=False,
        ),
    )
    print(json.dumps(verified), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["prepare", "verify"])
    p.add_argument("--base", type=Path)
    p.add_argument("--history", type=Path)
    p.add_argument("--comparison", type=Path, required=True)
    p.add_argument("--original-plan", type=Path, required=True)
    p.add_argument("--revision-plan", type=Path)
    p.add_argument("--output", type=Path)
    a = p.parse_args()
    if a.mode == "prepare":
        prepare(a.base, a.comparison, a.original_plan)
    else:
        check(a.history, a.comparison, a.original_plan, a.revision_plan, a.output)

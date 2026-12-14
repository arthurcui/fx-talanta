"""Preregistered research loop: development screen, then one validation look.

    python -m fx_talanta.research.loop --registration <dir> --data <folder> --batch R-02 \
        --stage development
    python -m fx_talanta.research.loop ... --batch R-02 --stage validation

The first run writes ``batches/<batch>/preregistration.json`` (candidate hashes,
engine hash, costs, criteria) before any result exists. Later runs refuse to proceed
if any frozen input changed (the engine hash covers the screener, candidates and
macro modules, so an engine change also retires earlier batches; their commit
reproduces them). Validation screens only candidate/pair results that
passed development, and runs once per batch. The holdout is not touched here: it
needs a separate, single, logged ``HoldoutAccess`` per frozen finalist.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from fx_talanta.research import candidates as cand
from fx_talanta.research import carry, m1, macro, macro_calendar, policy_rates_bis, screener

SCHEMA = "fx-talanta-research-batch/1"
WARMUP_DAYS = 60
CRITERIA = {
    "development": "screener.verdict: >=100 trades, base mean net R 95% CI lower bound > 0, "
    "stress mean net R > 0",
    "validation": "replication on development passes only: >=30 trades, base mean net R > 0, "
    "stress mean net R > 0",
    "multiple_testing": "every candidate x pair is one test; all are reported, including "
    "failures; validation is the independent check, the holdout stays sealed",
}
VALIDATION_MIN_TRADES = 30

# Batch name -> (candidates, dated financing per cost scenario or None for fixed swap).
BATCHES = {
    "R-01": (cand.BATCH_R01, None),
    "R-02": (cand.BATCH_R02, macro.FINANCING),
    "R-03": (cand.BATCH_R03, macro.FINANCING),
    "R-04": (cand.BATCH_R04, macro.FINANCING),
    # Gold session split on an XAUUSD-only registration; fixed swap (never charged,
    # every window closes before the rollover).
    "R-06": (cand.BATCH_R06, None),
    # The same frozen candidates re-tested on the 2006-2017 registration (run these
    # batch names only against that registration).
    "R-01E": (cand.BATCH_R01, None),
    "R-03E": (cand.BATCH_R03, macro.FINANCING),
}
# Monthly carry rotation batches (``carry`` module); they run their own simulator.
CARRY_BATCHES = {"R-05": carry.BATCH_R05}
# Longer warm-up where indicators need it (R-03: 60-day lookbacks on D1 bars; R-05:
# a 252-day volatility median over 20-day windows).
WARMUP_BY_BATCH = {"R-03": 150, "R-03E": 150, "R-05": 400}
NOTES = {
    "R-06": "XAUUSD only (owner trades EUR/USD, USD/JPY and gold); Dukascopy M1 quotes; "
    "2026 excluded from the registration because 2026 commentary suggested the idea",
    "R-01E": "R-01 candidates unchanged (same hashes), re-tested on 2006-2017 history that "
    "none of them has seen; broker M1 with spreads modeled from the 2022-10 to 2025-07 profile",
    "R-03E": "R-03 candidates unchanged (same hashes), re-tested on 2006-2017 history that "
    "none of them has seen; broker M1 with spreads modeled from the 2022-10 to 2025-07 profile",
}


def engine_sha256():
    digest = hashlib.sha256()
    for module in (m1, screener, cand, macro, macro_calendar, carry, policy_rates_bis):
        digest.update(Path(module.__file__).read_bytes())
    digest.update(Path(__file__).read_bytes())
    return digest.hexdigest()


def preregistration(reg, batch, items, financing=None):
    body = {
        "schema": SCHEMA,
        "batch": batch,
        "author": "claude-opus-5-5 (Claude Code session); not R1 authenticated generation",
        "dataset_id": reg.dataset_id,
        "periods": reg.body["periods"],
        "engine_sha256": engine_sha256(),
        "candidates": [
            {"id": c.id, "hypothesis": c.hypothesis, "params": c.params, "sha256": c.freeze()}
            for c in items
        ],
        "symbols": sorted(reg.body["symbols"]),
        "tests": len(items) * len(reg.body["symbols"]),
        "costs": {
            s: {"base": asdict(screener.BASE[s]), "stress": asdict(screener.STRESS[s])}
            for s in sorted(reg.body["symbols"])
        },
        "criteria": CRITERIA,
        "warmup_days": WARMUP_BY_BATCH.get(batch, WARMUP_DAYS),
        "holdout": "sealed; not part of this batch run",
    }
    if batch in NOTES:
        body["note"] = NOTES[batch]
    if financing is not None:
        body["financing"] = {name: asdict(model) for name, model in sorted(financing.items())}
        body["financing_note"] = "dated financing replaces the fixed swap in costs"
    return body


def carry_preregistration(reg, batch, items):
    missing = [s for s in carry.SYMBOLS if s not in reg.body["symbols"]]
    if missing:
        raise SystemExit(
            f"{batch} needs a registration with {list(carry.SYMBOLS)}; missing {missing}"
        )
    return {
        "schema": SCHEMA,
        "batch": batch,
        "kind": "monthly carry rotation (carry.simulate)",
        "author": "claude-opus-5-5 (Claude Code session); not R1 authenticated generation",
        "dataset_id": reg.dataset_id,
        "periods": reg.body["periods"],
        "engine_sha256": engine_sha256(),
        "candidates": [
            {"id": c.id, "hypothesis": c.hypothesis, "params": c.params, "sha256": c.freeze()}
            for c in items
        ],
        "symbols": sorted(reg.body["symbols"]),
        "tests": len(items),
        "costs": {c.name: asdict(c) for c in carry.COSTS},
        "criteria": carry.CRITERIA,
        "warmup_days": WARMUP_BY_BATCH.get(batch, WARMUP_DAYS),
        "rebalance": f"first weekday of each month, {carry.REBALANCE_HOUR:02d}:00 UTC",
        "rates": "USD/EUR/JPY: macro_calendar; GBP/AUD/NZD/CAD/CHF: policy_rates_bis (BIS daily)",
        "holdout": "sealed; not part of this batch run",
    }


def preregister(reg, folder, batch, items, financing=None):
    if batch in CARRY_BATCHES:
        body = carry_preregistration(reg, batch, items)
    else:
        body = preregistration(reg, batch, items, financing)
    path = folder / "preregistration.json"
    if path.exists():
        if json.loads(path.read_text()) != body:
            raise SystemExit(
                f"{path} differs from the current candidates, engine or costs; "
                "a changed batch needs a new batch name"
            )
        return body
    folder.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body, indent=2, sort_keys=True) + "\n")
    return body


def screen(reg, period, candidate, symbol, financing=None, warmup_days=WARMUP_DAYS):
    series, start, _ = reg.series(symbol, period, warmup_days=warmup_days)
    signals = candidate.signals(series)
    out = {}
    for costs in (screener.BASE[symbol], screener.STRESS[symbol]):
        model = None if financing is None else financing[costs.name]
        result = screener.simulate(series, signals, costs, trade_from=start, financing=model)
        out[costs.name] = screener.report(result)
    return out


def validation_verdict(base, stress):
    if base["trades"] < VALIDATION_MIN_TRADES:
        return "INSUFFICIENT_TRADES"
    if base["mean_net_r"] > 0 and stress["mean_net_r"] > 0:
        return "REPLICATED"
    return "NOT_REPLICATED"


def carry_screen(reg, stage, candidate, warmup_days):
    series = {}
    for symbol in carry.SYMBOLS:
        series[symbol], start, end = reg.series(symbol, stage, warmup_days=warmup_days)
    market = carry.Market(series)
    return {
        costs.name: carry.report(carry.simulate(market, candidate, costs, start, end), costs)
        for costs in carry.COSTS
    }


def run(reg, batch, stage, items=None, financing=None):
    if items is None:
        if batch in CARRY_BATCHES:
            items = CARRY_BATCHES[batch]
        else:
            items, financing = BATCHES[batch]
    folder = Path(reg.folder) / "batches" / batch
    prereg = preregister(reg, folder, batch, items, financing)
    target = folder / f"{stage}.json"
    by_id = {c.id: c for c in items}
    carry_batch = batch in CARRY_BATCHES
    if stage == "development":
        if carry_batch:
            todo = [(c.id, "PORTFOLIO") for c in items]
        else:
            todo = [(c.id, s) for c in items for s in prereg["symbols"]]
    else:
        if target.exists():
            raise SystemExit(f"{target} exists; validation is looked at once per batch")
        dev_path = folder / "development.json"
        if not dev_path.exists():
            raise SystemExit("run the development stage first")
        dev = json.loads(dev_path.read_text())
        todo = [
            (r["candidate"], r["symbol"]) for r in dev["results"] if r["verdict"] == "SCREEN_PASS"
        ]
    results = []
    for cid, symbol in todo:
        if carry_batch:
            reports = carry_screen(reg, stage, by_id[cid], prereg["warmup_days"])
            base, stress = reports["base"]["metrics"], reports["stress"]["metrics"]
            verdict = carry.verdict(stage, base, stress)
            results.append(
                {"candidate": cid, "symbol": symbol, "verdict": verdict, "reports": reports}
            )
            continue
        reports = screen(reg, stage, by_id[cid], symbol, financing, prereg["warmup_days"])
        base, stress = reports["base"]["metrics"], reports["stress"]["metrics"]
        if stage == "development":
            verdict = screener.verdict(base, stress)
        else:
            verdict = validation_verdict(base, stress)
        results.append({"candidate": cid, "symbol": symbol, "verdict": verdict, "reports": reports})
    body = {
        "schema": SCHEMA,
        "batch": batch,
        "stage": stage,
        "preregistration_sha256": hashlib.sha256(
            (folder / "preregistration.json").read_bytes()
        ).hexdigest(),
        "results": results,
    }
    target.write_text(json.dumps(body, indent=2) + "\n")
    return body, target


def summary_line(result):
    if result["symbol"] == "PORTFOLIO":
        parts = []
        for name in ("base", "stress"):
            m = result["reports"][name]["metrics"]
            if not m["holds"]:
                parts.append(f"{name}: no holds")
                continue
            lo, hi = m["mean_monthly_net_ci95"]
            annual = 100 * (m["annualized_return"] or 0)
            parts.append(
                f"{name}: n={m['holds']} monthly net={100 * m['mean_monthly_net']:+.2f}% "
                f"[{100 * lo:+.2f}%,{100 * hi:+.2f}%] annual={annual:+.1f}%"
            )
        return f"{result['candidate']} {result['verdict']:<19} " + "; ".join(parts)
    lines = []
    for name in ("base", "stress"):
        m = result["reports"][name]["metrics"]
        if not m["trades"]:
            lines.append(f"{name}: no trades")
            continue
        lo, hi = m["mean_net_r_ci95"]
        lines.append(f"{name}: n={m['trades']} net={m['mean_net_r']:+.3f} [{lo:+.3f},{hi:+.3f}]")
    return f"{result['candidate']} {result['symbol']} {result['verdict']:<19} " + "; ".join(lines)


def main(argv=None):
    import argparse

    from fx_talanta.research import registry

    p = argparse.ArgumentParser(description="Run a preregistered research batch stage")
    p.add_argument("--registration", required=True)
    p.add_argument("--data", required=True)
    p.add_argument("--batch", choices=sorted({*BATCHES, *CARRY_BATCHES}), required=True)
    p.add_argument(
        "--stage",
        choices=("preregister", "development", "validation"),
        required=True,
        help="preregister writes preregistration.json only, so it can be committed first",
    )
    args = p.parse_args(argv)
    reg = registry.Registered(args.registration, args.data)
    if args.stage == "preregister":
        if args.batch in CARRY_BATCHES:
            items, financing = CARRY_BATCHES[args.batch], None
        else:
            items, financing = BATCHES[args.batch]
        folder = Path(reg.folder) / "batches" / args.batch
        body = preregister(reg, folder, args.batch, items, financing)
        print(
            f"Preregistered {args.batch}: engine {body['engine_sha256'][:12]}, "
            f"{body['tests']} tests -> {folder / 'preregistration.json'}"
        )
        return
    body, target = run(reg, args.batch, args.stage)
    if not body["results"]:
        print("Nothing to screen at this stage (no development passes).")
    for result in body["results"]:
        print(summary_line(result))
    print(f"Written {target}")


if __name__ == "__main__":
    main()

"""Post-hoc robustness diagnostics for R-02 candidate C09 on EURUSD.

    python -m tools.research.robustness_c09 --registration <dir> --data <folder>

Uses development and validation only; never the holdout. These runs are diagnostics
of one frozen candidate, not new candidates: nothing here may be promoted, and any
variant worth pursuing must be preregistered in a new batch.

Checks: parameter neighbourhood, entry-day shift, benchmarks that remove one
ingredient (carry only, trend only, always short, trend against carry), harsher
slippage, and dependence on the best trades.
"""

from __future__ import annotations

import argparse
import itertools
import json
from dataclasses import replace
from math import ceil
from pathlib import Path

from fx_talanta.research import candidates as cand
from fx_talanta.research import macro, registry, screener
from fx_talanta.research.loop import WARMUP_DAYS

SYMBOL = "EURUSD"
DAY = cand.DAY


def weekly(daily, symbol, *, min_diff=1.0, lookback=20, stop_atr=3.0, weekday=1, mode="c09"):
    """C09-style weekly signals. ``weekday`` is the UTC weekday of availability (1=Tue)."""
    at, high, low, close = daily
    atr = cand._wilder_atr(high, low, close, 20)
    out = []
    for i in range(len(close)):
        moment = cand._utc(at[i])
        if moment.weekday() != weekday or moment.hour != 0 or atr[i] is None or i < lookback:
            continue
        diff = macro.differential(symbol, at[i])
        trend = close[i] - close[i - lookback]
        carry_side = 1 if diff > 0 else -1
        trend_side = 1 if trend > 0 else -1 if trend < 0 else 0
        if mode == "c09":
            ok, side = abs(diff) >= min_diff and diff * trend > 0, carry_side
        elif mode == "carry_only":
            ok, side = abs(diff) >= min_diff, carry_side
        elif mode == "trend_only":
            ok, side = trend_side != 0, trend_side
        elif mode == "trend_against_carry":
            ok, side = abs(diff) >= min_diff and diff * trend < 0, carry_side
        elif mode == "always_short":
            ok, side = True, -1
        else:
            raise ValueError(mode)
        if not ok:
            continue
        # Friday 20 UTC of the same week (as C09) for Tuesday availability; otherwise
        # the same 3 days 20 hours holding window.
        exit_at = at[i] + 3 * DAY + 20 * 3600
        out.append(
            screener.Signal(
                available_at=at[i],
                side=side,
                stop_points=ceil(stop_atr * atr[i]),
                target_points=None,
                exit_at=exit_at,
                expires_at=at[i] + 60,
                reference_bid=close[i],
                tag="C09x",
            )
        )
    return out


def evaluate(series, start, signals, costs, financing):
    screen = screener.simulate(series, signals, costs, trade_from=start, financing=financing)
    trades = screen.trades
    m = screener.metrics(trades)
    out = {"trades": m["trades"]}
    if trades:
        net_points = [t.net_r * t.stop_points for t in trades]
        best = sorted(t.net_r for t in trades)
        trimmed = best[:-5] if len(best) > 5 else []
        out.update(
            mean_net_r=round(m["mean_net_r"], 4),
            ci95=[round(x, 4) for x in m["mean_net_r_ci95"]],
            mean_net_pips=round(sum(net_points) / len(trades) / 10, 2),
            mean_net_r_without_best5=round(sum(trimmed) / len(trimmed), 4) if trimmed else None,
            by_year={y: v["net_r"] for y, v in m["by_year"].items()},
        )
    return out


def run(reg):
    base_costs, stress_costs = screener.BASE[SYMBOL], screener.STRESS[SYMBOL]
    harsh = replace(base_costs, name="harsh_slip", slippage_points_per_side=10)
    fin = macro.FINANCING
    report = {
        "candidate": "C09",
        "symbol": SYMBOL,
        "sha256": cand.BATCH_R02[3].freeze(),
        "note": "post-hoc diagnostics; development and validation only; not candidates",
        "periods": {},
    }
    for period in ("development", "validation"):
        series, start, _ = reg.series(SYMBOL, period, warmup_days=WARMUP_DAYS)
        daily = cand._daily(series)
        baseline = weekly(daily, SYMBOL)
        assert baseline == [replace(s, tag="C09x") for s in cand.c09_carry_with_trend(series)], (
            "diagnostic generator must reproduce C09 exactly"
        )
        rows = {}

        def add(
            name, signals, costs=base_costs, financing=fin["base"], rows=rows, data=(series, start)
        ):
            rows[name] = evaluate(*data, signals, costs, financing)

        add("baseline", baseline)
        add("baseline_stress", baseline, stress_costs, fin["stress"])
        add("baseline_slip_1pip", baseline, harsh)
        for mode in ("carry_only", "trend_only", "trend_against_carry", "always_short"):
            add(f"benchmark_{mode}", weekly(daily, SYMBOL, mode=mode))
        for weekday, label in ((2, "wed"), (3, "thu"), (4, "fri")):
            add(f"entry_{label}", weekly(daily, SYMBOL, weekday=weekday))
        grid = {}
        for min_diff, lookback, stop_atr in itertools.product(
            (0.5, 1.0, 1.5, 2.0), (10, 20, 40, 60), (2.0, 3.0, 4.0)
        ):
            sig = weekly(daily, SYMBOL, min_diff=min_diff, lookback=lookback, stop_atr=stop_atr)
            grid[f"d{min_diff}_l{lookback}_s{stop_atr}"] = evaluate(
                series, start, sig, base_costs, fin["base"]
            )
        means = sorted(v["mean_net_r"] for v in grid.values() if v["trades"])
        rows["grid_summary"] = {
            "variants": len(grid),
            "positive": sum(m > 0 for m in means),
            "ci_lower_above_zero": sum(
                v["trades"] >= 30 and v["ci95"][0] > 0 for v in grid.values() if v["trades"]
            ),
            "min": means[0],
            "median": means[len(means) // 2],
            "max": means[-1],
        }
        rows["grid"] = grid
        report["periods"][period] = rows
    return report


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--registration", required=True)
    p.add_argument("--data", required=True)
    args = p.parse_args(argv)
    reg = registry.Registered(args.registration, args.data)
    report = run(reg)
    target = Path(args.registration) / "batches" / "R-02" / "robustness-C09-EURUSD.json"
    target.write_text(json.dumps(report, indent=2) + "\n")
    for period, rows in report["periods"].items():
        print(f"== {period}")
        for name, row in rows.items():
            if name == "grid":
                continue
            print(f"{name:32} {json.dumps({k: v for k, v in row.items() if k != 'by_year'})}")
    print(f"Written {target}")


if __name__ == "__main__":
    main()

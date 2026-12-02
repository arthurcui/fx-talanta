"""Mid-price drift of batch R-04 trades (diagnostic, development only).

    python -m tools.research.mid_drift_r04 --registration <dir> --data <folder>

Replays each R-04 candidate's preregistered trades and measures the move between
the entry and exit minute-open mid prices, in R. Comparing it with the spread and
slippage paid separates "no effect" from "an effect smaller than costs". These are
not candidates and cannot be promoted; they read development only.
"""

from __future__ import annotations

import argparse
import math

from fx_talanta.research import loop, registry, screener
from fx_talanta.research.m1 import bisect


def mid_drift(series, trades):
    m = series.minute

    def mid(j):
        return (series.bid_open[j] + series.ask_open[j]) / 2

    drifts, costs = [], []
    for t in trades:
        i, k = bisect(m, t.entry_at), bisect(m, t.exit_at)
        drifts.append(t.side * (mid(k) - mid(i)) / t.stop_points)
        costs.append(drifts[-1] - t.gross_r)
    n = len(drifts)
    mean = sum(drifts) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in drifts) / (n - 1))
    return {"trades": n, "mid_r": mean, "t": mean / (sd / math.sqrt(n)), "cost_r": sum(costs) / n}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--registration", required=True)
    p.add_argument("--data", required=True)
    args = p.parse_args(argv)
    reg = registry.Registered(args.registration, args.data)
    items, financing = loop.BATCHES["R-04"]
    for symbol in sorted(reg.body["symbols"]):
        series, start, _ = reg.series(symbol, "development", warmup_days=loop.WARMUP_DAYS)
        for c in items:
            result = screener.simulate(
                series,
                c.signals(series),
                screener.BASE[symbol],
                trade_from=start,
                financing=financing["base"],
            )
            d = mid_drift(series, result.trades)
            print(
                f"{c.id} {symbol} n={d['trades']} mid {d['mid_r']:+.4f}R (t {d['t']:+.2f}) "
                f"spread+slip {d['cost_r']:.4f}R"
            )


if __name__ == "__main__":
    main()

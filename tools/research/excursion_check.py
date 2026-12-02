"""Do the batch entries have an edge that better exits could capture? (diagnostic)

    python -m tools.research.excursion_check --registration <dir> --data <folder>

For every trade each frozen candidate (R-01 to R-04) actually takes on development
data, the mid price is followed from the entry minute to the signal's own time exit.
The same path is scored for the candidate's side and for the opposite side, so the
"random entry" baseline sits at the same times, in the same volatility, and differs
only in direction:

- excursion edge: max favourable minus max adverse move, in R (initial stop distance);
  the opposite side scores exactly minus this, so 0 means direction carries nothing;
- first-touch edge: P(+kR before -1R) for the chosen side minus the average of both
  sides, for k = 1, 2, 3 (ties within a minute count as the stop, for both sides).

If entries have no directional information, every edge is 0 within noise and no
exit rule can turn them into profit. A clearly positive edge means profit was left
on the table by the exits. Post-hoc, development only, no costs; nothing here is a
candidate or can be promoted.
"""

from __future__ import annotations

import argparse
import math

from fx_talanta.research import candidates as cand
from fx_talanta.research import loop, registry, screener
from fx_talanta.research.m1 import bisect

TARGETS = (1, 2, 3)


def path_scores(series, j, end, side, stop):
    """Excursion edge (R) and first-touch wins per target for ``side`` and ``-side``."""
    entry2 = series.bid_open[j] + series.ask_open[j]  # 2 x mid, integer
    up = down = 0
    first_up = dict.fromkeys(TARGETS)  # minute index where up >= k * stop
    first_down = dict.fromkeys(TARGETS)
    up_stop = down_stop = None  # minute index where the move reaches 1R
    for k in range(j, end):
        u = series.bid_high[k] + series.ask_high[k] - entry2
        d = entry2 - series.bid_low[k] - series.ask_low[k]
        up, down = max(up, u), max(down, d)
        for t in TARGETS:
            if first_up[t] is None and up >= 2 * t * stop:
                first_up[t] = k
            if first_down[t] is None and down >= 2 * t * stop:
                first_down[t] = k
        if up_stop is None and up >= 2 * stop:
            up_stop = k
        if down_stop is None and down >= 2 * stop:
            down_stop = k
    edge = side * (up - down) / (2 * stop)

    def wins(fav_first, adv_stop):
        return {
            t: fav_first[t] is not None and (adv_stop is None or fav_first[t] < adv_stop)
            for t in TARGETS
        }

    long_wins, short_wins = wins(first_up, down_stop), wins(first_down, up_stop)
    own, other = (long_wins, short_wins) if side > 0 else (short_wins, long_wins)
    return edge, own, other


def mean_ci(values):
    n = len(values)
    mean = sum(values) / n
    var = sum((x - mean) ** 2 for x in values) / (n - 1) if n > 1 else 0.0
    half = 1.96 * math.sqrt(var / n)
    return mean, mean - half, mean + half


def check(series, signals, start, symbol, financing):
    result = screener.simulate(
        series, signals, screener.BASE[symbol], trade_from=start, financing=financing
    )
    by_time = {s.available_at: s for s in signals}
    m = series.minute
    edges, touch = [], {t: [] for t in TARGETS}
    for trade in result.trades:
        signal = by_time[trade.signal_at]
        j = bisect(m, trade.entry_at)
        end = bisect(m, signal.exit_at)
        edge, own, other = path_scores(series, j, end, trade.side, trade.stop_points)
        edges.append(edge)
        for t in TARGETS:
            touch[t].append((own[t] - other[t]) / 2)  # chosen side minus same-time baseline
    return edges, touch


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--registration", required=True)
    p.add_argument("--data", required=True)
    args = p.parse_args(argv)
    reg = registry.Registered(args.registration, args.data)
    batches = (("R-01", cand.BATCH_R01), ("R-02", cand.BATCH_R02), ("R-03", cand.BATCH_R03))
    batches += (("R-04", cand.BATCH_R04),)
    pooled_edges, pooled_touch = [], {t: [] for t in TARGETS}
    print("test            n   excursion edge R [95%]      P(+1R first) edge  P(+2R)  P(+3R)")
    for name, items in batches:
        _, financing = loop.BATCHES[name]
        model = None if financing is None else financing["base"]
        warmup = loop.WARMUP_BY_BATCH.get(name, loop.WARMUP_DAYS)
        for symbol in sorted(reg.body["symbols"]):
            series, start, _ = reg.series(symbol, "development", warmup_days=warmup)
            for c in items:
                edges, touch = check(series, c.signals(series), start, symbol, model)
                if len(edges) < 2:
                    print(f"{c.id} {symbol}  n={len(edges)} (too few)")
                    continue
                pooled_edges += edges
                for t in TARGETS:
                    pooled_touch[t] += touch[t]
                e, lo, hi = mean_ci(edges)
                t1, t2, t3 = (mean_ci(touch[t])[0] for t in TARGETS)
                print(
                    f"{c.id} {symbol} {len(edges):5d}  {e:+.3f} [{lo:+.3f},{hi:+.3f}]"
                    f"      {t1:+.3f}           {t2:+.3f}  {t3:+.3f}"
                )
    e, lo, hi = mean_ci(pooled_edges)
    print(f"\nPooled trades: n={len(pooled_edges)}  excursion edge {e:+.4f}R [{lo:+.4f},{hi:+.4f}]")
    for t in TARGETS:
        m, lo, hi = mean_ci(pooled_touch[t])
        print(f"  P(+{t}R before -1R) minus same-time baseline: {m:+.4f} [{lo:+.4f},{hi:+.4f}]")
    print("(pooled trades overlap across candidates; read the pooled interval as approximate)")


if __name__ == "__main__":
    main()

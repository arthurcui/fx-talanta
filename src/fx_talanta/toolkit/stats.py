"""Is the trading working? The same test the research batches used, applied to the
journal: mean result in R with a 95% bootstrap interval, judged only with enough trades.
"""

import math
import random

MINIMUM_TRADES = 30


def _summary(rs, *, seed=20261210, resamples=4000):
    n = len(rs)
    mean = sum(rs) / n
    out = {
        "trades": n,
        "win_rate": sum(r > 0 for r in rs) / n,
        "mean_r": mean,
        "total_r": sum(rs),
        "avg_win_r": _mean([r for r in rs if r > 0]),
        "avg_loss_r": _mean([r for r in rs if r <= 0]),
        "ci95": None,
        "t_stat": None,
    }
    if n > 1:
        var = sum((r - mean) ** 2 for r in rs) / (n - 1)
        if var > 0:
            out["t_stat"] = mean / math.sqrt(var / n)
        rng = random.Random(seed)
        means = sorted(sum(rng.choice(rs) for _ in range(n)) / n for _ in range(resamples))
        out["ci95"] = (means[int(0.025 * resamples)], means[int(0.975 * resamples) - 1])
    return out


def _mean(values):
    return sum(values) / len(values) if values else None


def verdict(summary):
    n, ci = summary["trades"], summary["ci95"]
    if n < MINIMUM_TRADES:
        return f"too few trades to judge ({n} of at least {MINIMUM_TRADES}); keep logging"
    if ci[0] > 0:
        return "profitable so far, and the 95% interval is above zero: unlikely to be luck"
    if ci[1] < 0:
        return "losing, and the 95% interval is below zero: unlikely to be bad luck"
    return "can't tell from luck yet: the 95% interval includes zero"


def report(trades):
    closed = [t for t in trades if not t.is_open]
    if not closed:
        return {"overall": None, "groups": {}, "estimated": 0}
    groups = {}
    for t in closed:
        for key in (f"pair {t.pair}", f"setup {t.setup or '(none)'}"):
            groups.setdefault(key, []).append(float(t.r))
    return {
        "overall": _summary([float(t.r) for t in closed]),
        "groups": {k: _summary(v) for k, v in sorted(groups.items())},
        "estimated": sum(t.pnl_source == "prices" for t in closed),
    }


def lines(rep):
    if rep["overall"] is None:
        return ["no closed trades yet"]
    s = rep["overall"]
    out = [_line("all trades", s), f"  verdict: {verdict(s)}"]
    if rep["estimated"]:
        out.append(
            f"  note: {rep['estimated']} result(s) estimated from prices, without swap; "
            "enter the broker's profit with --pnl for exact numbers"
        )
    for key, g in rep["groups"].items():
        out.append(_line(key, g))
    return out


def _line(label, s):
    text = (
        f"{label}: {s['trades']} trades, win {s['win_rate']:.0%}, "
        f"mean {s['mean_r']:+.2f}R, total {s['total_r']:+.1f}R"
    )
    if s["ci95"]:
        text += f", 95% interval [{s['ci95'][0]:+.2f}, {s['ci95'][1]:+.2f}]"
    return text

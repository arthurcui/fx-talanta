"""B01-research/1 signals for the M1 screener.

Re-expresses ``baseline.evaluate`` incrementally over resampled BID bars with the
same Decimal operations (precision 34), so signals match the reference kernel
exactly while scaling to multi-year history. B01 remains REJECT_FOR_PROMOTION;
this port exists to calibrate the screener against the reference replay.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import ROUND_CEILING, Decimal, localcontext

from fx_talanta.research.baseline import VERSION
from fx_talanta.research.m1 import resample
from fx_talanta.research.screener import Signal

H1_MIN, M15_MIN = 200, 21
FAST, SLOW, ATR_N = 50, 200, 14


class _Ema:
    """Equal to baseline.ema over the full prefix: SMA seed, then recursion."""

    def __init__(self, period):
        self.period = period
        self.seed = []
        self.value = None
        self.alpha = Decimal(2) / Decimal(period + 1)

    def add(self, x):
        if self.value is None:
            self.seed.append(x)
            if len(self.seed) == self.period:
                self.value = sum(self.seed) / Decimal(self.period)
        else:
            self.value += self.alpha * (x - self.value)


class _Atr:
    def __init__(self):
        self.seed = []
        self.value = None

    def add(self, true_range):
        if self.value is None:
            self.seed.append(true_range)
            if len(self.seed) == ATR_N:
                self.value = sum(self.seed) / Decimal(ATR_N)
        else:
            self.value = (self.value * Decimal(13) + true_range) / Decimal(14)


def signals(series):
    """All B01 candidates; the simulator applies one-position and entry rules."""
    scale = Decimal(series.scale)
    m15, h1 = resample(series, 15), resample(series, 60)
    out = []
    with localcontext() as context:
        context.prec = 34
        price = [Decimal(v) / scale for v in m15.close]
        highs = [Decimal(v) / scale for v in m15.high]
        lows = [Decimal(v) / scale for v in m15.low]
        fast, slow, atr = _Ema(FAST), _Ema(SLOW), _Atr()
        h1_seen, h1_last_close = 0, None
        for i in range(len(m15)):
            at = m15.close_at[i]
            while h1_seen < len(h1) and h1.close_at[h1_seen] <= at:
                close = Decimal(h1.close[h1_seen]) / scale
                fast.add(close)
                slow.add(close)
                h1_last_close = h1.close_at[h1_seen]
                h1_seen += 1
            if i:
                atr.add(
                    max(
                        highs[i] - lows[i],
                        abs(highs[i] - price[i - 1]),
                        abs(lows[i] - price[i - 1]),
                    )
                )
            moment = datetime.fromtimestamp(at, UTC)
            day_end = int(moment.replace(hour=23, minute=45).timestamp())
            if moment.weekday() >= 5 or at >= day_end:
                continue
            if h1_seen < H1_MIN or i + 1 < M15_MIN:
                continue
            if at - h1_last_close >= 3600:
                continue
            preceding = range(i - 20, i)
            if fast.value > slow.value and price[i] > max(highs[k] for k in preceding):
                side = 1
            elif fast.value < slow.value and price[i] < min(lows[k] for k in preceding):
                side = -1
            else:
                continue
            distance = (atr.value * Decimal("1.5") * scale).to_integral_value(
                rounding=ROUND_CEILING
            )
            if distance <= 0:
                continue
            stop_points = int(distance)
            out.append(
                Signal(
                    available_at=at,
                    side=side,
                    stop_points=stop_points,
                    target_points=2 * stop_points,
                    exit_at=min(at + 16 * 900, day_end),
                    expires_at=at + 60,
                    reference_bid=m15.close[i],
                    tag=VERSION,
                )
            )
    return out


def engine_sha256():
    import hashlib
    from pathlib import Path

    from fx_talanta.research import m1, screener

    digest = hashlib.sha256()
    for module in (m1, screener):
        digest.update(Path(module.__file__).read_bytes())
    digest.update(Path(__file__).read_bytes())
    return digest.hexdigest()


def screen(reg, period, *, warmup_days=30):
    """Screen B01 on one registered period under base and stress cost scenarios."""
    from fx_talanta.research import screener

    out = {
        "schema": "fx-talanta-b01-screen/1",
        "strategy": VERSION,
        "strategy_status": "REJECT_FOR_PROMOTION (calibration run only)",
        "dataset_id": reg.dataset_id,
        "period": period,
        "window": reg.body["periods"][period],
        "engine_sha256": engine_sha256(),
        "symbols": {},
    }
    for symbol in sorted(reg.body["symbols"]):
        series, start, _ = reg.series(symbol, period, warmup_days=warmup_days)
        signals_ = signals(series)
        reports = {}
        for costs in (screener.BASE[symbol], screener.STRESS[symbol]):
            result = screener.simulate(series, signals_, costs, trade_from=start)
            reports[costs.name] = screener.report(result)
        reports["verdict"] = screener.verdict(
            reports["base"]["metrics"], reports["stress"]["metrics"]
        )
        out["symbols"][symbol] = reports
    return out


def main(argv=None):
    import argparse
    import json
    from pathlib import Path

    from fx_talanta.research import registry

    p = argparse.ArgumentParser(description="Screen B01 over a registered M1 period")
    p.add_argument("--registration", required=True)
    p.add_argument("--data", required=True)
    p.add_argument("--period", choices=("development", "validation"), default="development")
    args = p.parse_args(argv)
    reg = registry.Registered(args.registration, args.data)
    result = screen(reg, args.period)
    folder = Path(args.registration) / "screens"
    folder.mkdir(exist_ok=True)
    target = folder / f"b01-{args.period}.json"
    target.write_text(json.dumps(result, indent=2) + "\n")
    for symbol, item in result["symbols"].items():
        for name in ("base", "stress"):
            m = item[name]["metrics"]
            if not m["trades"]:
                print(f"{symbol} {name:6} trades=0")
                continue
            lo, hi = m["mean_net_r_ci95"]
            print(
                f"{symbol} {name:6} trades={m['trades']:5} "
                f"mean_net_r={m['mean_net_r']:+.3f} ci95=[{lo:+.3f},{hi:+.3f}] "
                f"maxdd={m['max_drawdown']:.3f}"
            )
        print(f"{symbol} verdict: {item['verdict']}")
    print(f"Written {target}")


if __name__ == "__main__":
    main()

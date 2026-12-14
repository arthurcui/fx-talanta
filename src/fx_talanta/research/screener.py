"""Fast M1 bid/ask screening backtester.

Purpose: reject weak strategy candidates quickly over many years of data. Only
survivors proceed to the slower tick/risk-governor replay (``replay.py``), which
remains the reference engine. Results are research screens, never trading
authority or qualification evidence.

Conventions
- Prices are integer points; a strategy emits ``Signal`` objects that become
  known at ``available_at`` (a completed bar close) and may only fill on a later
  M1 open, at ASK for buys and BID for sells, plus adverse slippage.
- ``intrabar="high_low"`` checks stops/targets against each minute's BID (long)
  or ASK (short) range; if both are touched in one minute the stop wins. Gaps fill
  at the worse open. ``intrabar="open_only"`` checks only minute opens and exists
  to compare decisions with the quote-driven reference replay.
- Results are in R (multiples of initial stop risk) after spread, slippage,
  commission and financing; equity compounds at a fixed risk fraction per trade.
"""

from __future__ import annotations

import math
import random
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta

from fx_talanta.research.m1 import SCALES, bisect

SCHEMA = "fx-talanta-screen/1"


@dataclass(frozen=True)
class Signal:
    available_at: int  # epoch seconds when the decision is known
    side: int  # +1 buy, -1 sell
    stop_points: int
    target_points: int | None
    exit_at: int  # time exit (epoch seconds); exit on the first minute open at/after it
    expires_at: int  # entry must occur strictly before this time
    reference_bid: int | None = None  # signal BID close, for the adverse-move guard
    tag: str = ""
    # Multi-day management (both optional; stop_points stays the initial risk, 1R).
    # trail_points alone: the stop trails the best favourable price by this distance.
    # ratchet_points: reaching the target is not an exit; the stop moves to
    # target - trail_points (default stop_points) and the target moves ratchet_points
    # further. Stops only tighten and take effect from the next minute.
    trail_points: int | None = None
    ratchet_points: int | None = None


@dataclass(frozen=True)
class Costs:
    name: str
    commission_usd_per_lot_side: float
    slippage_points_per_side: int
    swap_points_long: float  # cost per night held, positive = charge
    swap_points_short: float
    max_spread_points: int
    max_adverse_points: int | None = None
    basis: str = ""


# FOREX.com Canada Standard account (MT5): no commission, cost is in the spread
# (demo deals show $0 commission). Swap is a charge in points per night from the
# published rollover table of 2026-11-30, per 10K: EUR/USD long -1.06 / short
# +0.16, USD/JPY long +0.70 / short -1.49 (taken as USD; USD/JPY at 159.55).
# Rates move daily, so financing is a scenario, not history. Base ignores credits;
# stress charges 1.5x and turns today's credits into charges. Slippage is assumed.
BASE = {
    "EURUSD": Costs("base", 0.0, 1, 10.6, 0.0, 20, 50, "FOREX.com CA standard, 0.1 pip slip"),
    "USDJPY": Costs("base", 0.0, 1, 0.0, 23.8, 25, 50, "FOREX.com CA standard, 0.1 pip slip"),
    # Gold (R-06): vendor quotes plus $0.10/oz slippage a side. Swap per night is CMC
    # Canada's published 5.53%/yr long, 3.02%/yr short at $3,800/oz; R-06 windows close
    # before the rollover, so it is never charged. Max spread and adverse move $2.00.
    "XAUUSD": Costs("base", 0.0, 100, 576.0, 314.0, 2000, 2000, "vendor quotes, $0.10/oz slip"),
}
STRESS = {
    "EURUSD": Costs("stress", 0.0, 5, 15.9, 1.6, 20, 50, "1.5x swap, credits charged, 0.5 pip"),
    "USDJPY": Costs("stress", 0.0, 5, 11.2, 35.7, 25, 50, "1.5x swap, credits charged, 0.5 pip"),
    # $0.35/oz a side, so a round trip adds about $0.70 to the vendor spread: about the
    # FOREX.com CA gold spread seen in a thin hour ($0.90-1.13 on 2026-12-10).
    "XAUUSD": Costs("stress", 0.0, 350, 864.0, 471.0, 2000, 2000, "1.5x swap, $0.35/oz slip"),
}


@dataclass
class Trade:
    signal_at: int
    entry_at: int
    exit_at: int
    side: int
    entry: int
    exit: int
    stop: int
    target: int | None
    stop_points: int
    reason: str
    nights: int
    gross_r: float
    commission_r: float
    financing_r: float
    net_r: float
    tag: str = ""
    steps: int = 0  # ratchet steps taken (or trailing-stop moves)


@dataclass
class Screen:
    symbol: str
    costs: Costs
    intrabar: str
    trades: list = field(default_factory=list)
    skipped: dict = field(default_factory=dict)
    financing: object = None

    def skip(self, reason):
        self.skipped[reason] = self.skipped.get(reason, 0) + 1


def usd_per_point_per_lot(symbol, price_points):
    if symbol == "EURUSD":
        return 1.0  # 100,000 EUR x 0.00001 USD
    if symbol == "XAUUSD":
        return 0.1  # 100 oz x 0.001 USD
    return 100_000 / price_points  # 100 JPY per point, converted at USDJPY


def rollover_epochs(start, end):
    """New York 17:00 rollovers in [start, end) with weekday-based night counts."""
    day = datetime.fromtimestamp(start, UTC).date() - timedelta(days=1)
    stop = datetime.fromtimestamp(end, UTC).date() + timedelta(days=1)
    while day <= stop:
        utc_hour = 21 if _us_dst(datetime(day.year, day.month, day.day, 12, tzinfo=UTC)) else 22
        moment = int(datetime(day.year, day.month, day.day, utc_hour, tzinfo=UTC).timestamp())
        weekday = day.weekday()
        if start <= moment < end and weekday < 5:
            yield moment, 3 if weekday == 2 else 1
        day += timedelta(days=1)


def _us_dst(moment):
    """US daylight time; the pre-2007 rule (April to October) for earlier years."""
    year = moment.year
    if year >= 2007:
        start = datetime(year, 3, 8, 7, tzinfo=UTC)
        end = datetime(year, 11, 1, 6, tzinfo=UTC)
    else:
        start = datetime(year, 4, 1, 7, tzinfo=UTC)
        end = datetime(year, 10, 25, 6, tzinfo=UTC)
    start += timedelta((6 - start.weekday()) % 7)
    end += timedelta((6 - end.weekday()) % 7)
    return start <= moment < end


def simulate(series, signals, costs, *, intrabar="high_low", trade_from=None, financing=None):
    """Run signals over ``series`` with one position at a time.

    ``financing`` (optional) replaces the fixed swap in ``costs`` with a dated model:
    an object with ``points_per_night(symbol, side, at, price_points)``.
    """
    if intrabar not in {"high_low", "open_only"}:
        raise ValueError("intrabar must be high_low or open_only")
    m = series.minute
    screen = Screen(series.symbol, costs, intrabar, financing=financing)
    busy_until = -1
    slip = costs.slippage_points_per_side
    for signal in sorted(signals, key=lambda s: s.available_at):
        if trade_from is not None and signal.available_at < trade_from:
            screen.skip("WARMUP")
            continue
        if signal.available_at < busy_until:
            screen.skip("POSITION_OPEN")
            continue
        j = bisect(m, signal.available_at)
        entry_index = None
        while j < len(m) and m[j] < signal.expires_at:
            spread = series.ask_open[j] - series.bid_open[j]
            price = series.ask_open[j] if signal.side > 0 else series.bid_open[j]
            adverse = (
                signal.side * (price - signal.reference_bid)
                if signal.reference_bid is not None
                else 0
            )
            if spread <= costs.max_spread_points and (
                costs.max_adverse_points is None or adverse <= costs.max_adverse_points
            ):
                entry_index = j
                break
            j += 1
        if entry_index is None:
            screen.skip("NO_ENTRY_BEFORE_EXPIRY")
            continue
        trade = _manage(series, signal, entry_index, slip, intrabar)
        if trade is None:
            screen.skip("END_OF_DATA")
            continue
        busy_until = trade.exit_at + 1
        _charge(series.symbol, trade, costs, financing)
        screen.trades.append(trade)
    return screen


def _manage(series, signal, j, slip, intrabar):
    side = signal.side
    fill = (series.ask_open[j] if side > 0 else series.bid_open[j]) + side * slip
    # Stops are placed relative to the quoted fill price, as in the B01 replay.
    quoted = series.ask_open[j] if side > 0 else series.bid_open[j]
    stop = quoted - side * signal.stop_points
    ratchet = signal.ratchet_points
    trail = signal.trail_points
    if ratchet is not None:
        trail = signal.stop_points if trail is None else trail
        first = signal.target_points if signal.target_points is not None else ratchet
        target = quoted + side * first
    else:
        target = None if signal.target_points is None else quoted + side * signal.target_points
    exits_at_target = ratchet is None
    initial_stop = stop
    steps = 0
    m = series.minute

    def done(k, price, reason):
        if reason.startswith("STOP") and stop != initial_stop:
            reason = "TRAIL" + reason[4:]
        return _trade(signal, m[j], m[k], fill, price, stop, target, reason, steps)

    for k in range(j, len(m)):
        if k > j and m[k] >= signal.exit_at:
            price = series.bid_open[k] if side > 0 else series.ask_open[k]
            return done(k, price - side * slip, "TIME")
        exit_side_open = series.bid_open[k] if side > 0 else series.ask_open[k]
        if k > j:
            if side * (exit_side_open - stop) <= 0:
                reason = "STOP_GAP" if intrabar == "high_low" else "STOP"
                return done(k, exit_side_open - side * slip, reason)
            if exits_at_target and target is not None and side * (exit_side_open - target) >= 0:
                return done(k, exit_side_open, "TARGET_GAP" if intrabar == "high_low" else "TARGET")
        if intrabar == "open_only":
            best = exit_side_open
        else:
            low = series.bid_low[k] if side > 0 else series.ask_high[k]
            high = series.bid_high[k] if side > 0 else series.ask_low[k]
            if side * (low - stop) <= 0:
                return done(k, stop - side * slip, "STOP")
            if exits_at_target and target is not None and side * (high - target) >= 0:
                return done(k, target, "TARGET")
            best = high
        # Management after the minute's checks, so a moved stop applies from k + 1.
        if ratchet is not None:
            while side * (best - target) >= 0:
                new_stop = target - side * trail
                if side * (new_stop - stop) > 0:
                    stop = new_stop
                target += side * ratchet
                steps += 1
        elif trail is not None:
            new_stop = best - side * trail
            if side * (new_stop - stop) > 0:
                stop = new_stop
                steps += 1
    return None


def _trade(signal, entry_at, exit_at, entry, exit_, stop, target, reason, steps=0):
    return Trade(
        signal_at=signal.available_at,
        entry_at=entry_at,
        exit_at=exit_at,
        side=signal.side,
        entry=entry,
        exit=exit_,
        stop=stop,
        target=target,
        stop_points=signal.stop_points,
        reason=reason,
        nights=0,
        gross_r=0.0,
        commission_r=0.0,
        financing_r=0.0,
        net_r=0.0,
        tag=signal.tag,
        steps=steps,
    )


def _charge(symbol, trade, costs, financing=None):
    risk_points = trade.stop_points
    trade.gross_r = trade.side * (trade.exit - trade.entry) / risk_points
    value = usd_per_point_per_lot(symbol, trade.entry)
    trade.commission_r = 2 * costs.commission_usd_per_lot_side / (risk_points * value)
    rollovers = list(rollover_epochs(trade.entry_at, trade.exit_at))
    trade.nights = sum(n for _, n in rollovers)
    if financing is None:
        swap = costs.swap_points_long if trade.side > 0 else costs.swap_points_short
        points = trade.nights * swap
    else:
        points = sum(
            n * financing.points_per_night(symbol, trade.side, at, trade.entry)
            for at, n in rollovers
        )
    trade.financing_r = points / risk_points
    trade.net_r = trade.gross_r - trade.commission_r - trade.financing_r


def metrics(trades, *, risk_fraction=0.0025, seed=20261127, resamples=2000):
    """Summary statistics in R and compounded equity at a fixed risk fraction."""
    rs = [t.net_r for t in trades]
    n = len(rs)
    out = {"trades": n, "risk_fraction": risk_fraction}
    if not n:
        return out
    mean = sum(rs) / n
    var = sum((r - mean) ** 2 for r in rs) / (n - 1) if n > 1 else 0.0
    gains = sum(r for r in rs if r > 0)
    losses = -sum(r for r in rs if r < 0)
    equity = peak = 1.0
    drawdown = 0.0
    for r in rs:
        equity *= 1 + risk_fraction * r
        peak = max(peak, equity)
        drawdown = max(drawdown, 1 - equity / peak)
    rng = random.Random(seed)
    means = sorted(sum(rng.choice(rs) for _ in range(n)) / n for _ in range(resamples))
    years = (trades[-1].exit_at - trades[0].entry_at) / (365.25 * 86_400) if n > 1 else 0
    by_year = {}
    for t in trades:
        year = datetime.fromtimestamp(t.entry_at, UTC).year
        item = by_year.setdefault(year, {"trades": 0, "net_r": 0.0})
        item["trades"] += 1
        item["net_r"] += t.net_r
    reasons = {}
    for t in trades:
        reasons[t.reason] = reasons.get(t.reason, 0) + 1
    out.update(
        {
            "win_rate": sum(r > 0 for r in rs) / n,
            "mean_net_r": mean,
            "mean_net_r_ci95": [means[int(0.025 * resamples)], means[int(0.975 * resamples)]],
            "t_stat": mean / math.sqrt(var / n) if var > 0 else None,
            "total_net_r": sum(rs),
            "mean_gross_r": sum(t.gross_r for t in trades) / n,
            "mean_cost_r": sum(t.gross_r - t.net_r for t in trades) / n,
            "profit_factor": gains / losses if losses else None,
            "compounded_return": equity - 1,
            "annualized_return": equity ** (1 / years) - 1 if years >= 0.5 else None,
            "max_drawdown": drawdown,
            "trades_per_year": n / years if years >= 0.5 else None,
            "mean_hold_minutes": sum((t.exit_at - t.entry_at) / 60 for t in trades) / n,
            "exit_reasons": dict(sorted(reasons.items())),
            "by_year": {
                y: {**v, "net_r": round(v["net_r"], 3)} for y, v in sorted(by_year.items())
            },  # noqa: E501
        }
    )
    return out


def verdict(base, stress, *, minimum_trades=100):
    """Screening rule: enough trades, positive base CI and positive stress mean."""
    if base["trades"] < minimum_trades:
        return "INSUFFICIENT_TRADES"
    if base["mean_net_r_ci95"][0] > 0 and stress.get("mean_net_r", -1) > 0:
        return "SCREEN_PASS"
    return "SCREEN_FAIL"


def report(screen, *, risk_fraction=0.0025):
    return {
        "schema": SCHEMA,
        "symbol": screen.symbol,
        "costs": asdict(screen.costs),
        "intrabar": screen.intrabar,
        "skipped": dict(sorted(screen.skipped.items())),
        "financing": None if screen.financing is None else asdict(screen.financing),
        "metrics": metrics(screen.trades, risk_fraction=risk_fraction),
        "execution_enabled": False,
        "qualification": "research screen only; not M1/M3 evidence or trading authority",
    }


def scale(symbol):
    return SCALES[symbol]

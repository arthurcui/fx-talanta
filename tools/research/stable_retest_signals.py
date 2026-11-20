"""Causal setup and paired paper-research signals for the frozen January comparison."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from fx_talanta.research.baseline import Bar
from fx_talanta.research.structural import contiguous


@dataclass(frozen=True)
class Level:
    regime: str
    direction: int
    edge: Decimal
    half_width: Decimal
    stop: Decimal
    breakout: Bar


def breakout_level(hourly, quarters, breakout):
    """The reference uses only bars closed by the breakout bar's opening boundary."""
    open_at = breakout.close_at - timedelta(minutes=15)
    reference_at = open_at + timedelta(milliseconds=250)
    hours = [
        bar
        for bar in hourly
        if bar.symbol == breakout.symbol
        and bar.timeframe == "H1"
        and bar.close_at <= open_at
        and bar.available_at <= reference_at
    ][-24:]
    prior = [
        bar
        for bar in quarters
        if bar.symbol == breakout.symbol
        and bar.timeframe == "M15"
        and bar.close_at <= open_at
        and bar.available_at <= reference_at
    ][-15:]
    if (
        breakout.timeframe != "M15"
        or len(hours) < 24
        or len(prior) < 15
        or not contiguous(hours, 60)
        or not contiguous(prior, 15)
        or prior[-1].close_at != open_at
        or open_at - hours[-1].close_at >= timedelta(hours=1)
    ):
        return None
    width = (
        sum(
            max(b.high - b.low, abs(b.high - a.close), abs(b.low - a.close))
            for a, b in zip(prior, prior[1:], strict=False)
        )
        / 56
    )  # One quarter of the prior 14-bar mean true range.
    if width <= 0:
        return None

    highs, lows = [], []
    for i in range(2, len(hours) - 2):
        bar = hours[i]
        shoulders = hours[i - 2 : i] + hours[i + 1 : i + 3]
        if all(bar.high > b.high for b in shoulders):
            highs.append(bar.high)
        if all(bar.low < b.low for b in shoulders):
            lows.append(bar.low)
    if len(highs) >= 2 and len(lows) >= 2 and highs[-1] > highs[-2] and lows[-1] > lows[-2]:
        levels = [("UPTREND", 1, highs[-1], lows[-1] - width)]
    elif len(highs) >= 2 and len(lows) >= 2 and highs[-1] < highs[-2] and lows[-1] < lows[-2]:
        levels = [("DOWNTREND", -1, lows[-1], highs[-1] + width)]
    else:
        box = hours[-8:]
        high, low = max(b.high for b in box), min(b.low for b in box)
        upper = [i for i, b in enumerate(box) if high - b.high <= width]
        lower = [i for i, b in enumerate(box) if b.low - low <= width]

        def separated(touches):
            return any(b - a >= 2 for a, b in zip(touches, touches[1:], strict=False))

        if high - low < 4 * width or not separated(upper) or not separated(lower):
            return None
        levels = [("BOX", 1, high, low - width), ("BOX", -1, low, high + width)]
    for regime, sign, level, stop in levels:
        if sign * (prior[-1].close - level) <= 0 < sign * (breakout.close - level):
            return Level(regime, sign, level, width, stop, breakout)
    return None


class Retest:
    """One shared level and touch, with a distinct confirmation time for the second arm."""

    def __init__(self, level, eligibility_end):
        self.level = level
        self.deadline = min(eligibility_end, level.breakout.close_at + timedelta(hours=2))
        self.departed = level.direction * (level.breakout.close - level.edge) > level.half_width
        self.touch_at = None
        self.confirmed_at = None
        self.retired = False
        self.last_available = level.breakout.available_at

    def advance(self, available_at, eligible):
        if available_at < self.last_available:
            raise ValueError("research observations must be in availability order")
        self.last_available = available_at
        if not eligible or available_at >= self.deadline:
            self.retired = True
        return not self.retired

    def quote(self, native_at: datetime, available_at: datetime, bid, ask, *, eligible):
        if native_at > available_at:
            raise ValueError("native quote from the future")
        if not 0 < bid <= ask:
            raise ValueError("invalid native spread")
        max_spread = (
            Decimal("0.0003") if self.level.breakout.symbol == "EURUSD" else Decimal("0.03")
        )
        quote_ok = available_at - native_at <= timedelta(seconds=2) and ask - bid <= max_spread
        if (
            not self.advance(available_at, eligible and quote_ok)
            or native_at <= self.level.breakout.available_at
        ):
            return None
        midpoint = (bid + ask) / Decimal(2)
        side = self.level.direction
        distance = side * (midpoint - self.level.edge)
        if side * (midpoint - self.level.stop) <= 0:
            self.retired = True
        elif distance > self.level.half_width:
            self.departed = True
        elif self.departed and abs(distance) <= self.level.half_width and self.touch_at is None:
            self.touch_at = native_at
            return "FIRST_TOUCH"
        return None

    def close(self, bar, *, eligible):
        if bar.timeframe != "M15" or bar.symbol != self.level.breakout.symbol:
            raise ValueError("unexpected confirmation bar")
        if not self.advance(bar.available_at, eligible):
            return None
        if self.level.regime == "BOX" and self.level.direction * (bar.close - self.level.edge) < 0:
            self.retired = True
            return None
        if (
            self.touch_at is not None
            and self.touch_at < bar.close_at
            and self.level.direction * (bar.close - self.level.edge) > self.level.half_width
        ):
            self.confirmed_at = bar.available_at
            self.retired = True
            return "CONFIRMED_RETEST"
        return None

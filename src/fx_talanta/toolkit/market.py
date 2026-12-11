"""Pair facts for sizing and cost: pip size, pip value, typical spread and swap.

Spreads are FOREX.com Canada Standard (MT5) M1 bar-close spreads, median by UTC hour,
2024-07-01 to 2025-06-30 (before the research holdout). They are flat through the day
except around the 17:00 New York rollover, where the median doubles or triples and the
90th percentile reaches 5 pips (EUR/USD) to 12 pips (USD/JPY).

Swap is FOREX.com's published rollover table of 2026-11-30, converted from per-10K to
per standard lot (100,000 base units), in USD per night; negative means you pay. Rates
move with central-bank policy, so refresh them from the platform before relying on them.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo("America/New_York")
LOT = 100_000
SWAP_AS_OF = "2026-11-30"
SPREAD_WINDOW = "2024-07-01 to 2025-06-30"


@dataclass(frozen=True)
class Pair:
    symbol: str
    base: str
    quote: str
    pip: float
    digits: int
    spread_pips: float  # median outside the rollover hour
    rollover_spread_pips: float  # median in the rollover hour
    swap_long_usd: float  # per lot per night, negative = charge
    swap_short_usd: float

    @property
    def currencies(self):
        return (self.base, self.quote)

    def pip_value_usd(self, price):
        """USD value of one pip for one standard lot at the given price."""
        if self.quote == "USD":
            return LOT * self.pip
        return LOT * self.pip / price  # quote is JPY: convert at the pair's own rate

    def pips(self, a, b):
        return abs(a - b) / self.pip

    def spread_at(self, moment):
        return self.rollover_spread_pips if near_rollover(moment) else self.spread_pips

    def swap_usd(self, side):
        return self.swap_long_usd if side == "long" else self.swap_short_usd


PAIRS = {
    "EURUSD": Pair("EURUSD", "EUR", "USD", 0.0001, 5, 1.0, 2.0, -10.6, 1.6),
    "USDJPY": Pair("USDJPY", "USD", "JPY", 0.01, 3, 1.2, 3.4, 7.0, -14.9),
}


def pair(symbol):
    key = symbol.upper().replace("/", "").replace(" ", "")
    if key not in PAIRS:
        raise ValueError(f"unsupported pair {symbol!r}: only EURUSD and USDJPY")
    return PAIRS[key]


def near_rollover(moment, minutes=60):
    """True within `minutes` either side of 17:00 New York, when spreads widen."""
    local = moment.astimezone(NEW_YORK)
    rollover = local.replace(hour=17, minute=0, second=0, microsecond=0)
    return abs(local - rollover) <= timedelta(minutes=minutes)


def swap_nights(opened, closed):
    """FOREX-style swap nights between two moments: each 17:00 New York crossed on a
    weekday counts once, Wednesday counts three times (weekend roll)."""
    start, end = opened.astimezone(NEW_YORK), closed.astimezone(NEW_YORK)
    roll = start.replace(hour=17, minute=0, second=0, microsecond=0)
    if roll <= start:
        roll += timedelta(days=1)
    nights = 0
    while roll <= end:
        if roll.weekday() < 5:
            nights += 3 if roll.weekday() == 2 else 1
        roll += timedelta(days=1)
    return nights


def trading_day(moment: datetime):
    """FX trading day: it starts at 17:00 New York, so 18:00 Monday counts as Tuesday."""
    local = moment.astimezone(NEW_YORK)
    return (local + timedelta(hours=7)).date()

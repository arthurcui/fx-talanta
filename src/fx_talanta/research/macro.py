"""Policy rates, modeled overnight financing and US event times for batch R-02.

Rates come from ``macro_calendar`` (official sources). A listed rate is treated as
known from 00:00 UTC on the day after its listed date, which is never earlier than
the announcement for the Fed, ECB or BoJ.

Modeled financing: a position earns or pays the policy-rate differential minus a
broker markup, per night, on the trade's entry price:

    charge points per night = -(side * (r_base - r_quote) - markup) / 100 / 360 * price

The 1.4% base markup comes from the FOREX.com rollover table of 2026-11-30: the long
and short charges sum to 2 x markup regardless of rate levels (EUR/USD 10.6 - 1.6 = 9.0
points at 1.16 gives 1.40%; USD/JPY 23.8 - 11.2 = 12.6 points at 159.55 gives 1.42%).
Brokers price from tom-next rates, not policy rates, and today's table is skewed
against EUR/USD longs by about 0.5%; that skew is not modeled and the stress markup
(1.5x) covers part of it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime

from fx_talanta.research import macro_calendar as cal
from fx_talanta.research.m1 import bisect

DAY = 86_400
PAIRS = {"EURUSD": ("EUR", "USD"), "USDJPY": ("USD", "JPY")}


def _midnight(day):
    d = date.fromisoformat(day)
    return int(datetime(d.year, d.month, d.day, tzinfo=UTC).timestamp())


def _table(rows):
    return [_midnight(d) + DAY for d, _ in rows], [v for _, v in rows]


_RATES = {
    "USD": _table(cal.FED_TARGET_MID),
    "EUR": _table(cal.ECB_DFR),
    "JPY": _table(cal.BOJ_POLICY),
}
_LIMITS = {"JPY": _midnight(cal.BOJ_VERIFIED_THROUGH)}


def rate(currency, at):
    """Policy rate (%) known at epoch ``at``."""
    starts, values = _RATES[currency]
    if at >= _LIMITS.get(currency, at + 1):
        raise ValueError(f"{currency} policy rate is verified only through {_LIMITS[currency]}")
    i = bisect(starts, at + 1) - 1
    if i < 0:
        raise ValueError(f"no {currency} policy rate before {at}")
    return values[i]


def differential(symbol, at):
    """Base minus quote policy rate (%) known at ``at``."""
    base, quote = PAIRS[symbol]
    return rate(base, at) - rate(quote, at)


@dataclass(frozen=True)
class Financing:
    name: str
    markup_pct: float
    basis: str = ""

    def points_per_night(self, symbol, side, at, price_points):
        """Charge in points per night held; negative is a credit."""
        carry = side * differential(symbol, at) - self.markup_pct
        return -carry / 100 / 360 * price_points


FINANCING = {
    "base": Financing("base", 1.4, "policy-rate differential, 1.4% markup (FOREX.com 2026-11-30)"),
    "stress": Financing("stress", 2.1, "policy-rate differential, 1.5x markup"),
}


def _us_dst(year, month, day):
    """US daylight time: from 2007 the second Sunday of March to the first Sunday of
    November; before 2007 the first Sunday of April to the last Sunday of October."""
    d = date(year, month, day)
    start = date(year, 3, 8) if year >= 2007 else date(year, 4, 1)
    end = date(year, 11, 1) if year >= 2007 else date(year, 10, 25)
    start = start.replace(day=start.day + (6 - start.weekday()) % 7)
    end = end.replace(day=end.day + (6 - end.weekday()) % 7)
    return start <= d < end


def new_york(day, hour, minute):
    """Epoch of a New York wall-clock time on ``day`` (YYYY-MM-DD)."""
    d = date.fromisoformat(day)
    offset = 4 if _us_dst(d.year, d.month, d.day) else 5
    moment = datetime(d.year, d.month, d.day, hour, minute, tzinfo=UTC)
    return int(moment.timestamp()) + offset * 3600


US_EVENTS = tuple(
    sorted(
        [(new_york(d, 14, 0), "FOMC") for d in cal.FOMC_STATEMENT_DAYS]
        + [(new_york(d, 8, 30), "NFP") for d in cal.NFP_DAYS]
        + [(new_york(d, 8, 30), "CPI") for d in cal.CPI_DAYS]
    )
)

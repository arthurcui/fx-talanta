"""Research batch R-05: monthly carry rotation across eight currencies.

Each month (first weekday, 08:00 UTC) a candidate picks at most one cross among
USD, EUR, JPY, GBP, AUD, NZD, CAD and CHF, long the higher-rate currency, and holds
it to the next rebalance. Crosses are synthetic: two USD-pair legs at equal USD
notional (AUD/JPY = long AUDUSD + long USDJPY), filled on M1 minute opens at ASK
for buys and BID for sells, plus slippage per leg. Both legs pay their spread,
which is more than a real cross would. Financing is charged once per cross, per
New York 17:00 rollover (Wednesday triple), as the dated policy-rate differential
minus a broker markup.

Results are monthly net returns on unlevered notional, never trading authority.
Rates for USD, EUR and JPY come from ``macro``; GBP, AUD, NZD, CAD and CHF from
``policy_rates_bis``. Authored in a Claude Code session (claude-opus-5-5) as a
research hypothesis, not by the R1 product's authenticated generation flow.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import math
import random
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta

from fx_talanta.research import macro, macro_calendar, policy_rates_bis
from fx_talanta.research.m1 import bisect, resample
from fx_talanta.research.screener import rollover_epochs

SCHEMA = "fx-talanta-carry/1"
DAY = 86_400
CURRENCIES = ("USD", "EUR", "JPY", "GBP", "AUD", "NZD", "CAD", "CHF")
# Currency -> (its USD pair, True when the currency is the pair's base).
LEGS = {
    "EUR": ("EURUSD", True),
    "GBP": ("GBPUSD", True),
    "AUD": ("AUDUSD", True),
    "NZD": ("NZDUSD", True),
    "JPY": ("USDJPY", False),
    "CAD": ("USDCAD", False),
    "CHF": ("USDCHF", False),
}
SYMBOLS = tuple(sorted(pair for pair, _ in LEGS.values()))
SCALES = {s: 1_000 if s == "USDJPY" else 100_000 for s in SYMBOLS}
REBALANCE_HOUR = 8  # UTC, London morning
ENTRY_SEARCH = 3 * DAY  # a holiday at the rebalance moves the fill to the next open minute
FULL_DAY_MINUTES = 600


# --- rates ---------------------------------------------------------------------------
def _table(rows):
    return [macro._midnight(d) + DAY for d, _ in rows], [v for _, v in rows]


_BIS = {c: _table(rows) for c, rows in policy_rates_bis.RATES.items()}
_BIS_LIMIT = {c: macro._midnight(d) + DAY for c, d in policy_rates_bis.VERIFIED_THROUGH.items()}


def rate(currency, at):
    """Policy rate (%) known at epoch ``at`` (from 00:00 UTC the day after its date)."""
    if currency in ("USD", "EUR", "JPY"):
        return macro.rate(currency, at)
    if at >= _BIS_LIMIT[currency]:
        raise ValueError(f"{currency} policy rate is read only through its BIS retrieval")
    starts, values = _BIS[currency]
    i = bisect(starts, at + 1) - 1
    if i < 0:
        raise ValueError(f"no {currency} policy rate before {at}")
    return values[i]


# --- costs ---------------------------------------------------------------------------
@dataclass(frozen=True)
class CarryCosts:
    name: str
    markup_pct: float  # per year, charged once per cross on its notional
    slippage_points_per_side: int  # per leg, in that pair's points (0.1 pip each)
    max_spread_points: int  # entry guard per leg
    basis: str = ""


BASE = CarryCosts(
    "base", 1.5, 1, 50, "FOREX.com CA cross markups 1.46-1.51% measured 2026-12-02; 0.1 pip slip"
)
STRESS = CarryCosts("stress", 2.1, 5, 50, "1.5x the 1.4% R-02 markup; 0.5 pip slip per leg side")
COSTS = (BASE, STRESS)


# --- market data ---------------------------------------------------------------------
@dataclass
class Market:
    """M1 series per USD pair plus their UTC-midnight D1 BID closes."""

    series: dict
    daily: dict = field(default_factory=dict)

    def __post_init__(self):
        missing = [s for s in SYMBOLS if s not in self.series]
        if missing:
            raise ValueError(f"carry market lacks {missing}")
        for symbol, s in self.series.items():
            bars = resample(s, 1440)
            keep = [i for i in range(len(bars)) if bars.count[i] >= FULL_DAY_MINUTES]
            self.daily[symbol] = {bars.close_at[i]: bars.close[i] for i in keep}


def _usd_value(daily, currency, close_at):
    """USD value of one unit of ``currency`` at a D1 close, or None."""
    if currency == "USD":
        return 1.0
    pair, is_base = LEGS[currency]
    close = daily[pair].get(close_at)
    if close is None:
        return None
    price = close / SCALES[pair]
    return price if is_base else 1 / price


def _cross_closes(market, x, y, until):
    """(close_at, X/Y value) for D1 closes at or before ``until`` where both legs exist."""
    times = set()
    for currency in (x, y):
        if currency != "USD":
            times |= set(market.daily[LEGS[currency][0]])
    out = []
    for at in sorted(t for t in times if t <= until):
        vx, vy = _usd_value(market.daily, x, at), _usd_value(market.daily, y, at)
        if vx is not None and vy is not None:
            out.append((at, vx / vy))
    return out


# --- candidates ----------------------------------------------------------------------
def _best_cross(at, min_diff):
    """(high, low, differential) by policy rate at ``at``; None below ``min_diff``."""
    rates = {c: rate(c, at) for c in CURRENCIES}
    high = max(CURRENCIES, key=lambda c: (rates[c], -CURRENCIES.index(c)))
    low = min(CURRENCIES, key=lambda c: (rates[c], CURRENCIES.index(c)))
    diff = rates[high] - rates[low]
    if diff <= min_diff:
        return None
    return high, low, diff


def c19_best_carry(market, at, min_diff=1.5):
    return _best_cross(at, min_diff)


def c20_carry_low_vol(market, at, min_diff=1.5, vol_n=20, history=252):
    pick = _best_cross(at, min_diff)
    if pick is None:
        return None
    closes = [v for _, v in _cross_closes(market, pick[0], pick[1], at)]
    if len(closes) < vol_n + history + 1:
        return None
    rets = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]

    def vol(end):  # realized volatility of the vol_n returns ending at index end
        window = rets[end - vol_n + 1 : end + 1]
        mean = sum(window) / vol_n
        return math.sqrt(sum((r - mean) ** 2 for r in window) / (vol_n - 1))

    last = len(rets) - 1
    past = sorted(vol(i) for i in range(last - history, last))
    median = (past[history // 2 - 1] + past[history // 2]) / 2
    return pick if vol(last) <= median else None


def c21_carry_with_trend(market, at, min_diff=1.5, lookback=63):
    pick = _best_cross(at, min_diff)
    if pick is None:
        return None
    closes = [v for _, v in _cross_closes(market, pick[0], pick[1], at)]
    if len(closes) <= lookback:
        return None
    return pick if closes[-1] >= closes[-1 - lookback] else None


RULES = {"C19": c19_best_carry, "C20": c20_carry_low_vol, "C21": c21_carry_with_trend}
_SHARED = (rate, _table, _best_cross, _usd_value, _cross_closes)
_SOURCES = (macro, macro_calendar, policy_rates_bis)


@dataclass(frozen=True)
class CarryCandidate:
    id: str
    hypothesis: str
    params: dict = field(default_factory=dict)

    def pick(self, market, at):
        return RULES[self.id](market, at, **self.params)

    def freeze(self):
        """Hash of the rule, its helpers, the rate sources and the parameters."""
        digest = hashlib.sha256()
        for part in (
            self.id,
            self.hypothesis,
            json.dumps(self.params, sort_keys=True),
            inspect.getsource(RULES[self.id]),
            json.dumps(LEGS, sort_keys=True),
            *(inspect.getsource(f) for f in _SHARED),
            *(inspect.getsource(m) for m in _SOURCES),
        ):
            digest.update(part.encode())
        return digest.hexdigest()


BATCH_R05 = (
    CarryCandidate(
        "C19",
        "Concentrated carry earns its income: each month hold the cross of the highest- vs "
        "lowest-policy-rate currency among USD, EUR, JPY, GBP, AUD, NZD, CAD and CHF (long "
        "the high-rate side), flat when the differential is at most 1.5 points (the markup).",
    ),
    CarryCandidate(
        "C20",
        "Carry crashes come with rising volatility: C19, but flat when the chosen cross's "
        "20-day realized volatility is above its median over the prior 252 days.",
    ),
    CarryCandidate(
        "C21",
        "Carry with trend: C19, but flat when the chosen cross's 63-day return runs against "
        "the carry direction.",
    ),
)


# --- simulation ----------------------------------------------------------------------
def rebalance_times(start, end):
    """First weekday of each month at REBALANCE_HOUR UTC, in [start, end)."""
    day = datetime.fromtimestamp(start, UTC).date().replace(day=1)
    stop = datetime.fromtimestamp(end, UTC).date()
    out = []
    while day <= stop:
        first = day
        while first.weekday() >= 5:
            first += timedelta(1)
        moment = int(
            datetime(first.year, first.month, first.day, REBALANCE_HOUR, tzinfo=UTC).timestamp()
        )
        if start <= moment < end:
            out.append(moment)
        day = date(day.year + (day.month == 12), day.month % 12 + 1, 1)
    return out


def _legs(high, low):
    """[(pair, direction)] for long ``high`` / short ``low`` against USD."""
    out = []
    if high != "USD":
        pair, is_base = LEGS[high]
        out.append((pair, 1 if is_base else -1))
    if low != "USD":
        pair, is_base = LEGS[low]
        out.append((pair, -1 if is_base else 1))
    return out


def _fill_index(series, moment, max_spread=None):
    m = series.minute
    j = bisect(m, moment)
    while j < len(m) and m[j] < moment + ENTRY_SEARCH:
        if max_spread is None or series.ask_open[j] - series.bid_open[j] <= max_spread:
            return j
        j += 1
    return None


def _leg_return(series, pair, j_in, j_out, direction, slip):
    """Net-of-spread return on USD notional of one leg (fraction)."""
    if direction > 0:
        p0, p1 = series.ask_open[j_in] + slip, series.bid_open[j_out] - slip
    else:
        p0, p1 = series.bid_open[j_in] - slip, series.ask_open[j_out] + slip
    move = direction * (p1 - p0)
    base_is_usd = pair.startswith("USD")
    return move / (p1 if base_is_usd else p0)


@dataclass
class Hold:
    decided_at: int
    cross: str
    differential: float
    entry_at: int
    exit_at: int
    nights: int
    gross: float
    financing: float
    net: float


def simulate(market, candidate, costs, start, end):
    """Monthly holds whose entry and exit both fall in [start, end)."""
    times = rebalance_times(start, end)
    holds, flat, skipped = [], 0, {}
    for t_in, t_out in zip(times, times[1:], strict=False):
        pick = candidate.pick(market, t_in)
        if pick is None:
            flat += 1
            continue
        high, low, diff = pick
        legs = _legs(high, low)
        fills = []
        for pair, direction in legs:
            series = market.series[pair]
            j_in = _fill_index(series, t_in, costs.max_spread_points)
            j_out = (
                None if j_in is None else _fill_index(series, max(t_out, series.minute[j_in] + 60))
            )
            if j_in is None or j_out is None or series.minute[j_out] >= end:
                break
            fills.append((series, pair, j_in, j_out, direction))
        if len(fills) != len(legs):
            skipped["NO_FILL"] = skipped.get("NO_FILL", 0) + 1
            continue
        entry_at = max(s.minute[j] for s, _, j, _, _ in fills)
        exit_at = max(s.minute[k] for s, _, _, k, _ in fills)
        slip = costs.slippage_points_per_side
        gross = sum(_leg_return(s, p, j, k, d, slip) for s, p, j, k, d in fills)
        financing, nights = 0.0, 0
        for at, n in rollover_epochs(entry_at, exit_at):
            carry = rate(high, at) - rate(low, at) - costs.markup_pct
            financing -= n * carry / 100 / 360
            nights += n
        holds.append(
            Hold(
                t_in,
                f"{high}/{low}",
                diff,
                entry_at,
                exit_at,
                nights,
                gross,
                financing,
                gross - financing,
            )
        )
    return {"holds": holds, "flat_months": flat, "skipped": skipped, "months": len(times) - 1}


def metrics(result, *, seed=20261127, resamples=2000):
    holds = result["holds"]
    n = len(holds)
    out = {
        "holds": n,
        "months": result["months"],
        "flat_months": result["flat_months"],
        "skipped": dict(sorted(result["skipped"].items())),
    }
    if not n:
        return out
    rs = [h.net for h in holds]
    mean = sum(rs) / n
    var = sum((r - mean) ** 2 for r in rs) / (n - 1) if n > 1 else 0.0
    rng = random.Random(seed)
    means = sorted(sum(rng.choice(rs) for _ in range(n)) / n for _ in range(resamples))
    # All scheduled months, flat ones as zero, for the portfolio view.
    by_month = {h.decided_at: h.net for h in holds}
    monthly = [by_month.get(t, 0.0) for t in sorted(by_month)]
    monthly += [0.0] * (result["months"] - n)
    equity = peak = 1.0
    drawdown = 0.0
    for h in sorted(holds, key=lambda h: h.decided_at):
        equity *= 1 + h.net
        peak = max(peak, equity)
        drawdown = max(drawdown, 1 - equity / peak)
    m_mean = sum(monthly) / len(monthly)
    spread = sum((r - m_mean) ** 2 for r in monthly)
    m_sd = math.sqrt(spread / (len(monthly) - 1)) if len(monthly) > 1 else 0.0
    years = result["months"] / 12
    crosses, by_year = {}, {}
    for h in holds:
        crosses[h.cross] = crosses.get(h.cross, 0) + 1
        year = datetime.fromtimestamp(h.decided_at, UTC).year
        by_year[year] = round(by_year.get(year, 0.0) + h.net, 5)
    out.update(
        {
            "mean_monthly_net": mean,
            "mean_monthly_net_ci95": [means[int(0.025 * resamples)], means[int(0.975 * resamples)]],
            "t_stat": mean / math.sqrt(var / n) if var > 0 else None,
            "win_rate": sum(r > 0 for r in rs) / n,
            "mean_monthly_gross": sum(h.gross for h in holds) / n,
            "mean_monthly_financing": sum(h.financing for h in holds) / n,
            "worst_month": min(rs),
            "best_month": max(rs),
            "annualized_return": equity ** (1 / years) - 1 if years >= 0.5 else None,
            "annualized_volatility": m_sd * math.sqrt(12),
            "sharpe": m_mean * 12 / (m_sd * math.sqrt(12)) if m_sd > 0 else None,
            "max_drawdown": drawdown,
            "crosses": dict(sorted(crosses.items())),
            "by_year_net": dict(sorted(by_year.items())),
        }
    )
    return out


MIN_HOLDS = {"development": 60, "validation": 30}
CRITERIA = {
    "development": "C19-C21 on monthly holds: >=60 holds, base mean monthly net return 95% "
    "bootstrap CI lower bound > 0, stress mean monthly net return > 0",
    "validation": "development passes only: >=30 holds, base and stress mean monthly net > 0",
    "multiple_testing": "3 candidates = 3 portfolio tests; all reported; holdout sealed",
}


def verdict(stage, base, stress):
    if base["holds"] < MIN_HOLDS[stage]:
        return "INSUFFICIENT_HOLDS"
    if stage == "development":
        ok = base["mean_monthly_net_ci95"][0] > 0 and stress["mean_monthly_net"] > 0
        return "SCREEN_PASS" if ok else "SCREEN_FAIL"
    ok = base["mean_monthly_net"] > 0 and stress["mean_monthly_net"] > 0
    return "REPLICATED" if ok else "NOT_REPLICATED"


def report(result, costs):
    return {
        "schema": SCHEMA,
        "costs": asdict(costs),
        "metrics": metrics(result),
        "holds": [asdict(h) for h in result["holds"]],
        "execution_enabled": False,
        "qualification": "research screen only; not M1/M3 evidence or trading authority",
    }

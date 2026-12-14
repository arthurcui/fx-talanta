"""Research batches R-01 to R-04 and R-06: candidate strategies for the M1 screener.

Authored in a Claude Code session (model claude-opus-5-5) as research hypotheses,
not by the R1 product's authenticated generation flow. Each candidate is frozen by
the SHA-256 of its rule source and parameters (``freeze``). Rules read only bars
that have closed (``Bars.close_at <= available_at``) and BID prices; the screener
fills at ASK/BID on a later minute. One pip is 10 points on both pairs; XAUUSD
prices are in 0.001 points.

None of these candidates has trading authority.
"""

from __future__ import annotations

import hashlib
import inspect
import json
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from math import ceil, sqrt

from fx_talanta.research import macro, macro_calendar
from fx_talanta.research.m1 import bisect, resample
from fx_talanta.research.screener import Signal

DAY = 86_400
FULL_DAY_MINUTES = 600  # D1 bars with fewer minutes (weekend stubs) are skipped


@dataclass(frozen=True)
class Candidate:
    id: str
    hypothesis: str
    params: dict = field(default_factory=dict)

    def signals(self, series):
        return RULES[self.id](series, **self.params)

    def freeze(self):
        """Hash of the exact rule source, shared helpers and parameters."""
        digest = hashlib.sha256()
        for part in (
            self.id,
            self.hypothesis,
            json.dumps(self.params, sort_keys=True),
            inspect.getsource(RULES[self.id]),
            inspect.getsource(_wilder_atr),
            inspect.getsource(_daily),
            inspect.getsource(_utc),
            *(inspect.getsource(module) for module in DEPENDS.get(self.id, ())),
            *(inspect.getsource(helper) for helper in HELPERS.get(self.id, ())),
        ):
            digest.update(part.encode())
        return digest.hexdigest()


def _utc(epoch):
    return datetime.fromtimestamp(epoch, UTC)


def _wilder_atr(high, low, close, n):
    """Wilder ATR per bar; None until n true ranges exist."""
    out, ranges, value = [], [], None
    for i in range(len(close)):
        prev = close[i - 1] if i else close[i]
        tr = max(high[i] - low[i], abs(high[i] - prev), abs(low[i] - prev))
        if value is None:
            ranges.append(tr)
            if len(ranges) == n:
                value = sum(ranges) / n
        else:
            value = (value * (n - 1) + tr) / n
        out.append(value)
    return out


def _daily(series):
    """UTC-midnight D1 bars, dropping weekend stubs."""
    bars = resample(series, 1440)
    keep = [i for i in range(len(bars)) if bars.count[i] >= FULL_DAY_MINUTES]
    return (
        [bars.close_at[i] for i in keep],
        [bars.high[i] for i in keep],
        [bars.low[i] for i in keep],
        [bars.close[i] for i in keep],
    )


# --- C01: daily Donchian breakout -------------------------------------------------
def c01_donchian_d1(series, lookback=20, atr_n=20, stop_atr=2.0, hold_days=10):
    at, high, low, close = _daily(series)
    atr = _wilder_atr(high, low, close, atr_n)
    out = []
    for i in range(lookback, len(close)):
        if atr[i] is None:
            continue
        upper, lower = max(high[i - lookback : i]), min(low[i - lookback : i])
        side = 1 if close[i] > upper else -1 if close[i] < lower else 0
        if not side:
            continue
        out.append(
            Signal(
                available_at=at[i],
                side=side,
                stop_points=ceil(stop_atr * atr[i]),
                target_points=None,
                exit_at=at[i] + hold_days * DAY,
                expires_at=at[i] + 60,
                reference_bid=close[i],
                tag="C01",
            )
        )
    return out


# --- C02: London open breakout of the Asian range ----------------------------------
def c02_london_breakout(series, min_range=150, max_range=600, target_mult=1.0):
    m15 = resample(series, 15)
    out, day, hi, lo, done = [], None, None, None, False
    for i in range(len(m15)):
        at = m15.close_at[i]
        moment = _utc(at - 1)  # the bar's own minutes
        if moment.weekday() >= 5:
            continue
        if moment.date() != day:
            day, hi, lo, done = moment.date(), None, None, False
        hour = moment.hour
        if hour < 7:
            hi = m15.high[i] if hi is None else max(hi, m15.high[i])
            lo = m15.low[i] if lo is None else min(lo, m15.low[i])
            continue
        if done or hi is None or hour >= 10:
            continue
        width = hi - lo
        if not min_range <= width <= max_range:
            done = True
            continue
        side = 1 if m15.close[i] > hi else -1 if m15.close[i] < lo else 0
        if not side:
            continue
        done = True
        end = int(datetime(day.year, day.month, day.day, 16, tzinfo=UTC).timestamp())
        out.append(
            Signal(
                available_at=at,
                side=side,
                stop_points=width,
                target_points=ceil(target_mult * width),
                exit_at=end,
                expires_at=at + 60,
                reference_bid=m15.close[i],
                tag="C02",
            )
        )
    return out


# --- C03: RSI(2) pullback in an H1 trend -------------------------------------------
def c03_rsi2_pullback_h1(
    series, trend_n=200, low=10, high=90, atr_n=14, stop_atr=1.5, target_atr=1.0, hold_hours=24
):
    h1 = resample(series, 60)
    atr = _wilder_atr(h1.high, h1.low, h1.close, atr_n)
    out, window, total = [], [], 0
    gain = loss = None
    for i in range(len(h1)):
        close = h1.close[i]
        window.append(close)
        total += close
        if len(window) > trend_n:
            total -= window.pop(0)
        if i:
            change = close - h1.close[i - 1]
            up, down = max(change, 0), max(-change, 0)
            if gain is None:
                gain, loss = up, down
            else:  # Wilder smoothing, period 2
                gain, loss = (gain + up) / 2, (loss + down) / 2
        if len(window) < trend_n or atr[i] is None or gain is None:
            continue
        moment = _utc(h1.close_at[i])
        if moment.weekday() >= 5 or moment.hour in (21, 22, 23):
            continue
        rsi = 100.0 if loss == 0 else 100 - 100 / (1 + gain / loss)
        sma = total / trend_n
        if close > sma and rsi < low:
            side = 1
        elif close < sma and rsi > high:
            side = -1
        else:
            continue
        at = h1.close_at[i]
        out.append(
            Signal(
                available_at=at,
                side=side,
                stop_points=ceil(stop_atr * atr[i]),
                target_points=ceil(target_atr * atr[i]),
                exit_at=at + hold_hours * 3600,
                expires_at=at + 60,
                reference_bid=close,
                tag="C03",
            )
        )
    return out


# --- C04: weekly time-series momentum ----------------------------------------------
def c04_tsmom_weekly(series, lookback_days=20, atr_n=20, stop_atr=3.0):
    at, high, low, close = _daily(series)
    atr = _wilder_atr(high, low, close, atr_n)
    out = []
    for i in range(lookback_days, len(close)):
        moment = _utc(at[i])
        if moment.weekday() != 1 or moment.hour != 0 or atr[i] is None:  # Monday's bar
            continue
        change = close[i] - close[i - lookback_days]
        if not change:
            continue
        friday = int(moment.replace(hour=20).timestamp()) + 3 * DAY
        out.append(
            Signal(
                available_at=at[i],
                side=1 if change > 0 else -1,
                stop_points=ceil(stop_atr * atr[i]),
                target_points=None,
                exit_at=friday,
                expires_at=at[i] + 60,
                reference_bid=close[i],
                tag="C04",
            )
        )
    return out


# --- C05: Asian-session fade of stretched M15 closes -------------------------------
def c05_asian_fade(series, n=20, band=2.5, min_move=100, start_hour=0, end_hour=6, exit_hour=7):
    m15 = resample(series, 15)
    out, window = [], []
    for i in range(len(m15)):
        close = m15.close[i]
        window.append(close)
        if len(window) > n:
            window.pop(0)
        if len(window) < n:
            continue
        moment = _utc(m15.close_at[i] - 1)
        if moment.weekday() >= 5 or not start_hour <= moment.hour < end_hour:
            continue
        mean = sum(window) / n
        sd = sqrt(sum((x - mean) ** 2 for x in window) / n)
        if sd <= 0:
            continue
        move = close - mean
        if abs(move) < band * sd or abs(move) < min_move:
            continue
        side = -1 if move > 0 else 1
        at = m15.close_at[i]
        out.append(
            Signal(  # symmetric: target is the mean, stop is the same distance beyond
                available_at=at,
                side=side,
                stop_points=ceil(abs(move)),
                target_points=int(abs(move)),
                exit_at=int(moment.replace(hour=exit_hour, minute=0).timestamp()),
                expires_at=at + 60,
                reference_bid=close,
                tag="C05",
            )
        )
    return out


# --- R-02 shared helpers -------------------------------------------------------------
def _weekly_entries(series, atr_n):
    """Monday D1 bars (available Tuesday 00:00 UTC) with their ATR and Friday exit."""
    at, high, low, close = _daily(series)
    atr = _wilder_atr(high, low, close, atr_n)
    for i in range(len(close)):
        moment = _utc(at[i])
        if moment.weekday() != 1 or moment.hour != 0 or atr[i] is None:
            continue
        friday = int(moment.replace(hour=20).timestamp()) + 3 * DAY
        yield i, at, close, atr[i], friday


def _bid_at(series, moment, stale=600):
    """BID close of the last minute that closed at or before ``moment``."""
    i = bisect(series.minute, moment - 59) - 1
    if i < 0 or series.minute[i] < moment - stale:
        return None
    return series.bid_close[i]


EVENT_WAITS = {"NFP": 30, "CPI": 30, "FOMC": 90}  # FOMC includes the press conference


def _event_moves(series, atr_n, waits):
    """(decision time, move points, D1 ATR, BID) per US event inside the series."""
    if not len(series):
        return
    at, high, low, close = _daily(series)
    atr = _wilder_atr(high, low, close, atr_n)
    first, last = series.minute[0], series.minute[-1]
    for event_at, kind in macro.US_EVENTS:
        decide = event_at + waits[kind] * 60
        if event_at < first or decide > last:
            continue
        k = bisect(at, event_at + 1) - 1  # last D1 bar closed by the event
        if k < 0 or atr[k] is None:
            continue
        before, after = _bid_at(series, event_at), _bid_at(series, decide)
        if before is None or after is None:
            continue
        yield decide, after - before, atr[k], after


def _weekly_signal(at, side, atr, stop_atr, friday, bid, tag):
    return Signal(
        available_at=at,
        side=side,
        stop_points=ceil(stop_atr * atr),
        target_points=None,
        exit_at=friday,
        expires_at=at + 60,
        reference_bid=bid,
        tag=tag,
    )


# --- C06: policy-rate carry, weekly ------------------------------------------------
def c06_carry_weekly(series, min_diff=1.0, atr_n=20, stop_atr=3.0):
    out = []
    for i, at, close, atr, friday in _weekly_entries(series, atr_n):
        diff = macro.differential(series.symbol, at[i])
        if abs(diff) < min_diff:
            continue
        side = 1 if diff > 0 else -1
        out.append(_weekly_signal(at[i], side, atr, stop_atr, friday, close[i], "C06"))
    return out


# --- C07: continuation after scheduled US releases ---------------------------------
def c07_event_continuation(series, atr_n=20, min_move_atr=0.25, stop_atr=0.5, hold_hours=20):
    out = []
    for decide, move, atr, bid in _event_moves(series, atr_n, EVENT_WAITS):
        if abs(move) < min_move_atr * atr:
            continue
        out.append(
            Signal(
                available_at=decide,
                side=1 if move > 0 else -1,
                stop_points=ceil(stop_atr * atr),
                target_points=None,
                exit_at=decide + hold_hours * 3600,
                expires_at=decide + 60,
                reference_bid=bid,
                tag="C07",
            )
        )
    return out


# --- C08: policy-differential momentum, weekly -------------------------------------
def c08_differential_momentum(series, lookback_days=91, min_change=0.2, atr_n=20, stop_atr=3.0):
    out = []
    for i, at, close, atr, friday in _weekly_entries(series, atr_n):
        now = macro.differential(series.symbol, at[i])
        change = now - macro.differential(series.symbol, at[i] - lookback_days * DAY)
        if abs(change) < min_change:
            continue
        side = 1 if change > 0 else -1
        out.append(_weekly_signal(at[i], side, atr, stop_atr, friday, close[i], "C08"))
    return out


# --- C09: carry filtered by the 20-day trend ---------------------------------------
def c09_carry_with_trend(series, min_diff=1.0, lookback_days=20, atr_n=20, stop_atr=3.0):
    out = []
    for i, at, close, atr, friday in _weekly_entries(series, atr_n):
        if i < lookback_days:
            continue
        diff = macro.differential(series.symbol, at[i])
        trend = close[i] - close[i - lookback_days]
        if abs(diff) < min_diff or diff * trend <= 0:
            continue
        side = 1 if diff > 0 else -1
        out.append(_weekly_signal(at[i], side, atr, stop_atr, friday, close[i], "C09"))
    return out


# --- C10: fade of the initial move after scheduled US releases ---------------------
def c10_event_fade(series, atr_n=20, min_move_atr=0.25, stop_atr=0.5, hold_hours=20):
    out = []
    for decide, move, atr, bid in _event_moves(series, atr_n, EVENT_WAITS):
        if abs(move) < min_move_atr * atr:
            continue
        out.append(
            Signal(  # target: back to the pre-release price
                available_at=decide,
                side=-1 if move > 0 else 1,
                stop_points=ceil(stop_atr * atr),
                target_points=max(1, int(abs(move))),
                exit_at=decide + hold_hours * 3600,
                expires_at=decide + 60,
                reference_bid=bid,
                tag="C10",
            )
        )
    return out


# --- R-03: multi-day trend entries with ratcheting exits -----------------------------
# Owner holding policy of 2026-11-30: positions may be held for days; the stop and
# target ratchet in the trade's favour (screener ``ratchet_points``/``trail_points``).


def _ema(values, n):
    """EMA seeded with the first value; None for the first n - 1 bars."""
    out, value, k = [], None, 2 / (n + 1)
    for i, x in enumerate(values):
        value = x if value is None else value + k * (x - value)
        out.append(value if i >= n - 1 else None)
    return out


def c11_donchian_ratchet(
    series, lookback=20, atr_n=20, stop_atr=2.0, first_atr=2.0, step_atr=1.0, hold_days=30
):
    at, high, low, close = _daily(series)
    atr = _wilder_atr(high, low, close, atr_n)
    out = []
    for i in range(lookback, len(close)):
        if atr[i] is None:
            continue
        upper, lower = max(high[i - lookback : i]), min(low[i - lookback : i])
        side = 1 if close[i] > upper else -1 if close[i] < lower else 0
        if not side:
            continue
        stop = ceil(stop_atr * atr[i])
        out.append(
            Signal(
                available_at=at[i],
                side=side,
                stop_points=stop,
                target_points=ceil(first_atr * atr[i]),
                exit_at=at[i] + hold_days * DAY,
                expires_at=at[i] + 60,
                reference_bid=close[i],
                tag="C11",
                trail_points=stop,
                ratchet_points=ceil(step_atr * atr[i]),
            )
        )
    return out


def c12_h4_pullback_ratchet(
    series,
    fast=50,
    slow=200,
    pull=20,
    atr_n=20,
    stop_atr=1.5,
    first_atr=1.5,
    step_atr=1.0,
    hold_days=10,
    min_minutes=60,
):
    bars = resample(series, 240)
    keep = [i for i in range(len(bars)) if bars.count[i] >= min_minutes]
    at = [bars.close_at[i] for i in keep]
    high = [bars.high[i] for i in keep]
    low = [bars.low[i] for i in keep]
    close = [bars.close[i] for i in keep]
    atr = _wilder_atr(high, low, close, atr_n)
    ema_fast, ema_slow, ema_pull = _ema(close, fast), _ema(close, slow), _ema(close, pull)
    out = []
    for i in range(1, len(close)):
        if None in (atr[i], ema_slow[i], ema_pull[i - 1]) or _utc(at[i] - 1).weekday() >= 5:
            continue
        trend = 1 if ema_fast[i] > ema_slow[i] else -1 if ema_fast[i] < ema_slow[i] else 0
        was_against = trend * (close[i - 1] - ema_pull[i - 1]) < 0
        back_with = trend * (close[i] - ema_pull[i]) > 0
        if not (trend and was_against and back_with):
            continue
        stop = ceil(stop_atr * atr[i])
        out.append(
            Signal(
                available_at=at[i],
                side=trend,
                stop_points=stop,
                target_points=ceil(first_atr * atr[i]),
                exit_at=at[i] + hold_days * DAY,
                expires_at=at[i] + 60,
                reference_bid=close[i],
                tag="C12",
                trail_points=stop,
                ratchet_points=ceil(step_atr * atr[i]),
            )
        )
    return out


def c13_squeeze_breakout(
    series, box=10, history=60, ratio=0.5, atr_n=20, min_stop_atr=0.5, hold_days=20
):
    at, high, low, close = _daily(series)
    atr = _wilder_atr(high, low, close, atr_n)
    widths = [None] * len(close)  # width of the box of the `box` days before day i
    for i in range(box, len(close)):
        widths[i] = max(high[i - box : i]) - min(low[i - box : i])
    out = []
    for i in range(box + history, len(close)):
        past = widths[i - history : i]
        if atr[i] is None or None in past:
            continue
        width = widths[i]
        if width >= ratio * sum(past) / history:
            continue
        upper, lower = max(high[i - box : i]), min(low[i - box : i])
        side = 1 if close[i] > upper else -1 if close[i] < lower else 0
        if not side:
            continue
        opposite = lower if side > 0 else upper
        stop = max(ceil(side * (close[i] - opposite)), ceil(min_stop_atr * atr[i]))
        out.append(
            Signal(
                available_at=at[i],
                side=side,
                stop_points=stop,
                target_points=width,
                exit_at=at[i] + hold_days * DAY,
                expires_at=at[i] + 60,
                reference_bid=close[i],
                tag="C13",
                ratchet_points=width,
            )
        )
    return out


def c14_tsmom_trailing(series, lookback_days=60, atr_n=20, stop_atr=3.0, hold_days=56):
    at, high, low, close = _daily(series)
    atr = _wilder_atr(high, low, close, atr_n)
    out = []
    for i in range(lookback_days, len(close)):
        moment = _utc(at[i])
        if moment.weekday() != 1 or moment.hour != 0 or atr[i] is None:  # Monday's bar
            continue
        change = close[i] - close[i - lookback_days]
        if not change:
            continue
        stop = ceil(stop_atr * atr[i])
        out.append(
            Signal(
                available_at=at[i],
                side=1 if change > 0 else -1,
                stop_points=stop,
                target_points=None,
                exit_at=at[i] + hold_days * DAY,
                expires_at=at[i] + 60,
                reference_bid=close[i],
                tag="C14",
                trail_points=stop,
            )
        )
    return out


# --- R-04: scheduled fixing flows ----------------------------------------------------
# Calendar-timed windows around the Tokyo 9:55 JST and London 16:00 fixes. The side
# is "buy USD" (+1) or "sell USD" (-1), mapped per pair: long USDJPY, short EURUSD.


def _london_offset(day):
    """Hours London is ahead of UTC on ``day`` (summer time from the last Sunday of
    March to the last Sunday of October; the 01:00 UTC switch never touches our windows)."""
    start = date(day.year, 3, 31)
    end = date(day.year, 10, 31)
    start -= timedelta((start.weekday() + 1) % 7)
    end -= timedelta((end.weekday() + 1) % 7)
    return 1 if start <= day < end else 0


def _wall(day, hour, minute, offset_hours):
    """Epoch of a local wall-clock time on ``day`` given the local UTC offset."""
    moment = datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC)
    return int(moment.timestamp()) - offset_hours * 3600


def _gotobi_days(first, last):
    """Tokyo gotobi weekdays between two dates: the 5th, 10th, 15th, 20th, 25th and
    30th (last day of a shorter month), each moved back to the previous weekday."""
    out, year, month = set(), first.year, first.month
    while (year, month) <= (last.year, last.month):
        length = monthrange(year, month)[1]
        for target in (5, 10, 15, 20, 25, min(30, length)):
            d = date(year, month, target)
            while d.weekday() >= 5:
                d -= timedelta(1)
            if first <= d <= last:
                out.add(d)
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return sorted(out)


def _weekdays(first, last):
    d = first
    while d <= last:
        if d.weekday() < 5:
            yield d
        d += timedelta(1)


def _window_signals(series, windows, usd, atr_n, stop_atr, tag):
    """One time-exit signal per (start, end) window, sized by the last closed D1 ATR."""
    if not len(series):
        return []
    at, high, low, close = _daily(series)
    atr = _wilder_atr(high, low, close, atr_n)
    side = usd * {"USDJPY": 1, "EURUSD": -1}[series.symbol]  # buying USD
    first, last = series.minute[0], series.minute[-1]
    out = []
    for start, end in windows:
        if start < first or start > last:
            continue
        k = bisect(at, start + 1) - 1  # last D1 bar closed at or before the start
        if k < 0 or atr[k] is None:
            continue
        bid = _bid_at(series, start)
        if bid is None:
            continue
        out.append(
            Signal(
                available_at=start,
                side=side,
                stop_points=ceil(stop_atr * atr[k]),
                target_points=None,
                exit_at=end,
                expires_at=start + 600,
                reference_bid=bid,
                tag=tag,
            )
        )
    return out


def _span(series):
    """UTC dates covered by the series, padded a day each side for windows that
    start on the previous UTC date."""
    first = _utc(series.minute[0]).date() - timedelta(1)
    last = _utc(series.minute[-1]).date() + timedelta(1)
    return first, last


def c15_gotobi_runup(series, atr_n=20, stop_atr=0.5):
    if not len(series):
        return []
    windows = [  # 08:00 to 09:55 JST on the gotobi day
        (_wall(d, 8, 0, 9), _wall(d, 9, 55, 9)) for d in _gotobi_days(*_span(series))
    ]
    return _window_signals(series, windows, 1, atr_n, stop_atr, "C15")


def c16_gotobi_after_fix(series, atr_n=20, stop_atr=0.5):
    if not len(series):
        return []
    windows = [  # 10:00 to 13:00 JST on the gotobi day
        (_wall(d, 10, 0, 9), _wall(d, 13, 0, 9)) for d in _gotobi_days(*_span(series))
    ]
    return _window_signals(series, windows, -1, atr_n, stop_atr, "C16")


def c17_london_fix_runup(series, atr_n=20, stop_atr=0.5):
    if not len(series):
        return []
    windows = []
    for d in _weekdays(*_span(series)):
        offset = _london_offset(d)
        windows.append((_wall(d, 14, 30, offset), _wall(d, 15, 57, offset)))
    return _window_signals(series, windows, 1, atr_n, stop_atr, "C17")


def c18_after_london_fix(series, atr_n=20, stop_atr=1.0):
    if not len(series):
        return []
    windows = []
    for d in _weekdays(*_span(series)):
        start = _wall(d, 16, 5, _london_offset(d))
        windows.append((start, macro.new_york(d.isoformat(), 16, 30)))
    return _window_signals(series, windows, -1, atr_n, stop_atr, "C18")


# --- R-06: gold session split ----------------------------------------------------------
# XAUUSD only. Gold has tended to fall during the New York day session and rise
# overnight (Blose and Gondhalekar 2014; Blose, Gondhalekar and Kort 2018). Both
# windows close before the 17:00 New York rollover, so no swap is ever paid.


def _gold_window_signals(series, windows, side, atr_n, stop_atr, tag):
    """As ``_window_signals`` with a fixed side, for XAUUSD (no USD-side mapping)."""
    if not len(series) or series.symbol != "XAUUSD":
        return []
    at, high, low, close = _daily(series)
    atr = _wilder_atr(high, low, close, atr_n)
    first, last = series.minute[0], series.minute[-1]
    out = []
    for start, end in windows:
        if start < first or start > last:
            continue
        k = bisect(at, start + 1) - 1  # last D1 bar closed at or before the start
        if k < 0 or atr[k] is None:
            continue
        bid = _bid_at(series, start)
        if bid is None:
            continue
        out.append(
            Signal(
                available_at=start,
                side=side,
                stop_points=ceil(stop_atr * atr[k]),
                target_points=None,
                exit_at=end,
                expires_at=start + 600,
                reference_bid=bid,
                tag=tag,
            )
        )
    return out


def c22_gold_short_ny_day(series, atr_n=20, stop_atr=1.0):
    if not len(series):
        return []
    windows = [  # COMEX day session, 08:20 to 13:30 New York, every weekday
        (macro.new_york(d.isoformat(), 8, 20), macro.new_york(d.isoformat(), 13, 30))
        for d in _weekdays(*_span(series))
    ]
    return _gold_window_signals(series, windows, -1, atr_n, stop_atr, "C22")


def c23_gold_long_overnight(series, atr_n=20, stop_atr=1.0):
    if not len(series):
        return []
    windows = [  # 19:00 New York the evening before to 08:15 New York, weekday mornings
        (
            macro.new_york((d - timedelta(1)).isoformat(), 19, 0),
            macro.new_york(d.isoformat(), 8, 15),
        )
        for d in _weekdays(*_span(series))
    ]
    return _gold_window_signals(series, windows, 1, atr_n, stop_atr, "C23")


RULES = {
    "C01": c01_donchian_d1,
    "C02": c02_london_breakout,
    "C03": c03_rsi2_pullback_h1,
    "C04": c04_tsmom_weekly,
    "C05": c05_asian_fade,
    "C06": c06_carry_weekly,
    "C07": c07_event_continuation,
    "C08": c08_differential_momentum,
    "C09": c09_carry_with_trend,
    "C10": c10_event_fade,
    "C11": c11_donchian_ratchet,
    "C12": c12_h4_pullback_ratchet,
    "C13": c13_squeeze_breakout,
    "C14": c14_tsmom_trailing,
    "C15": c15_gotobi_runup,
    "C16": c16_gotobi_after_fix,
    "C17": c17_london_fix_runup,
    "C18": c18_after_london_fix,
    "C22": c22_gold_short_ny_day,
    "C23": c23_gold_long_overnight,
}

# Sources frozen with a candidate beyond the shared helpers (R-01 candidates have none).
_R02_SOURCES = (macro, macro_calendar)
DEPENDS = {cid: _R02_SOURCES for cid in ("C06", "C07", "C08", "C09", "C10")}
# Extra helper functions frozen with a candidate (R-01/R-02 hashes are unchanged).
_R04_HELPERS = (_window_signals, _bid_at, _span, _wall)
HELPERS = {
    "C12": (_ema,),
    "C15": (*_R04_HELPERS, _gotobi_days),
    "C16": (*_R04_HELPERS, _gotobi_days),
    "C17": (*_R04_HELPERS, _weekdays, _london_offset),
    "C18": (*_R04_HELPERS, _weekdays, _london_offset, macro.new_york, macro._us_dst),
    "C22": (_gold_window_signals, _bid_at, _span, _weekdays, macro.new_york, macro._us_dst),
    "C23": (_gold_window_signals, _bid_at, _span, _weekdays, macro.new_york, macro._us_dst),
}

BATCH_R01 = (
    Candidate(
        "C01",
        "Multi-week FX trends persist: a close beyond the 20-day range starts a move "
        "that lasts days; 2 ATR stop, 10-day time exit, no target.",
    ),
    Candidate(
        "C02",
        "London open resolves the quiet Asian range: the first 07-10 UTC M15 close "
        "beyond the 00-07 UTC range continues by about one range width before 16 UTC.",
    ),
    Candidate(
        "C03",
        "Short H1 pullbacks against the 200-hour trend revert: RSI(2) extremes in the "
        "trend direction recover about 1 ATR within 24 hours.",
    ),
    Candidate(
        "C04",
        "Time-series momentum at a weekly horizon: the 20-day return sign predicts the "
        "next week's direction (Monday close to Friday 20 UTC).",
    ),
    Candidate(
        "C05",
        "Asian-session (00-06 UTC) stretches beyond 2.5 sd (and 10 pips) from the mean "
        "of the last 20 M15 closes lack follow-through and revert before 07 UTC.",
    ),
)

BATCH_R02 = (
    Candidate(
        "C06",
        "Carry: holding the side with the higher policy rate earns the differential and "
        "is not offset by spot moves. Monday to Friday 20 UTC, only when the differential "
        "is at least 1 point; 3 ATR stop; dated financing (earned and paid).",
    ),
    Candidate(
        "C07",
        "Scheduled US releases (NFP and CPI at 08:30 New York, FOMC at 14:00) are absorbed "
        "slowly: a move of at least 0.25 D1 ATR from the pre-release price to 30 minutes "
        "after (90 for FOMC) continues over the next 20 hours; 0.5 ATR stop.",
    ),
    Candidate(
        "C08",
        "Policy divergence trends: the sign of the 91-day change in the policy-rate "
        "differential (at least 0.2 points) predicts the next week's direction.",
    ),
    Candidate(
        "C09",
        "Carry with trend: take the carry side only when the 20-day return agrees "
        "(the classic carry-plus-momentum filter); otherwise as C06.",
    ),
    Candidate(
        "C10",
        "Competing view to C07: the first 30 minutes after a scheduled US release (90 for "
        "FOMC) overshoot, and price returns to the pre-release level within 20 hours; "
        "0.5 ATR stop.",
    ),
)

BATCH_R03 = (
    Candidate(
        "C11",
        "Breakouts start multi-week trends that a ratchet captures: C01's entry (D1 close "
        "beyond the prior 20-day range; already seen with a 10-day time exit in R-01), "
        "2 ATR stop; at +2 ATR the stop moves to entry and each further 1 ATR moves stop and "
        "target up 1 ATR; 30-day maximum hold.",
    ),
    Candidate(
        "C12",
        "In an H4 trend (EMA50 vs EMA200), a close back through EMA20 after a pullback "
        "resumes the trend; 1.5 ATR(H4) stop, first target 1.5 ATR, then 1 ATR ratchet "
        "steps with a 1.5 ATR trail; 10-day maximum hold.",
    ),
    Candidate(
        "C13",
        "Volatility compression precedes expansion: when the prior 10-day range is below "
        "half its 60-day average, a D1 close outside it starts a move; stop at the other "
        "side of the box (at least 0.5 ATR), ratchet steps of one box width; 20-day hold.",
    ),
    Candidate(
        "C14",
        "Time-series momentum at a quarterly horizon: the 60-day return sign, entered at "
        "the Monday bar, with no target and a stop trailing 3 ATR D1 behind the best "
        "price; 8-week maximum hold.",
    ),
)

BATCH_R04 = (
    Candidate(
        "C15",
        "Tokyo gotobi fix run-up: on gotobi weekdays (5th, 10th, 15th, 20th, 25th, 30th or "
        "the month's last day, moved back to the previous weekday) importers buy USD at the "
        "9:55 JST fix and dealers pre-position, so USD rises from 08:00 to 09:55 JST; buy USD "
        "(long USDJPY, short EURUSD), time exit, 0.5 D1 ATR protective stop.",
    ),
    Candidate(
        "C16",
        "Tokyo gotobi fix unwind: on the same days the pre-fix USD buying reverses after the "
        "fix; sell USD from 10:00 to 13:00 JST, time exit, 0.5 D1 ATR protective stop.",
    ),
    Candidate(
        "C17",
        "London 16:00 fix run-up (Krohn, Mueller and Whelan 2024): USD appreciates into the "
        "WM/Refinitiv fix; buy USD every weekday from 14:30 to 15:57 London time, time exit, "
        "0.5 D1 ATR protective stop.",
    ),
    Candidate(
        "C18",
        "After the London fix USD depreciates through the New York afternoon (fix unwind, "
        "home-hours depreciation; Breedon and Ranaldo 2013); sell USD every weekday from "
        "16:05 London to 16:30 New York, before the rollover, time exit, 1.0 D1 ATR stop.",
    ),
)

BATCH_R06 = (
    Candidate(
        "C22",
        "Gold falls during the New York day session (Blose and Gondhalekar 2014: COMEX "
        "day returns negative, overnight positive, 1985-2012): sell XAUUSD every weekday "
        "from 08:20 to 13:30 New York, time exit, 1.0 D1 ATR protective stop; flat "
        "before the 17:00 rollover, so no swap.",
    ),
    Candidate(
        "C23",
        "The other half of the same split: gold rises overnight; buy XAUUSD from 19:00 "
        "New York the evening before to 08:15 New York on weekday mornings, time exit, "
        "1.0 D1 ATR protective stop; opened after and closed before the 17:00 rollover, "
        "so no swap.",
    ),
)

"""Causal January 2024 M5 admission. Only the registered development months may be read."""

import argparse
import hashlib
import json
from bisect import bisect_right
from collections import Counter, defaultdict, deque
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from fx_talanta.research.market_sessions import context
from tools.research.context_holidays import open_center_holiday

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "docs/evidence"
PLAN = EVIDENCE / "stable-session-plan-20261119.json"
CLOCK = EVIDENCE / "stable-clock-january-2024.json"
CALENDAR = EVIDENCE / "stable-calendar-january-2024.json"
FIVE = 300_000
DAY = 86_400_000
DELAY = 250
WARMUP = 1698796800000  # November 1, 2023 UTC
START = 1704067200000
STOP = 1706745600000
MONTHS = ("202311", "202312", "202401")
HOLIDAYS_2023 = {
    "TOKYO": {"2023-11-03", "2023-11-23"},
    "LONDON": {"2023-12-25", "2023-12-26"},
    "NEW_YORK": {"2023-11-23", "2023-12-25"},
}


def iso(ms):
    return datetime.fromtimestamp(ms / 1000, UTC).isoformat().replace("+00:00", "Z")


def millis(s):
    at = datetime.fromisoformat(s)
    if at.utcoffset() is None:
        raise ValueError("coverage timestamps require timezones")
    return int(at.timestamp() * 1000)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class Intervals:
    """Normalize a union of half-open intervals; never bridge an uncovered gap."""

    def __init__(self, ranges):
        self.spans = []
        for a, b in sorted(ranges):
            if a >= b:
                raise ValueError("empty/reversed input period")
            if self.spans and a <= self.spans[-1][1]:
                self.spans[-1] = (self.spans[-1][0], max(b, self.spans[-1][1]))
            else:
                self.spans.append((a, b))
        self.starts = [a for a, _ in self.spans]

    @classmethod
    def utc(cls, ranges):
        return cls((millis(a), millis(b)) for a, b in ranges)

    def end_at(self, instant):
        i = bisect_right(self.starts, instant) - 1
        if i < 0 or instant >= self.spans[i][1]:
            return instant
        return self.spans[i][1]

    def subtract(self, other):
        out = []
        for a, b in self.spans:
            for u, v in other.spans:
                if v <= a:
                    continue
                if u >= b:
                    break
                if u > a:
                    out.append((a, u))
                a = max(a, v)
                if a >= b:
                    break
            if a < b:
                out.append((a, b))
        return Intervals(out)


def session_grid():
    """Key each five-minute slot by its active centers and local minutes from open."""
    slots, trading_hours = {}, []
    for t in range(WARMUP, STOP, FIVE):
        instant = datetime.fromtimestamp(t / 1000, UTC)
        c = context(instant)
        if not c["active"]:
            continue
        day = instant.date().isoformat()
        key = tuple(c["minutes_since_open"].items())
        if instant.year == 2023:
            holiday = any(day in HOLIDAYS_2023[center] for center in c["active"])
        else:
            holiday = open_center_holiday(t) != 0.0
        slots[t] = (c["regime"], key, day, holiday)
        if not holiday:
            trading_hours.append((t, t + FIVE))
    return slots, Intervals(trading_hours)


def five_minute_metrics(clock_pair):
    """Compute only from registered development native files; no price imputation."""
    import pyarrow.parquet as pq

    blocks = {}
    files = clock_pair["native_files"]
    if set(files) != set(MONTHS):
        raise ValueError("unexpected quote months")
    for month in MONTHS:
        part = files[month]
        path = (ROOT / part["path"]).resolve()
        if path.parent != (ROOT / ".local/stable-session-clock").resolve():
            raise ValueError("unexpected native archive location")
        if digest(path) != part["sha256"]:
            raise ValueError("native quote digest changed")
        data = pq.read_table(path, columns=["timestamp", "bid", "ask"])
        stamps = data["timestamp"].to_numpy().astype("datetime64[ms]").astype("int64")
        bid = data["bid"].to_numpy()
        ask = data["ask"].to_numpy()
        left = int(datetime.strptime(month, "%Y%m").replace(tzinfo=UTC).timestamp()) * 1000
        right = dict(zip(MONTHS, (1701388800000, START, STOP), strict=True))[month]
        if (
            not len(stamps)
            or stamps[0] < left
            or stamps[-1] >= right
            or np.any(np.diff(stamps) < 0)
            or not (np.isfinite(bid).all() and np.isfinite(ask).all())
            or np.any((bid <= 0) | (ask < bid))
        ):
            raise ValueError("invalid timestamp, price or month")
        groups = stamps // FIVE
        cuts = np.r_[0, np.flatnonzero(np.diff(groups)) + 1, len(stamps)]
        for i, j in zip(cuts[:-1], cuts[1:], strict=True):
            t = int(groups[i]) * FIVE
            times = stamps[i:j]
            if (
                len(np.unique(times // 60_000)) != 5
                or times[0] - t > 60_000
                or t + FIVE - times[-1] > 60_000
                or np.any(np.diff(times) > 60_000)
            ):
                continue
            mid = (bid[i:j] + ask[i:j]) / 2
            blocks[t] = float(np.median(ask[i:j] - bid[i:j])), float(np.ptp(mid))
    return blocks


def evaluate(symbol, clock_pair, cal_pair, schedule, hours, horizon, metric_loader):
    clock = Intervals.utc(clock_pair["verified_utc"])
    calendar = Intervals.utc(cal_pair["covered_utc"]).subtract(
        Intervals.utc(cal_pair["excluded_utc"])
    )
    # First compute a price-independent ceiling. Even perfect bars cannot pass with
    # fewer than 20 prior comparable dates. Read prices only if they could affect a verdict.
    possible_history = defaultdict(lambda: deque(maxlen=20))
    max_prior_upper = 0
    pending = False
    for t, (_, key, day, holiday) in schedule.items():
        full = not holiday and min(calendar.end_at(t), clock.end_at(t)) >= t + FIVE
        hist = possible_history[key]
        if full:
            if t >= START:
                max_prior_upper = max(max_prior_upper, len(hist))
                pending |= len(hist) >= 20
            if not hist or hist[-1] != day:
                hist.append(day)
    metrics = metric_loader(clock_pair) if pending else {}
    history = defaultdict(lambda: deque(maxlen=20))
    streak = 0
    prev = None
    by_day, by_regime, failed = defaultdict(Counter), defaultdict(Counter), Counter()
    counts, grants = Counter(), []
    for t, (regime, key, day, holiday) in schedule.items():
        end, start = t + FIVE, t + DELAY
        # This decision follows the three preceding bars. The bar starting at t
        # may enter the next decision's baseline only after processing this one.
        last = min(clock.end_at(start), calendar.end_at(start), hours.end_at(start))
        limit = min(t + FIVE + DELAY, last - horizon)
        if t >= START:
            checks = {
                "clock_covers_holding_window": clock.end_at(start) > start + horizon,
                "calendar_clear_for_holding_window": calendar.end_at(start) > start + horizon,
                "session_open_for_holding_window": hours.end_at(start) > start + horizon,
            }
            names = ["evaluated_cutoffs", *(k for k, v in checks.items() if v)]
            if all(checks.values()):
                names.append("jointly_covered_cutoffs")
            if holiday or not checks["session_open_for_holding_window"]:
                reason = "holiday_or_insufficient_session_time"
            elif not checks["calendar_clear_for_holding_window"]:
                reason = "calendar_unknown_or_blackout"
            elif not checks["clock_covers_holding_window"]:
                reason = "clock_unverified"
            elif not pending:
                reason = "insufficient_verified_baseline"
            elif prev != (t, regime) or streak < 3:
                reason = "three_stable_bars_unavailable"
            else:
                reason = "eligible"
                names.append("eligible_cutoffs")
                grants.append((start, limit))
            failed[reason] += 1
            for name in names:
                counts[name] += 1
                by_day[day][name] += 1
                by_regime[regime][name] += 1
        full = not holiday and min(clock.end_at(t), calendar.end_at(t)) >= end
        value = metrics.get(t) if full else None
        past = history[key]
        stable = False
        if value is not None:
            if len(past) == 20:
                # 90th percentile nearest rank of twenty prior session dates.
                stable = all(value[i] <= sorted(v[i] for _, v in past)[17] for i in (0, 1))
            if past and past[-1][0] == day:
                raise ValueError("duplicate local slot on the same date")
            past.append((day, value))
        streak = (streak + 1 if prev == (t, regime) else 1) if stable else 0
        prev = (end, regime)
    if counts["eligible_cutoffs"] != sum(1 for a, b in grants if a < b):
        raise ValueError("admitted an empty holding window")
    return {
        "evaluated_cutoffs": counts["evaluated_cutoffs"],
        "eligible_cutoffs": counts["eligible_cutoffs"],
        "eligible_intervals_utc": [[iso(a), iso(b)] for a, b in Intervals(grants).spans],
        "clock_covers_holding_window": counts["clock_covers_holding_window"],
        "calendar_clear_for_holding_window": counts["calendar_clear_for_holding_window"],
        "jointly_covered_cutoffs": counts["jointly_covered_cutoffs"],
        "max_prior_comparable_dates_upper_bound_at_calendar_clock_covered_bars": max_prior_upper,
        "price_stability_evaluation_needed": bool(pending),
        "disposition_counts_first_reason": dict(failed),
        "by_day": dict(by_day),
        "by_regime": dict(by_regime),
    }


def run():
    plan, clocks, calendars = [json.loads(p.read_bytes()) for p in (PLAN, CLOCK, CALENDAR)]
    grid, hours = session_grid()
    return {
        "schema": "stable-session-eligibility/1",
        "plan_sha256": digest(PLAN),
        "clock_sha256": digest(CLOCK),
        "calendar_sha256": digest(CALENDAR),
        "basis": "Five-minute decision boundaries in named sessions during January 2024 UTC. "
        "Independent clock/calendar counts can overlap other vetoes. Baseline ceiling "
        "ignores all actual quote gaps and volatility, so it can only overstate support.",
        "pairs": {
            pair: evaluate(
                pair,
                clocks["pairs"][pair],
                calendars["pairs"][pair],
                grid,
                hours,
                policy["maximum_hold_minutes"] * 60_000,
                five_minute_metrics,
            )
            for pair, policy in plan["pairs"].items()
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    result = json.dumps(run(), indent=2) + "\n"
    if args.write:
        (EVIDENCE / "stable-session-eligibility.json").write_bytes(result.encode())
    else:
        print(result, end="")

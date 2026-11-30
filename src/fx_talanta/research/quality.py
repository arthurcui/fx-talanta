"""Data-quality report for a registered M1 dataset.

Reports coverage, gaps, spreads and price discontinuities per symbol and period.
The holdout is included only as integrity counts (coverage, gaps, spreads): no
price-path listings, so the report never previews holdout market behaviour.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

from fx_talanta.research import registry

WEEKEND_GAP_MINUTES = 30 * 60
HOLIDAY_GAP_MINUTES = 6 * 60
LONG_GAP_MINUTES = 15
JUMP_MULTIPLE = 25  # x median absolute M1 close-to-close move


def percentile(sorted_values, q):
    if not sorted_values:
        return None
    index = min(len(sorted_values) - 1, max(0, round(q * (len(sorted_values) - 1))))
    return sorted_values[index]


def iso(epoch):
    return datetime.fromtimestamp(epoch, UTC).strftime("%Y-%m-%d %H:%M")


def gaps(series):
    """Classify interruptions between consecutive minutes."""
    out = {"weekend": 0, "holiday_or_closure": [], "intraday_long": [], "intraday_short": 0}
    m = series.minute
    for i in range(1, len(m)):
        missing = (m[i] - m[i - 1]) // 60 - 1
        if missing <= 0:
            continue
        start = datetime.fromtimestamp(m[i - 1] + 60, UTC)
        spans_weekend = start.weekday() == 4 and start.hour >= 19 and missing >= WEEKEND_GAP_MINUTES
        item = {"from": iso(m[i - 1] + 60), "missing_minutes": missing}
        if spans_weekend and missing <= 60 * 60:
            out["weekend"] += 1
        elif missing >= HOLIDAY_GAP_MINUTES:
            out["holiday_or_closure"].append(item)
        elif missing > LONG_GAP_MINUTES:
            out["intraday_long"].append(item)
        else:
            out["intraday_short"] += 1
    out["intraday_long"].sort(key=lambda x: -x["missing_minutes"])
    out["intraday_long_count"] = len(out["intraday_long"])
    out["intraday_long"] = out["intraday_long"][:20]
    return out


def spreads(series):
    values = [series.ask_close[i] - series.bid_close[i] for i in range(len(series))]
    ordered = sorted(values)
    by_hour = defaultdict(list)
    by_year = defaultdict(list)
    for i, value in enumerate(values):
        moment = datetime.fromtimestamp(series.minute[i], UTC)
        by_hour[moment.hour].append(value)
        by_year[moment.year].append(value)

    def summary(items):
        items = sorted(items)
        return {
            "p50": percentile(items, 0.5),
            "p90": percentile(items, 0.9),
            "p99": percentile(items, 0.99),
        }

    median = percentile(ordered, 0.5) or 0
    return {
        "unit": "points",
        "p50": median,
        "p90": percentile(ordered, 0.9),
        "p99": percentile(ordered, 0.99),
        "max": ordered[-1] if ordered else None,
        "non_positive": sum(v <= 0 for v in values),
        "above_10x_median": sum(v > 10 * max(median, 1) for v in values),
        "by_utc_hour": {h: summary(v) for h, v in sorted(by_hour.items())},
        "by_year": {y: summary(v) for y, v in sorted(by_year.items())},
    }


def jumps(series, list_examples):
    m, close, open_ = series.minute, series.bid_close, series.bid_open
    moves = sorted(abs(close[i] - close[i - 1]) for i in range(1, len(m)))
    median = max(percentile(moves, 0.5) or 1, 1)
    found = []
    for i in range(1, len(m)):
        jump = abs(open_[i] - close[i - 1])
        if jump > JUMP_MULTIPLE * median:
            found.append(
                {
                    "at": iso(m[i]),
                    "points": jump,
                    "after_gap_minutes": (m[i] - m[i - 1]) // 60 - 1,
                }
            )
    found.sort(key=lambda x: -x["points"])
    report = {
        "median_abs_m1_move_points": median,
        "threshold_points": JUMP_MULTIPLE * median,
        "count": len(found),
        "after_gap": sum(f["after_gap_minutes"] > 0 for f in found),
    }
    if list_examples:
        report["largest"] = found[:15]
    return report


def daily(series):
    days = defaultdict(int)
    for minute in series.minute:
        days[minute // 86_400] += 1
    years = defaultdict(lambda: {"minutes": 0, "days_with_data": 0, "thin_days": 0})
    for day, count in days.items():
        year = datetime.fromtimestamp(day * 86_400, UTC).year
        years[year]["minutes"] += count
        years[year]["days_with_data"] += 1
        weekday = datetime.fromtimestamp(day * 86_400, UTC).weekday()
        if weekday < 5 and count < 600:
            years[year]["thin_days"] += 1
    return dict(sorted(years.items()))


def build(reg):
    report = {
        "schema": "fx-talanta-dataset-quality/1",
        "dataset_id": reg.dataset_id,
        "periods": reg.body["periods"],
        "limitations": reg.body["limitations"],
        "symbols": {},
    }
    for symbol in sorted(reg.body["symbols"]):
        full = reg.full_series(symbol)
        out = {}
        for period in registry.PERIODS:
            start, end = reg.window(period)
            series = full.slice(start, end)
            out[period] = {
                "first_minute": iso(series.minute[0]) if len(series) else None,
                "last_minute": iso(series.minute[-1]) if len(series) else None,
                "minutes": len(series),
                "by_year": daily(series),
                "gaps": gaps(series),
                "spreads": spreads(series),
                "jumps": jumps(series, list_examples=period != "holdout"),
            }
        report["symbols"][symbol] = out
    return report


def markdown(report):
    lines = [
        f"# Dataset quality: `{report['dataset_id'][:16]}`",
        "",
        "Vendor M1 history for research screening; not qualification evidence.",
        "",
        "| Symbol | Period | Minutes | Spread p50/p90/p99 (pts) | Non-positive spreads "
        "| Long intraday gaps | Closures >6h | Jumps |",
        "| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |",
    ]
    for symbol, periods in report["symbols"].items():
        for period, item in periods.items():
            s, g = item["spreads"], item["gaps"]
            lines.append(
                f"| {symbol} | {period} | {item['minutes']:,} | "
                f"{s['p50']}/{s['p90']}/{s['p99']} | {s['non_positive']} | "
                f"{g['intraday_long_count']} | {len(g['holiday_or_closure'])} | "
                f"{item['jumps']['count']} |"
            )
    lines += ["", "## Thin weekdays (< 600 minutes) by year", ""]
    for symbol, periods in report["symbols"].items():
        for period, item in periods.items():
            thin = {y: v["thin_days"] for y, v in item["by_year"].items() if v["thin_days"]}
            if thin:
                lines.append(f"- {symbol} {period}: {thin}")
    lines += ["", "## Spread by UTC hour (development, p50 points)", ""]
    for symbol, periods in report["symbols"].items():
        hours = periods["development"]["spreads"]["by_utc_hour"]
        lines.append(f"- {symbol}: " + ", ".join(f"{h}h={v['p50']}" for h, v in hours.items()))
    return "\n".join(lines) + "\n"


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--registration", required=True, help="registration folder")
    p.add_argument("--data", required=True, help="history data root")
    args = p.parse_args(argv)
    reg = registry.Registered(args.registration, args.data)
    report = build(reg)
    folder = Path(args.registration)
    (folder / "quality.json").write_text(json.dumps(report, indent=2) + "\n")
    (folder / "quality.md").write_text(markdown(report))
    print(markdown(report))


if __name__ == "__main__":
    main()

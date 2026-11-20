"""Audit frozen EUR/USD CPI decision changes and matched non-CPI clock controls."""

import argparse
import csv
import gzip
import json
from datetime import datetime, timedelta
from math import fsum, isclose
from pathlib import Path
from statistics import median

from fx_talanta.research.market_sessions import zone
from tools.research.discovery_extract import save, sha

EVIDENCE = Path(__file__).resolve().parents[2] / "docs/evidence"
FOCUS = ("2022-08-10", "2022-09-13", "2025-06-11")
PANELS = {
    "earlier": ("2020-01-01", "2024-01-01", "earlier_replication"),
    "primary": ("2024-01-01", "2025-10-01", "primary"),
}


def summarize(rows):
    return dict(
        dates=len(rows),
        changed=sum(r["changed"] for r in rows),
        median_absolute_initial_pips=median(abs(r["initial_pips"]) for r in rows),
        median_absolute_remaining_pips=median(abs(r["remaining_pips"]) for r in rows),
        median_estimated_cost_pips=median(r["estimated_cost_pips"] for r in rows),
        benchmark_net_pips=fsum(r["benchmark_net_pips"] for r in rows),
        challenger_net_pips=fsum(r["challenger_net_pips"] for r in rows),
        incremental_net_pips=fsum(r["incremental_net_pips"] for r in rows),
        incremental_stressed_pips=fsum(r["incremental_stressed_pips"] for r in rows),
    )


def comparison(panel, pair):
    rows = []
    for f in pair["forecasts"]:
        b, c = f["reaction"], f["reaction_plus_surprise"]
        if f["state"] != "FORECAST" or f["remaining_mid_pips"] is None:
            raise ValueError("diagnosis requires resolved frozen forecasts")
        cost = f["prospective_cost_pips"]
        row = dict(
            date=f["release_utc"][:10],
            release_utc=f["release_utc"],
            panel=panel,
            prior_fit_events=f["prior_resolved_events"],
            surprise_pp=f["surprise_percentage_points"],
            initial_pips=f["initial_reaction_pips"],
            initial_scaled=f["initial_reaction_pips"] / f["scale_pips"],
            remaining_pips=f["remaining_mid_pips"],
            remaining_scaled=f["remaining_mid_pips"] / f["scale_pips"],
            estimated_cost_pips=cost,
            benchmark_gross_pips=b["forecast_pips"],
            challenger_gross_pips=c["forecast_pips"],
            benchmark_cost_margin_pips=abs(b["forecast_pips"]) - cost,
            challenger_cost_margin_pips=abs(c["forecast_pips"]) - cost,
            benchmark_action=b["action"],
            challenger_action=c["action"],
            changed=b["action"] != c["action"],
            benchmark_net_pips=b["net_pips"],
            challenger_net_pips=c["net_pips"],
            incremental_net_pips=c["net_pips"] - b["net_pips"],
            incremental_stressed_pips=c["stressed_net_pips"] - b["stressed_net_pips"],
        )
        rows.append(row)
    if not isclose(
        fsum(r["incremental_net_pips"] for r in rows) / len(rows),
        pair["surprise_minus_reaction"]["net_pips"]["mean"],
        abs_tol=1e-10,
    ):
        raise ValueError("incremental economics differ from frozen evidence")
    return rows


def offsets(utc):
    return tuple(utc.astimezone(zone(z)).utcoffset() for z in ("America/New_York", "Europe/London"))


def matched_clock_controls(rows, releases, minutes_path, first):
    """Controls use historical dates and time zones only. No outcome or range matching."""
    matches, wanted = {}, set()
    for row in rows:
        t = datetime.fromisoformat(row["release_utc"])
        earlier = [t - timedelta(weeks=i) for i in range(1, 5)]
        earlier = [
            d
            for d in earlier
            if d.date().isoformat() >= first
            and d.date().isoformat() not in releases
            and offsets(d) == offsets(t)
        ]
        matches[t] = earlier
        for day in [t, *earlier]:
            clock = int(day.timestamp() * 1000)
            wanted.update((clock + 60_000, clock + 61 * 60_000))
    intervals = {}
    with gzip.open(minutes_path, "rt", encoding="utf-8", newline="") as stream:
        for minute in csv.DictReader(stream):
            end = int(minute["at_ms"])
            if end not in wanted:
                continue
            if end in intervals:
                raise ValueError("duplicate development minute")
            # The original one-minute buckets are shifted 250 ms before their end label.
            intervals[end] = (float(minute["mid_high"]) - float(minute["mid_low"])) / 0.0001
    results = []
    for t, earlier in sorted(matches.items()):

        def window(d, intervals=intervals):
            at = int(d.timestamp() * 1000)
            return intervals.get(at + 60_000), intervals.get(at + 61 * 60_000)

        event_start, event_later = window(t)
        controls = []
        for d in earlier:
            c0, c60 = window(d)
            if None not in (c0, c60):
                controls.append(dict(date=d.date().isoformat(), at_release=c0, at_plus60=c60))
        results.append(
            dict(
                day=t.date().isoformat(),
                london_ny_offsets_hours=[v.total_seconds() / 3600 for v in reversed(offsets(t))],
                first_minute_range_pips=event_start,
                plus60_minute_range_pips=event_later,
                controls=controls,
                control_median_first_pips=median(c["at_release"] for c in controls)
                if controls
                else None,
                control_median_plus60_pips=median(c["at_plus60"] for c in controls)
                if controls
                else None,
            )
        )
    return results


def clock_summary(rows):
    matched = [
        r
        for r in rows
        if r["controls"]
        and None not in (r["first_minute_range_pips"], r["plus60_minute_range_pips"])
    ]
    return dict(
        dates=len(rows),
        matched=len(matched),
        matched_control_windows=sum(len(r["controls"]) for r in matched),
        event_median_first_pips=median(r["first_minute_range_pips"] for r in matched),
        event_median_plus60_pips=median(r["plus60_minute_range_pips"] for r in matched),
        control_median_first_pips=median(r["control_median_first_pips"] for r in matched),
        control_median_plus60_pips=median(r["control_median_plus60_pips"] for r in matched),
        event_plus60_larger_than_own_first=sum(
            r["plus60_minute_range_pips"] > r["first_minute_range_pips"] for r in matched
        ),
        event_plus60_larger_than_own_matched_controls=sum(
            r["plus60_minute_range_pips"] > r["control_median_plus60_pips"] for r in matched
        ),
    )


def main(primary, earlier, output):
    sources, rows, clocks = {}, [], []
    for tag, root in (("earlier", earlier), ("primary", primary)):
        result = EVIDENCE / f"data-driven-cpi-results-{tag}-20261119.json"
        catalog = EVIDENCE / f"data-driven-cpi-surveys-{tag}-20261119.json"
        minutes = root / "EURUSD-minutes.csv.gz"
        first, end, panel = PANELS[tag]
        d = json.loads(result.read_bytes())
        p = next(p for p in d["pair_results"] if p["symbol"] == "EURUSD")
        h = sha(minutes)
        if (
            h != p["input_sha256"][minutes.name]
            or d["events_sha256"] != sha(catalog)
            or d["development"] != dict(start=first + "T00:00:00Z", end=end + "T00:00:00Z")
            or d["panel"] != panel
            or d["trading_enabled"]
        ):
            raise ValueError("unexpected source or development scope")
        sources[tag] = dict(
            results_sha256=sha(result), ledger_sha256=sha(catalog), minutes_sha256=h
        )
        observations = comparison(tag, p)
        rows.extend(observations)
        official = set(json.loads(catalog.read_bytes())["official_release_dates"])
        clocks.extend(matched_clock_controls(observations, official, minutes, first))

    focus = [r for r in rows if r["date"] in FOCUS]
    if len(rows) != 38 or len(focus) != 3:
        raise ValueError("unexpected frozen study")
    similar = {}
    for row in focus:
        same_surprise = [r for r in rows if r != row and r["surprise_pp"] == row["surprise_pp"]]
        similar[row["date"]] = {
            "absolute_remaining_pips_rank_all": 1
            + sum(abs(r["remaining_pips"]) > abs(row["remaining_pips"]) for r in rows),
            "all_exact_surprise_peers_nearest_first": [
                r["date"]
                for r in sorted(
                    same_surprise,
                    key=lambda r: (abs(r["initial_scaled"] - row["initial_scaled"]), r["date"]),
                )
            ],
        }
    save(
        output,
        dict(
            schema="eurusd-cpi-concentration-controls/1",
            checker_sha256=sha(__file__),
            sources=sources,
            methods=(
                "Post-hoc descriptive only. One row per original scored date. Same-surprise "
                "neighbors use distance in the frozen volatility-scaled initial reaction. "
                "Clock controls use up to four preceding non-CPI weeks within the panel at the "
                "same weekday, UTC time and New York/London offsets, requiring observed minute "
                "bars at both comparison times. Control medians give equal weight to each "
                "release. No filter on other macro announcements, equity holidays or outcomes."
            ),
            rows=rows,
            similar=similar,
            groups={
                "focus_three": summarize(focus),
                "other_35": summarize([r for r in rows if r["date"] not in FOCUS]),
                "other_action_changes": summarize(
                    [r for r in rows if r["changed"] and r["date"] not in FOCUS]
                ),
                "identical_actions": summarize([r for r in rows if not r["changed"]]),
            },
            controls=clocks,
            control_groups={
                "focus_three": clock_summary([r for r in clocks if r["day"] in FOCUS]),
                "london_summer": clock_summary(
                    [r for r in clocks if r["london_ny_offsets_hours"][0] == 1]
                ),
                "london_winter": clock_summary(
                    [r for r in clocks if r["london_ny_offsets_hours"][0] == 0]
                ),
            },
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("primary", "earlier", "output"):
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    main(args.primary, args.earlier, args.output)

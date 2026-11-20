"""Describe scored EUR/USD CPI paths using pinned development minutes and the frozen endpoint."""

import argparse
import csv
import gzip
import json
import math
from datetime import datetime
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

from tools.research.discovery_extract import ms, save, sha

EVIDENCE = Path(__file__).resolve().parents[2] / "docs/evidence"
MINUTE = 60_000
PIP = 0.0001
CASES = {"2022-08-10", "2022-09-13", "2025-06-11"}
BEFORE = (0, 1, 5, 15)
AFTER = (5, 15, 30, 60)
PANELS = {"earlier": ("2020-01-01", "2024-01-01"), "primary": ("2024-01-01", "2025-10-01")}


def pip_change(start, end):
    return None if start is None or end is None else round((end - start) / PIP, 6)


def clock_windows(marks, clock):
    moves = {}
    for k in range(-90, 90):
        left = marks.get(clock + k * MINUTE, {})
        right = marks.get(clock + (k + 1) * MINUTE, {})
        move = pip_change(left.get("mid"), right.get("mid"))
        if move is not None:
            moves[k] = move
    first = max(moves, key=lambda k: abs(moves[k])) if moves else None
    report = dict(
        resolved_minutes=len(moves),
        largest_close_move_interval_start_minutes=first,
        largest_close_move_pips=moves.get(first),
        windows={},
    )
    for k in (-60, 0, 60):
        part = [marks.get(clock + (k + j) * MINUTE) for j in range(1, 6)]
        report["windows"][str(k)] = None
        if any(row is None for row in part):
            continue
        report["windows"][str(k)] = dict(
            first_minute_change_pips=moves.get(k),
            five_minute_change_pips=pip_change(
                marks.get(clock + k * MINUTE, {}).get("mid"), part[-1]["mid"]
            ),
            five_minute_range_pips=pip_change(
                min(r["low"] for r in part), max(r["high"] for r in part)
            ),
            five_minute_quotes=sum(r["quotes"] for r in part),
        )
    return report


def collect(panel, prepared):
    receipt_path = EVIDENCE / f"data-driven-cpi-results-{panel}-20261119.json"
    receipt = json.loads(receipt_path.read_bytes())
    start, end = PANELS[panel]
    bounds = receipt["development"]
    if [bounds[k] for k in ("start", "end")] != [v + "T00:00:00Z" for v in (start, end)]:
        raise ValueError("development boundaries differ from the pinned study")
    pair = next(p for p in receipt["pair_results"] if p["symbol"] == "EURUSD")
    if pair["horizon_minutes"] != 60 or receipt["trading_enabled"]:
        raise ValueError("unexpected study mode or horizon")
    minutes = prepared / "EURUSD-minutes.csv.gz"
    if sha(minutes) != pair["input_sha256"][minutes.name]:
        raise ValueError("unexpected market input")
    events = pair["forecasts"]
    clocks = [ms(e["release_utc"]) for e in events]
    wanted = {
        clock + offset * MINUTE - week * 7 * 1440 * MINUTE
        for clock in clocks
        for week in (0, 1)
        for offset in range(-90, 91)
    }
    if min(wanted) < ms(bounds["start"]) or max(wanted) + MINUTE >= ms(bounds["end"]):
        raise ValueError("requested mark crosses development boundary")
    marks = {}
    with gzip.open(minutes, "rt", newline="", encoding="utf8") as src:
        for row in csv.DictReader(src):
            at = int(row["at_ms"])
            if at not in wanted:
                continue
            if at in marks:
                raise ValueError("duplicate minute")
            bid, ask = float(row["bid"]), float(row["ask"])
            age = at - int(row["last_ms"])
            ahead = int(row["exit_first_ms"]) - at
            marks[at] = {
                "mid": (bid + ask) / 2 if 250 <= age <= MINUTE else None,
                "spread": (ask - bid) / PIP,
                "quotes": int(row["rows"]),
                "high": float(row["mid_high"]),
                "low": float(row["mid_low"]),
                "exit": (float(row["exit_bid"]) + float(row["exit_ask"])) / 2
                if 0 <= ahead < MINUTE
                else None,
            }
    rows = []
    for event, clock in zip(events, clocks, strict=True):
        at = ms(event["decision_utc"])
        if at != clock + 15 * MINUTE:
            raise ValueError("unexpected decision lag")
        entry, ref = marks[at]["mid"], marks[clock]["mid"]
        initial = {
            str(k): pip_change(ref, marks.get(clock + k * MINUTE, {}).get("mid"))
            for k in BEFORE[1:]
        }
        later = {
            str(k): pip_change(
                entry, marks.get(at + k * MINUTE, {}).get("exit" if k == 60 else "mid")
            )
            for k in AFTER
        }
        if not (
            math.isclose(initial["15"], event["initial_reaction_pips"], abs_tol=1e-6)
            and math.isclose(later["60"], event["remaining_mid_pips"], abs_tol=1e-6)
            and math.isclose(
                marks[at]["spread"], 2 * event["prospective_entry_half_spread_pips"], abs_tol=1e-8
            )
        ):
            raise ValueError("reference, entry, spread or endpoint differs from frozen record")
        rows.append(
            dict(
                date=event["release_utc"][:10],
                embargo_utc_hour=datetime.fromisoformat(event["release_utc"]).hour,
                london_summer=bool(
                    datetime.fromisoformat(event["release_utc"])
                    .astimezone(ZoneInfo("Europe/London"))
                    .dst()
                ),
                surprise_pp=event["surprise_percentage_points"],
                from_prerelease_mid_pips=initial,
                entry_spread_pips=round(marks[at]["spread"], 6),
                prospective_round_trip_cost_pips=round(event["prospective_cost_pips"], 6),
                from_decision_mid_pips=later,
                event_clocks=clock_windows(marks, clock),
                previous_week_same_utc_clocks=clock_windows(marks, clock - 7 * 1440 * MINUTE),
                realized_round_trip_cost_pips=round(-sum(event["observed_net_pips"]) / 2, 6),
            )
        )
    return dict(study_sha256=sha(receipt_path), minute_sha256=sha(minutes), events=rows)


def describe(rows):
    return dict(
        dates=len(rows),
        initial_absolute_median_pips=median(abs(r["from_prerelease_mid_pips"]["15"]) for r in rows),
        remaining_absolute_median_pips=median(abs(r["from_decision_mid_pips"]["60"]) for r in rows),
        median_entry_spread_pips=median(r["entry_spread_pips"] for r in rows),
        median_realized_cost_pips=median(r["realized_round_trip_cost_pips"] for r in rows),
    )


def timing_summary(rows, key):
    source = [r[key] for r in rows]
    peaks = [s["largest_close_move_interval_start_minutes"] for s in source]
    windows = {}
    for k in ("-60", "0", "60"):
        valid = [s["windows"][k] for s in source if s["windows"][k] is not None]
        windows[k] = dict(
            count=len(valid),
            median_5m_range_pips=median(w["five_minute_range_pips"] for w in valid),
            median_quotes_per_5m=median(w["five_minute_quotes"] for w in valid),
        )
    return dict(
        dates=len(rows),
        peaks_at_zero=sum(k == 0 for k in peaks),
        peaks_at_plus_60=sum(k == 60 for k in peaks),
        peaks_at_plus_60_to_65=sum(k is not None and 60 <= k <= 65 for k in peaks),
        windows=windows,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("earlier", "primary", "output"):
        parser.add_argument("--" + key, required=True, type=Path)
    args = parser.parse_args()
    panels = {panel: collect(panel, getattr(args, panel)) for panel in PANELS}
    rows = [r for info in panels.values() for r in info["events"]]
    if {r["date"] for r in rows if r["date"] in CASES} != CASES:
        raise ValueError("missing case")
    save(
        args.output,
        dict(
            schema="cpi-eurusd-checkpoint-diagnosis/1",
            program_sha256=sha(__file__),
            scope="Descriptive. Case dates were chosen for their large incremental outcomes.",
            marks=(
                "Signed EUR/USD midpoint change in pips. Positive means stronger EUR. "
                "Initial 1/5/15-minute marks precede the study's modeled 08:45 decision. "
                "Remaining 5/15/30/60-minute marks follow that decision under the vendor-clock "
                "assumption. Interior marks use "
                "the previous minute's last quote, with the frozen 250ms processing lag, "
                "and exclude quotes over 60s old. Final mark uses the frozen first exit quote."
            ),
            clock_check=(
                "Relative to the BLS embargo using the stored HistData UTC mapping. Each 5m "
                "window starts 250ms before its nominal boundary. Previous-week controls use "
                "the same UTC weekday/time and can include other news. Largest 1m close movement "
                "uses 180 equal minute intervals, ignoring missing marks. A price spike alone "
                "does not establish clock accuracy or news causation."
            ),
            panels=panels,
            influential=describe([r for r in rows if r["date"] in CASES]),
            other_forward_dates=describe([r for r in rows if r["date"] not in CASES]),
            season_checks={
                name: {
                    key: timing_summary(group, key)
                    for key in ("event_clocks", "previous_week_same_utc_clocks")
                }
                for name, group in (
                    ("us_daylight", [r for r in rows if r["embargo_utc_hour"] == 12]),
                    ("us_standard", [r for r in rows if r["embargo_utc_hour"] == 13]),
                    ("london_summer", [r for r in rows if r["london_summer"]]),
                    (
                        "us_daylight_london_standard",
                        [r for r in rows if r["embargo_utc_hour"] == 12 and not r["london_summer"]],
                    ),
                )
            },
        ),
    )

"""Independently refit the two frozen CPI models from retained development observations."""

import argparse
import hashlib
import json
import math
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from statistics import fmean, pstdev

ARMS = ("reaction", "reaction_plus_surprise")


def clock(value):
    when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if when.utcoffset() != timedelta(0):
        raise ValueError("expected a UTC timestamp")
    return round(when.timestamp() * 1000)


def same(observed, expected):
    if expected is None:
        if observed is not None:
            raise ValueError("unexpected value for missing observation")
    elif not math.isclose(observed, expected, rel_tol=1e-9, abs_tol=1e-9):
        raise ValueError(f"scalar comparison differs: {observed} vs {expected}")


def standardize(value, center, spread):
    return max(-10, min(10, (value - center) / spread))


def scalar_fit(history, raw, width):
    """Solve centered one- or two-regressor normal equations with mean-loss ridge."""
    n = len(history)
    columns = [[x[j] for x, _ in history] for j in range(width)]
    center = [fmean(v) for v in columns]
    spread = [s if s >= 1e-10 else 1.0 for s in map(pstdev, columns)]
    z = [
        [standardize(v, m, s) for v in col]
        for col, m, s in zip(columns, center, spread, strict=True)
    ]
    zmean = list(map(fmean, z))
    xc = [[v - m for v in col] for col, m in zip(z, zmean, strict=True)]
    y = [v for _, v in history]
    ymean = fmean(y)
    rhs = [math.fsum(v * (t - ymean) for v, t in zip(col, y, strict=True)) for col in xc]
    diag = [math.fsum(v * v for v in col) + n for col in xc]
    if width == 1:
        slopes = [rhs[0] / diag[0]]
    else:
        cross = math.fsum(a * b for a, b in zip(*xc, strict=True))
        det = diag[0] * diag[1] - cross * cross
        slopes = [
            (rhs[0] * diag[1] - rhs[1] * cross) / det,
            (rhs[1] * diag[0] - rhs[0] * cross) / det,
        ]
    intercept = ymean - math.fsum(b * m for b, m in zip(slopes, zmean, strict=True))
    prediction = intercept + math.fsum(
        b * standardize(v, m, s)
        for b, v, m, s in zip(slopes, raw[:width], center, spread, strict=True)
    )
    return center, spread, [intercept, *slopes], prediction


def verify_arm(history, raw, scale, gross, base, stress, cost, arm, width):
    centers, sds, weights, normalized = scalar_fit(history, raw, width)
    for key, values in (("fit_mean", centers), ("fit_sd", sds), ("weights", weights)):
        for observed, expected in zip(arm[key], values, strict=True):
            same(observed, expected)
    forecast = normalized * scale
    same(arm["forecast_pips"], forecast)
    action = "LONG" if forecast > cost else "SHORT" if -forecast > cost else "WAIT"
    if arm["action"] != action:
        raise ValueError("reconstructed action differs")
    idx = int(action == "SHORT")
    realized = None if base is None else base[idx]
    stressed = None if stress is None else stress[idx]
    if action == "WAIT":
        realized = stressed = 0.0
    err = None if gross is None else ((forecast - gross) / scale) ** 2
    same(arm["forecast_error_squared"], err)
    same(arm["net_pips"], realized)
    same(arm["stressed_net_pips"], stressed)
    return action, err, realized, stressed


def verify_summary(pair, scores):
    for i, arm in enumerate(ARMS):
        expected = pair["summary"][arm]
        group = [row[1][i] for row in scores]
        actions = [a for a in group if a[0] != "WAIT"]
        closed = [a for a in actions if a[1] is not None]
        known = [a for a in group if a[1] is not None]
        for k, v in {
            "forecasts": len(group),
            "resolved_forecasts": len(known),
            "selected": len(actions),
            "resolved_signals": len(closed),
            "unresolved_signals": len(actions) - len(closed),
            "mse": mean_column(known, 1),
            "net_per_resolved_signal_pips": mean_column(closed, 2),
            "stress_per_resolved_signal_pips": mean_column(closed, 3),
            "net_per_resolved_forecast_pips": mean_column(known, 2),
            "stress_per_resolved_forecast_pips": mean_column(known, 3),
            "total_observed_net_pips": math.fsum(a[2] for a in closed),
            "total_observed_stressed_pips": math.fsum(a[3] for a in closed),
        }.items():
            same(expected[k], v)
    common = [(date, a) for date, a in scores if a[0][1] is not None]
    for i, key in enumerate(("forecast_error_squared", "net_pips", "stressed_net_pips"), 1):
        delta = pair["surprise_minus_reaction"][key]
        values = [s[1][i] - s[0][i] for _, s in common]
        same(delta["n"], len(values))
        same(delta["mean"], fmean(values) if values else None)
        by_quarter = {}
        for (date, _), value in zip(common, values, strict=True):
            by_quarter.setdefault(f"{date[:4]}-Q{(int(date[5:7]) + 2) // 3}", []).append(value)
        assert set(by_quarter) == set(delta["by_quarter"])
        for q, group in by_quarter.items():
            same(delta["by_quarter"][q]["events"], len(group))
            same(delta["by_quarter"][q]["mean"], fmean(group))
        if len(values) > 1:
            leave_one = [fmean(values[:j] + values[j + 1 :]) for j in range(len(values))]
            same(delta["leave_one_date_out_mean_range"][0], min(leave_one))
            same(delta["leave_one_date_out_mean_range"][1], max(leave_one))
        elif delta["leave_one_date_out_mean_range"] is not None:
            raise ValueError("leave-one interval requires at least two dates")


def mean_column(rows, index):
    return fmean(row[index] for row in rows) if rows else None


def verify_pair(pair, start, end):
    audit, forecasts = pair["audit"], pair["forecasts"]
    expected_horizon = {"EURUSD": 60, "USDJPY": 30}[pair["symbol"]]
    assert pair["horizon_minutes"] == expected_horizon
    times = [clock(r["release_utc"]) for r in audit]
    assert len(set(times)) == len(times) and sorted(times) == times
    assert all(start <= t < end for t in times)
    assert dict(Counter(r["state"] for r in audit)) == pair["state_counts"]
    by_date = {r["release_utc"]: r for r in forecasts}
    assert len(by_date) == len(forecasts)
    history, ends, scores = [], [], []
    cost_checks, realized_checks = 0, 0
    for t, row in zip(times, audit, strict=True):
        label, state = row["release_utc"], row["state"]
        if state in (
            "NO_VERIFIED_CONSENSUS",
            "MISSING_PRE_RELEASE_REFERENCE",
            "INELIGIBLE_FIRST_DECISION",
        ):
            assert label not in by_date
            continue
        assert state in ("FORECAST", "FIT_WARMUP", "INSUFFICIENT_PRIOR_COST_HISTORY")
        boundary = clock(row["decision_utc"])
        assert boundary == ((t + 60_250 + 899_999) // 900_000) * 900_000
        maturity = row["target_end_ms"]
        assert maturity == boundary + (expected_horizon + 1) * 60_000 and maturity < end
        assert all(m < t for m in ends)
        assert row["prior_resolved_events"] == len(history)
        scale = row["scale_pips"]
        assert scale > 0
        raw = [row["initial_reaction_pips"] / scale, row["surprise_percentage_points"]]
        gross = row["remaining_mid_pips"]
        base, stress = row["observed_net_pips"], row["observed_stressed_net_pips"]
        if gross is None:
            assert base is None and stress is None
        else:
            observed_cost = -fmean(base)
            assert observed_cost >= 0
            for i, sign in enumerate((1, -1)):
                same(base[i], sign * gross - observed_cost)
                same(stress[i], sign * gross - 2 * observed_cost)
            realized_checks += 1
        cost = row["prospective_cost_pips"]
        if cost is not None:
            assert row["cost_fit_end_max_ms"] < t and cost >= 0
            assert row["prior_exit_spread_allowance_pips"] >= 0
            same(
                cost,
                row["prospective_entry_half_spread_pips"]
                + row["prior_exit_spread_allowance_pips"] / 2
                + row["prospective_fee_slippage_pips"],
            )
            assert 0 <= row["prospective_entry_half_spread_pips"] <= 1.5 + 1e-9
            cost_checks += 1
        if len(history) < 6:
            assert state == "FIT_WARMUP" and label not in by_date
        elif cost is None:
            assert state == "INSUFFICIENT_PRIOR_COST_HISTORY" and label not in by_date
        else:
            assert state == "FORECAST"
            f = by_date[label]
            both = [
                verify_arm(history, raw, scale, gross, base, stress, cost, f[arm], width)
                for width, arm in enumerate(ARMS, 1)
            ]
            scores.append((label, both))
        if gross is not None:
            history.append((raw, gross / scale))
            ends.append(maturity)
    assert len(scores) == len(forecasts)
    verify_summary(pair, scores)
    return dict(
        symbol=pair["symbol"],
        dates_checked=len(audit),
        common_forecasts=len(scores),
        independent_refits=len(scores) * 2,
        realized_cost_checks=realized_checks,
        prospective_cost_component_checks=cost_checks,
    )


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def verify(path, start, end):
    if not __debug__:
        raise RuntimeError("verification requires Python assertions")
    doc = json.loads(path.read_bytes())
    assert doc["trading_enabled"] is False
    assert clock(doc["development"]["start"]) == clock(start)
    assert clock(doc["development"]["end"]) == clock(end)
    checks = [verify_pair(p, clock(start), clock(end)) for p in doc["pair_results"]]
    assert sorted(x["symbol"] for x in checks) == ["EURUSD", "USDJPY"]
    return dict(
        source_sha256=digest(path),
        scoring_program_sha256=doc["program_sha256"],
        plan_sha256=doc["plan_sha256"],
        risk_invariants=doc["risk_invariants"],
        start=start,
        end=end,
        checks=checks,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("primary", "earlier", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    report = dict(
        schema="cpi-event-scalar-verification/1",
        program_sha256=digest(__file__),
        checks=(
            "Prior resolved targets and feature moments, fixed ridge, action versus prospective "
            "spread and fees, paired realized base and doubled costs, quarter means and "
            "leave-one-date ranges. Reconstructs forecasts from saved development observations."
        ),
        primary=verify(args.primary, "2024-01-01T00:00:00Z", "2025-10-01T00:00:00Z"),
        earlier=verify(args.earlier, "2020-01-01T00:00:00Z", "2024-01-01T00:00:00Z"),
    )
    for key in ("scoring_program_sha256", "plan_sha256", "risk_invariants"):
        assert report["primary"][key] == report["earlier"][key]
    encoded = json.dumps(report, indent=2, allow_nan=False) + "\n"
    with args.output.open("x", encoding="utf-8") as fout:
        fout.write(encoded)


if __name__ == "__main__":
    main()

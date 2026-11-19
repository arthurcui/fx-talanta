"""Bounded offline learning of LONG/SHORT/WAIT entry policies from existing ticks.

Research-only NumPy dependency. No broker, execution, dashboard or risk-policy
mutation. Outputs are fixed-horizon opportunity returns, NOT executable strategy
P&L: stops, sizing, intratrade drawdown and portfolio limits require the unchanged
risk engine before any candidate can advance. All exposed data stays development.
"""

import argparse
import csv
import gzip
import json
import math
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from fx_talanta.research.market_sessions import context, zone
from tools.research.discovery_extract import ms, save, sha

FEATURES = [
    "return_1m",
    "return_5m",
    "return_15m",
    "return_60m",
    "return_120m",
    "volatility_15m_to_60m",
    "range_position_60m",
    "range_position_120m",
    "spread_to_volatility",
    "quote_activity_15m_to_60m",
    "utc_hour_sin",
    "utc_hour_cos",
    "tokyo",
    "london",
    "new_york",
    "log_volatility_pips",
    "return_15m_tokyo",
    "return_15m_london",
    "return_15m_new_york",
]


def load_minutes(path):
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        reader = csv.reader(stream)
        next(reader)
        data = np.array([[float(x) for x in row] for row in reader], dtype=np.float64)
    if len(data) == 0 or np.any(np.diff(data[:, 0]) <= 0):
        raise ValueError("minute timestamps must be unique and ordered")
    return data


def partition(at, plan):
    for name, end in (("fit", "fit_end"), ("selection", "select_end"), ("later", "end")):
        if at < ms(plan[end]):
            return name, ms(plan[end])
    return None, 0


def features(data, i, pip):
    """Only rows through i are accessed. None means observed lookback incomplete."""
    if i < 120:
        return None
    past = data[i - 120 : i + 1]
    if np.any(np.diff(past[:, 0]) != 60000):
        return None
    mid = (past[:, 2] + past[:, 3]) / 2
    vol = float(np.sqrt(np.sum(np.diff(mid[-61:]) ** 2)))
    if vol <= pip / 10:
        return None
    returns = [(mid[-1] - mid[-1 - n]) / vol for n in (1, 5, 15, 60, 120)]
    locations = []
    for n in (60, 120):
        high, low = np.max(past[-n:, 4]), np.min(past[-n:, 5])
        locations.append(0 if high == low else 2 * (mid[-1] - low) / (high - low) - 1)
    at = datetime.fromtimestamp(data[i, 0] / 1000, UTC)
    c = context(at)
    active = [float(x in c["active"]) for x in ("TOKYO", "LONDON", "NEW_YORK")]
    angle = 2 * math.pi * (at.hour * 60 + at.minute) / 1440
    activity = float(np.mean(past[-15:, 6]) / np.mean(past[-60:, 6]))
    x = returns + [float(np.sqrt(np.sum(np.diff(mid[-16:]) ** 2)) / vol)] + locations
    x += [(data[i, 3] - data[i, 2]) / vol, activity, math.sin(angle), math.cos(angle)]
    x += active + [math.log(vol / pip)] + [returns[2] * v for v in active]
    return x, vol / pip, c["regime"]


def outcomes(entry, endpoint, pip, symbol):
    """Return both directions after source spread and the fixed USD cost scenario."""
    eb, ea = entry[2:4]
    xb, xa = endpoint[8:10]
    mid_exit = (xb + xa) / 2
    pip_value = 100000 * pip / (mid_exit if symbol == "USDJPY" else 1)
    fees = 12 / pip_value  # $4 commission + $2 slippage, per side, per lot.
    net = np.array([(xb - ea) / pip - fees, (eb - xa) / pip - fees])
    spread = ((ea - eb) + (xa - xb)) / (2 * pip)
    return net, net - fees - spread


def samples(data, symbol, horizon, plan):
    pip = 0.0001 if symbol == "EURUSD" else 0.01
    lookup = {int(row[0]): i for i, row in enumerate(data)}
    rows, reasons = [], Counter()
    for i, entry in enumerate(data):
        at = int(entry[0])
        dt = datetime.fromtimestamp(at / 1000, UTC)
        if at < ms(plan["start"]) or at >= ms(plan["end"]) or dt.weekday() >= 5:
            continue
        if at % (plan["cadence_minutes"] * 60000):
            continue
        part, end = partition(at, plan)
        reasons[f"{part}:observed_decision_boundaries"] += 1
        target = at + horizon * 60000
        if target + 60000 >= end:
            reasons[f"{part}:boundary_purge"] += 1
            continue
        local = dt.astimezone(zone("America/New_York"))
        minutes = local.hour * 60 + local.minute
        if minutes <= 17 * 60 <= minutes + horizon + 1:
            reasons[f"{part}:rollover"] += 1
            continue
        if not plan["availability_delay_ms"] <= at - entry[1] <= plan["native_quote_ceiling_ms"]:
            reasons[f"{part}:stale_entry"] += 1
            continue
        if (entry[3] - entry[2]) / pip > plan["spread_ceiling_pips"] + 1e-9:
            reasons[f"{part}:spread"] += 1
            continue
        f = features(data, i, pip)
        if f is None:
            reasons[f"{part}:incomplete_or_flat_lookback"] += 1
            continue
        x, vol, session = f
        j = lookup.get(target)
        endpoint = None if j is None else data[j]
        valid = endpoint is not None and target <= endpoint[7] < target + 60000
        net, stress = outcomes(entry, endpoint, pip, symbol) if valid else (None, None)
        scale = vol * math.sqrt(horizon / 60)
        rows.append(
            dict(
                at=at,
                end=target + 60000,
                part=part,
                date=dt.date().isoformat(),
                session=session,
                x=x,
                scale=scale,
                net=None if net is None else net.tolist(),
                stress=None if stress is None else stress.tolist(),
            )
        )
        reasons[f"{part}:eligible"] += 1
        reasons[f"{part}:missing_future_outcome"] += not valid
    return rows, dict(reasons)


def tree_fit(x, y, depth=3):
    node = dict(value=np.mean(y, axis=0).tolist(), samples=len(y))
    if depth == 0 or len(y) < 200:
        return node
    best = None
    base = float(np.sum((y - np.mean(y, axis=0)) ** 2))
    for col in range(x.shape[1]):
        for cut in np.unique(np.quantile(x[:, col], np.arange(0.1, 1, 0.1))):
            mask = x[:, col] <= cut
            if min(np.sum(mask), np.sum(~mask)) < 100:
                continue
            loss = float(sum(np.sum((v - np.mean(v, axis=0)) ** 2) for v in (y[mask], y[~mask])))
            if best is None or loss < best[0]:
                best = (loss, col, float(cut), mask)
    if best is not None and best[0] < base:
        _, col, cut, mask = best
        node.update(
            feature=col,
            threshold=cut,
            left=tree_fit(x[mask], y[mask], depth - 1),
            right=tree_fit(x[~mask], y[~mask], depth - 1),
        )
    return node


def fit_model(rows, kind):
    fit = [r for r in rows if r["part"] == "fit" and r["net"] is not None]
    if len(fit) < 500:
        raise ValueError("insufficient fitting samples")
    x = np.array([r["x"] for r in fit])
    y = np.array([np.array(r["net"]) / r["scale"] for r in fit])
    # Estimate all transforms only from the fit partition.
    means, sd = np.mean(x, axis=0), np.std(x, axis=0)
    sd[sd < 1e-10] = 1
    x = np.clip((x - means) / sd, -10, 10)
    model = dict(kind=kind, mean=means.tolist(), std=sd.tolist(), fit_samples=len(fit))
    if kind == "ridge_alpha_1":
        x = np.column_stack([np.ones(len(x)), x])
        penalty = np.eye(x.shape[1])
        penalty[0, 0] = 0
        model["weights"] = np.linalg.solve(x.T @ x + penalty, x.T @ y).tolist()
    else:
        model["tree"] = tree_fit(x, y)
    return model


def predict(model, rows):
    x = np.clip((np.array([r["x"] for r in rows]) - model["mean"]) / model["std"], -10, 10)
    if "weights" in model:
        return np.column_stack([np.ones(len(x)), x]) @ np.array(model["weights"])
    result = []
    for row in x:
        node = model["tree"]
        while "feature" in node:
            node = node["left"] if row[node["feature"]] <= node["threshold"] else node["right"]
        result.append(node["value"])
    return np.array(result)


def evaluate(rows, predictions, threshold, part):
    selected, next_free = [], 0
    daily = defaultdict(float)
    by_session = defaultdict(list)
    for row, prediction in zip(rows, predictions, strict=True):
        if row["part"] != part:
            continue
        daily[row["date"]] += 0
        if row["at"] < next_free:
            continue
        direction = int(np.argmax(prediction))
        if prediction[direction] <= threshold:
            continue
        # Selection never examines a future outcome. An unresolved outcome still
        # occupies its whole planned interval and prevents any pass claim.
        next_free = row["end"]
        item = dict(
            at=row["at"],
            end=row["end"],
            date=row["date"],
            session=row["session"],
            direction="LONG" if direction == 0 else "SHORT",
            predicted_normalized_net=float(prediction[direction]),
            net_pips=None if row["net"] is None else row["net"][direction],
            stressed_net_pips=None if row["stress"] is None else row["stress"][direction],
        )
        selected.append(item)
        if item["net_pips"] is not None:
            daily[item["date"]] += item["net_pips"]
            by_session[item["session"]].append(item["net_pips"])
    known = [r for r in selected if r["net_pips"] is not None]
    values = [r["net_pips"] for r in known]
    stress = [r["stressed_net_pips"] for r in known]
    stats = dict(
        selected=len(selected),
        resolved=len(known),
        unresolved=len(selected) - len(known),
        mean_net_pips=None if not values else float(np.mean(values)),
        sum_net_pips=float(sum(values)),
        mean_stressed_net_pips=None if not stress else float(np.mean(stress)),
        wins=sum(v > 0 for v in values),
        days_with_eligible_inputs=len(daily),
        direction_counts=dict(Counter(r["direction"] for r in selected)),
        daily_net_pips=dict(daily),
        sessions={
            k: dict(n=len(v), mean_net_pips=float(np.mean(v))) for k, v in by_session.items()
        },
    )
    stats["passes_predeclared_screen"] = (
        len(known) >= 30
        and len(known) == len(selected)
        and stats["mean_net_pips"] > 0
        and stats["mean_stressed_net_pips"] > 0
    )
    return stats, selected


def run(plan_path, inputs, output):
    plan = json.loads(plan_path.read_text())
    source = json.loads((inputs / "extraction.json").read_text())
    if source["plan_sha256"] != sha(plan_path):
        raise ValueError("extraction plan differs")
    output.mkdir(parents=True, exist_ok=False)
    report = dict(
        schema="data-driven-discovery-result/1",
        plan_sha256=sha(plan_path),
        program_sha256=sha(__file__),
        numpy_version=np.__version__,
        sources=source["sources"],
        trading_enabled=False,
        results=[],
    )
    for symbol in plan["symbols"]:
        path = inputs / f"{symbol}-minutes.csv.gz"
        receipt = next(r for r in source["sources"] if r["symbol"] == symbol)
        if sha(path) != receipt["minute_file_sha256"]:
            raise ValueError("minute extraction changed")
        data = load_minutes(path)
        candidates, diagnostics, stored = [], {}, {}
        for horizon in plan["horizons_minutes"]:
            rows, checks = samples(data, symbol, horizon, plan)
            diagnostics[str(horizon)] = checks
            for kind in plan["models"]:
                model = fit_model(rows, kind)
                # Only selection predictions influence which model is chosen.
                selection_rows = [r for r in rows if r["part"] == "selection"]
                predictions = predict(model, selection_rows)
                for threshold in plan["thresholds_volatility_units"]:
                    key = f"{kind}:{horizon}:{threshold}"
                    metrics, _ = evaluate(selection_rows, predictions, threshold, "selection")
                    candidates.append(
                        dict(
                            key=key,
                            horizon_minutes=horizon,
                            model=kind,
                            threshold=threshold,
                            selection=metrics,
                        )
                    )
                    stored[key] = (model, rows)
        eligible = [r for r in candidates if r["selection"]["resolved"] >= 30]
        winner = max(eligible, key=lambda r: r["selection"]["mean_net_pips"]) if eligible else None
        result = dict(symbol=symbol, data_quality=diagnostics, selection_grid=candidates)
        if winner is not None:
            model, rows = stored[winner["key"]]
            candidate = dict(
                schema="learned-entry-policy/1",
                symbol=symbol,
                features=FEATURES,
                horizon_minutes=winner["horizon_minutes"],
                threshold=winner["threshold"],
                model=model,
                plan_sha256=sha(plan_path),
                risk_invariants=plan["risk_invariants"],
                execution_enabled=False,
                authority="OFFLINE_ENTRY_SCREEN_ONLY",
                selected_using="selection only",
            )
            save(output / f"{symbol}-frozen-policy.json", candidate)
            # Durable model freeze precedes the first later-period prediction.
            later = [r for r in rows if r["part"] == "later"]
            metrics, observations = evaluate(
                later, predict(model, later), winner["threshold"], "later"
            )
            save(output / f"{symbol}-later-observations.json", observations)
            # Fixed unconditional directions are context, never alternative winners.
            baselines = {}
            for direction, forecast in (("always_long", [1.0, 0.0]), ("always_short", [0.0, 1.0])):
                baselines[direction], _ = evaluate(
                    later, np.tile(forecast, (len(later), 1)), 0, "later"
                )
            result.update(
                selected=winner,
                later=metrics,
                baselines=baselines,
                frozen_policy_sha256=sha(output / f"{symbol}-frozen-policy.json"),
                verdict="CANDIDATE_FOR_RISK_REPLAY"
                if (
                    winner["selection"]["passes_predeclared_screen"]
                    and metrics["passes_predeclared_screen"]
                )
                else "NO_EDGE_ESTABLISHED",
            )
        else:
            result.update(selected=None, verdict="INSUFFICIENT_SELECTION_OBSERVATIONS")
        report["results"].append(result)
        print(
            json.dumps(
                dict(
                    symbol=symbol,
                    verdict=result["verdict"],
                    selected=None if winner is None else winner["key"],
                    later=result.get("later"),
                )
            ),
            flush=True,
        )
    report["limitations"] = [
        "Already-exposed training: chronological development evaluation, not untouched holdout.",
        "Opportunity returns only: no protective-stop simulation, equity curve "
        "or risk-engine replay.",
        "Two symbols evaluated separately, not joint portfolio validation.",
        "Source quote timestamps and modeled 250ms delay do not qualify real execution latency.",
        "Calendar/news labels unavailable; costs are uncalibrated; "
        "policy has no trading authority.",
        "75 weekdays per pair, not millions of independent observations; 12 configurations each.",
        "No automated parameter retries or adaptation after later outcomes.",
    ]
    save(output / "result.json", report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.plan, args.inputs, args.output)

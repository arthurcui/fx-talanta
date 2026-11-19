"""Training support of frozen contextual return models on expanded development only."""

import argparse
import json
from bisect import bisect_right
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from tools.research.context_walk_forward import (
    ARMS,
    fold_inputs,
    matched_features,
    validate_segment,
)
from tools.research.data_driven_discovery import samples
from tools.research.discovery_extract import save, sha
from tools.research.market_context import MarketContext
from tools.research.quote_path_walk_forward import load_paths

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "docs/evidence"
PLAN = EVIDENCE / "data-driven-context-plan-20261119.json"


def scores(model, x):
    scaled = (x - model["mean"]) / model["std"]
    weights = np.asarray(model["weights"])
    return weights[0] + np.clip(scaled, -10, 10) @ weights[1:]


def compare_error(policy, reference, x, y, fixed=False):
    key = "fixed_penalty_model" if fixed else "selected_model"
    baseline = scores(reference[key], x[:, :22])
    full = scores(policy[key], x)
    return (full - y) ** 2 - (baseline - y) ** 2


def clusters(store, region, rows, field):
    events = store.events[region]
    seen = set()
    for row in rows:
        if not row["x"][field]:
            continue
        cutoff = row["at"] - store.delay
        event = events[bisect_right(events, cutoff) - 1]
        assert 0 <= cutoff - event < store.window
        seen.add(event)
    return seen


def read_policy(folder, symbol, fold, arm):
    file = folder / f"{symbol}-{fold['window']['number']:03d}-{arm}.json"
    assert sha(file) == fold["arms"][arm]["policy_sha256"]
    return json.loads(file.read_bytes())


def summarize(values):
    return dict(min=min(values), median=float(np.median(values)), max=max(values))


def analyze_pair(pair, plan, store, folder, history):
    symbol = pair["symbol"]
    segment = validate_segment(plan, "expanded")
    minutes = history / f"{symbol}-minutes.csv.gz"
    paths = history / f"{symbol}-path.csv.gz"
    # Only immutable previously audited development exports are accepted.
    for file in (minutes, paths):
        assert sha(file) == pair["input_sha256"][file.name]
    historical = np.loadtxt(minutes, delimiter=",", skiprows=1)
    paths = load_paths(paths)
    original = json.loads((EVIDENCE / "data-driven-discovery-plan-20261119.json").read_bytes())
    config = original | segment | dict(fit_end=segment["end"], select_end=segment["end"])
    rows, _ = samples(historical, symbol, plan["horizons_minutes"][symbol], config)
    for row in rows:
        row["x"], row["coverage"] = matched_features(
            row, paths.get(row["at"]), store.at(symbol, row["at"]), plan["context_fields"]
        )
    times = [r["at"] for r in rows]
    folds = []
    groups = defaultdict(lambda: dict(n=0, delta_sse=0.0, fixed_delta_sse=0.0))
    total_forward_events = defaultdict(set)
    for fold in pair["folds"]:
        if fold["status"] != "EVALUATED":
            continue
        policy = read_policy(folder, symbol, fold, ARMS[-1])
        ref = read_policy(folder, symbol, fold, ARMS[-2])
        matched, _ = fold_inputs(rows, times, fold["window"])
        fit = [r for r in matched if r["part"] == "fit" and r["net"] is not None]
        later = [r for r in matched if r["part"] == "later" and r["net"] is not None]
        training = np.array([r["x"] for r in fit])
        x = np.array([r["x"] for r in later])
        y = np.array([(r["net"][0] - r["net"][1]) / (2 * r["scale"]) for r in later])
        model = policy["selected_model"]
        sd = np.std(training, axis=0)
        sd[sd < 1e-10] = 1.0
        np.testing.assert_allclose(np.mean(training, axis=0), model["mean"], atol=1e-12)
        np.testing.assert_allclose(sd, model["std"], atol=1e-12)
        delta = compare_error(policy, ref, x, y)
        fixed = compare_error(policy, ref, x, y, fixed=True)
        for q, diffs in (("forward_quality", delta), ("fixed_penalty_quality", fixed)):
            expected = fold["arms"][ARMS[-1]][q]["sse"] - fold["arms"][ARMS[-2]][q]["sse"]
            np.testing.assert_allclose(np.sum(diffs), expected, atol=1e-8)
        rate = training[:, 25]
        outside = (x[:, 25] < min(rate)) | (x[:, 25] > max(rate))
        zrate = np.abs((x[:, 25] - model["mean"][25]) / model["std"][25])
        distinct_rates = len(np.unique(rate))
        for label, mask in [
            ("rate_outside_fit_range", outside),
            ("rate_within_fit_range", ~outside),
            ("constant_rate_fit", np.full(len(x), distinct_rates == 1)),
            ("variable_rate_fit", np.full(len(x), distinct_rates > 1)),
            ("rate_zscore_over_ten", zrate > 10),
            (
                "full_ref_penalty_mismatch",
                np.full(len(x), model["penalty"] != ref["selected_model"]["penalty"]),
            ),
        ]:
            groups[label]["n"] += int(np.count_nonzero(mask))
            groups[label]["delta_sse"] += float(delta[mask].sum())
            groups[label]["fixed_delta_sse"] += float(fixed[mask].sum())
        region = "ECB" if symbol == "EURUSD" else "BOJ"
        record = dict(
            number=fold["window"]["number"],
            start=fold["window"]["select_end"],
            fit_rows=len(fit),
            forward_rows=len(later),
            fit_rate_levels=distinct_rates,
            rate_return_correlation=float(np.corrcoef(training[:, 2], training[:, 29])[0, 1]),
            full_penalty=model["penalty"],
            reference_penalty=ref["selected_model"]["penalty"],
            delta_sse=float(delta.sum()),
            fixed_delta_sse=float(fixed.sum()),
            forward_rate_outside_fit=int(outside.sum()),
        )
        for field, name, source in ((22, "us", "US"), (23, "local", region)):
            fit_events = clusters(store, source, fit, field)
            forward_events = clusters(store, source, later, field)
            record[f"{name}_fit_events"] = len(fit_events)
            record[f"{name}_fit_flagged_rows"] = int(training[:, field].sum())
            record[f"{name}_forward_events"] = len(forward_events)
            total_forward_events[name].update(forward_events)
        folds.append(record)
    return dict(
        symbol=symbol,
        folds=folds,
        grouped_forward_errors=dict(groups),
        summary=dict(
            fit_rate_levels_histogram=dict(Counter(f["fit_rate_levels"] for f in folds)),
            rate_return_correlation=summarize([f["rate_return_correlation"] for f in folds]),
            max_context_minus_chop_sse=max(folds, key=lambda f: f["delta_sse"]),
            support={
                name: dict(
                    fitting_events=summarize([f[f"{name}_fit_events"] for f in folds]),
                    no_fit_events=sum(f[f"{name}_fit_events"] == 0 for f in folds),
                    at_most_one_fit_event=sum(f[f"{name}_fit_events"] <= 1 for f in folds),
                    fitting_flagged_rows=summarize([f[f"{name}_fit_flagged_rows"] for f in folds]),
                    forward_weeks_with_events=sum(f[f"{name}_forward_events"] > 0 for f in folds),
                    distinct_forward_releases=len(total_forward_events[name]),
                )
                for name in ("us", "local")
            },
        ),
    )


def main(output):
    folder = ROOT / ".local/context-analysis-20261119/expanded"
    history = ROOT / ".local/context-history-20261119/prepared"
    previous_file = folder / "result.json"
    plan = json.loads(PLAN.read_bytes())
    previous = json.loads(previous_file.read_bytes())
    public = json.loads((EVIDENCE / "data-driven-context-expanded-20261119.json").read_bytes())
    assert sha(previous_file) == public["full_result_sha256"]
    assert sha(PLAN) == previous["plan_sha256"] and not previous["trading_enabled"]
    store = MarketContext.load()
    receipt = dict(
        schema="context-fit-support/1",
        comparison_sha256=sha(previous_file),
        program_sha256=sha(__file__),
        reference="22-feature return-by-choppiness arm",
        population="Resolved matched development observations",
        fit_procedure="Read original frozen policies and verify reconstructed fitting moments",
        results=[analyze_pair(p, plan, store, folder, history) for p in previous["pairs"]],
    )
    save(output, receipt)
    for result in receipt["results"]:
        print(result["symbol"], result["summary"], result["grouped_forward_errors"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    main(parser.parse_args().output)

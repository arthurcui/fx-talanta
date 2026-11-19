"""Economic identities, chronological isolation and fail-closed admission."""

import copy

import numpy as np
import pytest

from tools.research.discovery_extract import ms
from tools.research.movement_cost_revision import (
    decision,
    evaluate_policy,
    fit_cost_profile,
    movement_forecast,
    movement_model,
    prospective_cost,
    qualifies,
)
from tools.research.test_data_driven_discovery import minute_data


def fixture(symbol="EURUSD"):
    row = dict(
        x=[0.5],
        scale=2,
        at=60000,
        end=3600000,
        part="later",
        date="2026-08-17",
        session="LONDON",
        net=[1, -2],
        stress=[0.2, -2.8],
    )
    entry = [60000, 59500, 1.1, 1.10004, 0, 0, 20, 60100, 9.0, 9.5]
    if symbol == "USDJPY":
        entry[2:4] = [150.0, 150.004]
    profile = dict(
        symbol=symbol,
        exit_spread_allowance_pips=0.6,
        commission_usd_per_lot_per_side=4.0,
        slippage_usd_per_lot_per_side=2.0,
    )
    model = dict(mean=[0], std=[1], weights=[0, 1])
    return row, entry, profile, model


def test_separate_movement_preserves_direction_without_negative_costs():
    row, entry, profile, _ = fixture()
    # Both old net forecasts positive: their difference gives only 0.5 normalized
    # movement; the impossible common benefit is not carried into the repair.
    old = dict(kind="ridge_alpha_1", mean=[0], std=[1], weights=[[3, 2], [0, 0]], fit_samples=600)
    model = movement_model(old)
    assert movement_forecast(model, row) == 1.0
    result = decision(model, row, entry, profile, "EURUSD")
    assert result["action"] == "WAIT"
    assert result["long_net_pips"] < 0 and result["short_net_pips"] < 0


@pytest.mark.parametrize("gross", [-1000, -10, 0, 10, 1000])
def test_bidirectional_economic_identity_for_extreme_forecasts(gross):
    row, entry, profile, model = fixture()
    model["weights"] = [gross / row["scale"], 0]
    r = decision(model, row, entry, profile, "EURUSD")
    cost = r["cost"]["total_pips"]
    assert cost > 0
    assert r["long_net_pips"] + r["short_net_pips"] == pytest.approx(-2 * cost)
    assert not (r["long_net_pips"] > 0 and r["short_net_pips"] > 0)


@pytest.mark.parametrize("symbol,fees", [("EURUSD", 1.2), ("USDJPY", 1.800024)])
def test_cost_uses_current_price_and_never_future_endpoint(symbol, fees):
    _, entry, profile, _ = fixture(symbol)
    before = prospective_cost(entry, profile, symbol)
    assert before["fees_slippage_pips"] == pytest.approx(fees)
    entry[7:] = [float("nan"), -999, 999]
    assert prospective_cost(entry, profile, symbol) == before


@pytest.mark.parametrize(
    "fault", ["negative_fee", "negative_exit_spread", "nan", "crossed", "feature_nan"]
)
def test_invalid_inputs_wait_instead_of_becoming_free_trades(fault):
    row, entry, profile, model = fixture()
    model["weights"] = [100, 0]
    if fault == "negative_fee":
        profile["commission_usd_per_lot_per_side"] = -1
    elif fault == "negative_exit_spread":
        profile["exit_spread_allowance_pips"] = -1
    elif fault == "nan":
        entry[2] = float("nan")
    elif fault == "feature_nan":
        row["x"] = [float("nan")]
    else:
        entry[3] = entry[2] - 0.1
    result = decision(model, row, entry, profile, "EURUSD")
    assert result == dict(action="WAIT", reason="INVALID_INPUT", scores=None)


def test_fitting_exit_allowance_cannot_see_later_spreads():
    start = "2026-06-01T00:00:00Z"
    data = minute_data(start, 1000)
    lookup = {int(r[0]): r for r in data}
    rows = [
        dict(
            at=int(data[i, 0]),
            end=int(data[i, 0]) + 31 * 60000,
            part="fit" if i < 600 else "later",
            net=[0, 0],
        )
        for i in range(800)
    ]
    end = ms(start) + 632 * 60000
    before = fit_cost_profile(rows, lookup, "EURUSD", 30, end)
    changed = copy.deepcopy(lookup)
    for at, row in changed.items():
        if at >= ms(start) + 632 * 60000:
            row[9] += 100
    assert fit_cost_profile(rows, changed, "EURUSD", 30, end) == before
    assert before["fit_endpoint_count"] == 600
    assert before["exit_spread_allowance_pips"] == pytest.approx(0.3)


def test_original_selection_gates_are_not_weakened():
    good = dict(resolved=30, selected=30, unresolved=0, mean_net_pips=1, mean_stressed_net_pips=0.1)
    assert qualifies(good)
    for edits in (
        dict(resolved=29, selected=29),
        dict(unresolved=1),
        dict(selected=31),
        dict(mean_net_pips=0),
        dict(mean_net_pips=-1),
        dict(mean_stressed_net_pips=0),
        dict(mean_stressed_net_pips=-1),
        dict(mean_net_pips=float("inf")),
        dict(mean_net_pips=float("nan")),
    ):
        assert not qualifies(good | edits)


def test_failed_selection_cannot_be_overridden_by_later_profit_or_forecast():
    row, entry, profile, model = fixture()
    model["weights"] = [100, 0]
    row["net"] = [1e6, 1e6]
    metrics, observations, decisions = evaluate_policy(
        model, [row], {row["at"]: entry}, profile, "EURUSD", "later", qualified=False
    )
    assert observations == [] and metrics["selected"] == 0
    assert metrics["sum_net_pips"] == 0
    assert decisions[0]["reason"] == "NO_QUALIFIED_SELECTION"
    assert not metrics["passes_predeclared_screen"]


def test_later_outcome_does_not_change_per_observation_decision():
    row, entry, profile, model = fixture()
    before = decision(model, row, entry, profile, "EURUSD")
    row["net"] = [1e9, -1e9]
    row["stress"] = [1e9, -1e9]
    assert decision(model, row, entry, profile, "EURUSD") == before


def test_normalized_scores_match_pip_units():
    row, entry, profile, model = fixture()
    result = decision(model, row, entry, profile, "EURUSD")
    assert np.array(result["scores"]) * row["scale"] == pytest.approx(
        [result["long_net_pips"], result["short_net_pips"]]
    )

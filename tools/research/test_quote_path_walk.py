import math

import pytest

from tools.research.extract_quote_path import path_features
from tools.research.quote_path_walk_forward import choose, fit_ridge, folds, select


def window(values=None):
    values = values if values is not None else list(range(15))
    return [(i * 60000 + 1000, i, v) for i, v in enumerate(values)]


def test_straight_path_and_alternating_path_have_different_information():
    straight, state = path_features(window(), 900000)
    assert state == "valid"
    assert straight["efficiency"] == 1 and straight["reversal_frequency"] == 0
    reversal, state = path_features(window([0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0]), 900000)
    assert state == "valid"
    assert reversal["efficiency"] == 0 and reversal["reversal_frequency"] == 1


def test_zero_changes_do_not_break_reversal_sequence():
    feature, _ = path_features(window([0, 1, 1, 1, 0, 0, 0, 1, 1, 1, 0, 0, 0, 1, 1]), 900000)
    assert feature["changes"] == 5 and feature["reversals"] == 4
    assert math.isclose(feature["efficiency"], 1 / 5)


def test_timestamp_ties_use_sequence_and_future_is_rejected():
    quotes = window()
    quotes.insert(1, (1000, 1, -1))
    quotes[2] = (61000, 2, 1)
    feature, state = path_features(quotes, 900000)
    assert state == "valid" and feature["reversals"] > 0
    with pytest.raises(ValueError, match="outside available"):
        path_features(quotes + [(900000, 999, 3)], 900000)
    with pytest.raises(ValueError, match="ordering"):
        path_features([quotes[1], quotes[0], *quotes[2:]], 900000)


def test_missing_minutes_and_price_information_are_not_filled():
    assert path_features(window()[:5] + window()[6:], 900000)[1] == "missing_minute"
    assert path_features(window([1] * 15), 900000)[1] == "too_few_price_changes"
    quotes = window()
    quotes[7] = (7 * 60000 + 59000, 7, 7)
    assert path_features(quotes, 900000)[1] == "quote_gap"


def test_rolling_folds_have_seven_disjoint_forward_blocks():
    plan = dict(
        start="2026-05-25T00:00:00Z",
        end="2026-09-05T00:00:00Z",
        fit_weekdays=30,
        selection_weekdays=10,
        forward_weekdays=5,
        step_weekdays=5,
    )
    windows = folds(plan)
    assert len(windows) == 7
    assert windows[0]["select_end"] == "2026-07-20T00:00:00+00:00"
    assert windows[-1]["end"] == "2026-09-05T00:00:00+00:00"
    assert all(a["end"] == b["select_end"] for a, b in zip(windows, windows[1:], strict=False))


def test_mean_loss_penalty_is_invariant_to_replicating_fitting_rows():
    rows = [
        dict(part="fit", x=[i % 7, i % 3], scale=2, net=[i * 0.1 - 1, -i * 0.1 - 1])
        for i in range(20)
    ]
    first = fit_ridge(rows, 0.1, minimum=10)
    doubled = fit_ridge(rows + rows, 0.1, minimum=10)
    assert first["weights"] == pytest.approx(doubled["weights"], abs=1e-12)
    with pytest.raises(ValueError, match="fitting population"):
        fit_ridge(rows + [rows[0] | {"part": "later"}], 0.1, minimum=10)


def test_selection_cannot_accept_forward_rows_or_force_a_failed_candidate():
    with pytest.raises(ValueError, match="must not see later"):
        select([], [{"part": "later"}], {}, {}, "EURUSD", {})
    candidates = [
        dict(qualified=False, quality={"mse": 0.1}, model={"penalty": x}) for x in (0.01, 0.1, 1)
    ]
    chosen, qualified = choose(candidates)
    assert not qualified and chosen["model"]["penalty"] == 1
    candidates[0]["qualified"] = True
    chosen, qualified = choose(candidates)
    assert qualified and chosen["model"]["penalty"] == 0.01

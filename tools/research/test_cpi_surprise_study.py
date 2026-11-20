from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest

from tools.research.cpi_surprise_study import ARMS, event_inventory, score_events


def release_observation(day, reaction):
    date = datetime(2024, 1, 1, 13, 30, tzinfo=UTC) + timedelta(days=day)
    clock = int(date.timestamp() * 1000)
    boundary = clock + 900_000
    return dict(
        release_utc=date.isoformat(),
        state="ELIGIBLE",
        sample=dict(
            at=boundary,
            end=boundary + 61 * 60_000,
            part="fit",
            scale=2.0,
            net=[13.0, -17.0],
            stress=[11.0, -19.0],
        ),
        initial_reaction_pips=reaction,
        surprise_percentage_points=(day % 3 - 1) / 10,
        entry=[boundary, boundary - 300, 1.0, 1.0001],
        profile=dict(
            symbol="EURUSD",
            fit_endpoint_max_ms=clock - 1,
            exit_spread_allowance_pips=1.0,
            commission_usd_per_lot_per_side=4.0,
            slippage_usd_per_lot_per_side=2.0,
        ),
    )


def test_forward_label_cannot_enter_own_prediction_and_missing_exit_is_preserved():
    events = [release_observation(i, i % 5) for i in range(9)]
    complete = score_events("EURUSD", events)
    missing = deepcopy(events)
    missing[6]["sample"].update(net=None, stress=None)
    incomplete = score_events("EURUSD", missing)
    assert complete["state_counts"] == {"FIT_WARMUP": 6, "FORECAST": 3}
    for arm in ARMS:
        first = complete["forecasts"][0][arm]
        missed = incomplete["forecasts"][0][arm]
        assert first["forecast_pips"] == pytest.approx(15.0)
        assert first["action"] == missed["action"] == "LONG"
        assert first["forecast_pips"] == missed["forecast_pips"]
        assert first["net_pips"] == 13.0
        assert missed["net_pips"] is None
        assert incomplete["summary"][arm]["unresolved_signals"] == 1
    assert incomplete["forecasts"][1]["prior_resolved_events"] == 6


def test_future_cost_or_duplicate_release_rejected():
    events = [release_observation(i, i) for i in range(7)]
    with pytest.raises(ValueError, match="chronological"):
        score_events("EURUSD", events + events[-1:])
    events[-1]["profile"]["fit_endpoint_max_ms"] = events[-1]["sample"]["at"]
    with pytest.raises(ValueError, match="clock"):
        score_events("EURUSD", events)


def test_missing_consensus_remains_missing_and_late_observations_are_refused():
    clock = "2024-01-11T13:30:00+00:00"
    release = dict(family="US_CPI", release_utc=clock)
    segment = dict(start="2024-01-01T00:00:00Z", end="2024-02-01T00:00:00Z")
    inventory, known = event_inventory({"events": []}, {"events": [release]}, segment)
    assert len(inventory) == 1
    assert not known
    with pytest.raises(ValueError, match="beforehand"):
        event_inventory(
            {"events": [release | {"vintage_utc": clock}]}, {"events": [release]}, segment
        )

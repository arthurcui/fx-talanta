"""Methodology regression checks; run explicitly with the optional NumPy runtime."""

import copy
import json
import sqlite3

import numpy as np
import pytest

from tools.research.data_driven_discovery import (
    evaluate,
    features,
    fit_model,
    load_minutes,
    outcomes,
    predict,
    samples,
)
from tools.research.discovery_extract import extract, ms, sha


def minute_data(start, n=1440):
    at = ms(start) + np.arange(n) * 60000
    bid = 1.1 + np.arange(n) * 0.000001 + np.sin(np.arange(n)) * 0.00001
    return np.column_stack(
        [
            at,
            at - 250,
            bid,
            bid + 0.00003,
            bid + 0.00004,
            bid - 0.00004,
            np.ones(n) * 30,
            at + 100,
            bid,
            bid + 0.00003,
        ]
    )


def test_features_cannot_read_future_quotes_or_exit_columns():
    data = minute_data("2026-06-01T00:00:00Z")
    before = features(data, 200, 0.0001)
    data[201:, 2:7] *= 100
    data[:, 7:] *= 100
    assert features(data, 200, 0.0001) == before


def test_weekend_or_missing_minute_not_forward_filled():
    data = minute_data("2026-06-01T00:00:00Z")
    assert features(data, 200, 0.0001) is not None
    data[150:, 0] += 60000
    assert features(data, 200, 0.0001) is None


def test_standardization_and_fit_do_not_use_later_outcomes():
    rng = np.random.default_rng(123)
    rows = []
    for i in range(700):
        x = rng.normal(size=3)
        rows.append(
            dict(
                part="fit" if i < 600 else "later",
                x=x.tolist(),
                scale=1,
                net=[float(2 * x[0] - 0.1), float(-2 * x[0] - 0.1)],
            )
        )
    model = fit_model(rows, "ridge_alpha_1")
    changed = copy.deepcopy(rows)
    for row in changed[600:]:
        row["x"] = [1000, 1000, 1000]
        row["net"] = [1000, -1000]
    assert fit_model(changed, "ridge_alpha_1") == model
    prediction = predict(model, [dict(x=[1, 0, 0]), dict(x=[-1, 0, 0])])
    assert np.argmax(prediction[0]) == 0
    assert np.argmax(prediction[1]) == 1


def test_tree_can_learn_a_nonlinear_response_without_an_entry_pattern():
    rows = [
        dict(part="fit", x=[float(x)], scale=1, net=[float(abs(x) - 1), float(1 - abs(x) - 0.1)])
        for x in np.linspace(-3, 3, 1200)
    ]
    model = fit_model(rows, "tree_depth_3_min_leaf_100")
    forecasts = predict(model, [dict(x=[-2]), dict(x=[0]), dict(x=[2])])
    assert np.argmax(forecasts, axis=1).tolist() == [0, 1, 0]


def test_selection_does_not_peek_at_future_validity_or_profit():
    rows = [
        dict(
            part="later",
            at=i * 60000,
            end=(i + 2) * 60000,
            date="2026-08-17",
            session="LONDON",
            net=[1, -2],
            stress=[0.5, -2.5],
        )
        for i in range(6)
    ]
    forecasts = np.tile([1.0, 0], (len(rows), 1))
    _, before = evaluate(rows, forecasts, 0, "later")
    rows[0]["net"], rows[0]["stress"] = None, None
    stats, after = evaluate(rows, forecasts, 0, "later")
    assert [r["at"] for r in after] == [r["at"] for r in before] == [0, 120000, 240000]
    assert stats["unresolved"] == 1
    assert not stats["passes_predeclared_screen"]


@pytest.mark.parametrize(
    "symbol,pip,bid,ask,exit_bid,exit_ask",
    [
        ("EURUSD", 0.0001, 1.1, 1.1001, 1.101, 1.1011),
        ("USDJPY", 0.01, 150, 150.01, 150.1, 150.11),
    ],
)
def test_cost_and_currency_conversion(symbol, pip, bid, ask, exit_bid, exit_ask):
    entry = np.array([0, 0, bid, ask, 0, 0, 0, 0, 0, 0])
    end = np.array([0, 0, 0, 0, 0, 0, 0, 0, exit_bid, exit_ask])
    net, stress = outcomes(entry, end, pip, symbol)
    rate = (exit_bid + exit_ask) / 2 if symbol == "USDJPY" else 1
    cost = 12 * rate / (100000 * pip)
    assert net[0] == pytest.approx((exit_bid - ask) / pip - cost)
    assert net[1] == pytest.approx((bid - exit_ask) / pip - cost)
    assert stress[0] == pytest.approx(
        net[0] - cost - ((ask - bid) + (exit_ask - exit_bid)) / (2 * pip)
    )


def test_partition_forward_labels_are_purged():
    data = minute_data("2026-07-24T00:00:00Z", 3000)
    plan = dict(
        start="2026-07-24T00:00:00Z",
        fit_end="2026-07-25T00:00:00Z",
        select_end="2026-08-15T00:00:00Z",
        end="2026-09-05T00:00:00Z",
        cadence_minutes=15,
        availability_delay_ms=250,
        native_quote_ceiling_ms=2000,
        spread_ceiling_pips=3,
    )
    rows, checks = samples(data, "EURUSD", 60, plan)
    assert rows
    assert all(row["end"] < ms(plan["fit_end"]) for row in rows if row["part"] == "fit")
    assert checks["fit:boundary_purge"] > 0


def test_extraction_uses_ordered_quotes_not_cached_bars(tmp_path):
    source = tmp_path / "history" / "source"
    source.mkdir(parents=True)
    index = source / "ticks.sqlite"
    with sqlite3.connect(index) as db:
        db.execute("CREATE TABLE ticks(seq INTEGER PRIMARY KEY,at_ms INTEGER,bid TEXT,ask TEXT)")
        db.executemany(
            "INSERT INTO ticks VALUES(?,?,?,?)",
            [
                (1, 59749, "1.1", "1.1001"),
                (2, 59750, "1.2", "1.2001"),
                (3, 60000, "1.3", "1.3001"),
                (4, 60000, "1.4", "1.4001"),
                (5, 119749, "1.5", "1.5001"),
            ],
        )
    expected_hash = sha(index)
    plan = dict(
        symbols={"EURUSD": expected_hash},
        start="1970-01-01T00:00:00Z",
        end="1970-01-01T00:02:00Z",
        availability_delay_ms=250,
    )
    spec = dict(
        experiment=dict(symbol="EURUSD", start=plan["start"], training_end=plan["end"]),
        index_file="ticks.sqlite",
        index_sha256=expected_hash,
    )
    (source / "acquired-index.json").write_text(json.dumps(spec))
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan))
    extract(source.parent, plan_path, tmp_path / "out")
    minute = load_minutes(tmp_path / "out" / "EURUSD-minutes.csv.gz")
    assert minute[0, 0] == 60000
    assert minute[0, 1] == 59749
    assert minute[0, 2] == 1.1
    assert minute[0, 7] == 60000
    assert minute[0, 8] == 1.3  # first seq at the first exit timestamp, not last tie
    assert minute[1, 6] == 4
    assert sha(index) == expected_hash

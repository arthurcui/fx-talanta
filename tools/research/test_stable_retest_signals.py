from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from fx_talanta.research.baseline import Bar
from tools.research.stable_retest_signals import Retest, breakout_level

START = datetime(2024, 1, 2, 10, tzinfo=UTC)
STEP = timedelta(minutes=15)
LAG = timedelta(milliseconds=250)
D = Decimal


def bar(timeframe, end, low, high, close=10):
    return Bar(
        symbol="EURUSD",
        timeframe=timeframe,
        close_at=end,
        available_at=end + LAG,
        revision=1,
        open=close,
        low=low,
        high=high,
        close=close,
    )


def setup(regime):
    highs, lows = [11] * 24, [9] * 24
    values = (
        ([(16, 12), (19, 12)], [(17, 8), (20, 8)])
        if regime == "BOX"
        else ([(6, 12), (16, 13)], [(4, 7), (10, 8)])
    )
    for i, high in values[0]:
        highs[i] = high
    for i, low in values[1]:
        lows[i] = low
    if regime == "DOWNTREND":
        highs, lows = [20 - low for low in lows], [20 - high for high in highs]
    hours = [bar("H1", START - timedelta(hours=23 - i), lows[i], highs[i]) for i in range(24)]
    quarters = [bar("M15", START - STEP * i, D("9.5"), D("10.5")) for i in reversed(range(15))]
    close = {"BOX": "12.5", "UPTREND": "13.5", "DOWNTREND": "6.5"}[regime]
    signal = bar("M15", START + STEP, 6, 14, D(close))
    return hours, quarters, signal


@pytest.mark.parametrize(("regime", "edge"), [("BOX", 12), ("UPTREND", 13), ("DOWNTREND", 7)])
def test_prior_only_levels_and_first_touch_vs_closed_confirmation(regime, edge):
    hours, quarters, breakout = setup(regime)
    level = breakout_level(hours, quarters, breakout)
    assert (level.regime, level.edge, level.half_width) == (regime, edge, D("0.25"))
    future = bar("H1", START + timedelta(hours=1), 5, 20)
    assert breakout_level(hours + [future], quarters + [breakout], breakout) == level
    test = Retest(level, START + timedelta(hours=3))
    touch = breakout.close_at + timedelta(minutes=2)
    assert test.quote(touch, touch + LAG, edge, edge, eligible=True) == "FIRST_TOUCH"
    assert test.quote(touch + LAG, touch + 2 * LAG, edge, edge, eligible=True) is None
    assert test.confirmed_at is None
    end = breakout.close_at + STEP
    held = bar("M15", end, 5, 16, edge + level.direction)
    assert test.close(held, eligible=True) == "CONFIRMED_RETEST"
    assert test.confirmed_at == end + LAG
    assert test.close(held, eligible=True) is None


def test_interruption_and_unconfirmed_box_close_retire_both_signals():
    hours, quarters, breakout = setup("BOX")
    level = breakout_level(hours, quarters, breakout)
    for losing_coverage in (True, False):
        test = Retest(level, START + timedelta(hours=3))
        failed = bar("M15", breakout.close_at + STEP, 9, 13, 11)
        assert test.close(failed, eligible=not losing_coverage) is None
        stamp = failed.close_at + STEP
        assert test.quote(stamp, stamp + LAG, level.edge, level.edge, eligible=True) is None
        assert test.retired


def test_gap_or_single_episode_at_a_box_edge_does_not_register():
    hours, quarters, breakout = setup("BOX")
    assert breakout_level(hours, quarters[1:], breakout) is None
    hours = [b.model_copy(update={"high": D(12)}) for b in hours]
    assert breakout_level(hours, quarters, breakout) is None


@pytest.mark.parametrize(
    ("symbol", "lag", "spread", "expected"),
    [
        ("EURUSD", 2000, "0.0003", "FIRST_TOUCH"),
        ("EURUSD", 2001, "0.0003", None),
        ("EURUSD", 250, "0.00031", None),
        ("USDJPY", 2000, "0.03", "FIRST_TOUCH"),
        ("USDJPY", 250, "0.031", None),
    ],
)
def test_native_touch_requires_freshness_and_pair_specific_spread(symbol, lag, spread, expected):
    hours, quarters, breakout = setup("BOX")
    hours = [b.model_copy(update={"symbol": symbol}) for b in hours]
    quarters = [b.model_copy(update={"symbol": symbol}) for b in quarters]
    breakout = breakout.model_copy(update={"symbol": symbol})
    level = breakout_level(hours, quarters, breakout)
    observe = Retest(level, START + timedelta(hours=3))
    stamp = breakout.close_at + timedelta(minutes=1)
    bid = level.edge - D(spread) / 2
    assert (
        observe.quote(
            stamp, stamp + timedelta(milliseconds=lag), bid, bid + D(spread), eligible=True
        )
        == expected
    )

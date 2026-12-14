"""Live stop/target manager: same rules as the screener, plus broker-side limits."""

from dataclasses import replace

import pytest

from fx_talanta.demo import ratchet
from fx_talanta.research import b01_screen, screener
from tests.test_screener import ZERO, random_walk, series  # noqa: F401 (fixture)


def plan(side=1, quoted=1000, stop=10, target=20, exit_at=10_000, **kw):
    return ratchet.Plan(side, quoted, stop, target, exit_at, **kw)


def test_initial_levels_and_backstop_target():
    p = plan(ratchet_points=10)
    levels = ratchet.initial(p)
    assert (levels.stop, levels.target) == (990, 1020)
    assert ratchet.server_target(p, levels) == 1030  # one step beyond the trigger
    fixed = plan()
    assert ratchet.server_target(fixed, ratchet.initial(fixed)) == 1020
    short = plan(side=-1, ratchet_points=10)
    assert ratchet.initial(short) == ratchet.Levels(1010, 980)
    assert ratchet.server_target(short, ratchet.initial(short)) == 970


def test_after_minute_ratchets_several_steps_and_trails():
    p = plan(ratchet_points=10)
    levels = ratchet.after_minute(p, ratchet.initial(p), 1045)
    # Triggers at 1020, 1030 and 1040: stop to 1030, next trigger 1050.
    assert levels == ratchet.Levels(1030, 1050, 3)
    assert ratchet.after_minute(p, levels, 1049) == levels
    trail = plan(target=None, trail_points=5)
    moved = ratchet.after_minute(trail, ratchet.initial(trail), 1012)
    assert moved == ratchet.Levels(1007, None, 1)
    assert ratchet.after_minute(trail, moved, 1008) == moved  # never loosens


def test_decide_moves_closes_and_refuses_loosening():
    p = plan(ratchet_points=10)
    old = ratchet.initial(p)
    new = ratchet.after_minute(p, old, 1022)
    move = ratchet.decide(p, old, new, now=60, exit_price=1021, minimum_stop=5)
    assert move == ratchet.Move("MOVE", stop=1010, target=1040, reason="RATCHET")
    assert ratchet.decide(p, new, new, now=60, exit_price=1021, minimum_stop=5).kind == "HOLD"
    near = ratchet.decide(p, old, new, now=60, exit_price=1012, minimum_stop=5)
    assert (near.kind, near.reason) == ("CLOSE", "STOP_TOO_CLOSE")
    late = ratchet.decide(p, old, old, now=10_000, exit_price=1000, minimum_stop=5)
    assert (late.kind, late.reason) == ("CLOSE", "MAX_HOLD")
    with pytest.raises(ValueError, match="tighten"):
        ratchet.decide(p, new, old, now=60, exit_price=1021, minimum_stop=5)
    with pytest.raises(ValueError):
        plan(stop=0)


def test_replay_matches_screener_unit_cases():
    flat = (1000, 1001, 999, 1000, 2)
    up = (1000, 1025, 999, 1020, 2)
    pullback = (1020, 1021, 1011, 1015, 2)
    s = series([flat, up, pullback])
    sig = replace(
        screener.Signal(s.minute[0], 1, 10, 20, s.minute[0] + 600, s.minute[0] + 60),
        ratchet_points=10,
    )
    trade = screener.simulate(s, [sig], ZERO).trades[0]
    result = ratchet.replay(plan(quoted=trade.entry, exit_at=sig.exit_at, ratchet_points=10), s, 0)
    assert (result.price, result.reason, result.levels.stop) == (1012, "TRAIL", 1012)
    assert (trade.exit, trade.reason, trade.stop) == (1012, "TRAIL", 1012)


def _compare(s, signals):
    """Run screener and live replay over the same signals; return (same, backstop, total)."""
    by_time = {x.available_at: x for x in signals}
    index = {minute: i for i, minute in enumerate(s.minute)}
    same = backstop = 0
    trades = screener.simulate(s, signals, ZERO).trades
    for t in trades:
        sig = by_time[t.signal_at]
        p = ratchet.Plan(
            sig.side,
            t.entry,  # zero costs: fill equals the quoted price
            sig.stop_points,
            sig.target_points,
            sig.exit_at,
            sig.trail_points,
            sig.ratchet_points,
        )
        live = ratchet.replay(p, s, index[t.entry_at])
        if sig.ratchet_points is not None and live.reason.startswith("TARGET"):
            backstop += 1
            continue
        assert (s.minute[live.minute], live.price, live.reason, live.levels.stop) == (
            t.exit_at,
            t.exit,
            t.reason,
            t.stop,
        ), (t, live)
        assert live.levels.steps == t.steps
        same += 1
    return same, backstop, len(trades)


@pytest.mark.parametrize("mode", ["fixed", "ratchet", "trail"])
def test_live_replay_reproduces_screener_exits(random_walk, mode):  # noqa: F811
    s, _, _ = random_walk.series("EURUSD", "development")
    signals = b01_screen.signals(s)
    if mode == "ratchet":
        signals = [
            replace(x, target_points=x.stop_points, ratchet_points=x.stop_points) for x in signals
        ]
    elif mode == "trail":
        signals = [replace(x, target_points=None, trail_points=x.stop_points) for x in signals]
    same, backstop, total = _compare(s, signals)
    assert total > 200
    # A backstop fill needs one minute to cross a whole ratchet step past the trigger.
    assert backstop <= total // 100
    assert same + backstop == total

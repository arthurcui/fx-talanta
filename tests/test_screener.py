"""M1 screener execution rules, costs, bias control and reference-replay parity."""

import time
from array import array
from datetime import UTC, date, datetime

import pytest

from fx_talanta.research import b01_screen, m1, registry, screener
from tools.research import b01_m1_parity, synthetic_history

T0 = int(datetime(2024, 1, 3, 12, tzinfo=UTC).timestamp())
ZERO = screener.Costs("zero", 0.0, 0, 0.0, 0.0, 100, None)


def series(rows, symbol="EURUSD"):
    """rows: (bid_open, bid_high, bid_low, bid_close, spread) per consecutive minute."""
    cols = [array("q") for _ in m1.FIELDS]
    for i, (o, h, lo, c, spread) in enumerate(rows):
        for col, value in zip(
            cols,
            (T0 + 60 * i, o, h, lo, c, o + spread, h + spread, lo + spread, c + spread),
            strict=True,
        ):
            col.append(value)
    return m1.Series(symbol, *cols)


def signal(side=1, stop=10, target=20, exit_after=600, **kw):
    return screener.Signal(
        available_at=T0,
        side=side,
        stop_points=stop,
        target_points=target,
        exit_at=T0 + exit_after,
        expires_at=T0 + 60,
        **kw,
    )


def run(rows, sig, costs=ZERO, **kw):
    return screener.simulate(series(rows), [sig], costs, **kw)


def test_long_target_stop_and_time_exits():
    flat = (1000, 1001, 999, 1000, 2)
    hit_target = run([flat, (1000, 1025, 999, 1020, 2)], signal()).trades[0]
    assert (hit_target.reason, hit_target.entry, hit_target.exit) == ("TARGET", 1002, 1022)
    assert hit_target.gross_r == pytest.approx(2.0)
    hit_stop = run([flat, (1000, 1001, 990, 995, 2)], signal()).trades[0]
    assert (hit_stop.reason, hit_stop.exit) == ("STOP", 992)
    timed = run([flat] * 12, signal(exit_after=300)).trades[0]
    assert timed.reason == "TIME" and timed.exit_at == T0 + 300 and timed.exit == 1000


def test_same_minute_stop_and_target_counts_as_stop_and_gaps_fill_worse():
    flat = (1000, 1001, 999, 1000, 2)
    both = run([flat, (1000, 1030, 980, 1000, 2)], signal()).trades[0]
    assert both.reason == "STOP"
    gap = run([flat, (980, 985, 975, 982, 2)], signal()).trades[0]
    assert gap.reason == "STOP_GAP" and gap.exit == 980  # worse than the 992 stop


def test_short_side_uses_ask_for_exits():
    flat = (1000, 1001, 999, 1000, 4)
    trade = run([flat, (1000, 1007, 999, 1004, 4)], signal(side=-1)).trades[0]
    # Short fills at BID 1000; stop at 1010 is touched when ASK high reaches 1011.
    assert (trade.entry, trade.stop, trade.reason, trade.exit) == (1000, 1010, "STOP", 1010)


def test_ratchet_moves_stop_and_target_instead_of_exiting():
    flat = (1000, 1001, 999, 1000, 2)
    up = (1000, 1025, 999, 1020, 2)  # bid high reaches the 1022 target
    pullback = (1020, 1021, 1011, 1015, 2)
    fixed = run([flat, up, pullback], signal()).trades[0]
    assert fixed.reason == "TARGET"
    ratchet = run([flat, up, pullback], signal(ratchet_points=10)).trades[0]
    # Stop moved to 1022 - 10 = 1012 after minute 1, target to 1032; exit on the pullback.
    assert (ratchet.reason, ratchet.exit, ratchet.stop) == ("TRAIL", 1012, 1012)
    assert ratchet.target == 1032
    assert ratchet.steps == 1 and ratchet.gross_r == pytest.approx(1.0)
    surge = (1000, 1045, 999, 1040, 2)
    three = run([flat, surge, (1040, 1041, 1030, 1031, 2)], signal(ratchet_points=10)).trades[0]
    assert (three.steps, three.stop, three.exit) == (3, 1032, 1032)
    gap = run([flat, up, (1005, 1006, 1004, 1005, 2)], signal(ratchet_points=10)).trades[0]
    assert (gap.reason, gap.exit) == ("TRAIL_GAP", 1005)


def test_moved_stop_applies_from_the_next_minute_only():
    flat = (1000, 1001, 999, 1000, 2)
    wide = (1000, 1025, 995, 1000, 2)  # reaches the target and dips below 1012 in one minute
    trade = run([flat, wide, flat], signal(ratchet_points=10, exit_after=180)).trades[0]
    # Not stopped inside minute 1; minute 2 opens at 1000, below the moved 1012 stop.
    assert (trade.reason, trade.exit_at, trade.exit) == ("TRAIL_GAP", T0 + 120, 1000)


def test_trailing_stop_and_short_ratchet():
    flat = (1000, 1001, 999, 1000, 2)
    trail = run(
        [flat, (1000, 1025, 999, 1020, 2), (1022, 1023, 1011, 1015, 2)],
        signal(target=None, trail_points=5),
    ).trades[0]
    assert (trail.reason, trail.exit) == ("TRAIL", 1020)
    short = run(
        [flat, (1000, 1001, 975, 978, 2), (985, 993, 984, 990, 2)],
        signal(side=-1, ratchet_points=10),
    ).trades[0]
    # Short at BID 1000: target 980 reached by ASK low 977, stop moves to 990.
    assert (short.reason, short.exit, short.steps) == ("TRAIL", 990, 1)
    assert short.gross_r == pytest.approx(1.0)


def test_entry_guards_spread_expiry_and_adverse_move():
    wide = (1000, 1001, 999, 1000, 150)
    assert run([wide] * 3, signal()).skipped == {"NO_ENTRY_BEFORE_EXPIRY": 1}
    late = screener.Signal(T0, 1, 10, 20, T0 + 600, T0 + 1)
    shifted = run([(1000, 1001, 999, 1000, 2)] * 12, late)
    assert len(shifted.trades) == 1 and shifted.trades[0].entry_at == T0
    guarded = screener.Costs("g", 0.0, 0, 0.0, 0.0, 100, 5)
    adverse = run([(1010, 1011, 1009, 1010, 2)] * 3, signal(reference_bid=1000), guarded)
    assert adverse.skipped == {"NO_ENTRY_BEFORE_EXPIRY": 1}


def test_one_position_at_a_time_and_warmup_filter():
    rows = [(1000, 1001, 999, 1000, 2)] * 30
    first = signal(exit_after=900)
    second = screener.Signal(T0 + 300, 1, 10, 20, T0 + 1200, T0 + 360)
    screen = screener.simulate(series(rows), [first, second], ZERO)
    assert len(screen.trades) == 1 and screen.skipped == {"POSITION_OPEN": 1}
    warm = screener.simulate(series(rows), [first, second], ZERO, trade_from=T0 + 60)
    assert len(warm.trades) == 1 and warm.trades[0].signal_at == T0 + 300
    assert warm.skipped == {"WARMUP": 1}


def test_costs_are_charged_in_r():
    flat = (1000, 1001, 999, 1000, 2)
    costs = screener.Costs("c", 5.0, 1, 0.0, 0.0, 100, None)
    trade = run([flat, (1000, 1030, 999, 1020, 2)], signal(), costs).trades[0]
    assert trade.entry == 1003  # ask + 1 point slippage
    assert trade.commission_r == pytest.approx(10 / 10)  # $10 round trip / ($1 x 10 pts)
    assert trade.net_r == pytest.approx(trade.gross_r - 1.0)


def test_financing_counts_new_york_rollovers_with_wednesday_triple():
    tue = int(datetime(2024, 1, 9, 20, tzinfo=UTC).timestamp())  # winter: rollover 22:00
    nights = list(screener.rollover_epochs(tue, tue + 2 * 86_400))
    assert [n for _, n in nights] == [1, 3]
    summer = int(datetime(2024, 7, 10, 20, 30, tzinfo=UTC).timestamp())
    (moment, count), *_ = screener.rollover_epochs(summer, summer + 3600)
    assert datetime.fromtimestamp(moment, UTC).hour == 21 and count == 3


def test_metrics_and_verdict():
    trades = [
        screener.Trade(T0 + i, T0 + i, T0 + i + 60, 1, 0, 0, 0, 0, 10, "X", 0, r, 0, 0, r)
        for i, r in enumerate([2.0, -1.0] * 60)
    ]
    m = screener.metrics(trades)
    assert m["trades"] == 120 and m["mean_net_r"] == pytest.approx(0.5)
    assert m["mean_net_r_ci95"][0] > 0 and m["profit_factor"] == pytest.approx(2.0)
    assert screener.verdict(m, m) == "SCREEN_PASS"
    assert screener.verdict(screener.metrics(trades[:50]), m) == "INSUFFICIENT_TRADES"


@pytest.fixture(scope="module")
def random_walk(tmp_path_factory):
    root = tmp_path_factory.mktemp("rw")
    synthetic_history.write(root, date(2018, 1, 1), date(2018, 6, 30), seed=11, persistence=0)
    _, folder = registry.register(
        root,
        tmp_path_factory.mktemp("reg"),
        {"start": "2018-01-01", "development_end": "2018-06-01", "validation_end": "2018-06-15"},
    )
    return registry.Registered(folder, root)


def test_no_edge_on_a_zero_spread_random_walk(random_walk):
    """Lookahead guard: a driftless walk must not produce a significant gross edge."""
    rs = []
    for symbol in ("EURUSD", "USDJPY"):
        s, _, _ = random_walk.series(symbol, "development")
        bid = tuple(getattr(s, f) for f in m1.PRICE_FIELDS[:4])
        mid = m1.Series(symbol, s.minute, *bid, *bid)
        screen = screener.simulate(mid, b01_screen.signals(mid), ZERO)
        rs += [t.gross_r for t in screen.trades]
    mean = sum(rs) / len(rs)
    sd = (sum((r - mean) ** 2 for r in rs) / (len(rs) - 1)) ** 0.5
    assert len(rs) > 500
    assert abs(mean) < 3 * sd / len(rs) ** 0.5


def test_ratchet_exits_have_no_edge_on_a_zero_spread_random_walk(random_walk):
    """Exit management alone must not create a gross edge on a driftless walk."""
    from dataclasses import replace

    rs = []
    for symbol in ("EURUSD", "USDJPY"):
        s, _, _ = random_walk.series(symbol, "development")
        bid = tuple(getattr(s, f) for f in m1.PRICE_FIELDS[:4])
        mid = m1.Series(symbol, s.minute, *bid, *bid)
        signals = [
            replace(x, target_points=x.stop_points, ratchet_points=x.stop_points // 2 or 1)
            for x in b01_screen.signals(mid)
        ]
        rs += [t.gross_r for t in screener.simulate(mid, signals, ZERO).trades]
    mean = sum(rs) / len(rs)
    sd = (sum((r - mean) ** 2 for r in rs) / (len(rs) - 1)) ** 0.5
    assert len(rs) > 500
    assert abs(mean) < 3 * sd / len(rs) ** 0.5


def test_b01_screener_matches_reference_replay(random_walk):
    s, start, _ = random_walk.series("USDJPY", "development")
    trade_start = registry.epoch("2018-02-13")
    window = s.slice(start, trade_start + 86_400)
    began = time.monotonic()
    result = b01_m1_parity.compare(window, trade_start, trade_start + 86_400)
    assert result["reference_trades"] >= 5, result
    assert result["identical"], result
    assert time.monotonic() - began < 300


def test_b01_screen_report_covers_both_cost_scenarios(random_walk):
    result = b01_screen.screen(random_walk, "development", warmup_days=0)
    assert result["dataset_id"] == random_walk.dataset_id
    for item in result["symbols"].values():
        assert item["base"]["metrics"]["trades"] > 100
        assert item["stress"]["metrics"]["mean_net_r"] < item["base"]["metrics"]["mean_net_r"]
        assert item["verdict"] in {"SCREEN_FAIL", "INSUFFICIENT_TRADES"}  # no edge in noise
        assert item["base"]["execution_enabled"] is False

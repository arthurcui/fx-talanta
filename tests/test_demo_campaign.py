"""Phase 5 run wiring: authorization limits, broker bars, B01 entry, day roll, management."""

import hashlib
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from fx_talanta.demo import campaign, ratchet
from fx_talanta.demo.campaign import Authorization
from fx_talanta.demo.driver import Bar, RatchetDriver
from fx_talanta.research import b01_screen, registry
from tests.test_demo_driver import EA, T0, flat
from tests.test_demo_execution import make
from tools.fixtures.demo_execution_fixtures import example
from tools.fixtures.shadow_fixtures import NOW
from tools.research import synthetic_history


def ms(*args):
    return int(datetime(*args, tzinfo=UTC).timestamp() * 1000)


def authorization(**changes):
    values = dict(
        statement_sha256=hashlib.sha256(b"owner statement").hexdigest(),
        issued_ms=ms(2026, 12, 1, 20),
        symbol="EURUSD",
        entry_mode="B01_SIGNAL",
        entries=1,
        lot_units=1_000_000,
        per_entry_bps=10,
        entry_from_ms=ms(2026, 12, 2, 13, 59),
        entry_seconds=120,
        hold_until_ms=ms(2026, 12, 7, 14),
    )
    return Authorization(**(values | changes))


def test_authorization_terms_and_limits():
    a = authorization()
    assert a.management_until_ms == ms(2026, 12, 7, 14, 30)
    assert a.budget_terms() == dict(
        starts_ms=ms(2026, 12, 2, 13, 59),
        expires_ms=ms(2026, 12, 2, 14, 1),
        entries=1,
        lot_units=1_000_000,
        per_entry_bps=10,
        total_bps=10,
    )
    for changes, reason in [
        (dict(entries=2), "ONE_ENTRY"),
        (dict(lot_units=3_000_000), "LOT_LIMIT"),
        (dict(lot_units=1_500_000), "LOT_LIMIT"),
        (dict(per_entry_bps=30), "RISK_LIMIT"),
        (dict(entry_seconds=600), "ENTRY_WINDOW"),
        (dict(issued_ms=ms(2026, 11, 30, 12)), "NOT_FRESH"),
        (dict(issued_ms=ms(2026, 12, 2, 14)), "NOT_FRESH"),
        (dict(hold_until_ms=ms(2026, 12, 8, 14)), "HOLD_LIMIT"),  # over 5 days
        (dict(hold_until_ms=ms(2026, 12, 2, 14, 30)), "HOLD_LIMIT"),  # under an hour
        (dict(hold_until_ms=ms(2026, 12, 5, 14)), "MARKET_HOURS"),  # Saturday
        (dict(hold_until_ms=ms(2026, 12, 4, 19, 30)), "MARKET_HOURS"),  # Friday evening
        (dict(hold_until_ms=ms(2026, 12, 3, 21)), "MARKET_HOURS"),  # daily rollover
        (dict(entry_mode="ANY"), "INVALID"),
        (dict(statement_sha256="0" * 64), "INVALID"),
    ]:
        with pytest.raises(ValueError, match=reason):
            authorization(**changes)
    # US daylight saving starts on 14 March 2027: the quote-clock offset changes.
    with pytest.raises(ValueError, match="DST"):
        authorization(
            issued_ms=ms(2027, 3, 11, 20),
            entry_from_ms=ms(2027, 3, 12, 9),
            hold_until_ms=ms(2027, 3, 15, 14),
        )


def test_minute_bars_from_broker_ticks():
    offset = 7_200_000  # server time is UTC + 2 h
    start = ms(2026, 12, 2, 14) + offset
    ticks = [
        (start + 1_000, 1.10001, 1.10011),
        (start + 2_000, 0.0, 1.10012),  # ask-only tick: skipped
        (start + 30_000, 1.10021, 1.10029),
        (start + 59_999, 1.09995, 1.10004),
        (start + 61_000, 1.10100, 1.10110),
        (start + 125_000, 1.10200, 1.10210),  # minute not complete yet
    ]
    bars = campaign.minute_bars(
        ticks, symbol="EURUSD", offset_ms=offset, now_ms=ms(2026, 12, 2, 14, 2)
    )
    at = ms(2026, 12, 2, 14) // 1000
    assert bars == [
        Bar(at, 110021, 109995, 110029, 110004),
        Bar(at + 60, 110100, 110100, 110110, 110110),
    ]
    with pytest.raises(ValueError, match="ORDER"):
        campaign.minute_bars(ticks[::-1], symbol="EURUSD", offset_ms=offset, now_ms=start)
    with pytest.raises(ValueError, match="GRID"):
        campaign.minute_bars(
            [(start, 1.100015, 1.1002)], symbol="EURUSD", offset_ms=offset, now_ms=start
        )


def test_series_from_broker_rates():
    offset = 7_200_000
    at = ms(2026, 12, 2, 14) // 1000
    rates = [
        dict(time=at + 7200 + 60 * i, open=1.1, high=1.1001, low=1.0999, close=1.1, spread=8)
        for i in range(3)
    ]
    series = campaign.series_from_rates("EURUSD", rates, offset_ms=offset, now_ms=(at + 150) * 1000)
    assert list(series.minute) == [at, at + 60]
    assert (series.bid_high[0], series.ask_high[0]) == (110010, 110018)
    with pytest.raises(ValueError, match="ORDERED"):
        campaign.series_from_rates(
            "EURUSD", rates[::-1], offset_ms=offset, now_ms=(at + 999) * 1000
        )


@pytest.fixture(scope="module")
def history(tmp_path_factory):
    root = tmp_path_factory.mktemp("walk")
    synthetic_history.write(root, date(2018, 1, 1), date(2018, 1, 31), seed=5, persistence=0)
    _, folder = registry.register(
        root,
        tmp_path_factory.mktemp("reg"),
        {"start": "2018-01-01", "development_end": "2018-01-26", "validation_end": "2018-01-29"},
    )
    series, _, _ = registry.Registered(folder, root).series("EURUSD", "development")
    return series


def hold_end(at_ms):
    """First 12:00 UTC on a weekday, one to four days after ``at_ms``."""
    day = at_ms - at_ms % 86_400_000 + 43_200_000
    return next(t for t in (day + n * 86_400_000 for n in range(1, 5)) if campaign.managed_hours(t))


def window(at_ms, mode):
    return authorization(
        issued_ms=at_ms - 3_600_000,
        entry_from_ms=at_ms - 30_000,
        entry_seconds=120,
        entry_mode=mode,
        hold_until_ms=hold_end(at_ms),
    )


def test_entry_signal_matches_b01_at_the_window_close(history):
    closes = list(b01_screen.closes(history))
    signals = {s.available_at: s for s in b01_screen.signals(history)}
    hits = 0
    for close in closes[-150:]:
        live = history.slice(history.minute[0], close.at)  # completed minutes only
        now = close.at * 1000 + 20_000
        strict = campaign.entry_signal(window(close.at * 1000, "B01_SIGNAL"), live, now)
        trend = campaign.entry_signal(window(close.at * 1000, "B01_TREND"), live, now)
        reference = signals.get(close.at)
        if reference is None:
            assert strict is None
        else:
            hits += 1
            assert (strict.side, strict.stop_points, strict.reference_bid) == (
                reference.side,
                reference.stop_points,
                reference.reference_bid,
            )
            assert strict.target_points == strict.ratchet_points == strict.stop_points
        assert trend.side == close.trend and trend.stop_points == close.stop_points
    assert hits > 3
    # Too late for the signal, or outside the authorized window: no entry.
    close = closes[-1]
    live = history.slice(history.minute[0], close.at)
    a = window(close.at * 1000, "B01_TREND")
    assert campaign.entry_signal(a, live, close.at * 1000 + 60_000) is None
    assert campaign.entry_signal(replace_window(a, 300_000), live, close.at * 1000 + 20_000) is None


def replace_window(a, shift_ms):
    return Authorization(
        **{
            **a.__dict__,
            "entry_from_ms": a.entry_from_ms + shift_ms,
            "issued_ms": a.issued_ms + shift_ms,
        }
    )


def test_entry_prices_are_what_the_driver_expects(tmp_path):
    signal = campaign.Signal(
        available_at=T0,
        side=1,
        stop_points=220,
        target_points=220,
        exit_at=T0 + 3600,
        expires_at=T0 + 60,
        ratchet_points=220,
    )
    plan = campaign.entry_plan(signal, 110020)
    assert campaign.entry_prices(plan, "EURUSD") == (Decimal("1.0980"), Decimal("1.1046"))
    entry, _ = example()
    assert (entry.payload.stop, entry.payload.target) == (Decimal("1.098"), Decimal("1.1046"))
    c = make(tmp_path)
    RatchetDriver(c, entry, plan, minimum_stop=10)
    with pytest.raises(ValueError, match="PLAN_DOES_NOT_MATCH"):
        RatchetDriver(c, entry, replace(plan, stop_points=200), minimum_stop=10)


EVIDENCE = "e" * 64
LONG = ratchet.Plan(1, 110020, 220, 220, T0 + 3 * 86_400, ratchet_points=220)
MIDNIGHT = ms(2026, 1, 6)  # NOW is Monday 5 January 2026, 12:00 UTC


@pytest.fixture
def managed(tmp_path):
    (tmp_path / "db").mkdir()
    c = make(tmp_path / "db")
    entry, s = example()
    c.publish(entry, s, NOW)
    ea = EA(c)
    ea.receipt(entry)
    ea.state(entry, 4, "PROTECTED", 9_000_000, "1.098")
    return c, ea, entry, campaign.Manager(c, entry, LONG, minimum_stop=10)


def quote(manager, now, bars, equity="10000", flows_known=True, bid="1.1022", ask="1.1024"):
    return manager.tick(
        now,
        bars,
        bid=bid,
        ask=ask,
        quote_age_ms=400,
        equity=equity,
        flows_known=flows_known,
        evidence_hash=EVIDENCE,
    )


def test_management_rolls_the_loss_state_at_midnight(managed):
    c, ea, entry, manager = managed
    bars = [flat(T0)]
    assert quote(manager, MIDNIGHT - 60_000, bars).kind == "HOLD"
    # The new day's request needs the rolled loss state; the larger equity is the boundary.
    bars.append(flat(MIDNIGHT // 1000, high=110250))
    decision = quote(manager, MIDNIGHT + 61_000, bars, equity="9990")
    assert decision.kind == "MOVE"
    ledger = campaign._ledger_and_flags(c)[0]
    assert (ledger.day, ledger.start, ledger.daily_loss) == (date(2026, 1, 6), 10000, 10)
    p = decision.envelope.payload
    assert (p.stop, p.target, p.expected_state_version) == (Decimal("1.1002"), Decimal("1.1068"), 4)
    snapshot = campaign.entry_snapshot(c, decision.envelope)
    assert (snapshot.day_start, snapshot.day_loss, snapshot.measured_at_ms) == (
        10000,
        10,
        MIDNIGHT + 61_000,
    )
    assert (snapshot.bid, snapshot.symbol_occupied) == (Decimal("1.1022"), True)


def test_no_roll_without_evidence_on_both_sides_of_midnight(managed):
    c, ea, entry, manager = managed
    bars = [flat(T0), flat(MIDNIGHT // 1000, high=110250)]
    assert quote(manager, MIDNIGHT - 600_000, bars).kind == "HOLD"  # too early
    late = quote(manager, MIDNIGHT + 61_000, bars)
    assert (late.kind, late.reason) == ("WAIT", "LOSS_STATE_NOT_ROLLED")
    roll = campaign.DayRoll(c)
    roll.observe(MIDNIGHT - 60_000, "10000", flows_known=True, evidence_hash=EVIDENCE)
    assert (
        roll.observe(MIDNIGHT + 60_000, "10000", flows_known=False, evidence_hash=EVIDENCE)
        == "ROLL_EVIDENCE_MISSING"
    )
    # The next midnight can roll again; the driver then resumes.
    nxt = MIDNIGHT + 86_400_000
    quote(manager, nxt - 30_000, bars)
    assert quote(manager, nxt + 30_000, bars).kind == "MOVE"
    assert campaign._ledger_and_flags(c)[0].day == date(2026, 1, 7)

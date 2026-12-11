from datetime import UTC, datetime, timedelta

import pytest

from fx_talanta.toolkit import cli, events, limits, sizing, stats
from fx_talanta.toolkit.journal import Journal
from fx_talanta.toolkit.market import NEW_YORK, pair, swap_nights, trading_day

NOON = datetime(2027, 1, 12, 15, 0, tzinfo=UTC)  # 10:00 New York, no event, no rollover


def ny(*args):
    return datetime(*args, tzinfo=NEW_YORK)


def test_eurusd_size_counts_the_spread_in_the_loss():
    s = sizing.size(
        "EURUSD", balance=20_000, risk_pct=0.5, entry=1.0850, stop=1.0825, target=1.09, at=NOON
    )
    assert s.side == "long"
    assert s.stop_pips == pytest.approx(25.0)
    assert s.pip_value == pytest.approx(10.0)
    assert s.lots == 0.38  # 100 / (26 pips x $10) = 0.3846, floored
    assert s.risk == pytest.approx(0.38 * 26 * 10)
    assert s.risk <= 100
    assert s.reward_r == pytest.approx((50 - 1) / 26)
    assert s.breakeven_win_rate == pytest.approx(1 / (1 + 49 / 26))
    assert s.swap_per_night == pytest.approx(-10.6 * 0.38)
    assert s.warnings == []


def test_usdjpy_short_in_a_cad_account():
    s = sizing.size(
        "USD/JPY",
        balance=20_000,
        risk_pct=0.5,
        entry=155.20,
        stop=155.60,
        account_currency="CAD",
        usd_to_account=1.38,
        at=NOON,
    )
    pip_value = 100_000 * 0.01 / 155.20 * 1.38
    assert s.side == "short"
    assert s.pip_value == pytest.approx(pip_value)
    assert s.lots == 0.27
    assert s.risk == pytest.approx(0.27 * 41.2 * pip_value)
    assert s.swap_per_night == pytest.approx(-14.9 * 0.27 * 1.38)


def test_size_warnings_and_rejections():
    tiny = sizing.size("EURUSD", balance=500, risk_pct=0.5, entry=1.08, stop=1.07, at=NOON)
    assert tiny.lots == 0 and "too wide" in tiny.warnings[0]
    tight = sizing.size("EURUSD", balance=20_000, risk_pct=1, entry=1.08, stop=1.0795, at=NOON)
    assert any("spread is" in w for w in tight.warnings)
    late = sizing.size(
        "USDJPY", balance=20_000, risk_pct=1, entry=150, stop=149.5, at=ny(2027, 1, 12, 17, 20)
    )
    assert late.spread_pips == pair("USDJPY").rollover_spread_pips
    assert any("rollover" in w for w in late.warnings)
    inside = sizing.size(
        "EURUSD", balance=20_000, risk_pct=1, entry=1.08, stop=1.075, target=1.08005, at=NOON
    )
    assert any("inside the spread" in w for w in inside.warnings)
    with pytest.raises(ValueError, match="profit side"):
        sizing.size("EURUSD", balance=1, risk_pct=1, entry=1.08, stop=1.07, target=1.06)
    with pytest.raises(ValueError, match="only EURUSD and USDJPY"):
        sizing.size("XAUUSD", balance=1, risk_pct=1, entry=2, stop=1)


def test_swap_nights_and_trading_day():
    assert swap_nights(ny(2027, 1, 11, 12), ny(2027, 1, 12, 12)) == 1  # Monday to Tuesday
    assert swap_nights(ny(2027, 1, 13, 12), ny(2027, 1, 14, 12)) == 3  # Wednesday roll
    assert swap_nights(ny(2027, 1, 15, 12), ny(2027, 1, 18, 12)) == 1  # over a weekend
    assert swap_nights(ny(2027, 1, 12, 9), ny(2027, 1, 12, 16)) == 0
    assert trading_day(ny(2027, 1, 11, 18)).isoformat() == "2027-01-12"
    assert trading_day(ny(2027, 1, 11, 16, 59)).isoformat() == "2027-01-11"


def test_calendar_matches_the_official_lists():
    names = [e.name for e in events.EVENTS]
    assert names.count("US CPI") == 13
    assert names.count("US jobs report (NFP)") == 12
    assert sum("FOMC" in n for n in names) == 8
    assert sum("ECB" in n for n in names) == 9
    assert sum("BoJ" in n for n in names) == 9
    assert all(e.start.weekday() < 5 for e in events.EVENTS)
    assert max(e.start.date() for e in events.EVENTS) == events.CALENDAR_THROUGH


def test_event_check_by_pair_and_time():
    nfp = datetime(2027, 1, 8, 13, 30, tzinfo=UTC)  # 08:30 New York in winter
    hits = events.check("EURUSD", nfp - timedelta(minutes=20))
    assert [(h.event.name, h.status, round(h.minutes)) for h in hits] == [
        ("US jobs report (NFP)", "upcoming", -20)
    ]
    assert events.check("USDJPY", nfp + timedelta(minutes=10))[0].status == "just passed"
    assert events.check("USDJPY", nfp + timedelta(minutes=45)) == []
    ecb = datetime(2026, 12, 17, 13, 15, tzinfo=UTC)  # 14:15 Frankfurt
    assert events.check("EURUSD", ecb + timedelta(minutes=50))[0].status == "now"
    assert events.check("USDJPY", ecb) == []
    boj = datetime(2026, 12, 18, 3, 0, tzinfo=UTC)  # 12:00 Tokyo
    assert events.check("USDJPY", boj)[0].event.currency == "JPY"
    assert events.check("EURUSD", boj) == []
    assert events.expired(datetime(2027, 12, 18, tzinfo=UTC))
    assert not events.expired(datetime(2027, 12, 17, tzinfo=UTC))


def test_extra_events_file(tmp_path):
    path = tmp_path / "events.csv"
    path.write_text(
        "date,start,end,timezone,currency,name\n"
        "2027-01-12,10:00,11:00,America/New_York,usd,Fed chair testimony\n",
        encoding="utf-8",
    )
    extra = events.load_extra(path)
    assert extra[0].currency == "USD"
    assert events.check("USDJPY", NOON, extra=extra)[0].status == "now"
    assert events.load_extra(tmp_path / "missing.csv") == ()


def _sized(**kw):
    base = dict(balance=10_000, risk_pct=1, entry=1.1000, stop=1.0950, at=NOON)
    return sizing.size("EURUSD", **{**base, **kw})


def test_journal_round_trip(tmp_path):
    journal = Journal(tmp_path / "j.csv")
    s = _sized()
    t = journal.open_trade(s, setup="breakout", at=NOON)
    assert t.id == 1 and t.lots == s.lots and t.risk == pytest.approx(s.risk, abs=0.01)
    closed = journal.close_trade(1, exit_price=1.1050, at=NOON + timedelta(hours=2))
    assert closed.pnl_source == "prices"
    assert float(closed.pnl) == pytest.approx(50 * 10 * s.lots)
    assert float(closed.r) == pytest.approx(50 / 51, abs=1e-3)
    second = journal.open_trade(_sized(), lots=0.05, at=NOON)
    assert second.id == 2 and second.risk == pytest.approx(0.05 * 51 * 10)
    journal.close_trade(2, exit_price=1.0950, pnl=-27.0, at=NOON + timedelta(hours=1))
    loaded = journal.load()
    assert [t.pnl_source for t in loaded] == ["prices", "broker"]
    assert float(loaded[1].r) == pytest.approx(-27 / 25.5, abs=1e-3)
    with pytest.raises(ValueError, match="already closed"):
        journal.close_trade(2, exit_price=1.0)
    with pytest.raises(ValueError, match="no trade"):
        journal.close_trade(9, exit_price=1.0)
    with pytest.raises(ValueError, match="before the open"):
        journal.open_trade(_sized(), at=NOON)
        journal.close_trade(3, exit_price=1.1, at=NOON - timedelta(hours=1))


def test_journal_rejects_a_foreign_csv(tmp_path):
    path = tmp_path / "j.csv"
    path.write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="not a toolkit journal"):
        Journal(path).load()


def test_limits(tmp_path):
    journal = Journal(tmp_path / "j.csv")
    rules = limits.Limits(max_daily_loss_pct=2.0, max_losses_in_row=2, max_trades_per_day=5)
    for i in range(2):
        journal.open_trade(_sized(), at=NOON + timedelta(minutes=i))
        journal.close_trade(i + 1, exit_price=1.0, pnl=-80.0, at=NOON + timedelta(minutes=i + 1))
    found = limits.check(rules, journal.load(), balance=10_000, at=NOON + timedelta(hours=1))
    assert any("2 losses in a row" in b for b in found)
    assert not any("daily loss limit" in b for b in found)
    found = limits.check(
        rules, journal.load(), balance=10_000, at=NOON + timedelta(hours=1), risk_pct=1.5
    )
    assert any("above your 1% per-trade limit" in b for b in found)
    assert any("past your 2% daily limit" in b for b in found)
    journal.open_trade(_sized(), at=NOON + timedelta(minutes=5))
    journal.close_trade(3, exit_price=1.0, pnl=-50.0, at=NOON + timedelta(minutes=6))
    found = limits.check(rules, journal.load(), balance=10_000, at=NOON + timedelta(hours=1))
    assert any("stop for today" in b for b in found)
    tomorrow = NOON + timedelta(days=1)
    assert limits.check(rules, journal.load(), balance=10_000, at=tomorrow) == []
    (tmp_path / "limits.json").write_text('{"max_open": 1}', encoding="utf-8")
    assert limits.load(tmp_path / "limits.json").max_open == 1
    (tmp_path / "bad.json").write_text('{"max_lots": 1}', encoding="utf-8")
    with pytest.raises(ValueError, match="unknown limit"):
        limits.load(tmp_path / "bad.json")


class _T:
    def __init__(self, r, setup="", source="broker"):
        self.r, self.setup, self.pair, self.pnl_source = str(r), setup, "EURUSD", source
        self.is_open = False


def test_stats_verdicts():
    assert "too few" in stats.verdict(stats.report([_T(1)] * 10)["overall"])
    winners = [_T(r) for r in [1.5, -1, 1.2, -1, 2, 0.8, 1.1, -0.5] * 5]
    assert "unlikely to be luck" in stats.verdict(stats.report(winners)["overall"])
    losers = [_T(r) for r in [-1, -1, 0.5, -1, 0.3, -0.8] * 6]
    assert "bad luck" in stats.verdict(stats.report(losers)["overall"])
    coin = [_T(r) for r in [1, -1] * 20]
    rep = stats.report(coin)
    assert "can't tell" in stats.verdict(rep["overall"])
    assert rep["overall"]["mean_r"] == pytest.approx(0)
    assert stats.lines(stats.report([])) == ["no closed trades yet"]


def test_cli_plan_open_close_stats(tmp_path, capsys):
    j = str(tmp_path / "j.csv")
    args = ["--balance", "20000", "--risk", "0.5", "--entry", "1.0850", "--stop", "1.0825"]
    at = ["--at", "2027-01-08T13:10:00+00:00"]
    assert cli.main(["--journal", j, *at, "plan", "EURUSD", *args]) == 0
    out = capsys.readouterr().out
    assert "SIZE: 0.38 lots" in out and "US jobs report (NFP)" in out and "CAUTION" in out
    assert cli.main(["--journal", j, *at, "open", "EURUSD", *args, "--setup", "x"]) == 0
    assert "Logged trade 1" in capsys.readouterr().out
    assert (
        cli.main(
            [
                "--journal",
                j,
                "--at",
                "2027-01-08T15:00:00+00:00",
                "close",
                "1",
                "--exit",
                "1.0870",
                "--pnl",
                "70",
            ]
        )
        == 0
    )
    assert "+0.71R (broker)" in capsys.readouterr().out
    assert cli.main(["--journal", j, "stats"]) == 0
    assert "too few trades" in capsys.readouterr().out
    cad = ["--journal", j, "plan", "EURUSD", *args, "--account", "CAD"]
    assert cli.main(cad) == 2
    assert "--usdcad" in capsys.readouterr().err

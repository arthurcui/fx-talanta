"""Batch R-01/R-02 candidates and the preregistered research loop (synthetic data only)."""

import json
from datetime import UTC, date, datetime

import pytest

from fx_talanta.research import candidates as cand
from fx_talanta.research import loop, m1, macro, registry, screener
from tools.research import synthetic_history

BOUNDS = {"start": "2024-02-01", "development_end": "2024-04-01", "validation_end": "2024-05-01"}


@pytest.fixture(scope="module")
def data_root(tmp_path_factory):
    root = tmp_path_factory.mktemp("history")
    synthetic_history.write(root, date(2023, 12, 1), date(2024, 5, 31))
    return root


@pytest.fixture(scope="module")
def eurusd(data_root):
    manifest = json.loads((data_root / "manifest.json").read_text())
    return m1.load(data_root, "EURUSD", manifest["files"])


@pytest.mark.parametrize(
    "candidate",
    cand.BATCH_R01 + cand.BATCH_R02 + cand.BATCH_R03 + cand.BATCH_R04,
    ids=lambda c: c.id,
)
def test_signals_use_only_closed_bars(candidate, eurusd):
    """Signals known by a cut-off must not change when later data is added."""
    full = candidate.signals(eurusd)
    cut = eurusd.minute[len(eurusd) * 2 // 3]
    prefix = candidate.signals(eurusd.slice(eurusd.minute[0], cut))
    # A bucket that straddles the cut is incomplete in the prefix, so compare only
    # signals whose bar closed a full day before the cut.
    early = [s for s in full if s.available_at <= cut - 86_400]
    assert [s for s in prefix if s.available_at <= cut - 86_400] == early
    for s in full:
        assert s.stop_points > 0 and s.side in (1, -1)
        assert s.exit_at > s.available_at and s.expires_at > s.available_at
        assert s.target_points is None or s.target_points > 0
        assert s.trail_points is None or s.trail_points > 0
        assert s.ratchet_points is None or s.ratchet_points > 0


def test_freeze_changes_with_parameters():
    a = cand.Candidate("C01", "h")
    b = cand.Candidate("C01", "h", {"lookback": 30})
    assert a.freeze() == cand.Candidate("C01", "h").freeze()
    assert a.freeze() != b.freeze()


def test_loop_preregisters_and_allows_one_validation_look(data_root, tmp_path):
    _, folder = registry.register(data_root, tmp_path, BOUNDS)
    reg = registry.Registered(folder, data_root)
    items = cand.BATCH_R01[:2]
    body, target = loop.run(reg, "T", "development", items)
    prereg = json.loads((folder / "batches/T/preregistration.json").read_text())
    assert prereg["tests"] == 4 and prereg["dataset_id"] == reg.dataset_id
    assert {r["candidate"] for r in body["results"]} == {"C01", "C02"}
    assert target.name == "development.json"
    # Changing a frozen candidate under the same batch name is refused.
    changed = (cand.Candidate("C01", "h", {"lookback": 30}),)
    with pytest.raises(SystemExit, match="new batch name"):
        loop.run(reg, "T", "development", changed)
    loop.run(reg, "T", "validation", items)
    with pytest.raises(SystemExit, match="once per batch"):
        loop.run(reg, "T", "validation", items)


def test_validation_verdict_rule():
    ok = {"trades": 40, "mean_net_r": 0.1}
    assert loop.validation_verdict(ok, ok) == "REPLICATED"
    assert loop.validation_verdict({**ok, "trades": 10}, ok) == "INSUFFICIENT_TRADES"
    assert loop.validation_verdict(ok, {**ok, "mean_net_r": -0.1}) == "NOT_REPLICATED"


def _epoch(text):
    return int(datetime.fromisoformat(text).replace(tzinfo=UTC).timestamp())


def test_policy_rates_are_known_only_after_their_listed_day():
    # Fed range 0.25-0.50 effective 2022-03-17 (announced 2022-03-16).
    assert macro.rate("USD", _epoch("2022-03-17T23:59:00")) == 0.125
    assert macro.rate("USD", _epoch("2022-03-18T00:00:00")) == 0.375
    assert macro.rate("EUR", _epoch("2019-01-02T00:00:00")) == -0.4
    assert macro.rate("JPY", _epoch("2024-03-19T12:00:00")) == -0.1
    assert macro.rate("JPY", _epoch("2024-03-20T00:00:00")) == 0.05
    with pytest.raises(ValueError, match="verified only"):
        macro.rate("JPY", _epoch("2025-07-01T00:00:00"))


def test_us_event_times_follow_new_york_daylight_time():
    assert macro.new_york("2024-03-08", 8, 30) == _epoch("2024-03-08T13:30:00")  # EST
    assert macro.new_york("2024-03-12", 8, 30) == _epoch("2024-03-12T12:30:00")  # EDT
    times = dict(macro.US_EVENTS)
    assert times[_epoch("2023-12-13T19:00:00")] == "FOMC"


def test_dated_financing_charges_and_credits():
    at = _epoch("2019-06-03T12:00:00")  # USD 2.375, EUR -0.4: differential -2.775
    model = macro.Financing("t", 1.4)
    long = model.points_per_night("EURUSD", 1, at, 112_000)
    short = model.points_per_night("EURUSD", -1, at, 112_000)
    assert long == pytest.approx((2.775 + 1.4) / 36_000 * 112_000)
    assert short == pytest.approx(-(2.775 - 1.4) / 36_000 * 112_000)  # a credit
    trade = screener.Trade(
        0, at, at + 3 * 86_400, -1, 112_000, 112_000, 0, None, 100, "TIME", 0, 0.0, 0.0, 0.0, 0.0
    )
    screener._charge("EURUSD", trade, screener.BASE["EURUSD"], model)
    assert trade.nights == 5  # Mon-Thu with Wednesday triple
    assert trade.financing_r == pytest.approx(trade.nights * short / 100)


def test_r02_batch_records_dated_financing(data_root, tmp_path):
    _, folder = registry.register(data_root, tmp_path, BOUNDS)
    reg = registry.Registered(folder, data_root)
    body, _ = loop.run(reg, "T", "development", cand.BATCH_R02[:2], macro.FINANCING)
    prereg = json.loads((folder / "batches/T/preregistration.json").read_text())
    assert prereg["financing"]["base"]["markup_pct"] == 1.4
    for result in body["results"]:
        assert result["reports"]["stress"]["financing"]["markup_pct"] == 2.1


def test_event_rules_fire_without_lookahead_and_oppose_each_other(eurusd):
    cont = cand.c07_event_continuation(eurusd, min_move_atr=0.01)
    fade = cand.c10_event_fade(eurusd, min_move_atr=0.01)
    assert cont and [s.available_at for s in cont] == [s.available_at for s in fade]
    assert all(a.side == -b.side for a, b in zip(cont, fade, strict=True))
    cut = eurusd.minute[len(eurusd) // 2]
    prefix = cand.c07_event_continuation(eurusd.slice(eurusd.minute[0], cut), min_move_atr=0.01)
    assert prefix == [s for s in cont if s.available_at <= cut - 86_400 * 2] + [
        s for s in prefix if s.available_at > cut - 86_400 * 2
    ]
    assert {s.available_at for s in prefix} <= {s.available_at for s in cont}


def test_r03_candidates_signal_on_synthetic_data_and_freeze_helpers(eurusd):
    counts = {c.id: len(c.signals(eurusd)) for c in cand.BATCH_R03}
    assert counts["C11"] and counts["C12"] and counts["C14"], counts
    for c in cand.BATCH_R03:
        assert all(s.trail_points or s.ratchet_points for s in c.signals(eurusd))
    # C12's EMA helper is part of its frozen hash.
    original = cand.HELPERS["C12"]
    try:
        cand.HELPERS["C12"] = ()
        changed = cand.BATCH_R03[1].freeze()
    finally:
        cand.HELPERS["C12"] = original
    assert changed != cand.BATCH_R03[1].freeze()


def test_r03_preregistration_uses_longer_warmup_and_dated_financing(data_root, tmp_path):
    _, folder = registry.register(data_root, tmp_path, BOUNDS)
    reg = registry.Registered(folder, data_root)
    items, financing = loop.BATCHES["R-03"]
    body = loop.preregistration(reg, "R-03", items, financing)
    assert body["warmup_days"] == 150 and "financing" in body
    assert loop.preregistration(reg, "R-01", cand.BATCH_R01)["warmup_days"] == 60


def test_gotobi_days_move_back_to_the_previous_weekday():
    days = cand._gotobi_days(date(2023, 2, 1), date(2023, 4, 30))
    # 2023-02: 5th Sun -> 3rd; 25th Sat -> 24th; Feb has 28 days -> 28th (Tue).
    assert days[:6] == [date(2023, 2, d) for d in (3, 10, 15, 20, 24, 28)]
    # 2023-04: 30th Sun -> 28th; 15th Sat -> 14th.
    assert date(2023, 4, 28) in days and date(2023, 4, 14) in days
    assert all(d.weekday() < 5 for d in days)


def test_fixing_windows_follow_local_time():
    # London summer time 2024: 31 March to 27 October.
    assert cand._london_offset(date(2024, 3, 29)) == 0
    assert cand._london_offset(date(2024, 4, 1)) == 1
    assert cand._london_offset(date(2024, 10, 25)) == 1
    assert cand._london_offset(date(2024, 10, 28)) == 0
    assert cand._wall(date(2024, 3, 5), 8, 0, 9) == _epoch("2024-03-04T23:00:00")
    assert cand._wall(date(2024, 4, 2), 16, 5, 1) == _epoch("2024-04-02T15:05:00")


def test_r04_windows_sides_and_exits(eurusd):
    signals = {c.id: c.signals(eurusd) for c in cand.BATCH_R04}
    assert all(signals.values()), {k: len(v) for k, v in signals.items()}
    assert {s.side for s in signals["C15"]} == {-1}  # buy USD = short EURUSD
    assert {s.side for s in signals["C16"] + signals["C18"]} == {1}
    for s in signals["C15"]:
        moment = datetime.fromtimestamp(s.available_at, UTC)
        assert (moment.hour, moment.minute) == (23, 0)
        assert s.exit_at - s.available_at == 115 * 60
        jst = datetime.fromtimestamp(s.available_at + 9 * 3600, UTC).date()
        assert jst in cand._gotobi_days(jst, jst)
    for s in signals["C17"]:
        assert s.exit_at - s.available_at == 87 * 60
        assert datetime.fromtimestamp(s.available_at, UTC).hour in (13, 14)
    for s in signals["C18"]:
        start = datetime.fromtimestamp(s.available_at, UTC)
        end = datetime.fromtimestamp(s.exit_at, UTC)
        assert (start.hour, start.minute) in ((15, 5), (16, 5))
        assert (end.hour, end.minute) in ((20, 30), (21, 30))
    assert len(signals["C17"]) > 3 * len(signals["C15"])


def test_r04_signals_are_flipped_for_usdjpy(data_root):
    manifest = json.loads((data_root / "manifest.json").read_text())
    usdjpy = m1.load(data_root, "USDJPY", manifest["files"])
    assert {s.side for s in cand.BATCH_R04[0].signals(usdjpy)} == {1}
    assert {s.side for s in cand.BATCH_R04[3].signals(usdjpy)} == {-1}


def test_r04_hash_covers_its_helpers():
    original = cand.HELPERS["C18"]
    try:
        cand.HELPERS["C18"] = original[:-2]
        changed = cand.BATCH_R04[3].freeze()
    finally:
        cand.HELPERS["C18"] = original
    assert changed != cand.BATCH_R04[3].freeze()
    assert len({c.freeze() for c in cand.BATCH_R04}) == 4


def test_mid_drift_diagnostic_measures_spread_cost(eurusd):
    from tools.research import mid_drift_r04

    signals = cand.BATCH_R04[2].signals(eurusd)
    result = screener.simulate(eurusd, signals, screener.BASE["EURUSD"])
    d = mid_drift_r04.mid_drift(eurusd, result.trades)
    assert d["trades"] == len(result.trades) > 10
    assert d["cost_r"] > 0  # half spreads plus slippage are always paid


def test_excursion_check_scores_direction_symmetrically():
    from array import array

    from tools.research import excursion_check

    # Mid rises 10 points a minute for 40 minutes; spread 2 points.
    bid = array("q", [100_000 + 10 * i for i in range(40)])
    ask = array("q", [b + 2 for b in bid])
    series = m1.Series(
        "EURUSD", array("q", [60 * i for i in range(40)]), bid, bid, bid, bid, ask, ask, ask, ask
    )
    edge, own, other = excursion_check.path_scores(series, 0, 40, 1, 100)
    assert edge == pytest.approx(3.9)  # +390 points favourable, nothing adverse, 100-point stop
    assert own == {1: True, 2: True, 3: True} and other == {1: False, 2: False, 3: False}
    short_edge, short_own, _ = excursion_check.path_scores(series, 0, 40, -1, 100)
    assert short_edge == -edge and short_own == other


@pytest.fixture(scope="module")
def gold_root(tmp_path_factory):
    root = tmp_path_factory.mktemp("gold")
    synthetic_history.write(root, date(2023, 12, 1), date(2024, 5, 31), symbols=("XAUUSD",))
    return root


@pytest.fixture(scope="module")
def xauusd(gold_root):
    manifest = json.loads((gold_root / "manifest.json").read_text())
    return m1.load(gold_root, "XAUUSD", manifest["files"])


def _new_york_clock(epoch):
    moment = datetime.fromtimestamp(epoch, UTC)
    offset = 4 if macro._us_dst(moment.year, moment.month, moment.day) else 5
    local = datetime.fromtimestamp(epoch - offset * 3600, UTC)
    return local.weekday(), local.hour, local.minute


def test_r06_gold_windows_sides_and_new_york_times(xauusd):
    signals = {c.id: c.signals(xauusd) for c in cand.BATCH_R06}
    assert all(len(v) > 50 for v in signals.values()), {k: len(v) for k, v in signals.items()}
    assert {s.side for s in signals["C22"]} == {-1}
    assert {s.side for s in signals["C23"]} == {1}
    for s in signals["C22"]:
        weekday, hour, minute = _new_york_clock(s.available_at)
        assert weekday < 5 and (hour, minute) == (8, 20)
        assert _new_york_clock(s.exit_at)[1:] == (13, 30)
    for s in signals["C23"]:
        weekday, hour, minute = _new_york_clock(s.available_at)
        assert weekday in (6, 0, 1, 2, 3) and (hour, minute) == (19, 0)
        assert _new_york_clock(s.exit_at)[1:] == (8, 15)


def test_r06_signals_use_only_closed_bars_and_only_gold(xauusd, eurusd):
    for c in cand.BATCH_R06:
        assert c.signals(eurusd) == []  # XAUUSD only
        full = c.signals(xauusd)
        cut = xauusd.minute[len(xauusd) * 2 // 3]
        prefix = c.signals(xauusd.slice(xauusd.minute[0], cut))
        early = [s for s in full if s.available_at <= cut - 86_400]
        assert [s for s in prefix if s.available_at <= cut - 86_400] == early
        assert all(s.stop_points > 0 and s.expires_at == s.available_at + 600 for s in full)


def test_r06_windows_never_cross_the_rollover(xauusd):
    for c in cand.BATCH_R06:
        for costs in (screener.BASE["XAUUSD"], screener.STRESS["XAUUSD"]):
            result = screener.simulate(xauusd, c.signals(xauusd), costs)
            assert len(result.trades) > 50
            assert all(t.nights == 0 and t.financing_r == 0 for t in result.trades)
            assert all(t.commission_r == 0 for t in result.trades)


def test_r06_batch_preregisters_on_a_gold_registration(gold_root, tmp_path):
    _, folder = registry.register(gold_root, tmp_path, BOUNDS)
    reg = registry.Registered(folder, gold_root)
    items, financing = loop.BATCHES["R-06"]
    body = loop.preregistration(reg, "R-06", items, financing)
    assert body["symbols"] == ["XAUUSD"] and body["tests"] == 2
    assert body["costs"]["XAUUSD"]["stress"]["slippage_points_per_side"] == 350
    assert "2026 excluded" in body["note"] and "financing" not in body
    assert len({c.freeze() for c in items}) == 2
    original = cand.HELPERS["C22"]
    try:
        cand.HELPERS["C22"] = original[1:]
        changed = items[0].freeze()
    finally:
        cand.HELPERS["C22"] = original
    assert changed != items[0].freeze()


def test_gold_point_value_and_scale():
    assert m1.SCALES["XAUUSD"] == 1_000
    assert screener.usd_per_point_per_lot("XAUUSD", 2_000_000) == 0.1

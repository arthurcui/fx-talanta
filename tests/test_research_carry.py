"""Batch R-05: monthly carry rotation (rates, crosses, simulator, loop; synthetic data only)."""

import json
from array import array
from datetime import UTC, date, datetime

import pytest

from fx_talanta.research import carry, loop, m1, registry
from tools.research import synthetic_history

BOUNDS = {"start": "2024-02-01", "development_end": "2024-04-01", "validation_end": "2024-05-01"}


def _epoch(text):
    return int(datetime.fromisoformat(text).replace(tzinfo=UTC).timestamp())


@pytest.fixture(scope="module")
def data_root(tmp_path_factory):
    root = tmp_path_factory.mktemp("carry-history")
    synthetic_history.write(root, date(2024, 1, 1), date(2024, 5, 31), symbols=carry.SYMBOLS)
    return root


def test_bis_rates_are_known_only_after_their_listed_day():
    # RBNZ OCR 8.00 listed 2007-06-07.
    assert carry.rate("NZD", _epoch("2007-06-07T23:59:00")) == 7.75
    assert carry.rate("NZD", _epoch("2007-06-08T00:00:00")) == 8.0
    # Australian jitter is cleaned to the RBA target (BIS showed 7.2498 on some days).
    assert carry.rate("AUD", _epoch("2008-03-12T12:00:00")) == 7.25
    assert carry.rate("CHF", _epoch("2015-01-16T00:00:00")) == -0.75
    with pytest.raises(ValueError, match="BIS retrieval"):
        carry.rate("GBP", _epoch("2030-01-01T00:00:00"))


def test_best_cross_is_highest_versus_lowest_rate():
    at = _epoch("2007-06-01T08:00:00")
    high, low, diff = carry._best_cross(at, 1.5)
    assert (high, low) == ("NZD", "JPY")
    assert diff == pytest.approx(carry.rate("NZD", at) - carry.rate("JPY", at))
    assert carry._best_cross(at, 99.0) is None


def test_legs_and_rebalance_times():
    assert carry._legs("AUD", "JPY") == [("AUDUSD", 1), ("USDJPY", 1)]
    assert carry._legs("NZD", "CHF") == [("NZDUSD", 1), ("USDCHF", 1)]
    assert carry._legs("USD", "EUR") == [("EURUSD", -1)]
    assert carry._legs("CAD", "USD") == [("USDCAD", -1)]
    times = carry.rebalance_times(_epoch("2024-06-01T00:00:00"), _epoch("2024-09-01T00:00:00"))
    assert [datetime.fromtimestamp(t, UTC).isoformat() for t in times] == [
        "2024-06-03T08:00:00+00:00",  # 1 June is a Saturday
        "2024-07-01T08:00:00+00:00",
        "2024-08-01T08:00:00+00:00",
    ]


def _series(symbol, bids, spread=2):
    bid = array("q", bids)
    ask = array("q", [b + spread for b in bids])
    minute = array("q", [60 * i for i in range(len(bids))])
    return m1.Series(symbol, minute, bid, bid, bid, bid, ask, ask, ask, ask)


def test_leg_returns_pay_the_spread_and_convert_usd_base_pairs():
    flat = _series("AUDUSD", [66_000, 66_000])
    assert carry._leg_return(flat, "AUDUSD", 0, 1, 1, 0) == pytest.approx(-2 / 66_002)
    up = _series("USDJPY", [150_000, 151_500])
    # Long USDJPY: (151.5 - 150.002) JPY per USD, converted at the exit price.
    assert carry._leg_return(up, "USDJPY", 0, 1, 1, 0) == pytest.approx(1_498 / 151_500)
    assert carry._leg_return(up, "USDJPY", 0, 1, -1, 0) == pytest.approx(-1_502 / 151_502)


def _fake_market(closes_by_symbol):
    market = carry.Market.__new__(carry.Market)
    market.series = {}
    market.daily = {s: dict(v) for s, v in closes_by_symbol.items()}
    return market


def test_trend_and_volatility_filters():
    at = _epoch("2007-06-01T08:00:00")  # C19 picks NZD/JPY here
    days = [at - (400 - i) * 86_400 for i in range(400)]

    def market(nzd, jpy):
        return _fake_market(
            {
                "NZDUSD": dict(zip(days, nzd, strict=True)),
                "USDJPY": dict(zip(days, jpy, strict=True)),
            }
        )

    rising = market([70_000 + 10 * i for i in range(400)], [120_000] * 400)
    falling = market([80_000 - 10 * i for i in range(400)], [120_000] * 400)
    assert carry.c21_carry_with_trend(rising, at)[:2] == ("NZD", "JPY")
    assert carry.c21_carry_with_trend(falling, at) is None
    calm_then_wild = [70_000 + (300 if i % 2 else 0) * (i >= 380) for i in range(400)]
    wild_then_calm = [70_000 + (300 if i % 2 else 0) * (i < 380) for i in range(400)]
    assert carry.c20_carry_low_vol(market(calm_then_wild, [120_000] * 400), at) is None
    assert carry.c20_carry_low_vol(market(wild_then_calm, [120_000] * 400), at)[:2] == (
        "NZD",
        "JPY",
    )


def test_freeze_is_distinct_and_tracks_parameters():
    hashes = {c.freeze() for c in carry.BATCH_R05}
    assert len(hashes) == 3
    changed = carry.CarryCandidate("C19", carry.BATCH_R05[0].hypothesis, {"min_diff": 1.0})
    assert changed.freeze() != carry.BATCH_R05[0].freeze()


def test_simulator_holds_monthly_and_charges_financing(data_root):
    manifest = json.loads((data_root / "manifest.json").read_text())
    series = {s: m1.load(data_root, s, manifest["files"]) for s in carry.SYMBOLS}
    market = carry.Market(series)
    start, end = _epoch("2024-02-01T00:00:00"), _epoch("2024-05-31T00:00:00")
    result = carry.simulate(market, carry.BATCH_R05[0], carry.BASE, start, end)
    holds = result["holds"]
    assert result["months"] == 3 and len(holds) + result["flat_months"] <= 3
    assert holds, result
    for h in holds:
        assert start <= h.entry_at < h.exit_at < end
        assert h.nights >= 20
        assert h.net == pytest.approx(h.gross - h.financing)
    stress = carry.simulate(market, carry.BATCH_R05[0], carry.STRESS, start, end)
    assert sum(h.net for h in stress["holds"]) < sum(h.net for h in holds)
    m = carry.metrics(result)
    assert m["holds"] == len(holds) and "mean_monthly_net_ci95" in m


def test_r05_loop_preregisters_and_looks_at_validation_once(data_root, tmp_path):
    _, folder = registry.register(data_root, tmp_path, BOUNDS)
    reg = registry.Registered(folder, data_root)
    items = carry.BATCH_R05[:1]
    body, _ = loop.run(reg, "R-05", "development", items)
    prereg = json.loads((folder / "batches/R-05/preregistration.json").read_text())
    assert prereg["tests"] == 1 and prereg["costs"]["base"]["markup_pct"] == 1.5
    assert prereg["warmup_days"] == 400 and prereg["symbols"] == sorted(carry.SYMBOLS)
    (result,) = body["results"]
    assert result["symbol"] == "PORTFOLIO" and result["verdict"] == "INSUFFICIENT_HOLDS"
    assert "monthly net" in loop.summary_line(result) or "no holds" in loop.summary_line(result)
    loop.run(reg, "R-05", "validation", items)
    with pytest.raises(SystemExit, match="once per batch"):
        loop.run(reg, "R-05", "validation", items)


def test_carry_preregistration_needs_all_seven_pairs(tmp_path):
    root = tmp_path / "two"
    synthetic_history.write(root, date(2024, 1, 1), date(2024, 2, 29))
    _, folder = registry.register(
        root,
        tmp_path / "reg",
        {"start": "2024-01-10", "development_end": "2024-02-01", "validation_end": "2024-02-15"},
    )
    reg = registry.Registered(folder, root)
    with pytest.raises(SystemExit, match="missing"):
        loop.carry_preregistration(reg, "R-05", carry.BATCH_R05)


def test_preregister_stage_writes_only_the_preregistration(data_root, tmp_path):
    _, folder = registry.register(data_root, tmp_path, BOUNDS)
    loop.main(
        [
            "--registration",
            str(folder),
            "--data",
            str(data_root),
            "--batch",
            "R-05",
            "--stage",
            "preregister",
        ]
    )
    batch = folder / "batches" / "R-05"
    assert (batch / "preregistration.json").exists()
    assert not (batch / "development.json").exists()

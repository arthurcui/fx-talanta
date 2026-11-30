"""Compare the M1 screener with the reference B01 replay on identical inputs.

Builds a replay Dataset from M1 history (BID-based M15/H1 bars plus one quote per
minute, one second after the minute opens) and runs both engines with zero costs.
The screener uses ``intrabar="open_only"`` so both see exactly the same quotes.
Expect identical entries, sides, stop distances and exit times.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fx_talanta.domain.offline import Instrument, Market, Policy, Quote
from fx_talanta.research import b01_screen, m1, registry, screener
from fx_talanta.research.baseline import Bar
from fx_talanta.research.replay import Costs, Dataset, Event, Experiment, run

MAX_SPREAD = {"EURUSD": 30, "USDJPY": 40}
MAX_ADVERSE = {"EURUSD": 50, "USDJPY": 70}
LEGS = {"EURUSD": ("EUR", "USD"), "USDJPY": ("USD", "JPY")}


def stamp(epoch):
    return datetime.fromtimestamp(epoch, UTC)


def replay_inputs(series, trade_start, trade_end):
    scale = Decimal(series.scale)
    symbol = series.symbol
    bars = []
    for minutes, name in ((15, "M15"), (60, "H1")):
        built = m1.resample(series.slice(series.minute[0], trade_end), minutes)
        for i in range(len(built)):
            if built.close_at[i] > trade_end:
                continue
            at = stamp(built.close_at[i])
            bars.append(
                Bar(
                    symbol=symbol,
                    timeframe=name,
                    close_at=at,
                    available_at=at,
                    revision=1,
                    open=Decimal(built.open[i]) / scale,
                    high=Decimal(built.high[i]) / scale,
                    low=Decimal(built.low[i]) / scale,
                    close=Decimal(built.close[i]) / scale,
                )
            )
    base, quote = LEGS[symbol]
    instrument = Instrument(
        symbol=symbol,
        base=base,
        quote=quote,
        minimum_stop=Decimal(1) / scale,
        maximum_spread=Decimal(MAX_SPREAD[symbol]) / scale,
        maximum_adverse_move=Decimal(MAX_ADVERSE[symbol]) / scale,
    )
    window = series.slice(trade_start, trade_end)
    events = []
    for i in range(len(window)):
        at = stamp(window.minute[i]) + timedelta(seconds=1)
        bid = Decimal(window.bid_open[i]) / scale
        ask = Decimal(window.ask_open[i]) / scale
        conversion = (
            {"USD": Decimal(1), "EUR": bid}
            if symbol == "EURUSD"
            else {"USD": Decimal(1), "JPY": 1 / bid}
        )
        events.append(
            Event(
                available_at=at,
                market=Market(
                    at=at,
                    quotes=(Quote(symbol=symbol, bid=bid, ask=ask, at=at),),
                    instruments=(instrument,),
                    conversion=conversion,
                ),
            )
        )
    dataset = Dataset(
        provenance="HISTORICAL_UNQUALIFIED",
        source="M1 history converted for screener parity",
        session_calendar="Vendor minutes; completeness attested for parity only",
        bar_price_basis="BID",
        history_complete=True,
        bars=tuple(sorted(bars, key=lambda b: (b.available_at, b.timeframe))),
        events=tuple(events),
    )
    start, end = stamp(trade_start), stamp(trade_end)
    experiment = Experiment(
        name="m1-screener-parity",
        symbol=symbol,
        start=start,
        training_end=end - timedelta(seconds=2),
        validation_end=end - timedelta(seconds=1),
        end=end,
        costs=Costs(
            commission_per_lot_per_side="0",
            slippage_per_lot_per_side="0",
            financing_per_lot_day="0",
            basis="Zero costs: decision parity only",
        ),
        policy=Policy(
            maximum_positions=1,
            daily_fraction=Decimal("0.5"),
            drawdown_fraction=Decimal("0.9"),
        ),
    )
    return dataset, experiment


def reference_trades(result, scale):
    sides = {
        d["signal_bar_close"]: 1 if d["side"] == "BUY" else -1
        for d in result["decisions"]
        if d.get("action") == "CANDIDATE"
    }
    submitted = [
        d["signal"] for d in result["decisions"] if d.get("action") == "SUBMITTED_TO_SIMULATOR"
    ]
    positions = {}
    for deal in result["deals"]:
        positions.setdefault(deal["position_id"], []).append(deal)
    entries = sorted((deals for deals in positions.values()), key=lambda deals: deals[0]["at"])
    trades = []
    for signal, deals in zip(submitted, entries, strict=False):
        enter = [d for d in deals if d["action"] == "ENTER"]
        close = [d for d in deals if d["action"] == "CLOSE"]
        if not enter or not close:
            continue
        trades.append(
            {
                "entry_at": datetime.fromisoformat(enter[0]["at"]).isoformat(),
                "side": sides[signal],
                "entry": round(Decimal(enter[0]["price"]) * scale),
                "exit_at": datetime.fromisoformat(close[-1]["at"]).isoformat(),
                "exit": round(Decimal(close[-1]["price"]) * scale),
            }
        )
    return trades


def screener_trades(series, trade_start, trade_end):
    history = series.slice(series.minute[0], trade_end)
    signals = b01_screen.signals(history)
    costs = screener.Costs(
        "parity", 0.0, 0, 0.0, 0.0, MAX_SPREAD[series.symbol], MAX_ADVERSE[series.symbol]
    )
    window = series.slice(trade_start, trade_end)
    # The reference gateway needs ``policy.healthy_samples`` fresh quotes before its
    # first entry; signals at the very first minute cannot trade there either.
    screen = screener.simulate(
        window, signals, costs, intrabar="open_only", trade_from=trade_start + 60
    )
    return screen


def compare(series, trade_start, trade_end):
    dataset, experiment = replay_inputs(series, trade_start, trade_end)
    result, _ = run(dataset, experiment, "training")
    reference = reference_trades(result, series.scale)
    screen = screener_trades(series, trade_start, trade_end)
    fast = [
        {
            "entry_at": stamp(t.entry_at + 1).isoformat(),
            "side": t.side,
            "entry": t.entry,
            "exit_at": stamp(t.exit_at + 1).isoformat(),
            "exit": t.exit,
            "reason": t.reason,
        }
        for t in screen.trades
    ]
    keys = ("entry_at", "side", "entry", "exit_at", "exit")
    ref_keys = [tuple(str(t[k]) for k in keys) for t in reference]
    fast_keys = [tuple(str(t[k]) for k in keys) for t in fast]
    return {
        "symbol": series.symbol,
        "window": [stamp(trade_start).isoformat(), stamp(trade_end).isoformat()],
        "reference_trades": len(reference),
        "screener_trades": len(fast),
        "matching": len(set(ref_keys) & set(fast_keys)),
        "reference_only": sorted(set(ref_keys) - set(fast_keys)),
        "screener_only": sorted(set(fast_keys) - set(ref_keys)),
        "identical": ref_keys == fast_keys,
        "reference_closed_trades": result["metrics"]["closed_trades"],
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--registration", required=True)
    p.add_argument("--data", required=True)
    p.add_argument("--symbol", choices=sorted(m1.SCALES), required=True)
    p.add_argument("--start", required=True, help="trading window start date (development)")
    p.add_argument("--days", type=int, default=21)
    p.add_argument("--warmup-days", type=int, default=21)
    args = p.parse_args(argv)
    reg = registry.Registered(args.registration, args.data)
    trade_start = registry.epoch(args.start)
    trade_end = trade_start + args.days * 86_400
    dev_start, dev_end = reg.window("development")
    if trade_end > dev_end:
        raise SystemExit("parity windows must lie inside the development period")
    series, _, _ = reg.series(args.symbol, "development")
    series = series.slice(max(dev_start, trade_start - args.warmup_days * 86_400), trade_end)
    print(json.dumps(compare(series, trade_start, trade_end), indent=2))


if __name__ == "__main__":
    main()

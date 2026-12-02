"""Run wiring for the phase 5 demo run (demo plumbing plan, 2026-12-01).

The pieces the operator process needs around ``RatchetDriver``, all offline:

- ``Authorization``: the owner's bounded statement for one run (entry count, lot
  size, risk budget, entry window and hold end), checked against the budget,
  activation and market-hours limits before anything is prepared;
- ``minute_bars`` and ``series_from_rates``: completed UTC minutes from broker
  ticks and M1 rates, with the broker's server-time offset removed;
- ``entry_signal`` and ``entry_plan``: B01's decision at the latest M15 close,
  turned into the ratchet exit (first target 1R, step 1R) and the entry's stop
  and backstop take-profit;
- ``DayRoll``: the coordinator's daily loss state rolled at UTC midnight from
  broker equity observed on both sides of it;
- ``management_snapshot`` and ``Manager``: the reference snapshot for stop moves
  and closes, and one management tick.

Nothing here talks to a broker, and nothing here grants permission to trade.
The EA checks each request natively. The entry itself still goes through the
bounded coordinator with a full capture and risk evaluation.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from fx_talanta.demo import ratchet
from fx_talanta.demo.activation import EXIT_GRACE_MS, MAX_HOLD_MS, us_dst
from fx_talanta.demo.driver import Bar, Decision, RatchetDriver
from fx_talanta.research import b01_screen
from fx_talanta.research.baseline import VERSION
from fx_talanta.research.m1 import SCALES, Series
from fx_talanta.research.screener import Signal
from fx_talanta.safety.risk import SafetyInput
from fx_talanta.shadow.wire import hex64
from fx_talanta.shadow.work import parse_work

DAY_MS = 86_400_000
MAX_HOLD_DAYS = 5  # holding policy: B01 entries, ratchet exit, at most 5 days
MANAGEMENT_TAIL_MS = 1_800_000  # EA keeps managing this long after the driver's close
AUTHORIZATION_LIFETIME_MS = DAY_MS  # the window must start within a day of the statement
ENTRY_MODES = {
    # Enter only on a B01 breakout at the window's M15 close.
    "B01_SIGNAL",
    # Execution exercise: B01's trend side and stop at the window's M15 close,
    # without the breakout condition. Not a B01 signal.
    "B01_TREND",
}


def managed_hours(epoch_ms):
    """Conservative open-market time for a scheduled close: Mon 01:00 to Fri 19:00
    UTC, outside the daily 20:00-01:00 UTC rollover period."""
    t = datetime.fromtimestamp(epoch_ms / 1000, UTC)
    if t.weekday() >= 5 or (t.weekday() == 4 and t.hour >= 19):
        return False
    return 1 <= t.hour < 20


@dataclass(frozen=True)
class Authorization:
    """One owner statement for one run. Earlier authority is never reused."""

    statement_sha256: str  # hash of the owner's own words in chat
    issued_ms: int
    symbol: str
    entry_mode: str
    entries: int
    lot_units: int  # 1e8 per lot, as in the native budget
    per_entry_bps: int  # planned risk per entry, basis points of eligible equity
    entry_from_ms: int
    entry_seconds: int
    hold_until_ms: int  # the driver closes here at the latest

    def __post_init__(self):
        ints = (
            self.issued_ms,
            self.entries,
            self.lot_units,
            self.per_entry_bps,
            self.entry_from_ms,
            self.entry_seconds,
            self.hold_until_ms,
        )
        if (
            not isinstance(self.statement_sha256, str)
            or not hex64(self.statement_sha256)
            or self.statement_sha256 == "0" * 64
            or any(type(n) is not int or n <= 0 for n in ints)
            or self.symbol not in SCALES
            or self.entry_mode not in ENTRY_MODES
        ):
            raise ValueError("AUTHORIZATION_INVALID")
        if self.entries != 1:
            raise ValueError("AUTHORIZATION_ONE_ENTRY_ONLY")
        if self.lot_units > 2_000_000 or self.lot_units % 1_000_000:
            raise ValueError("AUTHORIZATION_LOT_LIMIT")
        if self.per_entry_bps > 25:
            raise ValueError("AUTHORIZATION_RISK_LIMIT")
        if not 30 <= self.entry_seconds <= 300:
            raise ValueError("AUTHORIZATION_ENTRY_WINDOW")
        if not 0 <= self.entry_from_ms - self.issued_ms <= AUTHORIZATION_LIFETIME_MS:
            raise ValueError("AUTHORIZATION_NOT_FRESH")
        entry_end = self.entry_expires_ms
        if not entry_end + 3_600_000 <= self.hold_until_ms <= entry_end + MAX_HOLD_DAYS * DAY_MS:
            raise ValueError("AUTHORIZATION_HOLD_LIMIT")
        until = self.management_until_ms
        if not managed_hours(self.hold_until_ms) or not managed_hours(until + EXIT_GRACE_MS):
            raise ValueError("AUTHORIZATION_HOLD_ENDS_OUTSIDE_MARKET_HOURS")
        if until - self.entry_from_ms > MAX_HOLD_MS or us_dst(self.entry_from_ms) != us_dst(
            until + EXIT_GRACE_MS
        ):
            raise ValueError("AUTHORIZATION_HOLD_CROSSES_DST_OR_LIMIT")

    @property
    def entry_expires_ms(self):
        return self.entry_from_ms + self.entry_seconds * 1000

    @property
    def management_until_ms(self):
        """``DemoActivation.management_until_ms``: the EA's own campaign-end close."""
        return self.hold_until_ms + MANAGEMENT_TAIL_MS

    def budget_terms(self):
        """Keyword arguments for ``BudgetPlan`` besides campaign and equity evidence."""
        return dict(
            starts_ms=self.entry_from_ms,
            expires_ms=self.entry_expires_ms,
            entries=self.entries,
            lot_units=self.lot_units,
            per_entry_bps=self.per_entry_bps,
            total_bps=self.per_entry_bps,
        )


def _points(price, scale):
    value = Decimal(str(price)) * scale
    rounded = value.to_integral_value()
    if abs(value - rounded) > Decimal("0.001"):
        raise ValueError("PRICE_OFF_POINT_GRID")
    return int(rounded)


def minute_bars(ticks, *, symbol, offset_ms, now_ms):
    """Completed UTC minutes from broker ticks ``(time_msc, bid, ask)``.

    ``time_msc`` is broker server time; ``offset_ms`` is the pinned server offset
    from UTC. Ticks without both prices are skipped. Minutes with no tick give no
    bar, as in the research history.
    """
    scale = SCALES[symbol]
    rows = {}
    last = None
    for time_msc, bid, ask in ticks:
        if not bid or not ask or bid <= 0 or ask <= 0:
            continue
        at = int(time_msc) - offset_ms
        if last is not None and at < last:
            raise ValueError("TICKS_OUT_OF_ORDER")
        last = at
        minute = at // 1000 - (at // 1000) % 60
        if (minute + 60) * 1000 > now_ms:
            break  # this minute and anything later is not complete yet
        b, a = _points(bid, scale), _points(ask, scale)
        if minute in rows:
            row = rows[minute]
            rows[minute] = (max(row[0], b), min(row[1], b), max(row[2], a), min(row[3], a))
        else:
            rows[minute] = (b, b, a, a)
    return [Bar(minute, *rows[minute]) for minute in sorted(rows)]


def series_from_rates(symbol, rates, *, offset_ms, now_ms):
    """Completed UTC M1 rows from broker rates (``time`` in server seconds, BID
    OHLC, ``spread`` in points). Ask is BID plus spread; B01 reads BID only."""
    scale = SCALES[symbol]
    from array import array

    columns = [array("q") for _ in range(9)]
    previous = None
    for r in rates:
        minute = int(r["time"]) - offset_ms // 1000
        if minute % 60 or (previous is not None and minute <= previous):
            raise ValueError("RATES_NOT_MINUTE_ORDERED")
        if (minute + 60) * 1000 > now_ms:
            break
        previous = minute
        bid = [_points(r[k], scale) for k in ("open", "high", "low", "close")]
        spread = int(r["spread"])
        if spread < 0 or not bid[2] <= min(bid[0], bid[3]) <= max(bid[0], bid[3]) <= bid[1]:
            raise ValueError("RATES_INVALID")
        for column, value in zip(columns, [minute, *bid, *(v + spread for v in bid)], strict=True):
            column.append(value)
    return Series(symbol, *columns)


def entry_signal(authorization, series, now_ms):
    """B01's decision at the latest completed M15 close, or None.

    The close must be at most 60 seconds old and inside the authorized entry
    window, as B01's signal expiry requires.
    """
    if series.symbol != authorization.symbol:
        raise ValueError("ENTRY_SYMBOL_MISMATCH")
    now = now_ms // 1000
    latest = None
    for close in b01_screen.closes(series):
        latest = close
    if latest is None or not latest.at <= now < latest.at + 60 or latest.stop_points <= 0:
        return None
    if not authorization.entry_from_ms <= now_ms < authorization.entry_expires_ms:
        return None
    side = latest.breakout if authorization.entry_mode == "B01_SIGNAL" else latest.trend
    if not side:
        return None
    return Signal(
        available_at=latest.at,
        side=side,
        stop_points=latest.stop_points,
        target_points=latest.stop_points,
        exit_at=authorization.hold_until_ms // 1000,
        expires_at=latest.at + 60,
        reference_bid=latest.reference_bid,
        tag=f"{VERSION}/{authorization.entry_mode}/ratchet-1R",
        ratchet_points=latest.stop_points,
    )


def entry_plan(signal, quoted_points):
    """Ratchet plan from the quoted entry price (ASK for buys, BID for sells)."""
    return ratchet.Plan(
        signal.side,
        quoted_points,
        signal.stop_points,
        signal.target_points,
        signal.exit_at,
        ratchet_points=signal.ratchet_points,
    )


def entry_prices(plan, symbol):
    """Stop and broker take-profit for the ENTER request, as the driver expects."""
    scale = Decimal(SCALES[symbol])
    first = ratchet.initial(plan)
    return first.stop / scale, ratchet.server_target(plan, first) / scale


def _ledger_and_flags(coordinator):
    with coordinator.lock, coordinator.store.transaction() as events:
        ledger = coordinator._ledger(events)
        return ledger, coordinator._flags(events, ledger)


class DayRoll:
    """Rolls the daily loss state at UTC midnight.

    Needs one broker equity observation within ``window_ms`` before midnight and
    one within ``window_ms`` after. The larger of the two is the boundary equity,
    which overstates rather than hides the new day's loss. Without both, the day
    is not rolled; management waits and the broker SL/TP keep protecting the
    position. The next midnight can roll again.
    """

    def __init__(self, coordinator, window_ms=300_000):
        self.coordinator, self.window_ms, self.last = coordinator, window_ms, None

    def observe(self, now_ms, equity, *, flows_known, evidence_hash):
        if not hex64(evidence_hash):
            raise ValueError("ROLL_EVIDENCE_REQUIRED")
        equity = Decimal(equity)
        ledger, _ = _ledger_and_flags(self.coordinator)
        moment = datetime.fromtimestamp(now_ms / 1000, UTC)
        previous, self.last = self.last, (now_ms, equity, evidence_hash)
        if moment.date() == ledger.day:
            return "CURRENT"
        midnight = int(moment.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
        midnight *= 1000
        if (
            previous is None
            or not flows_known
            or not 0 < midnight - previous[0] <= self.window_ms
            or not 0 <= now_ms - midnight <= self.window_ms
        ):
            return "ROLL_EVIDENCE_MISSING"
        evidence = hashlib.sha256((previous[2] + evidence_hash).encode()).hexdigest()
        self.coordinator.reconcile(
            f"day-roll/{moment.date().isoformat()}",
            evidence_hash=evidence,
            now=now_ms,
            day=moment.date(),
            equity=equity,
            reconciled=True,
            midnight_equity=max(previous[1], equity),
        )
        return "ROLLED"


def entry_snapshot(coordinator, entry):
    with coordinator.lock, coordinator.store.transaction() as events:
        for e in events.records:
            if e["kind"] == "work" and e["envelope"]["digest"] == entry.digest:
                return parse_work(e["work"])[1]
    raise ValueError("ENTRY_WORK_NOT_FOUND")


def management_snapshot(coordinator, entry, *, now_ms, bid, ask, quote_age_ms, equity):
    """Reference snapshot for a stop move or close.

    Native ownership and broker checks authorize management; this snapshot binds
    the request to the current quote, the day's reconciled loss state and every
    durable veto flag, as the coordinator requires.
    """
    base = entry_snapshot(coordinator, entry)
    ledger, flags = _ledger_and_flags(coordinator)
    return SafetyInput.model_validate(
        base.model_dump()
        | dict(
            measured_at_ms=now_ms,
            bid=Decimal(str(bid)),
            ask=Decimal(str(ask)),
            quote_age_ms=quote_age_ms,
            flags=flags,
            day_start=ledger.start,
            day_loss=ledger.daily_loss,
            equity=Decimal(str(equity)),
            occupied_slots=1,
            symbol_occupied=True,
        )
    )


class Manager:
    """One management tick: roll the day if due, then step the driver."""

    def __init__(self, coordinator, entry, plan, *, minimum_stop, roll=None):
        self.coordinator, self.entry = coordinator, entry
        self.driver = RatchetDriver(coordinator, entry, plan, minimum_stop=minimum_stop)
        self.roll = roll or DayRoll(coordinator)

    def tick(
        self, now_ms, bars, *, bid, ask, quote_age_ms, equity, flows_known, evidence_hash
    ) -> Decision:
        self.roll.observe(now_ms, equity, flows_known=flows_known, evidence_hash=evidence_hash)
        ledger, _ = _ledger_and_flags(self.coordinator)
        if ledger.day != datetime.fromtimestamp(now_ms / 1000, UTC).date():
            return Decision("WAIT", "LOSS_STATE_NOT_ROLLED")
        snapshot = management_snapshot(
            self.coordinator,
            self.entry,
            now_ms=now_ms,
            bid=bid,
            ask=ask,
            quote_age_ms=quote_age_ms,
            equity=equity,
        )
        return self.driver.step(now_ms, bars, snapshot)

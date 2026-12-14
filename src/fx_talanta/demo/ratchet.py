"""Live management of multi-day stops and targets (holding policy of 2026-11-30).

The research screener (``research.screener._manage``) defines how a ratcheting or
trailing exit behaves. This module gives the live side the same rules as a pure
state machine, so the backend or EA can decide each protection move from
completed M1 bars without re-implementing them:

- ``after_minute`` applies one completed minute's best price, exactly as the
  screener does after its stop and target checks. A moved stop therefore applies
  from the next minute.
- ``server_target`` is the take-profit to keep on the broker. With a ratchet, the
  internal trigger is not an exit, so the broker holds a backstop one step beyond
  it. If the terminal is offline when the trigger is reached, the trade can still
  close at a profit there; the screener instead keeps ratcheting.
- ``decide`` turns new levels into a protection move, a close at the maximum
  holding time, or a close when the market is already too near the new stop for
  the broker to accept it.

Prices are integer points, as in the screener. Nothing here talks to a broker.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Plan:
    side: int  # +1 long, -1 short
    quoted: int  # quoted fill price (ASK for buys, BID for sells); stops are placed from it
    stop_points: int  # initial risk, 1R
    target_points: int | None  # fixed target, or the first ratchet trigger
    exit_at: int  # maximum holding time (epoch seconds)
    trail_points: int | None = None
    ratchet_points: int | None = None

    def __post_init__(self):
        if self.side not in (1, -1) or self.stop_points <= 0:
            raise ValueError("invalid side or stop")
        for value in (self.target_points, self.trail_points, self.ratchet_points):
            if value is not None and value <= 0:
                raise ValueError("distances must be positive")


@dataclass(frozen=True)
class Levels:
    stop: int
    target: int | None  # internal trigger with a ratchet, otherwise the fixed target
    steps: int = 0


@dataclass(frozen=True)
class Move:
    kind: str  # "HOLD", "MOVE" or "CLOSE"
    stop: int | None = None
    target: int | None = None  # server-side take-profit to set with the move
    reason: str = ""


def initial(plan: Plan) -> Levels:
    side = plan.side
    stop = plan.quoted - side * plan.stop_points
    if plan.ratchet_points is not None:
        first = plan.target_points if plan.target_points is not None else plan.ratchet_points
        return Levels(stop, plan.quoted + side * first)
    if plan.target_points is None:
        return Levels(stop, None)
    return Levels(stop, plan.quoted + side * plan.target_points)


def server_target(plan: Plan, levels: Levels) -> int | None:
    if plan.ratchet_points is None or levels.target is None:
        return levels.target
    return levels.target + plan.side * plan.ratchet_points


def trigger(plan: Plan, server: int | None) -> int | None:
    """The ratchet trigger behind a broker take-profit: the inverse of ``server_target``."""
    if plan.ratchet_points is None or server is None:
        return server
    return server - plan.side * plan.ratchet_points


def after_minute(plan: Plan, levels: Levels, best: int) -> Levels:
    """Apply one completed minute. ``best`` is the BID high (long) or ASK low (short)."""
    side, stop, target, steps = plan.side, levels.stop, levels.target, levels.steps
    if plan.ratchet_points is not None:
        trail = plan.stop_points if plan.trail_points is None else plan.trail_points
        while side * (best - target) >= 0:
            new_stop = target - side * trail
            if side * (new_stop - stop) > 0:
                stop = new_stop
            target += side * plan.ratchet_points
            steps += 1
    elif plan.trail_points is not None:
        new_stop = best - side * plan.trail_points
        if side * (new_stop - stop) > 0:
            stop = new_stop
            steps += 1
    return Levels(stop, target, steps)


def decide(
    plan: Plan, old: Levels, new: Levels, *, now: int, exit_price: int, minimum_stop: int
) -> Move:
    """``exit_price`` is the current BID (long) or ASK (short)."""
    if now >= plan.exit_at:
        return Move("CLOSE", reason="MAX_HOLD")
    if plan.side * (new.stop - old.stop) < 0:
        raise ValueError("a stop may only tighten")
    if (new.stop, new.target) == (old.stop, old.target):
        return Move("HOLD")
    if plan.side * (exit_price - new.stop) < minimum_stop:
        # The broker would refuse a stop this close; the screener would exit at the
        # next open anyway, so close now rather than leave the old stop in place.
        return Move("CLOSE", reason="STOP_TOO_CLOSE")
    return Move("MOVE", stop=new.stop, target=server_target(plan, new), reason="RATCHET")


@dataclass(frozen=True)
class Exit:
    minute: int
    price: int
    reason: str
    levels: Levels


def replay(plan: Plan, series, j: int) -> Exit | None:
    """Broker-side view over M1 bars from entry minute ``j``: server SL/TP fill, the
    manager moves them after each minute. Zero slippage. Used for parity checks."""
    side, m = plan.side, series.minute
    levels = initial(plan)
    first_stop = levels.stop

    def stop_reason(base):
        return ("TRAIL" + base[4:]) if levels.stop != first_stop else base

    for k in range(j, len(m)):
        tp = server_target(plan, levels)
        exit_open = series.bid_open[k] if side > 0 else series.ask_open[k]
        if k > j and m[k] >= plan.exit_at:
            return Exit(k, exit_open, "TIME", levels)
        if k > j:
            if side * (exit_open - levels.stop) <= 0:
                return Exit(k, exit_open, stop_reason("STOP_GAP"), levels)
            if tp is not None and side * (exit_open - tp) >= 0:
                return Exit(k, exit_open, "TARGET_GAP", levels)
        low = series.bid_low[k] if side > 0 else series.ask_high[k]
        high = series.bid_high[k] if side > 0 else series.ask_low[k]
        if side * (low - levels.stop) <= 0:
            return Exit(k, levels.stop, stop_reason("STOP"), levels)
        if tp is not None and side * (high - tp) >= 0:
            return Exit(k, tp, "TARGET", levels)
        levels = after_minute(plan, levels, high)
    return None

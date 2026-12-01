"""Backend driver for one held demo position (holding policy 2026-11-30, phase 4).

On each call with the completed M1 bars since entry, the driver:

1. reads the entry's latest EA-reported broker state and its own earlier
   management work from the coordinator's journal;
2. waits while a move or close is unconfirmed, and halts for good on an unknown
   outcome or a broker stop it did not set;
3. rebuilds the ratchet levels from the bars with ``ratchet.after_minute`` and
   asks ``ratchet.decide`` for a move, a close or nothing;
4. publishes at most one signed ``TIGHTEN_STOP`` (stop and backstop target) or
   ``CLOSE`` through the coordinator, bound to the entry's state version.

It never talks to a broker. The EA validates and sends each request, and
reports the outcome, which the next call reads. All state lives in the
coordinator journal, so a restarted driver resumes from the same facts.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid5

from fx_talanta.demo import ratchet
from fx_talanta.domain.ea_protocol import Envelope, ExecutionRequest
from fx_talanta.research.screener import scale
from fx_talanta.shadow.work import snapshot_hash

UNITS = Decimal(100_000_000)
MANAGEMENT = {"TIGHTEN_STOP", "CLOSE"}
MAX_REFUSALS = 3  # consecutive definite refusals before the driver halts


@dataclass(frozen=True)
class Bar:
    minute: int  # epoch seconds at the minute's open
    bid_high: int
    bid_low: int
    ask_high: int
    ask_low: int


@dataclass(frozen=True)
class Decision:
    kind: str  # WAIT, HOLD, MOVE, CLOSE, DONE or HALT
    reason: str
    envelope: Envelope | None = None


class RatchetDriver:
    def __init__(
        self, coordinator, entry: Envelope, plan: ratchet.Plan, *, minimum_stop: int, ttl_ms=30_000
    ):
        p = entry.payload
        if p.action != "ENTER" or (p.side == "BUY") != (plan.side > 0):
            raise ValueError("DRIVER_ENTRY_MISMATCH")
        self.coordinator, self.entry, self.plan = coordinator, entry, plan
        self.scale = scale(p.symbol)
        self.minimum_stop, self.ttl_ms = minimum_stop, ttl_ms
        # The entry must have been placed from this plan: same stop, same backstop.
        first = ratchet.initial(plan)
        if self.points(p.stop) != first.stop or self.points(p.target) != ratchet.server_target(
            plan, first
        ):
            raise ValueError("DRIVER_PLAN_DOES_NOT_MATCH_ENTRY")

    def points(self, price):
        value = Decimal(price) * self.scale
        if value != value.to_integral_value():
            raise ValueError("PRICE_OFF_POINT_GRID")
        return int(value)

    def price(self, points):
        return Decimal(points) / self.scale

    def _id(self, label, n):
        return uuid5(self.entry.payload.message_id, f"ratchet/{label}/{n}")

    def _journal(self):
        with self.coordinator.lock, self.coordinator.store.transaction() as events:
            records = list(events.records)
        works = [Envelope.model_validate(e["envelope"]) for e in records if e["kind"] == "work"]
        states, receipts = {}, {}
        for e in records:
            if e["kind"] == "demo_broker_state":
                states.setdefault(e["request_id"], []).append(Envelope.model_validate(e["state"]))
            elif e["kind"] == "demo_report":
                receipts[e["request_id"]] = e["receipt"].split("\t")
        return works, states, receipts

    def step(self, now_ms: int, bars, snapshot) -> Decision:
        works, states, receipts = self._journal()
        entry_id = str(self.entry.payload.message_id)
        history = states.get(entry_id, [])
        if not history:
            return Decision("WAIT", "NO_ENTRY_STATE")
        state = history[-1].payload
        if state.state == "CLOSED":
            return Decision("DONE", "POSITION_CLOSED")
        if state.state != "PROTECTED" or state.open_volume <= 0:
            return Decision("WAIT", "ENTRY_NOT_PROTECTED")
        mine = [
            w
            for w in works
            if w.payload.action in MANAGEMENT
            and w.payload.message_id == self._id(w.payload.action, self._count(works, w))
        ]

        # Levels the broker holds: the last confirmed move, else the entry's.
        sent = ratchet.initial(self.plan)
        refusals = 0
        for w in mine:
            p, rid = w.payload, str(w.payload.message_id)
            receipt = receipts.get(rid)
            if receipt is None:
                return Decision("WAIT", "WORK_PENDING")
            if receipt[0] == "demo-receipt/2" and receipt[4] == "UNKNOWN":
                return Decision("HALT", "UNKNOWN_OUTCOME")
            if receipt[0] == "demo-receipt/1":  # definite refusal, nothing sent
                refusals += 1
                if refusals >= MAX_REFUSALS:
                    return Decision("HALT", "REPEATED_REFUSAL")
                continue
            refusals = 0
            if p.action == "CLOSE":
                return Decision("WAIT", "CLOSE_UNCONFIRMED")
            if rid not in states or self.points(state.accepted_stop) != self.points(p.stop):
                return Decision("WAIT", "MOVE_UNCONFIRMED")
            target = self.points(p.target) if p.target is not None else None
            trigger = target
            if target is not None and self.plan.ratchet_points is not None:
                trigger = target - self.plan.side * self.plan.ratchet_points
            sent = ratchet.Levels(self.points(p.stop), trigger)
        if self.points(state.accepted_stop) != sent.stop:
            return Decision("HALT", "BROKER_STOP_MISMATCH")

        opened = self._minute(int(self.entry.payload.created_at.timestamp()))
        levels = ratchet.initial(self.plan)
        side = self.plan.side
        last = None
        for bar in bars:
            if bar.minute < opened or (last is not None and bar.minute <= last):
                continue
            last = bar.minute
            if bar.minute + 60 > now_ms // 1000:
                break  # not completed yet
            levels = ratchet.after_minute(
                self.plan, levels, bar.bid_high if side > 0 else bar.ask_low
            )
        if snapshot.symbol != self.entry.payload.symbol:
            raise ValueError("DRIVER_SNAPSHOT_SYMBOL")
        exit_price = self.points(snapshot.bid if side > 0 else snapshot.ask)
        try:
            move = ratchet.decide(
                self.plan,
                sent,
                levels,
                now=now_ms // 1000,
                exit_price=exit_price,
                minimum_stop=self.minimum_stop,
            )
        except ValueError:
            # Bars missing or late: never loosen; wait for the full minute history.
            return Decision("WAIT", "BARS_BEHIND_BROKER")
        if move.kind == "HOLD":
            return Decision("HOLD", "NO_CHANGE")
        envelope = self._request(move, works, state, snapshot, now_ms, levels)
        self.coordinator.publish(envelope, snapshot, now_ms)
        return Decision(move.kind, move.reason, envelope)

    @staticmethod
    def _minute(epoch):
        return epoch - epoch % 60

    def _count(self, works, w):
        """1-based index of ``w`` among earlier works with the same action and entry."""
        same = [
            x
            for x in works
            if x.payload.action == w.payload.action
            and x.payload.position_id == w.payload.position_id
        ]
        return same.index(w) + 1

    def _request(self, move, works, state, snapshot, now_ms, levels):
        p = self.entry.payload
        action = "TIGHTEN_STOP" if move.kind == "MOVE" else "CLOSE"
        n = 1 + sum(
            1
            for w in works
            if w.payload.action == action and w.payload.position_id == state.broker_position_id
        )
        decision = dict(
            entry=str(p.message_id),
            action=action,
            reason=move.reason,
            stop=move.stop,
            target=move.target,
            levels=[levels.stop, levels.target, levels.steps],
            state_version=state.sequence,
            at=now_ms,
        )
        at = datetime.fromtimestamp(now_ms / 1000, UTC)
        request = ExecutionRequest(
            message_id=self._id(action, n),
            account=p.account,
            sequence=len(works) + 1,
            created_at=at,
            expires_at=at + timedelta(milliseconds=self.ttl_ms),
            release_hash=p.release_hash,
            policy_hash=p.policy_hash,
            intent_hash=hashlib.sha256(json.dumps(decision, sort_keys=True).encode()).hexdigest(),
            reservation_id=self._id(action + "-reservation", n),
            snapshot_hash=snapshot_hash(snapshot),
            action=action,
            symbol=p.symbol,
            broker_symbol=p.broker_symbol,
            currency=p.currency,
            max_volume=str(state.open_volume),
            max_risk="0",
            stop=str(self.price(move.stop)) if move.stop is not None else None,
            target=str(self.price(move.target)) if move.target is not None else None,
            position_id=state.broker_position_id,
            expected_state_version=state.sequence,
        )
        return Envelope.seal(request)

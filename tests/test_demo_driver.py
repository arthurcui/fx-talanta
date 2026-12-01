"""Backend ratchet driver against the demo coordinator, with the EA side simulated."""

from decimal import Decimal

import pytest

from fx_talanta.demo import ratchet
from fx_talanta.demo.driver import Bar, RatchetDriver
from fx_talanta.shadow.work import assess
from tests.test_demo_execution import call, make, restart
from tools.fixtures.demo_execution_fixtures import example
from tools.fixtures.shadow_fixtures import NOW, work

T0 = NOW // 1000  # entry minute (epoch seconds)
# Entry: BUY EURUSD at ASK 1.1002, stop 1.0980 (220 points = 1R), broker take-profit
# 1.1046: first trigger 1R (1.1024) plus a one-step backstop of 1R.
PLAN = ratchet.Plan(1, 110020, 220, 220, T0 + 3600, ratchet_points=220)


class EA:
    """Signed EA-side traffic: pulls, receipts and broker-state reports."""

    def __init__(self, coordinator):
        self.c, self.nonce, self.now = coordinator, 0, NOW

    def send(self, op, payload="", at=None):
        self.nonce += 1
        self.now = max(self.now + 1, at or 0)
        return call(self.c, op, payload, f"{self.nonce:064x}", now=self.now)

    def work_text(self, envelope):
        with self.c.store.transaction() as events:
            return next(
                e["work"]
                for e in events.records
                if e["kind"] == "work"
                and e["work"].split("\t")[1] == str(envelope.payload.message_id)
            )

    def receipt(self, envelope, outcome="ATTEMPTED"):
        # The EA only sees work after it was published.
        self.now = max(self.now, int(envelope.payload.created_at.timestamp() * 1000))
        reference = assess(self.work_text(envelope), self.now).encode().hex()
        if outcome == "REFUSED":
            fields = ["demo-receipt/1", reference, "STALE_QUOTE", "REJECTED", "0"]
        elif outcome == "UNKNOWN":
            fields = ["demo-receipt/2", reference, "OUTCOME_UNKNOWN", "OUTCOME_UNKNOWN", "UNKNOWN"]
        else:
            fields = ["demo-receipt/2", reference, "ACKNOWLEDGED", "ACKNOWLEDGED", "ATTEMPTED"]
        self.send("PULL")
        return self.send("REPORT", "\t".join(fields))

    def state(self, envelope, revision, state, opened, stop, order=500, filled=None, remaining=0):
        at = self.now + 1
        payload = "\t".join(
            map(
                str,
                [
                    "demo-state/1",
                    envelope.payload.message_id,
                    envelope.digest,
                    revision,
                    state,
                    opened if filled is None else filled,
                    opened,
                    remaining,
                    order,
                    700,
                    stop,
                    at,
                    10,
                    "a" * 64,
                ],
            )
        )
        return self.send("REPORT", payload, at=at + 1)


def snapshot(c, now, **changes):
    with c.store.transaction() as events:
        flags = c._flags(events, c._ledger(events))
    return work(now=now, flags=flags, **changes)[1]


def flat(minute, high=110030):
    return Bar(minute, high, 110000, high + 2, 110002)


@pytest.fixture
def held(tmp_path):
    c = make(tmp_path)
    entry, s = example()
    c.publish(entry, s, NOW)
    ea = EA(c)
    ea.receipt(entry)  # the EA reports the entry attempt before any broker state
    ea.state(entry, 4, "PROTECTED", 9_000_000, "1.098")
    driver = RatchetDriver(c, entry, PLAN, minimum_stop=10)
    return c, ea, entry, driver


def test_plan_must_match_the_entry(tmp_path):
    entry, _ = example()
    c = make(tmp_path)
    for bad in (
        ratchet.Plan(1, 110020, 200, 220, T0 + 3600, ratchet_points=220),
        ratchet.Plan(-1, 110020, 220, 220, T0 + 3600, ratchet_points=220),
    ):
        with pytest.raises(ValueError, match="DRIVER_"):
            RatchetDriver(c, entry, bad, minimum_stop=10)


def test_ratchet_move_is_published_then_confirmed(held):
    c, ea, entry, driver = held
    now = NOW + 120_000
    assert driver.step(now, [flat(T0), flat(T0 + 60)], snapshot(c, now)).kind == "HOLD"
    # Minute 2 reaches the 1.1024 trigger: stop to break-even, backstop one step on.
    bars = [flat(T0), flat(T0 + 60), flat(T0 + 120, high=110250)]
    now = NOW + 181_000
    decision = driver.step(now, bars, snapshot(c, now, bid="1.1022", ask="1.1024"))
    p = decision.envelope.payload
    assert (decision.kind, decision.reason, p.action) == ("MOVE", "RATCHET", "TIGHTEN_STOP")
    assert (p.stop, p.target) == (Decimal("1.1002"), Decimal("1.1068"))
    assert (p.position_id, p.expected_state_version, p.sequence) == ("700", 4, 2)
    assert p.max_risk == 0 and p.max_volume == Decimal("0.09")
    # One request at a time: nothing new until the EA reports its outcome.
    assert driver.step(now + 1000, bars, snapshot(c, now + 1000)).reason == "WORK_PENDING"
    ea.receipt(decision.envelope)
    assert driver.step(ea.now, bars, snapshot(c, ea.now)).reason == "MOVE_UNCONFIRMED"
    ea.state(decision.envelope, 1, "CLOSED", 0, "1.1002", order=0)
    assert driver.step(ea.now, bars, snapshot(c, ea.now)).reason == "MOVE_UNCONFIRMED"
    ea.state(entry, 5, "PROTECTED", 9_000_000, "1.1002")
    # Confirmed: same levels, nothing to do; a restarted driver agrees.
    assert driver.step(ea.now, bars, snapshot(c, ea.now)).kind == "HOLD"
    fresh = RatchetDriver(restart(c), entry, PLAN, minimum_stop=10)
    assert fresh.step(ea.now + 1, bars, snapshot(fresh.coordinator, ea.now + 1)).kind == "HOLD"


def test_refusal_allows_a_new_request_but_unknown_outcome_halts(held):
    c, ea, _, driver = held
    bars = [flat(T0), flat(T0 + 60, high=110250)]
    now = NOW + 121_000
    # Bid 1.1000 is already below the new 1.1002 stop: close rather than move.
    first = driver.step(now, bars, snapshot(c, now))
    assert (first.kind, first.reason) == ("CLOSE", "STOP_TOO_CLOSE")
    first = first.envelope
    ea.receipt(first, "REFUSED")
    second = driver.step(ea.now + 1, bars, snapshot(c, ea.now + 1, bid="1.1022", ask="1.1024"))
    assert second.kind == "MOVE" and second.envelope.payload.message_id != first.payload.message_id
    ea.receipt(second.envelope, "UNKNOWN")
    for _ in range(2):
        assert driver.step(ea.now + 1, bars, snapshot(c, ea.now + 1)).reason == "UNKNOWN_OUTCOME"


def test_max_hold_close_waits_for_broker_confirmation(held):
    c, ea, entry, driver = held
    late = (T0 + 3600) * 1000
    # Different UTC day would need a reconciled loss state; stay on the entry day.
    decision = driver.step(late, [flat(T0)], snapshot(c, late))
    p = decision.envelope.payload
    assert (decision.kind, decision.reason, p.action, p.max_volume) == (
        "CLOSE",
        "MAX_HOLD",
        "CLOSE",
        Decimal("0.09"),
    )
    ea.receipt(decision.envelope)
    assert (
        driver.step(late + 5000, [flat(T0)], snapshot(c, late + 5000)).reason == "CLOSE_UNCONFIRMED"
    )
    ea.state(entry, 5, "CLOSED", 0, "0", remaining=0, filled=9_000_000)
    assert driver.step(ea.now, [flat(T0)], snapshot(c, ea.now)).kind == "DONE"


def test_stop_the_driver_did_not_set_halts(held):
    c, ea, entry, driver = held
    ea.state(entry, 5, "PROTECTED", 9_000_000, "1.099")
    assert driver.step(ea.now, [flat(T0)], snapshot(c, ea.now)).reason == "BROKER_STOP_MISMATCH"


def test_no_state_and_unprotected_entry_wait(tmp_path):
    c = make(tmp_path)
    entry, s = example()
    c.publish(entry, s, NOW)
    driver = RatchetDriver(c, entry, PLAN, minimum_stop=10)
    assert driver.step(NOW + 60_000, [], snapshot(c, NOW + 60_000)).reason == "NO_ENTRY_STATE"


def test_two_confirmed_steps_follow_the_screener_levels(held):
    c, ea, entry, driver = held
    bars, revision, stops = [flat(T0)], 4, []
    for minute, high in ((60, 110250), (120, 110470)):
        bars.append(flat(T0 + minute, high=high))
        now = (T0 + minute + 61) * 1000
        decision = driver.step(now, bars, snapshot(c, now, bid="1.1045", ask="1.1047"))
        assert decision.kind == "MOVE", decision
        p = decision.envelope.payload
        assert p.expected_state_version == revision
        stops.append((p.stop, p.target))
        ea.receipt(decision.envelope)
        ea.state(decision.envelope, 1, "CLOSED", 0, str(p.stop), order=0)
        revision += 1
        ea.state(entry, revision, "PROTECTED", 9_000_000, str(p.stop))
    assert stops == [
        (Decimal("1.1002"), Decimal("1.1068")),
        (Decimal("1.1024"), Decimal("1.109")),
    ]
    # Same levels as the screener-parity state machine over the same bars.
    expected = ratchet.initial(PLAN)
    for bar in bars:
        expected = ratchet.after_minute(PLAN, expected, bar.bid_high)
    assert expected.stop == 110240 and expected.steps == 2

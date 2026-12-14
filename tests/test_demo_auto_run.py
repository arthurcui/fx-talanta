"""Unattended run order: every path that attached the EA ends with Algo Trading off."""

import pytest

from fx_talanta.demo.auto_run import MINUTE, Schedule, run

E = 1_800_000_000_000


class Fake:
    def __init__(self, start=E - 20 * MINUTE, algo=False, attach="LOADED", ready_at=E - MINUTE):
        self.t, self.algo, self.attach_state, self.ready_at = start, algo, attach, ready_at
        self.calls, self.serving, self.seen = [], False, False

    def now_ms(self):
        return self.t

    def wait_until(self, ms):
        self.t = max(self.t, ms)

    def algo_on(self):
        return self.algo

    def restore(self):
        self.calls.append("restore")
        self.algo = False

    def prepare(self):
        assert not self.algo
        self.calls.append("prepare")

    def start_serve(self):
        self.calls.append("serve")
        self.serving = True

    def serve_running(self):
        return self.serving

    def attach(self):
        self.calls.append("attach")
        self.algo = self.attach_state == "LOADED"
        return self.attach_state

    def ea_ready(self):
        ok = self.ready_at is not None and self.t >= self.ready_at
        self.seen |= ok
        return ok

    def ea_ready_seen(self):
        return self.seen

    def wait_serve(self):
        self.calls.append("wait_serve")
        self.serving = False

    def audit(self):
        self.calls.append("audit")
        return dict(algo=self.algo)


def go(fake):
    events = []
    run(Schedule(E), fake, lambda step, value: events.append((step, value)))
    return events


def test_happy_path_order_and_algo_off_at_the_end():
    f = Fake()
    events = go(f)
    assert f.calls == ["prepare", "serve", "attach", "wait_serve", "restore", "audit"]
    assert ("ready", "EA_READY") in events and events[-1] == ("audit", dict(algo=False))


def test_algo_left_on_is_restored_before_prepare():
    f = Fake(algo=True)
    go(f)
    assert f.calls[:2] == ["restore", "prepare"]


@pytest.mark.parametrize(
    "fake,reason",
    [
        (Fake(attach="FAILED"), "EA_INIT_FAILED"),
        (Fake(ready_at=None), "EA_NOT_READY"),
    ],
)
def test_ea_that_never_starts_is_restored_without_waiting_for_serve(fake, reason):
    events = go(fake)
    assert ("abort", reason) in events
    assert fake.calls == ["prepare", "serve", "attach", "restore", "wait_serve", "audit"]
    assert fake.t <= E + 31_000


def test_late_start_never_attaches():
    f = Fake(start=E - 2 * MINUTE)
    events = go(f)
    assert ("abort", "PREPARE_TOO_LATE") in events
    assert f.calls == ["audit"]


def test_error_after_ready_waits_for_serve_then_restores():
    f = Fake()

    def broken():
        raise RuntimeError("boom")

    f.wait_serve_original, calls = f.wait_serve, []

    def wait_serve():
        calls.append(1)
        if len(calls) == 1:
            broken()
        f.wait_serve_original()

    f.wait_serve = wait_serve
    with pytest.raises(RuntimeError):
        go(f)
    assert f.calls[-3:] == ["wait_serve", "restore", "audit"]

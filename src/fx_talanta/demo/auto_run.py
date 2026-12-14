"""Order of steps for an unattended, owner-authorized demo run.

The run script supplies each step; this module fixes their order and timing and
guarantees the terminal is restarted with Algo Trading off at the end.

  E = entry window start
  E-15:00  if Algo Trading is on, restart the terminal with it off
  E-9:00   prepare (needs Algo Trading off, flat, no orders)
  E-8:30   start the backend (serve) as its own process
  E-3:00   close the terminal, check the saved profile for other experts,
           restart it with the run's EA attached and Algo Trading on
  E+0:30   deadline for the EA to reach the backend; otherwise restore now
  then     wait for serve to exit (entry refused, window passed, or the hold is done)
  finally  restart the terminal with Algo Trading off, then audit

Python never sends an order; serve publishes at most one entry and the EA
sends it natively, as before.
"""

from dataclasses import dataclass

MINUTE = 60_000


@dataclass(frozen=True)
class Schedule:
    entry_from_ms: int

    @property
    def normalize_at_ms(self):
        return self.entry_from_ms - 15 * MINUTE

    @property
    def prepare_at_ms(self):
        return self.entry_from_ms - 9 * MINUTE

    @property
    def serve_at_ms(self):
        return self.entry_from_ms - 8 * MINUTE - 30_000

    @property
    def attach_at_ms(self):
        return self.entry_from_ms - 3 * MINUTE

    @property
    def ready_deadline_ms(self):
        return self.entry_from_ms + 30_000


class Aborted(Exception):
    pass


def run(schedule, steps, log):
    """Run every step in order. `steps` provides:

    now_ms(), wait_until(ms), algo_on(), restore(), prepare(), start_serve(),
    attach() -> "LOADED" | "FAILED" | None, ea_ready(), ea_ready_seen(), serve_running(),
    wait_serve(), audit()
    """
    attached = False
    serving = False
    try:
        steps.wait_until(schedule.normalize_at_ms)
        if steps.algo_on():
            log("normalize", "ALGO_ON_RESTORING")
            steps.restore()
            if steps.algo_on():
                raise Aborted("ALGO_STILL_ON")
        steps.wait_until(schedule.prepare_at_ms)
        if steps.now_ms() > schedule.prepare_at_ms + 5 * MINUTE:
            raise Aborted("PREPARE_TOO_LATE")
        steps.prepare()
        log("prepare", "PREPARED")
        steps.wait_until(schedule.serve_at_ms)
        steps.start_serve()
        serving = True
        log("serve", "STARTED")
        steps.wait_until(schedule.attach_at_ms)
        if steps.now_ms() > schedule.attach_at_ms + MINUTE:
            raise Aborted("ATTACH_TOO_LATE")
        if not steps.serve_running():
            raise Aborted("SERVE_NOT_RUNNING")
        attached = True
        state = steps.attach()
        log("attach", state)
        if state == "FAILED":
            raise Aborted("EA_INIT_FAILED")
        while not steps.ea_ready():
            if steps.now_ms() >= schedule.ready_deadline_ms:
                raise Aborted("EA_NOT_READY")
            steps.wait_until(steps.now_ms() + 1000)
        log("ready", "EA_READY")
        steps.wait_serve()
        log("serve", "EXITED")
    except Aborted as exc:
        log("abort", str(exc))
    finally:
        # Before entry, nothing can be open: restore at once. After a
        # confirmed EA, serve decides when the run is over.
        if attached:
            if serving and steps.serve_running() and steps.ea_ready_seen():
                steps.wait_serve()
            steps.restore()
            log("restore", "ALGO_OFF")
        if serving and steps.serve_running():
            steps.wait_serve()  # without a ready EA, serve exits soon after the window
        log("audit", steps.audit())

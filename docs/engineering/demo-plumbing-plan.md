# Demo plumbing for multi-day trades (plan, 2026-12-01)

## Goal

Prove on the FOREX.com demo account that the system can open a strategy-driven
trade, hold it for days, ratchet its server-side stop and take-profit, and close
it, with every move journaled and reconciled. This tests execution and risk
handling only. No candidate has passed research (R-01 to R-03, R-01E, R-03E), so
a demo run says nothing about profitability.

## Starting point

- The bounded demo EA (`mql5/demo`) has done one-entry acceptance runs: entry
  with broker SL/TP, one controlled close, CLOSED report and ACK. A campaign
  lasts at most 300 seconds and ends with a controlled close.
- `TIGHTEN_STOP` exists end to end, but natively it only moves the stop and
  keeps the accepted take-profit, which a ratchet needs to move too.
- The simulator and offline gateway manage positions, but only B01's fixed exits.
- Every broker order needs a fresh, bounded owner authorization; earlier
  authority is retired and is never reused.

## Phases

| Phase | Work | Status |
| --- | --- | --- |
| 1 | Live stop/target manager with the screener's rules; simulator moves the take-profit | Done |
| 2 | Native: `TIGHTEN_STOP` may carry a take-profit, further in favour only; reconciliation checks both levels | Done |
| 3 | Multi-day campaign mode: separate entry and management windows; positions survive EA restarts and weekends through reconciliation | Next |
| 4 | Backend driver: on each completed M1 bar, reconcile, decide, and send a signed move or close | Planned |
| 5 | Demo run under a new owner authorization, then an evidence report comparing broker fills and moves with a replay of the same minutes | Needs owner approval |

### Phase 1 (done)

`fx_talanta.demo.ratchet`:

- `after_minute` applies the screener's ratchet or trailing rule to one
  completed minute.
- `decide` turns new levels into a move, a close at the maximum holding time, or
  a close when the price is already too near the new stop for the broker to
  accept it.
- `server_target` keeps a backstop take-profit on the broker one ratchet step
  beyond the trigger. If the terminal is offline when the trigger is reached,
  the trade can still close at a profit there.
- `replay` runs the broker-side view over M1 bars. On a synthetic random walk it
  reproduces every screener exit (time, price, reason, stop and step count) for
  fixed, ratcheting and trailing exits: 923 trades, no backstop fills.

The simulator's `TIGHTEN_STOP` now accepts a take-profit. It may only move in
the trade's favour and must keep the broker's minimum distance from the price.
That test needs PostgreSQL (`--integration`) and has not run on this laptop.

### Phase 2 (done): native protection moves

- `Core.mqh`: a `TIGHTEN_STOP` that carries a target is refused when the target
  is off the tick grid, within the broker's stop or freeze distance of the price
  (`INVALID_TARGET`, `FREEZE_LEVEL`), or nearer than the accepted take-profit
  (`TARGET_NOT_FURTHER`). The stop rules are unchanged.
- `FxManagedTarget` gives the take-profit to send: the new target when present,
  otherwise the accepted one. `Broker.mqh`, `Runtime.mqh` and
  `ProtectiveDispatch.mqh` all use it, so no move can remove a take-profit.
- `Reconcile.mqh`: a move that carries a target is confirmed only when the
  broker shows both the stop and the take-profit (`ConfirmTarget`).
- The wire format already allowed a target on `TIGHTEN_STOP`; the fixture
  exporter gains two ratchet cases.

Evidence (`docs/evidence/m2-native-ratchet-20261201.json`): MetaEditor compiled
the demo checks and seven runtime and gateway programs with no errors or
warnings. The Strategy Tester run, in an isolated portable terminal with live
trading off and a synthetic login, passed all 149 checks: the 143 earlier ones
and 6 new ratchet checks (`tests/fixtures/demo-ratchet`). No broker connection
or order was involved.

### Phase 3: multi-day campaign mode

- Today's `DurationSeconds` limit (300) and the campaign-end close are right for
  acceptance runs but not for held positions. A new mode would keep separate
  windows: entries stop when the entry window ends; management, reconciliation
  and reports continue until the position closes or the maximum holding time
  passes.
- After a restart, the EA must positively reconcile an owned position before it
  manages it again. The sticky restart halt stays; resuming management needs a
  defined, journaled path, not a silent rearm.
- Weekends: no moves while the market is closed; the server-side SL/TP protect
  the position. On reopen, gaps fill at the broker's price, as the screener
  models.

### Phase 4: backend driver

On each completed M1 bar: reconcile the position and its state version, rebuild
the levels, call `decide`, and send `TIGHTEN_STOP` (stop and target) or `CLOSE`
through the existing coordinator with the expected state version. An unknown
outcome blocks further moves until reconciliation, as today.

### Phase 5: demo run

The driver strategy is B01's entries with a ratchet exit (first target 1R, step
1R, at most 5 days), labelled an execution exercise. The run needs a new owner
authorization stating the entry count, lot size, risk budget and duration. The
evidence report compares each broker fill and move with `replay` over the same
minutes.

## Risks

- Broker stop and freeze levels can refuse a move close to the price; `decide`
  closes instead, which the evidence report must count.
- Terminal downtime: the backstop TP and last SL protect the position, but no
  ratchet happens while it is down.
- Financing: multi-day holds pay the overnight markup, and the report must show it.

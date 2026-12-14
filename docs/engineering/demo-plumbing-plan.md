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
| 3 | Multi-day campaign mode: separate entry and management windows; positions survive EA restarts and weekends through reconciliation | Done |
| 4 | Backend driver: on each completed M1 bar, reconcile, decide, and send a signed move or close | Done |
| 5 | Demo run under a new owner authorization, then an evidence report comparing broker fills and moves with a replay of the same minutes | Setup prepared; needs owner approval |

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

### Phase 3 (done): multi-day campaign mode

- **Hold window.** Activation manifest `BOUNDED_DEMO_ACTIVATION_2` adds a
  hold-until time (`DemoActivation.management_until_ms`, EA input
  `ManagementUntilMs`, which must match). It must be at least one minute after
  the entry window, at most 14 days after the start, and inside one US
  daylight-saving state, because the pinned quote-clock offset changes at the
  switch. Version 1 manifests behave exactly as before, and an activation
  without a hold keeps its original hash.
- **Entries unchanged.** Entries still need the short entry window and the
  operating evidence (at most 15 minutes). Stop moves and closes stay valid
  until 10 minutes after the hold ends (`DemoActionValidUntil`).
- **Exit.** The campaign-end close waits for the hold to end
  (`DemoCampaignExitDue`). Without a verified clock a holding campaign defers
  it, since the broker SL/TP still protect the position. If the market is
  closed, the close is refused before any send and retried.
- **Restarts.** Protection state is tied to the EA incarnation, and a restart
  used to halt it permanently. With a hold window, a position that was
  PROTECTED, never halted and never repaired is re-bound by a journaled
  `RESUME` row, only after a positive broker scan (`DemoResume`). Until then the
  EA takes no protection step. The resume sets the deadlines to fixed past
  values, so any later unprotected moment halts at once. Without a hold window,
  the restart halt is unchanged.
- **Weekends.** No moves happen while the market is closed; the server-side
  SL/TP protect the position, and gaps fill at the broker's price.

Evidence (`docs/evidence/m2-native-hold-20261201.json`): all eight programs
compile with no errors or warnings, and 166 of 166 native checks pass (149
earlier, 17 new). The first attempt failed one check
(`hold-resume-survives-restart`): replaying a `RESUME` row checked the halt flag
before the store had finished loading. It also showed that shifting deadlines
could go negative after a reboot. Both are fixed, and that attempt's results are
kept with the evidence.

### Phase 4 (done): backend driver

`fx_talanta.demo.driver.RatchetDriver` manages one held position. Each call
takes the completed M1 bars since entry and a current risk snapshot, and:

- reads the entry's latest EA-reported broker state and the driver's own earlier
  requests from the coordinator journal, so a restarted driver resumes from the
  same facts;
- checks at construction that the entry was placed from the plan: same initial
  stop, and a take-profit one ratchet step beyond the first trigger;
- sends at most one request at a time. It waits for the EA's receipt, then for
  both the move's own broker confirmation and an entry state showing the new
  stop. Only then does it use that state's version for the next request;
- rebuilds the levels from the bars (`ratchet.after_minute`, completed minutes
  only) and publishes a signed `TIGHTEN_STOP` with stop and backstop target, or
  a `CLOSE` at the maximum holding time or when the price is already too near
  the new stop;
- after a definite refusal (nothing sent) it may send a new request, and halts
  after three in a row. It halts at once on an unknown outcome or on a broker
  stop it did not set. If the bars lag behind the levels the broker already
  has, it waits and never loosens.

Tests (`tests/test_demo_driver.py`) drive the real demo coordinator, with the
EA side simulated by signed receipts and broker-state reports. They cover a move
and its confirmation, restart, refusal then retry, unknown outcome, maximum-hold
close, a foreign stop, and two confirmed ratchet steps matching the
screener-parity levels.

Limits:

- Bars and snapshots come from the caller. No live market-data feed is wired
  in yet; that is part of phase 5's run setup.
- Publication needs the day's reconciled loss state, so a hold across UTC
  midnight needs the daily loss-state roll that entries already require.

### Phase 5: demo run

The driver strategy is B01's entries with a ratchet exit (first target 1R, step
1R, at most 5 days), labelled an execution exercise. The run needs a new owner
authorization stating the entry count, lot size, risk budget and duration. The
evidence report compares each broker fill and move with `replay` over the same
minutes.

#### Run setup (prepared, no order placed)

`fx_talanta.demo.campaign` holds the run wiring. All of it is tested offline
(`tests/test_demo_campaign.py`).

- **Authorization.** `Authorization` records one owner statement: the hash of
  the owner's words, the symbol, the entry mode, the number of entries, the lot
  size, the risk in basis points, the entry window and the hold end. It refuses:
  - more than one entry, more than 0.02 lot or off the 0.01 step, more than 25
    bps, or an entry window outside 30 to 300 seconds;
  - a window starting more than a day after the statement;
  - a hold under an hour or over 5 days;
  - a hold end outside Monday 01:00 to Friday 19:00 UTC, or inside the daily
    20:00 to 01:00 UTC rollover;
  - a hold that crosses a US daylight-saving change.

  From it come the budget terms, and the EA's `ManagementUntilMs`: the hold end
  plus 30 minutes.
- **Bars.** `minute_bars` builds completed UTC minutes (BID and ASK high and low)
  from broker ticks, with the pinned server-time offset removed.
  `series_from_rates` builds the M1 history that B01 reads from broker rates.
- **Entry.** `b01_screen.closes` now carries B01's trend, breakout and stop at
  every M15 close; `signals` is built from it, and real-history signal counts
  are unchanged (8,240 EURUSD and 8,012 USDJPY). `entry_signal` returns B01's
  decision at the latest close, inside the authorized window and within B01's
  60-second expiry. `entry_plan` and `entry_prices` give the ratchet plan and the
  ENTER stop and backstop take-profit the driver checks.
- **Midnight.** `DayRoll` rolls the daily loss state at UTC midnight through the
  coordinator's `reconcile`. It needs broker equity observed within five minutes
  either side of midnight, and uses the larger value as the boundary, so the new
  day's loss is overstated rather than hidden. Without both observations the day
  is not rolled: management waits and the broker SL/TP keep protecting the
  position. The next midnight can roll again.
- **Management.** `management_snapshot` binds each move or close to the current
  quote, the day's loss state and every veto flag. It needs no quote-time
  evidence, which expires 15 minutes after the entry window opens, because the
  EA's native checks authorize management. `Manager.tick` rolls the day if due,
  then steps the driver.

The operator process follows the November 5 one-entry gate. Steps:

1. Read-only broker audit: account flat, Algo Trading off.
2. Clock probe, then quote-time policy.
3. New budget journal and activation v2 carrying `management_until_ms`.
4. Install the EA files and the `.set` file.
5. Start the TLS listener.
6. Publish the entry inside the window.
7. Run `Manager.tick` on each completed minute until the position is closed and
   reported CLOSED.

Its script holds account details, so it stays under `.local` and is written for
the authorized run.

#### Entry window and B01's signal rate

B01 signals about 5.3 times per weekday on EURUSD and 5.2 on USDJPY, over the
registered development history. That is about 6% of M15 closes. An entry window
is at most five minutes, so it covers one M15 close, and B01's signal expires
60 seconds after the close. A single window therefore enters only about one time
in seventeen. Options:

- `B01_SIGNAL`: run windows until one catches a signal. Each window needs its
  own activation and EA launch.
- `B01_TREND`: enter at the window's close on B01's trend side, with B01's stop.
  This exercises the same execution path but is not a B01 signal, and the report
  must say so.
- Lengthen the entry window. This would change the native budget's 300-second
  limit and the 15-minute quote-time evidence limit, which are safety rules from
  M2. It needs its own decision and native evidence.

Decision (owner, 2026-12-01): the run uses `B01_TREND`. The evidence report must
label the entry a trend entry at a scheduled close, not a B01 signal.

Decision (owner, 2026-12-03): the clock-uncertainty limit rises from 100 ms to
2 s everywhere (`safety/clock_limit.py`, `mql5/safety/ClockLimit.mqh`). The
3 Dec 16:00 UTC run reached the EA, accepted a B01 sell and its risk check, but
the EA measured 103–118 ms on the owner's PC and refused readiness. The rest
stays unchanged: entry window, two-second quote freshness (which still blocks
entries when the clock error is large), instruction expiry and the risk cap.
Replays of M2 native evidence pass `LEGACY_CLOCK_ERROR_MS` (100 ms), the limit
they were recorded under. The native clock suites pass in an isolated copy.
The safety, gateway, shadow, integration and demo suites compile, but were not
rerun with their fixture exports.

Decision (owner, 2026-12-03): the run is unattended. The 3 Dec 18:00 UTC run
failed because the EA started while Algo Trading was off (init code 1). The
operator script now restarts the owner's terminal itself (`demo/launch.py`,
order fixed by `demo/auto_run.py`):

- E-15 min: if Algo Trading is on, restart with it off. E-9: prepare. E-8:30:
  start serve.
- E-3: close the terminal (it saves its profile). Refuse if any saved chart
  holds an expert other than this run's. Restart with a start-up file that
  attaches this run's EA and preset on one chart with Algo Trading on. The file
  has no login, server or password; the terminal uses its saved account.
- The EA must reach the backend by E+30 s, or the terminal is restored at once.
  MT5 logs "loaded successfully" before `OnInit` runs, so that line alone is
  not proof of a start.
- When serve exits, restart with Algo Trading off, remove charts that held
  only this run's EA, then audit.

Serve no longer waits until the hard stop when an entry was published but
the EA never confirmed it. Ten minutes after the window it checks the broker,
and if nothing is open it exits. Each run still needs its own chat
authorization. Dry run in an isolated portable copy (network blocked, no
account): the start-up file attached the EA with its preset, and the restore
restart attached nothing. Offline, the EA could not initialize, so the first
real run is also the first end-to-end test.

#### Paused (owner, 2026-12-08)

The demo runs are paused. Rule research closed the same day with no strategy
that holds up in testing (see `research-screening.md`, "Status: research
closed"), so there is nothing worth trading. No further run is authorized.
Nothing is scheduled: each run needs its own authorization in chat, and the
Claude reminder tasks have already fired and are off.

State at the pause, from a read-only check on 2026-12-08 (no request sent):
FOREX.comCA-Demo 531, demo account, no open positions and no pending orders.
Algo Trading was on in the open terminal; the owner switches it off by hand.
The code, the operator steps above and every evidence record stay as they
are. Resuming needs a fresh owner decision and then the usual per-run
authorization below.

#### Owner authorization needed

A new statement in chat, for this run only:

- symbol: EURUSD or USDJPY;
- entry mode: `B01_TREND` (decided);
- one entry;
- lot size: 0.01 or 0.02;
- risk per entry: up to 25 bps of eligible equity (earlier runs used 10);
- entry window: start time (UTC) and length (30 to 300 seconds);
- hold end: at most 5 days after the window, on a weekday between 01:00 and
  19:00 UTC.

## Risks

- Broker stop and freeze levels can refuse a move close to the price; `decide`
  closes instead, which the evidence report must count.
- Terminal downtime: the backstop TP and last SL protect the position, but no
  ratchet happens while it is down.
- Financing: multi-day holds pay the overnight markup, and the report must show it.

# Research batch R-03 plan (draft, revised 2026-11-30)

## Where R-01 and R-02 leave us

- R-01 (five price patterns) failed on development: gross results were already at
  or below zero.
- R-02 (carry and US releases) produced one narrow pass, C09 carry-with-trend on
  EURUSD. It met the lenient validation rule but failed the robustness
  diagnostics. Its edge exists only at a 20-day lookback with a Monday-close
  entry, and validation depends on 5 trades. It is closed without a holdout look
  (`batches/R-02/decision-C09-EURUSD.json`).
- The first draft of this plan kept the old intraday-only holding policy. The
  owner replaced it on 2026-11-30: positions may be held for days, with the stop
  and target ratcheting in the trade's favour
  (`docs/architecture/specification.md`, holding policy).

## Constraints R-03 keeps

- Trades only EURUSD and USDJPY, at most one position per symbol.
- Multi-day holding up to each candidate's maximum holding time, across
  rollovers and weekends. Dated financing (R-02 model) and weekend-gap fills
  count in every result.
- Same preregistration, single validation look, sealed holdout, base and stress
  costs, and screen criteria as before. Uses the existing registered dataset, so
  no new data fetch.

## Exit mechanics (engine, done)

`screener.Signal` has two optional fields:

- `ratchet_points`: reaching the target is not an exit. The stop moves to
  `target - trail_points` (default: the initial stop distance) and the target
  moves `ratchet_points` further. Several steps can happen in one minute.
- `trail_points` alone: the stop trails the best favourable price.

Stops only tighten, and a moved stop applies from the next minute, so a minute
that both reaches the target and dips below the new stop does not use its own
range twice. Gaps through a moved stop fill at the worse open (`TRAIL_GAP`).
`stop_points` stays the initial risk, so results remain in R. Trades report the
number of steps taken.

Live implication: a ratcheting target is a trigger, not a resting take-profit.
The EA must move the server-side TP before it fills; if the terminal is offline,
the old TP may fill, which closes the trade at a profit.

## What the ratchet can and cannot do

A trailing or ratcheting exit changes the shape of results (many small losses,
a few long winners) but does not create an edge by itself: on a driftless market
every exit rule averages zero before costs, and costs make it negative. Profit
has to come from entries that catch moves that persist. R-03 therefore pairs
each trend entry with the ratchet, and reports a fixed-exit control (same
entries, 2R target, same maximum hold) as a diagnostic, so the ratchet's own
contribution is measured rather than assumed. A new random-walk test will check
that ratchet exits average zero gross.

## Draft candidates (finalized only at preregistration)

All use completed bars only. ATR is Wilder ATR(20) on the bar size shown.

| ID | Entry | Initial stop | Ratchet | Max hold |
| --- | --- | --- | --- | --- |
| C11 | D1 close beyond the prior 20-day high/low (Donchian breakout) | 2 ATR D1 | first target 2 ATR, step 1 ATR, trail 2 ATR | 30 days |
| C12 | H4 EMA50 above/below EMA200, and an H4 close back through EMA20 after a pullback | 1.5 ATR H4 | first target 1.5 ATR, step 1 ATR, trail 1.5 ATR | 10 days |
| C13 | Volatility squeeze: 10-day range below half the 60-day mean, then a D1 close outside it | the other side of the range | step = range width | 20 days |
| C14 | 12-week return sign, entered at the Monday 00:00 UTC bar | 3 ATR D1 | no target; stop trails 3 ATR D1 | 8 weeks |

Carry filters are left out on purpose: carry-with-trend has already been seen on
development and validation (C09), so a carry variant here would not be a clean
test.

## Risks

- **Too few trades.** Daily breakouts on two pairs over six development years
  may give fewer than 100 trades per pair, which is INSUFFICIENT_TRADES under
  the current screen. That would be an honest "cannot tell" result. The criteria
  will not be relaxed after seeing data.
- **Known weak period.** Trend following in major FX has been weak since about
  2012, so R-03 can fail like R-01.
- **Financing.** Multi-day holds pay the 1.4% (2.1% stress) markup every night,
  plus the differential when on the wrong side of it.

## Work before any result

1. Done: ratchet and trailing exits in the screener, with tests.
2. Done: holding policy in the specification.
3. Random-walk test for ratchet exits; H4 bars helper.
4. Candidate rules C11 to C14 with lookahead tests, plus the fixed-exit control
   in a diagnostic tool (not candidates).
5. Preregister R-03 (dated financing), screen development, and take one
   validation look at passes.

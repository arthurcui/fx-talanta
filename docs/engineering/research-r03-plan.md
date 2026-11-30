# Research batch R-03 plan (draft, 2026-11-30)

## Where R-01 and R-02 leave us

- R-01 (five price patterns) failed on development: gross results were already at
  or below zero.
- R-02 (carry and US releases) produced one narrow pass, C09 carry-with-trend on
  EURUSD. It met the lenient validation rule but failed the robustness
  diagnostics. Its edge exists only at a 20-day lookback with a Monday-close
  entry, and validation depends on 5 trades. It is closed without a holdout look
  (`batches/R-02/decision-C09-EURUSD.json`).
- **Scope miss.** The specification allows intraday holding only: exit before
  the rollover cutoff and the weekly close. C01, C04, C06, C08 and C09 held for
  days, so none of them could have been deployed. Carry earns only across
  rollovers, so carry is out of scope unless the owner changes the holding
  policy.

## Constraints R-03 keeps

- Trades only EURUSD and USDJPY, at most one position per symbol.
- Intraday only: the screener forces a flat position before 16:55 New York and
  before the Friday close. Signals whose exit would cross the cutoff are
  clamped to it. Both counts are reported.
- Other instruments may be used as **read-only inputs**, never traded.
- Same preregistration, single validation look, sealed holdout, and dated costs
  as before.

## Idea: cross-market information for intraday timing

So far, price alone on one pair, and slow macro, did not beat the spread. R-03
tests whether other markets carry information that is not yet in
EURUSD/USDJPY within the same day.

Proposed read-only inputs, all from Dukascopy M1 (BID only), 2017-10 to now:

- GBPUSD, AUDUSD, USDCHF and USDCAD, for broad USD moves.
- A US equity index CFD and XAUUSD, for risk sentiment. Instrument names are to
  be confirmed in the fetcher.

Draft candidates, finalized only at preregistration:

| ID | Hypothesis | Pair |
| --- | --- | --- |
| C11 | Catch-up: when the USD basket moves strongly over 60 min and the traded pair lags, the pair catches up within 2 h | both |
| C12 | Risk sentiment: an extreme 30-min equity move leads USDJPY in the same direction over the next 2 h | USDJPY |
| C13 | Idiosyncratic fade: a pair-only move (basket flat) reverts within 2 h | both |
| C14 | Confirmed releases: a post-NFP/CPI move confirmed by at least 3 of 4 USD pairs continues to 16:00 New York | both |

## Work before any result

1. Fetcher: a generic symbol table (point scales) and a BID-only input mode.
2. Dataset: a new registration with the traded pairs plus inputs, using the same
   split dates. The existing dataset and its batches stay unchanged.
3. Engine: `Candidate.signals(series, inputs)` with input series sliced to the
   same window, plus lookahead tests across inputs.
4. Spec guard: rollover and weekly-close cutoffs in the screener, with tests.
5. Preregister R-03, screen development, and take one validation look at passes.

## Cost and risk

- Data is the long pole. About 2,350 trading days × 6 inputs, about 14,000
  Dukascopy requests BID-only. The earlier fetch for two pairs needed five
  throttled passes, so expect several hours and a rerun or two.
- Lead-lag effects among major FX pairs are well arbitraged at minute scale.
  R-03 can easily fail like R-01. It is still the main way left to add
  information within the current scope.

## Owner decisions

- Approve the input list and the multi-hour fetch.
- Optional: say whether a multi-day holding policy is ever in scope. If not,
  carry stays retired.

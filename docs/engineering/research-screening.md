# Multi-year data foundation and M1 screening

Part of R2 (historical validation). It gives strategy research enough history to
reach a verdict, and a screener fast enough to test many candidates. It grants no
trading, broker or model authority. Results are research screens, not M1/M3
qualification evidence.

## Pipeline

1. **Fetch** (owner laptop, stdlib only): `tools/research/fetch_history.py` downloads
   Dukascopy daily M1 BID and ASK candles for EURUSD/USDJPY. It writes one
   deterministic `csv.gz` per pair-month (integer points) plus `manifest.json`
   with SHA-256 hashes. It is resumable and throttled, and has `--self-check`,
   `--diagnose`, `--ipv4` and `--proxy` options. `--source mt5` reads terminal
   history instead; that source estimates ASK from the bar spread and needs
   `--server-tz`; pass `--mt5-path` when more than one terminal is running, and
   raise the terminal's "Max bars in chart" to Unlimited first. The data stays
   out of git. Months may come from different sources (for example a broker
   gap filled from Dukascopy); the manifest records each file's source.

   Some broker histories store spread=0 on older bars (FOREX.com: before about
   2022-09). `tools/research/model_spread.py` writes a new folder where those
   rows get ask = bid + the median spread for the symbol and UTC hour, measured
   from a pre-holdout window; their `ask_basis` becomes
   `BID_PLUS_MODELED_HOURLY_MEDIAN_SPREAD`. Modeled spreads miss tail widening
   (news, illiquid hours, 2020), so costs in those years are optimistic.
2. **Register:** `python -m fx_talanta.research.registry --data <folder>` verifies
   every hash and freezes the period boundaries before any result exists. The
   default split is:
   - development: 2018-01-01 to 2024-01-01
   - validation: 2024-01-01 to 2025-07-01
   - holdout: 2025-07-01 to the end of the data

   The dataset ID is the hash of the registration. Changing a boundary or a file
   creates a new ID.
3. **Holdout seal:** reading the holdout requires a `HoldoutAccess` with a frozen
   candidate hash and a stated purpose. Each candidate gets one access, and
   every access is appended to `holdout-access.jsonl`. The seal is procedural:
   it makes peeking visible and refuses repeats, but it is not encryption.
4. **Quality:** `python -m fx_talanta.research.quality --registration <dir> --data <folder>`
   reports coverage, weekend and holiday closures, long intraday gaps, thin
   days, spreads (overall, by UTC hour and by year) and price jumps. For the
   holdout it reports counts only.
5. **Screen:** `fx_talanta.research.screener` simulates `Signal`s on M1 bid/ask:
   - fills happen on a later minute open, at ASK for buys and BID for sells,
     plus slippage
   - stops and targets are checked against the minute range; when both are
     touched in one minute, the stop wins; a gap fills at the worse open
   - one position at a time
   - optional multi-day management: a ratcheting stop and target, or a trailing
     stop; a moved stop applies from the next minute
   - results are in R after spread, slippage, commission and New York 17:00
     financing (triple on Wednesday)
   - metrics include a bootstrap confidence interval, compounded equity at a
     fixed risk fraction, maximum drawdown and a breakdown by year

   `verdict()` returns `SCREEN_PASS` only when there are at least 100 trades,
   the base-cost 95% interval of mean net R is above zero, and the stress-cost
   mean is positive.

The base and stress cost profiles follow the FOREX.com Canada Standard (MT5)
account: no commission (the cost is in the spread), and overnight financing from
the published rollover table of 2026-11-30. Rollover rates move daily, so
financing is a scenario, not history; slippage is assumed. Base ignores swap
credits; stress charges 1.5x and turns today's credits into charges.
M3-Q1/Q2/Q3 remain open.

## Validation of the screener

- **Reference parity:** `tools/research/b01_m1_parity.py` converts M1 history
  into the reference replay's inputs: BID M15/H1 bars, plus one quote one second
  after each minute opens. It runs B01 through both engines with zero costs,
  with the screener checking only minute opens. Four synthetic five-day windows
  across both pairs matched on all 193 trades: entry and exit times, sides and
  prices. The reference gateway needs two healthy quotes before its first entry,
  so both engines skip a signal at the window's first minute. A one-day parity
  case runs in CI.
- **Lookahead guard:** on a driftless, zero-spread random walk, 7,787 pooled B01
  trades averaged −0.017R, i.e. zero within noise. The slight negative comes from
  the stop-first tie rule. A smaller version runs in CI.
- **Speed:** B01 signal generation and simulation take about 0.5 s per pair-year.
  A multi-year screen of both pairs under both cost profiles takes seconds after
  the first data load. The first load is cached per registration.

## B01 calibration run

`python -m fx_talanta.research.b01_screen --registration <dir> --data <folder>`
screens B01 on the development period. B01 stays **REJECT_FOR_PROMOTION**. This
run calibrates the pipeline on real multi-year data and is not a reason to
retune B01.

## Research batches

`python -m fx_talanta.research.loop --registration <dir> --data <folder> --batch <name>
--stage development|validation` runs a preregistered batch (`loop.BATCHES`). The
first run writes `batches/<name>/preregistration.json` with candidate hashes,
engine hash, costs, financing and criteria. Validation looks once, only at
development passes. The holdout is never part of a batch run.

- **R-01** (price patterns C01–C05): fixed swap from today's rollover table.
- **R-02** (carry and US releases C06–C10): uses `macro_calendar.py`, built
  from official pages retrieved 2026-11-30 (Fed target-range history and FOMC
  calendars, ECB deposit rate, BoJ statements, BLS NFP/CPI release archives).
  Financing is dated: policy-rate differential minus a 1.4% markup (2.1%
  stress), both earned and paid. BoJ rates are verified only through
  2025-07-01, so a lookup after that raises.

- **R-03** (multi-day trend entries with ratcheting exits, C11–C14): dated
  financing, 150-day warm-up. No development pass: C12 failed on both pairs
  (USDJPY +0.115R, 95% interval [−0.046, +0.287]); C11, C13 and C14 gave fewer
  than 100 trades per pair. Validation had nothing to screen. A fixed 2R-exit
  control (`tools/research/controls_r03.py`, development only) differed from the
  ratchet by less than the noise in every pair.

- **R-04** (scheduled fixing flows, C15–C18): see the plan below.
- **R-05** (concentrated carry, C19–C21): dropped before preregistration on
  2026-12-08; see "R-05 dropped" at the end. It never ran.
- **R-06** (gold session split, C22–C23, XAUUSD only): approved by the owner on
  2026-12-10 after the [gold desk check](gold-desk-check.md); see "R-06 plan" at
  the end.

The engine hash covers the screener, candidates and macro modules. Changing any
of them retires earlier batches; their commit reproduces them.

## Limits

- Vendor candles carry no FX-Talanta receipt times or revisions, and vendor
  spreads are not the execution broker's.
- The screener finds candidates to reject quickly. Survivors still require the
  reference replay, frozen validation and a single holdout access, and R3/R4
  gates still apply before any demo trading.

## Re-test on 2006–2017 history (R-01E, R-03E)

The unchanged R-01 and R-03 candidates (same hashes) were run on a second
registration none of them had seen: FOREX.com MT5 M1 for 2005–2017 (spreads
stored as zero, so modeled with `model_spread.py --profile-src` from the
2022-10 to 2025-07 profile, about 1.0 pip EURUSD and 1.2 pips USDJPY).
Development is 2006–2015, validation 2016 to 2017-11; the December 2017 holdout
stub is unused. Policy rates now reach back to 2004, and the pre-2007 US
daylight-saving rule is applied.

None of the 18 candidate × pair tests passed development, so validation had
nothing to check. Best results: C04 EURUSD +0.036R [−0.007, +0.080] (n=503),
C11 EURUSD +0.145R [−0.104, +0.397] (n=97, too few). C12 USDJPY, the
largest R-03 gap seen after the fact, was −0.057R here. Modeled spreads are
probably narrower than 2006–2010 reality, so these results are, if anything,
optimistic.

Conclusion: across 2006–2025, these price-based rules on EURUSD and USDJPY do
not beat costs.

## R-04 plan: scheduled fixing flows (written before any R-04 code or result)

**Why this direction.** The registrations hold only EURUSD and USDJPY (2005–2026),
so a cross-sectional ranking has two members and gives nothing to rank. A longer
horizon would not help either: at the weekly horizon spread and slippage already
cost under 0.01R (a 3 ATR stop is about 200 pips), yet R-01 to R-03 and the
2006–2017 re-test found no gross edge. The rules failed on signal, not on costs.
Every family tried so far reads the pair's own price path or policy rates. One
untested family has a structural reason that doesn't depend on price patterns:
**predictable flows at scheduled fixings.**

- Krohn, Mueller and Whelan (Journal of Finance, 2024), "Foreign exchange
  fixings and returns around the clock": the dollar tends to appreciate into
  the major fixes (Tokyo 9:55 JST, London WM/Refinitiv 16:00) and to depreciate
  afterwards. They tie this to dealers who pre-position for fixing orders and
  unwind afterwards.
- Tokyo "gotobi" days (the 5th, 10th, ..., 25th and 30th, moved to the
  previous business day): Japanese importers buy dollars at the 9:55 JST fix,
  and USD/JPY tends to rise into it and give back the move afterwards (Ito and
  Yamada, "Puzzles in the Tokyo fixing in the forex market", 2017).
- Breedon and Ranaldo (2013): currencies tend to weaken during their home
  trading hours. That fits a dollar that falls through the New York afternoon
  after the London fix.

These are timing rules with no price-based entry filter. The side is always
"buy USD" or "sell USD", which means long USDJPY and short EURUSD for a dollar
buy. Costs matter here: windows last 1–5.5 hours, and the round-trip cost is
about 1.2 pips at base and 2 pips at stress. That is the point of the test:
the documented effects are a few pips per window, about the size of the costs.
The rule is preregistered as written. Neither the windows nor the stops have
been looked at on this data.

**Candidates.** Every candidate enters on the first minute open at or after
the window start, within 10 minutes, under the usual spread and adverse-move
guards. It exits at the first minute open at or after the window end. The stop
is a protective multiple of the last closed D1 ATR(20), and there is no
target. No window crosses the 17:00 New York rollover.

| ID | Days | Side | Window | Stop |
| --- | --- | --- | --- | --- |
| C15 | Tokyo gotobi weekdays | buy USD | 08:00–09:55 JST (23:00–00:55 UTC) | 0.5 ATR |
| C16 | Tokyo gotobi weekdays | sell USD | 10:00–13:00 JST (01:00–04:00 UTC) | 0.5 ATR |
| C17 | every weekday | buy USD | 14:30–15:57 London | 0.5 ATR |
| C18 | every weekday | sell USD | 16:05 London to 16:30 New York | 1.0 ATR |

Gotobi days are computed from the calendar only: the 5th, 10th, 15th, 20th,
25th and the 30th (or the last day of a shorter month), each moved back to the
previous weekday. Japanese public holidays are not modeled, so a few windows
fall on days without a Tokyo fix; that noise works against the candidate.
London and New York times follow their own daylight-saving rules.

**Batch.** R-04 runs on registration `43b62f05ee2fdc04` (development 2018–2023,
validation 2024 to 2025-06, holdout sealed), with dated financing (no window
holds overnight, so financing is zero) and the standard costs and criteria:
4 candidates × 2 pairs = 8 tests. Development uses the screener verdict
(≥100 trades, base 95% interval above 0, stress mean above 0). Validation looks
once, only at development passes (≥30 trades, base and stress means above 0).
The holdout is not opened. Spreads before 2022-09 are modeled hourly medians,
which miss any spread widening at the fix minutes. The windows end before
16:00 London or start after it, partly for that reason.

**Preregistration** (written 2026-12-02, before any R-04 result):
`batches/R-04/preregistration.json` SHA-256 `81947842b530…408d`, engine
`a8706b057f29…6e27e`, warm-up 60 days, 8 tests. Candidate hashes: C15
`4e6815369bd2…`, C16 `f2ad27e1133b…`, C17 `e4b00b1afd38…`, C18 `f7284a4e7999…`.

**Results (2026-12-02).** No development pass, so validation had nothing to check
(`validation.json` is empty). The holdout was not opened. Base net R with the
bootstrap 95% interval (stress mean in brackets):

| Test | n | Base mean net R [95% CI] | Stress mean | Verdict |
| --- | ---: | --- | ---: | --- |
| C15 EURUSD | 422 | −0.048 [−0.068, −0.026] | −0.070 | fail |
| C15 USDJPY | 422 | +0.010 [−0.024, +0.045] | −0.011 | fail |
| C16 EURUSD | 423 | +0.001 [−0.025, +0.029] | −0.020 | fail |
| C16 USDJPY | 423 | +0.003 [−0.041, +0.047] | −0.019 | fail |
| C17 EURUSD | 1536 | −0.010 [−0.036, +0.017] | −0.032 | fail |
| C17 USDJPY | 1536 | −0.037 [−0.062, −0.013] | −0.059 | fail |
| C18 EURUSD | 1536 | −0.017 [−0.031, −0.002] | −0.028 | fail |
| C18 USDJPY | 1536 | −0.046 [−0.059, −0.033] | −0.057 | fail |

A post-hoc diagnostic (`tools/research/mid_drift_r04.py`, development only; not a
candidate, nothing to promote)
replays the same trades at mid prices, to separate the effect from the spread:

| Test | Mid drift R (t) | Spread + slippage R |
| --- | --- | ---: |
| C15 USDJPY | +0.053 (t 3.2) | 0.043 |
| C16 USDJPY | +0.052 (t 2.4) | 0.050 |
| C17 EURUSD | +0.031 (t 2.3) | 0.041 |
| C16 EURUSD | +0.030 (t 2.3) | 0.029 |
| C15 EURUSD | −0.018 (t −1.6) | 0.030 |
| C17 USDJPY | +0.010 (t 0.8) | 0.047 |
| C18 EURUSD | −0.000 (t 0.0) | 0.016 |
| C18 USDJPY | −0.024 (t −3.6) | 0.022 |

The fixing flows the literature describes show up at mid where the mechanism
is strongest: dollar buying into the Tokyo gotobi fix on USDJPY, and its unwind
afterwards. Each is about 2–3 pips per window, roughly the round-trip cost of
about 1 pip spread plus slippage, so neither survives costs. The London-fix
run-up is weaker than the cost. The post-fix "dollar weakens" leg (C18) goes
the wrong way on USDJPY. Even with its sign reversed (not allowed: no retuning),
it would clear base costs by about 0.002R, inside the noise. Eight tests ran, so
the larger mid t-statistics are also what multiple testing alone would produce
now and then.

Conclusion: the four batches and the re-test, R-01 to R-04, now cover price
patterns, carry, macro releases, multi-day trends and scheduled flows. On EURUSD
and USDJPY at FOREX.com Standard costs, none of them beats costs. Where a real
effect appears (R-04 gotobi), it is about the size of the spread.

## Recommendation: stop rule research on EURUSD and USDJPY (2026-12-02)

**Decision: approved by the owner (arthurcui) on 2026-12-02.** Rule research on
these two pairs at these costs is stopped until one of the restart conditions
below is met.

Stop strategy research with rule-based entries on EURUSD and USDJPY at
FOREX.com Standard account costs. Across R-01 to R-04 and the 2006–2017
re-test, 18 candidates gave 54 development tests. Of the 41 with at least 100
trades, one interval cleared zero, by 0.001R: C09 EURUSD, which was later closed
on its robustness checks. Eight lay wholly below zero. Of the 13 smaller tests,
the only interval above zero rests on 5 trades (C13 EURUSD, 2006–2015).

- **No gross edge.** At weekly holds, spread and slippage cost under 0.01R per
  trade, yet carry, momentum and trend rules still came out near zero. Lower
  costs would not rescue them.
- **The one real effect is spread-sized.** At mid, Tokyo gotobi dollar buying on
  USDJPY is worth +0.053R per window (t 3.2), against 0.043R of spread and
  slippage. Its net is +0.010R [−0.024, +0.045], n=422.
- **More batches buy little.** After 54 tests, a new 95% pass on the same data
  is increasingly likely to be luck.

What would justify a restart, each with a fresh preregistration and data its
candidates have not seen:

- **Lower costs:** a raw-spread account at roughly half today's round-trip cost
  (about 0.5–0.6 pip all-in, an estimate). That is the only change that could
  make the gotobi effect tradeable.
- **More currencies:** history for several more pairs (GBP, AUD, CHF, CAD, NZD,
  for example). That would allow cross-sectional strategies, which two pairs
  cannot support. It means a new data project, not another batch.

What would not justify a restart: new variants of rules already tested, other
lookbacks or exits for failed candidates, or a reversed C18.

Unchanged: the pipeline, the registrations and the batch records stay, and each
batch reproduces from its commit. Both holdouts are still sealed and usable for
any future candidate. The owner write-up is a Claude Doc:
https://claude.ai/artifact/1zyhwbfZ1tMkW1kxNQx6xA

### Post-hoc check: were profits left on the table by the exits? (2026-12-02)

The owner asked whether the batches failed because the exits took too little
profit, rather than because of costs. `tools/research/excursion_check.py` follows
the mid price after every trade that the 18 frozen candidates took on
development data (2018–2023, 18,012 trades), up to each signal's own time exit.
It scores the path twice, once for the chosen side and once for the opposite
side at the same moment. That gives a "random direction" baseline in the same
volatility and hours. It reads development only, ignores costs, and creates no
candidate.

Pooled over all trades, the chosen side did no better than the opposite side:

| Measure (chosen side minus same-time baseline) | Mean | 95% interval |
| --- | ---: | --- |
| Max favourable minus max adverse move | +0.001R | [−0.024, +0.026] |
| P(+1R before −1R) | −0.001 | [−0.006, +0.003] |
| P(+2R before −1R) | +0.000 | [−0.003, +0.004] |
| P(+3R before −1R) | +0.001 | [−0.002, +0.003] |

Per test, three of 36 excursion intervals exclude zero: C09 EURUSD (+0.10R),
C16 USDJPY (+0.07R, the gotobi unwind already seen at mid) and C17 USDJPY
(−0.04R, the wrong way). That is about the number chance alone would produce.
After a signal, price ran in the chosen direction as often, and as far, as
against it. No target, trailing stop or ratchet can turn such entries into
profit. The entries failed, not the exits.

### Desk check: net carry across eight majors (2026-12-02)

Before fetching any more price history, this check asks whether a
cross-sectional carry strategy could plausibly beat broker financing. It uses
policy rates only, with no price data and no backtest. Rates are month-end
values for 2006-01 to 2025-06. USD, EUR (ECB deposit rate) and JPY come from
`macro_calendar.py`. GBP, AUD, NZD, CAD and CHF come from the BIS policy-rate
series (`stats.bis.org/api/v1/data/WS_CBPOL/M.GB+AU+NZ+CA+CH/all`, read
2026-12-02). Where BIS overlaps `macro_calendar.py`, USD agrees except in 4
months with a meeting at month end. BIS reports the ECB main refinancing rate,
so it is shown as a sensitivity: it changes the results by under 0.1 point. Net
carry is the rate differential minus the modeled broker markup: 1.4% a year
base, 2.1% stress, assumed equal on crosses, which is not verified.

| Strategy, each month | Gross %/yr | Net base | Net stress | Months with net > 1% (base) |
| --- | ---: | ---: | ---: | ---: |
| Best single cross (highest-rate vs lowest-rate currency) | 3.91 | +2.51 | +1.81 | 89% |
| Basket: top 3 vs bottom 3 currencies, 2006–2025 | 2.59 | +1.19 | +0.49 | 43% |
| Basket: top 3 vs bottom 3, 2009–2025 only | 2.20 | +0.80 | +0.10 | — |

Income can pay for a concentrated carry trade, mostly NZD/JPY, AUD/JPY, NZD/CHF,
CAD/CHF and GBP/JPY, at about 2.5% a year net. A diversified basket earned under
1% a year net after 2008 (0.1% at stress), and it was negative in 2020–2021.
Income is only half of a carry trade. Exchange-rate moves on these crosses run
about 10–15% a year, and carry trades crash (AUD/JPY lost about 40% in 2008),
so 2.5% of income is a thin cushion. It is not evidence of a profitable strategy.

Reading: the "more pairs" restart condition survives only for a concentrated
version, a few high-yield crosses. That makes it a bet on carry-crash timing,
not a diversified factor. The first fact to establish is FOREX.com's actual
rollover markup on crosses. A markup much above 1.4% closes this direction
without any data fetch.

**Cross markups, checked 2026-12-02.** Source: the FOREX.com Canada
rollover-rates page, read 2026-12-02 at 14:18 ET ("indicative", per 10K base
units). Base-currency prices came from FOREX.com instrument pages the same day.
That Wednesday's figures are the triple roll, so they are divided by 3, and
EUR/USD and USD/JPY reproduce the 2026-11-30 values. The markup is half the
combined long and short charge, as an annual percentage of notional, the same
method that gave the 1.4% base:

| Pair | Markup %/yr | Pair | Markup %/yr |
| --- | ---: | --- | ---: |
| USD/JPY | 1.40 | NZD/CHF | 1.50 |
| GBP/JPY | 1.46 | NZD/JPY | 1.51 |
| CAD/CHF | 1.47 | AUD/NZD | 1.51 |
| AUD/JPY | 1.47 | AUD/CAD | 1.54 |
| AUD/CHF | 1.46 | GBP/CHF | 1.45 |
| EUR/USD | 1.48 | NZD/CAD | 1.58 |

The carry crosses cost 1.46–1.51% a year, about 0.1 point above the 1.4% base
and well inside the 2.1% stress. USD/CAD (0.5% in the raw table) settles T+1,
so 2026-12-02 was not its triple day; it is excluded. This is one day's
snapshot, and past markups are unknown. Values are taken as USD, like the
earlier table; if they are in the account's CAD, every markup, including the
EUR/USD and USD/JPY baseline, scales down by the same factor (about 0.7).

Result: financing does not close the concentrated-carry direction. On the
policy-rate history, the best cross still nets about 2.4% a year at the measured
markup. The diversified basket stays under 1% a year after 2008. The open
question is now price risk: whether exchange-rate moves on the high-yield
crosses ate that income. Only a backtest on their price history can answer
that.

## R-05 plan: concentrated carry across eight currencies (draft, not preregistered)

Written 2026-12-02, before any data for these currencies has been fetched or
looked at. Only policy rates (the desk check above) and today's FOREX.com
rollover table have been seen.

**Question.** Does holding the highest-carry cross earn its income, about 2.4%
a year after the measured 1.5% markup, without exchange-rate moves taking it
back? This was untested here: R-01 to R-04 traded only EURUSD and USDJPY, one
pair at a time.

**Prior.** Low. Published work finds developed-market carry weak after 2008,
the desk check puts the diversified basket under 1% a year, and concentrated
carry crashes (2008, 2015 CHF, 2020). The batch exists to settle the question,
not because a pass is expected.

### Data

1. Add GBPUSD, AUDUSD, NZDUSD, USDCAD and USDCHF to the fetcher and to
   `m1.SCALES` (all 1e-5 points). EURUSD and USDJPY are already supported.
2. Fetch M1 bid/ask for all seven USD pairs, 2005-01-01 to 2025-07-01, from the
   FOREX.com MT5 terminal (`--source mt5`, `--server-tz nyclose`, as for the
   2006–2017 re-test). This must wait until the demo trade ends (Friday
   2026-12-04 14:30 UTC) and needs the owner's go-ahead, because it attaches to
   the terminal. Broker spreads stored as zero (before about 2022-09) are
   modeled with `model_spread.py`, as before. Dukascopy is the fallback for
   gaps only: it throttled the earlier fetch too hard for 20 years of five pairs.
3. Crosses are synthetic, built from the two USD legs: AUD/JPY is long AUDUSD
   plus long USDJPY at equal USD notional. The P&L is exactly that of the
   two-leg trade. Spread is charged as the sum of both legs' spreads, which is
   more conservative than a real cross. At monthly holds this costs about
   2–4 pips against monthly ranges of hundreds of pips.
4. Register the seven pairs as one new dataset: development 2006-01-01 to
   2016-01-01 (120 months), validation 2016-01-01 to 2021-01-01 (60 months),
   holdout 2021-01-01 to 2025-07-01 (54 months, sealed). The end is set by the
   BoJ rates, which are verified through 2025-07-01.

### Rates and financing

- GBP, AUD, NZD, CAD and CHF policy rates, dated by day, from the BIS daily
  series (`WS_CBPOL`, `D.<area>`), added to the macro calendar with
  provenance. USD, EUR (deposit rate) and JPY stay as they are. As now, a rate
  is known from 00:00 UTC on the day after its date.
- Financing per night = −(rate differential − markup), on the cross notional,
  charged once per cross, not per leg. The markup is 1.5% a year base (the
  measured 1.46–1.51%) and 2.1% stress.

### Engine

A small monthly portfolio simulator, `rotation.py`, beside the M1 screener:

- **Rebalance:** first weekday of each month at 08:00 UTC, with the decision on
  rates known then.
- **Fills:** both legs at the next minute open, at ask for buys and bid for
  sells, plus slippage of 0.1 pip base and 0.5 pip stress per leg per side.
- **Holding:** one cross at a time, held to the next rebalance. There is no
  stop; the result is measured on unlevered notional.
- **Metrics:** monthly net return, with the same bootstrap interval as the
  screener, plus annualized return, volatility, Sharpe, maximum drawdown and
  worst month.

It goes into the engine hash, so earlier batches retire again and their commits
reproduce them.

### Candidates (3 tests)

| ID | Rule, rebalanced monthly |
| --- | --- |
| C19 | Hold the cross with the largest policy-rate differential among the 28 crosses of USD, EUR, JPY, GBP, AUD, NZD, CAD and CHF, long the higher-rate currency. |
| C20 | C19, but flat when the chosen cross's 20-day realized volatility is above its median over the prior 252 days (carry crashes come with rising volatility). |
| C21 | C19, but flat when the cross's 63-day return runs against the carry direction (carry with trend). |

The diversified top-3-vs-bottom-3 basket is left out. The desk check already
puts its income under 1% a year after 2008, below what price risk can leave room for.

### Criteria

- **Development pass:** at least 60 monthly holds, a base-cost 95% interval of
  mean monthly net return above zero, and a positive stress-cost mean.
- **Validation (development passes only):** at least 30 holds, with base and
  stress means above zero.
- The holdout stays sealed until a single logged access per frozen finalist.

The 60-hold minimum, instead of the screener's 100 trades, is set here, before
any result, because each hold lasts about a month. C20 and C21 can be flat in
some months, so they may fall short of 60.

### Order of work

1. Owner approves the MT5 fetch, after 2026-12-04 14:30 UTC.
2. Fetcher symbols, scales and spread modeling; fetch, register, quality report.
3. BIS daily rates added to the macro calendar, with tests.
4. `rotation.py`, C19–C21, loop support and tests. Preregister, then commit.
5. Run development; run validation only on passes. Record and commit.

### R-05 build status (2026-12-02): code ready, not preregistered

Steps 3 and 4 of the order of work are built. Preregistration still needs the
data registration, which needs the Friday fetch.

- `policy_rates_bis.py`: change dates for GBP, AUD, NZD, CAD and CHF from the
  BIS daily series (read 2026-12-02), from the last change before 2004 onward.
  The BIS Australian series carries measured overnight-rate noise before 2011
  (7.2498 for a 7.25 target, for example), so AUD values are rounded to the
  nearest 0.05, the RBA's smallest step. A lookup past the BIS retrieval date
  raises.
- `carry.py`: rates for all eight currencies, synthetic two-leg crosses, the
  monthly simulator, metrics, verdicts and C19–C21. Two details beyond the plan:
  - A fill that falls on a market holiday moves to the next open minute, up to
    3 days later. The entry keeps a 5-pip spread guard per leg.
  - A hold counts only if both its entry and its exit fall inside the period, so
    the period's last month is never held into the next period.
- `loop.py`: `--batch R-05` runs the carry simulator with a 400-day warm-up and
  writes a preregistration with candidate hashes, costs, criteria and the rate
  sources. It refuses a registration that lacks any of the seven pairs. The
  engine hash now also covers `carry` and `policy_rates_bis`. As planned, this
  retires the R-01 to R-04 batch records; their commits reproduce them.
- `fetch_history.py` accepts GBPUSD, AUDUSD, NZDUSD, USDCAD and USDCHF via
  `--symbols`, while the default stays EURUSD and USDJPY. `m1.SCALES` is
  deliberately unchanged: the demo trading code uses it to decide which
  symbols it accepts.

Fetch command for after the demo trade ends (owner approval needed):

    python tools/research/fetch_history.py --source mt5 --server-tz nyclose \
        --symbols EURUSD USDJPY GBPUSD AUDUSD NZDUSD USDCAD USDCHF \
        --start 2005-01-01 --end 2025-06-30 --out ../fx-history-carry-mt5

Then: `model_spread.py` for the zero-spread years, then register with
`--start 2006-01-01 --development-end 2016-01-01 --validation-end 2021-01-01
--end 2025-07-01`. Then a quality report, then `--batch R-05 --stage
preregister`. Commit the preregistration, and only then run `--stage
development`.

## R-05 dropped before preregistration (2026-12-08)

**Decision: the owner (arthurcui) dropped R-05 on 2026-12-08.** Nothing was
preregistered, no batch stage ran, no price data for the batch was used, and
both holdouts are still sealed. The reason is the design, not a result: the
batch could not answer its own question, and either outcome would have changed
nothing.

- **It is underpowered.** The desk check puts the best cross at about +2.4% a
  year net, or about 0.2% a month. These crosses move about 10–15% a year, about
  3.5% a month. Over 120 development months, the standard error of the mean
  monthly return is about 0.32%, so the 95% interval is about ±0.6%, three times
  the effect sought. Even if carry pays exactly the desk-check income, the
  expected t is about 0.6, and the interval clears zero about 10% of the time.
  The 2008 crash inside development makes it worse. A fail would teach nothing,
  and a pass would most likely be luck. (A Sharpe of 0.2 needs about 100 years
  of monthly data to reach t = 2.)
- **A pass would not be tradeable.** About 2.4% a year at about 12% volatility
  is a Sharpe near 0.2, with drawdowns like AUD/JPY's ~40% in 2008. Meaningful
  money would need leverage on a strategy known for crashing.
- **It does not extend the stop finding.** R-01 to R-04 and the excursion check
  found no timing or direction edge in rule entries. Carry is a known risk
  premium. Published decades-long studies answer it better than a 10-year
  sample here can.

State left behind, for anyone reopening it:

- The code from the R-05 build (`policy_rates_bis.py`, `carry.py`, `--batch
  R-05` in `loop.py`, the fetcher symbols) stays committed and tested. It still
  sits in the engine hash, so R-01 to R-04 reproduce from their own commits as
  before.
- MT5 M1 history for the seven USD pairs, 2005-01 to 2025-06, is in
  `../fx-history-carry-mt5` (outside the repo). The broker has no bars at all
  for USDCAD 2015, NZDUSD 2020-01 to 2020-11 (the one-bar 2020-12 file was
  removed), EURUSD 2021, and USDJPY, AUDUSD and USDCHF 2025-01 to 2025-06. The
  manifest lists those months with zero rows. A
  Dukascopy gap fill was stopped part-way: day files are cached under
  `.cache/dukascopy/` (311 NZDUSD, 298 USDCAD), and no Dukascopy month was
  written. The data was never registered.
- A dry run of spread modeling and the quality report on a scratch copy worked
  for the five new pairs. Nothing from it was kept in the repo.

The restart conditions in the stop recommendation are unchanged. Lower costs
(a raw-spread account at about 0.5–0.6 pip all-in) remain the one change that
could make the only effect found, USDJPY gotobi, worth testing again.

## Desk check: can a raw-spread account meet the cost restart condition? (2026-12-08)

This checks the "lower costs" restart condition against published pricing. It
needs no new data and creates no candidate.

**The effect in pips.** The C15 USDJPY trades on R-04 development data (2018–2023,
n = 422) were replayed at mid from entry to the window end, ignoring stops (a
scratch diagnostic, development only, like `mid_drift_r04.py`). Mean +2.30 pips
per window, standard deviation 16.2, standard error 0.79, t 2.9. The FOREX.com
Standard spread at those minutes averaged 1.23 pips (mostly modeled hourly
medians). With the base 0.1-pip slippage per side, today's round trip costs
about 1.43 pips, which leaves +0.87 pips (t 1.1). For the net to reach t 2 even
in sample, the all-in round trip must be at most about 0.7 pips. The 0.5–0.6
pip condition sits just below that. The +2.30 is the best of eight mid tests,
so the true effect is probably smaller.

**Published pricing, read 2026-12-08.** Commission is converted to pips at
USD/JPY 159.55, where one pip is 0.63 basis points:

| Account (Canada) | Commission, round trip | In pips | Spread | All-in with 0.2 slip |
| --- | --- | ---: | --- | ---: |
| FOREX.com Standard (today) | none | 0 | 1.23 measured | ~1.4 |
| FOREX.com RAW Pricing | $7 per $100k USD per side | 2.23 | 0.1 typical | ~2.5 |
| OANDA Canada core | USD 0.70 per 10k units per leg (CAD 1.00 for CAD accounts) | 2.23 | from 0.0, no typical | ~2.4+ |
| IBKR Canada, IDEALPRO | 0.20 bp per side, USD 2 minimum per order | 0.64 (0.71 if 12% sales tax applies) | 0.1–0.3, assumed | ~0.9–1.2 |

Sources:
- FOREX.com: the Canadian RAW Pricing FAQ ($14 round trip on 100,000 USD/JPY)
  and the trade-prices page. On that page RAW USD/JPY is typical 0.1, as low as
  0.0, for the month ending 2026-05-31.
- OANDA: the Canadian core-pricing FAQ, which needs a CAD 10,000 balance.
- IBKR: the Canadian spot-currency commission page, which says GST and PST
  apply where applicable.

The IDEALPRO spread in the Tokyo morning is an assumption; it is not measured
here.

Findings:

- **FOREX.com RAW and OANDA core cost more than Standard for USDJPY.** A $14 round
  trip per $100k is 2.2 pips at today's yen. That is more than the whole
  Standard spread, so these accounts suit EURUSD-heavy trading, not this effect.
- **IBKR is the only cheaper venue, at about 0.9–1.2 pips all-in.** That is
  about 0.3–0.5 pip better than today, not half. The gotobi net would be about
  +1.1 to +1.4 pips per window (t about 1.4–1.7 in sample, before any
  multiple-testing discount). The $2 minimum binds below $100k per order. At
  $25k, the IDEALPRO minimum size, the commission alone is 2.6 pips round trip.
- **The value is small even if it held.** About 70 windows a year at +1.25 pips
  is about 90 pips a year. That is about $550 a year per $100k notional, against
  a standard deviation of about 135 pips a year.

**Result: the cost restart condition is not met.** No account open to a
Canadian client reaches 0.5–0.6 pip all-in on USDJPY at retail size, and the
best one (IBKR) does not lift the gotobi net to significance even in sample.
The stop recommendation stands. The R-04 validation and holdout periods are still
unseen by C15 and C16. If costs fall later, they remain usable for one
preregistered re-test.

## Status: research closed (2026-12-08)

**The owner (arthurcui) closed rule research on 2026-12-08.** Neither restart
condition can be met with the accounts and data available: R-05 (more pairs)
was dropped before preregistration, and no Canadian account meets the cost
condition. The owner write-up has been updated to match:
https://claude.ai/artifact/1zyhwbfZ1tMkW1kxNQx6xA

Kept as they are: the pipeline, the registrations, every batch record and the
R-05 code, each reproducible from its commit. The seven-pair MT5 history in
`../fx-history-carry-mt5` stays as an unregistered archive. The partial
Dukascopy gap-fill cache was deleted. Both holdouts are still sealed. A future
restart still needs a fresh preregistration and data its candidates have not
seen.

**Follow-up (2026-12-09).** A desk check of self-run futures trend-following,
as a possible replacement direction, is in
[futures-trend-desk-check.md](futures-trend-desk-check.md). Nothing was bought
or built; it ends in decision gates for the owner.

**Follow-up (2026-12-09, later).** The owner trades only EUR/USD, USD/JPY and
gold, so the futures desk check is out of scope. A gold desk check is in
[gold-desk-check.md](gold-desk-check.md): one session-split hypothesis is worth
a preregistered test; nothing was fetched or registered.

## R-06 plan: gold session split (written 2026-12-10, before any gold data was fetched)

**Why it is allowed after the close.** Rule research on EURUSD and USDJPY stays
closed. The owner trades only EUR/USD, USD/JPY and gold, and on 2026-12-10
approved one preregistered test on gold, which no batch has ever seen. The
[gold desk check](gold-desk-check.md) found one effect large enough against
gold's costs: a session split, in which gold falls in New York day hours and
rises overnight.

**Candidates.** Both are frozen in `candidates.py`. The batch has two tests: two
candidates on one symbol.

| Id | Side | Window (New York time, every weekday) | Stop |
| --- | --- | --- | --- |
| C22 | sell XAUUSD | 08:20 to 13:30 (COMEX day session) | 1.0 D1 ATR |
| C23 | buy XAUUSD | 19:00 the evening before to 08:15 | 1.0 D1 ATR |

- **Source of the windows.** Both come from the published 1985–2012 finding
  (Blose and Gondhalekar 2014): COMEX day returns negative, overnight returns
  positive. They were not chosen from any data.
- **No swap.** Each window opens after and closes before the 17:00 New York
  rollover, so no swap is paid. A test checks this.
- **No tuning.** No parameter was chosen by looking at gold prices, and none
  will be changed after a result.

**Data and periods.**
- **Data:** Dukascopy M1 bid/ask quotes for XAUUSD, fetched from 2007-10-01 so
  that the 60-day warm-up is covered.
- **Development:** 2008-01-01 to 2017-12-31.
- **Validation:** 2018-01-01 to 2021-12-31.
- **Holdout:** 2022-01-01 to 2025-12-31, sealed.
- **2026 is excluded from the registration.** 2026 market commentary (StoneX,
  World Gold Council) suggested the idea, so 2026 data cannot count as evidence
  for it.

**Costs.**
- **Base:** the vendor spread (Dukascopy, about $0.36–0.46 a sample day) plus
  $0.10/oz slippage a side.
- **Stress:** the vendor spread plus $0.35/oz a side. That is about FOREX.com
  Canada's gold spread seen in a thin hour ($0.90–1.13 on 2026-12-10).
- **Entry guards:** entries are skipped while the spread is above $2.00, or
  when price has already moved $2.00 against the signal within the 10-minute
  entry window.
- **Swap:** not charged, because no window crosses the rollover.

**Criteria.** The standard loop rules, unchanged:
- **Development:** at least 100 trades, base mean net R 95% bootstrap interval
  above 0, and stress mean above 0.
- **Validation:** looked at once, and only for development passes. It needs at
  least 30 trades, with base and stress means above 0.
- **Holdout:** not opened by this batch.
- **If neither candidate passes, gold closes the same way FX did.**

**Engine change.** Adding XAUUSD changes `m1.py`, `screener.py`, `candidates.py`
and `loop.py`, so the engine hash changes. R-01 to R-04 are retired as usual;
their commits still reproduce them. The C15–C18 rule sources are unchanged.

## Project closed as failed (2026-12-14)

**The owner (arthurcui) marked the project as failed on 2026-12-14 and will start
over.**

- **EUR/USD and USD/JPY:** no rule-based strategy cleared costs in R-01 to R-04 or
  the 2006–2017 re-test (54 development tests). Rule research was closed on
  2026-12-08.
- **Gold (R-06):** abandoned. It was never registered, preregistered or run. The
  XAUUSD download had reached early 2013 and was stopped. The C22 and C23 code
  stays as written in 237d0be.
- **Demo:** paused since 2026-12-08 with the account flat. No further run is
  authorized.
- **Kept as a record:** the code, docs, registrations and batch records, each
  reproducible from its commit. Both holdouts were never opened.

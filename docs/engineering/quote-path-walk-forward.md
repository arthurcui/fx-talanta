# Quote-path features: completed walk-forward comparison

Added 15-minute signed path efficiency and reversal frequency, then ran the
predeclared comparison against the existing 19 features. **Neither arm qualified
in any of the seven forward blocks for either pair. All effective policies remain
WAIT.** The added block slightly reduces aggregate forecast error, but both models
still lose to a zero-movement forecast overall. No trading edge is established.

The experiment is isolated on `codex/data-driven-discovery`. Trading, broker
connections, product code and previews were not changed. PRs #65 and #66 remain
unmerged. All horizons, quote gates and risk limits are preserved.

## Actual forward results

The seven nonoverlapping five-weekday evaluation blocks span July 20–September 4,
2026. Every block fits on the previous 30 nominal weekdays and selects/calibrates
on the following ten, before its five forward days. All dates were already exposed
development history; this is not an untouched holdout.

| Pair / feature arm | Forward forecast error versus zero movement | Diagnostic selected / resolved | Mean net pips per resolved opportunity | Mean stressed net pips | Qualified blocks |
| --- | ---: | ---: | ---: | ---: | ---: |
| EUR/USD · current 19 | 2.82% worse | 61 / 61 | −3.03 | −4.51 | 0 / 7 |
| EUR/USD · current 19 + path 2 | 2.35% worse | 51 / 51 | −2.36 | −3.84 | 0 / 7 |
| USD/JPY · current 19 | 0.82% worse | 53 / 52 | −4.45 | −6.89 | 0 / 7 |
| USD/JPY · current 19 + path 2 | 0.77% worse | 55 / 54 | −4.81 | −7.24 | 0 / 7 |

Forecast error is volatility-normalised gross-return mean squared error over all
matched forward inputs with known outcomes. Diagnostic opportunities are the
selected model's signals measured despite failed selection, never permission to
trade. The **effective** result for every arm is zero entries and WAIT. Zero return
from abstaining is not a profitable strategy or a passed acceptance gate.

The two USD/JPY missing arm-observations refer to the same scheduled exit; each
arm retains it as unresolved. Mean returns describe only resolved outcomes, and
the missing outcome still fails completeness. Neither dropping it nor inserting
a zero is allowed.

Diagnostic net sums are EUR/USD −185.00 versus −120.20 pips and USD/JPY
−231.392270 versus −259.473212 pips. These are separate-symbol endpoint return sums,
not account P&L or joint portfolio returns. They must not be directly compared with
the previous frozen-model experiment's totals: this experiment evaluates 35 days,
uses rolling fits and applies the shared path-coverage condition.

## Did the additional information help?

The paired comparison uses exactly the same forecast targets in both arms:
1,394 resolved EUR/USD and 1,846 resolved USD/JPY forward targets. The path arm has
lower error in four of seven blocks for each pair.

| Pair | MSE change: path minus current | Descriptive 95% whole-block resampling interval |
| --- | ---: | ---: |
| EUR/USD | −0.006060 | −0.017002 to +0.000853 |
| USD/JPY | −0.001091 | −0.003713 to +0.001250 |

Both intervals include zero. They are descriptive paired resamples of only seven
already exposed blocks, not proof of statistical independence or qualification.
The small aggregate reductions do not demonstrate a reliable economic benefit:
USD/JPY's diagnostic return worsens, and neither arm beats zero forecasting overall.

Both arms choose their penalty using earlier selection data. EUR/USD's sixth block
selects penalty 0.1 for the baseline and 1.0 for the path arm; every other selected
model uses 1.0. Consequently, this compares the full declared feature-and-selection
procedures. The sixth-block difference is not a fixed-coefficient causal effect of
the two features alone. No forward outcome selected the penalty.

Failure is not solely the minimum-count gate. Across 42 candidate/fold evaluations
per pair, 41 EUR/USD and 36 USD/JPY candidates have nonpositive or absent stressed
mean net return; 36 and 39 fail to beat zero forecast error on selection. Sample
count and completeness also reject some candidates. These overlapping reasons
must not be added as mutually exclusive failure counts.

## What was implemented

The two features are computed from all quotes inside the causal interval
`[decision − 250 ms − 15 minutes, decision − 250 ms)`, ordered by timestamp then
source sequence. A quote exactly at the right boundary belongs to the next window.

- **Signed path efficiency:** last minus first mid-price, divided by the sum of
  absolute adjacent mid-price changes. Its range is −1 to +1.
- **Reversal frequency:** reversals between consecutive nonzero mid-price-change
  signs, divided by the number of eligible adjacent sign pairs. Its range is 0 to 1.
  Zero changes do not erase the previous nonzero sign.

These are quote-path measures, not traded volume, aggressor order flow or an
inference about institutional positions. Integer arithmetic at the pinned source
precision prevents floating-point equality from inventing price reversals.

A window needs all 15 shifted minute buckets, no internal/edge gap over 60 seconds
and at least two nonzero price changes. Missing inputs are never filled. Both arms
use the intersection of valid path windows and the original eligibility rules;
this additionally excludes **19 EUR/USD and 13 USD/JPY forward boundaries**. The
matched totals are 1,402 and 1,853; eight and seven respectively have unknown future
outcomes, which remain visible. Shared coverage controls the comparison rather
than letting one arm benefit from different observations.

The raw extraction reads exactly the original **4,352,449 EUR/USD and 6,403,768
USD/JPY ticks**, inside the previously exposed May 25–September 4 training slice.
It does not acquire data or open the reserved validation/holdout periods.

## Frozen protocol and authority

The [plan](../evidence/data-driven-path-plan-20261119.json) was saved before
extraction or fitting. There are 84 fits total: two feature arms × three penalties
× seven folds × two symbols. No parameter search or rerun followed the result.

- Gross movement remains the target; horizons are **60 minutes for EUR/USD** and
  **30 minutes for USD/JPY**. The original 15-minute decision cadence, 120-minute
  history, rollover exclusions, three-pip spread cap, two-second quote ceiling,
  250 ms modeled availability and nonoverlap/exit rules remain unchanged.
- Each arm fits only earlier data, with fit-only standardisation and clipping.
  The declared objective is average squared normalised gross-return error plus
  `lambda × sum(nonintercept weights²)`, with lambda 0.01/0.1/1. The matrix penalty
  is therefore `sample_count × lambda`; this is not the old unnormalised penalty.
- Targets crossing a partition boundary are purged by actual timestamps and the
  complete horizon plus 60-second exit allowance. Nominal weekdays are not a
  provider-qualified holiday calendar.
- Costs remain current entry half-spread plus fitting-only q90 exit half-spread
  and the unchanged USD 4 commission / USD 2 slippage per lot per side. Prospective
  USD/JPY conversion uses the current rate; realised outcomes use the original
  endpoint accounting. No future quote enters admission.
- Selection requires positive base and stressed net means, at least 30 resolved
  opportunities, zero unresolved selected outcomes, and gross error below zero
  forecasting. Among qualifying configurations, the lowest selection MSE wins;
  ties prefer stronger regularisation. With no qualifier, WAIT is frozen and the
  lowest-MSE model is retained only for the labelled diagnostic.
- Every selected policy was written durably before forward performance was
  evaluated. Later outcomes cannot override WAIT. Model parameters are inspectable
  in the [frozen policy bundle](../evidence/data-driven-path-policies-20261119.json).
- Risk remains **0.10% per trade and aggregate, 1% daily loss, 5% drawdown, one
  position and two-second quotes**. This opportunity screen does not implement or
  bypass protective exits, risk sizing, margin or portfolio admission.

## Checks and retained evidence

- **34 methodology tests passed**, including the existing 27 checks and seven
  tests for path direction/reversals, zero changes, timestamp ties, future-cutoff
  rejection, missing windows, rolling boundaries, mean-loss regularisation and
  selection-frozen WAIT. Ruff checks/formatting passed.
- [Independent raw verification](../evidence/data-driven-path-raw-verification-20261119.json)
  checks **all 19,776 extracted windows** against the original SQLite ticks with
  a different single-pass bucket algorithm and exact Decimal price conversion.
  It validates all 13,082 valid windows and all 6,694 rejected windows, with both
  source hashes unchanged. The containers had no network and read-only data mounts.
- [Independent walk-forward verification](../evidence/data-driven-path-walk-verification-20261119.json)
  recomputes **6,510 forward decisions and 12,834 chosen-policy calibration
  decisions**, costs, admission, gross forecast errors and **218 resolved plus
  two missing arm-outcomes**. It verifies every frozen policy hash, paired input
  population and WAIT gate. Original 19-feature construction is shared and is not
  newly claimed independently qualified.
- The [full comparison](../evidence/data-driven-path-comparison-20261119.json)
  retains all 84 selection evaluations, fold windows, exclusions, independent
  pair results and uncertainty calculations. The [extraction receipt](../evidence/data-driven-path-extraction-20261119.json)
  retains source, program and feature-file fingerprints.
- All 16 protected original input/model/result/plan/program and new feature files
  checked by the runner were unchanged. Original studies and failed-run evidence
  remain intact; all new outputs have separate locations.

The result is **no demonstrated edge from this feature block**. Keep the rejected
models and WAIT outcomes. Do not promote them or tune away the losing week/session.
Calendar/news context, calibrated broker costs, independent evaluation and joint
portfolio/risk-engine qualification remain open. No PAPER/LIVE or profit claim
follows from this completed research comparison.

## Reproduction

Use the existing offline NumPy environment and fresh output destinations. The
original training indexes can be mounted read-only into a network-disabled
container for extraction and raw verification.

```powershell
$env:PYTHONPATH = "$PWD/src;$PWD"
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
python -m tools.research.extract_quote_path --history <read-only-history> `
  --plan docs/evidence/data-driven-path-plan-20261119.json --output <new-features>
python -m tools.research.quote_path_walk_forward --base <retained-discovery> `
  --path-input <new-features> `
  --original-plan docs/evidence/data-driven-discovery-plan-20261119.json `
  --plan docs/evidence/data-driven-path-plan-20261119.json --output <new-comparison>
python -m tools.research.verify_quote_path_raw --history <read-only-history> `
  --features <new-features> --plan docs/evidence/data-driven-path-plan-20261119.json `
  --output <new-raw-verification.json>
python -m tools.research.verify_quote_path_walk --base <retained-discovery> `
  --features <new-features> --comparison <new-comparison> `
  --original-plan docs/evidence/data-driven-discovery-plan-20261119.json `
  --output <new-walk-verification.json>
```

# Why the corrected forecasts still lose

**The remaining problem is directional prediction, not invalid cost accounting.**
The repaired policies both lose before costs on their later selected opportunities.
Their gross forecasts fail to beat a zero-movement forecast in every one of the
six weeks after fitting, for each pair. The effective policies correctly remain
WAIT. This does not establish that FX cannot be predicted; it rejects these frozen
models on this development history.

This investigation preserves the [completed comparison](movement-cost-comparison.md),
all original observations and the unchanged risk contract. It does not fit a new
trading model, change a policy, open new dates, deploy a preview or contact a broker.
PRs #65 and #66 remain unmerged; trading remains disabled.

## Costs no longer explain the forecast optimism

August 17–September 4, 2026; mean pips per selected, nonoverlapping fixed-horizon
opportunity. These are endpoint returns, not sized account P&L or a stop/target
backtest. EUR/USD has 44 resolved observations; USD/JPY has 34.

| Component | EUR/USD | USD/JPY |
| --- | ---: | ---: |
| Forecast favourable movement | +2.533 | +3.842 |
| Actual signed mid-price movement | **−0.459** | **−4.072** |
| Estimated total costs | 1.573 | 2.448 |
| Actual recorded spread deduction | 0.245 | 0.449 |
| Actual scenario commission/slippage | 1.200 | 1.888 |
| Actual total scenario cost | 1.445 | 2.336 |
| Forecast net return | +0.960 | +1.394 |
| Actual net return | **−1.905** | **−6.408** |

Movement overprediction is 2.992 pips for EUR/USD and 7.914 for USD/JPY. Cost
estimates are, on average, 0.127 and 0.112 pips **above** realised scenario costs.
These components reconcile the forecast errors. Removing commission/slippage
would still leave mean returns of −0.705 and −4.521 pips after the source spread.
Even zero costs would not rescue these selected samples.

Costs remain an uncalibrated research scenario. That uncertainty matters for future
qualification, but it does not explain why both selected gross means are negative.

## Why the cost repair made USD/JPY worse

An admission change also changes which subsequent opportunities are available
under the unchanged one-at-a-time interval rule. It is not simply a subset filter.

| Later USD/JPY observations | Count | Net pips summed |
| --- | ---: | ---: |
| Present in both policies | 21 | −105.569518 |
| Removed from the original | 34 | −0.247318 |
| Added by the corrected policy | 13 | −112.314342 |

The exact deterioration is added minus removed: **−112.067024 pips**, taking the
original −105.816836 to corrected −217.883860. Twelve added opportunities were
previously blocked by an occupied interval; one previously failed the original
cost/score gate. Of the 34 removed, 29 fail the corrected cost gate and five are
blocked by a different corrected interval. There is no extra entry permission.

The replacement opportunities predicted +3.514 pips gross and realised −6.235 on
average. Removing an invalid cost forecast was necessary; it could not make these
directional forecasts reliable. Reverting to the invalid formulation is not a fix.

EUR/USD's smaller apparent improvement is similarly fragile: 43 common
observations total −101.90 pips, five removed total +4.20, and one replacement
returns +18.10. Its +13.90-pip improvement is not evidence of a stable new edge.

## Directional information does not generalise

The repair intentionally preserved the original gross movement forecast. The
following uses **all eligible known outcomes**, not only selected opportunities.
Forward horizons overlap, so these counts are not independent samples.

| Period | EUR/USD correlation | EUR/USD error versus zero forecast | USD/JPY correlation | USD/JPY error versus zero forecast |
| --- | ---: | ---: | ---: | ---: |
| Fitting | +0.119 | 1.59% lower | +0.122 | 1.89% lower |
| Selection | −0.109 | **5.32% higher** | −0.078 | **2.30% higher** |
| Later development | +0.010 | **1.83% higher** | +0.018 | **1.18% higher** |

Error is mean squared error of volatility-normalised gross movement. A frozen
fitting-period mean forecast also beats the model in both subsequent partitions.
All twelve pair/week comparisons after fitting have worse error than zero. This
is descriptive evidence of weak generalisation, not a formal significance test or
proof that rolling refitting will cure it.

The later calibration slopes are only 0.084 (EUR/USD) and 0.154 (USD/JPY), versus
approximately 1 in sample. Selection slopes are negative for both. Thus a raw
positive forecast is not a calibrated estimate of a trade's expected reward.
These slopes were computed for diagnosis; they were not fitted back into a policy.

The corrected gate also favours larger historical volatility scales. USD/JPY's
selected later scale averages 20.44 pips versus 9.22 across all eligible boundaries;
EUR/USD's averages 9.57 versus 7.08. The gate multiplies the normalised forecast by
that scale before comparing with costs. Larger potential movement can clear the
cost threshold without providing more reliable direction. This is a measured
selection effect, not a claim that volatile markets inherently lose money.

## Session and score filters do not supply a defensible rescue

- Every traded EUR/USD later session bucket has negative mean net return. Its
  seven later long observations are positive, but its nine selection-period longs
  are negative. Switching to long-only now would use the known outcome to select
  the rule.
- USD/JPY's later London-only and New-York-only means are positive on just three
  and six observations. Both corresponding selection-period means are negative.
  Tokyo loses in both partitions. Overlap losses are substantial, but deleting
  losing sessions after inspection is not forward evidence of an edge.
- The strongest forecast bucket, defined by the fitting-period 90th percentile
  of absolute normalised predictions, loses in both subsequent partitions for
  both pairs. Later means are −3.84 pips (27 EUR/USD observations) and −2.30 pips
  (11 USD/JPY observations). There is no demonstrated monotonic confidence ranking
  to justify simply raising the entry score.
- USD/JPY wins 16/34 later observations, but its average win is +6.76 pips and
  average loss −18.11. Directional hit rate alone cannot establish profitability.
- Removing each pair's worst later day still leaves −60.30 pips for EUR/USD and
  −124.53 for USD/JPY. These exclusions are explanatory only, not new results.

Sessions already exist in the 19-feature model, along with three return/session
interactions. Adding the same labels again is not new information. Macro/news
event labels are absent; this investigation cannot attribute the losses to a
particular release, central bank, liquidity provider or broker execution event.

## Recommended revision: test new quote-path information under walk-forward learning

The next experiment should ask **whether new causal information improves forward
directional predictions**, before attempting another profitable-looking rule set.
I recommend one bounded feature-ablation study, not a larger unrestricted search.

The existing model reduces millions of quotes to a small set of minute returns,
range positions, volatility, quote-count ratios and time/session features. It does
not encode the sequence of directional quote changes within those minutes. A
specific next information block is:

1. **15-minute signed path efficiency:** net mid-price change divided by the sum
   of absolute consecutive mid-price changes in the same trailing window.
2. **15-minute reversal share:** direction reversals between consecutive nonzero
   mid-price changes divided by the number of eligible adjacent changes.

These distinguish a persistent move from a back-and-forth path with similar
endpoint return. They are **quote-path measurements**, not traded volume,
aggressor order flow or knowledge of institutional positions. Their predictive
value is unproven; test the two-feature block against the existing 19-feature
baseline under exactly the same evaluation protocol. Keep existing session inputs.

Proposed bounded protocol, **not implemented or run by this investigation**:

- Separate EUR/USD and USD/JPY; retain 60- and 30-minute horizons, all original
  freshness/spread/entry/risk constraints, explicit nonnegative costs and WAIT.
- Process only quotes available before the decision cutoff, with the existing
  250 ms availability assumption and stable sequence ordering. Missing/invalid
  windows remain missing; do not forward-fill across gaps or invent trade volume.
- Use 30 chronological sessions for fitting, the next ten for calibration/selection,
  and the next five for forward evaluation. Advance five sessions at a time. On
  the current 75-day development slice this gives seven outer blocks after the
  first 40 sessions. Purge targets crossing every split by actual timestamps and
  the full holding/exit allowance; irregular eligible rows are not equal time steps.
- Compare the existing 19 features against the same features plus the two-path
  block. Use a small declared ridge grid, e.g. average-loss penalties 0.01/0.1/1,
  with preprocessing, costs and all selections learned exclusively before the
  outer block. That is six configurations per pair per fold, not an unlimited
  search. Specify the normalised objective; these values are not interchangeable
  with the original unnormalised ridge penalty of 1.
- Preserve zero-movement and WAIT controls. A configuration must improve held-out
  gross forecast error and satisfy the unchanged positive-net, stressed-net,
  minimum-30-resolved and zero-missing selection gates. Insufficient samples or no
  qualifying candidate means WAIT for that block; do not lengthen a failed window
  after seeing its result. Freeze each block's policy before reading its outcomes.
- Report every fold and both feature arms, including failures and concentration.
  Evaluate uncertainty in blocks of days/weeks, not millions of nominally
  independent ticks. Do not choose a winning session or reverse a signal using
  the known later outcomes.

This separates a better evaluation procedure from an actual information gain:
the rolling 19-feature arm controls for retraining/regularisation, while the added
block tests the new information. It may still produce WAIT everywhere. If it does,
stop mining thresholds on these dates; expand independently reserved history and
point-in-time contextual inputs before spending on larger models.

Any positive development result would still need a protocol-frozen independent
period and replay through the unchanged risk engine with protective exits, costs,
drawdown and joint EUR/USD–USD/JPY exposure. It is not permission for PAPER or LIVE.
All dates already inspected remain development data.

Chronological evaluation and the danger of reusing test outcomes for model
selection are documented in [scikit-learn's cross-validation guide](https://scikit-learn.org/stable/modules/cross_validation.html#cross-validation-of-time-series-data).
Ridge regularisation reduces coefficient flexibility; it does not create missing
predictive information ([linear-model documentation](https://scikit-learn.org/stable/modules/linear_model.html#ridge-regression-and-classification)).

## Evidence and reproduction

- [Full diagnosis](../evidence/data-driven-corrected-diagnosis-20261119.json)
  retains the selection changes, all periods, sessions, directions, weekly
  forecast errors, fitting-defined score buckets and feature contributions.
- [Independent arithmetic verification](../evidence/data-driven-corrected-verification-20261119.json)
  recomputes 410 resolved component observations and 2,874 scalar forecasts,
  reconciles period means, forecast errors, session/direction totals and admission
  deltas. It uses the fingerprinted minute extracts and original feature bundle;
  raw tick extraction and feature construction are shared. Earlier raw-tick
  verification remains in the [comparison report](movement-cost-comparison.md).
- All 27 protected original input/model/result/program files remained unchanged.
  The first diagnostic output is retained privately; the final pass adds attribution
  of changed intervals and volatility scales without changing any model or result.
- The unchanged risk contract is 0.10% per trade and aggregate, 1% daily loss,
  5% drawdown, one position and two-second quotes. No model fitting, broker action,
  new campaign, deployment or PR merge occurred.

```powershell
$env:PYTHONPATH = "$PWD/src;$PWD"
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
python -m tools.research.diagnose_corrected_models `
  --base <retained-discovery-directory> --comparison <retained-comparison-directory> `
  --plan docs/evidence/data-driven-discovery-plan-20261119.json `
  --output <new-diagnosis-directory>
python -m tools.research.verify_corrected_diagnosis `
  --base <retained-discovery-directory> --comparison <retained-comparison-directory> `
  --diagnosis <new-diagnosis-directory>
```

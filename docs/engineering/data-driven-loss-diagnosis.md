# Why the learned entry policies lost

The first experiment produced two rejected diagnostic policies, both ridge
regressions. The frozen EUR/USD policy lacked a directional edge in its later
period. USD/JPY's small favourable gross move could not cover costs. A separate
modelling defect exaggerated predicted profitability, particularly for USD/JPY:
unconstrained regressions could imply negative trading costs.

This investigation uses the existing frozen models and exposed history only.
No new model was fitted, candidate reselected, holdout opened, strategy replay
run, risk setting changed, preview deployed, broker contacted or campaign started.
The original experiment and its rejected verdicts remain unchanged. PRs #65 and
#66 remain unmerged; trading stays disabled.

## The loss arithmetic

Later-period observations are August 17–September 4, 2026. Figures below are
mean pips per selected, nonoverlapping fixed-horizon observation, not account
returns or risk-managed trade results.

| Component | EUR/USD: 48 observations | USD/JPY: 55 observations |
| --- | ---: | ---: |
| Signed mid-price movement, before costs | −0.58646 | +0.36727 |
| Recorded bid/ask spread deduction | −0.24896 | −0.40364 |
| Assumed commission and slippage | −1.20000 | −1.88758 |
| Net result | **−2.03542** | **−1.92394** |

EUR/USD loses even with zero costs. USD/JPY is slightly negative after the recorded
spread alone (−0.03636 pips); removing the assumed fees would not establish an edge
on this sample. Costs are still an uncalibrated scenario, not verified broker
execution prices. The decomposition reconciles to the independently verified
original returns.

USD/JPY won 28 of 55 observations, but its average win was 10.54 pips and its
average loss −14.85 pips. EUR/USD won 17 of 48, with average win 5.57 and average
loss −6.21 pips. These are outcomes of the fixed horizon, not stop/target rules.

## A concrete defect in the model formulation

The initial learner fitted long and short **net** outcomes separately without
enforcing their accounting relationship. At a shared entry/exit interval:

```text
long net  = gross mid-price movement − costs
short net = −gross mid-price movement − costs
implied costs = −(predicted long net + predicted short net) / 2
```

The actual spreads and the specified commission/slippage are nonnegative. The
unconstrained regression does not preserve that property. A learned average cost
can become negative, and both directions can then appear profitable at the same
time. This is a modelling-design defect, not evidence of an arbitrage or rebate.

| Diagnostic, selected later observations | EUR/USD | USD/JPY |
| --- | ---: | ---: |
| Mean predicted net return | +1.08640 | +4.55953 |
| Mean realised net return | −2.03542 | −1.92394 |
| Mean implied predicted cost | +1.31499 | **−1.98755** |
| Mean actual scenario cost | +1.44896 | +2.29122 |
| Observations with negative implied cost | 2 / 48 | **28 / 55** |
| Observations predicting both sides positive | 0 / 48 | **18 / 55** |

The forecast error decomposes exactly. EUR/USD overpredicted net return by 3.12181
pips: 2.98785 from directional forecast error and 0.13396 from cost underestimation.
USD/JPY overpredicted by 6.48347 pips: 2.20471 from directional forecast error and
4.27876 from cost underestimation. This is an accounting decomposition of forecast
error, not proof that each component caused a corresponding realised loss.

In particular, USD/JPY's 28 negative-cost observations together returned +0.32654
pips; its other 27 returned −106.14338 pips. EUR/USD's other 46 observations still
returned −82.90 pips. Simply deleting the invalid-cost observations retrospectively
does not rescue either policy. Repairing this defect is necessary for valid
admission decisions, but does not create a directional edge.

## Generalisation and selection also failed

On all eligible observations with known outcomes, correlations between predicted
and realised volatility-normalised gross movement were:

| Period | EUR/USD | USD/JPY |
| --- | ---: | ---: |
| Fitting, in sample | +0.1185 | +0.1223 |
| Selection | −0.1089 | −0.0783 |
| Later development | +0.0103 | +0.0180 |

Later gross-prediction mean squared error was 1.83% worse than predicting zero
movement for EUR/USD, and 1.18% worse for USD/JPY. These descriptive diagnostics
do not show stable predictive skill; no claim of statistical significance is made.
Small fitting correlations are not economic validation. USD/JPY's later selected
highest-score third predicted +11.64 pips net and realised −2.83 pips on 18
observations. A larger positive score was not reliable confidence.

USD/JPY's log-volatility feature shifted by +0.92 fitting standard deviations in
selection and +0.62 in the later period; EUR/USD shifted by approximately −0.31
and −0.33. This is evidence of changed feature distributions, not proof of the
economic cause of the change. The record lacks point-in-time macro/news labels,
so the investigation does not attribute losses to a central bank or news event.

All 24 searched configurations with resolved selection observations had negative
mean net returns. The original algorithm retained the best eligible one per pair
for a labelled diagnostic later check; it did not approve them for trading. The
product-facing policy should make **no qualifying candidate / WAIT** the outcome
when every model fails. A diagnostic best-of-losers record must not look like a
recommended strategy.

## Concentration does not justify a hindsight filter

EUR/USD lost 97.70 pips in total; removing its worst day would still leave −74.20.
USD/JPY lost 105.816836 pips; removing September 2 would still leave −37.949262.
Those exclusions are explanatory only, not revised strategy results.

EUR/USD's selected session buckets were all negative, with very small samples in
some buckets. USD/JPY's London/New York overlap contributed −134.77 pips across
20 observations, partly offset elsewhere. Its London-only bucket had only five
observations. That does not support switching off the overlap or declaring
London-only profitable. Sessions remain features to evaluate prospectively; their
boundaries must not be optimised around these known losses.

## Recommended next revision: separate prediction from costs and abstain

The first revision should correct the economic formulation, retaining the same
pairs, causal features, model family, selected horizons and every risk limit:

1. **Predict signed gross movement once.** Derive long and short gross forecasts
   as opposites. Do not let independent unconstrained net models invent a subsidy.
2. **Subtract an explicit, nonnegative prospective cost estimate.** Use the current
   entry spread, unchanged commission/slippage assumptions and an exit-spread
   allowance estimated from fitting data only. Keep the unknown future exit spread
   distinct from what is known now. USD/JPY's prospective pip conversion uses the
   current rate; evaluation uses realised costs. Never feed the future spread/rate
   into the decision. Missing or unqualified cost inputs remain visible limitations.
3. **Require forward calibration and permit no candidate.** A positive raw score
   is insufficient. Preserve the existing positive-net, stressed-cost, sample and
   missing-outcome gates. Compare with WAIT and fixed simple baselines. If selection
   is negative, return WAIT; retain any diagnostic model separately.

For ridge with the same features and penalty, a single gross-target fit is
algebraically equivalent to half the difference of the original long/short
coefficient vectors. Thus the first matched comparison can retain the frozen
directional forecast and change only cost/admission accounting. This isolates the
repair and avoids pretending that refactoring the targets adds predictive skill.
Do not introduce new indicators, a larger model, reversed signals or new session
filters in that comparison.

After the repair, a bounded walk-forward development experiment can test stability
over successive time blocks with a gap covering the entire forward target and exit
allowance. Use date boundaries, not a blind row-count split, because eligibility
is irregular. Choose preprocessing and thresholds using earlier blocks only. The
already observed dates remain development evidence; independently reserved data
must remain reserved until the revised protocol is frozen. More independent
history and a new information set may be needed if directional skill remains
absent. Neither the cost repair nor rolling evaluation promises profitability.

The revised policy has **not been implemented or run** in this diagnostic. Any
candidate that eventually passes still needs unchanged-risk-engine replay with
protective exits, current-to-stop exposure, costs, drawdown and portfolio controls
before prospective paper evaluation. The two-second rule remains intact.

## Evidence and checks

- [Full diagnosis](../evidence/data-driven-loss-diagnosis-20261119.json): all periods,
  cost decomposition, scores, session/direction cuts, daily concentration and
  selection audit. Post-hoc cuts are diagnostics, not candidate selection.
- [Scalar verification](../evidence/data-driven-loss-verification-20261119.json):
  independently recomputes 496 frozen predictions using scalar dot products and
  validates component identities, 103 later outcomes and reported averages. It
  shares the original feature construction, which is explicitly outside the
  independent-verification claim.
- The earlier [source verification](../evidence/data-driven-discovery-verification-20261119.json)
  independently reconciled all 103 later endpoint returns against original ticks.
- The new diagnostic verifies 11 original input/model/result/program files unchanged
  before and after analysis. No new data acquisition or model fitting occurred.
- Reproduce with `python -m tools.research.diagnose_data_driven_discovery`, then
  `python -m tools.research.verify_discovery_diagnosis`, each with a new output path.
  Their `--help` describes required paths. Original study reproduction remains in
  [the study report](data-driven-discovery.md).

The recommended chronological evaluation follows the principle in
[scikit-learn's time-series split documentation](https://scikit-learn.org/stable/modules/generated/sklearn.model_selection.TimeSeriesSplit.html).
The accounting constraint above follows directly from this study's bid/ask and
cost definitions; it is not a claim that a particular regression library ensures
economically valid predictions.

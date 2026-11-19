# Why the path features did not establish an edge

The main problem is unreliable movement forecasts. Costs deepen the losses, but
the selected signals lose **before costs**. Path efficiency mostly repackages
information already in the model, and the way reversal frequency enters the
linear model does not test its intended use as a trend/chop condition.

**Recommendation: improve market context and test conditional forecasts, rather
than continue adding indicators to the same exposed sample.** Retain these models
as rejected benchmarks. No model is approved for trading and all effective
policies remain WAIT. This is a diagnosis and research recommendation, not a new
strategy fit/search, deployment or change to PRs #65/#66.

## What the actual records show

The [original comparison](quote-path-walk-forward.md) used seven forward blocks
over July 20–September 4, 2026, inside 75 nominal weekdays of already exposed
development history. Its horizons remain EUR/USD 60 minutes and USD/JPY 30 minutes.
All numbers below describe that same population, not new independent evidence.

### 1. Path efficiency adds little distinct information

Across forward blocks, signed path efficiency correlates with the existing
15-minute return at a median **0.937 for EUR/USD and 0.920 for USD/JPY**.
A projection estimated only on each earlier fit partition explains a median
**90.5% and 85.7%** of forward path-efficiency variation using the existing 19
features. The reference for this out-of-sample projection score is the fit mean.
This measures redundancy, not predictability of returns.

The remaining component is not stable: its correlation with future normalised
gross returns has the same sign as in fitting in only **1/7 EUR/USD and 3/7 USD/JPY
blocks**. These overlapping fit windows and targets are not independent trials;
the counts are descriptive, not significance tests or a reason to reverse signals.

Reversal frequency contains more distinct information: the existing features
explain median **28.3% / 48.5%** of its forward variation. It should not be dismissed
as entirely redundant. In USD/JPY its residual correlation with future gross
returns is positive in all seven forward blocks, ranging **0.010–0.111**, but
fit-to-forward signs agree in only four blocks. The observed association has not
translated into a selection-qualified, cost-covering policy. We cannot choose a
new direction using these already-seen forward results.

### 2. Most apparent EUR/USD improvement was regularisation

Both feature arms select penalties on earlier data. In EUR/USD block six, the
baseline selected 0.1 while the path model selected 1.0. Every other selected
model used 1.0. To isolate this difference, the diagnosis reconstructs the baseline
at 1.0, which was already a member of the original three-penalty grid. Its
selection metrics exactly match that retained grid entry. This is attribution
after the result; it does not replace the actual selected policy.

| EUR/USD aggregate normalised gross MSE | Value |
| --- | ---: |
| Original selected baseline | 1.325097 |
| Baseline with the same 1.0 penalty in block six | 1.319916 |
| Path model | 1.319037 |
| Zero-movement forecast | 1.288699 |

The apparent MSE reduction shrinks from **0.006060 to 0.000879** when the penalty
difference is removed. About **85.5%** of the original difference disappears in
this controlled diagnostic. The remaining reduction is small, and both forecasts
still lose to zero movement. This percentage concerns forecast error, not trading
returns, and is not a causal proof about all possible uses of path features.

USD/JPY already used matching penalties throughout. Its MSE reduction is only
0.001091, and its diagnostic net outcome worsened. The original paired whole-block
intervals for both pairs include zero; their limitations remain unchanged.

### 3. Wrong movement estimates dominate the cost error

These are means per resolved **diagnostic endpoint opportunity**, not executed
trades, account P&L or a protective-stop replay. The policies actually authorise
zero entries. The unresolved USD/JPY endpoint remains unresolved.

| Path model | EUR/USD | USD/JPY |
| --- | ---: | ---: |
| Resolved / selected | 51 / 51 | 54 / 55 |
| Predicted favourable gross movement, pips | +2.100 | +4.344 |
| Actual signed gross movement, pips | −0.878 | −2.369 |
| Actual spread cost, pips | 0.278 | 0.530 |
| Assumed commission/slippage, pips | 1.200 | 1.907 |
| Net result, pips | **−2.357** | **−4.805** |
| Actual cost minus prospective estimate, pips | −0.112 | −0.080 |

In this uncalibrated scenario, realised cost is slightly *lower* than the estimate.
The more serious error is forecasting a favourable movement that does not occur:
mean realised-minus-predicted gross movement is **−2.978 / −6.712 pips**. Removing
all costs would still leave these selected opportunities losing on average. Cost
calibration remains necessary, but lowering cost assumptions cannot establish an
edge in these records.

The path arm adds eight EUR/USD opportunities totalling −13.60 pips and removes
18 totalling −78.40: it loses less mainly by avoiding some losers, not by adding
profitable opportunities. For USD/JPY it adds four totalling −20.916994 and removes
two totalling +7.163948. Signal changes also alter later nonoverlap eligibility, so
this is bookkeeping of the procedures, not isolated feature causality.

### 4. The model has not learned when its relationship fails

The July 27–31 block contributes **−189.50 EUR/USD and −328.660476 USD/JPY pips**
for the path arm. The remaining six blocks sum to +69.30 and +69.187264 pips.
Removing the worst block after observing it is not a valid strategy: this shows
concentration and fragility, not an authorised exclusion. The records do not have
the event labels needed to attribute the failure to a particular announcement,
policy decision or market regime.

The fitted model is additive:

`forecast = intercept + return terms + session terms + b1 × efficiency + b2 × reversals`

Holding the other standardised inputs fixed, a higher reversal frequency shifts
the forecast in the same direction whether the preceding return was positive or
negative. It cannot directly say “reduce confidence in either direction when the
path is choppy”, or change the momentum slope according to reversal frequency.
The existing return-by-session terms do not supply that missing path interaction.

This is a model-specification limitation. It does **not** prove that interactions,
trees or regime models will make money. There is also a horizon mismatch worth
testing explicitly in future research: a 15-minute path description is currently
asked to forecast 30/60-minute movement. This diagnosis does not change horizons.

## What to change next, in priority order

### First: a longer, timestamped market-context dataset

Ten million ticks are many quote updates, not ten million independent trading
opportunities. Seven forward weeks and repeated tuning on the same 75 development
days cannot establish resilience across monetary-policy and volatility regimes.
Use a planning target of **two to three years** of consistent bid/ask history,
subject to source coverage and quality; this is a data objective, not an automatic
qualification threshold. Partition it chronologically and keep a final block
unopened before selecting any new strategy. Retain an exposure register so an
already-viewed period is never renamed a fresh holdout.

Add a small, auditable context table before another large model search:

| Priority data | Purpose | Availability rule |
| --- | --- | --- |
| Scheduled USD/EUR/JPY releases, central-bank decisions, holidays and session/DST boundaries | Distinguish ordinary trading from event, holiday and session conditions | Store the schedule version known before the decision; distinguish planned time from actual publication |
| First-published actuals and revision history for selected inflation, labour and growth releases | Measure the information the market received | Join only after verified release/availability time; never use subsequently revised values |
| Historical consensus, only where a reliable permitted archive exists | Construct actual-minus-expected surprises | Consensus must predate the release; actual-minus-previous is **not** a surprise proxy |
| Short-rate/yield-differential context for USD–EUR and USD–JPY | Describe the policy/rate backdrop | Match source frequency and known-at time; a daily close cannot be used earlier that day |
| Source identity, gaps, quote precision and timestamp conventions | Distinguish market behaviour from feed behaviour | Preserve missingness and verify as-of joins; quote-update counts are not traded volume |

Start with free official calendar/release archives and available vintages. Do not
purchase a feed or silently fabricate consensus. If historical consensus is
unavailable, use explicit event-presence and prior-known context, and omit the
surprise feature. ALFRED preserves historical vintages but says additions are
typically made within one business day and some release dates are inferred from
providers/FRED availability. A vintage **date** alone therefore does not establish
intraday availability for our 30/60-minute forecasts.
Source: [ALFRED help](https://alfred.stlouisfed.org/help).

The reason to prioritise this context is economically grounded, not proof of an
edge: Federal Reserve research using EUR/USD and USD/JPY EBS data documents
different activity around announcements, holidays and institutional times, and
warns that quote frequency is an imperfect volume proxy. Its historical findings
do not certify our current feed or strategy.
Source: [Trading Activity and Exchange Rates in High-Frequency EBS Data](https://www.federalreserve.gov/pubs/ifdp/2007/903/ifdp903.htm).

### Second: a bounded comparison of conditional forecasts

Once context coverage is verified, predeclare **one** comparison with the same
horizons, costs, chronological partitions and risk restrictions:

1. Retain the current 19-feature procedure as the rejected reference.
2. Test a small fixed interaction model: reversal frequency conditions the
   existing signed return signal; session/context can condition its slope. Keep
   the model interpretable and distinguish this representation change from new
   information. Do not tune a grid of extra lookbacks or reverse a signal based
   on the losing week.
3. Compare that model with the same specification plus the verified context
   block, on matching covered observations. Report coverage exclusions and
   missing-context WAIT decisions. This separates representation from data value.

Use identical declared fitting/selection procedures for fair arm comparison,
and report fixed-penalty sensitivity alongside any selection effect. All
normalisation, residualisation, thresholds and calibration must use past data
only. Purge overlapping forecast horizons at boundaries; use day/week blocks for
uncertainty rather than treating overlapping targets as independent trades.

Evaluate forecast calibration **on selected opportunities**, not only global MSE.
Any uncertainty-based entry filter must be calibrated in the earlier selection
period and cannot relax existing gates. Require a stable, positive net result
under retained costs and stress, adequate complete observations, and resilience
across multiple chronological blocks before opening the reserved final block.
If gains depend on retrospectively excluding a bad week, reject the model.

The economic question is whether identifiable conditions support a tradable
30/60-minute edge after information becomes available. This is not a proposal to
race institutional feeds for the instantaneous news-release jump. More complex
ML, extra indicators, lower thresholds and a cheaper assumed spread are not the
priority. Context may help identify when to WAIT; it does not guarantee profitable
entries.

Only a surviving model should proceed to the existing deterministic risk-engine
replay with protective exits and joint EUR/USD–USD/JPY exposure checks. Endpoint
forecast screening cannot replace that gate or qualify PAPER/LIVE trading.

## Verification and preserved authority

The [diagnosis receipt](../evidence/data-driven-path-diagnosis-20261119.json)
retains every fold's correlations, projections, selected coefficients, cost
decomposition and attribution. The
[independent verification](../evidence/data-driven-path-diagnosis-verification-20261119.json)
checks 252 scalar correlations, all 218 resolved arm-outcomes, 6,510 effective WAIT
decisions and the one reconstructed grid member using an alternative least-squares
formulation. The original sample builder is shared, so this does not newly
independently qualify that component. All 260 fingerprinted existing
input/evidence/program files are unchanged; the earlier missing endpoint and
failed qualification results remain intact.

Only diagnostic OLS projections and reconstruction of an existing grid member
were calculated. No new trading candidate was selected, no new dataset or holdout
was opened, and no broker/UI/deployment operation was performed. PRs #65 and #66
were checked open/unmerged and remain so. Research remains local to
`codex/data-driven-discovery`.

Risk remains **0.10% per entry and aggregate, 1% daily loss, 5% drawdown, one
position and the two-second quote rule**. Trading stays disabled. This assessment
does not alter product risk policy, qualification gaps or earlier verdicts.

Reproduce into new output paths using the existing offline NumPy environment:

```powershell
$env:PYTHONPATH = "$PWD/src;$PWD"
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
python -m tools.research.diagnose_quote_path --base .local/discovery-20261119 `
  --study .local/path-walk-20261119 `
  --original-plan docs/evidence/data-driven-discovery-plan-20261119.json `
  --output <new-diagnosis-directory>
python -m tools.research.verify_quote_path_diagnosis --base .local/discovery-20261119 `
  --study .local/path-walk-20261119 --diagnosis <new-diagnosis-directory>/result.json `
  --original-plan docs/evidence/data-driven-discovery-plan-20261119.json `
  --output <new-verification.json>
```

# Data-driven strategy discovery — first bounded study

The owner requested learning from EUR/USD and USD/JPY ticks instead of beginning
with a discretionary chart-pattern hypothesis. We implemented and ran a bounded
offline learning study. **Neither selected entry policy demonstrated a net edge.**
This rejects these tested configurations; it does not establish that statistical
learning, other features, or these currency pairs cannot support a useful strategy.

This study adds research tools and evidence only. It does not change product code,
risk limits, the UI, Docker previews, broker state, M1 qualification gaps, B01's
rejection, or the original structural comparison. PRs #65 and #66 remain unmerged.
The separate checkout is based on PR #66 commit `79c1882`.

## What learned from the data

For each pair, a regularized linear regression and a small regression tree learned
the subsequent net outcome of buying versus selling. Inputs were lagged returns,
volatility, range location, spread, quote activity, and Tokyo/London/New York
session/time features. No EMA alignment, support retest, RSI threshold or fixed
direction was required for entry. The model could predict both sides unattractive
and return WAIT. Quote activity is a source-specific count, not consolidated FX
volume or observed institutional order flow.

The search contained exactly 12 configurations per pair: two learners, two holding
horizons (30/60 minutes), and three minimum predicted-net thresholds. All selection
results, including losing and zero-signal configurations, are retained. This is a
limited first screen, not a claim of exhaustive machine-learning research.

The target was executable-side endpoint return after the source spread, with a
fixed cost scenario of USD 4 commission and USD 2 slippage per lot per side. The
stress scenario doubled fees/slippage and spread deductions. These are uncalibrated
research assumptions. A scheduled holding interval crossing 17:00 New York was
excluded by clock before outcome inspection; no financing-free overnight trade
was assumed. No historical calendar/news data was invented.

## Chronology and data quality

Both sources were immutable HistData indexes already used in earlier research:

| Pair | Source ticks in scope | Fitting samples for selected policy |
| --- | ---: | ---: |
| EUR/USD | 4,352,449 | 1,800 |
| USD/JPY | 6,403,768 | 1,821 |

Millions of correlated ticks do not constitute millions of independent trading
examples. This design sampled every 15 minutes, required a complete observed
two-hour lookback, and retained the two-second source-quote and three-pip spread
ceilings. Fitting samples are also temporally dependent; they are not independent
trades. Missing minute bars were not filled, including across weekends. Features
were rebuilt directly from the original ticks, avoiding old cached monthly bars.

- Fit: May 25–July 24, 2026, 45 nominal weekdays.
- Select: July 27–August 14, 15 nominal weekdays.
- Later development evaluation: August 17–September 4, 15 nominal weekdays.

**All three periods belong to previously exposed training history.** Their separation
prevents this learner's direct training leakage; it does not turn previously viewed
data into an independent holdout. The reserved later validation/holdout prices were
not queried. Scaling and model fitting used only the first partition. Forward
labels were purged at boundaries. One model per pair was frozen before predicting
the later partition. No subsequent model tuning or new search followed its results.

Entry features use quotes with a modeled 250 ms availability delay. The horizon
endpoint is the first quote at or after the scheduled exit, within 60 seconds,
available 250 ms later. A missing selected endpoint remains unresolved; it is never
silently dropped or treated as zero. These assumptions do not qualify real latency
or prove execution at those quotes. Selection and later observations are scheduled
without overlapping holding intervals within each pair. There is no joint-portfolio
claim.

## Actual results

Every configuration with resolved selection observations had a negative mean net
outcome. The fixed selection rule nevertheless retained the best eligible model
(minimum 30 observations) for a diagnostic later-period check. Neither was an
approved strategy. The selected models were:

| Pair | Model / horizon | Selection observations | Selection net pips/observation | Later observations | Later net pips/observation | Later stressed net pips/observation |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| EUR/USD | Ridge / 60 min | 53 | −3.10 | 48 | −2.04 | −3.48 |
| USD/JPY | Ridge / 30 min | 91 | −3.21 | 55 | −1.92 | −4.22 |

All 103 selected later observations had resolved endpoints. EUR/USD had 17 positive
outcomes out of 48; USD/JPY had 28 out of 55. Winning more than half of the USD/JPY
observations still did not cover losses and costs. Do not sum the pairs' pips into
a portfolio result or infer account returns from them.

These are **fixed-horizon opportunity returns**, not a protective-stop strategy
backtest. They do not include position sizing, a stop/target path, margin,
intratrade drawdown, the aggregate equity-to-stop constraint, or daily HALT behavior.
There is no account equity curve or claim that risk-managed performance was tested.
The preserved risk contract remains 0.10% per trade and aggregate, 1% daily loss,
5% drawdown, one position and two-second quotes. Neither policy passed the screen
required even to propose an unchanged-risk-engine replay.

## Decision and learning process

Keep these policies rejected for promotion. Do not reverse their signals, optimize
the losing sessions away, or increase the search budget after viewing these outcomes.
The test supports a data-driven workflow, but supplies no profitable candidate.

Future discovery should improve the information and evaluation basis: more
independent market periods, cross-pair/context features available at decision time,
and realistic cost evidence. A more flexible model is an experiment to compare,
not an assumed cure. Price-only models cannot recover missing point-in-time news,
policy surprises, depth or institutional order flow from tick counts.

The statistical learner should discover conditional predictions; the deterministic
risk engine should retain authority over sizing and orders. An LLM can propose
features and explain failures using actual study evidence. It must not select a
favourable retrospective narrative, modify risk limits, or treat training profit
as permission to trade. Only a candidate that survives selection can be frozen
for chronological evaluation, risk-managed replay, untouched-data testing and
eventually prospective paper observation under the existing roadmap.

## Reproduction and verification

The [plan](../evidence/data-driven-discovery-plan-20261119.json) was fixed before
model fitting. The [complete result](../evidence/data-driven-discovery-20261119.json)
contains all 24 configurations, data exclusions and source/model fingerprints.
The frozen [EUR/USD policy](../evidence/data-driven-eurusd-policy-20261119.json) and
[USD/JPY policy](../evidence/data-driven-usdjpy-policy-20261119.json) retain the
learned coefficients and preprocessing. Both are rejected research artifacts with
execution explicitly disabled, not deployable trading configurations.
The [independent verification](../evidence/data-driven-discovery-verification-20261119.json)
recomputes all 103 later outcomes using Decimal arithmetic and direct queries of
the original source ticks, without importing the learner's outcome calculation.
It confirms exact source endpoints, modeled costs, aggregate returns, win counts,
nonoverlapping intervals, unchanged source hashes and preserved risk-contract values.

The native run used existing NumPy 2.5.4, one numerical thread and no dependency
installation. Extraction and independent verification used isolated Docker
containers with networking disabled and read-only history mounts. All prior
datasets and results were preserved. The first extraction lacked first-quote exit
observations; it was retained separately and superseded before any model fit.
Only the second extraction was used by the single learning run.

Research tools are under `tools/research/`, separate from product code:

```powershell
# Use an isolated research environment with requirements-discovery.txt installed.
# Never replace or install into a running broker environment.
$env:PYTHONPATH = "$PWD/src;$PWD"
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
python -m tools.research.discovery_extract --history <read-only-history-root> `
  --plan docs/evidence/data-driven-discovery-plan-20261119.json --output <new-input-dir>
python -m tools.research.data_driven_discovery `
  --plan docs/evidence/data-driven-discovery-plan-20261119.json `
  --inputs <new-input-dir> --output <new-study-dir>
python -m tools.research.verify_data_driven_discovery --history <read-only-history-root> `
  --study <new-study-dir> --plan docs/evidence/data-driven-discovery-plan-20261119.json `
  --output <new-verification-file>
python -m pytest tools/research/test_data_driven_discovery.py -q
```

Nine methodology checks cover causal features, missing-minute/weekend rejection,
fit-only preprocessing, a learnable nonlinear response, no future-validity selection,
currency/cost arithmetic, boundary purging and direct quote extraction/tie ordering.
These checks and Ruff passed locally. No product runtime change or remote CI claim
is made by this study.

Method references: scikit-learn's [data leakage guidance](https://scikit-learn.org/stable/common_pitfalls.html)
supports fitting transformations only on training data. Bailey et al.'s
[backtest-overfitting research](https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf)
explains why retaining the entire search history matters. Neither source establishes
an edge in the policies tested here.

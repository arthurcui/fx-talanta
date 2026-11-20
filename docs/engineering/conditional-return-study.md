# EUR/USD and USD/JPY conditional-return study

**Release-time qualification.** An independent audit found an hour of misalignment in the EUR/USD history on all 18 scored European-summer CPI dates it checked. EUR/USD conclusions that depend on the timing of quotes relative to news need reconstruction. The audit covered EUR/USD only. [Clock evidence and affected interpretation](cpi-release-gain-diagnosis.md)

**Keep both pairs at WAIT.** The comparison used 108,709,820 quotes and 83
forward weeks per pair. The full context model increased forecast error against
each reference. EUR/USD lost after costs. The positive USD/JPY result rests on
13 opportunities, with all its net gain coming from two signals in a single week.

| Model | EUR/USD weeks admitted / 83 | EUR/USD mean net pips (resolved) | USD/JPY weeks admitted / 83 | USD/JPY mean net pips (resolved) |
| --- | ---: | ---: | ---: | ---: |
| Current 19 features | 3 | −1.90 (47) | 3 | −3.10 (32) |
| Current 21 including path | 3 | −1.19 (56) | 4 | −2.09 (43) |
| Add return × choppiness | 2 | −1.16 (35) | 5 | −0.61 (62) |
| Add context and its return interactions | 2 | −4.21 (60) | 2 | +3.62 (13) |

The table reports simulated endpoint opportunities from weeks admitted using
earlier selection data. EUR/USD had one additional signal with a missing exit.
Its stressed mean was −5.96 pips. For USD/JPY, 11 signals in the week of May 6,
2024 totalled −1.80 net pips, while two in the week of March 17, 2025 totalled
+48.83. The combined stressed mean was +1.19 pips. The 30-resolved-opportunity
minimum and the risk-replay requirement remain in force. Holding up the 13-signal
mean as evidence of a profitable strategy would overstate what we learned.

Forecast error uses every matched forward target with a known outcome, including
WAIT periods. On 19,024 EUR/USD and 24,821 USD/JPY targets, the full model's mean
squared error exceeded zero-movement forecasting by 1.80% and 1.85%. Against the
19-feature model the paired error differences were +0.01178 and +0.01759, where
positive means worse. Descriptive week-resampling intervals were [+0.00425,
+0.01998] and [+0.00095, +0.04006]. Using the same ridge penalty throughout
also leaves the context model with higher error for both pairs. Neighboring
weeks share fitting data, which limits the interpretation of these intervals.
The [expanded results](../evidence/data-driven-context-expanded-20261119.json)
include all four arms, whole-week comparisons and diagnostic outcomes.

There were 19,116 / 24,912 matched EUR/USD / USD/JPY forward boundaries. Only
206 / 212 fell within two hours of a US release and 92 / 81 within the local
decision window. Each occurrence can contribute several consecutive decision
times. Holiday flags occurred at 701 / 972 boundaries and the announced
differentials ranged from 1.375–2.375 / 3.625–5.475 percentage points.
Adding calendar presence and rate levels in this additive interaction model
failed to improve the directional forecast. The study leaves other uses of
context, such as release surprises or estimating execution risk, unevaluated.

On the seven previously exposed 2026 weeks per pair, all four models selected
WAIT throughout. Full-context error was 7.81% / 1.73% above zero forecasting.
Both original benchmarks reproduced the retained forward observations and
metrics. In the previously investigated July 27 week, two of 20 original EUR/USD
path signals followed a covered US release and contributed −63.50 of −189.50
known net pips. For USD/JPY, 20 of 24 signals fell outside the two-hour flags,
including the missing exit, and those with known endpoints contributed −321.58
of −328.66 pips. Timing alone cannot establish what caused the losses.
[Exposed replication](../evidence/data-driven-context-exposed-20261119.json).

Every frozen selection was checked against the original gates, covering 720
arm/pair/weeks. Independent scalar calculations checked 11,532 forward forecasts
in the first, middle and last evaluated weeks of each segment and pair and
reconciled their selected outcomes. These checks share the original causal
19-feature construction and the verified context dataset.
[Expanded verification](../evidence/data-driven-context-expanded-verification-20261119.json)
and [replication verification](../evidence/data-driven-context-exposed-verification-20261119.json).

## Study design

The [protocol and holdout reservation](../evidence/data-driven-context-plan-20261119.json)
were committed at `bdb9299` before fitting. Expanded development covers January
2024 through September 2025. The previously examined May–September 2026 sample
has its own replication result. Training uses 30 nominal weekdays, selection uses
ten, and each subsequent five-weekday block supplies the forward observations.
The window advances five weekdays. Each partition purges decisions whose full
horizon plus the exit allowance reaches the partition end.

The arms are nested. Each uses the same eligible quotes, costs, ridge penalty grid,
selection rules and forward targets. The original 19-feature model and the
21-feature model with path efficiency and reversal frequency are the references.
The third model adds the signed 15-minute return multiplied by centered reversal
frequency. The fourth adds the four context values below and their interactions
with that same return. A fixed penalty of 1 provides a second comparison of
forecast error. Selection failure freezes the effective action at WAIT.

| Context value | Information available at decision time |
| --- | --- |
| Recent US release | Two hours following a US CPI or scheduled FOMC release |
| Recent local release | Two hours following an ECB decision for EUR/USD or a Bank of Japan decision for USD/JPY |
| Center holiday | A Tokyo, London or New York session is in its nominal local weekday hours and its bank observes a scheduled holiday |
| US minus local policy rate | Most recently announced Fed target midpoint minus the ECB deposit rate or the relevant BoJ policy rate, in percentage points |

The [source snapshot](../evidence/data-driven-context-releases.json) contains
official source links, timestamp conventions and the decisions used to initialise
rates. Rate context tracks **announced** policy, including changes before their
operational effective dates. For Japan the pre-March 2024 policy-rate balance and
subsequent overnight target have different economic meanings. Bank holidays are
scheduled local dates under a [pinned calendar](../evidence/context-center-holidays.json).
The study infers release availability from the official release minute plus 60
seconds. Actual historical receipt latency is unknown. The decision cutoff is
250 ms before the boundary. The CPI first-release figures are
[archived](../evidence/context-cpi-first-release.json). The model uses event
presence, so trades on the size of a surprise would require different evidence.

HistData supplies fixed-EST historical top-of-book quotes. Both arms with path
features and the original reference share the same verified-path requirement.
Entry uses quotes aged at most two seconds and spreads up to three pips. The
forecast horizons are 60 minutes for EUR/USD and 30 for USD/JPY. Base costs
include spread and the existing commission and slippage scenario. Stress doubles
those costs. The opportunity study models one holding interval per symbol at a
time. The separate deterministic risk policy sets per-entry and aggregate risk to
0.10%, daily loss to 1%, maximum drawdown to 5%, and maximum positions to one.

## Reserved evaluations

The historical lockbox covers 2025-10-01 through 2025-12-31 UTC. The data
preparer rejects timestamps at or beyond October 1 before parsing bid/ask values.
Because the provider groups ZIPs by fixed EST, the final September download
contains some bytes from the first UTC hours of October. These quotes are
excluded from all features and labels. Subsequent 2026 project research was
already exposed, so this lockbox applies only to work frozen using earlier data.

The project-wide prospective holdout runs from 2026-11-23 inclusive through
2027-02-22 exclusive UTC. Both holdouts stay sealed. All reported performance is
chronological development evidence. A desirable research forecast still requires
untouched validation and execution-aware portfolio replay to estimate account
returns. Trading is disabled.

## Reproducing the comparison

From the repository root, set `PYTHONPATH` to the checkout and its `src` directory.
The research scripts use NumPy. Run `tools.research.fetch_context_history` with a
private cache directory, then `tools.research.prepare_context_history --root
<cache-directory> --output <prepared-directory>` as Python modules. SHA-256 hashes in
the [acquisition receipt](../evidence/data-driven-context-history-20261119.json)
identify the exact 42 source archives and prepared files. The
[monthly replay checks](../evidence/data-driven-context-monthly-checks-20261119.json)
compare the first Tuesday at 14:00 UTC in every source month against the original
ZIP, including the final pre-decision bid/ask and the first quote in the exit minute.

```powershell
python -m tools.research.context_walk_forward --plan docs/evidence/data-driven-context-plan-20261119.json `
  --segment expanded --minutes <prepared-directory> --paths <prepared-directory> `
  --months <prepared-directory>/receipt.json --output <fresh-output-directory>
```

For the exposed replication, use `--segment exposed` with the original discovery
minute files and the previous path files. Each run writes the selected model
before evaluating its forward week. The published receipts retain the individual
model hashes and the full private result hash. Source links and release-clock
checks are in the [source verification](../evidence/context-release-source-verification.json).

The [follow-up diagnosis](conditional-return-diagnosis.md) traces the added error
to specific release windows and checks how much movement remained at the first
eligible decision.

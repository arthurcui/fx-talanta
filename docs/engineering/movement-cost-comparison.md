# Movement forecast, explicit costs and WAIT — matched comparison

Implemented the authorised offline revision and completed one comparison against
the frozen originals. **The accounting defect is fixed; neither pair qualifies.**
Both effective revised policies are WAIT because the corrected selection-period
results fail the unchanged gates. No profitable strategy or M1 qualification is
claimed.

The work is isolated on `codex/data-driven-discovery`. Product code, previews,
broker connections, trading settings and PRs #65/#66 were not changed. Both PRs
remain unmerged. There was no new campaign, data download or model search.

## What changed

- A single signed gross-movement forecast replaces two unconstrained net forecasts.
  Long and short gross expectations are opposites. For the existing ridge models,
  the new coefficients are exactly half the difference of the original long and
  short coefficients. The directional information is unchanged.
- Each forecast subtracts an explicit nonnegative cost estimate: half the current
  entry spread, half a fitting-only exit-spread allowance, and the unchanged
  USD 4 commission plus USD 2 slippage per lot per side. The exit allowance is the
  90th percentile of the fitting-period endpoint spreads: **0.50 pips for EUR/USD**
  and **0.60 pips for USD/JPY**. This is an empirical allowance, not a worst-case
  bound or verified broker pricing.
- Prospective USD/JPY costs use the current entry exchange rate. Realised outcome
  accounting retains the actual endpoint conversion from the original experiment.
  Future spreads and rates never enter a decision.
- Invalid/nonfinite cost or model inputs return WAIT. Negative inputs are rejected,
  not clamped into a free trade. Estimated long net plus short net equals minus
  twice the estimated cost; both sides cannot have positive expected net returns.
- Selection must satisfy the existing minimum 30 complete observations, no missing
  outcomes, positive mean net and positive stressed mean net. Otherwise a WAIT-only
  policy is saved before the later-period evaluation. A favourable later score or
  outcome cannot override failed selection.

No features, scaling, clipping, model penalty, selected horizon, threshold,
eligibility or risk limit was changed. EUR/USD remains at 60 minutes; USD/JPY at
30 minutes; both thresholds remain zero estimated net. The 19 causal features,
two-hour lookback, 15-minute decision grid, modeled 250 ms availability, two-second
source freshness, three-pip spread limit, rollover exclusion and original
nonoverlap/exit rules are identical. No new session filter was introduced.

## Selection still rejects both

Selection uses July 27–August 14, 2026. Mean returns below are per **resolved**
fixed-horizon opportunity; missing outcomes remain explicit failures.

| Pair | Original selection mean net | Corrected selected / resolved | Corrected mean net | Corrected stressed mean net | Frozen policy |
| --- | ---: | ---: | ---: | ---: | --- |
| EUR/USD | −3.10 pips | 50 / 49 | −4.55 pips | −6.03 pips | WAIT |
| USD/JPY | −3.21 pips | 66 / 66 | −4.15 pips | −6.62 pips | WAIT |

EUR/USD also has one missing exit outcome. It was retained, occupied its planned
interval and failed completeness; it was neither silently dropped nor treated as
zero. Negative base/stressed results independently reject both pairs.

## Later-period comparison

The already exposed August 17–September 4 development period is unchanged. The
cost-only diagnostic deliberately measures the corrected signal policy even though
it failed selection. That diagnostic cannot bypass the effective WAIT permission.

| Pair | Original diagnostic signals | Original mean net | Corrected diagnostic signals | Corrected mean net | Effective revised signals |
| --- | ---: | ---: | ---: | ---: | ---: |
| EUR/USD | 48 | −2.04 pips | 44 | −1.90 pips | **0 — WAIT** |
| USD/JPY | 55 | −1.92 pips | 34 | −6.41 pips | **0 — WAIT** |

Original and corrected diagnostic totals are EUR/USD −97.70 versus −83.80 pips,
and USD/JPY −105.816836 versus −217.883860 pips. These are separate-symbol endpoint
return sums, not account P&L or a portfolio return. The corrected diagnostic trades
at different opportunities under the same nonoverlap rule; these means are not a
paired comparison on an identical subset.

The correction therefore does **not** improve both signal policies. USD/JPY becomes
worse when economically invalid cost optimism is removed. That result is retained
without changing the allowance, threshold, features or dates. The effective revised
policy emits WAIT at all **620 EUR/USD and 878 USD/JPY eligible later boundaries**,
with no selected opportunities. Its zero return is a no-trade outcome, not evidence
of positive expectancy or acceptance.

## Verification and retained evidence

The [revision plan](../evidence/data-driven-cost-revision-plan-20261119.json) was
written before the comparison. The [complete result](../evidence/data-driven-cost-comparison-20261119.json)
retains all three arms, selection failures, source/plan/model fingerprints and
movement-equivalence results. The frozen revised policies are retained for
[EUR/USD](../evidence/data-driven-cost-eurusd-20261119.json) and
[USD/JPY](../evidence/data-driven-cost-usdjpy-20261119.json); both explicitly disable
execution and record WAIT.

- **27 local methodology tests passed**, including the nine original checks and
  18 revision cases covering gross forecast preservation, bidirectional accounting,
  invalid inputs, current-rate cost conversion, fitting-only exit allowances,
  unchanged acceptance gates, later-data isolation and selection-frozen WAIT.
- A separate single-gross-target ridge fit on the same fitting samples was used
  only as a numerical audit. Coefficients and all 6,515 eligible gross forecasts
  across fitting/selection/later periods match the frozen directional forecasts
  within 1e−9. This is not a newly selected model.
- [Independent verification](../evidence/data-driven-cost-verification-20261119.json)
  reads original SQLite ticks with networking disabled and read-only mounts. It
  reconstructs **3,621 fitting endpoints**, verifies the exit allowances, recomputes
  **2,874 selection/later decisions**, and verifies **193 resolved outcomes plus
  one missing outcome**. It independently reaches WAIT for both pairs.
- That verifier uses scalar/Decimal arithmetic without the learner's prediction,
  cost or admission functions. It shares the original feature construction through
  a fingerprinted preparation bundle; an independent feature-pipeline claim is
  not made. The 1,498 stored later diagnostic decisions satisfy the nonnegative-cost
  identity and cannot predict both sides profitable.
- Both original source hashes and all 11 protected original extraction/model/result/
  plan/program files remained unchanged. The original later observations reproduce
  exactly. The cost comparison ran once; no parameter retries followed its result.
- Ruff checks and formatting passed. No new remote CI or product deployment claim
  is made by this offline study.

## Scope and conclusion

The original risk contract is unchanged: 0.10% per trade and aggregate, 1% daily
loss, 5% drawdown, one position and two-second quotes. This remains an opportunity
screen, not a protective-stop, sizing, margin or risk-engine replay. Calendar/news,
broker costs, independent holdout and joint portfolio qualification remain open.
All observed dates remain development history; they have not become a fresh test
set by changing the learner.

The requested repair and comparison are complete. The result supports rejecting
the current learned forecasts, not enlarging risk or promoting a strategy. A future
discovery experiment would need better evidence of directional predictability;
neither further cost adjustment nor the WAIT rule supplies that evidence itself.

## Reproduction

Use the existing optional offline NumPy environment, never an active broker
environment. Every command writes to a fresh output destination.

```powershell
$env:PYTHONPATH = "$PWD/src;$PWD"
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
python -m pytest tools/research/test_movement_cost_revision.py `
  tools/research/test_data_driven_discovery.py -q
python -m tools.research.movement_cost_revision --base <retained-discovery-directory> `
  --original-plan docs/evidence/data-driven-discovery-plan-20261119.json `
  --revision-plan docs/evidence/data-driven-cost-revision-plan-20261119.json `
  --output <new-comparison-directory>
python -m tools.research.verify_movement_cost_revision prepare `
  --base <retained-discovery-directory> --comparison <new-comparison-directory> `
  --original-plan docs/evidence/data-driven-discovery-plan-20261119.json
python -m tools.research.verify_movement_cost_revision verify `
  --history <read-only-history-root> --comparison <new-comparison-directory> `
  --original-plan docs/evidence/data-driven-discovery-plan-20261119.json `
  --revision-plan docs/evidence/data-driven-cost-revision-plan-20261119.json `
  --output <new-verification-file>
```

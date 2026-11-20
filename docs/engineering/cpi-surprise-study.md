# Does a US CPI surprise help after the initial FX reaction?

**Correction following the EUR/USD clock audit.** The archived simulation below attributed part of the announcement jump to a position that used the CPI surprise before it was public at the quoted price. Withdraw the EUR/USD post-release interpretation. The original forecasts, costs and receipts remain available for reproduction. USD/JPY requires its own independent clock check. See the [three-release investigation and repeat-test design](cpi-release-gain-diagnosis.md).

### Original development result

**Keep both pairs at WAIT.** Adding the surprise improved EUR/USD forecasts and simulated net pips in both development periods. The entire recent gain came from one release. Two releases explained more than the earlier period’s gain. USD/JPY improved in the earlier period and deteriorated in the recent period. The evidence supports keeping an EUR/USD research hypothesis open and dropping this specification as a common trading rule for the two pairs.

| Pair and release period | Forward dates | Decisions to trade, reaction / with surprise | Net pips per date, reaction / with surprise | Net pips per date at double costs, reaction / with surprise | Forecast MSE, reaction / with surprise |
| --- | ---: | ---: | ---: | ---: | ---: |
| EUR/USD, Jan 2024–Sep 2025 | 10 | 8 / 9 | +3.29 / +7.36 | +1.96 / +5.87 | 7.516 / 6.646 |
| EUR/USD, 2020–2023 | 28 | 21 / 22 | −5.06 / +2.60 | −6.20 / +1.41 | 14.366 / 13.941 |
| USD/JPY, Jan 2024–Sep 2025 | 13 | 5 / 5 | −3.28 / −3.78 | −4.21 / −4.75 | 0.756 / 1.015 |
| USD/JPY, 2020–2023 | 21 | 12 / 14 | +3.26 / +6.40 | +2.06 / +5.01 | 1.084 / 1.029 |

One forward observation is one eligible release date after warm-up. WAIT contributes zero to the pip averages. Forecast mean squared error (MSE) uses volatility-normalized movement and lower is better. Six eligible releases per pair and period supplied the initial fit. Missing reference quotes, ineligible entries and the one unavailable consensus account for the other exclusions. Every forward decision to trade had an observed exit. The surprise model reached 9 and 22 resolved actions for EUR/USD, and 5 and 14 for USD/JPY. Each period fell short of the predeclared minimum of 30. Both pairs share the same USD announcements and their results cannot be added as independent portfolio gains. [Recent per-release results](../evidence/data-driven-cpi-results-primary-20261119.json) · [Earlier per-release results](../evidence/data-driven-cpi-results-earlier-20261119.json)

**Which decisions actually changed?**

- On **June 11, 2025**, headline CPI came in at 2.4% against 2.5% expected. EUR/USD had moved −1.2 pips from the pre-release reference to the decision. The reaction-only forecast was +0.90 pips, below the estimated 1.75-pip cost. Adding the surprise raised the forecast to +3.48 pips and changed WAIT to LONG. The subsequent hour delivered +40.70 pips after base costs. This was the only changed decision in the recent EUR/USD period. The incremental return on the other nine dates was exactly zero.
- In the earlier EUR/USD period, the model added a winning LONG on **August 10, 2022** (+89.30 incremental pips) and avoided a losing LONG on **September 13, 2022** (+130.50). Across the other 26 forward dates the incremental sum was −5.40 pips. Only eight of the 28 actions changed in total.
- For USD/JPY, five earlier decisions changed, with a combined gain of 66.09 pips relative to the benchmark. Both changed decisions in the recent period hurt: an added SHORT lost 5.54 pips on July 11, 2024, and waiting on September 11, 2024 gave up 1.00 pip. The recent surprise model also had greater forecast error than simply predicting zero remaining movement.

An independent scalar calculation reproduced the 144 model fits and actions on the 72 pair/date forecasts. An independent reconstruction from the original vendor ticks checked pre-release prices, entries, volatility, exits and costs on the first, middle and last scored dates for each pair and period. The economic verdict is development evidence. Both reserved holdouts remained sealed, trading stayed disabled and risk limits were unchanged. [Scalar verification](../evidence/data-driven-cpi-scalar-verification-20261119.json) · [Recent raw-tick audit](../evidence/data-driven-cpi-raw-primary-20261119.json) · [Earlier raw-tick audit](../evidence/data-driven-cpi-raw-earlier-20261119.json)

## Survey archive

The feature is the first published US all-items CPI-U 12-month percentage change minus the pre-release market consensus for that same reference month. A 2.4% print against a 2.5% consensus is a −0.1 percentage-point surprise. A positive surprise has the same definition for both pairs. Each pair learns its own response.

We found usable survey vintages for **68 of 69 releases**. Scotiabank’s dated *Global Week Ahead* PDFs supplied 63, using the middle **Consensus** column between **BNS** and **Latest**. Two recent releases used ALM First’s dated day-before survey with a blank **Actual** cell. Three older releases used Scotiabank’s time-stamped *Daily Points* before the embargo. August 12, 2020 had no verified observation from the sources in the frozen protocol and was excluded. [Example weekly calendar](https://www.scotiabank.com/content/dam/scotiabank/sub-brands/scotiabank-economics/english/documents/the-global-week-ahead/globalweekahead20250711.pdf) · [Example day-before survey](https://www.almfirst.com/resources/beyond-the-headlines/june-10-2025-headlines) · [BLS release archive](https://www.bls.gov/bls/news-release/cpi.htm)

Each dated record retains its URL, header, source row and fingerprint. For PDFs we recorded the page and used the latest of the issue-time bound, creation time and last modification time to check availability. For date-only sources we used a conservative end-of-day bound. This establishes what the publisher recorded before the scheduled release, subject to the limits of retrospective document evidence. A timestamped receipt from an independent collector would give stronger evidence of real-time availability. The recent weekly and day-before surveys agreed on 17 of 19 overlapping dates. The weekly estimate was 0.1 percentage point higher on September 11, 2024 and April 10, 2025. The frozen source preference applies to both. [Recent survey ledger](../evidence/data-driven-cpi-surveys-primary-20261119.json) · [Earlier survey ledger](../evidence/data-driven-cpi-surveys-earlier-20261119.json) · [Source checks](../evidence/data-driven-cpi-source-verification-20261119.json)

## What was scored

The models made their decision at 08:45 New York time, using the last eligible quote before the decision cutoff. The reference price was the last qualifying midpoint before the scheduled 08:30 release. We allowed a modeled 60 seconds for CPI to become available, retained the 250 ms quote-processing delay, and required a quote no older than two seconds, a spread at most three pips and a valid quote history. The benchmark learned from the initial price move. Its challenger had exactly one additional input, the signed CPI surprise. Both forecast the *remaining* move over 60 minutes for EUR/USD or 30 minutes for USD/JPY.

For each pair, each period started with a fresh model. Each forecast used at least six earlier eligible releases with resolved outcomes. Standardization and ridge fitting used those earlier dates only. Both arms paid the same modeled execution costs and waited when predicted movement did not cover expected cost. Realized results use historical bid/ask endpoints plus the existing commission and slippage scenario. The stress case doubles realized costs on the same hypothetical actions. Pip results describe one pair at a time. Account returns and broker fills require separate execution-aware validation. [Frozen protocol](../evidence/data-driven-cpi-surprise-plan-20261119.json)

Two dates deserve care in interpreting the recent period. On May 15, 2024, BLS inadvertently made five CPI and real-earnings files public 32 minutes early, so the regular 08:30 clock may have missed some initial price discovery. This date was excluded by EUR/USD’s entry checks and contributed to USD/JPY’s training warm-up. July 11, 2024, one of the dates on which the two USD/JPY models chose different actions, also had official Japanese yen-buying intervention. The Ministry of Finance publishes daily totals, which do not establish when intervention occurred within our window. No date was removed after observing results. [BLS incident investigation](https://www.bls.gov/bls/teamofexperts60dayreport202411.pdf) · [Japan Ministry of Finance intervention record](https://www.mof.go.jp/english/policy/international_policy/reference/feio/quarter/2024_3Qe.html)

We checked the original archived BLS release statements for corrections affecting the input. January and February 2021 corrections concerned seasonally adjusted special series. December 2021 corrected a month name while retaining the same headline value of 6.8%. The June and July 2024 reissues addressed CPI-W and an inpatient hospital series. The target here is the unadjusted all-items CPI-U 12-month change. [Earlier official readings](../evidence/data-driven-cpi-bls-older-20261119.json) · [Recent official readings](../evidence/context-cpi-first-release.json)

## Reproduce the test

Run the research modules from the repository root with the checkout and `src` on `PYTHONPATH`. Use fresh output paths to preserve previous receipts. The primary panel uses the development-minute and path files from the [historical preparation](conditional-return-study.md#reproducing-the-comparison). The earlier panel uses the same HistData provider and quote conventions. Its [source receipt](../evidence/data-driven-cpi-history-earlier-20261119.json) identifies each of the 96 source archives and monthly checks.

```powershell
python -m tools.research.cpi_replication_history fetch .local/cpi-history
python -m tools.research.cpi_replication_history prepare .local/cpi-history
$plan = "docs/evidence/data-driven-cpi-surprise-plan-20261119.json"
python -m tools.research.cpi_surprise_study --panel primary --plan $plan `
  --events docs/evidence/data-driven-cpi-surveys-primary-20261119.json `
  --prepared .local/context-history-20261119/prepared --output .local/cpi-primary-replay.json
python -m tools.research.cpi_surprise_study --panel earlier_replication --plan $plan `
  --events docs/evidence/data-driven-cpi-surveys-earlier-20261119.json `
  --prepared .local/cpi-history/prepared --output .local/cpi-earlier-replay.json
python -m tools.research.verify_cpi_surprise_study --primary .local/cpi-primary-replay.json `
  --earlier .local/cpi-earlier-replay.json --output .local/cpi-refit-verification.json
```

# Why market context worsened the EUR/USD and USD/JPY forecasts

**Keep both pairs at WAIT.** The calendar identified some periods of larger price movement. The model assigned those movements a direction it could not predict reliably. On both pairs, the extra signals were already losing before spread and other modeled costs. The most useful next experiment is to measure whether the *unexpected part* of a single type of announcement predicts any move still available at our entry time.

## Where the forecast failed

We compared the frozen 22-feature price, session and path model with the same model fitted with eight additional terms. These were two recent-release flags, an open-center holiday flag, the policy-rate differential and each variable’s interaction with the preceding 15-minute return. The models saw the same eligible rows. The primary sample had 83 forward weeks per pair. Forecast error uses the study’s normalized movement target. Signal outcomes below are pips per resolved opportunity. [Original comparison and gates](conditional-return-study.md)

| Expanded development result | EUR/USD, 60 minutes | USD/JPY, 30 minutes |
| --- | ---: | ---: |
| Resolved forecasts | 19,024 | 24,821 |
| Increase in mean squared error from adding context | +0.01106 | +0.01612 |
| Increase with both models using the same fixed penalty | +0.01080 | +0.01621 |
| New diagnostic signals after covered releases | 57 | 55 |
| Average predicted gross movement in the signaled direction | +8.07 pips | +11.10 pips |
| Average realized gross movement in that direction | −4.59 pips | −6.90 pips |
| Average realized movement after modeled costs | −6.24 pips | −9.41 pips |

For **EUR/USD**, 292 forecasts within two hours of a covered release contributed 52.9% of the additional squared error. Holiday and ordinary periods contributed the rest. For **USD/JPY**, 212 forecasts in US-release-only windows contributed 103.4% of the additional squared error. Other windows offset some of that damage. Three forward weeks accounted for 98.8% of USD/JPY’s net increase. These percentages allocate the difference between the two models’ error totals. The new diagnostic signals include weeks the frozen selection rule assigned WAIT. They measure how the forecast went wrong and do not represent executed trades. [Error attribution](../evidence/data-driven-context-attribution-20261119.json) · [Signal reconstruction](../evidence/data-driven-context-signal-diagnosis-20261119.json)

Two features of the experiment explain why a directional interpretation was fragile.

1. **The typical fit saw two distinct US releases and one local central-bank decision.** Several successive 15-minute observations could carry the same two-hour release flag. A surprise in one direction could influence several training rows. The flags recorded the occurrence of a release. They did not contain the published figure relative to market expectations.
2. **The rate differential added little independent variation.** It stayed constant in 34 of 83 EUR/USD fitting windows and 48 of 83 USD/JPY windows. Across fits, its interaction with the preceding return had a median correlation of 0.999 and approximately 1.000 with the return itself. With a constant positive differential the two standardized columns coincide, so ridge regression can split the same exposure across two coefficients. This limits what the study can attribute to rate levels. Holding the penalty fixed still produced higher error on both pairs. [Fit support and rate diagnostics](../evidence/data-driven-context-support-20261119.json)

## What was still tradable after the announcement?

**Subsequent clock finding.** The shared EUR/USD quote history is misaligned on the sampled European-summer CPI dates. The timing estimates in this section need reconstruction before use as post-release evidence. [Independent EUR/USD clock audit](cpi-release-gain-diagnosis.md#independent-utc-check)

For each covered release in a development forward week, we took the first scheduled 15-minute decision after the study’s modeled information delay, subject to its eligibility checks. We compared the absolute movement from that point to the forecast horizon with an earlier control at the same UTC time, weekday, daylight-saving configuration and holiday status. Of 45 releases per pair, 24 EUR/USD events and 30 USD/JPY events had both eligible data and a matching control. The resulting sample describes these particular releases. The check uses midpoint movements before costs.

| After the first decision | EUR/USD | USD/JPY |
| --- | ---: | ---: |
| Median absolute movement, event / matched control | 17.00 / 7.43 pips | 8.38 / 7.50 pips |
| Continued the initial price move | 7 of 24 | 13 of 30 |
| Reversed / had a flat leg | 17 / 0 | 16 / 1 |

The EUR/USD sample still offered substantial movement at our entry time, but following the initial reaction usually picked the wrong side. USD/JPY showed a smaller descriptive difference in movement. Reversing the signal because of these counts would fit a new rule to the same outcomes. Actual execution costs, the limited matching and the missing event/control pairs also matter. [Event and control pairs with exclusions](../evidence/data-driven-context-timing-diagnosis-20261119.json)

## One experiment worth running

Start with **US headline CPI year-over-year** on both pairs. It is a common, timestamped USD shock. Earlier intraday research found that exchange rates respond rapidly to the unexpected component of announcements. That makes the return *after* the first eligible entry the quantity we need to measure. [Federal Reserve intraday study](https://www.federalreserve.gov/pubs/ifdp/2004/823/ifdp823.htm)

1. Obtain a point-in-time archive pairing each first-published figure with a timestamped pre-release consensus for exactly the same series, units and reference period. Record source availability and clock uncertainty. Count distinct releases before fitting. Use older development years to expand coverage. If consensus timestamps cannot be verified, stop the directional experiment.
2. Compare one benchmark using the initial FX response alone with one challenger adding the signed surprise (actual minus consensus, scaled using past releases only). Measure executable bid/ask returns from the first eligible decision at the original 60- and 30-minute horizons. Keep one observation per pair per release. Split chronologically by whole release date, keeping both pairs together. Freeze the comparison before looking at its results.
3. Require improved forward forecasting and positive net expectancy under the existing base and stressed costs, the existing minimum of 30 resolved opportunities and multiple forward blocks. Report uncertainty by announcement date and how much the largest dates contributed. If costs erase the advantage, one or two dates explain it, or the observations are insufficient, keep WAIT. A qualifying research result would still need the existing risk replay before promotion.

This diagnosis used development observations and the seven previously exposed replication weeks. Both reserved holdouts stayed sealed. It changed no model, risk setting or trading authority.

The [US CPI surprise study](cpi-surprise-study.md) reports the subsequent test using dated consensus forecasts and first-release values.

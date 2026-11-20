# January 2024 retests versus first touches

**Decision: insufficient eligible sessions.** We checked the previously exposed January development month. Neither pair had the 20 earlier comparable sessions needed to identify stable conditions at a decision time. The simulation therefore had no admissible first touch or confirmed retest. Base-cost and doubled-cost net expectancy, the difference between the two methods and uncertainty about that difference are undefined. This result says nothing about which setup would have made money.

## What the clocks established

The native bid/ask archive passed the research-clock checks on **22 of 23 January weekdays for each pair**. January 1 lacked observations. At fixed Tokyo, London and New York hours, independent GMO FX bid candles supported the unshifted UTC alignment. On admitted January dates the median same-minute return correlation was 0.996 for each pair. HistData and the Dukascopy archive contain nearly identical ticks in January. Their agreement checks timestamp conversion but cannot supply independent evidence of subsecond broker latency. Use the original millisecond timestamp at every simulated fill, with the existing 250 ms availability delay, two-second quote-age cap and three-pip spread ceiling. This is a winter result for specified development dates. [Clock checks, sources and reproduction](stable-quote-clock.md)

## What the calendars established

We examined time-stamped public agendas from the Fed, ECB and BoJ, US and local release schedules, advance bank outlooks, and digest-verified copies of the weekly Forex Factory calendar. Only the information already published by each decision time could admit a session. Date-only releases, unknown event endings, uncovered categories and the full planned holding period all affect eligibility. The source ledger records exact intervals, vetoes and publication times by pair. [Calendar ledger](../evidence/stable-calendar-january-2024.json) · [Archived calendar cross-check](../evidence/stable-calendar-vintage-crosscheck.json)

Two examples show why an old calendar page needs an edition date as well as event times. The surviving January 19 Scotiabank PDF was modified on January 23 and cannot clear the earlier part of the week. An independent January 21 calendar listed the German Bundesbank monthly report for January 24 but labeled the time tentative. Using its displayed timestamp as a precise event time would incorrectly admit part of the affected trading day. Dated official and bank records do establish some usable intervals, including portions of January 22. The Fed Board calendar alone cannot certify the speaking schedules of all regional Reserve Bank presidents. [January 21 capture](https://web.archive.org/web/20240121073242id_/https://www.forexfactory.com/calendar/) · [Fed Board calendar](https://www.federalreserve.gov/newsevents/2024-january.htm)

## How the comparison was decided

| January development measure | EUR/USD | USD/JPY |
| --- | ---: | ---: |
| Five-minute decision times in the union of named sessions | 6,072 | 6,072 |
| Decision times with calendar clearance through the full holding window | 324 | 168 |
| Also within verified quote-clock dates and open session hours | 318 | 168 |
| Most prior comparable covered dates available at the same local five-minute slot (20 required) | 3 | 0 |
| Admissible decisions after the stability requirement | 0 | 0 |
| Simulated entries, first touch / confirmed retest | 0 / 0 | 0 / 0 |
| After-cost advantage of confirmation, base / doubled costs | Undefined / undefined | Undefined / undefined |

These are five-minute checks, and neighboring checks can share almost their entire holding window. They are not counts of independent setups. EUR/USD had some documented advance coverage on four December dates, but the admissible portions of those dates did not all cover the same local time. The strongest same-slot support in the January screen was three earlier dates. USD/JPY had a usable portion of January 22, with no earlier matching covered slot. The separate interval calculation reproduced both counts. [Independent check](../../tools/research/stable_retest_verify.py)

The plan was committed before evaluating strategy outcomes. Both arms start from the same known level. The control considers the first native quote that returns to its zone. The challenger also requires a closed M15 bar confirming the level held. Each simulated fill needs a subsequent eligible bid/ask. An uptrend, downtrend or box receives its own label. Both arms use the same risk, exposure and cost rules, the same pair-specific maximum holding period, and the same coverage mask. [Frozen plan](../evidence/stable-session-plan-20261119.json)

For each five-minute decision boundary, we first checked whether a position could remain in documented calendar-clear, quote-clock-verified and open hours for its full maximum holding period. We then counted earlier distinct dates with clock and calendar coverage at the same local five-minute slot and the same set of open centers. This count is an **upper bound** on usable warmup. Missing quotes and actual five-minute bar quality can only reduce it. Once that ceiling fell below 20 for every cutoff, price or cost calculations could not create an eligible trade. [Coverage by pair, date and session](../evidence/stable-session-eligibility.json) · [Per-arm results](../evidence/stable-session-comparison-admission.json)

The most direct way to complete the economic test is to fill the **advance-calendar history** for the same local hours. The missing records concern regional and national policymakers' scheduled appearances as well as changes to event timing. Verify an archive against known omissions and reschedulings before using it to clear additional dates, then rerun the same pair-specific admission calculation and score the original arms on any grants. An absent agenda entry cannot count as a clean session. Additional quote ticks on an already covered date cannot add a distinct warmup date.

### Reproduce

From the isolated research checkout set the Python import path to the repository and its `src` directory. The calendar reconstruction uses `pypdf`, and native clock reconstruction uses the isolated research installation of PyArrow. The sources and fingerprints for each stage are in the linked receipts.

1. Reproduce the clock receipt using the [clock instructions](stable-quote-clock.md). Verify the calendar ledger with `python -m tools.research.stable_calendar` against its registered public documents. The supplemental public capture index and first snapshot per indexed UTC date can be retrieved with `python -m tools.research.stable_calendar_vintages --limit 0`. Its `--report` option checks cached payload digests. For this run 88 captures verified out of 89 selected UTC dates.
2. Run `python -m tools.research.stable_session_gate --write` to join the two ledgers to the frozen decision grid. The resulting receipt binds both source receipts and the plan by SHA-256.
3. Run `python -m tools.research.stable_retest_admission --output docs/evidence/stable-session-comparison-admission.json`. The first-touch and retest means remain null when no opportunity was eligible. A nonempty result would require the governed replay and its fill and risk journals before an economic verdict.

The historical and prospective holdouts stayed sealed. The study used no broker connection, placed no orders, and changed no risk limits.

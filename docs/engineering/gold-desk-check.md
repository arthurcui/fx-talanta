# Desk check: can a gold (XAUUSD) strategy survive retail costs? (2026-12-09)

**Scope.** The owner trades only EUR/USD, USD/JPY and gold, and no futures. The
[futures desk check](futures-trend-desk-check.md) is therefore out of scope.
EUR/USD and USD/JPY were covered by rule research up to R-04, and nothing passed
after costs. See [research-screening.md](research-screening.md). Gold has never
been tested in this repo: there is no dataset, batch or symbol scale for XAUUSD.
This is a desk check only. Nothing has been fetched, coded or registered.

**Short answer.**

- **Spread cost is not the obstacle for gold.** Relative to typical moves, a gold
  round trip costs 2–6 times less than the USD/JPY gotobi trade did.
- **The obstacles are overnight financing and decay of published effects.**
- **Holds of a week or more:** financing takes most of any plausible edge.
- **Seasonal effects:** too small, and mostly gone.
- **The one effect large enough to test:** the intraday session split. Gold tends
  to fall in US hours and rise in Asian hours, and it can be traded without
  paying any swap. Its real long-run size is unknown. The case for it rests on
  one bear-market year (2026) and on academic work that says it has weakened.
  It deserves one preregistered test on pre-2026 data, and nothing more yet.

## 1. Broker costs for XAUUSD

Public pages were read 2026-12-09 to 2026-12-10, around 00:15–03:22 UTC. No logins.
Gold was about $3,800/oz, so 1 bp ≈ $0.38.

| | FOREX.com Canada (current broker, MT5) | CMC Markets Canada ("Gold - Cash") | OANDA Canada | IBKR |
|---|---|---|---|---|
| Spread | live $0.90 and $1.13 at ~00:17 UTC (thin Asian hour); "from 0.1 points"; no typical-spread table for gold | min $0.20; live $0.20 | live $0.41; BrokerChooser (third-party): 0.38 | spot gold and gold CFDs **not offered to Canadian residents** |
| Commission | none on metals, Standard or RAW | none | not stated | – |
| Overnight financing | product page: long −8.12 / short +4.61, **units not stated**; "institutional rollover rates", markup not published | **long pays 5.53%/yr, short pays 3.02%/yr** | tom-next plus an admin fee (not published for gold) | – |
| Triple swap | Wednesday, 5 pm ET; no swap on trades closed intraday | Wednesday, 5 pm ET | Wednesday | – |
| Margin | 20% (USD account) / 22% (CAD) | 5.09% tier 1 (may not be the Canadian rate, unverified) | 22% | – |
| MT5 | yes | offered; gold on MT5 not confirmed | no MT5 in Canada | – |
| Hours | Sun 6 pm – Fri 5 pm ET, daily break 5–6 pm ET | Sun 18:00 – Fri 16:59 | Sun 5 pm – Fri 5 pm NY | – |

**Round-trip cost assumed below** (spread plus $0.20 of slippage):
- **CMC:** $0.40–0.50, about 1.1–1.3 bp.
- **FOREX.com:** $0.70–1.33, about 1.8–3.5 bp. The top of this range comes from two thin-hour samples. The daytime spread has not been measured.

**Financing, relative to what futures-based studies already net out.** Assume a
USD rate of 3.9% and a gold lease rate of about 0.5% (lease unverified). Against
that, CMC's markup is:

| CMC position | Markup |
|---|---|
| Long | 2.1%/yr |
| Short | 6.4%/yr |
| Long and short half the time each | 4.3%/yr |

That is 0.16–0.25 Sharpe of drag at gold's 17–27% vol. FOREX.com's gold swap
cannot be converted until its MT5 symbol specification is read: the units, and
the lot size.

## 2. Gold volatility

- **Long-run:** World Gold Council (WGC) puts gold's 20-year average 30-day realised vol at 17%, normally in a 10–18% band.
- **2026:** vol went above 50% around the January peak ($5,595 intraday on 29 Jan). It was still under 30% in June.
- **Price:** about $3,760–3,780 on 7 Dec 2026.
- **Typical moves (arithmetic):**
  - at 17% vol: about $41/oz a day (107 bp);
  - at 27% vol: about $65/oz a day (170 bp).

## 3. Cost as a fraction of a typical move

Round-trip cost ÷ one standard deviation of the move over the holding period.
Long financing is added for overnight holds at CMC's 5.53%/yr. Vol is 17%.
Costs are lower relative to the move at 27% vol.

| Holding period | SD of move | CMC | FOREX.com (spread only) |
|---|---:|---:|---:|
| 1 hour | $8.5 | 0.05 | 0.08–0.16 |
| US session (~8 h, closed before 5 pm ET, no swap) | $29 | 0.014 | 0.024–0.046 |
| 1 day (one swap) | $41 | 0.024 | 0.017–0.033 + swap |
| 1 week | $91 | 0.049 | 0.008–0.015 + swap |
| 4 weeks | $182 | 0.091 | + swap |
| 3 months | $323 | 0.163 | + swap |

**Comparison with FX.** The R-04 USD/JPY gotobi trade cost about 1.43 pips against
a window SD of 16.2 pips, about 0.09 SD. A gold session trade costs 0.014–0.046
SD. That is the real difference gold offers. For holds beyond a few days,
financing, not spread, becomes the cost that matters.

## 4. What the published evidence supports

| Idea | Evidence | Verdict against these costs |
|---|---|---|
| **Single-asset trend on gold** (multi-week holds) | Time-series momentum is positive in gold in Moskowitz/Ooi/Pedersen (2012) and Hurst/Ooi/Pedersen (2017). Per-asset gross Sharpe averages about 0.4, and gold's own figure is not extractable. | **Fails.** Gross 0.3–0.4, minus 0.16–0.25 of CMC financing markup, leaves about 0.1–0.2 on a single asset. At Sharpe 0.15, t-stat 2 needs about 180 years. |
| **Seasonality** (January, autumn) | Baur (2013): Sep/Nov positive in 1981–2010. Potrykus & Augustynowicz (2024): that **reversed after 2010**. WGC: January +1.79% vs 0.63% average, significant only at 90%. | **Fails.** About 1% excess once a year against a 4.9% monthly SD. A month of long financing (0.45–0.7%) takes about half of it. |
| **Day-of-week, turn-of-month, London fix** | Monday effect gone. Turn-of-month evidence is promotional only. Fix leakage (Caminschi & Heaney 2014) ended with the 2015 LBMA auction. | **Fails or untradeable.** |
| **FOMC / CPI / payrolls drift in gold** | No gold-specific academic study found. | Unknown. Not a candidate on current evidence. |
| **Session split** (fall in US hours, rise in Asian hours; overnight positive, day negative) | Blose & Gondhalekar (2014): COMEX 1985–2012, overnight significantly positive and day negative, but "weakened substantially" in GLD. Blose, Gondhalekar & Kort (2018): holds across gold markets, "economically important even with transaction costs" (sizes not seen). StoneX (16 Nov 2026, practitioner): 2026 to mid-November, Asia +3.4%, Europe −0.9%, US −28.1%, about −13 bp per US session. | **The only candidate.** See below. |

**Session-split arithmetic** (US session SD about 76 bp at 17% vol, 120 bp at 27%):

| Mean per US session | Cost | Net Sharpe (250 sessions/yr) | Years of data for t = 2 |
|---:|---:|---:|---:|
| 13 bp (2026 rate) | 1.1–3.5 bp | 1.3–2.5 | 0.6–2.6 |
| 5 bp | 1.1 bp (CMC) | 0.5–0.8 | 6–15 |
| 5 bp | 3.5 bp (FOREX.com, thin-hour spread) | 0.2–0.3 | 40–100 |

- **If the 2026 rate held in the long run,** this would be a strong edge.
- **If the long-run effect is nearer 5 bp,** it only works at CMC-level spreads, and it is marginal at FOREX.com.
- **The 2026 numbers cannot count as evidence for the test,** because they suggested the idea. Gold fell from $5,595 to about $3,780 in that year, so a short-in-US-hours rule was helped by the trend.

## 5. What a test would need

This is not authorized. It is listed for the owner's decision.

1. **Data.**
   - Intraday XAUUSD history from about 2008 to 2025, for example from Dukascopy, which is free.
   - The repo's fetcher would need an XAUUSD symbol scale. That is a code change to the data layer, not to the screener or candidate modules.
2. **One preregistered hypothesis, fixed before any data is read:**
   - short XAUUSD over a fixed US-hours window;
   - optionally, long over a fixed Asian window;
   - flat before 5 pm ET, so no swap is ever paid;
   - fixed sizing;
   - no parameter search.
3. **Data split.**
   - Development and validation inside 2008–2021.
   - Holdout 2022–2025, sealed.
   - All of 2026 excluded, because it generated the idea.
4. **Broker facts to confirm first.**
   - FOREX.com's XAUUSD MT5 specification: lot size, minimum volume, swap units.
   - FOREX.com's daytime gold spread.
   - Whether CMC offers gold on MT5.
5. **Pass condition, set in advance:**
   - net of the measured broker cost, t ≥ 2 in development;
   - the same sign in validation.
   - Otherwise gold closes the same way FX did.

## Not verified

- **FOREX.com:**
  - MT5 lot size and swap units;
  - daytime gold spread;
  - whether RAW gold spreads differ from Standard.
- **CMC:**
  - the 5.09% margin as the Canadian rate;
  - why its quote sat about $9 above the other two brokers' (its "Gold - Cash" may not be pure spot).
- **Gold lease rate:** 0.5% assumed.
- **Gold-specific trend Sharpe:** not extracted from the papers.
- **Size of the session effect:** the 2018 paper's figures were not seen, and the 2026 split is from a practitioner source.

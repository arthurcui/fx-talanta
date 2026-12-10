# Desk check: self-run futures trend-following (2026-12-09)

> **Out of scope (owner, 2026-12-09):** the owner trades only EUR/USD, USD/JPY
> and gold, and does not trade futures. Kept as a record only; see
> [gold-desk-check.md](gold-desk-check.md).

**Question.** After FX rule research closed (see the status section of
[research-screening.md](research-screening.md)), could a self-run, diversified
futures trend-following system at IBKR Canada earn enough after costs to be
worth building? This is a desk check only. No data has been bought, no code
written and nothing registered. A build goes ahead only if these numbers clear
a target return and a capital limit that the owner sets first.

**Short answer.** Costs and data are not obstacles. The obstacles are **capital**
and **what trend-following realistically earns**:

- below about **$250k** the account cannot hold a diversified set at one
  contract per instrument;
- a realistic expectation is about **4–8% a year over cash at 20% volatility**,
  with a median worst drawdown of about **−40%** over ten years and long flat
  stretches. The 2011–2019 SG Trend index was flat for nine years (+5.1% in
  total, cash included).

## 1. What published trend-following has earned since 2000

| Source | Period | Basis | Result |
|---|---|---|---|
| SG Trend Index (10 largest trend CTAs) | 2001–2025 | net of all fees, incl. T-bill interest | CAGR 5.1%, vol 12.9%, excess over T-bills about 3.3% (Sharpe about 0.26) |
| same, by sub-period | 2001–2010 / 2011–2019 / 2020–2025 | same | 8.4% / 0.55% / 6.9% a year |
| same | Mar 2015–Apr 2021 | same | worst drawdown −20.7% |
| Hurst, Ooi & Pedersen (2014) | 2000–2013 | simulated, after costs, net of 2/20 | 7.9% a year at 9.6% vol, Sharpe 0.62 (11.3% gross of fees) |
| Sepp & Lucic (arXiv 2607.19497) | Dec 1999–Jun 2026 | simple trend systems on 84 futures, net of costs and 2/20 | Sharpe 0.47–0.55; SG Trend 0.47 on the same basis |
| Man AHL "Need for Speed" | 1995–2022 | simulated, after costs | Sharpe 0.40 (very fast) to 1.04 (slow) |
| AQR (secondary) | 2010–2018 vs since 2000 | SG Trend | Sharpe 0.05 vs 0.28 |
| Bhardwaj, Gorton & Rouwenhorst | 1994–2012 | CTA database | 6.1% excess gross of fees; not significant net of fees |

SG Trend annual returns (%), net, from curvo.eu and cross-checked against Meketa:

`2001 −0.1, 2002 +26.1, 2003 +11.9, 2004 +2.7, 2005 +0.8, 2006 +8.3, 2007 +8.6,
2008 +20.9, 2009 −4.8, 2010 +13.1, 2011 −7.9, 2012 −3.5, 2013 +2.7, 2014 +19.7,
2015 +0.0, 2016 −6.1, 2017 +2.2, 2018 −8.2, 2019 +9.2, 2020 +6.3, 2021 +9.2,
2022 +27.4, 2023 −4.1, 2024 +2.6, 2025 +2.4`

**Working assumption for a self-run system: Sharpe 0.2–0.4 after costs, 0.3
central.** A self-run system pays no 2/20 fees, which adds back roughly 2–4
points a year. Against that:

- it would trade 10–16 micros, not 50–84 markets, so it has fewer independent
  bets;
- one-contract rounding adds tracking error;
- published simulations carry backtest optimism.

The returns are concentrated in a few crisis years (2002, 2008, 2014, 2022).

## 2. Contracts and trading costs at IBKR Canada

Prices, fees and margins were read on 2026-12-09 from the CME, CBOT, COMEX,
NYMEX and Eurex product pages and IBKR's Canadian commission and exchange-fee
pages. IBKR Canada uses the same US futures schedule as IBKR LLC.

- **Commission:**
  - e-micro group (MES, MNQ, M2K, MYM, 10Y, MTN, MGC, SIL, MCL, MNG, micro ags): $0.25 a side;
  - micro FX: $0.15;
  - standard contracts (ZN, ZF, ZT, mini ags): $0.85.
- **Exchange fees are passed through on Fixed pricing as well:**
  - MES, MNQ, M2K: $0.353;
  - MYM: $0.35;
  - micro FX: $0.24;
  - MGC, MHG: $0.70;
  - MCL: $0.60;
  - micro ags: $0.50;
  - ZN: $0.80.
- **NFA fee:** about $0.01.
- **Sales tax:** GST/HST may apply to the commission part.
- **Example:** MES costs $0.61 a side, about $1.23 a round turn. That is about
  one tick.
- The USD-base FX micros (M6J, M6C, M6S) were delisted in October 2023. The
  current yen, CAD and CHF micros are MJY, MCD and MSF.

**Cost in Sharpe units.** Cost per round trip = fees on both sides plus one
full spread. Spreads assumed:

- 1 tick on liquid contracts (a third-party claim for MES and MNQ);
- 2 ticks on thin contracts (an assumption, not measured).

Annual cost = 8 trend round trips a year plus the roll count. It is divided by
the dollar risk of one contract (notional × an assumed long-run volatility; vols
are rough assumptions, not measured).

| Contract | Annual risk / contract | Round trip | Cost, Sharpe/yr | Volume 8 Dec |
|---|---:|---:|---:|---:|
| MES | $6,170 | $2.48 | 0.005 | 1,350,535 |
| MNQ | $11,790 | $1.73 | 0.002 | 3,278,628 |
| M2K | $3,010 | $1.73 | 0.007 | 59,272 |
| MYM | $4,060 | $1.72 | 0.005 | 100,031 |
| FDXS | $5,100 | $1.96 | 0.005 | 17,567 |
| ZN / ZF / ZT | $6,360 / $4,160 / $3,670 | $10.83–18.95 | 0.031–0.036 | 480k–700k |
| MGC | $6,880 | $2.92 | 0.006 | 268,946 |
| SIL | $13,880 | $6.92 | 0.006 | 53,457 |
| MHG | $3,120 | $5.62 | 0.023 | 6,980 |
| MCL | $2,900 | $2.72 | 0.019 | 75,011 |
| MNG | $2,170 | $3.92 | 0.036 | 14,248 |
| M6E | $1,090 | $2.05 | 0.023 | 17,191 |
| M6A / M6B / MCD | $420–660 | $2.05–2.80 | 0.04–0.08 | 2,500–5,100 |
| MJY / MSF | $780 / $1,170 | $3.30 | 0.03–0.05 | under 1,000 |
| 10Y yield / MTN | $950 / $970 | $3.12 / $4.25 | 0.04 / 0.05 | 475 / 166 |
| Micro ags MZC / MZS / MZW | $460–1,150 | $6.52 | 0.08–0.19 | under 420 |
| Mini ags XC / XK / XW | $910–2,300 | $6.34 | 0.04–0.09 | 370–1,120 |

**Result: costs pass.** On liquid contracts costs take 0.002–0.04 Sharpe a
year, against an expected 0.3. The micro grains, MCD and the thin rate micros
cost more (0.05–0.19) and trade a few hundred lots a day. They should be left
out. "Volume" is one day's all-months figure, not an average.

## 3. Capital needed

**The binding constraint is contract size.** A trend system scales each
position by forecast strength. To do that at all, the average position needs to
be at least one contract. Carver suggests four.

For each instrument, average risk is capital × target vol × diversification
multiplier ÷ number of instruments. The table counts how many instruments clear
one contract on average, taken in order of smallest contract risk. It assumes a
diversification multiplier of 1.9–2.3, which is optimistic for the FX-heavy
small sets.

| Capital (USD) | Instruments at 20% target vol | What they are |
|---|---:|---|
| $25k | 4 | MCD, M6B, M6A, M6E: four FX crosses on one dollar factor |
| $50k | 6 | the above plus MNG, XK |
| $100k | 10 | adds MCL, M2K, MHG, ZT. Still no S&P, gold or 10-year bond position |
| $150k | 12 | adds MYM, ZF |
| $250k | 16 | adds FDXS, MES, ZN, MGC: a reasonably diversified set |
| $500k | 17 | adds MNQ |

- A sensible 12-instrument core set at 20% vol needs about **$200k** for one
  contract on average, driven by MGC.
- At Carver's four contracts it needs about **$790k**.
- Initial margin on such a set is a fraction of capital: MES $3,268, MGC
  $3,873, ZN $2,157, M6E $334. **Margin is not the constraint; position
  granularity is.**

## 4. Data cost

| Source | Price | Coverage |
|---|---|---|
| Norgate futures | $270 / 12 months ($148.50 / 6) | about 100 markets on 11 exchanges, mostly from about 1980; individual contracts plus adjusted continuous series |
| CSI Unfair Advantage | $60–200 one-off plus $398–899 a year | 10–30 years depending on tier; inactive futures not included |
| Databento | $125 free credit; OHLCV-1d $190/GB | CME-group daily data from about 2010, all contracts (too short for trend) |
| Barchart Premier | $239.95 a year | daily data from 2000; download caps |
| Nasdaq Data Link CHRIS | free | deprecated around August 2024, no longer updated |

**Result: data passes.** Norgate at about $270 covers the full-size history
that the micros (mostly listed in 2019 or later) do not have.

## 5. What the owner can expect, in numbers

Simulated over ten years at 20% target vol, using normal monthly returns. That
understates fat tails.

| Sharpe | Excess over cash (arith.) | Median worst drawdown | P(worst DD < −30%) | P(behind cash after 10 yrs) |
|---:|---:|---:|---:|---:|
| 0.2 | 4% / yr | −44% | 88% | 38% |
| 0.3 | 6% / yr | −41% | 83% | 26% |
| 0.4 | 8% / yr | −38% | 76% | 17% |

At 12–15% vol, returns and drawdowns scale down roughly in proportion: −25% to
−30% median worst drawdown, 3–5% excess at Sharpe 0.3. Cash interest on the
account comes on top.

- **Off-the-shelf comparison.** Managed-futures ETFs exist with fees of roughly
  0.75–1% a year (unverified today). A self-run system saves that fee. On
  $250k the saving is about $2–2.5k a year, less about $270 of data, and the
  system has to be built and run.
- **Not advice.** This is a feasibility check of a system to build, not
  investment advice.

## 6. Decision gates for the owner

A build (data purchase, then a preregistered backtest) goes ahead only if
**all** hold:

1. **Capital:** the owner is willing to commit about **$250k or more** to the
   strategy. Below about $100k it would be an FX-concentrated handful of
   contracts, not trend-following.
2. **Target return:** the owner's target excess return over cash is at most
   about **6% a year at 20% vol**, or about 4% at 13% vol. A target of 10% or
   more a year over cash fails the check.
3. **Tolerance:** the owner accepts a likely −30% to −45% drawdown and the
   possibility of a flat decade. About a 1-in-4 chance of trailing cash after
   ten years at Sharpe 0.3.

If any gate fails, the recommendation is not to build.

## Not verified

- **Spreads:** not measured.
- **Contract vols:** assumed, not computed.
- **Volumes:** a single day's figures.
- **Fees not confirmed:**
  - the SIL exchange fee (assumed equal to MGC's);
  - MHG's commission bucket ($0.85 assumed).
- **ETF fees:** quoted from memory.
- **Unquantified:** the effect of one-contract rounding on the realised Sharpe.

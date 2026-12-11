# Manual trading toolkit (EUR/USD, USD/JPY)

Built 2026-12-10 at the owner's request, after rule research on these pairs was closed
(see [research-screening.md](research-screening.md), "Status: research closed"). It
supports trading by hand. It does not pick trades, claim an edge, connect to a broker or
place orders. Code: `src/fx_talanta/toolkit/`; tests: `tests/test_toolkit.py`.

Run it from the repo with the project Python:

```
python -m fx_talanta.toolkit plan EURUSD --balance 20000 --risk 0.5 --entry 1.0850 --stop 1.0825 --target 1.0900
python -m fx_talanta.toolkit open EURUSD --balance 20000 --risk 0.5 --entry 1.0850 --stop 1.0825 --setup "london breakout" --note "retest of Asia high"
python -m fx_talanta.toolkit close 1 --exit 1.0880 --pnl 61.20
python -m fx_talanta.toolkit news USDJPY --days 7
python -m fx_talanta.toolkit list
python -m fx_talanta.toolkit stats
python -m fx_talanta.toolkit limits
```

A CAD account adds `--account CAD --usdcad 1.38` (CAD per USD). The journal, limits and
extra events live in `.local/toolkit/` (git-ignored); `--journal` or the
`FX_TALANTA_JOURNAL` environment variable points elsewhere.

## What each part does

| Part | What it does | Source of its numbers |
| --- | --- | --- |
| Position sizer (`plan`, `open`) | Largest size in 0.01 lots whose loss at the stop, **spread included**, fits the risk %. Also shows spread cost in R, swap per night, and the win rate a target needs to break even. | Pip values from contract size. Spreads: FOREX.com Canada Standard MT5 M1 bar-close spreads, median by UTC hour, 2024-07 to 2025-06 (before the research holdout): EUR/USD 1.0 pip, USD/JPY 1.2 pips, 2.0 and 3.4 pips within an hour of the 17:00 New York rollover. Swap: FOREX.com rollover table of 2026-11-30. |
| Event check (`plan`, `open`, `news`) | Flags any scheduled event on the pair's currencies within 30 minutes either side, and lists what is coming in the next day. | Official calendars read 2026-12-10 (below). |
| Limits (`plan`, `open`) | Warns when a new trade would break a personal rule: risk per trade, daily loss, trades per day, open trades, losses in a row. The day starts at 17:00 New York. | Defaults 1%, 2%, 3, 2, 3; change them in `.local/toolkit/limits.json`. |
| Journal (`open`, `close`, `list`) | One CSV row per trade, results in R (the loss at the stop). | Your fills. Give the broker's net profit with `--pnl`; without it, profit is estimated from prices and leaves out swap. |
| Stats (`stats`) | Mean R with a 95% bootstrap interval, overall, by pair and by setup. Gives no verdict below 30 trades. | The journal. Same test the research batches used. |

`plan` ends in one line: OK, CAUTION (a size, spread, rollover or event warning) or
STOP (a personal limit is breached). These are warnings only; nothing is blocked.

## Event calendar

Read on 2026-12-10 from the issuers' own pages. The calendar runs to 2027-12-17; after
that the check says it has expired rather than reporting a clear calendar.

| Event | Dates | Time used |
| --- | --- | --- |
| US CPI (BLS) | 2026-12-10; 2027: Jan 13, Feb 11, Mar 10, Apr 13, May 12, Jun 10, Jul 14, Aug 11, Sep 14, Oct 14, Nov 10, Dec 10 | 08:30 New York |
| US jobs report (BLS) | 2027: Jan 8, Feb 5, Mar 5, Apr 2, May 7, Jun 4, Jul 2, Aug 6, Sep 3, Oct 8, Nov 5, Dec 3 | 08:30 New York |
| FOMC decision | 2027: Jan 27, Mar 17, Apr 28, Jun 9, Jul 28, Sep 15, Oct 27, Nov 17 | 14:00-15:30 New York (assumed; the page gives no time) |
| ECB decision | 2026-12-17; 2027: Feb 4, Mar 18, Apr 29, Jun 10, Jul 22, Sep 9, Oct 28, Dec 16 | 14:15-15:45 Frankfurt (assumed; the page gives no time) |
| BoJ decision | 2026-12-18; 2027: Jan 22, Mar 18, Apr 28, Jun 11, Jul 22, Sep 22, Oct 29, Dec 17 | 10:30-16:30 Tokyo (no fixed time) |

Sources: federalreserve.gov/monetarypolicy/fomccalendars.htm (last update 2026-12-09;
each date is tentative until confirmed at the previous meeting), ecb.europa.eu
press/calendars/mgcgc, boj.or.jp/en/mopo/mpmsche_minu, bls.gov
schedule/news_release/empsit.htm and cpi.htm.

Not included: speeches, testimony, GDP, PMIs, retail sales, Japanese data, holidays and
unscheduled news. Add any of them to `.local/toolkit/events.csv`:

```
date,start,end,timezone,currency,name
2027-01-20,10:00,11:00,America/New_York,USD,Fed chair testimony
```

## Limits of this toolkit

- Spreads are medians. Around news and the rollover they can be many times wider.
- Swap rates are a dated snapshot; they move with central-bank policy.
- Slippage beyond the spread is not counted in the size.
- Stats tell you whether results so far are distinguishable from luck. With 30 trades
  only a large edge shows up; 100 or more is far more reliable.

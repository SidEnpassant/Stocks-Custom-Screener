# PRIMESECU (Prime Securities Limited): F — Above cloud, 3rd loading, scan date 2026-12-14

## Chart read

Close **302.95**, up 2.75% on the day. Score 55.72, streak 1 day in this state, no flags
and no rejection reasons.

The three Supertrends:

| Line | Colour | Value | Bars since flip |
|---|---|---|---|
| ST1 (10, 1) | **red** | 308.32 | 5 |
| ST2 (11, 2) | green | 294.28 | 31 |
| ST3 (12, 3) | green | 280.82 | 26 |

`last_turned` is 3, so ST3 was the most recent of the two to turn green, 26 bars ago.
The fast line went red five sessions back and now sits **above** the close at 308.32 —
that red line is the thing that has to flip for this setup to complete, and price has
to get through 308.32 to do it.

Cloud: top 287.11, bottom 285.15, thickness **0.65%** of price — very thin. Price is
**5.23% above the cloud top**, so the breakout happened a while ago and this is not a
fresh cloud entry. Tenkan 312.00 and kijun 307.68 are both **above** the close, which is
the same overhead band as the red ST1.

Checks: **5 of 6 passed**, but read that carefully. Checks 5 and 6 only apply to setups
A/B/C/I/J and D/E respectively, so for an F both are automatic passes. Of the four that
actually apply, **three passed and one failed**:

- chk1 TK — pass (tenkan 312.00 > kijun 307.68)
- chk2 future cloud green — pass
- **chk3 Chikou clear — FAIL.** The close is not above both the close and the cloud top
  from 25 bars back. This is the one real failure.
- chk4 kijun not falling — pass

**Resistance:** 307.68 (kijun), 308.32 (red ST1), 312.00 (tenkan) — three levels stacked
within five rupees, then 332.00 (the 63-day and 252-day high, set 2026-12-02).
**Support:** 294.28 (ST2), 287.11 (cloud top), 285.15 (cloud bottom), 280.82 (ST3).

`room_pct` is 9.59 — the ceiling used by the score is only about 9.6% above here.

## News and announcements (last 90 days)

From NSE's corporate filings for PRIMESECU (all four in the window, nothing else filed):

- **2026-11-26** — Corporate presentation filed under "General Updates".
  [PDF](https://nsearchives.nseindia.in/corporate/PRIMESECU_26112026183214_Corporate_Profile_-_Stock_Exchange___signed.pdf)
- **2026-11-25** — Newspaper publication: special window for transfer and
  dematerialisation of physical securities.
  [PDF](https://nsearchives.nseindia.in/corporate/PRIMESECU_25112026143448_20261125_-_Regulation_30_-_Newspaper_Publication_of_Special_Window.pdf)
- **2026-11-20** — Allotment of **40,000 equity shares under ESOP/ESPS**. Against
  34,015,325 shares issued, that is 0.12% dilution — immaterial.
  [PDF](https://nsearchives.nseindia.in/corporate/PRIMESECU_20112026191125_20261120_-_Regulation_30_-_Allotment_of_Equity_Shares_under_ESOS.pdf)
- **2026-11-16** — Newspaper publication.
  [PDF](https://nsearchives.nseindia.in/corporate/PRIMESECU_16112026122314_Letter__1_.pdf)

No order wins, no results, no rating actions, no management changes. Nothing here
explains or contradicts the chart.

## Results and events ahead

I could not establish the next results date from a source I was able to open. NSE's
financial-results feed for this symbol returned nothing newer than the Q3 FY25 filing
broadcast on 2025-03-21, which is stale, so I am not quoting recent quarterly figures.

What can be stated from the rules rather than a guess: Q3 FY27 (quarter ending
2026-12-31) results must be filed within 45 days of the quarter end under SEBI LODR
Regulation 33, i.e. **by about 14 February 2027**. That is outside a short-term trade
opened now, but check the exchange for the exact board-meeting date before holding
into February.

The special window for dematerialisation of physical securities (filings of 25 and 16
November) is an administrative exercise, not a corporate action with an ex-date.

## Red flags

**Liquidity is the serious problem here, and it is worse than the scanner's filters catch.**

- `turnover_avg20` is **₹2.55 crore** a day, which cleared the main-board liquidity
  minimum, so no `ILLIQUID` rejection fired. But the individual days are alarming:
  **1,416 shares on 2026-12-10** (about ₹4.2 lakh), 6,602 on 12-11, 9,471 on 12-07.
- As this was written on 2026-12-15 at 10:53 IST, the day's volume was **4,378 shares**
  — total value **₹13.58 lakh** — and the order book showed asks of 6, 4, 3, 8 and 4
  shares and bids of 5, 3, 18, 5 and 52 shares. Single-digit lots on both sides.
- NSE's own **impact cost is 0.38**, over three times ARTEMISMED's 0.11.
- The day's volume on the signal bar was **0.28× the 20-day average** (`vol_surge`), so
  this move up happened on *below-average* participation.

A ₹10,000 position is roughly 33 shares and would probably fill. Exiting in a hurry on
a bad day is the risk, not entering.

Other items:

- **Surveillance:** none. The scan's `flags` list is empty, and the scanner checks ASM
  and GSM from NSE's `reportASM` / `reportGSM` on every run.
- **Not in F&O** (`is_fno` false) and **not a member of any index** (`index_list` empty),
  so no passive bid underneath it.
- NSE returns **no P/E** for this symbol (`symbol_pe` null), so the usual valuation
  cross-check is unavailable.
- No `UNCONFIRMED_ADJ` or `BIG_GAP` flag, so the stored history needs no caveat.
- Price band 242.40–363.50 (±20%), so no tight circuit.

## Trade plan (for the owner to judge)

Assumptions, stated because they are defaults and not your instructions: capital
₹1,00,000 (`[simulation] start_capital_inr`), max loss per trade 2% = **₹2,000** (spec
section 20, question 6), and no more than a tenth of capital in one name
(`max_open_trades = 10`).

| | |
|---|---|
| Entry reference | next open; the 2026-12-14 close was 302.95 |
| Stop | close below the slow Supertrend at **280.82** |
| Risk per share | **₹22.13** (7.3% — wide) |
| Size by the 2% rule | 90 shares |
| Size by the 1/10 cap | **33 shares** ← the binding limit |
| Position | ₹9,997 |
| Loss if stopped | ₹730 + ₹37 costs = **₹767** |
| Round-trip cost | 0.37% of the position (`scanner/costs.py`) |
| First target | 332.00, the 52-week high — ₹29.05 up, **1.31× the risk** |

That reward-to-risk is the problem with this one. The stop is 7.3% away because the slow
Supertrend is far below, while the nearest meaningful resistance is only 9.6% above
(`room_pct`). You are risking ₹22 to make ₹29, and there are three resistance levels
(307.68, 308.32, 312.00) inside the first five rupees of the move.

**What past F setups on this stock did.** Over the full stored history there were 40
days classified F, of which 19 had the slow Supertrend green and below price, as today:

- reached +10% within 20 days: **14 of 19 (74%)**, median **8 days**
- closed below the slow Supertrend first: 4 of 19 (21%), median day 12
- **median 20-day return: −1.83%**

Note the contradiction, because it is the whole point. Three quarters of them touched
+10%, and the median one was still *down* after 20 days. Touching a target is not
reaching it when nothing takes profit. This is the same effect the forward test found
across all picks, and `data/backtest/REPORT.md` found no out-of-sample edge over
2023–2026 with the money simulation down 40% while the Nifty gained 24%. These 19 cases
also overlap — consecutive days inside the same episode — so they are fewer independent
events than the count suggests.

## Verdict

**The chart is the least of the problems with this one.**

The setup itself is real and unbroken — two Supertrends green, price clear of a thin
cloud, no rejection, no surveillance, one check failed out of four that apply. On the
chart alone it is an ordinary, slightly tired F.

What makes it unattractive is everything around the chart:

1. **It cannot be traded at size, and may not be exitable in a hurry.** 1,416 shares in
   a full session on 10 December; 4,378 shares and single-digit lots on the book as this
   was written. Your ₹10,000 slot fits, but that is the ceiling, and the exit is the leg
   that gets expensive. Impact cost 0.38.
2. **The rise came on 0.28× average volume.** Fewer buyers than a normal day, not more.
3. **The reward shape is poor.** ₹22.13 of risk against a ₹29.05 move to the 52-week
   high is 1.31×, and three resistance levels — kijun 307.68, red ST1 308.32, tenkan
   312.00 — sit inside the first five rupees. The trade has to get through all of them
   to begin working.
4. **Its own history warns about the exit, not the entry.** 74% of comparable past F
   days touched +10%, and the median one was still down 1.83% after twenty days. The
   move tends to come and then go. Without a rule that takes profit, that history is a
   description of round trips.

Put plainly: the evidence does not support this as a short-term trade, and the reason is
liquidity and reward shape rather than anything the scanner flagged. The scanner is not
wrong to show it — F is what it is — but a state code is not an opportunity.

**What would change the picture:** a close above 312.00 that holds, on volume at a
multiple of the 20-day average rather than a fraction of it, with daily turnover staying
above the ₹2.5 crore average instead of collapsing to ₹4 lakh days. The fast Supertrend
flipping green would confirm it. None of that is true today.

This is an assessment of the evidence, not a recommendation. You make the decision.

## Sources

- NSE quote, PRIMESECU — https://www.nseindia.com/get-quotes/equity?symbol=PRIMESECU
- NSE corporate filings, PRIMESECU — https://www.nseindia.com/companies-listing/corporate-filings-announcements?symbol=PRIMESECU
- The four filing PDFs linked above, on nsearchives.nseindia.in
- `data/results/2026-12-14.parquet` — the scan row
- `data/history/PRIMESECU.parquet` — prices, volumes, the past-F study
- `scanner/costs.py`, `config.toml` — cost model and sizing defaults
- `data/backtest/REPORT.md` — the no-edge finding

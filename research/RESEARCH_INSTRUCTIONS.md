# Researching the owner's picks

**When the owner says "research my picks", do this.**

1. Read `research/queue.json`; take every request with status `"pending"`.
2. For each, read `data/results/<scan_date>.parquet` (that stock's row) and its history
   file `data/history/<SYMBOL>.parquet`.
3. Research on the web: news search, NSE/BSE corporate announcements, the results
   calendar, screener-type fundamentals pages. **Open every page you take a fact from
   and cite it.** If you cannot open a source, do not use the fact.
4. Write `research/reports/<scan_date>/<SYMBOL>.md` using the template below.
5. Set that request's status to `"done"` with `report_path`, or `"failed"` with `error`.
   `scanner/research_queue.py` has `mark_done()` and `mark_failed()` for this; use them
   rather than editing the JSON by hand.

**Never give buy or sell instructions.** Present facts, risks and a plan the owner can
judge. He makes every decision himself.

## Things this project already knows, which you should not contradict

- The backtest found **no out-of-sample edge** over 2023–2026, and the money simulation
  lost 40% while the Nifty gained 24%. If a report reads like a recommendation, it is
  wrong. See `data/backtest/REPORT.md`.
- **Rights issues and demergers are not price-adjusted** in the stored history, because
  no free NSE file gives the ratio. If a chart gap looks inexplicable, check the stock's
  flags for `UNCONFIRMED_ADJ` and `BIG_GAP` before blaming the data.
- Penny and SME names have thin books and circuit limits. A backtest number for them is
  optimistic even with slippage.
- The stored numbers are reproducible from `data/` alone. If a figure in your report
  cannot be traced to a file there or to a cited page, leave it out.

## Template

```markdown
# <SYMBOL> (<name>): <setup code and name>, scan date <date>

## Chart read
Setup, which Supertrend turned last and when, cloud position and distance, checks passed
(list the failed ones), nearest resistance levels (prior highs) and support (slow ST,
cloud bottom, kijun).

## News and announcements (last 90 days)
Dated bullet list with sources.

## Results and events ahead
Next results date, AGM, ex-dates, lock-in expiries (SME/IPO).

## Red flags
Surveillance (ASM/GSM), promoter pledging, auditor changes, upper-circuit pattern on low
delivery, SME liquidity, unconfirmed price adjustments. "None found" if none.

## Trade plan (for the owner to judge)
Entry reference (next open), stop (close below slow ST at <value>), first target
(nearest resistance or 2x risk), risk per share, position size for Rs <budget> with max
loss Rs <x> (from config), how many days similar past setups on this stock took.

## Sources
Every URL used.
```

## Notes on filling the template

- **Chart read** comes from the results row: `state_code`, `last_turned`,
  `st*_bars_since_flip`, `dist_top_pct`, `cloud_thickness_pct`, `chk1`–`chk6`,
  `tenkan`, `kijun`, `room_pct`. Nothing there needs a web search.
- **Max loss per trade** defaults to 2% of capital (spec section 20, question 6): with
  `[simulation] start_capital_inr` at ₹1,00,000 that is ₹2,000 until the owner says
  otherwise. State the assumption in the report.
- **Position size** should use the real cost table in `scanner/costs.py`, not a round
  percentage — on a ₹10,000 slot the round trip is about 0.39%, and the flat ₹15.34 DP
  charge dominates small positions.
- If the queue is empty, say so and stop. Do not pick stocks yourself: the owner chooses
  what gets researched.

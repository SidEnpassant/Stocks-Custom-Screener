# NSE Supertrend + Ichimoku Scanner v2: Build Specification

> **For Claude Code:** this file is the complete specification. Build it phase by phase (section 17).
> Before writing code for a phase, re-read the sections that phase references.
> Stop at the end of every phase, run its tests, show the owner the results, and wait for a "go" before starting the next phase.
> Never invent data URLs or column names: every item marked **VERIFY** must be checked against the live source first (section 18).

Owner: Sid (Kolkata). Swing/positional investor in Indian equities (NSE). Trades from the daily chart.
Machine: Windows laptop (win32, x64). Plan written: 9 Dec 2026.

---

## Contents

0. How to use this spec with Claude Code
1. Goal, scope and non-goals
2. Owner's settings (fixed inputs)
3. Tech stack and environment
4. Repository layout
5. Configuration file
6. Data layer
7. Indicator engine (exact formulas)
8. State classifier: the full state map and setups
9. Confirmation checklist, rejections and flags
10. Scoring and ranking
11. Scan outputs and storage schemas
12. Dashboard
13. Scheduling and catch-up
14. Backtest (signal study)
15. Real-life trading simulation
16. Claude research on picked stocks
17. Build phases, tasks and acceptance criteria
18. Testing plan (complete)
19. VERIFY list, risks and known pitfalls
20. Open questions (defaults in use until answered)
21. Glossary

---

## 0. How to use this spec with Claude Code

1. Put this file in the project root as `BUILD_SPEC.md`.
2. Create `CLAUDE.md` in the root containing exactly:
   ```
   Read BUILD_SPEC.md before any work. Build one phase at a time (section 17).
   After each phase: run `pytest -q`, show results, and wait for the owner's "go".
   Never use Yahoo Finance, Telegram, broker APIs, or any paid API.
   Every number the scanner shows must be reproducible from data/ files alone.
   Keep all thresholds in config.toml; no magic numbers in code.
   ```
3. Start Claude Code in the project folder and say: **"Start phase 1 from BUILD_SPEC.md."**
4. At each phase end, check the acceptance criteria yourself (they are written so a non-programmer can check them).
5. The existing v1 project (`scanner.py`, `test_scanner.py`, `.github/workflows/daily-scan.yml`) keeps running until phase 4 replaces it. v1's `supertrend()` and `ichimoku()` are the starting point for section 7, but both have known differences from TradingView that phase 2 must fix (section 7.4).

---

## 1. Goal, scope and non-goals

**Goal.** Every evening after NSE closes, scan **every** stock listed on NSE (main board EQ/BE/BZ **and** SME/Emerge), place each stock into exactly one cell of a state map built from 3 Supertrends and the Ichimoku cloud, and show **all** matching stocks on a local dashboard with charts, scores, flags, history, backtest results and (on request) a research report written by Claude.

**The owner's method.** Three Supertrends (10,1), (11,2), (12,3) plus Ichimoku (9, 26, 52, 26, 26) on the daily chart. He looks for stocks where 2 Supertrends are green and the 3rd is about to turn green, and where price is about to rise through, or has just risen through, the cloud, with potential for a high return in a short time. He makes every final decision himself.

**In scope**
- Daily (end-of-day) data only, from NSE's own published files.
- All NSE equities including penny stocks (under ₹10) and SME stocks.
- A 30-cell state map covering every Supertrend × cloud combination, with named setups.
- A Streamlit dashboard running locally.
- Backtest (signal study), parameter sweep, and a money-based trading simulation with Indian costs.
- A complete automated test suite.
- An on-demand research workflow where Claude writes a report on stocks the owner picks.

**Non-goals (do not build)**
- ~~Live or intraday data, websockets, polling during market hours.~~ **Waived 2026-12-18 by the owner** ("I WANT THIS TO BE IMPLEMENTED"); built as section 21. The rest of this list still stands.
- Yahoo Finance (removed from the plan entirely; v1's yfinance dependency is dropped).
- Telegram or any push messages.
- Broker accounts, broker APIs, order placement of any kind.
- Any paid API, including the Anthropic API.
- Predictions or buy/sell recommendations; the tool is a screener.

---

## 2. Owner's settings (fixed inputs)

Confirmed from the owner's TradingView screenshots and messages.

| Setting | Value | Source |
|---|---|---|
| Supertrend 1 (fast) | Length 10, Factor 1 | Screenshot |
| Supertrend 2 (middle) | Length 11, Factor 2 | Screenshot |
| Supertrend 3 (slow) | Length 12, Factor 3 | Screenshot |
| Supertrend ATR method | TradingView built-in (RMA); no method option in the indicator | Screenshot |
| Ichimoku | Conversion 9, Base 26, Leading Span 52, Lagging 26, Leading Shift 26 | Screenshot |
| Ichimoku display | Only the cloud is drawn (lines hidden); all lines still computed | Screenshot |
| Timeframe | Daily (1D) | Screenshot |
| Penny cut-off | Close **under ₹10** | Owner |
| SME (NSE Emerge) stocks | **Included**, tagged "SME", lot size shown | Owner |
| Live data | No | Owner |
| Yahoo | No, removed from everything | Owner |
| Telegram | No; dashboard instead | Owner |
| Claude research | Only on stocks the owner picks from the dashboard | Owner |
| Results shown | **All** matches, no top-N cut | Owner |
| "Fresh" window | Start: 3 candles (Supertrend flip), 5 candles (cloud breakout); backtest sweeps 2–5 | Owner delegated, Claude chose |
| "Near" distance | Start: min(3%, 1 ATR); backtest sweeps 2–5% | Owner delegated, Claude chose |
| Automatic scan | On, 7 PM IST weekdays, plus catch-up when the dashboard opens | Owner delegated, Claude chose |

**Golden values for testing** (from the owner's chart of ETERNAL, formerly ZOMATO, NSE, 1D). The candle dates were not given yet (see section 20):

| Candle | O | H | L | C | ST(10,1) | ST(11,2) | ST(12,3) |
|---|---|---|---|---|---|---|---|
| Candle 1 | 345.40 | 350.20 | 344.00 | 349.45 | 337.09 | 327.12 | 317.22 |
| Candle 2 | 382.00 | 405.65 | 381.75 | 402.50 | 382.63 | 371.77 | 361.09 |

All three Supertrends were green on both candles.

**✅ Dates found in phase 2 by matching OHLC against the backfilled history:**

| Candle | Date | Note |
|---|---|---|
| Candle 1 | **2026-11-03** | OHLC matches the bhavcopy exactly |
| Candle 2 | **2026-12-09** | open and high match exactly; the file says L 381.50 C 402.35, so the screenshot was taken from a live chart before the close settled |
| Third screenshot (O 347.60 H 348.95 L 340.00 C 344.50) | **2026-11-04** | the next session, and the Supertrend lines genuinely did not move, so the status line was not showing the cursor bar's values |

Engine agreement with these values (`tests/test_golden_tradingview.py`, run off
`tests/fixtures/eternal_ohlc.csv` so it needs no `data/`):

| Candle | ST(10,1) | ST(11,2) | ST(12,3) |
|---|---|---|---|
| 2026-11-03 | 0.0002% | 0.0007% | 0.0032% |
| 2026-12-09, bhavcopy OHLC | 0.0334% | 0.0331% | 0.0354% |
| 2026-12-09, owner's own OHLC fed back | **0.0007%** | **0.0005%** | **0.0008%** |

The last row is the important one: feeding back the owner's live low and close collapses
the residual, which shows the remaining 0.03% is data vintage, not a formula difference.
Colour matched exactly (all three green) on every candle.

---

## 3. Tech stack and environment

- **OS:** Windows 10/11 laptop. All paths via `pathlib`. No bash-only scripts; provide `.bat` or PowerShell wrappers where needed.
- **Python:** 3.12 was planned; the laptop has **3.14.7** and every dependency installed cleanly on it, so that is what `.venv` uses. ⚠️ pip resolved **pandas 3.1.2** (pandas 3.x, not 2.x) and numpy 2.5.5 — newer than the floors below. Code must suit pandas 3 semantics (copy-on-write is the default; no `.append`, no silent dtype upcasting).
- **Dependencies** (`requirements.txt`, nothing else without a reason in the commit message):
  ```
  pandas>=2.2
  numpy>=1.26
  pyarrow>=15
  requests>=2.31
  streamlit>=1.38
  plotly>=5.22
  pytest>=8
  ```
  `tomllib` (standard library) reads the config. No TA library: indicators are hand-written so they match TradingView exactly. No database server: Parquet files plus small CSV/JSON files.
- **Network:** NSE's sites only (`nseindia.com`, `nsearchives.nseindia.com`, `archives.nseindia.com`). The scan was written to run on the laptop, on the assumption that NSE blocks cloud servers. **DISPROVEN 2026-12-14:** from a US datacenter IP with no stealth proxying, `EQUITY_L.csv` (200, 2,662 rows), `sec_bhavdata_full` (200, 394 KB), the UDiFF bhavcopy zip, `api/holiday-master` and `api/reportASM` all returned real data. The laptop is no longer required; `docs/DEPLOY.md` runs the scan on a server.
- **Timezone:** all dates are IST trading dates (`datetime.date`). No timestamps with timezones in stored data.

---

## 4. Repository layout

```
nse-scanner/
├── BUILD_SPEC.md              this file
├── CLAUDE.md                  short rules for Claude Code (section 0)
├── README.md                  setup + daily use, written for the owner
├── config.toml                every threshold and setting (section 5)
├── requirements.txt
├── run_scan.bat               activates .venv and runs: python -m scanner.daily
├── run_dashboard.bat          activates .venv and runs: streamlit run dashboard/app.py
├── scanner/
│   ├── __init__.py
│   ├── config.py              loads config.toml into a frozen dataclass
│   ├── nse_client.py          one requests.Session with headers, cookie warm-up, retry, rate limit
│   ├── sources.py             one function per NSE file: download + parse to DataFrame
│   ├── universe.py            builds the daily stock list (main + SME), ISIN map, lot sizes
│   ├── store.py               read/write Parquet history; append a day; integrity checks
│   ├── adjust.py              corporate-action adjustment factors
│   ├── calendar.py            NSE trading days, holidays, Muhurat handling
│   ├── indicators.py          supertrend(), ichimoku(), atr(), helpers (section 7)
│   ├── states.py              Supertrend state, cloud state, the 30-cell map, precedence (section 8)
│   ├── checks.py              6-check list, rejections, penny/SME/liquidity flags (section 9)
│   ├── score.py               score 0–100 (section 10)
│   ├── scan.py                runs the engine over all stocks for one date → results DataFrame
│   ├── daily.py               entry point: catch-up download → adjust → scan every missing date
│   ├── history.py             match history, streaks, 5/10/20-day outcomes
│   ├── backtest.py            signal study + parameter sweep (section 14)
│   ├── simulate.py            money-based trade simulation + luck check (section 15)
│   ├── costs.py               Indian delivery trade costs (section 15.3)
│   └── research_queue.py      queue file read/write for Claude research (section 16)
├── dashboard/
│   ├── app.py                 Streamlit entry, header with data date, navigation
│   ├── pages/
│   │   ├── 1_Today.py
│   │   ├── 2_Stock.py
│   │   ├── 3_Penny_and_SME.py
│   │   ├── 4_History.py
│   │   ├── 5_Backtest.py
│   │   └── 6_Simulation.py
│   └── charts.py              Plotly candlestick + 3 Supertrends + cloud + volume
├── research/
│   ├── RESEARCH_INSTRUCTIONS.md   what Claude does when asked "research my picks" (section 16)
│   ├── queue.json                 stocks waiting for research
│   └── reports/YYYY-MM-DD/SYMBOL.md
├── data/                      (git-ignored)
│   ├── raw/bhavcopy/YYYY/     original downloaded files, never modified
│   ├── raw/lists/             equity lists, symbol changes, ASM/GSM, price bands, corp actions
│   ├── history/SYMBOL.parquet unadjusted daily candles per ISIN-resolved symbol
│   ├── factors.parquet        adjustment factors per symbol and ex-date
│   ├── results/YYYY-MM-DD.parquet   full scan output per date (section 11)
│   ├── match_history.parquet
│   └── logs/scan_YYYY-MM-DD.log
└── tests/
    ├── conftest.py
    ├── synthetic.py           price-series builders for every state cell and edge case
    ├── test_indicators.py
    ├── test_golden_tradingview.py
    ├── test_states.py         all 30 cells + precedence
    ├── test_checks.py
    ├── test_edge_cases.py
    ├── test_adjust.py
    ├── test_store.py
    ├── test_backtest.py
    ├── test_simulate.py
    ├── test_costs.py
    └── fixtures/              small real CSV samples saved from NSE in phase 1
```

---

## 5. Configuration file (`config.toml`)

All thresholds live here. Code reads them through `scanner.config.CFG`. Changing a value must never require a code change.

```toml
[supertrend]
# (length, factor), fast → slow. The slow one is always the last.
trio = [[10, 1.0], [11, 2.0], [12, 3.0]]

[ichimoku]
conversion = 9
base = 26
span_b = 52
lagging = 26
shift = 26
# TradingView built-in plots leading spans with offset = shift - 1 and lagging with offset = -(lagging - 1).
# Phase 2 VERIFY against the owner's chart; set to 26 if 25 does not match.
plot_offset = 25

[windows]
fresh_flip_candles = 3        # 3rd Supertrend "turned green fresh"
fresh_breakout_candles = 5    # "crossed above cloud top fresh"
weakening_lookback = 5        # a Supertrend flipped RED within this many candles → weakening
whipsaw_lookback = 10         # slow ST flipped green and back red within this → reject
retest_lookback = 5           # setup G

[distance]
near_pct = 3.0                # "near": within min(near_pct %, near_atr × ATR14)
near_atr = 1.0
cloud_near_pct = 5.0          # cloud top within this % counts as "near" for state map columns
stretched_cloud_pct = 15.0    # more than this above cloud top → reject (too stretched)
stretched_slow_st_atr = 3.0   # more than this × ATR above slow ST → reject

[checks]
thin_cloud_pct = 4.0          # check 5: cloud thickness under this % of price
breakout_volume_mult = 1.5    # check 6
fail_threshold = 3            # failing this many of 6 → H (warning)

[universe]
main_series = ["EQ", "BE", "BZ"]
sme_series = ["SM", "ST", "SZ"]   # VERIFIED 2026-12-09 in the bhavcopy: SM 391, ST 80, SZ 1
exclude_isin_prefix = "INF"       # funds/ETFs (6.6 step 2)
udiff_first_date = 2024-01-01     # earlier dates use the legacy bhavcopy
include_sme = true
min_candles = 120             # fewer → "too new"
no_trade_days_exclude = 5     # no trades in last N sessions → excluded

[penny]
max_price = 10.0              # close < 10 → penny list
min_turnover_inr = 1_000_000  # ₹10 lakh 20-day average turnover
max_zero_volume_days = 3      # in last 60 sessions
upper_circuit_lookback = 10

[liquidity]
main_min_turnover_inr = 10_000_000  # ₹1 crore 20-day average turnover (main list, non-penny)
sme_min_turnover_inr = 1_000_000    # ₹10 lakh for SME (DEFAULT, see section 20)

[adjust]
min_factor_change = 0.02      # |1 - factor| above this is treated as a corporate action
unexplained_gap_flag = 0.35   # overnight move above 35% with no known action → flag

[score]
weights = { setup_quality = 20, checklist = 20, freshness = 15, distance = 10, volume = 10, speed = 10, room = 10, market = 5 }
volume_cap = 3.0

[schedule]
scan_time = "19:00"
retry_until = "23:00"
retry_every_minutes = 20

[backtest]
years = 3
horizons = [5, 10, 20]
success_target_pct = 10.0     # also report 5 and 15
extra_targets_pct = [5.0, 15.0]
max_days = 20
cost_round_trip_pct = 0.25    # quick-study approximation; simulation uses costs.py
sweep_fresh = [2, 3, 4, 5]
sweep_near_pct = [2.0, 3.0, 4.0, 5.0]

[simulation]
start_capital_inr = 100_000
max_open_trades = 10
slippage_pct = { large = 0.1, mid = 0.2, small = 0.3, penny = 1.0, sme = 1.0 }
luck_check_runs = 10_000
setups_traded = ["A", "B", "C", "D", "E", "F", "G", "I", "J", "L"]

[nse]
min_seconds_between_requests = 1.0
timeout_seconds = 30
max_retries = 4
```

---

## 6. Data layer

### 6.1 Sources (all free, all NSE)

**VERIFIED 2026-12-09.** Every URL, column list and series code below was fetched live and
inspected; `docs/SOURCES.md` records the evidence (status, byte counts, full column lists,
gotchas) and `tests/fixtures/` holds one sample of each. Do not change this table without
re-verifying against the live source.

| Purpose | Verified source | Notes |
|---|---|---|
| Daily candles, every security | **UDiFF CM bhavcopy** `https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{YYYYMMDD}_F_0000.csv.zip` | ✅ Zip with one member of the same stem. 34 columns; all of `TradDt, ISIN, TckrSymb, SctySrs, OpnPric, HghPric, LwPric, ClsPric, PrvsClsgPric, TtlTradgVol, TtlTrfVal, TtlNbOfTxsExctd, NewBrdLotQty` present. `TtlTrfVal` is in **rupees**. `TradDt` is ISO. SME series **are** in this file, so no separate SME bhavcopy is needed. **Available 2024-01-01 onward** (every 2023 date tested returns 404). ⚠️ Reserved columns are `Rsvd1..Rsvd4` in 2026 but `Rsvd01..Rsvd04` plus a trailing blank header in 2024 — **select columns by name, never by position, and never assert the column count.** |
| Older daily candles (before 2024-01-01) | Legacy `https://nsearchives.nseindia.com/content/historical/EQUITIES/{YYYY}/{MON}/cm{DDMONYYYY}bhav.csv.zip` (`MON`, `DDMONYYYY` uppercase) | ✅ Needed for the Jun–Dec 2023 stretch of the backfill. Columns `SYMBOL, SERIES, OPEN, HIGH, LOW, CLOSE, LAST, PREVCLOSE, TOTTRDQTY, TOTTRDVAL, TIMESTAMP, TOTALTRADES, ISIN` + trailing blank header. Has ISIN; has **no** lot size and no delivery. `TIMESTAMP` is `DD-MON-YYYY`. Discontinued during 2024 (404 by 2024-07-08), overlapping UDiFF in Jan 2024 — so the downloader **tries UDiFF first and falls back on 404**, with no hard-coded changeover date. |
| Delivery % (optional, useful for penny/operator flags) | `https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{DDMMYYYY}.csv` (`DELIV_PER`) | ✅ Spans the whole backfill (verified 2023-06-15 and 2026-12-09). ⚠️ **Every header except `SYMBOL` has a leading space, and values are space-padded** — strip both first. ⚠️ **No `ISIN` column**: join to the bhavcopy on `SYMBOL` + `SERIES` within the same date. ⚠️ `TURNOVER_LACS` is in **₹ lakh**, not rupees. `DELIV_QTY`/`DELIV_PER` are the literal `-` on trade-to-trade rows → NaN. `DATE1` is `DD-Mon-YYYY`. |
| Main-board equity list | `https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv` | ✅ 2,644 rows. Columns `SYMBOL, NAME OF COMPANY, SERIES, DATE OF LISTING, PAID UP VALUE, MARKET LOT, ISIN NUMBER, FACE VALUE` (leading spaces on all but `SYMBOL`). `MARKET LOT` is 1 on every row. `DATE OF LISTING` is `DD-MON-YYYY`. Use for **name, listing date and face value only**, not as a universe gate (6.6). |
| SME equity list | `https://nsearchives.nseindia.com/emerge/corporates/content/SME_EQUITY_L.csv` | ⚠️ Columns `SYMBOL, NAME_OF_COMPANY, SERIES, DATE_OF_LISTING, PAID_UP_VALUE, ISIN_NUMBER, FACE_VALUE` + trailing blank header — **underscored names, no leading spaces, and NO market-lot column.** SME lot size comes from the bhavcopy's `NewBrdLotQty` instead. `DATE_OF_LISTING` is `DD-Mon-YY` (**two-digit year**); parse it separately from `EQUITY_L.csv`. |
| Symbol changes | `https://nsearchives.nseindia.com/content/equities/symbolchange.csv` | ✅ Columns `NAME OF THE COMPANY, OLD SYMBOL, NEW SYMBOL, EFFECTIVE DATE` (`DD-MON-YYYY`). Includes non-equity renames (bonds), so filter against the universe. ISIN is the primary key anyway. |
| Corporate actions (splits, bonus, rights) | `https://www.nseindia.com/api/corporates-corporateActions?index=equities&from_date=DD-MM-YYYY&to_date=DD-MM-YYYY`, needs cookie warm-up | ✅ JSON array. Fields `bcEndDate, bcStartDate, caBroadcastDate, comp, exDate, faceVal, ind, isin, ndEndDate, ndStartDate, recDate, series, subject, symbol`; absent dates are the string `-`. ⚠️ **No structured action type or ratio** — the kind and ratio exist only in free-text `subject`. Used only to **confirm** factors derived from `PrvsClsgPric` (6.5): match on `isin` + `exDate` ±3 trading days plus a keyword test on `subject`. Never compute a factor from `subject`. |
| Price bands | `https://nsearchives.nseindia.com/content/equities/sec_list_{DDMMYYYY}.csv` | ✅ Columns `Symbol, Series, Security Name, Band, Remarks` (clean headers). ⚠️ `Band` values are `2`, `5`, `10`, `20` **and `No Band`**, which is the majority value for large liquid stocks. `Remarks` is `-` when empty. |
| ASM list | `https://www.nseindia.com/api/reportASM` | ✅ `{"longterm": {"data": [...]}, "shortterm": {"data": [...]}}`. Fields `asmSurvIndicator` (e.g. `Stage I`), `asmTime`, `companyName`, `isin`, `series` (**often null**), `survCode`, `survDesc`, `symbol`, `srno`. Key on `isin`. |
| GSM list | `https://www.nseindia.com/api/reportGSM` | ✅ JSON array. Fields `companyName, gsmStage, gsmTime, isin, survCode, survDesc, symbol, srno`. ⚠️ `gsmStage` is a **Roman numeral** (`LXII`); store the raw string. There is **no CSV version** — `/api/report-gsm`, `/api/gsm`, `asm_longterm.csv` and `gsm_securities.csv` all 404. If either list is unavailable on a day, flag "surveillance: unknown", never "not in ASM". |
| Trading holidays | `https://www.nseindia.com/api/holiday-master?type=trading` | ✅ Dict keyed by segment; **use `CM`**. Fields `tradingDate` (`DD-Mon-YYYY`), `weekDay`, `description`, `morning_session`, `evening_session`, `Sr_no`. ⚠️ Returns the **current calendar year only**, so 2023–2025 trading days must be derived from which bhavcopies exist (6.7). ⚠️ A **trailing `*` in `description` marks a Muhurat session, which is a trading day, not a closure** (6.7). |
| Index data for "market tailwind" | `https://nsearchives.nseindia.com/content/indices/ind_close_all_{DDMMYYYY}.csv` | ✅ 153 rows, one per index. Columns `Index Name, Index Date, Open Index Value, High Index Value, Low Index Value, Closing Index Value, Points Change, Change(%), Volume, Turnover (Rs. Cr.), P/E, P/B, Div Yield`. The market-filter index is named exactly **`Nifty 50`** (title case). `Index Date` is `DD-MM-YYYY`. ⚠️ Numbers may omit the leading zero (`.11`, `-.13`) — use `float()`, not a strict decimal parser. |

**Series codes verified in the bhavcopy (2026-12-09):** main board `EQ` 2,797 / `BE` 172 /
`BZ` 32 = 3,001 rows; SME `SM` 391 / `ST` 80 / **`SZ` 1** = 472 rows. Everything else is
government securities and debt (`GS`, `GB`, `TB`, `N*`, `SG`), rights entitlements (`RR`),
or oddities (`IV`, `E1`, `BL`, `Y*`, `Z*`). Main-board rows all have `NewBrdLotQty = 1`;
SME lot sizes run 60–11,250. After the `INF` ETF filter of 6.6 the **scannable universe
on that date is 3,107**: 2,635 main board (EQ 2,431 + BE 172 + BZ 32) plus 472 SME.

⚠️ The `BL` (block-deal window) series repeats an equity's ISIN on the same date at a
different price — seen on `PAYTM` and `BLACKBUCK` on 2026-12-09 — so storing it would
overwrite that day's real close. The series whitelist removes it, and the store keeps
only rows in the configured series. Changing `[universe] main_series` or `sme_series`
therefore requires re-running `--backfill`.

**Five different date formats appear across these files** (`2026-12-09`, `09-Dec-2026`,
`06-OCT-2008`, `08-Dec-26`, `09-12-2026`). `sources.py` parses each file's dates with that
file's own explicit format and never guesses.

### 6.2 NSE client rules (`nse_client.py`)

- One `requests.Session` with browser-like headers: `User-Agent` (a current desktop Chrome string), `Accept`, `Accept-Language: en-US,en;q=0.9`, `Referer: https://www.nseindia.com/`.
- **Cookie warm-up (VERIFIED):** `https://www.nseindia.com/` itself returns **403** even with full browser headers — do **not** use it as the warm-up page. GET `https://www.nseindia.com/all-reports` instead (200, sets `AKA_A2`, `_abck`, `bm_sz`, `nsit`), plus the relevant page before an API call, e.g. `/companies-listing/corporate-filings-actions` for corporate actions. Re-warm on 401/403.
- Warm-up is only needed for `www.nseindia.com/api/*`. Plain file downloads from `nsearchives.nseindia.com` worked **without cookies**.
- If the client sends `Accept-Encoding: gzip`, note that NSE's **404 page comes back gzipped** with a `text/html` content type. Decompress before inspecting a body, or a 404 looks like binary garbage.
- At least `min_seconds_between_requests` between requests. Never parallel downloads.
- Retry with backoff (2, 4, 8, 16 s) on timeouts, 429, 5xx. 404 on a bhavcopy for a weekday = probably a holiday or not yet published; decide using the holiday calendar. A 404 on **both** the UDiFF and the legacy URL for a date is what makes it "no session"; a 404 on UDiFF alone just means the date predates 2024-01-01.
- Save every downloaded file **unchanged** to `data/raw/...` before parsing. Re-parsing must never need the network.
- Log every request (URL, status, bytes, seconds) to the day's log file.

### 6.3 Normalised daily schema (one row per security per day)

| Column | Type | Meaning |
|---|---|---|
| `date` | date | Trading date |
| `isin` | str | Primary key across symbol changes |
| `symbol` | str | Symbol on that date |
| `series` | str | EQ / BE / BZ / SM / ST ... |
| `open`, `high`, `low`, `close` | float64 | Unadjusted prices |
| `prev_close` | float64 | NSE's previous close (already adjusted by NSE on ex-dates) |
| `volume` | int64 | Shares traded |
| `turnover` | float64 | ₹ traded value |
| `trades` | int64 | Number of trades |
| `deliv_pct` | float64 | Delivery %, NaN if unavailable |
| `lot_size` | int64 | Board lot (SME > 1) |

### 6.4 History store (`store.py`)

- One Parquet file per **ISIN**, named by the latest symbol (`data/history/ETERNAL.parquet`), holding the normalised schema, sorted by date, unique on date.
- `append_day(df_day)`: for each security, append if the date is new; if the date exists and values differ, keep the new value and log a warning (NSE corrections).
- `load(symbol, adjusted=True)`: returns history with adjustment factors applied (6.5). Adjustment is applied at read time; stored prices stay unadjusted.
- Integrity check after every append: dates strictly increasing, no duplicate dates, `low ≤ min(open, close) ≤ max(open, close) ≤ high`, no non-positive prices. Violations → log + exclude that stock for that day (never crash the scan).
- Symbol changes: keyed by ISIN, so history continues automatically. If an ISIN changes (rare, e.g. some corporate restructurings), link via `symbolchange.csv` and log it.

### 6.5 Corporate-action adjustment (`adjust.py`)

#### ❌ The original method does not work. Measured, phase 1.

This section first specified deriving factors from NSE's own `prev_close`:

```
raw_factor[t] = prev_close[t] / close[t-1]        # DOES NOT WORK
```

That assumes NSE adjusts `prev_close` on an ex-date. **It does not.** Across the whole
3.5-year store, of 450 single-day close-to-close moves beyond ±40%, **437 had
`prev_close[t] / close[t-1]` exactly 1.0** — in the UDiFF format and the legacy format
alike. `PrvsClsgPric` / `PREVCLOSE` is simply the previous session's traded close.

Worked example, IONEXCHANG's 1:10 split:

| Date | close | prev_close |
|---|---|---|
| 2023-06-09 | 4322.50 | 4061.50 |
| 2023-06-12 | **412.75** | **4322.50** ← unadjusted |

Run on the real store, that method found **34 actions, 4 of them confirmed**. A split
left unadjusted puts a false flip in every Supertrend crossing it, so this had to change.

#### ✅ The method in use: corporate-action list first, prices to confirm

```
for each capital action (isin, ex_date, subject) in the corporate-action list:
    factor = ratio stated in `subject`          # see the table below
    if factor is None: flag only, never adjust
    ex_session = first stored session on or after ex_date (within ca_match_days)
    multiply together every factor for the same (isin, ex_session)
    observed = close[ex_session] / close[previous session]
    confirmed = |observed / factor - 1| <= ratio_tolerance
cumulative adjustment for date d = product of factors of all actions with ex-date > d
adjusted OHLC[d] = raw OHLC[d] × cumulative factor[d]
adjusted volume[d] = raw volume[d] / cumulative factor[d]
turnover is NOT adjusted: rupees traded is invariant under a split
```

This inverts the original "never compute a factor from `subject`", which was written on
the assumption that `prev_close` would do the job. Prices now **confirm** a factor
instead of producing one. Result on the real store: **300 factors across 267 securities,
299 confirmed** by the actual ex-date price move.

| `subject` | Factor | Count |
|---|---|---|
| `Face Value Split (Sub-Division) - From Rs 10/- To Re 1/-` | new ÷ old face value = 0.1 | 158 |
| `Bonus 1:1` (a new per b held) | b ÷ (a + b) = 0.5 | 127 |
| `Consolidation Of Equity Shares From Re 1 To Rs 10` | new ÷ old = 10.0 | 1 |
| a split **and** a bonus on one ex-date | the two multiplied | 15 |

**Never adjusted, flagged only** — none states a ratio NSE's data can pin down:

| `subject` | Why | Count |
|---|---|---|
| `Rights 4:5 @ Premium Rs 14/-` | the price effect depends on the subscription price | 159 |
| `Demerger` | depends on the spun-off entity's value | 46 |
| `Scheme Of Arrangement - Bonus Ncrps 46:1` | a bonus of **preference shares**, not equity: it moved TVSHLTD's close by 2.7%, not 98% | 6 |

Rules that still hold:

- Same-date actions **multiply**, never replace one another. SARVESHWAR did a 1:10 split
  and a 2:1 bonus on 2023-09-15: 0.1 × ⅓ = 0.0333, and prices moved 0.0338.
- Overnight moves above `unexplained_gap_flag` with **no** applied factor are real price
  moves: do not adjust, flag "big gap". 239 securities carry that flag, mostly penny and
  SME names where a 50% day is ordinary.
- A factor whose `confirmed` is false is **still applied**, and shown on the dashboard as
  "check: unconfirmed adjustment" (spec 9.3 `UNCONFIRMED_ADJ`).
- Ordinary dividends are not adjusted, as TradingView does not by default.
- Store factors in `data/factors.parquet` (`isin, ex_date, factor, confirmed, source`).

**Known limitation.** Rights issues and demergers are left unadjusted, so a stock that
had one will not match TradingView, which does adjust for them. 205 securities are
affected. Closing that needs a source for the spun-off value or the rights subscription
price, which no free NSE file provides.

### 6.6 Universe (`universe.py`), rebuilt every scan date

1. All securities in that day's bhavcopy whose series is in `main_series` or (`include_sme` and in `sme_series`).
2. Remove ETFs, mutual fund units, bonds, government securities, rights entitlements and warrants. **The series whitelist in step 1 already removes bonds (`GS/GB/TB/N*/SG`), rights entitlements (`RR`) and the `IV/E1/BL/Y*/Z*` oddities.** What is left to exclude is funds and ETFs, which are **exactly the ISINs starting `INF`** — verified: of the 3,001 main-series rows on 2026-12-09, the 366 absent from `EQUITY_L.csv` were all and only `INF` ISINs, so the ISIN-prefix rule and equity-list membership select the same set. **Use the `INF` prefix rule**, not list membership: it needs no list file, so a stale or failed `EQUITY_L.csv` download cannot silently drop real stocks. The equity lists supply name, listing date and face value only.
3. Tag each: `board` = main / SME, `is_penny` = close < `penny.max_price`, `lot_size` (from the bhavcopy's `NewBrdLotQty`; `SME_EQUITY_L.csv` has no lot column), `t2t` = series in {BE, BZ} (and SME, which is also trade-to-trade on NSE Emerge; **still VERIFY — not answerable from any NSE file checked in phase 1; needs a circular or the owner's broker**).
4. Exclude: no trades in the last `no_trade_days_exclude` sessions (suspended/illiquid). Put in "excluded" table with a reason, shown on the dashboard.
5. Stocks with fewer than `min_candles` adjusted candles → "too new" list (shown on dashboard, not scanned).

### 6.7 Calendar (`calendar.py`)

- ⚠️ **Trading days are NOT "weekdays minus holidays".** Verified counter-example: NSE published a full bhavcopy (3,550 rows, `TradDt=2026-11-08`) for **Sunday 08-Nov-2026**, the Muhurat session. Weekend sessions are real.
- **The holiday master's `*` marks a trading day, not a closure.** In the `CM` list, `08-Nov-2026 | Sunday | "Diwali Laxmi Pujan*"` carries a trailing `*` on the description. Rows whose `description` ends in `*` are special sessions and must be **included** as trading days; all other `CM` rows are closures.
- **The authority on whether a date traded is whether a bhavcopy exists for it.** The holiday master covers the current calendar year only, so for the 2023–2025 backfill the calendar is derived from which bhavcopy files downloaded successfully: the store's set of dates *is* the trading calendar for the past. Cache the derived set in `data/raw/lists/trading_days.json` so that re-deriving it needs no network. Use the holiday master only forward-looking, to decide whether today's missing file means "holiday" or "not published yet".
- **Muhurat session** (short session on Diwali): verified to appear as **its own date with a normal candle** and the ordinary `SsnId=F1` — on both 2025-10-21 and 2026-11-08. **No duplicate-date case was observed on either date, so the merge logic previously specified here is not built.** If a duplicate date ever does appear, the integrity check in 6.4 will log it as differing values for an existing date; build the merge then.
- `missing_trading_days(store)`: trading days after the last stored date up to today (today only after 18:00 IST).

### 6.8 Backfill

- First run downloads 3 years + 6 months of bhavcopies (3 years for the backtest plus 120 candles of warm-up), about 870 trading days. At 1 request/second plus parsing this takes roughly 20–40 minutes. Show a progress bar, and make it resumable (skip dates whose raw file exists).
- Dates on or after **2024-01-01** come from UDiFF; earlier dates fall back to the legacy `cm<DDMONYYYY>bhav.csv.zip`. The fallback is driven by a 404, not by a date constant, so the exact changeover never has to be maintained.
- Delisted stocks remain in old bhavcopies, so the backtest naturally includes them (no survivorship bias). Do **not** filter the backtest universe by today's equity list.

---

## 7. Indicator engine (`indicators.py`): exact formulas

All functions take NumPy arrays (float64) of **adjusted** prices and return arrays of the same length. NaN until enough data exists. No pandas inside the hot loops.

### 7.1 True range and ATR (TradingView `ta.atr`)

```
tr[0] = high[0] - low[0]
tr[i] = max(high[i] - low[i], |high[i] - close[i-1]|, |low[i] - close[i-1]|)

# ta.rma: seeded with a simple average, then Wilder smoothing
atr[i] = NaN                                       for i < n-1
atr[n-1] = mean(tr[0..n-1])
atr[i] = (atr[i-1] * (n-1) + tr[i]) / n            for i ≥ n
```

### 7.2 Supertrend (TradingView built-in `ta.supertrend(factor, atrPeriod)`)

```
src = (high + low) / 2
upper_basic[i] = src[i] + factor * atr[i]
lower_basic[i] = src[i] - factor * atr[i]

# final bands
lower[i] = lower_basic[i] if (lower_basic[i] > lower[i-1] or close[i-1] < lower[i-1]) else lower[i-1]
upper[i] = upper_basic[i] if (upper_basic[i] < upper[i-1] or close[i-1] > upper[i-1]) else upper[i-1]

# direction: TradingView convention -1 = up (green), +1 = down (red)
if atr[i-1] is NaN:            dir[i] = +1
elif st[i-1] == upper[i-1]:    dir[i] = -1 if close[i] > upper[i] else +1
else:                          dir[i] = +1 if close[i] < lower[i] else -1

st[i] = lower[i] if dir[i] == -1 else upper[i]
green[i] = dir[i] == -1
```

Also return, for every bar:
- `bars_since_flip[i]`: candles since the direction last changed (0 = flipped on this candle).
- `last_flip_dir[i]`: +1 if the last change was red→green, -1 if green→red.

### 7.3 Ichimoku (TradingView built-in)

```
donchian(len)[i] = (max(high[i-len+1..i]) + min(low[i-len+1..i])) / 2
tenkan   = donchian(9)
kijun    = donchian(26)
span_a   = (tenkan + kijun) / 2          # computed on bar i, plotted plot_offset bars ahead
span_b   = donchian(52)                  # computed on bar i, plotted plot_offset bars ahead
chikou   = close                         # plotted (lagging - 1) bars back
```

Derived per bar `i` (with `k = plot_offset`, default 25, VERIFY):
- Cloud under today's candle: `cloud_a[i] = span_a[i-k]`, `cloud_b[i] = span_b[i-k]`, `cloud_top = max`, `cloud_bottom = min`.
- Future cloud (the newest plotted cloud): `span_a[i]` vs `span_b[i]`; green when `span_a > span_b`.
- Chikou comparison: today's close vs `close[i-(lagging-1)]` and vs the cloud drawn at that past bar.
- Minimum candles before the current cloud exists: 52 + k.

### 7.4 Known v1 differences to fix in phase 2

1. v1's Supertrend decides direction against the *previous* bar's band (`c[i] > dn[i-1]`). TradingView uses the *current* final band (7.2). This can change the flip candle.
2. v1's ATR seeds with the first true range (`ewm(adjust=False)`), while TradingView seeds with an SMA of the first n. This only matters near the start of history, but exact matching needs 7.1.
3. v1 reads the cloud 26 bars back (`iloc[-27]`). TradingView's built-in plots it 25 bars ahead (`offset = displacement - 1`). VERIFY on the owner's chart and set `plot_offset`.
4. v1 uses `High - Low` rolling mean as "ATR %" for ranking. Replace with the real ATR(14).

### 7.5 Other measures

`atr14_pct = atr(14)/close*100`, `vol_avg20` (excluding today), `vol_surge = volume/vol_avg20`, `turnover_avg20`, `high_63` (3-month high), `high_252` (52-week high), `room_pct = (max(high_63, high_252) - close)/close*100`, `zero_vol_days_60`, `upper_circuit_days_10` (close == high == upper band price, using the price band file; without the band file: `close == high` and change ≈ band %).

### 7.6 Performance

~2,500 stocks × 900 candles must scan in under 60 seconds. The Supertrend loop is the only per-bar Python loop; if too slow, use `numba` only after measuring (and add it to requirements with a reason).

---

## 8. State classifier (`states.py`): the full state map

### 8.1 Supertrend state (6 rows)

Let `g = number of green Supertrends on the latest candle`, `slow` = the (12,3) line, `third` = the one red line when g = 2. "Near" for a red line: `(line - close)/close*100 ≤ min(near_pct, near_atr × atr14_pct)`.

| Row | Condition |
|---|---|
| R0 All 3 red | g = 0 |
| R1 One green | g = 1 |
| R2f Two green, 3rd far | g = 2 and the red line is NOT near |
| R2n Two green, 3rd near | g = 2 and the red line IS near |
| R3f All green, 3rd fresh | g = 3 and the most recently flipped line flipped red→green within `fresh_flip_candles` (0 = today) |
| R3o All green, older | g = 3 and not R3f |

Note: "3rd" means whichever of the three turned green last, not necessarily the slow one. Record which one it was.

### 8.2 Cloud position (5 columns)

`top`, `bottom` = cloud under today's candle; `dist_top_pct = (top - close)/close*100`.

| Column | Condition |
|---|---|
| C1 Below, far | close < bottom and dist_top_pct > cloud_near_pct |
| C2 Below, near | close < bottom and dist_top_pct ≤ cloud_near_pct |
| C3 Inside | bottom ≤ close ≤ top |
| C4 Fresh breakout | close > top, and within the last `fresh_breakout_candles` candles there was a close ≤ that candle's own cloud top |
| C5 Above, older | close > top and not C4 |

Edge case: if close < bottom but the cloud is thin enough that close is within 5% of the top, C2 applies (the rule is based on the top).

### 8.3 The map (every cell is named)

| ST row ↓ / Cloud → | C1 Below far | C2 Below near | C3 Inside | C4 Fresh breakout | C5 Above older |
|---|---|---|---|---|---|
| R0 All 3 red | none | none | none | X | X |
| R1 One green | none | W | W | W | X |
| R2f Two green, 3rd far | none | W | W | W | W |
| R2n Two green, 3rd near | W | **A** | **C** | **F** | **F** |
| R3f All green, 3rd fresh | W | **B** | **B** | **D** | **L** |
| R3o All green, older | W | **I** | **J** | **E** | **K** (or **G** on retest) |

### 8.4 Setup definitions

| Code | Name | Group | Risk label |
|---|---|---|---|
| A | Loading below cloud | Main | Highest |
| B | All green under / in the cloud | Main | High |
| C | Loading inside cloud | Main | High |
| D | Double trigger (3rd fresh green + fresh cloud breakout) | Main | Medium |
| E | Fresh cloud breakout, all green | Main | Medium |
| F | Above cloud, 3rd loading | Main | Medium |
| G | Retest and hold | Main | Lower |
| I | All green, cloud next | Main | High |
| J | All green inside the cloud | Main | High |
| L | Late confirmation (3rd fresh, already above cloud) | Main | Medium |
| K | Trend running | Trend running (reference, not an entry) | none |
| W | Watch (early) | Watch | Highest |
| H | Warning: fails ≥ `fail_threshold` checks | Warnings | none |
| X | Weakening | Warnings | none |
| none | Downtrend cells | Not shown (still stored) | none |

**G rule:** g = 3, close > top, and within `retest_lookback` candles at least one candle's low ≤ max(that candle's cloud top, that candle's kijun) × 1.005, while every close in that window stayed above the cloud top. G replaces K.

### 8.5 Precedence (apply in this order; first match wins)

1. **Rejected** (section 9.2), stored with reasons and shown in a "Rejected" table, not in groups.
2. **X Weakening:** any Supertrend has `last_flip_dir = -1` with `bars_since_flip < weakening_lookback`, **or** the map cell says X. This separates "2 green, 3rd near" coming down from 3 green (failing) from the same colours coming up (loading).
3. **H Warning:** the cell is a Main-group setup but fails ≥ `fail_threshold` of the 6 checks. Store the underlying setup as `base_setup`.
4. **G** replaces K when its rule is met.
5. Otherwise the map cell.

Every stock in the universe gets exactly one `state_code` per date, including "none". The total across all codes must equal the universe size (tested).

---

## 9. Confirmation checklist, rejections and flags (`checks.py`)

### 9.1 Six Ichimoku checks (each True/False, all stored)

1. **TK:** tenkan > kijun now, or tenkan crossed above kijun within the last 5 candles.
2. **Future cloud green:** span_a[i] > span_b[i]. Extra field `twist_recent`: the future cloud turned green within the last 10 candles.
3. **Chikou clear:** close[i] > close[i-(lagging-1)] **and** close[i] > cloud top at bar i-(lagging-1).
4. **Kijun not falling:** kijun[i] ≥ kijun[i-5].
5. **Thin cloud overhead** (applies to A, B, C, I, J; auto-pass for others): (top - bottom)/close*100 < `thin_cloud_pct`.
6. **Breakout volume** (applies to D, E; auto-pass for others): volume ≥ `breakout_volume_mult` × vol_avg20.

`checks_passed` counts all six (auto-passes count as passed). Show auto-passes as "n/a" in the UI.

### 9.2 Rejections (any → rejected, with reason codes)

- `WHIPSAW`: the slow Supertrend went red→green→red within `whipsaw_lookback` candles.
- `STRETCHED_CLOUD`: close more than `stretched_cloud_pct` above cloud top.
- `STRETCHED_ST`: close − slow ST > `stretched_slow_st_atr` × ATR(12).
- `UPPER_CIRCUIT_LOCKED`: today high == low == close at the upper band (cannot be bought).
- `BAD_DATA`: integrity check failed today.
- `ILLIQUID`: below the liquidity minimum for its bucket (main, penny, SME).

### 9.3 Flags (shown, do not change the state)

| Flag | Rule |
|---|---|
| `PENNY` | close < ₹10 |
| `SME` (+ `lot_size`) | board = SME |
| `T2T` | series BE/BZ (or SME, VERIFY) |
| `ASM:<stage>` / `GSM:<stage>` / `SURV:unknown` | from surveillance lists |
| `BAND:<2/5/10/20>` or `BAND:none` | price band from `sec_list_<DDMMYYYY>.csv`. ⚠️ The file's `Band` column also carries the non-numeric value **`No Band`**, which is the majority value for large liquid stocks → `BAND:none`. A symbol missing from the file → no flag, not `BAND:none`. |
| `UC_DAYS:<n>` | upper-circuit closes in the last 10 days (n ≥ 3 on low volume = operator warning) |
| `LOW_DELIVERY` | deliv_pct < 20% (if available) |
| `UNCONFIRMED_ADJ` | an adjustment in the last 250 candles was not matched to a corporate action |
| `BIG_GAP` | unexplained overnight move > 35% in the last 250 candles |
| `TOO_NEW` | fewer than 120 candles (these stocks are listed separately, not scanned) |

---

## 10. Scoring and ranking (`score.py`)

Score 0–100 = Σ weight × component, each component scaled 0–1:

| Component | Weight | 0 → 1 scaling |
|---|---|---|
| setup_quality | 20 | Before the backtest: D=1.0, E=0.9, G=0.9, L=0.8, B=0.8, F=0.7, I=0.7, J=0.6, C=0.5, A=0.4, W=0.2, K=0.3. After phase 3: replaced by each setup's backtested average result per trade, scaled min–max across setups. |
| checklist | 20 | checks_passed / 6 |
| freshness | 15 | 1 − (days since the defining event / window); 1.0 = today. Events: 3rd ST flip (B, D, L), cloud breakout (D, E), retest touch (G). For A/C/F/I/J use the distance component instead (freshness = 0.5). |
| distance | 10 | A, C, F: 1 − dist_to_red_line / near_limit. A, B, I: 1 − dist_top_pct / cloud_near_pct. Others 0.5. |
| volume | 10 | min(vol_surge, volume_cap) / volume_cap |
| speed | 10 | min(atr14_pct, 5) / 5 |
| room | 10 | min(room_pct, 30) / 30 |
| market | 5 | 0.5 if Nifty 50 close > its cloud top, + 0.5 if the stock's sector index is above its cloud (if the sector is unknown: + 0.25) |

Score only sorts; it never hides a stock. Also store `streak` = consecutive scan dates with the same `state_code`.

---

## 11. Scan outputs and storage schemas

### 11.1 `data/results/YYYY-MM-DD.parquet` (one row per universe stock)

`date, isin, symbol, name, series, board, lot_size, close, change_pct, state_code, base_setup, group, row_code, col_code, st1_green, st2_green, st3_green, st1_line, st2_line, st3_line, st1_bars_since_flip, st2_bars_since_flip, st3_bars_since_flip, last_turned (1/2/3), red_line_gap_pct, cloud_top, cloud_bottom, dist_top_pct, cloud_thickness_pct, tenkan, kijun, chk1..chk6, checks_passed, twist_recent, vol_surge, atr14_pct, turnover_avg20, room_pct, score, streak, flags (list[str]), reject_reasons (list[str]), tv_url`

`tv_url = https://www.tradingview.com/chart/?symbol=NSE:{symbol}` (for SME, VERIFY the TradingView prefix).

### 11.2 `data/match_history.parquet`

One row per (date, isin) where `group` ∈ {Main, Watch, Trend running, Warnings}: `date, isin, symbol, state_code, close, score`, plus filled-in later: `ret_5d, ret_10d, ret_20d, max_gain_20d, max_drop_20d, hit_10pct_before_stop` (computed once enough future candles exist, refreshed by every scan).

### 11.3 Summary file `data/results/latest.json`

`{data_date, scanned, universe_size, counts_by_state, excluded, too_new, rejected, run_seconds, warnings[]}`. The dashboard header reads this.

---

## 12. Dashboard (`dashboard/`, Streamlit + Plotly)

Run: `run_dashboard.bat` → opens `http://localhost:8501`. On a phone: same Wi-Fi, open `http://<laptop-ip>:8501` (start with `--server.address 0.0.0.0`; README explains Windows firewall allow).

**Header on every page:** data date (red if older than the last trading day), universe size, last scan time, "Refresh data" button (runs the catch-up of section 13 with a progress bar), link to warnings.

**On open:** if `missing_trading_days()` is not empty and it is after 18:00 or a later day, run the catch-up automatically with a progress indicator.

### Page 1: Today
- Count tiles per group (Main, Trend running, Watch, Warnings) and per setup code.
- Filters (sidebar): setup codes (multi-select), group, min score, price range, board (main/SME), include penny (yes/no), min turnover, flags to exclude (e.g. ASM, T2T), minimum checks passed, streak ≥ n.
- Table of **all** matches: symbol (link to Stock page), name, setup code + name, score, close, change %, ST states (e.g. "G G R 1.8%"), 3rd-flip age, cloud distance %, checks (5/6), vol surge, ATR %, room %, streak, flags. Sortable on every column. Default sort: group, then score.
- Download CSV of the filtered table.

### Page 2: Stock (`?symbol=XYZ`)
- Plotly chart, 1 year by default, zoomable: candlesticks, the 3 Supertrend lines coloured green/red per bar, the cloud shaded (green when span A > B, red otherwise) with the plot offset, tenkan and kijun (toggle), volume bars below. Markers on: Supertrend flip candles, cloud breakout candles, past match dates.
- State card: setup, why (the row and column conditions in words), the 6 checks with pass/fail/n/a, flags, reject reasons if any.
- Numbers: all section 11.1 fields.
- History of this stock's matches with their 5/10/20-day outcomes.
- "Open in TradingView" link.
- **"Request Claude research"** button → adds to `research/queue.json` (section 16). If a report exists, an **Analysis** panel shows the newest report (rendered Markdown, with its date and sources), plus a list of older reports.

### Page 3: Penny & SME
Same as Today, pre-filtered to `PENNY` or `SME`, with extra columns: band, UC_DAYS, delivery %, ASM/GSM, T2T, lot size, ₹ value of one lot (SME).

### Page 4: History
- All past matches, filter by setup and date range. Per setup: count, % up after 5/10/20 days, median return, hit rate of +10% before stop. Updates as time passes (live record = forward test).

### Page 5: Backtest
- Results from section 14 per setup and per bucket (large/mid/small/penny/SME) and market regime. Parameter sweep heat-table (fresh window × near %). Button to re-run with the current config (shows a warning: takes minutes).

### Page 6: Simulation
- Results from section 15: profit vs loss trades out of 100, total P&L, equity curve vs Nifty 50, drawdown chart, luck-check range, the trade list (downloadable).

Performance: cache loaded Parquet with `st.cache_data`, invalidated when `latest.json` changes. Today page must load in under 3 seconds.

---

## 13. Scheduling and catch-up (`daily.py`)

`python -m scanner.daily` does:
1. Refresh lists (equity lists, symbol changes, surveillance, price bands, holidays if new year).
2. For each missing trading day in order: download bhavcopy (+ index file, + delivery file if used), save raw, parse, `append_day`.
3. Recompute adjustment factors for securities with new actions.
4. For each newly loaded date: run the scan → write `results/DATE.parquet`; update match history and outcomes; write `latest.json`.
5. If today's file is not published yet (404 on a trading day before `retry_until`), exit with code 2 and a log message ("not published yet"); the scheduler retries.

**Windows Task Scheduler** (README gives click-by-click steps and also a one-line `schtasks` command): run `run_scan.bat` at 19:00 Mon–Fri, repeat every 20 minutes until 23:00 if the last run exited with code 2, "run as soon as possible after a missed start" enabled. The dashboard catch-up (section 12) covers days when the laptop was off.

Locking: a lock file `data/.scan.lock` prevents the scheduler and the dashboard button running at the same time.

---

## 14. Backtest: signal study (`backtest.py`)

Purpose: "Out of 100 signals of setup S, how many succeeded?" for every setup, using every stock that traded in the last `years` years (including since-delisted ones).

### 14.1 No look-ahead rules (each one tested)
- Signals use only candles up to and including signal day t.
- Entry = open of t+1. If t+1 opens at upper circuit (open == high == upper band), the signal is "not fillable" and counted separately.
- Adjustment factors are applied so that only actions with ex-date ≤ the evaluated date affect that date's data as seen at that time (re-base prices: use the store's raw prices and divide by factors known by date t). Simplest correct approach: compute everything on the fully adjusted series. A split rescales all past prices, which does not leak future information about direction. Document the choice in code.
- Universe on date t = stocks in that day's bhavcopy that pass that day's filters (not today's list).

### 14.2 Success definition (default, config)
Entry at open(t+1). **Success** = within `max_days` (20) trading days, the high reaches entry × (1 + 10%) **before** any daily close is below that day's slow (12,3) Supertrend. If both happen on the same candle, count as failure (conservative). Also report targets 5% and 15%.

### 14.3 Metrics per setup (and per bucket, per regime)
Signals; not fillable; successes per 100; average gain on successes; average loss on failures (exit at next open after the close below the slow ST, or at day 20 close); average result per trade after `cost_round_trip_pct`; median days to target; 5/10/20-day forward returns (mean, median, % positive); max favourable and max adverse move within 20 days; the same for Nifty 50 over identical windows; difference vs Nifty.

Buckets: large (top 100 by 20-day average turnover that day), mid (101–250), small (rest of main board ≥ ₹10), penny (< ₹10), SME. Regime: Nifty 50 above / below its own cloud top on signal day.

Signal de-duplication: a stock that stays in the same setup for several days counts once per entry into that setup (a new signal needs at least one day out of the setup).

### 14.4 Parameter sweep
Grid over `sweep_fresh × sweep_near_pct` (16 runs). Report average result per trade and successes per 100 for each cell. Pick the best cell **on the first 2 years**, then report its result **on the last year only** (out-of-sample) next to it. Never pick parameters using the full period alone. Update `config.toml` only after the owner approves.

### 14.5 Output
`data/backtest/summary.parquet`, `signals.parquet` (every signal with its outcome), `sweep.parquet`, and a plain-language `data/backtest/REPORT.md` with the headline per setup in the form: "Setup D: 412 signals, 58 of 100 reached +10% before the stop, average result +2.1% per trade after costs, Nifty over the same windows +0.6%." (Numbers here are format examples only.)

---

## 15. Real-life trading simulation (`simulate.py`, `costs.py`)

Purpose: "If I had taken trades with this approach, out of 100 trades how many made profit and how many made loss, with real money and real costs?"

### 15.1 Rules (config `simulation`)
- Start capital ₹1,00,000. At most 10 open trades. Each new trade gets `cash_available / free_slots`, rounded **down** to whole shares (SME: whole lots). Skip if one share/lot costs more than the allocation.
- Signals each day: Main-group setups in `setups_traded`, ordered by score; take as many as free slots allow. A stock already held is not bought again.
- Entry: next day's open + slippage (by bucket). Skip if that open is at upper circuit.
- Exit: the first daily close below the slow (12,3) Supertrend → sell at the next open − slippage. If that open gaps lower, the fill is the gap open (never the stop line). If the stock hits lower circuit at the next open (open == low == lower band), the exit moves to the next candle that is not lower-circuit-locked (realistic penny behaviour).
- No target exit by default (see section 20, question 2). Optional config `take_profit_pct` (off).
- End of data: open trades are closed at the last close and marked "open at end".

### 15.2 Report
Trades taken; profit trades vs loss trades per 100; win rate; total P&L ₹ and %; CAGR; average win, average loss, biggest win, biggest loss; profit factor (gross wins / gross losses); max drawdown (₹ and %); longest losing streak; average holding days; equity curve vs Nifty 50 buy-and-hold with the same start capital; breakdown by setup and bucket; full trade list CSV.

**Luck check:** take the list of per-trade % results and replay them in `luck_check_runs` random orders with the same position sizing. Report 5th/50th/95th percentile of final capital, max drawdown and the number of profitable trades per 100 ("in 90% of orderings, between X and Y of 100 trades were profitable; final capital between ₹A and ₹B"). Fixed random seed for reproducibility.

### 15.3 Indian delivery costs (`costs.py`): VERIFY current rates; keep them in one table in code
Per order (equity delivery), approximate structure:
- Brokerage: configurable (₹0 or ₹20 per order; default ₹20, conservative).
- STT: 0.1% of value on buy and on sell.
- Exchange transaction charge (NSE): about 0.00297% of value (VERIFY; SME may differ).
- SEBI fee: ₹10 per crore.
- Stamp duty: 0.015% on buy only.
- GST: 18% on (brokerage + exchange charge + SEBI fee).
- DP charge: about ₹15–20 per scrip per sell day (configurable).
Unit test against a published brokerage calculator example.

---

## 16. Claude research on picked stocks

The owner chooses which stocks get researched. No API calls; Claude runs in the owner's normal Claude app or Claude Code.

### 16.1 Queue file `research/queue.json`
```json
{
  "requests": [
    {"symbol": "XYZ", "isin": "INE000X01010", "requested_at": "2026-12-09T21:14:00+05:30",
     "scan_date": "2026-12-09", "state_code": "D", "status": "pending"}
  ]
}
```
`status`: pending → done (with `report_path`) or failed (with `error`). The dashboard button appends (no duplicates for the same symbol and scan date).

### 16.2 `research/RESEARCH_INSTRUCTIONS.md` (create with this content)
```
When the owner says "research my picks":
1. Read research/queue.json; take every request with status "pending".
2. For each, read data/results/<scan_date>.parquet (the stock's row) and its history file.
3. Research on the web (news search, NSE/BSE corporate announcements, results calendar,
   screener-type fundamentals pages). Open every page you take a fact from; cite it.
4. Write research/reports/<scan_date>/<SYMBOL>.md using the template below.
5. Set the request's status to "done" with report_path. On failure set "failed" + error.
Never give buy/sell instructions; present facts, risks and a plan the owner can judge.

Template:
# <SYMBOL> (<name>): <setup code and name>, scan date <date>
## Chart read
Setup, which Supertrend turned last and when, cloud position and distance, checks passed
(list failed ones), nearest resistance levels (prior highs) and support (slow ST, cloud bottom, kijun).
## News and announcements (last 90 days)
Dated bullet list with sources.
## Results and events ahead
Next results date, AGM, ex-dates, lock-in expiries (SME/IPO).
## Red flags
Surveillance (ASM/GSM), promoter pledging, auditor changes, upper-circuit pattern on low
delivery, SME liquidity, unconfirmed price adjustments. "None found" if none.
## Trade plan (for the owner to judge)
Entry reference (next open), stop (close below slow ST at <value>), first target
(nearest resistance or 2× risk), risk per share, position size for ₹<budget> with max loss
₹<x> (from config), how many days similar past setups on this stock took.
## Sources
Every URL used.
```

### 16.3 Optional automation
A scheduled Claude task each evening at 21:00 that runs the instructions above against the project folder (the laptop must be on with the Claude desktop app open). Off by default.

---

## 17. Build phases, tasks and acceptance criteria

Each phase ends with: `pytest -q` all green, a short written summary for the owner, and a wait for "go".

### Phase 1: Data foundation
Tasks:
1. **VERIFY every source in 6.1:** download one sample of each, save it to `tests/fixtures/`, and write down actual URLs, columns and series codes (including SME) in `docs/SOURCES.md`. Update this spec's 6.1 if anything differs.
2. `nse_client.py` with warm-up, rate limit, retries, logging.
3. Parsers in `sources.py` → normalised schema 6.3 (UDiFF + any legacy format the backfill needs).
4. `calendar.py` with holidays and Muhurat handling.
5. `store.py` with append, integrity checks, load.
6. `adjust.py` (6.5) + corporate action cross-check.
7. `universe.py` (6.6).
8. Backfill command `python -m scanner.daily --backfill` (resumable, progress bar).
9. Tests: `test_store.py`, `test_adjust.py`, parsers against fixtures, calendar.

Acceptance (owner can check):
- [ ] Backfill finishes; `data/history/` has a file for every listed stock, including SME.
- [ ] For 20 sample stocks (3 large, 3 mid, 3 small, 3 penny, 3 SME, 2 with a split/bonus in the last 3 years, 1 recent IPO, 1 renamed such as ETERNAL/ZOMATO, 1 BE series), the last 30 adjusted daily closes match TradingView exactly (to the paisa).
- [ ] Re-running the backfill downloads nothing new.

### Phase 2: Engine v2
Tasks:
1. `indicators.py` exactly as section 7, fixing the four v1 differences (7.4).
2. Find the ETERNAL golden-value dates by matching OHLC; add `test_golden_tradingview.py`.
3. `states.py` (section 8), `checks.py` (section 9), `score.py` (section 10), `scan.py`.
4. `tests/synthetic.py`: builders producing price series for every one of the 30 cells and every edge case (section 18.2).
5. Results files and `latest.json` (section 11).

Acceptance:
- [ ] Golden values match within 0.1% (Supertrend lines exact to 2 decimals is the goal).
- [ ] 20 sample stocks: 3 Supertrends (value + colour), tenkan, kijun, cloud top/bottom match TradingView on 3 different dates each, within 0.1%.
- [ ] All 30 synthetic cells and all precedence cases pass.
- [ ] Full scan of every stock for one date takes under 60 s; counts by state sum to the universe size.

### Phase 3: Backtest + simulation
Tasks: `backtest.py` (14), `costs.py` and `simulate.py` (15), sweep, `REPORT.md`.
Acceptance:
- [ ] No-look-ahead tests pass (18.4).
- [ ] REPORT.md lists every setup with successes per 100, average result after costs, and Nifty comparison; split by bucket and regime.
- [ ] Simulation reports profit vs loss trades per 100, P&L, drawdown, luck-check range.
- [ ] Owner reviews and decides which setups stay in Main and whether to change fresh/near values.

### Phase 4: Dashboard + daily operation
Tasks: all 6 pages (section 12), catch-up on open, Refresh button, lock file, `run_scan.bat`, `run_dashboard.bat`, Task Scheduler instructions, README for the owner, switch off v1's GitHub Action.
Acceptance:
- [ ] After a fresh evening scan, every page shows correct data; Today lists every match (count equals `latest.json`).
- [ ] Closing the laptop for 2 trading days, then opening the dashboard, loads both days automatically.
- [ ] Stock page chart visually matches TradingView for 5 stocks (owner checks).
- [ ] Phone on same Wi-Fi can open the dashboard.

### Phase 5: Claude research
Tasks: queue button, `research_queue.py`, `RESEARCH_INSTRUCTIONS.md`, Analysis panel, report listing.
Acceptance:
- [ ] Pressing the button on 3 stocks adds 3 pending requests; "research my picks" in Claude produces 3 reports; they appear in the Analysis panels with sources.

### Phase 6: Full test before use + forward test
Run everything in section 18 end to end, then 4–8 weeks of forward testing (History page) before the owner relies on it.

---

## 18. Testing plan (complete)

### 18.1 Unit tests
- **Indicators:** ATR seeding; Supertrend band ratchet rules; flip exactly when TradingView flips (hand-computed 15-bar series); `bars_since_flip` and `last_flip_dir`; Ichimoku donchian windows; cloud offset; chikou index.
- **Adjust:** 1:1 bonus (factor 0.5), 1:5 split (0.2), rights (factor near 0.9x), no action (factor 1.0), dividend under threshold ignored, unexplained 40% gap flagged and not adjusted.
- **Store:** duplicate date overwrite + warning; out-of-order append rejected; integrity violations excluded.
- **Costs:** matches a published calculator example within ₹1.
- **Universe:** ETF/INF ISINs removed; SME included and tagged; penny boundary ₹9.99 penny, ₹10.00 not penny.

### 18.2 Scenario tests: all 30 cells (`test_states.py`)
`synthetic.py` builds an OHLC series (≥ 200 candles) for each (row, column) pair by composing segments (downtrend, base, rally, pullback) and then checks the classifier returns exactly the expected cell. Required cases:
- All 30 (row × column) combinations.
- Precedence: (a) 2 green + 3rd near after coming DOWN from 3 green → X, not A/C/F; (b) the same colours coming UP → A/C/F; (c) Main setup failing 3 checks → H with base_setup; (d) retest → G not K; (e) whipsaw → rejected; (f) stretched (16% above cloud) → rejected; (g) upper-circuit-locked → rejected.
- Boundary tests: exactly at `near` limit (inclusive), exactly at cloud top (inside), fresh window boundary (3 candles in, 4 candles out).
- Invariant: on a random sample of 500 synthetic stocks, every stock gets exactly one state_code.

### 18.3 Edge-case tests (`test_edge_cases.py`)
Split mid-series (no false red flip after adjustment); bonus; circuit-locked candle; new listing with 100 candles → too new; 6 trading days with no trades → excluded; symbol change (same ISIN) → one continuous history; series change EQ → BE; missing bhavcopy for a trading day → error logged, scan uses the last complete date and the header shows red; Muhurat candle; SME stock with lot size 1,200 (one-lot value computed); penny stock with 5 upper-circuit days → UC_DAYS flag.

### 18.4 Backtest correctness tests
- Look-ahead trap: a synthetic series whose signal-day close is followed by a big gap up. Entry must be the gap open (not the signal close).
- Same-candle target and stop → failure.
- A delisted stock (synthetic) still appears in the signals.
- De-duplication: 5 consecutive days in one setup = 1 signal.
- Out-of-sample split: the chosen sweep cell is selected using the first 2 years only (assert on dates used).

### 18.5 Simulation tests
Position sizing rounds down; SME whole lots; max 10 open trades respected; gap-down exit at gap price; lower-circuit exit delayed; costs deducted on both sides; luck check is reproducible with the fixed seed.

### 18.6 TradingView golden tests (`test_golden_tradingview.py`)
ETERNAL values from section 2, plus 20 stocks × 3 dates recorded by the owner in `tests/fixtures/tradingview_values.csv` (`symbol, date, st1, st2, st3, st1_color, st2_color, st3_color, tenkan, kijun, cloud_top, cloud_bottom`). Tolerance 0.1%. Colour must match exactly.

### 18.7 Full-run smoke test
`python -m scanner.daily --date <a past date>` on the real store: no exceptions, every stock classified, run time logged, `latest.json` valid, dashboard pages render (Streamlit `AppTest` for each page).

### 18.8 Strategy tests (owner's "out of 100")
Section 14 (signal study: successes per 100 per setup) and section 15 (trading simulation: profit vs loss trades per 100 with ₹ and costs, plus luck check), then the forward test (History page) for 4–8 weeks.

---

## 19. VERIFY list, risks and known pitfalls

**VERIFY before relying on (phase 1–2):**
1. ✅ **DONE 2026-12-09** — every URL and column in 6.1. SME series **are** in the UDiFF bhavcopy; codes are `SM`, `ST` and `SZ`. Evidence in `docs/SOURCES.md`, samples in `tests/fixtures/`.
2. ✅ **DONE 2026-12-09** — corporate actions, ASM, GSM, price band and holiday endpoints all reachable. GSM needed a URL the spec did not have (`/api/reportGSM`); there is no CSV version of either surveillance list.
3. ⬜ TradingView cloud `plot_offset` (25 vs 26) against the owner's chart — **ready for the owner.** `docs/phase2_sample_indicators.csv` prints the cloud top and bottom under BOTH offsets for 20 stocks on 3 dates each; the two differ on 44% of those rows, so one comparison settles it. Set `[ichimoku] plot_offset` to whichever column matches and nothing else changes.
4. ✅ **DONE in phase 2** — TradingView Supertrend direction and ATR seeding. The golden candles agree to 0.0002-0.0032% on settled data (see section 2), and `tests/test_indicators.py` replays the current-band rule over all 869 ETERNAL bars x 3 lines. The two rules diverge on exactly one bar, 2024-06-04 on the fast line, where v1 would have flipped a day late.
5. ⬜ Whether SME stocks are all trade-to-trade — **not answerable from any NSE file checked in phase 1.** `sec_list` gives SME securities a price band but says nothing about T2T. Needs an NSE circular or the owner's broker. Until then `t2t` for SME is an assumption, flagged as such.
6. ⬜ TradingView symbol format for SME stocks (chart link) — not an NSE source.
7. ⬜ Current Indian transaction charges (15.3) — not an NSE source, phase 3.
8. ✅ **DONE 2026-12-09** — Muhurat appears as its own date with a normal candle and `SsnId=F1` (checked 2025-10-21 and 2026-11-08). No duplicate-date case exists, so 6.7's merge is not built. The real finding is that **2026-11-08 was a Sunday**, so the trading calendar cannot be derived from weekdays.
9. ⬜ **New:** NSE edits these files without notice — the UDiFF reserved columns were renamed `Rsvd1`→`Rsvd01` between 2024 and 2026. Parsers select by column name and are covered by fixture tests; re-run those tests whenever a download looks wrong.

**Risks**
- NSE blocks or changes file formats without notice → raw files are kept; parsers are per-format with fixture tests; failures show red in the dashboard header, never silent.
- Corporate-action misses create false Supertrend flips → `prev_close` method + cross-check + UNCONFIRMED_ADJ/BIG_GAP flags.
- Backtest optimism (look-ahead, survivorship, ignoring costs, ignoring unfillable circuits) → each has a dedicated rule and test.
- Penny and SME stocks: thin trading, circuits and operator activity make backtest fills optimistic even with slippage. Report them separately and treat their numbers with extra caution.
- Overfitting the sweep → out-of-sample year shown next to every chosen value.
- The tool is a screener. Past success rates do not guarantee future results.

---

## 20. Open questions (defaults are used until the owner answers)

1. ~~**Dates of the ETERNAL golden candles** (section 2).~~ **✅ ANSWERED in phase 2:** candle 1 is 2026-11-03, candle 2 is 2026-12-09 (screenshot taken live, before the close settled), and the third screenshot is 2026-11-04. See section 2.
2. **Exit rule:** does the owner exit only on a close below the slow Supertrend, or also at a profit target? Default: slow Supertrend only; `take_profit_pct` available but off.
3. **Capital and position size** for the simulation. Default ₹1,00,000, 10 equal slots.
4. **Success definition:** +10% before a close below the slow Supertrend within 20 days. Default as stated; +5% and +15% also reported.
5. **SME liquidity minimum.** Default ₹10 lakh 20-day average turnover.
6. **Max loss per trade for the research trade plan** (16.2). Default 2% of capital.
7. **Setup B scope** (below vs inside the cloud): the map covers both (B for fresh, I/J for older), so no decision is needed unless the owner wants B limited to "below".

---

## 21. Intraday tracking (added 2026-12-18, waiving the section 1 non-goal)

The owner asked for live intraday tracking of the same rule across 1m, 2m, 3m, 5m, 10m,
15m, 30m, 1h and 4h, and reaffirmed it after the objections below were put to him. Built.
What follows is what it does and, as plainly, what it cannot do.

### 21.1 Source (VERIFIED 2026-12-18)

NSE moved its site to **www.nseindia.in** and replaced the per-symbol endpoints with a
Next.js API. Used here:

| What | Endpoint | Notes |
|---|---|---|
| Index constituents, live | `/api/NextApi/apiClient/marketWatchApi?functionName=getIndicesData&symbol=<index>` | ✅ One call returns **every constituent** with `lastPrice`, `open`, `dayHigh`, `dayLow`, `previousClose`, `totalTradedVolume`, `lastUpdateTime` and `marketStatus`. NIFTY 500 → 501 rows in ~1s. Answers after hours with the session's closing values. |
| Index names | `...?functionName=getIndexList` | ✅ The names the above accepts. |
| Per-symbol minute series | `/api/chart-databyindex?index=<SYMBOL>EQN` | ⚠️ Still answers, but **cleared outside market hours** and one request per symbol. Not used: does not scale to a scanner. |
| Single quote | `/api/quote-equity?symbol=<SYMBOL>` | ❌ Returns **403** to any scripted client, full browser headers included. Not used. |

Free, no key, no account, NSE's own publication: breaks none of the "never use" rules
(no Yahoo Finance, no broker API, no paid API). `[intraday].indices` defaults to
`NIFTY 500` + `NIFTY MICROCAP250`, which deduplicate to about **750 traded names for two
requests**. This is why a wide live universe is affordable at all; the old per-symbol
endpoint would have capped it near 60 symbols a minute.

### 21.2 What the data is, and is not

- **Snapshots, not ticks.** `live.snapshot()` is sampled on a timer
  (`[intraday].poll_seconds`, default 60) and bars are built from those samples. A high
  or low that happens between two samples is not in any bar. Lower the interval to
  narrow the gap; it cannot be closed.
- **No history, ever, before you start.** NSE publishes no intraday bar files, so there
  is nothing to backfill. Every bar is one this machine recorded.
- **One store, nine views.** Samples go to `data/intraday/ticks-YYYY-MM-DD.parquet` and
  every timeframe is resampled from them on read, anchored to 09:15. Bar volume is the
  rise in NSE's cumulative day total, which resets overnight.

### 21.3 The arithmetic that governs the feature

A 09:15–15:30 session is 375 minutes. The two halves of the method need very different
histories, and **every timeframe is shown as soon as the half it supports exists**:

* **Supertrends** need `max(slowest length, 14)` = **14** bars. The slow line is length
  12 and ATR14 needs 14 candles.
* **The cloud** needs `span_b + plot_offset` = **77** bars, because Ichimoku looks 52
  back and 26 forward.

| Timeframe | Bars per session | Supertrends after | Cloud after |
|---|---|---|---|
| 1m | 375 | day 1 | day 1 |
| 2m | 188 | day 1 | day 1 |
| 3m | 125 | day 1 | day 1 |
| 5m | 75 | day 1 | 2 |
| 10m | 38 | day 1 | 3 |
| 15m | 25 | day 1 | 4 |
| 30m | 13 | day 1 | 6 |
| 1h | 7 | 2 | 11 |
| 4h | 2 | **7** | **~38** |

So a 4h series answers the owner's own question — how many Supertrends are green and how
far the red one is — after about a week, while its cloud is still a month and a half
away. `scan_symbol()` returns two tiers accordingly:

* `cloud=True`: the full state map cell, the six checks and a score, exactly as the
  daily scan computes them;
* `cloud=False`: the Supertrend row code, green count and red-line gap, with **no cell
  and no score** — both need the cloud and neither is guessed. These rows sort after the
  scored ones, by green count then red-line gap.

4h remains a poor fit by construction: anchored to 09:15 it yields one full bar and a
2h15m stub each day. The page shows this table live (`intraday.coverage()`).

### 21.4 What is NOT claimed

**No intraday number here is backtested.** The three Supertrends and the cloud were
measured on daily candles over three years; nothing in this project has measured them on
a 5-minute candle, and there is no intraday history to measure them on. The page states
this at the top and the module repeats it. Consequently:

- no success rate, no cohort, no forward test and no simulation covers intraday;
- `scanner/costs.py` is **equity-delivery only** (brokerage zero, flat ₹15.34 DP per
  sell). Intraday brokerage is not zero and STT differs, so no cost or position figure
  is shown on the intraday page at all rather than shown wrong;
- the score's market component is neutral, because no intraday index series is recorded.

### 21.5 Running it

`run_intraday.bat` (or `python -m scanner.intraday`) samples for as long as the session
is open; `--once` takes a single sample; `--prune` drops tick files past
`[intraday].keep_days`. The dashboard's **Intraday** page reads what the recorder wrote
and has a *Sample now* button for a single snapshot. Holidays are not in the clock, so
the loop spends one request discovering a holiday rather than keeping a second calendar.

---

### 21.5a What the candles actually are (rewritten 29 Dec 2026)

The owner called the feature useless on 29 Dec and was right. The cause was the poll
rate: at 60s a 1-minute bar held exactly one sample, so open = high = low = close.
Measured over six recorded sessions: **100% of 1m bars had no range at all**, 37% of
2m, 14% of 3m. ATR, the three Supertrends and the cloud were all reading a flat line,
so every number on the fast timeframes was meaningless.

Three changes, and one honest limit:

* **Poll every 15s**, so a 1m bar holds about four samples. Four is the least that
  makes 1m mean anything and it is still an approximation. A true 1m candle needs tick
  data and no free NSE feed gives it; the page says so rather than implying otherwise.
* **Recover the true extremes.** The feed carries the day's running high and low, which
  only ratchet outward. When one moves inside a bar, that bar really traded there and
  the figure is exact, so the bar takes it. On 29 Dec one stock's sampled range was
  28.04-28.33 against a true 27.90-28.38. This recovers the extreme for exactly the
  bars that made a new one -- the breakout bar a setup turns on.
* **Drop 4h.** Two bars a session meant 39 sessions to a cloud, and the owner's list on
  29 Dec was 1m to 1h.

**RSI** was asked for the same day: Wilder's, length 14, reusing the `rma` that ATR
already uses, checked against Wilder's own published worked example (70.46). Bands come
from config, not the code.

### 21.5b The precomputed table

750 symbols across eight timeframes is about 90 seconds of work, so the page cannot do
it while someone waits. The recorder rebuilds the table every
`[intraday].scan_every_minutes` on a background thread -- a thread because a scan
outlasts the gap between samples, and a dropped sample cannot be recovered later while
a late scan costs nothing. Tick files are written to a temp name and renamed, since the
scan now reads them while the recorder writes them.

One pass builds each symbol's 1m bars once and rolls the rest up. Rolling up is exact
(first open, last close, extreme of the extremes, sum of the volumes) and, because the
extremes are recovered at 1m, a rolled-up bar is if anything finer than one resampled
straight from ticks. It took a full round from 180s to 90s.

The page offers two views: one timeframe in full detail, and one row a stock across all
eight, counting the timeframes where all three Supertrends are green. Agreement across
timeframes is the reason for recording them all, and it is the view for deciding before
the next session.

**Liveness.** Until 29 Dec the dashboard only saw data when a recorder leg ended -- up
to five and a half hours stale, which is not live by any definition. Today's ticks and
today's scan table are now a separate `live.tar.gz`, around 1.6 MB, published every
five minutes during the session, and the dashboard re-fetches it instead of keeping
whatever its container booted on. Freshness is therefore about five to seven minutes,
and that is the floor on free Actions: anything better needs the recorder and the
dashboard on the same machine.

### 21.6 Hosting

Two routes, because the first needs a credit card and the owner has none.

**A VM** (`docs/DEPLOY.md`, Oracle Cloud Always Free). Three systemd units: the evening
scan on a timer, the dashboard, and `nse-intraday.service` for the recorder. The
recorder has no timer -- its own loop checks the clock -- so it is simply left running.
Verified 2026-12-18: NSE's live market-watch API returns **HTTP 200 and real rows to a
datacenter IP**, which is a different host and mechanism from the bhavcopy files and so
needed its own check. Needs a card for identity verification.

**GitHub Actions** (`docs/DEPLOY_FREE.md`), for no card at all. Requires a **public**
repository, where GitHub-hosted runners are free and unlimited; a private one allows
~2,000 Linux minutes a month against the ~7,900 the recorder needs. Streamlit Community
Cloud serves the dashboard.

The data cannot be committed either way: one evening scan rewrites ~3,100 of the 3,546
per-symbol history files, 132 MB of churn, which git would keep forever (~2.7 GB a
month). It is published as **release assets** instead -- `core.tar.gz` nightly and
`intraday.tar.gz` each session -- and `scanner/bootstrap.py` fetches them when the
dashboard starts with an empty `data/`, which is every restart on Streamlit Community
Cloud. `data/raw` is never stored: 159 MB the scan can download again.

Two limits shape the Actions route and are documented there rather than hidden. A job
is killed at **6 hours** against a 6h15m session. And scheduled runs start late -- not
by minutes but by **3h21m to 4h12m**, measured on this repository on 18-19 December
2026, which would have cost the whole morning.

Neither has a fix inside Actions, so the recorder is a chain of three 5.5-hour legs
starting at 03:30 IST, nearly six hours early, handing over until one is alive at the
open. It absorbs 5h45m of lateness with nothing lost. `session_over()` is what makes
that affordable, and is deliberately not `not in_session()`: false before the open so
an early leg waits rather than collapsing the chain, true after the close so unneeded
legs exit in seconds rather than idling 5.5 hours each. The VM needs none of this.

---

## 22. Glossary

- **Bhavcopy:** NSE's daily file of every security's open, high, low, close, volume and turnover.
- **Supertrend:** a trailing line from ATR; green (below price) = uptrend, red (above price) = downtrend.
- **ATR:** average true range, how much a stock typically moves per day.
- **Ichimoku cloud (Kumo):** area between Senkou Span A and B plotted ahead; price above = bullish.
- **Tenkan / Kijun:** 9- and 26-period midpoints (conversion / base line).
- **Chikou:** today's close plotted 26 periods back (lagging span).
- **Fresh:** happened within the last N candles (config).
- **Near:** within min(3%, 1 ATR) of the line (config).
- **ASM / GSM:** NSE's Additional / Graded Surveillance Measures for risky stocks.
- **T2T:** trade-to-trade segment; every trade must be delivered, no intraday.
- **SME / NSE Emerge:** NSE's small-company board; trades in fixed lots.
- **Upper circuit:** the day's maximum allowed price; a stock locked there cannot be bought.
- **Out-of-sample:** data not used when choosing parameters; the honest test of a choice.

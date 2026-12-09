# NSE data sources — verified

Phase 1, task 1 of `BUILD_SPEC.md`. Every URL below was fetched live and the response
inspected; nothing here is copied from the spec unchecked.

- **Verified on:** 2026-12-09, ~19:35–19:50 IST, from the owner's laptop (Kolkata).
- **Method:** Python 3.14 standard library (`urllib` + `http.cookiejar`), browser-like
  headers, 1 s between requests. No third-party packages needed for the probe.
- **Samples saved to:** `tests/fixtures/` (zips kept as downloaded; extracted CSVs
  deleted because they are regenerable from the zips).
- **Trading date used:** 2026-12-09 (Wednesday). `DDMMYYYY` = `09122026`,
  `YYYYMMDD` = `20261209`, `DDMONYYYY` = `09DEC2026`.

Legend: ✅ verified working · ⚠️ works but differs from the spec · ❌ spec URL wrong

---

## 0. Client behaviour (feeds `nse_client.py`, task 2)

| Thing | Finding |
|---|---|
| `https://www.nseindia.com/` | **403** even with full browser headers. Do not use it as the warm-up page. |
| `https://www.nseindia.com/all-reports` | **200**, 658 KB, sets cookies. Use this as the warm-up page. |
| `https://www.nseindia.com/companies-listing/corporate-filings-actions` | **200**, 371 KB. Warm up here before the corporate-actions API. |
| Cookies received | `AKA_A2`, `_abck`, `bm_sz`, `nsit` |
| `nsearchives.nseindia.com` file downloads | Worked **without** cookies. Warm-up only needed for `www.nseindia.com/api/*`. |
| `Accept-Encoding: gzip` | NSE's **404 page is gzipped** and served as `text/html`. Decompress before inspecting a body, or a 404 looks like binary garbage. |
| Latency | Every request 0.1–0.6 s. The 1 req/s rate limit dominates, not the server. |

A trading-day file was available at 19:35 IST the same evening, so the 19:00 scan time in
`config.toml` is plausible but tight; the retry loop matters.

---

## 1. Daily candles — UDiFF CM bhavcopy ✅ (primary source)

```
https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{YYYYMMDD}_F_0000.csv.zip
```

- 2026-12-09 → **200**, 209,553 bytes, `application/zip`.
- Single member, same stem: `BhavCopy_NSE_CM_0_0_0_20261209_F_0000.csv`, **3,755 rows**.
- `TradDt` is ISO `2026-12-09`. `Sgmt=CM`, `Src=NSE`, `FinInstrmTp=STK` and `SsnId=F1`
  on every row.

**34 columns, in file order:**

```
TradDt, BizDt, Sgmt, Src, FinInstrmTp, FinInstrmId, ISIN, TckrSymb, SctySrs,
XpryDt, FininstrmActlXpryDt, StrkPric, OptnTp, FinInstrmNm,
OpnPric, HghPric, LwPric, ClsPric, LastPric, PrvsClsgPric, UndrlygPric, SttlmPric,
OpnIntrst, ChngInOpnIntrst, TtlTradgVol, TtlTrfVal, TtlNbOfTxsExctd, SsnId,
NewBrdLotQty, Rmks, Rsvd1, Rsvd2, Rsvd3, Rsvd4
```

Every column the spec expected is present, including `NewBrdLotQty`.

⚠️ **The reserved columns are not stable.** On 2026-12-09 they are `Rsvd1..Rsvd4`
with no trailing blank column; on 2024-01-02 they are `Rsvd01..Rsvd04` **plus a
trailing empty column name**. The parser must select the columns it needs by name and
ignore `Rsvd*` and blank headers — never read by position or assert the column count.

**Mapping to the normalised schema (spec 6.3):**

| 6.3 column | UDiFF source |
|---|---|
| `date` | `TradDt` (ISO) |
| `isin` | `ISIN` |
| `symbol` | `TckrSymb` |
| `series` | `SctySrs` |
| `open/high/low/close` | `OpnPric/HghPric/LwPric/ClsPric` |
| `prev_close` | `PrvsClsgPric` |
| `volume` | `TtlTradgVol` |
| `turnover` | `TtlTrfVal` (already ₹, not lakhs) |
| `trades` | `TtlNbOfTxsExctd` |
| `lot_size` | `NewBrdLotQty` |
| `deliv_pct` | not in this file — see source 3 |

⚠️ **Availability: 2024-01-01 onward, not July 2024 as the spec says.**

| Date tested | Result |
|---|---|
| 2023-06-15, 06-16, 06-20, 07-03, 08-01, 09-01, 10-02, 11-01, 12-01, 12-15, 12-29 | 404 |
| **2024-01-01** | **200** (first available) |
| 2024-01-02, 2024-07-08, 2025-10-21, 2026-11-08, 2026-12-09 | 200 |

So the 3.5-year backfill (≈ mid-June 2023 → today) needs the legacy format for roughly
the **June–December 2023 stretch only**, and UDiFF for everything from 2024-01-01.

### Series codes (`SctySrs`) present on 2026-12-09

| Group | Codes | Row counts |
|---|---|---|
| **Main board** | `EQ`, `BE`, `BZ` | 2,797 / 172 / 32 = **3,001** |
| **SME (NSE Emerge)** | `SM`, `ST`, **`SZ`** | 391 / 80 / 1 = **472** |
| Govt / bonds / debt | `GS` 51, `GB` 41, `N0` 27, `SG` 18, `N6` 10, `N5` 8, `N4` 7, `N1` 7, `TB` 4, other `N*` | ~180 |
| Rights entitlements | `RR` | 6 |
| Other | `IV` 12, `E1` 4, `BL` 2, `Y*`/`Z*` singletons | ~35 |

⚠️ **`SZ` is a third SME series code.** The spec's `sme_series = ["SM", "ST"]` misses it.
`SZ` also appears in `SME_EQUITY_L.csv` (1 security). Recommend
`sme_series = ["SM", "ST", "SZ"]`.

Lot sizes confirm the split: every main-board row has `NewBrdLotQty = 1`; SME lot sizes
range from 60 to 11,250 (most common 1000, 1200, 2000, 800, 1600, 500).

---

## 2. Older daily candles — legacy `cm<DDMONYYYY>bhav.csv.zip` ✅ (backfill only)

```
https://nsearchives.nseindia.com/content/historical/EQUITIES/{YYYY}/{MON}/cm{DDMONYYYY}bhav.csv.zip
```
`MON` and `DDMONYYYY` are uppercase, e.g. `.../2023/JUN/cm15JUN2023bhav.csv.zip`.

- 2023-06-15 → **200**, 91,812 bytes; member `cm15JUN2023bhav.csv`, **2,436 rows**.

**Columns:** `SYMBOL, SERIES, OPEN, HIGH, LOW, CLOSE, LAST, PREVCLOSE, TOTTRDQTY,
TOTTRDVAL, TIMESTAMP, TOTALTRADES, ISIN` + one trailing empty header.

- `TIMESTAMP` = `15-JUN-2023`. Has **ISIN**, so history keying still works.
- No `NewBrdLotQty` and no delivery column.
- Includes SME: `SM` 125, `ST` 8 on 2023-06-15.

**Availability:** 200 for 2023-06-15, 2023-12-29, 2024-01-02; **404** for 2024-07-08 and
2026-12-09. Discontinued during 2024, overlapping UDiFF in January 2024.

→ **Design note:** because the two formats overlap and both 404 outside their era, the
downloader does not need a hard-coded changeover date. Try UDiFF first, fall back to
legacy on 404, and let the holiday calendar decide whether a 404 on both means "holiday"
or "not published yet".

---

## 3. Delivery % — `sec_bhavdata_full_<DDMMYYYY>.csv` ✅

```
https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{DDMMYYYY}.csv
```

- 2026-12-09 → **200**, 405,489 bytes, `text/csv`, **3,587 rows**.
- 2023-06-15 → **200**, 273,229 bytes, **2,402 rows** (so it spans the whole backfill).

**Columns** — note the **leading space in every header except `SYMBOL`**, and that the
values are space-padded too:

```
SYMBOL, " SERIES", " DATE1", " PREV_CLOSE", " OPEN_PRICE", " HIGH_PRICE", " LOW_PRICE",
" LAST_PRICE", " CLOSE_PRICE", " AVG_PRICE", " TTL_TRD_QNTY", " TURNOVER_LACS",
" NO_OF_TRADES", " DELIV_QTY", " DELIV_PER"
```

Gotchas found in the sample:

- `DATE1` = ` 09-Dec-2026` (`DD-Mon-YYYY`, mixed case) — a third date format.
- ⚠️ `TURNOVER_LACS` is in **₹ lakh**, not ₹. Multiply by 100,000 to compare with
  UDiFF's `TtlTrfVal`.
- ⚠️ `DELIV_QTY` and `DELIV_PER` are the literal string `-` for trade-to-trade rows
  (seen on `21STCENMGM` series `BE`). Parse `-` → NaN, as spec 6.3 allows.
- ⚠️ **No `ISIN` column and no lot size.** Join to the bhavcopy on `SYMBOL` + `SERIES`
  for the day, which is safe within one date.
- Includes SME: series present are `EQ, SM, BE, ST, GS, GB, BZ, IV, RR, E1, SZ`.

Strip whitespace from headers and values before anything else.

---

## 4. Main-board equity list — `EQUITY_L.csv` ✅

```
https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv
```
(The `archives.nseindia.com` host v1 used was not needed; `nsearchives` works.)

- **200**, 186,772 bytes, **2,644 rows**.
- **Columns:** `SYMBOL, "NAME OF COMPANY", " SERIES", " DATE OF LISTING",
  " PAID UP VALUE", " MARKET LOT", " ISIN NUMBER", " FACE VALUE"` (leading spaces again).
- Series: `EQ` 2,436, `BE` 175, `BZ` 33. `MARKET LOT` is **1 for every row**.
- `DATE OF LISTING` = `06-OCT-2008` (`DD-MON-YYYY`, uppercase).
- Contains **no `INF` ISINs**, i.e. no funds/ETFs.

### ETF / fund exclusion — one rule is enough

Of the 3,001 main-series rows in the 2026-12-09 bhavcopy, **366 are absent from
`EQUITY_L.csv`, and all 366 have an ISIN starting `INF`** (e.g. `GOLD360`
`INF579M01BB5`, `BSLNIFTY` `INF209KB19D1`). On this date the two filters the spec
proposes — "keep only ISINs in the equity lists" and "drop `INF` ISINs" — select exactly
the same set.

**So the scannable universe on 2026-12-09 is 3,107 securities**, not 3,473: 2,635 main
board (EQ 2,431 + BE 172 + BZ 32) plus 472 SME. The 3,473 figure is the row count in the
allowed series *before* the 366 ETFs come out.

⚠️ One more reason the series whitelist has to come first: the **`BL` (block-deal
window) series repeats an equity's ISIN on the same date at a different price** — seen on
`PAYTM` (1709.15 BL vs 1718.00 EQ) and `BLACKBUCK` on 2026-12-09. Storing it would
overwrite that day's real close. After the whitelist, the day has exactly one row per
ISIN and per symbol.

→ Recommend keeping the **`INF` prefix rule** as the ETF filter: it needs no list file,
so a stale or failed `EQUITY_L.csv` download cannot silently drop real stocks. Keep the
series whitelist (`EQ/BE/BZ` + `SM/ST/SZ`) as the primary filter; it already removes
`RR` rights entitlements, `GS/GB/TB/N*` debt and the `Y*/Z*` oddities without needing
the lists at all. Use `EQUITY_L.csv` for **name, listing date and face value**, not as a
gate.

All 472 SME bhavcopy rows were present in `SME_EQUITY_L.csv` (0 missing).

---

## 5. SME equity list — `SME_EQUITY_L.csv` ⚠️

```
https://nsearchives.nseindia.com/emerge/corporates/content/SME_EQUITY_L.csv
```

- **200**, 40,531 bytes, **584 rows**. Series: `SM` 475, `ST` 108, `SZ` 1.

**Columns:** `SYMBOL, NAME_OF_COMPANY, SERIES, DATE_OF_LISTING, PAID_UP_VALUE,
ISIN_NUMBER, FACE_VALUE` + a trailing empty header.

❌ **The spec is wrong about this file: there is no `MARKET LOT` column.**
SME lot size must come from the bhavcopy's `NewBrdLotQty` (verified present and correct:
`AAKAAR` 1600, `AATMAJ` 2000, `ABH` 1200, `AGUL` 2000, `AJPACK` 800).

Other differences from `EQUITY_L.csv`, which matter for the parser:

- Headers use **underscores**, not spaces, and have **no leading space**.
- `DATE_OF_LISTING` = `08-Dec-26` — **two-digit year**, a fourth date format in this
  project. Parse it explicitly; do not share a date parser with `EQUITY_L.csv`.

---

## 6. Symbol changes — `symbolchange.csv` ✅

```
https://nsearchives.nseindia.com/content/equities/symbolchange.csv
```

- **200**, 70,542 bytes, 1,090 data rows.
- **Columns:** `"NAME OF THE COMPANY", "OLD SYMBOL", "NEW SYMBOL", "EFFECTIVE DATE"`.
- Date format `DD-MON-YYYY`.
- The rename the spec cares about is present and confirmed:
  `ETERNAL LIMITED, ZOMATO, ETERNAL, 09-APR-2025`.
- The file includes non-equity renames (last row is a bond, `780LTFL30 → 799LTFL30`);
  filter by the symbols actually in the universe.

---

## 7. Corporate actions — JSON API ✅ (needs cookie warm-up)

```
https://www.nseindia.com/api/corporates-corporateActions?index=equities&from_date=DD-MM-YYYY&to_date=DD-MM-YYYY
```
Headers: `Accept: application/json`, `X-Requested-With: XMLHttpRequest`,
`Referer: https://www.nseindia.com/companies-listing/corporate-filings-actions`.
Warm up on that referer page first.

- 01-11-2026 → 09-12-2026 → **200**, 57,768 bytes, a JSON **array**.
- **Fields per record:** `bcEndDate, bcStartDate, caBroadcastDate, comp, exDate,
  faceVal, ind, isin, ndEndDate, ndStartDate, recDate, series, subject, symbol`.
- Example: `{"comp": "Pitti Engineering Limited", "exDate": "02-Nov-2026",
  "isin": "INE450D01021", "series": "EQ", "subject": "Interim Dividend - Rs 2 Per Share",
  "symbol": "PITTIENG"}`.
- ⚠️ There is **no structured action type or ratio**. The kind of action (split, bonus,
  rights, dividend) and its ratio live only in the free-text `subject`. For spec 6.5 this
  is fine — factors come from `PrvsClsgPric`, and this API only has to *confirm* them, so
  matching on `isin` + `exDate` within ±3 trading days plus a keyword test on `subject`
  (`split`/`bonus`/`rights`) is enough. Do not try to compute factors from `subject`.
- Dates are `DD-Mon-YYYY`; absent dates are the string `-`, not null.

---

## 8. Price bands — `sec_list_<DDMMYYYY>.csv` ✅

```
https://nsearchives.nseindia.com/content/equities/sec_list_{DDMMYYYY}.csv
```

- 2026-12-09 → **200**, 177,719 bytes, **3,630 rows**.
- **Columns:** `Symbol, Series, "Security Name", Band, Remarks` — clean headers, no
  leading spaces.
- ⚠️ `Band` values are `20` (2,296), **`No Band`** (566), `5` (527), `10` (203), `2` (38).
  The `BAND:<2/5/10/20>` flag in spec 9.3 must handle the non-numeric `No Band`, which is
  the majority case for large liquid stocks.
- `Remarks` is `-` when empty.

---

## 9. ASM list ✅

```
https://www.nseindia.com/api/reportASM
```

- **200**, 44,443 bytes. Shape: `{"longterm": {"data": [...]}, "shortterm": {"data": [...]}}`.
- **Fields:** `asmSurvIndicator` (e.g. `"Stage I"`), `asmTime` (`09-Dec-2026`),
  `companyName`, `isin`, `series` (**often `null`**), `survCode` (e.g. `"STASM - I (11)"`),
  `survDesc`, `symbol`, `srno`.
- Key on `isin`, since `series` is unreliable. Stage comes from `asmSurvIndicator`.

## 10. GSM list ✅ (URL the spec did not have)

```
https://www.nseindia.com/api/reportGSM
```
`/api/reportGsm` also works (case-insensitive). `/api/report-gsm`, `/api/gsm`,
`/api/surveillance-asm` and the archive CSVs (`asm_longterm.csv`, `gsm_securities.csv`,
`GSM_Securities.csv`) all **404** — there is no file version, only this API.

- **200**, 16,934 bytes, a JSON **array** of 68 records.
- **Fields:** `companyName, gsmStage, gsmTime, isin, survCode, survDesc, symbol, srno`.
- ⚠️ `gsmStage` is a **Roman numeral** (`"LXII"`), not a number. The numeric stage appears
  inside `survCode` (`"IBC - Receipt & GSM 0 (62)"`). Store the raw string for the
  `GSM:<stage>` flag rather than parsing it.

Both lists are reachable in one request each, so spec 9.3's `SURV:unknown` fallback is
only for an outage, not an everyday case.

---

## 11. Trading holidays ✅

```
https://www.nseindia.com/api/holiday-master?type=trading
```

- **200**, 35,739 bytes. A dict keyed by segment:
  `CBM, CD, CM, CMOT, COM, EGR, FO, IRD, MF, NDM, NTRP, SLBS`. **Use `CM`.**
- `CM` holds **20 entries** (calendar 2026). Fields: `tradingDate` (`15-Jan-2026`),
  `weekDay`, `description`, `morning_session`, `evening_session`, `Sr_no`.
- The endpoint returned 2026 only, so it is a **current-year** master. Backfilling 2023–25
  holidays cannot come from this call; derive those trading days from which bhavcopies
  exist instead (the backfill downloads them anyway).

### ⚠️ Muhurat: the spec's calendar rule is wrong

`CM` contains `08-Nov-2026 | Sunday | "Diwali Laxmi Pujan*"` — the Muhurat session is
marked by a **trailing `*` in `description`**, and in 2026 it falls on a **Sunday**.

Both Muhurat dates tested have their **own bhavcopy on their own date**, with a normal
`TradDt` and `SsnId=F1`:

| Date | File | Rows | `TradDt` |
|---|---|---|---|
| 2025-10-21 (Tue) | UDiFF 200, 168,246 B | — | — |
| 2026-11-08 (**Sun**) | UDiFF 200, 195,856 B | 3,550 | `2026-11-08` |

Consequences for `calendar.py` (task 4):

1. **Trading days cannot be "weekdays minus holidays".** A Sunday was a trading day. The
   `*`-marked holiday rows are trading days, not closures.
2. A Muhurat session is just a short candle on its own date — **no date duplication was
   observed**, so the merge logic in spec 6.7 has no case to handle. Leave it unbuilt
   until a duplicate actually appears.

---

## 12. Index data — `ind_close_all_<DDMMYYYY>.csv` ✅

```
https://nsearchives.nseindia.com/content/indices/ind_close_all_{DDMMYYYY}.csv
```

- 2026-12-09 → **200**, 16,370 bytes, **153 rows** (one per index).
- **Columns:** `"Index Name", "Index Date", "Open Index Value", "High Index Value",
  "Low Index Value", "Closing Index Value", "Points Change", "Change(%)", Volume,
  "Turnover (Rs. Cr.)", P/E, P/B, "Div Yield"`.
- The index name for the market filter is exactly **`Nifty 50`** (title case, not
  `NIFTY 50`). Sectoral indices are in the same file.
- `Index Date` = `09-12-2026` (`DD-MM-YYYY`) — a fifth date format.
- ⚠️ Numbers can **omit the leading zero**: `Change(%)` came back as `.11` and `-.13`.
  `float()` handles both, but a regex or a strict decimal parser would not.

Sample row: `Nifty 50, 09-12-2026, 25937.9, 26041.85, 25840.2, 25963.35, 28.0, .11,
370802844, 33502.79, 21.15, 3.19, 1.31`.

---

## ⚠️ `prev_close` is NOT corporate-action adjusted

Discovered while building `adjust.py` (phase 1, task 6). This is the biggest finding of
phase 1, because spec 6.5's whole adjustment method rested on the opposite assumption.

`PrvsClsgPric` (UDiFF) and `PREVCLOSE` (legacy) are the **previous session's traded
close, unadjusted**. They do not move on an ex-date.

Measured over the full 3.5-year store: of **450** single-day close-to-close moves beyond
±40%, **437 had `prev_close[t] / close[t-1]` exactly 1.0** — 59 of 60 in the legacy era
and 378 of 390 in the UDiFF era. Worked example, IONEXCHANG's 1:10 split:

| Date | close | prev_close |
|---|---|---|
| 2023-06-09 | 4322.50 | 4061.50 |
| 2023-06-12 | **412.75** | **4322.50** |

What those 450 jumps actually are:

| Cause | Count | Adjusted? |
|---|---|---|
| Split / bonus / consolidation, in the corporate-action list | 262 | yes |
| Demerger | 19 | no — flagged |
| No corporate action at all (real moves, mostly penny and SME) | 168 | no — flagged |
| Near a dividend only (coincidence) | 1 | no |

So factors have to come from the corporate-action list's `subject` text, with prices used
to confirm them. That is what `adjust.py` does, and spec 6.5 was rewritten to match. On
the real store it yields **300 factors across 267 securities, 299 of them confirmed** by
the ex-date price move, against 34 factors and 4 confirmed for the `prev_close` method.

Two traps inside that, both found by checking the residuals:

1. **Same-date actions multiply.** SARVESHWAR did a 1:10 split *and* a 2:1 bonus on
   2023-09-15: 0.1 × ⅓ = 0.0333, and prices moved 0.0338. Keeping only one of the two
   under-adjusts by 3x. 15 securities had a same-date pair.
2. **A bonus can be of a different instrument.** `Scheme Of Arrangement - Bonus Ncrps
   46:1` is a bonus of preference shares; TVSHLTD's equity close moved 2.7%, not 98%.
   Subjects mentioning NCRPS, preference shares, debentures or warrants are not equity
   price factors.

---

## ⚠️ A face-value split re-issues the ISIN

NSE gives the company a **new ISIN** while the symbol stays the same, changing only the
last three characters: `INE570A01014` → `INE570A01022` (IONEXCHANG). **208 securities**
did this during the 3.5-year window, and all 208 pairs agreed on the first nine
characters.

This matters more than it looks. Keying history strictly per ISIN, as spec 6.4 says,
splits one company's history into two files — and the split then sits on the boundary
*between* the files, where nothing can see it, so the series is never adjusted. The store
therefore keys files by security (`same_security()` in `store.py`) and keeps `isin` as a
column.

---

## Changes needed in `BUILD_SPEC.md` 6.1 / `config.toml`

| # | Spec said | Actually |
|---|---|---|
| 1 | `sme_series = ["SM", "ST"]` | Add **`SZ`** → `["SM", "ST", "SZ"]` |
| 2 | `SME_EQUITY_L.csv` has **market lot** | It does not. Lot size comes from bhavcopy `NewBrdLotQty` |
| 3 | UDiFF starts July 2024 | Starts **2024-01-01**; legacy needed only for Jun–Dec 2023 of the backfill |
| 4 | Filter ETFs via equity-list ISIN membership | `INF` prefix alone is equivalent (366/366) and needs no list file |
| 5 | Price band is 2/5/10/20 | A majority value **`No Band`** also exists |
| 6 | GSM endpoint unspecified | `https://www.nseindia.com/api/reportGSM` |
| 7 | Trading days = weekdays − holidays | **Muhurat 2026-11-08 is a Sunday trading day**, flagged by `*` in the holiday description |
| 8 | — | `sec_bhavdata_full` has **no ISIN**; join on symbol+series |
| 9 | — | `TURNOVER_LACS` is in **lakhs**; `TtlTrfVal` is in rupees |
| 10 | — | UDiFF `Rsvd*` column names change between 2024 and 2026; select by name, never by position |
| 11 | — | Warm up on `/all-reports`; `nseindia.com/` itself 403s |

Five different date formats appear across these files (`2026-12-09`, `09-Dec-2026`,
`06-OCT-2008`, `08-Dec-26`, `09-12-2026`). `sources.py` should parse each file's dates
with that file's own explicit format and never guess.

---

## Still unverified (carried forward)

| Spec VERIFY item | Status |
|---|---|
| 19.1 URLs and columns | **Done** — this document |
| 19.2 CA / surveillance / price band / holiday endpoints | **Done** — all reachable |
| 19.8 Muhurat in the bhavcopy | **Done** — own date, normal candle |
| 19.3 Ichimoku `plot_offset` 25 vs 26 | Open — needs the owner's chart (phase 2) |
| 19.4 TradingView Supertrend direction / ATR seeding | Open — golden tests (phase 2) |
| 19.5 Are all SME stocks trade-to-trade? | Open — not answerable from these files. `sec_list` gives SME a price band but says nothing about T2T. Needs an NSE circular or the owner's broker. |
| 19.6 TradingView symbol prefix for SME | Open — not an NSE source |
| 19.7 Current transaction charges | Open — not an NSE source (phase 3) |
| 2023–2025 holiday lists | Open — `holiday-master` returns the current year only; derive from which bhavcopies exist |

Last legacy `cm<...>bhav.csv.zip` date was not pinned (200 on 2024-01-02, 404 on
2024-07-08). It does not matter: the downloader prefers UDiFF wherever UDiFF exists.

---

## Fixtures saved (`tests/fixtures/`, 2.0 MB)

| File | Source |
|---|---|
| `BhavCopy_NSE_CM_0_0_0_20261209_F_0000.csv.zip` | UDiFF, normal day |
| `BhavCopy_NSE_CM_0_0_0_20261108_F_0000.csv.zip` | UDiFF, **Sunday Muhurat** |
| `BhavCopy_NSE_CM_0_0_0_20251021_F_0000.csv.zip` | UDiFF, Muhurat 2025 |
| `cm15JUN2023bhav.csv.zip` | legacy bhavcopy |
| `sec_bhavdata_full_09122026.csv` | delivery %, current format |
| `sec_bhavdata_full_15062023.csv` | delivery %, backfill era |
| `EQUITY_L.csv`, `SME_EQUITY_L.csv`, `symbolchange.csv` | lists |
| `sec_list_09122026.csv` | price bands |
| `ind_close_all_09122026.csv` | index closes |
| `holiday_master_trading.json` | holidays |
| `corporate_actions_sample.json` | corporate actions, 01-11-2026 → 09-12-2026 |
| `asm.json`, `gsm.json` | surveillance |

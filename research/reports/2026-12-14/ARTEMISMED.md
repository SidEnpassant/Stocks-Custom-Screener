# ARTEMISMED (Artemis Medicare Services Limited): F — Above cloud, 3rd loading, scan date 2026-12-14

## Chart read

Close **342.85**, up 0.54% on the day. Score 65.70, second day in this state, no flags
and no rejection reasons.

The three Supertrends:

| Line | Colour | Value | Bars since flip |
|---|---|---|---|
| ST1 (10, 1) | green | 336.39 | 10 |
| ST2 (11, 2) | **red** | 342.96 | 12 |
| ST3 (12, 3) | green | 312.87 | 20 |

`last_turned` is 1: the fast line turned green 10 bars ago and is the most recent flip.
The one still red is the **middle** line, ST2 at 342.96 — eleven paise above the close.
That is the whole setup in one number. The stock closed essentially *on* the line that
has to flip, so this resolves quickly in one direction or the other.

Cloud: top 327.40, bottom 309.61, thickness 5.19% of price. Price is **4.51% above the
cloud top**. Tenkan 339.18 and kijun 325.90 are both below the close, which is healthier
than PRIMESECU's arrangement — the TK pair is supporting rather than capping.

Checks: **5 of 6 passed**, with the same caveat as any F — checks 5 and 6 do not apply
to this setup and pass automatically. Of the four that really apply, three passed:

- chk1 TK — pass (tenkan 339.18 > kijun 325.90)
- chk2 future cloud green — pass
- **chk3 Chikou clear — FAIL.** The close is not above both the close and the cloud top
  from 25 bars back, which fits a stock still working back toward a September high.
- chk4 kijun not falling — pass

Volume on the signal bar was **1.80× the 20-day average**, against PRIMESECU's 0.28×.
This move had participation behind it.

**Resistance:** 342.96 (red ST2, immediately overhead), then 354.95 (the 2026-12-14
high), then 378.80 (the 63-day and 252-day high, set 2026-09-25).
**Support:** 336.39 (ST1), 327.40 (cloud top), 325.90 (kijun), 312.87 (ST3), 309.61
(cloud bottom). `room_pct` 10.49.

## News and announcements (last 90 days)

From NSE's corporate filings for ARTEMISMED:

- **2026-12-08** — Disclosure under Regulation 30: **"Pendency of Litigation(s)/
  dispute(s) or the outcome impacting the Company"**.
  [PDF](https://nsearchives.nseindia.in/corporate/ARTEMISMED_08122026144107_Disclosure_PF_08_12_2026.pdf)
  I did not open this document, so I am not characterising what the litigation is or how
  material it might be. It is the one filing in the window that could matter and it is
  worth reading before committing money.
- **2026-12-04** — Analysts/Institutional Investors' Conference held 2026-12-10.
  [PDF](https://nsearchives.nseindia.in/corporate/ARTEMISMED_04122026113337_DAM_Investors_Conference_10_12_2026.pdf)
- **2026-12-04** — Analysts/Institutional Investors' Conference (Centrum Broking) held
  2026-12-09.
  [PDF](https://nsearchives.nseindia.in/corporate/ARTEMISMED_04122026112335_Investors_Conference_09_12_2026_Centrum_Broking.pdf)
- **2026-11-30** — Investors/Analysts' meeting held 2026-12-03.
  [PDF](https://nsearchives.nseindia.in/corporate/ARTEMISMED_30112026170307_Investors_Meet_30_11_2026.pdf)
- **2026-11-17** — Newspaper publication: special window for dematerialisation of
  physical securities.
  [PDF](https://nsearchives.nseindia.in/corporate/ARTEMISMED_17112026110448_Newspaper_Physical_17_11_2026.pdf)

**Three institutional meetings inside eight days** (3, 9 and 10 December) is the notable
pattern. The company's own investor page lists the same conferences plus one on
2026-11-11. The current leg up began around 2026-12-04, which overlaps that run of
meetings.

## Results and events ahead

From the company's investor page (https://www.artemishospitals.com/investors), all items
present and dated there:

- **Q2 and H1 FY27 results are already out** — the earnings presentation, the conference
  call transcript and the audio recording are all published.
- **22nd AGM held 2026-07-31**; voting results and scrutiniser's report published.
- Postal ballot results dated 2026-07-20.

NSE's financial-results feed returned nothing newer than February 2025 for this symbol,
so I have not quoted figures from it. The Q2/H1 FY27 earnings presentation on the
company's site is the primary source if you want the numbers.

**Next scheduled event:** Q3 FY27 results, due within 45 days of the 2026-12-31 quarter
end under SEBI LODR Regulation 33 — **by about 14 February 2027**. No board-meeting date
has been announced yet. That is beyond a short-term trade started now.

## Red flags

- **An open litigation disclosure filed 2026-12-08** that I have not read. Unquantified,
  not dismissed.
- **Liquidity is moderate, not good.** `turnover_avg20` is ₹5.99 crore — better than
  PRIMESECU, and impact cost is 0.11. But at 10:53 IST on 2026-12-15 the day's volume
  was 81,487 shares (₹2.84 crore) with top-of-book quantities in the tens. Fine for
  ₹10,000, not for a large position.
- **Not in F&O, not in any index** (`index_list` empty), so no passive support.
- **P/E 47.17 against a sector P/E of 46.21** (NSE's own figures) — priced in line with
  healthcare peers, which is to say richly, with no discount to cushion a disappointment.
- **A face-value split sits in this stock's history.** NSE's filings carry ISIN
  `INE025R01013` while the live quote reports `INE025R01021`; the face value is now ₹1.
  Only the last three characters differ, which is exactly the re-issue pattern
  `scanner/store.py`'s `same_security()` is built to recognise. The scan shows no
  `UNCONFIRMED_ADJ` or `BIG_GAP` flag, so the stored history is not suspect — but if a
  chart gap ever looks wrong on this name, that split is the first place to look.
- **Surveillance:** none. `flags` is empty and the scanner checks ASM/GSM every run.
- Price band 274.30–411.40 (±20%).

## Trade plan (for the owner to judge)

Same assumptions: capital ₹1,00,000, max loss per trade 2% = **₹2,000**, no more than a
tenth of capital in one name.

| | |
|---|---|
| Entry reference | next open; the 2026-12-14 close was 342.85 |
| Stop | close below the slow Supertrend at **312.87** |
| Risk per share | **₹29.98** (8.7% — wide) |
| Size by the 2% rule | 66 shares |
| Size by the 1/10 cap | **29 shares** ← the binding limit |
| Position | ₹9,943 |
| Loss if stopped | ₹869 + ₹37 costs = **₹906** |
| Round-trip cost | 0.37% of the position (`scanner/costs.py`) |
| First target | 354.95, the 2026-12-14 high — ₹12.10 up, **0.40× the risk** |
| Second target | 378.80, the 52-week high — ₹35.95 up, **1.20× the risk** |

Even the 52-week high is only 1.2 times the risk away. The honest framing is that an
8.7% stop on a stock whose nearest real resistance is 3.5% above does not offer an
attractive shape, whatever happens next.

**What past F setups on this stock did.** Over the full stored history there were 36
days classified F, of which 26 had the slow Supertrend green and below price, as today:

- reached +10% within 20 days: **6 of 26 (23%)**, median 8 days
- closed below the slow Supertrend first: **18 of 26 (69%)**, median day 12
- **median 20-day return: −5.66%**

This is materially worse than the same test on PRIMESECU (74% touched +10%, median
−1.83%). Two thirds of past F setups on ARTEMISMED hit the stop, and the median outcome
was a 5.7% loss over 20 days. The most recent three were 2026-07-07, 2026-07-10 and
2026-09-23. As with any such count these overlap, being consecutive days inside the same
episodes, so treat them as a handful of independent events rather than 26.

Set against the project's own standing result — no out-of-sample edge over 2023–2026,
and a money simulation down 40% while the Nifty gained 24% (`data/backtest/REPORT.md`)
— nothing in this report argues that the setup works. It describes what is there.

## Verdict

**The better company, the worse setup — and the opposite problem to PRIMESECU.**

Everything structural here is sounder. Liquidity is 2.4× better by turnover and impact
cost is 0.11 against 0.38. The signal bar came on **1.80× average volume**, so buyers
actually showed up. Tenkan and kijun sit below price supporting it rather than capping
it. It is a ₹5,504 crore hospital business, not a thinly traded shell.

And yet the case against it is stronger, because it comes from the stock's own record:

1. **Its history is genuinely bad for this setup.** Of 26 comparable past F days,
   **18 (69%) closed below the slow Supertrend** and only 6 (23%) touched +10%. Median
   twenty-day return **−5.66%**. That is not a marginal edge being eroded by costs; it
   is a setup that has mostly lost money on this particular stock.
2. **The reward shape is worse than PRIMESECU's.** ₹29.98 of risk for ₹12.10 to the
   first resistance is **0.40×** — you would be risking two and a half rupees for every
   one in the first leg. Even the 52-week high is only 1.20× away.
3. **There is an open question I could not close.** The Regulation 30 litigation
   disclosure of 8 December is unread and unquantified. It may be routine. It may not
   be. Taking a position before reading it is taking a risk you have not measured.
4. **No valuation cushion.** P/E 47.17 against a sector 46.21 — priced exactly like its
   peers, so a disappointment has nothing to land on.

The one genuinely interesting feature is the timing: the close sits **eleven paise under
the red ST2 at 342.96**, the very line that has to flip. That makes it binary and fast —
it resolves within days rather than drifting. Fast resolution is not the same as
favourable resolution, and on this stock's record the resolution has usually been down.

**What would change the picture:** reading the 8 December filing and finding it
immaterial; a close that clears 342.96 and holds above it, turning the middle Supertrend
green; and volume staying above average rather than fading after the three December
investor meetings. The first of those costs nothing and should come before anything else.

Against the project's standing result — no out-of-sample edge over 2023–2026, the money
simulation down 40% while the Nifty gained 24% — nothing here argues the setup works.
This is an assessment of the evidence, not a recommendation. You make the decision.

## Sources

- NSE quote, ARTEMISMED — https://www.nseindia.com/get-quotes/equity?symbol=ARTEMISMED
- NSE corporate filings, ARTEMISMED — https://www.nseindia.com/companies-listing/corporate-filings-announcements?symbol=ARTEMISMED
- The five filing PDFs linked above, on nsearchives.nseindia.in
- Artemis Hospitals investor page — https://www.artemishospitals.com/investors
- `data/results/2026-12-14.parquet` — the scan row
- `data/history/ARTEMISMED.parquet` — prices, volumes, the past-F study
- `scanner/costs.py`, `config.toml` — cost model and sizing defaults
- `data/backtest/REPORT.md` — the no-edge finding

# NSE Supertrend + Ichimoku scanner

Every evening after NSE closes, this scans **every stock listed on NSE** — main board
and SME — places each into one cell of a 30-cell state map built from your three
Supertrends and the Ichimoku cloud, and shows the matches on a dashboard on your own
laptop.

All data comes from NSE's own published files. No Yahoo, no Telegram, no broker account,
nothing paid.

> **Read this before you trade from it.** The backtest in this project found **no
> out-of-sample edge** over 2023–2026, and the money simulation lost 40% while the Nifty
> gained 24%. The numbers are on the Backtest and Simulation pages. Treat this as a
> screener that saves you hours of chart-flipping, and as a forward-test record that is
> still filling up — not as a system to follow.

---

## First-time setup (about 40 minutes, mostly waiting)

You need Python 3.12 or newer. Open PowerShell in this folder and run these in order.

**1. Create the environment and install what it needs** (~2 minutes)

```powershell
python -m venv .venv; .venv\Scripts\python.exe -m pip install -r requirements.txt
```

**2. Download three and a half years of history** (~30 minutes, resumable)

```powershell
.\run_scan.bat --backfill
```

It downloads one file per trading day at one request a second, which is deliberate —
NSE blocks anything faster. If it stops, run the same command again: it skips everything
already on disk and carries on.

**3. Download the index history** (~15 minutes, needed for the Nifty comparison)

```powershell
.\run_scan.bat --index-backfill
```

**4. Open the dashboard**

```powershell
.\run_dashboard.bat
```

Then open <http://localhost:8501>.

---

## Daily use

Double-click **`run_dashboard.bat`** and open <http://localhost:8501>.

If the laptop was off for a few days, the dashboard notices and offers to load the
missing days. You can also press **Refresh data** in the header at any time.

The header turns **red** when the data is older than the last trading day, so you can
tell at a glance whether you are looking at today.

For the routine itself - what to read in what order, and what the measured
numbers mean before acting on any of it - see
[docs/USING_THE_DASHBOARD.md](docs/USING_THE_DASHBOARD.md).

### The seven pages

| Page | What it is for |
|---|---|
| **Today** | Every match, with filters and a CSV download. Opens on the **high-conviction** list: the one filter in the study that was positive on both halves of the data. Untick it to see all of them. Start here. |
| **Stock** | One stock: chart with the three Supertrends and the cloud, the state card, the six checks, every stored number, and its own match history. |
| **Penny and SME** | The same table, pre-filtered, with lot size and what one lot costs. |
| **History** | Top: the **forward test** - what the high-conviction rule picked each evening, frozen, with outcomes filled in as the days pass. Below it: every match ever shown, which carries hindsight for the dates loaded at setup. |
| **Backtest** | The signal study and the 16-cell parameter sweep. |
| **Simulation** | The same signals with ₹1,00,000, ten slots, real costs and slippage. |
| **Intraday** | The same state map on live recorded bars, across 1m to 4h. **Nothing on this page is backtested** - see below. |

### Reading the Today table

- **ST** — the three Supertrend colours plus how far the red one is, e.g. `G G R 1.8%`
  means two green and the third 1.8% above the price.
- **Cloud %** — how far the cloud top is above the close. Negative means price is
  already above the cloud.
- **Checks** — how many of the six Ichimoku checks passed. Checks that do not apply to a
  setup show as `n/a` on the Stock page and count as passed.
- **Flip age** — candles since the most recent Supertrend flip. `0` means today.
- **Streak** — how many consecutive scans this stock has been in this state.
- **Score** — only sorts the list. It never hides anything.

### Intraday (1m to 4h)

Everything else here runs on NSE's published end-of-day files. The Intraday page does
not: NSE publishes no intraday bars, so this machine records its own by sampling NSE's
live market-watch feed every 60 seconds during the session.

**Start the recorder during market hours** (09:15-15:30 IST, Mon-Fri):

```
run_intraday.bat
```

Leave it running; it sleeps between samples and does not ask NSE for anything outside
session hours. `run_intraday.bat --once` takes a single sample to check it works, and
`run_intraday.bat --prune` deletes tick files past `[intraday].keep_days`.

Two things to know before you trade off it:

- **Every timeframe appears, but in two stages.** The three Supertrends need 14 bars;
  the cloud needs 77. So on a 375-minute session all nine answer "how many Supertrends
  are green, and how far is the red one" within a week — 4h takes 7 sessions — while the
  cloud, and with it the state map cell and the score, arrives later: 15m on day 4, 30m
  on day 6, 1h on day 11, **4h on about day 38**. Rows without a cloud show the
  Supertrend half and no score, rather than a guess. No data source can shorten this.
- **None of it is backtested.** The three Supertrends and the cloud were measured on
  daily candles. A setup on a 5-minute candle has no success rate behind it, no forward
  test, and no cost figure - `scanner/costs.py` covers equity delivery only, and
  intraday brokerage and STT are different. The page says so at the top.

---

### Running it off this laptop

Two routes, both documented:

- [docs/DEPLOY.md](docs/DEPLOY.md) — an Oracle Cloud VM. Needs a card for identity
  verification; an Indian debit card is often accepted. The better option if you can.
- [docs/DEPLOY_FREE.md](docs/DEPLOY_FREE.md) — **no card**: GitHub Actions runs the
  scan and the recorder, GitHub Releases hold the data, Streamlit Community Cloud
  serves the dashboard. Requires a public repository, and scheduled runs start late.

---

## Running the scan automatically

**This is already set up on this machine** as the scheduled task *NSE scanner evening
scan*: every day at 19:00, retrying every 30 minutes for 3 hours. It keeps the forward
test fed without you remembering to.

To set it up again, move it, or undo it:

```powershell
& .\tools\schedule_scan.ps1
```

```powershell
& .\tools\schedule_scan.ps1 -At 19:30
```

```powershell
& .\tools\schedule_scan.ps1 -Remove
```

No administrator rights needed: the task runs as you. The script also turns off the two
Task Scheduler defaults that would silently put holes in the forward test — skipping
the run on battery, and dropping a run missed while the laptop was off.

Check on it, or fire one now to test:

```powershell
Get-ScheduledTaskInfo -TaskName 'NSE scanner evening scan'
```

```powershell
Start-ScheduledTask -TaskName 'NSE scanner evening scan'
```

`LastTaskResult` of `0` is a clean run, `2` means NSE had not published yet and the
retry will pick it up, and `267009` means it is running right now.

Every day rather than Mon–Fri on purpose: NSE holds the odd Saturday session, and on a
day with no session the scan exits 2 and changes nothing — so running daily is simpler
and more correct than guessing which days trade.

A lock file stops the scheduled run and the dashboard's Refresh button from colliding.

### Or run it on a server instead of this laptop

**[docs/DEPLOY.md](docs/DEPLOY.md)** moves the whole thing to an always-on server on
Oracle Cloud's Always Free tier — no cost, no laptop, dashboard reachable from
anywhere. `deploy/` holds the Linux equivalents of the two `.bat` files and the
scheduled task: a shell script, a systemd service and a timer.

The spec assumed this was impossible because NSE blocks cloud servers. Measured on
2026-12-14, that is no longer true — see the note in BUILD_SPEC section 5.

---

## Where everything lives

```
config.toml        every threshold and setting. Change numbers here, never in code.
scanner/           the engine: download, store, indicators, state map, scan, backtest
dashboard/         the Streamlit pages
docs/SOURCES.md    which NSE file every number comes from, verified
data/              downloads, history, results, backtest output (not in git)
tests/             293 tests
BUILD_SPEC.md      the full specification this was built from
```

Nothing in `data/` is precious: it can all be rebuilt from NSE. The raw downloads are
kept untouched, so re-parsing never needs the network:

```powershell
.\run_scan.bat --rebuild-store
```

---

## Things worth knowing

**Corporate actions.** NSE's `prev_close` is **not** adjusted on an ex-date, so splits
and bonuses are detected from NSE's corporate-action list and confirmed against the
price move — 300 actions found, 299 confirmed. Rights issues and demergers are
**flagged but never adjusted**, because no free NSE file gives the ratio. About 205
securities carry that caveat and will not line up with TradingView.

**What the scanner refuses to show.** A stock below the liquidity floor (₹1 crore
20-day turnover on the main board, ₹10 lakh for penny and SME), stretched far above the
cloud, whipsawing, or locked at the upper circuit is listed under *Rejected* on the
Today page with its reason — never silently dropped.

**Surveillance.** If NSE's ASM/GSM list fails to download, stocks are flagged
`SURV:unknown`. That never reads as "clean".

**One setting still unconfirmed.** `plot_offset` (25 vs 26) decides where the cloud
sits. `docs/phase2_sample_indicators.csv` prints both side by side for 20 stocks —
compare one against your TradingView chart and set `[ichimoku] plot_offset` to whichever
matches.

---

## On your phone

`run_dashboard.bat` already listens on your whole network. On the same Wi-Fi, open
`http://<laptop-ip>:8501` — find the IP with `ipconfig`.

Windows Firewall will ask once; allow it on **private networks only**. If you missed
the prompt:

```powershell
New-NetFirewallRule -DisplayName "NSE scanner dashboard" -Direction Inbound -LocalPort 8501 -Protocol TCP -Action Allow -Profile Private
```

That only works on the same Wi-Fi, and only while the laptop is awake. To reach it
from anywhere, put it on a server — [docs/DEPLOY.md](docs/DEPLOY.md).

---

## If something looks wrong

| Symptom | What to do |
|---|---|
| Header is red | Press **Refresh data**. If NSE has not published yet, wait past 19:00 IST. |
| "No scan results yet" | Run `.\run_scan.bat` once. |
| A download fails | Run it again; it resumes. NSE rate-limits and occasionally returns 503. |
| Numbers look wrong for one stock | Open its Stock page and check the flags for `UNCONFIRMED_ADJ` or `BIG_GAP`. |
| Everything looks wrong | `.\run_scan.bat --rebuild-store` re-derives the store from the raw files, no network needed. |

Run the tests any time:

```powershell
.venv\Scripts\python.exe -m pytest -q
```

# Using the dashboard

How to run a day with this scanner, which page answers what, and what the project's
own measurements say about trusting any of it. It stops short of telling you what to
buy or sell -- the scanner has never been able to do that, and neither can this page.

Reference material lives elsewhere: [README](../README.md) lists the six pages and
every column; [BUILD_SPEC.md](../BUILD_SPEC.md) defines the setups and checks.

---

## Read this before the routine

Three numbers from `data/`, not opinions:

| Where | What it says |
|---|---|
| Simulation page | 214 trades, Rs 1,00,000 became **Rs 60,020** -- a 40% loss. 34 per 100 profitable, Rs 6,830 paid in costs, 50 days average hold. |
| Backtest page, Cohorts | Of five filters tried, **one** stayed positive on both halves of the data: *high conviction*, **+0.37%** per signal out of sample over 5,805 signals, 31 of 100 reaching +10% first. |
| History page, Forward test | **512 picks, 0 settled**, 0.9 of 8 weeks. No live rate yet. |

The simulation is the same signals run with real money and real costs, and it lost
money. The edge that survived is thin and single. The live test has not reported once.

So the routine below is a **paper-trading routine** until the forward test reaches 100
settled picks -- roughly mid-January. That threshold is `[forward_test].min_resolved`
in config.toml; it is the project's own design, not an extra caution.

---

## Evening, after 19:00 (about ten minutes)

The scan runs itself at 19:00 (scheduled task *NSE scanner evening scan*, retrying
every 30 minutes for 3 hours), so by the time you open the dashboard the day is in.

1. **Open the dashboard.** `run_dashboard.bat`, then <http://localhost:8501>.
   If the header is **red**, the data is older than the last trading day -- press
   **Refresh data** and wait before reading anything below it.
2. **Today page.** Leave *High conviction only* ticked. This is the rule the forward
   test is actually testing: setups L, G, F, D, no penny or SME, and only when the
   Nifty is above its own cloud. An empty list is a real answer, not a failure.
3. **Top 20.** The head of that same list, with `Shares`, `Position` and `Cost %` for
   the capital in `[watchlist]`. Names showing **0 shares** cost more than one slot --
   they are not holdable at that capital, whatever the setup looks like.
4. **Open the ones you care about on the Stock page** (next section).
5. **Write down entry, stop and size before you close the laptop.** Deciding these
   while the market is moving is how the plan gets abandoned.

If the Nifty is below its cloud the list will be empty on purpose. Over 2023-2026 the
same signals averaged a loss in that regime.

---

## Reading one candidate (Stock page)

In this order:

- **State and setup.** What the scanner thinks it is, and why.
- **Checklist, 6 checks.** Read it carefully: checks that do not apply to a setup show
  `n/a` **and count as passed**. "5 of 6" on an F setup is really 3 of 4 applicable.
- **Chart.** Three Supertrends and the cloud. The slow Supertrend line is where the
  exit sits -- look at how far below price it is before anything else.
- **Turnover.** `turnover_avg20` is 20-day average traded value. A name doing a few
  lakhs a day cannot be entered and exited at size, and every backtest number for it is
  optimistic.
- **Past matches and their outcomes.** The same symbol's own history of this setup.
  This is the most specific evidence the dashboard has about that stock.
- **Claude research.** Queue it from this page when a name matters enough to want
  filings, liquidity and the surrounding facts checked by hand. Reports land in
  `research/reports/<date>/<SYMBOL>.md`.

---

## How many positions the capital allows

The DP charge is a flat Rs 15.34 per sell, so cost per trade climbs sharply as
positions shrink. At Rs 30,000:

| Positions | Each | Round trip | Versus the +0.37% edge |
|---|---|---|---|
| 1 | Rs 30,000 | 0.27% | edge survives |
| 5 | Rs 6,000 | 0.48% | edge mostly gone |
| 10 | Rs 3,000 | 0.73% | negative |
| 20 | Rs 1,500 | 1.25% | clearly negative |

The measured edge is net of costs at about Rs 7,400 a position, which is what the
backtest used. Below that, the arithmetic works against you before any stock is
chosen. The `Cost %` column on the Top 20 does this sum per row.

Spreading a small account across many names feels safer and is not.

---

## Stop and exit

The project has measured exactly one exit: **close below the slow Supertrend**. That
is what the backtest and the simulation both use, and it held positions about 50 days
on average -- this is not a few-days trade.

Two numbers on the History page answer different questions, and the difference matters:

- **reached +10% first** -- whether price touched the target before the stop.
- **made money** -- whether the position actually ended up.

There is no profit-taking exit, so a pick can touch +10% and still exit below entry
once the Supertrend gives way. *Made money* is the column to read. The study's row
leaves it blank because the backtest only reported the +10% rate.

---

## Weekly, and after any change

- **History -> Forward test.** The only honest scoreboard here. Until it shows 100
  settled picks it shows a warning instead of a rate, on purpose.
- **Backtest page.** Re-run it after editing config.toml, or the tables below it
  describe settings you are no longer using.
- **Simulation page.** The least flattering view, and the one closest to what an
  account would have done.

Edit thresholds in `config.toml` only -- `[watchlist]` for list size and capital,
`[conviction]` for the rule itself. The dashboard re-reads the file on the next page
load, so no restart is needed.

---

## What the dashboard does not know

Liquidity at *your* size, anything in a filing or the news, whether the regime holds
tomorrow, and whether the thin edge it found in 2023-2026 is real or an artefact of
looking. It ranks; it does not decide. Every number it shows can be traced back to a
file in `data/` -- check one when it matters.

It never says buy or sell, and this document does not either.

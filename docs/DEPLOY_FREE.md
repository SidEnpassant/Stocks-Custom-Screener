# Hosting this with no credit card

`DEPLOY.md` puts the scanner on an Oracle Cloud VM. That needs a card for identity
verification, and so do the free tiers of AWS, GCP and Azure. **There is no free
always-on VM without one.**

This is the way round it: GitHub Actions runs the jobs, GitHub Releases hold the data,
and Streamlit Community Cloud serves the dashboard. All three are free, none asks for a
card, and the whole thing lives in the repository you already have.

The one condition: **the repository must be public.** GitHub's billing documentation is
explicit — *"The use of standard GitHub-hosted runners is free: in public repositories."*
A private repository gets about 2,000 Linux minutes a month and the recorder alone needs
roughly 7,900. Your code and NSE's public data become publicly readable. Nothing secret
is involved, but it is a real decision.

> If you have no payment method on file, GitHub **blocks** further usage once a quota is
> reached rather than billing you. You cannot run up a surprise invoice.

---

## Why the data is not in git

A single evening scan rewrites about **3,100 of the 3,546 per-symbol history files** —
132 MB of changed bytes. Git keeps every version of every file forever, so committing
the data would add roughly **2.7 GB a month**, permanently.

So the data lives in **release assets** instead, which sit outside the git object
database and can be replaced in place:

| Asset on the `data` release | Holds | Written by |
|---|---|---|
| `core.tar.gz` | `history/`, `results/`, `backtest/`, the small parquets | `scan.yml`, nightly |
| `intraday.tar.gz` | `intraday/` tick files | `intraday.yml`, each session |

`data/raw/` is never stored: 159 MB of bhavcopies the scan can download again.

---

## 1. Push the workflows

They are already in the repository:

```powershell
git add .github config.toml scanner docs tests
git commit -m "Host the scanner on GitHub Actions"
git push
```

## 2. Let Actions write releases

**Settings → Actions → General → Workflow permissions** → *Read and write permissions*
→ Save. Without this the jobs run and then fail at the last step, unable to upload.

## 3. Seed the data

The workflows start from whatever is on the `data` release. On a fresh repository that
is nothing, and the scan would backfill three and a half years from NSE — slow, and it
throws away history you already have. Upload yours once instead:

```powershell
cd C:\Users\bgame\OneDrive\Desktop\projects\nse-scanner
tar -czf core.tar.gz data/history data/results data/backtest data/factors.parquet data/index_history.parquet data/match_history.parquet data/forward_test.parquet
gh release create data --prerelease --title data --notes "Scanner data. Replaced automatically."
gh release upload data core.tar.gz --clobber
```

That is a ~150 MB upload, once. (`gh` is GitHub's CLI; `winget install GitHub.cli`.)

## 4. Check a run before trusting the schedule

**Actions → Evening scan → Run workflow.** Watch it fetch the release, scan, and upload.
Then **Actions → Intraday recorder → Run workflow** — outside market hours it will idle
and store nothing, which is correct and proves the plumbing.

## 5. Put the dashboard up

Go to **share.streamlit.io**, sign in with GitHub, **Create app**, pick this repository,
and set the main file to `dashboard/app.py`. No card, no configuration.

On first load the app finds an empty `data/`, reads `[cloud].data_release_url` from
`config.toml`, and downloads the two assets. That takes a minute; afterwards the
container has them. Point `data_release_url` at your own repository if you fork it.

---

## When things run

| | Cron (UTC) | IST | Why |
|---|---|---|---|
| Intraday recorder | `0 22 * * 0-4` | 03:30, Mon–Fri | Nearly six hours before the open |
| Evening scan | `35 13,14,15,16 * * *` | 19:05–22:05 | Fires four times; the scan is idempotent |

**Why the recorder starts at half past three in the morning.** GitHub's scheduler does
not run `schedule` workflows on time. Measured on this repository on 18-19 December
2026, every run started **3h21m to 4h12m after its cron** -- so a recorder set for
09:10 would have come up near half past one in the afternoon, having missed the morning.

There is no fix for that inside Actions and no setting that buys punctuality. So rather
than hope cron is prompt, the chain starts early enough that lateness does not matter:

| Delay | Leg 1 starts | Session missed |
|---|---|---|
| none | 03:30 IST | none |
| 4h (the worst seen) | 07:30 IST | none |
| 5h45m | 09:15 IST | none |
| 6h30m | 10:00 IST | 45 min |

Three legs of 5.5 hours hand over one to the next, covering 03:30 to 20:00 IST. A leg
is capped at 350 minutes because a job is killed at 360, and the session is 6h15m, so
no single job could ever cover it.

This is affordable only because of `--stop-after-close`. `session_over()` is
deliberately *not* `not in_session()`: before the open it is false, so an early leg
**waits** rather than exiting and collapsing the chain; after the close it is true, so
legs that can no longer see a trade exit in seconds instead of idling 5.5 hours each.
A verified chain hands over in 6-18 seconds.

NSE holidays are not in cron and do not need to be: the recorder stores nothing unless
the feed itself reports the market **Open**. This matters more than it sounds — the feed
answers on holidays with the previous session's closing values, and storing those would
invent a day of flat candles that never traded.

---

## What this costs you versus a real server

Be clear-eyed about these; they are the price of not having a card.

- **Scheduled runs start hours late.** Not minutes: 3h21m to 4h12m, measured here on
  two consecutive days. The chain above absorbs it, at the cost of roughly twelve hours
  of mostly-idle runner per trading day. A VM with a systemd timer starts on the second
  and needs none of this.
- **The repository is public.** Everything above depends on it.
- **Scheduled workflows are disabled after 60 days of repository inactivity.** If you
  stop committing, the recorder stops. GitHub emails first.
- **A job has no memory.** Every run reinstalls dependencies and downloads the data,
  so each one spends a few minutes before doing anything useful.
- **Streamlit Community Cloud sleeps** when unused and restarts cold, re-downloading the
  assets on the next visit.

If any of that matters, the Oracle route in `DEPLOY.md` is strictly better, and an
Indian **debit** card is often accepted for its verification.

---

## Troubleshooting

| Symptom | Cause |
|---|---|
| Last step fails, `HTTP 403` | Step 2 not done: workflow permissions are still read-only. |
| `no core.tar.gz on release 'data' yet` | Step 3 not done. Harmless — the scan backfills — but slow. |
| Recorder ran and stored nothing | Correct on a holiday or outside 09:15–15:30 IST. The log says `market is Closed`. |
| Dashboard shows no data | `[cloud].data_release_url` points at the wrong repository, or nothing has been published. |
| Intraday page empty mid-session | The recorder started late, or the morning job failed. Check **Actions**. |

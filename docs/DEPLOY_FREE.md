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
| Intraday recorder | `40 3 * * 1-5` | 09:10, Mon–Fri | Five minutes before the open |
| Evening scan | `35 13,14,15,16 * * *` | 19:05–22:05 | Fires four times; the scan is idempotent |

The recorder is **two jobs**, not one. A GitHub-hosted job is killed at six hours and
the session is six and a quarter, so `morning` runs 200 minutes and `afternoon` follows
it. Each stores what it recorded even if it fails, so losing the second job costs the
afternoon rather than the day.

NSE holidays are not in cron and do not need to be: the recorder stores nothing unless
the feed itself reports the market **Open**. This matters more than it sounds — the feed
answers on holidays with the previous session's closing values, and storing those would
invent a day of flat candles that never traded.

---

## What this costs you versus a real server

Be clear-eyed about these; they are the price of not having a card.

- **Scheduled runs start late.** GitHub's scheduler is best-effort and delays of five to
  thirty minutes are common under load. A late start means missing the open, which on a
  1-minute chart is the part you most wanted. A VM with a systemd timer does not do this.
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

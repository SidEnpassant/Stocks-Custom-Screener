# How these workflows keep the data

The scanner's data cannot live in git. A single evening scan rewrites about 3,100 of
the 3,546 per-symbol history files -- 132 MB of changed bytes -- so committing it would
add roughly 2.7 GB a month to the repository's history. Git never forgets, so that is
permanent and unrecoverable without rewriting history.

Instead the data lives in **release assets**, which are stored outside the git object
database and can be replaced in place:

| Asset on the `data` release | Holds | Written by |
|---|---|---|
| `core.tar.gz` | `history/`, `results/`, `backtest/` and the small parquets | `scan.yml`, nightly |
| `intraday.tar.gz` | `intraday/` tick files | `intraday.yml`, each session |

Two assets rather than one because the recorder does not need the 132 MB of daily
history to append a tick, and downloading it twice a session would be pure waste.

`data/raw/` is never kept: it is 159 MB of downloaded bhavcopies that the scan can
fetch again, and nothing reads it afterwards.

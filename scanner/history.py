"""Match history and its forward outcomes (spec 11.2).

One row per (date, isin) that appeared in a shown group, with 5/10/20-day outcomes
filled in once enough future candles exist. Every scan refreshes the rows that have
become measurable, so the file is the project's live forward-test record -- the one
number series that is not a backtest.

Deferred here from phase 2 on purpose: every row can be rebuilt from the per-date
results files, so nothing is lost by it arriving with the History page.
"""

from __future__ import annotations

import logging
from datetime import date

import numpy as np
import pandas as pd

from .config import MATCH_HISTORY_PATH, RESULTS
from .states import group_of

log = logging.getLogger(__name__)

#: groups that go into the history. "Rejected" and "Not shown" stay out (spec 11.2).
SHOWN_GROUPS = {"Main", "Watch", "Trend running", "Warnings"}

MATCH_COLUMNS = [
    "date", "isin", "symbol", "state_code", "group", "close", "score", "streak",
    "ret_5d", "ret_10d", "ret_20d", "max_gain_20d", "max_drop_20d",
    "hit_10pct_before_stop",
]


def result_dates() -> list[date]:
    return sorted(date.fromisoformat(p.stem) for p in RESULTS.glob("*.parquet")
                  if p.stem[:4].isdigit())


def collect_matches(dates: list[date] | None = None) -> pd.DataFrame:
    """Read the shown-group rows out of the per-date results files."""
    frames = []
    for day in (dates if dates is not None else result_dates()):
        path = RESULTS / f"{day.isoformat()}.parquet"
        if not path.exists():
            continue
        try:
            frame = pd.read_parquet(
                path, columns=["date", "isin", "symbol", "state_code", "group",
                               "close", "score", "streak"])
        except Exception as e:
            log.warning("could not read %s: %s", path.name, e)
            continue
        frames.append(frame.loc[frame["group"].isin(SHOWN_GROUPS)])

    if not frames:
        return pd.DataFrame(columns=MATCH_COLUMNS)
    out = pd.concat(frames, ignore_index=True)
    # typed explicitly: pandas 3 raises rather than silently upcasting, so a bool
    # written into a float64 outcome column would blow up mid-rebuild
    for column in ("ret_5d", "ret_10d", "ret_20d", "max_gain_20d", "max_drop_20d"):
        if column not in out.columns:
            out[column] = pd.Series([np.nan] * len(out), dtype="float64")
    if "hit_10pct_before_stop" not in out.columns:
        out["hit_10pct_before_stop"] = pd.Series([pd.NA] * len(out), dtype="boolean")
    return out[MATCH_COLUMNS].drop_duplicates(subset=["date", "isin"], keep="last")


def _outcomes_for(history: pd.DataFrame, day: date, entry_close: float) -> dict:
    """Forward measures from the candle after `day` (spec 11.2).

    Measured from the next day's OPEN, the same entry the backtest uses, so the live
    record and the study are comparable rather than one flattering the other.
    """
    dates = list(history["date"])
    if day not in dates:
        return {}
    i = dates.index(day)
    if i + 1 >= len(dates):
        return {}

    open_ = history["open"].to_numpy(dtype="float64")
    high = history["high"].to_numpy(dtype="float64")
    low = history["low"].to_numpy(dtype="float64")
    close = history["close"].to_numpy(dtype="float64")
    entry = float(open_[i + 1])
    if not np.isfinite(entry) or entry <= 0:
        return {}

    out: dict = {}
    for days in (5, 10, 20):
        j = i + days
        out[f"ret_{days}d"] = (round(float(close[j] / entry - 1.0) * 100.0, 3)
                               if j < len(close) else np.nan)

    last = min(len(close) - 1, i + 20)
    if last > i:
        window_high = np.nanmax(high[i + 1: last + 1])
        window_low = np.nanmin(low[i + 1: last + 1])
        out["max_gain_20d"] = round(float(window_high / entry - 1.0) * 100.0, 3)
        out["max_drop_20d"] = round(float(window_low / entry - 1.0) * 100.0, 3)

        # +10% before a close below the slow Supertrend, the backtest's definition
        from . import indicators as I
        from .config import CFG

        length, factor = CFG.supertrend.trio[-1]
        slow = I.supertrend(high, low, close, int(length), float(factor)).line
        target = entry * 1.10
        hit = None
        for j in range(i + 1, last + 1):
            stopped = bool(np.isfinite(slow[j]) and close[j] < slow[j])
            reached = bool(high[j] >= target)
            if reached and stopped:
                hit = False       # same candle counts against, as in spec 14.2
                break
            if reached:
                hit = True
                break
            if stopped:
                hit = False
                break
        # Only judged once the FULL 20-day window has passed. Recording an early
        # outcome sooner would inflate the rate: the rows still pending are exactly
        # the ones that have neither hit +10% nor stopped, and the backtest counts
        # those as failures. Waiting keeps this number comparable with spec 14.2.
        if last - i >= 20:
            out["hit_10pct_before_stop"] = bool(hit) if hit is not None else False
    return out


def fill_outcomes(matches: pd.DataFrame) -> pd.DataFrame:
    """Fill every outcome that has become measurable. Safe to re-run every scan."""
    if matches.empty:
        return matches

    from . import adjust, store

    factors = adjust.load_factors()
    index = store.read_index()
    out = matches.copy()

    out["hit_10pct_before_stop"] = out["hit_10pct_before_stop"].astype("boolean")
    needs = out["ret_20d"].isna() | out["hit_10pct_before_stop"].isna()
    for isin, group in out.loc[needs].groupby("isin"):
        stem = index.get(str(isin))
        history = (store.load(stem, adjusted=True, factors=factors) if stem
                   else pd.DataFrame())
        if history.empty:
            continue
        for row in group.itertuples():
            values = _outcomes_for(history, row.date, float(row.close))
            for key, value in values.items():
                out.at[row.Index, key] = value
    return out


def rebuild(dates: list[date] | None = None) -> pd.DataFrame:
    """Rebuild match_history.parquet from the results files and the store."""
    matches = fill_outcomes(collect_matches(dates))
    MATCH_HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    matches.to_parquet(MATCH_HISTORY_PATH, index=False)
    log.info("match history: %d row(s) over %d date(s), %d with a 20-day outcome",
             len(matches), matches["date"].nunique() if len(matches) else 0,
             int(matches["ret_20d"].notna().sum()) if len(matches) else 0)
    return matches


def load() -> pd.DataFrame:
    if not MATCH_HISTORY_PATH.exists():
        return pd.DataFrame(columns=MATCH_COLUMNS)
    return pd.read_parquet(MATCH_HISTORY_PATH)


def per_setup_record(matches: pd.DataFrame) -> pd.DataFrame:
    """The live forward-test record per setup (spec 12, page 4)."""
    if matches.empty:
        return pd.DataFrame(columns=["state_code", "matches"])

    rows = []
    for code, group in matches.groupby("state_code"):
        row = {"state_code": code, "name": "", "group": group_of(str(code)),
               "matches": len(group)}
        from .states import name_of
        row["name"] = name_of(str(code))
        for days in (5, 10, 20):
            values = group[f"ret_{days}d"].dropna()
            row[f"pct_up_{days}d"] = (round(float((values > 0).mean() * 100.0), 1)
                                      if len(values) else np.nan)
            row[f"median_{days}d"] = (round(float(values.median()), 2)
                                      if len(values) else np.nan)
            row[f"measured_{days}d"] = len(values)
        decided = group["hit_10pct_before_stop"].dropna()
        row["hit_10pct_per_100"] = (round(float(decided.astype(bool).mean() * 100.0), 1)
                                    if len(decided) else np.nan)
        row["decided"] = len(decided)
        rows.append(row)
    return pd.DataFrame(rows).sort_values("matches", ascending=False).reset_index(drop=True)

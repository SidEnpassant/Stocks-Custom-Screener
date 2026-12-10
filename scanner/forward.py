"""The conviction rule and its live forward test (spec 17, phase 6).

Two things live here because they must not drift apart: the rule that picks stocks,
and the frozen record of what it picked.

Everything else in the project is a backtest -- it reads the past and can be rebuilt,
so a change to `config.toml` silently rewrites history. This file cannot be rebuilt.
Each scan appends the day's picks once, with the wall-clock time and the rule in force,
and never touches a row again. If `[conviction]` is edited later, the old rows still
say what was actually picked, and the scorecard keeps them apart.

A pick is counted only once its whole 20-session window has passed. Counting early
exits as soon as they happen while winners still wait would bias the record downward,
which is the mistake the match-history hit rate made in phase 5.
"""

from __future__ import annotations

import logging
from datetime import date, datetime

import numpy as np
import pandas as pd

from . import indicators as I, store
from .config import CFG, FORWARD_TEST_PATH, RESULTS

log = logging.getLogger(__name__)

FORWARD_COLUMNS = [
    "signal_date", "isin", "symbol", "state_code", "close_at_signal", "room_pct",
    "score", "recorded_at", "rule",
    # filled in later, never rewritten once set
    "entry_date", "entry_price", "fillable", "success_10", "exit_date", "exit_price",
    "result_pct", "result_pct_after_costs", "ret_20d", "resolved",
]

_FLOAT = ("close_at_signal", "room_pct", "score", "entry_price", "exit_price",
          "result_pct", "result_pct_after_costs", "ret_20d")


def rule_text() -> str:
    """The rule in force, short enough to store on every row."""
    rule = CFG.conviction
    regime = "nifty-above-cloud" if bool(rule.require_nifty_above_cloud) else "any-regime"
    setups = ",".join(str(s) for s in rule.setups)
    dropped = ",".join(str(b) for b in rule.exclude_buckets)
    return f"{regime}|{setups}|-{dropped}"


def above_cloud_on(day: date) -> bool | None:
    """Was the market index above its own cloud top on or before `day`?

    The same series the backtest's regime split uses, so the rule on screen and the
    number behind it mean the same thing. None when the index history does not reach.
    """
    from .backtest import nifty_series

    series = nifty_series()
    if series.empty:
        return None
    upto = [bool(a) for d, a in zip(series["date"], series["above_cloud"]) if d <= day]
    return upto[-1] if upto else None


def pick(results: pd.DataFrame, day: date) -> pd.DataFrame:
    """config.toml's [conviction] rule, applied to one date's results.

    An empty frame is a real answer: below the cloud the rule says there is nothing
    here worth acting on, and the study agrees -- the same signals averaged a loss.
    """
    if results.empty:
        return results
    rule = CFG.conviction
    if bool(rule.require_nifty_above_cloud) and above_cloud_on(day) is not True:
        return results.iloc[0:0]
    keep = results["state_code"].isin([str(s) for s in rule.setups])
    dropped = {str(b).lower() for b in rule.exclude_buckets}
    if "sme" in dropped:
        keep &= ~results["board"].astype("string").str.lower().eq("sme").fillna(False)
    if "penny" in dropped:
        keep &= ~results["flags"].map(
            lambda v: "PENNY" in v if isinstance(v, (list, tuple)) else False)
    out = results.loc[keep]
    column = str(rule.sort_by)
    return out.sort_values(column) if column in out.columns else out


def load() -> pd.DataFrame:
    if not FORWARD_TEST_PATH.exists():
        return pd.DataFrame(columns=FORWARD_COLUMNS)
    return pd.read_parquet(FORWARD_TEST_PATH)


def _empty_outcomes(rows: int) -> dict:
    return {
        "entry_date": pd.Series([pd.NaT] * rows, dtype="datetime64[ns]"),
        "entry_price": pd.Series([np.nan] * rows, dtype="float64"),
        "fillable": pd.Series([pd.NA] * rows, dtype="boolean"),
        "success_10": pd.Series([pd.NA] * rows, dtype="boolean"),
        "exit_date": pd.Series([pd.NaT] * rows, dtype="datetime64[ns]"),
        "exit_price": pd.Series([np.nan] * rows, dtype="float64"),
        "result_pct": pd.Series([np.nan] * rows, dtype="float64"),
        "result_pct_after_costs": pd.Series([np.nan] * rows, dtype="float64"),
        "ret_20d": pd.Series([np.nan] * rows, dtype="float64"),
        "resolved": pd.Series([False] * rows, dtype="boolean"),
    }


def record(day: date) -> int:
    """Append the day's picks, once. Returns how many rows were added.

    A date already in the file is left exactly as it was: re-scanning an old date must
    not rewrite what the rule picked at the time.

    A date scanned long after the fact is refused outright. Its outcome is already in
    the store, so admitting it would make this a backtest wearing a forward test's
    name -- which is the whole thing phase 6 exists to avoid.
    """
    from .calendar import today_ist

    lag = (today_ist() - day).days
    if lag > int(CFG.forward_test.max_lag_days):
        log.info("forward test: %s scanned %d days late, not admitted", day, lag)
        return 0

    existing = load()
    if not existing.empty and day in set(existing["signal_date"]):
        return 0

    path = RESULTS / f"{day.isoformat()}.parquet"
    if not path.exists():
        return 0
    results = pd.read_parquet(path)
    shown = results.loc[~results["group"].isin(["Not shown", "Rejected"])]
    picked = pick(shown, day)
    if picked.empty:
        log.info("forward test: nothing picked for %s (rule %s)", day, rule_text())
        return 0

    fresh = pd.DataFrame({
        "signal_date": [day] * len(picked),
        "isin": picked["isin"].astype("string").to_numpy(),
        "symbol": picked["symbol"].astype("string").to_numpy(),
        "state_code": picked["state_code"].astype("string").to_numpy(),
        "close_at_signal": picked["close"].to_numpy(dtype="float64"),
        "room_pct": picked["room_pct"].to_numpy(dtype="float64"),
        "score": picked["score"].to_numpy(dtype="float64"),
        "recorded_at": [datetime.now().isoformat(timespec="seconds")] * len(picked),
        "rule": [rule_text()] * len(picked),
        **_empty_outcomes(len(picked)),
    })
    out = fresh if existing.empty else pd.concat([existing, fresh], ignore_index=True)
    FORWARD_TEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    out[FORWARD_COLUMNS].to_parquet(FORWARD_TEST_PATH, index=False)
    log.info("forward test: recorded %d picks for %s", len(fresh), day)
    return len(fresh)


def fill_outcomes() -> int:
    """Settle every pick whose full window has passed. Returns how many were settled.

    Uses the backtest's own `evaluate_signal`, so a forward result and a backtest
    result mean the same thing and can be compared directly.
    """
    from . import adjust
    from .backtest import evaluate_signal

    rows = load()
    if rows.empty:
        return 0
    pending = rows.loc[~rows["resolved"].fillna(False)]
    if pending.empty:
        return 0

    max_days = int(CFG.backtest.max_days)
    factors = adjust.load_factors()
    settled = 0
    for symbol, group in pending.groupby("symbol", sort=False):
        try:
            history = store.load(str(symbol), adjusted=True, factors=factors)
        except Exception as e:
            log.warning("forward test: could not load %s: %s", symbol, e)
            continue
        if history.empty:
            continue
        dates = list(history["date"])
        index = {d: n for n, d in enumerate(dates)}
        open_ = history["open"].to_numpy(dtype="float64")
        high = history["high"].to_numpy(dtype="float64")
        low = history["low"].to_numpy(dtype="float64")
        close = history["close"].to_numpy(dtype="float64")
        slow_line = I.supertrend_trio(high, low, close)[-1].line

        for position, row in group.iterrows():
            i = index.get(row["signal_date"])
            if i is None:
                continue
            # the whole window must exist, or an early stop would be counted while a
            # winner still waited -- that is a downward bias, not a result
            if i + max_days >= len(dates):
                continue
            outcome = evaluate_signal(i, str(row["state_code"]), dates, open_, high,
                                      low, close, slow_line)
            if outcome is None:
                continue
            rows.loc[position, "entry_date"] = pd.Timestamp(outcome["entry_date"])
            rows.loc[position, "exit_date"] = pd.Timestamp(outcome["exit_date"])
            for field in ("entry_price", "exit_price", "result_pct",
                          "result_pct_after_costs", "ret_20d"):
                rows.loc[position, field] = float(outcome[field])
            rows.loc[position, "fillable"] = bool(outcome["fillable"])
            rows.loc[position, "success_10"] = bool(outcome["success_10"])
            rows.loc[position, "resolved"] = True
            settled += 1

    if settled:
        rows[FORWARD_COLUMNS].to_parquet(FORWARD_TEST_PATH, index=False)
        log.info("forward test: settled %d picks", settled)
    return settled


def expectation() -> dict:
    """What the study measured for this rule, for the record to be judged against."""
    from .config import BACKTEST

    path = BACKTEST / "cohorts.parquet"
    label = str(CFG.conviction.label)
    if not path.exists():
        return {}
    table = pd.read_parquet(path)
    match = table.loc[table["cohort"] == label]
    if match.empty:
        return {}
    row = match.iloc[-1]
    return {
        "out_signals": int(row["out_signals"]),
        "successes_per_100": float(row["out_successes_per_100"]),
        "avg_result_after_costs": float(row["out_avg_result_after_costs"]),
    }


def scorecard() -> dict:
    """The live record so far: resolved picks only, plus what is still pending."""
    rows = load()
    weeks_target = int(CFG.forward_test.weeks)
    if rows.empty:
        return {"picks": 0, "resolved": 0, "pending": 0, "dates": 0, "weeks": 0.0,
                "weeks_target": weeks_target, "rules": [], "expectation": expectation()}

    dates = sorted(set(rows["signal_date"]))
    done = rows.loc[rows["resolved"].fillna(False) & rows["fillable"].fillna(False)]
    span_days = (dates[-1] - dates[0]).days if len(dates) > 1 else 0
    card = {
        "picks": len(rows),
        "resolved": len(done),
        "pending": int(len(rows) - len(done)),
        "dates": len(dates),
        "first_date": dates[0],
        "last_date": dates[-1],
        "weeks": round(span_days / 7.0, 1),
        "weeks_target": weeks_target,
        "rules": sorted(set(str(r) for r in rows["rule"])),
        "expectation": expectation(),
    }
    if len(done):
        card["successes_per_100"] = round(100.0 * float(done["success_10"].mean()), 1)
        # not the same number, and this is the one that answers "how many made money":
        # the rule has no profit-taking exit, so a pick can touch +10% and still exit
        # below the entry once the slow Supertrend gives way
        card["wins_per_100"] = round(
            100.0 * float((done["result_pct_after_costs"] > 0).mean()), 1)
        card["avg_result_after_costs"] = round(
            float(done["result_pct_after_costs"].mean()), 3)
        card["best"] = round(float(done["result_pct_after_costs"].max()), 2)
        card["worst"] = round(float(done["result_pct_after_costs"].min()), 2)
    return card

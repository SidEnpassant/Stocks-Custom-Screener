"""Intraday recording, bar building and scanning (section 21).

The daily scanner reads bhavcopies, which exist. Intraday bars do **not** exist: NSE
publishes no intraday history, free or paid-free, so there is nothing to download and
nothing to backfill. Every bar here is one this machine recorded itself, by sampling
`live.snapshot()` on a timer during the session. That has three consequences the rest
of the project does not have, and they are the reason this module is separate:

1. **History starts the day you start recording.** A timeframe is blank until enough
   bars exist for the cloud (52 + plot_offset candles). On a 375-minute session that is
   the same day for 1m, about a week for 15m, a month for 1h and roughly four months
   for 4h. `coverage()` reports exactly where each timeframe stands.
2. **Bars are sampled, not traded.** Open/high/low come from the samples inside the
   bar, so an extreme between two samples is missed. Lower `[intraday].poll_seconds`
   to narrow that gap. The daily scanner's bars are the exchange's own; these are not.
3. **Nothing here is backtested.** The three Supertrends and the cloud were measured on
   daily candles only. The same rule on a 5-minute candle is untested, and this module
   claims no edge for it -- it reports state, it does not say the state pays.

Storage is one parquet of raw samples a day (`data/intraday/ticks-YYYY-MM-DD.parquet`),
and every timeframe is resampled from it on read. One store, nine views, no duplication
and no chance of the timeframes disagreeing.
"""

from __future__ import annotations

import logging
import math
import time
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from scanner import checks as checks_mod
from scanner import indicators as I
from scanner import live, score, states
from scanner.calendar import IST
from scanner.config import CFG, INTRADAY, ensure_dirs

log = logging.getLogger(__name__)

#: pandas offset alias for each timeframe the config may name
RULES = {"1m": "1min", "2m": "2min", "3m": "3min", "5m": "5min", "10m": "10min",
         "15m": "15min", "30m": "30min", "1h": "60min", "4h": "240min"}


def min_bars() -> int:
    """Bars a timeframe needs before the cloud under the current candle exists.

    Derived from [ichimoku], not a setting of its own: the intraday page is subject to
    the same 52 + plot_offset requirement as every other candle in the project.
    """
    return I.min_candles_for_cloud()


def min_bars_supertrend() -> int:
    """Bars the three Supertrends need -- a sixth of what the cloud needs.

    This is the reason every timeframe appears on the page from its first week. The
    slow Supertrend is length 12 and ATR14 needs 14 candles, so the owner's own
    "two green and the third about to turn" is answerable on a 4h series after seven
    sessions, while its cloud is still a month and a half away. Gating both on the
    cloud's 77 bars hid a signal that was already there.
    """
    slowest = max(int(length) for length, _ in CFG.supertrend.trio)
    return max(slowest, 14)


def timeframes() -> list[str]:
    """The configured timeframes, rejecting any this module cannot resample."""
    wanted = [str(t) for t in CFG.intraday.timeframes]
    unknown = [t for t in wanted if t not in RULES]
    if unknown:
        raise ValueError(f"[intraday].timeframes has no rule for {unknown}; "
                         f"known: {sorted(RULES)}")
    return wanted


def _path(day: date) -> "object":
    return INTRADAY / f"ticks-{day.isoformat()}.parquet"


def session_bounds(day: date) -> tuple[pd.Timestamp, pd.Timestamp]:
    """The configured session as timestamps on `day`."""
    start = pd.Timestamp(f"{day.isoformat()} {CFG.intraday.session_start}")
    end = pd.Timestamp(f"{day.isoformat()} {CFG.intraday.session_end}")
    return start, end


# -- recording ---------------------------------------------------------------------

def record(indices: list[str] | None = None, *, day: date | None = None,
           force: bool = False) -> int:
    """Take one sample and append it to today's store. Returns rows written.

    Appending rather than overwriting is deliberate: each sample is a point in time and
    the bars are built from the series of them. A duplicate timestamp for a symbol (two
    samples inside the same second) is dropped, so a retry cannot double-count.

    Nothing is stored unless NSE says the market is open. The clock cannot tell: the
    feed answers on a holiday too, with the previous session's closing values, and
    stamping those with today's time would invent a day of flat candles that never
    traded. `force` stores anyway, which is what `--once` uses to test connectivity.
    """
    ensure_dirs()
    snap = live.snapshot(indices)
    if snap.empty:
        log.warning("intraday: snapshot returned no rows")
        return 0

    status = str(snap.attrs.get("market_status", "unknown"))
    if not force and status.strip().lower() != "open":
        log.info("intraday: market is %s; nothing stored", status)
        return 0

    day = day or snap["ts"].iloc[0].date()
    path = _path(day)
    if path.exists():
        snap = pd.concat([pd.read_parquet(path), snap], ignore_index=True)
    snap = (snap.drop_duplicates(subset=["symbol", "ts"], keep="last")
                .sort_values(["symbol", "ts"]).reset_index(drop=True))
    snap.to_parquet(path, index=False)
    return len(snap)


def recorded_days() -> list[date]:
    """Every day with a tick file, oldest first."""
    if not INTRADAY.exists():
        return []
    days = []
    for p in INTRADAY.glob("ticks-*.parquet"):
        try:
            days.append(date.fromisoformat(p.stem.removeprefix("ticks-")))
        except ValueError:
            continue
    return sorted(days)


def prune(keep_days: int | None = None) -> int:
    """Delete tick files older than [intraday].keep_days. Returns files removed."""
    keep = int(CFG.intraday.keep_days if keep_days is None else keep_days)
    days = recorded_days()
    doomed = days[:-keep] if len(days) > keep else []
    for d in doomed:
        _path(d).unlink()
    return len(doomed)


def ticks(symbol: str | None = None, *, days: int | None = None) -> pd.DataFrame:
    """Recorded samples, newest `days` files only, optionally for one symbol."""
    files = recorded_days()
    if days is not None:
        files = files[-days:]
    frames = []
    for d in files:
        df = pd.read_parquet(_path(d))
        if symbol is not None:
            df = df[df["symbol"] == symbol]
        if not df.empty:
            frames.append(df)
    if not frames:
        return pd.DataFrame(columns=live.COLUMNS)
    return pd.concat(frames, ignore_index=True).sort_values("ts").reset_index(drop=True)


# -- bars --------------------------------------------------------------------------

def in_session_only(df: pd.DataFrame) -> pd.DataFrame:
    """Drop samples taken while the market was shut.

    A sample taken in the evening -- by the page's "Sample now" button, or by a
    recorder left running -- repeats the closing price. Resampled it becomes a flat
    candle at, say, 20:45, which never traded. Those bars would count toward the 14 the
    Supertrends need and the 77 the cloud needs, and would feed a real ATR and a real
    Supertrend line with a price that did not move. Only samples inside the configured
    session build bars; the rest stay in the store as a record of what was fetched.
    """
    if df.empty:
        return df
    start = pd.to_datetime(str(CFG.intraday.session_start)).time()
    end = pd.to_datetime(str(CFG.intraday.session_end)).time()
    clock = df["ts"].dt.time
    weekday = df["ts"].dt.day_of_week < 5
    return df[(clock >= start) & (clock <= end) & weekday]


def bars(symbol: str, timeframe: str, *, days: int | None = None,
         source: pd.DataFrame | None = None) -> pd.DataFrame:
    """Resample recorded samples into OHLCV bars on `timeframe`.

    Bars are anchored to the session start, so a 15m bar runs 09:15-09:30 and not
    09:00-09:15. Empty periods -- the overnight gap above all -- are dropped rather
    than filled, so consecutive bars may span days; that is what makes a 4h or 1h
    series possible at all on a 6-hour session.

    `volume` is NSE's cumulative day total, so bar volume is its rise within the bar.
    The first bar of a day therefore carries that day's volume to that point, which is
    correct: the counter resets overnight.
    """
    if timeframe not in RULES:
        raise ValueError(f"unknown timeframe {timeframe!r}; known: {sorted(RULES)}")

    df = ticks(symbol, days=days) if source is None else source[source["symbol"] == symbol]
    df = in_session_only(df)
    if df.empty:
        return pd.DataFrame(columns=["ts", "open", "high", "low", "close", "volume"])

    df = df.sort_values("ts").set_index("ts")
    origin = pd.Timestamp(f"{df.index[0].date().isoformat()} {CFG.intraday.session_start}")
    grouped = df["price"].resample(RULES[timeframe], origin=origin)
    out = pd.DataFrame({
        "open": grouped.first(), "high": grouped.max(),
        "low": grouped.min(), "close": grouped.last(),
    })
    # cumulative within a day, so the rise inside the bar is this bar's volume
    cum = df["volume"].resample(RULES[timeframe], origin=origin).last()
    by_day = cum.groupby(cum.index.date)
    out["volume"] = by_day.diff().fillna(cum).clip(lower=0)

    return out.dropna(subset=["close"]).reset_index(names="ts")


def bars_per_session(timeframe: str) -> int:
    """Bars a full session yields on this timeframe, from the clock alone.

    Deliberately not measured from what has been recorded so far: two manual samples
    would otherwise make 1m look like a two-bar-a-day timeframe and report weeks of
    waiting for something that finishes this afternoon. The session length and the bar
    interval are fixed, so this is arithmetic, not an estimate.

    Polling slower than the bar interval is the one thing that can lower it -- you
    cannot build more bars than you take samples.
    """
    start, end = session_bounds(date(2000, 1, 3))      # any weekday; only the span matters
    minutes = (end - start).total_seconds() / 60.0
    per_bar = pd.Timedelta(RULES[timeframe]).total_seconds() / 60.0
    by_clock = math.ceil(minutes / per_bar)
    by_polling = math.ceil(minutes / max(1e-9, float(CFG.intraday.poll_seconds) / 60.0))
    return max(1, min(by_clock, by_polling))


def coverage(timeframe: str, *, source: pd.DataFrame | None = None) -> dict:
    """How far this timeframe is from having a cloud at all.

    The honest headline of the whole feature: a timeframe with fewer bars than the
    cloud needs cannot be scanned, however much the page would like to show it.
    `days_to_go` counts *full sessions of recording* still required, so it does not
    swing on how many samples happen to have been taken by hand so far.
    """
    need = min_bars()
    need_st = min_bars_supertrend()
    per_day = bars_per_session(timeframe)
    df = ticks() if source is None else source
    have = 0
    if not df.empty:
        busiest = df["symbol"].value_counts().idxmax()
        have = len(bars(busiest, timeframe, source=df))

    def sessions_for(target: int) -> int:
        return 0 if have >= target else math.ceil((target - have) / per_day)

    return {"timeframe": timeframe, "bars": have,
            "need_supertrend": need_st, "need_cloud": need,
            "supertrends": have >= need_st, "cloud": have >= need,
            "ready": have >= need_st,          # scannable at all, cloud or not
            "bars_per_day": per_day,
            "days_to_supertrend": sessions_for(need_st),
            "days_to_cloud": sessions_for(need)}


# -- scanning ----------------------------------------------------------------------

#: one row per symbol that could be classified on this timeframe.
#: `cloud` says which half of the method the row carries: with it, the full state map
#: cell and a score; without it, the Supertrend row alone, which is still the owner's
#: "two green and the third about to turn" and arrives six times sooner.
SCAN_COLUMNS = ["symbol", "timeframe", "cloud", "close", "setup", "group",
                "state_code", "row_code", "green_count", "checks_passed", "checks_na",
                "score", "red_line_gap_pct", "dist_top_pct", "atr_pct", "vol_surge",
                "bars"]


def scan_symbol(symbol: str, timeframe: str, *,
                source: pd.DataFrame | None = None) -> dict | None:
    """This symbol's state on this timeframe, as far as the bars allow.

    Two tiers, because the two halves of the method need very different histories:

    * from `min_bars_supertrend()` bars, the three Supertrends and their row code --
      how many are green, which turned last, how far the red one is;
    * from `min_bars()` bars, the cloud as well, and therefore the state map cell, the
      six checks and a score.

    A row in the first tier reports `cloud=False`, leaves the cell and score empty and
    is never scored against one that has a cloud. Returning it rather than nothing is
    the point: on a 4h series tier one arrives in a week and tier two in a month and a
    half, and the Supertrend half is the half the owner reads first.

    Mirrors `scan._row_for` wherever it can, so a cell and a score mean here what they
    mean on the daily page. What only end-of-day data can answer -- corporate actions,
    price bands, circuit counts, turnover -- is absent, not guessed.
    """
    frame = bars(symbol, timeframe, source=source)
    if len(frame) < min_bars_supertrend():
        return None

    high = frame["high"].to_numpy(dtype="float64")
    low = frame["low"].to_numpy(dtype="float64")
    close = frame["close"].to_numpy(dtype="float64")
    volume = frame["volume"].to_numpy(dtype="float64")
    i = len(close) - 1

    trio = I.supertrend_trio(high, low, close)
    atr14 = I.atr(high, low, close, 14)
    atr_pct = float(atr14[i] / close[i] * 100.0) if close[i] > 0 else float("nan")

    vol_avg20 = I.rolling_mean_excluding_today(volume, 20)
    vol_surge = (float(volume[i] / vol_avg20[i])
                 if np.isfinite(vol_avg20[i]) and vol_avg20[i] > 0 else float("nan"))

    row_code, detail = states.supertrend_row(trio, i, float(close[i]), atr_pct)

    row = {
        "symbol": symbol, "timeframe": timeframe, "cloud": False,
        "close": float(close[i]),
        "setup": "", "group": "Supertrends only", "state_code": "",
        "row_code": row_code, "green_count": detail["green_count"],
        "checks_passed": pd.NA, "checks_na": pd.NA, "score": float("nan"),
        "red_line_gap_pct": detail["red_line_gap_pct"],
        "dist_top_pct": float("nan"), "atr_pct": atr_pct, "vol_surge": vol_surge,
        "bars": len(frame),
    }

    if len(frame) < min_bars():
        return row                      # tier one: no cloud yet, and none invented

    ich = I.ichimoku(high, low, close)
    col_code, _ = states.cloud_column(float(close[i]), float(ich.cloud_top[i]),
                                      float(ich.cloud_bottom[i]), close, ich.cloud_top, i)
    cell = states.MAP[row_code][col_code] if col_code else "none"
    run = checks_mod.run_checks(cell, trio, ich, close, i, volume=float(volume[i]),
                                vol_avg20=float(vol_avg20[i]))
    state = states.classify(trio, ich, close, low, i, atr_pct, checks_passed=run.passed)
    setup = state.base_setup if state.state_code in ("H", "rejected") else state.state_code

    breakout_age = None
    if col_code == "C4":
        span = int(CFG.windows.fresh_breakout_candles)
        tops = ich.cloud_top[max(0, i - span + 1):i + 1]
        window = close[max(0, i - span + 1):i + 1]
        under = np.flatnonzero(np.isfinite(tops) & (window <= tops))
        breakout_age = int(len(window) - 1 - under[-1]) if len(under) else None

    # 63 bars only: the daily scan also looks back 252, which no intraday series has
    ceiling = I.rolling_max(high, 63)[i]
    room_pct = (float((ceiling - close[i]) / close[i] * 100.0)
                if np.isfinite(ceiling) and close[i] > 0 else float("nan"))

    row.update({
        "cloud": True, "setup": setup, "group": state.group,
        "state_code": state.state_code,
        # n/a checks count as passed (spec 9.1), so the n/a count is shown beside it
        "checks_passed": run.passed, "checks_na": len(run.not_applicable),
        "dist_top_pct": state.dist_top_pct,
        "score": score.score(
            setup if setup in score.SETUP_QUALITY else state.state_code,
            checks_passed=run.passed,
            flip_age=(detail["third_flip_age"] if detail["third_flip_age"] >= 0 else None),
            breakout_age=breakout_age,
            retest_age=0 if state.retest else None,
            red_line_gap_pct=state.red_line_gap_pct,
            near_limit_pct=state.near_limit_pct,
            dist_top_pct=state.dist_top_pct if state.dist_top_pct is not None else float("nan"),
            vol_surge=vol_surge, atr14_pct=atr_pct, room_pct=room_pct,
            # no intraday index series is recorded, so market has no opinion
            nifty_above_cloud=None, sector_above_cloud=None),
    })
    return row


def scan(timeframe: str, *, symbols: list[str] | None = None,
         source: pd.DataFrame | None = None) -> pd.DataFrame:
    """Every recorded symbol's state on one timeframe, best score first."""
    df = ticks() if source is None else source
    if df.empty:
        return pd.DataFrame(columns=SCAN_COLUMNS)
    names = symbols if symbols is not None else sorted(df["symbol"].unique())
    rows = [r for r in (scan_symbol(s, timeframe, source=df) for s in names) if r]
    if not rows:
        return pd.DataFrame(columns=SCAN_COLUMNS)

    # Rows with a cloud are scored and lead, best first. The rest have no score and
    # cannot be ranked against them, so they follow on the Supertrend half alone:
    # most green first, then the red line nearest to being crossed.
    table = pd.DataFrame(rows)
    table = table.sort_values(
        ["cloud", "score", "green_count", "red_line_gap_pct"],
        ascending=[False, False, False, True], na_position="last")
    return table.reset_index(drop=True)[SCAN_COLUMNS]


# -- the recorder loop --------------------------------------------------------------

def in_session(now: datetime | None = None) -> bool:
    """True while NSE's equity session is open on a weekday, by the clock alone."""
    now = now or datetime.now(IST)
    if now.weekday() >= 5:
        return False
    start, end = session_bounds(now.date())
    return start.time() <= now.time() <= end.time()


def session_over(now: datetime | None = None) -> bool:
    """True once today can hold no more trading: past the close, or a weekend.

    Note what this is not: `not in_session()`. Before the open it is False, so a job
    that starts at 03:30 waits for 09:15 instead of exiting -- which is the whole
    reason the cloud chain can start hours early.
    """
    now = now or datetime.now(IST)
    if now.weekday() >= 5:
        return True
    return now.time() > session_bounds(now.date())[1].time()


def run(*, once: bool = False, poll_seconds: int | None = None,
        minutes: float | None = None, stop_after_close: bool = False) -> None:
    """Sample on a timer for as long as the session is open.

    Holidays are not in the clock, so the loop also stops asking once NSE says the
    market is closed -- one wasted request a day on a holiday, against keeping a
    second holiday calendar in step.

    `minutes` stops the loop after that long. A systemd service does not need it and
    leaves it unset; a GitHub Actions job does, because a job is killed at six hours
    and the session is six and a quarter, so the day is covered by runs that hand over.
    Being killed mid-write is what this avoids.

    `stop_after_close` returns as soon as the day is done. It is what makes the cloud
    chain affordable: GitHub's scheduler has been observed 3-4 hours late, so the chain
    starts hours before the open and legs hand over until someone is alive at 09:15.
    Without this, every leg after the close would idle its full `minutes`; with it,
    they exit in seconds and only the legs that could still see a trade keep running.
    """
    every = int(CFG.intraday.poll_seconds if poll_seconds is None else poll_seconds)
    deadline = None if minutes is None else time.monotonic() + minutes * 60.0
    while True:
        if once or in_session():
            try:
                written = record(force=once)
                log.info("intraday: %d rows stored", written)
            except Exception as exc:                      # a bad sample must not end the day
                log.warning("intraday: sample failed: %s", exc)
        if once:
            return
        if stop_after_close and session_over():
            log.info("intraday: the session is over for today; stopping")
            return
        if deadline is not None and time.monotonic() + every > deadline:
            log.info("intraday: ran for the %.0f minutes asked; stopping cleanly",
                     minutes)
            return
        time.sleep(every)


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Record NSE intraday snapshots.")
    parser.add_argument("--once", action="store_true", help="take one sample and exit")
    parser.add_argument("--poll-seconds", type=int, default=None)
    parser.add_argument("--minutes", type=float, default=None,
                        help="stop after this many minutes (GitHub Actions caps a "
                             "job at 6 hours; the session is 6h15m)")
    parser.add_argument("--stop-after-close", action="store_true",
                        help="exit once the session is over, instead of idling out "
                             "the remaining minutes")
    parser.add_argument("--prune", action="store_true",
                        help="delete tick files past [intraday].keep_days and exit")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if args.prune:
        print(f"removed {prune()} old tick files")
        return 0
    run(once=args.once, poll_seconds=args.poll_seconds, minutes=args.minutes,
        stop_after_close=args.stop_after_close)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

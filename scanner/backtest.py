"""Signal study: "out of 100 signals of setup S, how many succeeded?" (spec 14).

**Why the state is computed in a second, vectorized way.** The live scan classifies one
candle at a time, which costs about 4 ms. The backtest needs a state for every stock on
every one of ~750 dates, and 2,800 x 750 x 4 ms is over two hours. `state_series()`
below computes the same rules across all bars at once with array operations, which
brings a full 3-year study to a few minutes.

Two implementations of the same rules is a real risk: a backtest that quietly disagrees
with the live scanner is worse than no backtest. `tests/test_backtest.py` therefore
asserts the two agree bar for bar on real stocks, so they cannot drift apart.

**No look-ahead (spec 14.1).** Signals use candles up to and including day t; entry is
the open of t+1; outcomes read t+1 onwards only. Prices are the fully adjusted series --
a split rescales the past without leaking anything about future direction, which spec
14.1 names as the simplest correct choice.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date

import numpy as np
import pandas as pd

from . import checks as checks_mod, indicators as I, score as score_mod, states
from .config import CFG
from .indicators import Ichimoku, Supertrend

log = logging.getLogger(__name__)

SIGNAL_COLUMNS = [
    "symbol", "isin", "board", "series", "setup", "signal_date", "entry_date",
    "entry_price", "close_at_signal", "fillable", "bucket", "turnover_avg20",
    "success_10", "success_5", "success_15", "days_to_target",
    "exit_date", "exit_price", "result_pct", "result_pct_after_costs",
    "ret_5d", "ret_10d", "ret_20d", "max_favourable_pct", "max_adverse_pct",
    "nifty_ret_5d", "nifty_ret_10d", "nifty_ret_20d", "regime",
]


# ------------------------------------------------------- the vectorized state series

def _rolling_any(mask: np.ndarray, window: int) -> np.ndarray:
    """True at i when any of bars i-window+1..i is True."""
    out = np.zeros(len(mask), dtype=bool)
    for shift in range(window):
        if shift == 0:
            out |= mask
        else:
            out[shift:] |= mask[:-shift]
    return out


def state_series(trio: list[Supertrend], ich: Ichimoku, high: np.ndarray, low: np.ndarray,
                 close: np.ndarray, volume: np.ndarray, *, board: str,
                 turnover_avg20: np.ndarray, vol_avg20: np.ndarray,
                 atr14_pct: np.ndarray, fresh_flip: int | None = None,
                 near_pct: float | None = None) -> pd.DataFrame:
    """row, column, cell and final state code for every bar. Same rules as states.py.

    `fresh_flip` and `near_pct` default to config and are the two knobs the parameter
    sweep varies (spec 14.4). Nothing else in the series depends on them, which is why
    one pass over a stock can produce every sweep cell.
    """
    n = len(close)
    greens = np.vstack([st.green for st in trio])
    g = greens.sum(axis=0)

    # --- the row (spec 8.1)
    near_limit = float(CFG.distance.near_pct) if near_pct is None else float(near_pct)
    limit = np.minimum(near_limit, float(CFG.distance.near_atr) * atr14_pct)
    limit = np.where(np.isfinite(atr14_pct), limit, near_limit)

    lines = np.vstack([st.line for st in trio])
    red_gap = np.full(n, np.nan)
    two_green = g == 2
    if two_green.any():
        # the one red line when exactly two are green
        red_idx = np.argmin(greens, axis=0)
        red_line = lines[red_idx, np.arange(n)]
        with np.errstate(divide="ignore", invalid="ignore"):
            gap = (red_line - close) / close * 100.0
        red_gap = np.where(two_green, gap, np.nan)

    ages = np.vstack([st.bars_since_flip for st in trio]).astype("float64")
    up_flips = np.vstack([st.last_flip_dir for st in trio]) == 1
    # age of the green line that flipped up most recently
    eligible = greens & up_flips
    masked = np.where(eligible, ages, np.inf)
    third_age = masked.min(axis=0)
    last_turned = np.where(np.isfinite(third_age), masked.argmin(axis=0) + 1, 0)

    fresh = int(CFG.windows.fresh_flip_candles) if fresh_flip is None else int(fresh_flip)
    near = np.isfinite(red_gap) & (red_gap <= limit)
    row = np.full(n, "R0", dtype="<U3")
    row[g == 1] = "R1"
    row[two_green & ~near] = "R2f"
    row[two_green & near] = "R2n"
    all_green = g == 3
    row[all_green] = np.where(third_age[all_green] < fresh, "R3f", "R3o")

    # --- the column (spec 8.2)
    top, bottom = ich.cloud_top, ich.cloud_bottom
    with np.errstate(divide="ignore", invalid="ignore"):
        dist_top_pct = (top - close) / close * 100.0
    cloud_near = float(CFG.distance.cloud_near_pct)
    was_under = _rolling_any(np.isfinite(top) & (close <= top),
                             int(CFG.windows.fresh_breakout_candles))

    col = np.full(n, "C1", dtype="<U2")
    below = close < bottom
    col[below & (dist_top_pct <= cloud_near)] = "C2"
    inside = (~below) & (close <= top)
    col[inside] = "C3"
    above = close > top
    col[above & was_under] = "C4"
    col[above & ~was_under] = "C5"
    no_cloud = ~(np.isfinite(top) & np.isfinite(bottom))

    # --- the map cell
    cell = np.full(n, "none", dtype="<U4")
    for row_code in states.ROWS:
        for col_code in states.COLUMNS:
            cell[(row == row_code) & (col == col_code)] = states.MAP[row_code][col_code]

    # --- the six checks (spec 9.1)
    passed, chk = _checks_series(cell, trio, ich, close, volume, vol_avg20)

    # --- rejections (spec 9.2)
    reject = _rejections_series(trio, ich, high, low, close, board=board,
                               turnover_avg20=turnover_avg20)

    # --- precedence (spec 8.5)
    weak = np.zeros(n, dtype=bool)
    window = int(CFG.windows.weakening_lookback)
    for st in trio:
        weak |= (st.last_flip_dir == -1) & (st.bars_since_flip < window)

    is_main = np.isin(cell, states.MAIN_SETUPS)
    fails_checklist = (6 - passed) >= int(CFG.checks.fail_threshold)
    retest = _retest_series(close, low, ich, cell)

    # a wider dtype than `cell`: numpy would silently truncate "rejected" to "reje"
    # inside a <U4 array, which is exactly the kind of bug a fixed-width string hides
    state_code = cell.astype("<U8")
    state_code[(cell == "K") & retest] = "G"
    state_code[is_main & fails_checklist] = "H"
    state_code[weak | (cell == "X")] = "X"
    state_code[reject != ""] = "rejected"
    state_code[no_cloud] = "rejected"

    return pd.DataFrame(
        {
            "row_code": row, "col_code": col, "cell": cell, "state_code": state_code,
            "green_count": g, "last_turned": last_turned, "third_age": third_age,
            "red_line_gap_pct": red_gap, "near_limit_pct": limit,
            "dist_top_pct": dist_top_pct, "checks_passed": passed,
            "reject_reasons": reject, "weakening": weak, "retest": retest,
            **{f"chk{k}": v for k, v in chk.items()},
        }
    )


def _checks_series(cell: np.ndarray, trio: list[Supertrend], ich: Ichimoku,
                   close: np.ndarray, volume: np.ndarray,
                   vol_avg20: np.ndarray) -> tuple[np.ndarray, dict[int, np.ndarray]]:
    n = len(close)
    lagging = int(CFG.ichimoku.lagging)
    tenkan, kijun = ich.tenkan, ich.kijun

    now_above = np.isfinite(tenkan) & np.isfinite(kijun) & (tenkan > kijun)
    cross = np.zeros(n, dtype=bool)
    cross[1:] = now_above[1:] & ~now_above[:-1]
    chk1 = now_above | _rolling_any(cross, 6)

    chk2 = ich.future_green.copy()
    twist = np.zeros(n, dtype=bool)
    twist[1:] = ich.future_green[1:] & ~ich.future_green[:-1]
    twist_recent = _rolling_any(twist, 10)

    back = lagging - 1
    chk3 = np.zeros(n, dtype=bool)
    if n > back:
        old_close = np.full(n, np.nan)
        old_top = np.full(n, np.nan)
        old_close[back:] = close[: n - back]
        old_top[back:] = ich.cloud_top[: n - back]
        chk3 = (np.isfinite(old_top) & (close > old_close) & (close > old_top))

    chk4 = np.zeros(n, dtype=bool)
    if n > 5:
        old_kijun = np.full(n, np.nan)
        old_kijun[5:] = kijun[:-5]
        chk4 = np.isfinite(kijun) & np.isfinite(old_kijun) & (kijun >= old_kijun)

    with np.errstate(divide="ignore", invalid="ignore"):
        thickness = (ich.cloud_top - ich.cloud_bottom) / close * 100.0
    thin_applies = np.isin(cell, list(checks_mod.THIN_CLOUD_SETUPS))
    chk5 = np.where(thin_applies,
                    np.isfinite(thickness) & (thickness < float(CFG.checks.thin_cloud_pct)),
                    True)

    vol_applies = np.isin(cell, list(checks_mod.BREAKOUT_VOLUME_SETUPS))
    with np.errstate(divide="ignore", invalid="ignore"):
        enough = (np.isfinite(vol_avg20) & (vol_avg20 > 0)
                  & (volume >= float(CFG.checks.breakout_volume_mult) * vol_avg20))
    chk6 = np.where(vol_applies, enough, True)

    chk = {1: chk1, 2: chk2, 3: chk3, 4: chk4, 5: chk5, 6: chk6}
    passed = sum(v.astype("int8") for v in chk.values())
    chk["_twist_recent"] = twist_recent
    return passed, chk


def _rejections_series(trio: list[Supertrend], ich: Ichimoku, high: np.ndarray,
                       low: np.ndarray, close: np.ndarray, *, board: str,
                       turnover_avg20: np.ndarray) -> np.ndarray:
    """A ";"-joined reason string per bar, empty when the stock is not rejected."""
    n = len(close)
    slow = trio[-1]
    reasons = [[] for _ in range(n)]

    flipped = np.zeros(n, dtype=bool)
    flipped[1:] = slow.direction[1:] != slow.direction[:-1]
    flips_in_window = I.rolling_count(flipped, int(CFG.windows.whipsaw_lookback))
    whipsaw = (np.nan_to_num(flips_in_window) >= 2) & ~slow.green

    with np.errstate(divide="ignore", invalid="ignore"):
        above_cloud_pct = (close - ich.cloud_top) / close * 100.0
    stretched_cloud = (np.isfinite(above_cloud_pct)
                       & (above_cloud_pct > float(CFG.distance.stretched_cloud_pct)))

    stretched_st = (np.isfinite(slow.line) & np.isfinite(slow.atr) & (slow.atr > 0)
                    & ((close - slow.line) > float(CFG.distance.stretched_slow_st_atr)
                       * slow.atr))

    locked = np.zeros(n, dtype=bool)
    locked[1:] = ((high[1:] == low[1:]) & (low[1:] == close[1:])
                  & (close[1:] > close[:-1]))

    is_penny = close < float(CFG.penny.max_price)
    if board == "SME":
        floor = np.full(n, float(CFG.liquidity.sme_min_turnover_inr))
    else:
        floor = np.where(is_penny, float(CFG.penny.min_turnover_inr),
                         float(CFG.liquidity.main_min_turnover_inr))
    illiquid = ~np.isfinite(turnover_avg20) | (turnover_avg20 < floor)

    for name, mask in (("WHIPSAW", whipsaw), ("STRETCHED_CLOUD", stretched_cloud),
                       ("STRETCHED_ST", stretched_st),
                       ("UPPER_CIRCUIT_LOCKED", locked), ("ILLIQUID", illiquid)):
        for i in np.flatnonzero(mask):
            reasons[i].append(name)
    return np.array([";".join(r) for r in reasons], dtype=object)


def _retest_series(close: np.ndarray, low: np.ndarray, ich: Ichimoku,
                   cell: np.ndarray) -> np.ndarray:
    """Spec 8.4's G rule, only evaluated where the cell is K."""
    n = len(close)
    out = np.zeros(n, dtype=bool)
    window = int(CFG.windows.retest_lookback)
    candidates = np.flatnonzero(cell == "K")
    for i in candidates:
        if i < window:
            continue
        out[i] = states.is_retest(close, low, ich.cloud_top, ich.kijun, i)
    return out


# ------------------------------------------------------------------ signal outcomes

@dataclass
class Window:
    """The backtest window and its out-of-sample split (spec 14.4)."""

    start: date
    split: date       # end of the in-sample period
    end: date

    @classmethod
    def from_sessions(cls, sessions: list[date], years: int | None = None) -> Window:
        years = int(CFG.backtest.years) if years is None else years
        end = sessions[-1]
        start = next((d for d in sessions if (end - d).days <= years * 366), sessions[0])
        in_sample = [d for d in sessions if d >= start]
        # "pick on the first 2 years, report on the last year" (spec 14.4)
        cut = in_sample[int(len(in_sample) * 2 / 3)]
        return cls(start=start, split=cut, end=end)


def find_signals(series: pd.DataFrame, dates: list[date], window: Window,
                 setups: list[str]) -> list[tuple[int, str]]:
    """De-duplicated entries into each setup (spec 14.3).

    A stock that stays in one setup for several days counts once; a new signal needs at
    least one day out of that setup.
    """
    codes = series["state_code"].to_numpy()
    out: list[tuple[int, str]] = []
    wanted = set(setups)
    for i, day in enumerate(dates):
        if not (window.start <= day <= window.end):
            continue
        code = codes[i]
        if code not in wanted:
            continue
        if i > 0 and codes[i - 1] == code:
            continue        # still in the same setup: not a new signal
        out.append((i, code))
    return out


def evaluate_signal(i: int, setup: str, dates: list[date], open_: np.ndarray,
                    high: np.ndarray, low: np.ndarray, close: np.ndarray,
                    slow_line: np.ndarray) -> dict | None:
    """One signal's outcome under spec 14.2. Entry is the open of t+1."""
    n = len(close)
    if i + 1 >= n:
        return None

    entry_idx = i + 1
    entry = float(open_[entry_idx])
    if not np.isfinite(entry) or entry <= 0:
        return None

    # not fillable: t+1 opens locked up (no band file for history, so "locked at open
    # and higher than the signal close" is the spec 7.5 style fallback)
    fillable = not (open_[entry_idx] == high[entry_idx] == low[entry_idx]
                    and close[entry_idx] > close[i])

    max_days = int(CFG.backtest.max_days)
    last = min(n - 1, entry_idx + max_days - 1)
    span = range(entry_idx, last + 1)

    targets = {10.0: None, 5.0: None, 15.0: None}
    for pct in list(targets):
        hit_price = entry * (1.0 + pct / 100.0)
        for j in span:
            stop_hit = close[j] < slow_line[j] if np.isfinite(slow_line[j]) else False
            target_hit = high[j] >= hit_price
            if target_hit and stop_hit:
                break               # same candle: conservative failure (spec 14.2)
            if target_hit:
                targets[pct] = j
                break
            if stop_hit:
                break

    # the exit: the next open after the first close below the slow line, else day-20 close
    exit_idx, exit_price = last, float(close[last])
    for j in span:
        if np.isfinite(slow_line[j]) and close[j] < slow_line[j]:
            if j + 1 < n:
                exit_idx, exit_price = j + 1, float(open_[j + 1])
            else:
                exit_idx, exit_price = j, float(close[j])
            break

    highs = high[entry_idx: last + 1]
    lows = low[entry_idx: last + 1]
    result_pct = (exit_price / entry - 1.0) * 100.0

    def forward(days: int) -> float:
        j = entry_idx + days - 1
        return float((close[j] / entry - 1.0) * 100.0) if j < n else float("nan")

    return {
        "setup": setup,
        "signal_date": dates[i],
        "entry_date": dates[entry_idx],
        "entry_price": entry,
        "close_at_signal": float(close[i]),
        "fillable": fillable,
        "success_10": targets[10.0] is not None,
        "success_5": targets[5.0] is not None,
        "success_15": targets[15.0] is not None,
        "days_to_target": (targets[10.0] - entry_idx + 1
                           if targets[10.0] is not None else np.nan),
        "exit_date": dates[exit_idx],
        "exit_price": exit_price,
        "result_pct": result_pct,
        "result_pct_after_costs": result_pct - float(CFG.backtest.cost_round_trip_pct),
        "ret_5d": forward(5), "ret_10d": forward(10), "ret_20d": forward(20),
        "max_favourable_pct": float((np.nanmax(highs) / entry - 1.0) * 100.0),
        "max_adverse_pct": float((np.nanmin(lows) / entry - 1.0) * 100.0),
    }


# ----------------------------------------------------------------- market reference

def nifty_series() -> pd.DataFrame:
    """Nifty 50 daily closes with its own cloud position (spec 14.3).

    Needs `data/index_history.parquet`, built by `python -m scanner.daily
    --index-backfill`. Without it the Nifty comparison and the regime split are
    reported as unavailable rather than silently filled with zeros.
    """
    from .config import INDEX_HISTORY_PATH

    if not INDEX_HISTORY_PATH.exists():
        log.warning("no index history: run `python -m scanner.daily --index-backfill`")
        return pd.DataFrame(columns=["date", "close", "above_cloud"])

    frame = pd.read_parquet(INDEX_HISTORY_PATH)
    frame = frame.loc[frame["index"] == CFG.backfill.market_index].sort_values("date")
    if frame.empty:
        log.warning("index history has no rows for %r", CFG.backfill.market_index)
        return pd.DataFrame(columns=["date", "close", "above_cloud"])

    high = frame["high"].to_numpy(dtype="float64")
    low = frame["low"].to_numpy(dtype="float64")
    close = frame["close"].to_numpy(dtype="float64")
    ich = I.ichimoku(high, low, close)
    return pd.DataFrame(
        {
            "date": list(frame["date"]),
            "close": close,
            "above_cloud": np.isfinite(ich.cloud_top) & (close > ich.cloud_top),
        }
    )


def _nifty_lookup(nifty: pd.DataFrame) -> tuple[dict, dict, list]:
    if nifty.empty:
        return {}, {}, []
    dates = list(nifty["date"])
    closes = dict(zip(dates, nifty["close"]))
    regime = dict(zip(dates, nifty["above_cloud"]))
    return closes, regime, dates


# ------------------------------------------------------------------------ the study

@dataclass
class Backtest:
    signals: pd.DataFrame          # full rows, base parameter cell only
    window: Window
    sweep: pd.DataFrame = field(default_factory=pd.DataFrame)   # lean rows, every cell
    stocks_seen: int = 0
    nifty_available: bool = False


def _bucket(board: str, close: float, rank: float) -> str:
    """large / mid / small / penny / SME by spec 14.3."""
    if board == "SME":
        return "SME"
    if close < float(CFG.penny.max_price):
        return "penny"
    if not np.isfinite(rank):
        return "small"
    if rank <= 100:
        return "large"
    if rank <= 250:
        return "mid"
    return "small"


def run(*, symbols: list[str] | None = None, window: Window | None = None,
        param_grid: list[tuple[int, float]] | None = None,
        setups: list[str] | None = None, progress: bool = True) -> Backtest:
    """The signal study, plus every sweep cell, in one pass over the store.

    Indicators do not depend on the sweep parameters, so each stock is loaded and its
    indicators computed once; only the cheap state series is repeated per cell.
    """
    import sys
    import time

    from . import adjust, store
    from .calendar import TradingCalendar

    factors = adjust.load_factors()
    names = symbols if symbols is not None else store.all_symbols()
    sessions = sorted(TradingCalendar.load().sessions)
    if not sessions:
        raise RuntimeError("no stored sessions; run the backfill first")
    window = Window.from_sessions(sessions) if window is None else window

    base = (int(CFG.windows.fresh_flip_candles), float(CFG.distance.near_pct))
    if param_grid is None:
        param_grid = [base]
    setups = list(states.MAIN_SETUPS) if setups is None else setups

    nifty_closes, nifty_regime, _ = _nifty_lookup(nifty_series())
    rows: list[dict] = []
    sweep_rows: list[dict] = []
    turnover_rows: list[tuple] = []
    started = time.monotonic()
    seen = 0

    for n, name in enumerate(names, start=1):
        if progress and n % 100 == 0:
            done = time.monotonic() - started
            sys.stderr.write(f"\r  {n}/{len(names)} stocks  {len(rows)} signals  "
                             f"{done:.0f}s   ")
            sys.stderr.flush()

        history = store.load(name, adjusted=True, factors=factors)
        if len(history) < int(CFG.universe.min_candles):
            continue
        dates = list(history["date"])
        if dates[-1] < window.start:
            continue
        seen += 1

        open_ = history["open"].to_numpy(dtype="float64")
        high = history["high"].to_numpy(dtype="float64")
        low = history["low"].to_numpy(dtype="float64")
        close = history["close"].to_numpy(dtype="float64")
        volume = pd.to_numeric(history["volume"], errors="coerce").to_numpy(dtype="float64")
        turnover = pd.to_numeric(history["turnover"], errors="coerce").to_numpy(dtype="float64")
        series_name = str(history["series"].iloc[-1])
        board = "SME" if series_name in set(CFG.universe.sme_series) else "main"
        isin = str(history["isin"].iloc[-1])

        trio = I.supertrend_trio(high, low, close)
        ich = I.ichimoku(high, low, close)
        atr14 = I.atr(high, low, close, 14)
        with np.errstate(divide="ignore", invalid="ignore"):
            atr14_pct = atr14 / close * 100.0
        vol_avg20 = I.rolling_mean_excluding_today(volume, 20)
        turnover_avg20 = I.rolling_mean_excluding_today(turnover, 20)
        slow_line = trio[-1].line
        with np.errstate(divide="ignore", invalid="ignore"):
            vol_surge = volume / vol_avg20
            ceiling = np.fmax(I.rolling_max(high, 63), I.rolling_max(high, 252))
            room_pct = (ceiling - close) / close * 100.0

        for i, day in enumerate(dates):
            if window.start <= day <= window.end and board == "main":
                turnover_rows.append((day, isin, turnover_avg20[i]))

        for fresh, near in param_grid:
            series = state_series(trio, ich, high, low, close, volume, board=board,
                                  turnover_avg20=turnover_avg20, vol_avg20=vol_avg20,
                                  atr14_pct=atr14_pct, fresh_flip=fresh, near_pct=near)
            lean = (fresh, near) != base
            for i, setup in find_signals(series, dates, window, setups):
                outcome = evaluate_signal(i, setup, dates, open_, high, low, close,
                                          slow_line)
                if outcome is None:
                    continue

                if lean:
                    # Only the base cell needs full rows. A 16-cell sweep over the whole
                    # store would otherwise build well over a million 30-field rows, and
                    # sweep_table reads just these five fields.
                    sweep_rows.append(
                        {
                            "fresh_flip": fresh, "near_pct": near, "setup": setup,
                            "signal_date": outcome["signal_date"],
                            "fillable": outcome["fillable"],
                            "success_10": outcome["success_10"],
                            "result_pct_after_costs": outcome["result_pct_after_costs"],
                        }
                    )
                    continue

                entry = outcome["entry_date"]
                outcome.update(
                    {
                        "symbol": name, "isin": isin, "board": board,
                        "series": series_name,
                        "turnover_avg20": float(turnover_avg20[i])
                        if np.isfinite(turnover_avg20[i]) else np.nan,
                        "fresh_flip": fresh, "near_pct": near,
                        "regime": ("above" if nifty_regime.get(outcome["signal_date"])
                                   else ("below" if outcome["signal_date"] in nifty_regime
                                         else "unknown")),
                    }
                )
                for days in (5, 10, 20):
                    outcome[f"nifty_ret_{days}d"] = _nifty_forward(
                        nifty_closes, entry, days)
                # the score decides which same-day signals the simulation can afford,
                # so it is computed from the same module the live scan uses
                outcome["score"] = score_mod.score(
                    setup,
                    checks_passed=int(series["checks_passed"].iloc[i]),
                    flip_age=(int(series["third_age"].iloc[i])
                              if np.isfinite(series["third_age"].iloc[i]) else None),
                    breakout_age=(0 if series["col_code"].iloc[i] == "C4" else None),
                    retest_age=(0 if bool(series["retest"].iloc[i]) else None),
                    red_line_gap_pct=float(series["red_line_gap_pct"].iloc[i]),
                    near_limit_pct=float(series["near_limit_pct"].iloc[i]),
                    dist_top_pct=float(series["dist_top_pct"].iloc[i]),
                    vol_surge=float(vol_surge[i]), atr14_pct=float(atr14_pct[i]),
                    room_pct=float(room_pct[i]),
                    nifty_above_cloud=nifty_regime.get(outcome["signal_date"]),
                    sector_above_cloud=None)
                outcome["vol_surge"] = float(vol_surge[i])
                outcome["atr14_pct"] = float(atr14_pct[i])
                outcome["room_pct"] = float(room_pct[i])
                rows.append(outcome)

    if progress:
        sys.stderr.write("\n")

    signals = pd.DataFrame(rows)
    if not signals.empty:
        signals = _attach_buckets(signals, turnover_rows)
    # the base cell's rows serve the sweep too, so it reads one frame
    sweep = pd.concat(
        [pd.DataFrame(sweep_rows),
         signals[["fresh_flip", "near_pct", "setup", "signal_date", "fillable",
                  "success_10", "result_pct_after_costs"]]
         if not signals.empty else pd.DataFrame()],
        ignore_index=True) if (sweep_rows or not signals.empty) else pd.DataFrame()
    return Backtest(signals=signals, sweep=sweep, window=window, stocks_seen=seen,
                    nifty_available=bool(nifty_closes))


def _nifty_forward(closes: dict, entry: date, days: int) -> float:
    """Nifty's return over the same window, measured from the entry date."""
    if not closes:
        return float("nan")
    ordered = sorted(closes)
    try:
        start = ordered.index(entry)
    except ValueError:
        return float("nan")
    end = start + days
    if end >= len(ordered):
        return float("nan")
    first, last = closes[ordered[start]], closes[ordered[end]]
    return float((last / first - 1.0) * 100.0) if first > 0 else float("nan")


def _attach_buckets(signals: pd.DataFrame, turnover_rows: list[tuple]) -> pd.DataFrame:
    """Rank main-board turnover within each signal date (spec 14.3's buckets)."""
    if not turnover_rows:
        signals["bucket"] = [
            _bucket(b, c, float("nan"))
            for b, c in zip(signals["board"], signals["close_at_signal"])
        ]
        return signals

    frame = pd.DataFrame(turnover_rows, columns=["date", "isin", "turnover_avg20"])
    frame = frame.dropna(subset=["turnover_avg20"])
    frame["rank"] = frame.groupby("date")["turnover_avg20"].rank(ascending=False,
                                                                 method="first")
    ranks = {(d, i): r for d, i, r in
             zip(frame["date"], frame["isin"], frame["rank"])}
    signals["turnover_rank"] = [
        ranks.get((d, i), float("nan"))
        for d, i in zip(signals["signal_date"], signals["isin"])
    ]
    signals["bucket"] = [
        _bucket(b, c, r) for b, c, r in
        zip(signals["board"], signals["close_at_signal"], signals["turnover_rank"])
    ]
    return signals


# ---------------------------------------------------------------------- aggregation

def _pct(part: int, whole: int) -> float:
    return round(part / whole * 100.0, 1) if whole else float("nan")


def summarise(signals: pd.DataFrame, by: list[str] | None = None) -> pd.DataFrame:
    """Spec 14.3's metrics, per setup and optionally split further."""
    keys = ["setup"] + list(by or [])
    if signals.empty:
        return pd.DataFrame(columns=keys + ["signals"])

    out = []
    for group_key, group in signals.groupby(keys, dropna=False, sort=True):
        if not isinstance(group_key, tuple):
            group_key = (group_key,)
        fillable = group.loc[group["fillable"]]
        wins = fillable.loc[fillable["success_10"]]
        losses = fillable.loc[~fillable["success_10"]]
        row = dict(zip(keys, group_key))
        row.update(
            {
                "signals": len(group),
                "not_fillable": int((~group["fillable"]).sum()),
                "successes_per_100": _pct(len(wins), len(fillable)),
                "successes_per_100_at_5": _pct(int(fillable["success_5"].sum()),
                                               len(fillable)),
                "successes_per_100_at_15": _pct(int(fillable["success_15"].sum()),
                                                len(fillable)),
                "avg_gain_on_success": round(float(wins["result_pct"].mean()), 2)
                if len(wins) else float("nan"),
                "avg_loss_on_failure": round(float(losses["result_pct"].mean()), 2)
                if len(losses) else float("nan"),
                "avg_result_after_costs": round(
                    float(fillable["result_pct_after_costs"].mean()), 2)
                if len(fillable) else float("nan"),
                "median_days_to_target": round(float(wins["days_to_target"].median()), 1)
                if len(wins) else float("nan"),
                "max_favourable_pct": round(float(fillable["max_favourable_pct"].mean()), 2)
                if len(fillable) else float("nan"),
                "max_adverse_pct": round(float(fillable["max_adverse_pct"].mean()), 2)
                if len(fillable) else float("nan"),
            }
        )
        for days in (5, 10, 20):
            column = f"ret_{days}d"
            values = fillable[column].dropna()
            row[f"{column}_mean"] = round(float(values.mean()), 2) if len(values) else np.nan
            row[f"{column}_median"] = round(float(values.median()), 2) if len(values) else np.nan
            row[f"{column}_pct_positive"] = _pct(int((values > 0).sum()), len(values))
            nifty = fillable[f"nifty_{column}"].dropna()
            row[f"nifty_{column}_mean"] = (round(float(nifty.mean()), 2)
                                           if len(nifty) else np.nan)
            both = fillable[[column, f"nifty_{column}"]].dropna()
            row[f"vs_nifty_{days}d"] = (
                round(float((both[column] - both[f"nifty_{column}"]).mean()), 2)
                if len(both) else np.nan)
        out.append(row)
    return pd.DataFrame(out).sort_values("signals", ascending=False).reset_index(drop=True)


def sweep_table(signals: pd.DataFrame, window: Window) -> pd.DataFrame:
    """Spec 14.4: every cell scored in-sample, with its out-of-sample result beside it."""
    if signals.empty or "fresh_flip" not in signals.columns:
        return pd.DataFrame()

    rows = []
    for (fresh, near), group in signals.groupby(["fresh_flip", "near_pct"], sort=True):
        in_sample = group.loc[group["signal_date"] <= window.split]
        out_sample = group.loc[group["signal_date"] > window.split]

        def metrics(frame: pd.DataFrame, label: str) -> dict:
            fillable = frame.loc[frame["fillable"]]
            return {
                f"{label}_signals": len(frame),
                f"{label}_successes_per_100": _pct(int(fillable["success_10"].sum()),
                                                   len(fillable)),
                f"{label}_avg_result_after_costs": round(
                    float(fillable["result_pct_after_costs"].mean()), 3)
                if len(fillable) else float("nan"),
            }

        rows.append({"fresh_flip": fresh, "near_pct": near,
                     **metrics(in_sample, "in"), **metrics(out_sample, "out")})
    table = pd.DataFrame(rows)
    return table.sort_values("in_avg_result_after_costs", ascending=False).reset_index(
        drop=True)


def _mean_result(frame: pd.DataFrame) -> float:
    return round(float(frame["result_pct_after_costs"].mean()), 3) if len(frame) else float("nan")


def cohort_table(signals: pd.DataFrame, window: Window) -> pd.DataFrame:
    """Named filters, each scored in-sample and then out-of-sample.

    Same discipline as the parameter sweep, applied to *which signals to act on*
    instead of to the indicator settings: a cohort only means something if it held up
    on the half of the data it was not chosen on. `config.toml`'s [conviction] rule is
    the last row; the rows above it are its parts, so the report shows which clause is
    carrying the result and which is decoration.
    """
    if signals.empty:
        return pd.DataFrame()
    fillable = signals.loc[signals["fillable"]]
    if fillable.empty:
        return pd.DataFrame()

    setups = [str(s) for s in CFG.conviction.setups]
    buckets = [str(b) for b in CFG.conviction.exclude_buckets]
    has_regime = "regime" in fillable.columns and fillable["regime"].notna().any()
    has_bucket = "bucket" in fillable.columns

    above = fillable["regime"].eq("above") if has_regime else None
    right_setup = fillable["setup"].isin(setups)
    good_bucket = (~fillable["bucket"].isin(buckets) if has_bucket
                   else pd.Series(True, index=fillable.index))

    cohorts: list[tuple[str, pd.Series]] = [
        ("every signal", pd.Series(True, index=fillable.index)),
        (f"setups {' '.join(setups)} only", right_setup),
    ]
    if has_bucket:
        cohorts.append((f"without {', '.join(buckets)}", good_bucket))
    if above is not None:
        cohorts.insert(1, ("Nifty above its own cloud", above))
        cohorts.append((str(CFG.conviction.label), above & right_setup & good_bucket))

    rows = []
    for name, mask in cohorts:
        part = fillable.loc[mask]
        in_sample = part.loc[part["signal_date"] <= window.split]
        out = part.loc[part["signal_date"] > window.split]
        beat = (out["ret_20d"] - out["nifty_ret_20d"]).mean() if len(out) else float("nan")
        rows.append({
            "cohort": name,
            "in_signals": len(in_sample),
            "in_avg_result_after_costs": _mean_result(in_sample),
            "out_signals": len(out),
            "out_successes_per_100": _pct(int(out["success_10"].sum()), len(out)),
            "out_avg_result_after_costs": _mean_result(out),
            "out_vs_nifty_20d": round(float(beat), 2) if len(out) else float("nan"),
            "held_up": bool(len(out) and _mean_result(in_sample) > 0
                            and _mean_result(out) > 0),
        })
    return pd.DataFrame(rows)


# -------------------------------------------------------------------------- report

def _md_table(frame: pd.DataFrame, max_rows: int = 60) -> str:
    """A GitHub-flavoured markdown table. Avoids a tabulate dependency for ten lines."""
    if frame.empty:
        return "_no rows_"
    frame = frame.head(max_rows)

    def cell(value: object) -> str:
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return "-"
        if isinstance(value, float):
            return f"{value:g}"
        return str(value)

    header = list(frame.columns)
    lines = ["| " + " | ".join(header) + " |",
             "|" + "|".join("---" for _ in header) + "|"]
    for row in frame.itertuples(index=False):
        lines.append("| " + " | ".join(cell(v) for v in row) + " |")
    if len(frame) == max_rows:
        lines.append(f"\n_(showing the first {max_rows} rows; the full table is in "
                     f"the parquet files)_")
    return "\n".join(lines)


def _censoring_note(signals: pd.DataFrame, window: Window) -> list[str]:
    """Rule out the obvious objection to a weak out-of-sample number.

    A signal in the last `max_days` sessions cannot complete its window, so it is
    biased toward failure. If dropping those improves the result, the comparison was
    unfair; if it does not, the weakness is real.
    """
    from .calendar import TradingCalendar

    if signals.empty:
        return []
    sessions = sorted(TradingCalendar.load().sessions)
    horizon = int(CFG.backtest.max_days) + 5
    if len(sessions) <= horizon:
        return []
    cutoff = sessions[-horizon]

    out = signals.loc[signals["signal_date"] > window.split]
    out = out.loc[out["fillable"]]
    if out.empty:
        return []
    uncensored = out.loc[out["signal_date"] <= cutoff]
    if uncensored.empty or len(uncensored) == len(out):
        return []

    all_result = float(out["result_pct_after_costs"].mean())
    clean_result = float(uncensored["result_pct_after_costs"].mean())
    dropped = len(out) - len(uncensored)
    verdict = ("so the weakness is real, not an artefact of unfinished windows"
               if clean_result <= all_result
               else "so part of the weakness was unfinished windows")
    return [
        "### Were the last signals judged unfairly?", "",
        f"The newest {dropped:,} out-of-sample signals ({dropped / len(out) * 100:.0f}%) "
        f"are inside the {int(CFG.backtest.max_days)}-day horizon, so they could not "
        f"finish. Dropping them moves the out-of-sample average from "
        f"**{all_result:+.3f}%** to **{clean_result:+.3f}%** per trade -- {verdict}.",
        "",
    ]


def _headline(row: pd.Series) -> str:
    """Spec 14.5's sentence form."""
    nifty = row.get("nifty_ret_20d_mean")
    nifty_text = (f"Nifty over the same windows {nifty:+.1f}%"
                  if pd.notna(nifty) else "Nifty comparison unavailable")
    return (f"**Setup {row['setup']}**: {int(row['signals'])} signals, "
            f"{row['successes_per_100']:.0f} of 100 reached +10% before the stop, "
            f"average result {row['avg_result_after_costs']:+.1f}% per trade after costs, "
            f"{nifty_text}.")


def write_report(result: Backtest, summary: pd.DataFrame, sweep: pd.DataFrame,
                 by_bucket: pd.DataFrame, by_regime: pd.DataFrame,
                 cohorts: pd.DataFrame | None = None) -> "Path":
    from pathlib import Path

    from .config import BACKTEST, ensure_dirs

    ensure_dirs()
    BACKTEST.mkdir(parents=True, exist_ok=True)
    window = result.window
    base = (int(CFG.windows.fresh_flip_candles), float(CFG.distance.near_pct))
    main = summary if "fresh_flip" not in summary.columns else summary

    lines: list[str] = [
        "# Backtest: signal study",
        "",
        f"- Window: **{window.start} to {window.end}**, "
        f"{result.stocks_seen} securities (delisted ones included, so there is no "
        f"survivorship bias).",
        f"- In-sample for choosing parameters: up to **{window.split}**. "
        f"Everything after that is out-of-sample.",
        f"- Entry is the **open of the day after** the signal. Success is **+10% "
        f"within {int(CFG.backtest.max_days)} trading days before a close below the "
        f"slow (12,3) Supertrend**; both on the same candle counts as a failure.",
        f"- Costs here are the flat {CFG.backtest.cost_round_trip_pct}% round-trip "
        f"approximation. `costs.py` has the real figures, and the simulation uses them.",
        f"- Current settings: fresh flip {base[0]} candles, near {base[1]}%.",
        "",
    ]
    if not result.nifty_available:
        lines += [
            "> ⚠️ **The Nifty comparison and the regime split are missing.** They need "
            "`data/index_history.parquet`; build it with "
            "`python -m scanner.daily --index-backfill`.",
            "",
        ]

    lines += ["## Headline per setup", ""]
    for _, row in main.iterrows():
        lines.append(f"- {_headline(row)}")
    lines += ["", "## Per setup, in full", "", _md_table(main), ""]

    if not by_bucket.empty:
        lines += ["## By bucket", "",
                  "Penny and SME fills are optimistic even with slippage: thin books, "
                  "circuits and operator activity are not in this model. Treat those "
                  "two rows with extra caution.", "",
                  _md_table(by_bucket), ""]
    if not by_regime.empty:
        lines += ["## By market regime", "",
                  "`above` means the Nifty 50 closed above its own cloud top on the "
                  "signal day.", "", _md_table(by_regime), ""]
    if cohorts is not None and not cohorts.empty:
        lines += [
            "## Which signals were worth acting on", "",
            "Each row is a filter, scored on the in-sample half and then on the "
            "out-of-sample half. A row that is positive in-sample and negative "
            f"out-of-sample is overfitting. The last row is `[conviction]` in "
            "config.toml; the rows above it are its clauses, so you can see which one "
            "carries the result.", "",
            _md_table(cohorts), "",
        ]
        held = cohorts.loc[cohorts["held_up"]]
        if held.empty:
            lines += ["**No cohort stayed positive in both halves.** On this evidence "
                      "none of these filters is worth acting on.", ""]
        else:
            best = held.iloc[-1]
            lines += [
                f"**{best['cohort']}** stayed positive in both halves: "
                f"{best['in_avg_result_after_costs']:+.2f}% per trade in-sample and "
                f"{best['out_avg_result_after_costs']:+.2f}% out-of-sample over "
                f"{int(best['out_signals']):,} out-of-sample signals, "
                f"{best['out_successes_per_100']:.0f} of 100 reaching the target. "
                "That is a thin edge on a wide distribution, and it was found by "
                "looking at this data: it is a reason to shortlist, not a forecast.",
                "",
            ]

    if not sweep.empty:
        best = sweep.iloc[0]
        lines += [
            "## Parameter sweep", "",
            f"Chosen on the in-sample period only (to {window.split}), then reported "
            f"out-of-sample beside it. Best in-sample cell: **fresh "
            f"{int(best['fresh_flip'])} candles, near {best['near_pct']}%** at "
            f"{best['in_avg_result_after_costs']:+.2f}% per trade, which scored "
            f"{best['out_avg_result_after_costs']:+.2f}% out-of-sample.", "",
            "A cell that looks good in-sample and poor out-of-sample is overfitting, "
            "not a finding. `config.toml` is only updated if the owner approves.", "",
            _md_table(sweep), "",
        ]
        positive_out = int((sweep["out_avg_result_after_costs"] > 0).sum())
        correlation = sweep["in_avg_result_after_costs"].corr(
            sweep["out_avg_result_after_costs"])
        lines += [
            f"**{positive_out} of {len(sweep)} cells were positive out-of-sample**, and "
            f"the correlation between a cell's in-sample and out-of-sample result is "
            f"{correlation:.2f}. A correlation near zero means the in-sample ranking is "
            f"noise: picking the top cell buys nothing.",
            "",
        ]
        lines += _censoring_note(result.signals, window)

    lines += [
        "## What this does not tell you", "",
        "- These are signals, not trades: no position sizing, no capital limit and no "
        "slippage. The simulation in `REPORT_SIMULATION.md` adds those.",
        "- Past success rates do not carry forward. This is a screener.",
        "",
    ]
    path = BACKTEST / "REPORT.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def run_and_report(*, symbols: list[str] | None = None,
                   with_sweep: bool = True) -> tuple[Backtest, "Path"]:
    """The whole study: signals, summaries, sweep and REPORT.md."""
    from .config import BACKTEST

    grid = None
    if with_sweep:
        grid = [(int(f), float(n)) for f in CFG.backtest.sweep_fresh
                for n in CFG.backtest.sweep_near_pct]
    result = run(symbols=symbols, param_grid=grid)

    base = (int(CFG.windows.fresh_flip_candles), float(CFG.distance.near_pct))
    signals = result.signals
    if signals.empty:
        raise RuntimeError("the backtest produced no signals")
    at_base = signals.loc[(signals["fresh_flip"] == base[0])
                          & (signals["near_pct"] == base[1])]

    summary = summarise(at_base)
    by_bucket = summarise(at_base, by=["bucket"])
    by_regime = (summarise(at_base, by=["regime"]) if result.nifty_available
                 else pd.DataFrame())
    sweep = sweep_table(result.sweep, result.window) if with_sweep else pd.DataFrame()
    cohorts = cohort_table(at_base, result.window)

    BACKTEST.mkdir(parents=True, exist_ok=True)
    at_base.to_parquet(BACKTEST / "signals.parquet", index=False)
    summary.to_parquet(BACKTEST / "summary.parquet", index=False)
    if not sweep.empty:
        sweep.to_parquet(BACKTEST / "sweep.parquet", index=False)
    if not cohorts.empty:
        cohorts.to_parquet(BACKTEST / "cohorts.parquet", index=False)
    path = write_report(result, summary, sweep, by_bucket, by_regime, cohorts)
    return result, path

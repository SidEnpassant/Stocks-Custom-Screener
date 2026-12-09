"""State classifier: the 30-cell map and its precedence (spec 8).

Every stock in the universe gets exactly one `state_code` per date, "none" included, so
the counts across all codes always add up to the universe size (spec 8.5, tested).

The map is 6 Supertrend rows x 5 cloud columns. Reading it needs one thing kept straight:
"the 3rd" is whichever line turned green LAST, not necessarily the slow (12,3) one.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .config import CFG
from .indicators import Ichimoku, Supertrend

# -- rows and columns -------------------------------------------------------------

ROWS = ["R0", "R1", "R2f", "R2n", "R3f", "R3o"]
COLUMNS = ["C1", "C2", "C3", "C4", "C5"]

#: spec 8.3, verbatim. None means the cell is stored but never shown.
MAP: dict[str, dict[str, str]] = {
    "R0":  {"C1": "none", "C2": "none", "C3": "none", "C4": "X", "C5": "X"},
    "R1":  {"C1": "none", "C2": "W",    "C3": "W",    "C4": "W", "C5": "X"},
    "R2f": {"C1": "none", "C2": "W",    "C3": "W",    "C4": "W", "C5": "W"},
    "R2n": {"C1": "W",    "C2": "A",    "C3": "C",    "C4": "F", "C5": "F"},
    "R3f": {"C1": "W",    "C2": "B",    "C3": "B",    "C4": "D", "C5": "L"},
    "R3o": {"C1": "W",    "C2": "I",    "C3": "J",    "C4": "E", "C5": "K"},
}

#: spec 8.4: code -> (name, group, risk label)
SETUPS: dict[str, tuple[str, str, str]] = {
    "A": ("Loading below cloud", "Main", "Highest"),
    "B": ("All green under / in the cloud", "Main", "High"),
    "C": ("Loading inside cloud", "Main", "High"),
    "D": ("Double trigger", "Main", "Medium"),
    "E": ("Fresh cloud breakout, all green", "Main", "Medium"),
    "F": ("Above cloud, 3rd loading", "Main", "Medium"),
    "G": ("Retest and hold", "Main", "Lower"),
    "I": ("All green, cloud next", "Main", "High"),
    "J": ("All green inside the cloud", "Main", "High"),
    "L": ("Late confirmation", "Main", "Medium"),
    "K": ("Trend running", "Trend running", "none"),
    "W": ("Watch (early)", "Watch", "Highest"),
    "H": ("Warning: fails the checklist", "Warnings", "none"),
    "X": ("Weakening", "Warnings", "none"),
    "none": ("Downtrend", "Not shown", "none"),
    # not a map cell: precedence step 1 puts a stock here, with its reasons, and the
    # dashboard shows it in its own table rather than in a group (spec 8.5)
    "rejected": ("Rejected", "Rejected", "none"),
}

MAIN_SETUPS = [code for code, (_, group, _r) in SETUPS.items() if group == "Main"]


def group_of(code: str) -> str:
    return SETUPS.get(code, ("", "Not shown", ""))[1]


def name_of(code: str) -> str:
    return SETUPS.get(code, ("", "", ""))[0]


@dataclass
class State:
    """One stock's state on one date."""

    row_code: str
    col_code: str
    state_code: str
    base_setup: str | None = None      # the map cell when H overrides it
    green_count: int = 0
    last_turned: int = 0               # 1/2/3: which Supertrend turned green last
    red_line_gap_pct: float = float("nan")
    near_limit_pct: float = float("nan")
    dist_top_pct: float = float("nan")
    weakening: bool = False
    retest: bool = False
    reasons: list[str] = field(default_factory=list)

    @property
    def group(self) -> str:
        return group_of(self.state_code)


# -- the Supertrend row ------------------------------------------------------------

def near_limit_pct(atr14_pct: float) -> float:
    """"Near" is within min(near_pct %, near_atr x ATR14 %) (spec 8.1)."""
    by_pct = float(CFG.distance.near_pct)
    if not np.isfinite(atr14_pct):
        return by_pct
    return min(by_pct, float(CFG.distance.near_atr) * atr14_pct)


def supertrend_row(trio: list[Supertrend], i: int, close: float,
                   atr14_pct: float) -> tuple[str, dict]:
    """Which of the six rows this candle is in, plus the detail the result row needs."""
    greens = [bool(st.green[i]) for st in trio]
    g = sum(greens)
    limit = near_limit_pct(atr14_pct)

    # which line turned green most recently: the smallest bars_since_flip among the
    # green ones whose last flip was red->green
    last_turned, youngest = 0, None
    for n, st in enumerate(trio, start=1):
        if greens[n - 1] and int(st.last_flip_dir[i]) == 1:
            age = int(st.bars_since_flip[i])
            if youngest is None or age < youngest:
                youngest, last_turned = age, n

    detail = {
        "green_count": g,
        "last_turned": last_turned,
        "third_flip_age": youngest if youngest is not None else -1,
        "near_limit_pct": limit,
        "red_line_gap_pct": float("nan"),
    }

    if g == 0:
        return "R0", detail
    if g == 1:
        return "R1", detail
    if g == 2:
        red = next(st for n, st in enumerate(trio) if not greens[n])
        line = float(red.line[i])
        gap = (line - close) / close * 100.0 if close > 0 else float("nan")
        detail["red_line_gap_pct"] = gap
        # a red line below price is already within reach; treat it as near
        is_near = np.isfinite(gap) and gap <= limit
        return ("R2n" if is_near else "R2f"), detail

    fresh = int(CFG.windows.fresh_flip_candles)
    if youngest is not None and youngest < fresh:
        return "R3f", detail
    return "R3o", detail


# -- the cloud column --------------------------------------------------------------

def cloud_column(close: float, top: float, bottom: float, closes: np.ndarray,
                 cloud_top: np.ndarray, i: int) -> tuple[str | None, float]:
    """Which of the five cloud columns, and dist_top_pct (spec 8.2).

    Returns None for the column when the cloud under this candle does not exist. The
    universe already needs 120 candles and the cloud needs 52 + plot_offset = 77, so
    that only happens on bad data -- the caller turns it into BAD_DATA rather than
    quietly guessing a column.
    """
    if not (np.isfinite(top) and np.isfinite(bottom)) or close <= 0:
        return None, float("nan")

    dist_top_pct = (top - close) / close * 100.0
    near = float(CFG.distance.cloud_near_pct)

    if close < bottom:
        # the rule is based on the TOP, so a thin cloud can still count as near
        return ("C2" if dist_top_pct <= near else "C1"), dist_top_pct
    if close <= top:
        return "C3", dist_top_pct

    # above the cloud: fresh only if a recent close was at or under its own cloud top
    window = int(CFG.windows.fresh_breakout_candles)
    start = max(0, i - window + 1)
    recent = closes[start:i + 1]
    tops = cloud_top[start:i + 1]
    was_under = np.isfinite(tops) & (recent <= tops)
    return ("C4" if bool(was_under.any()) else "C5"), dist_top_pct


# -- the G retest rule -------------------------------------------------------------

def is_retest(closes: np.ndarray, lows: np.ndarray, cloud_top: np.ndarray,
              kijun: np.ndarray, i: int) -> bool:
    """Spec 8.4's G rule: a touch of the cloud top or kijun, with no close below it.

    Within `retest_lookback` candles at least one low came to within 0.5% of
    max(cloud top, kijun), while every close in the window stayed above the cloud top.
    """
    window = int(CFG.windows.retest_lookback)
    start = max(0, i - window + 1)
    if start >= i:
        return False
    tops = cloud_top[start:i + 1]
    if not np.isfinite(tops).all():
        return False
    if not bool((closes[start:i + 1] > tops).all()):
        return False
    level = np.fmax(tops, kijun[start:i + 1])
    touched = np.isfinite(level) & (lows[start:i + 1] <= level * 1.005)
    return bool(touched.any())


# -- precedence --------------------------------------------------------------------

def is_weakening(trio: list[Supertrend], i: int) -> bool:
    """Any Supertrend flipped RED within `weakening_lookback` candles (spec 8.5 step 2)."""
    window = int(CFG.windows.weakening_lookback)
    return any(int(st.last_flip_dir[i]) == -1 and int(st.bars_since_flip[i]) < window
               for st in trio)


def classify(trio: list[Supertrend], ich: Ichimoku, closes: np.ndarray, lows: np.ndarray,
             i: int, atr14_pct: float, *, checks_passed: int | None = None,
             reject_reasons: list[str] | None = None) -> State:
    """The one state for this candle, applying spec 8.5's precedence in order."""
    close = float(closes[i])
    row, detail = supertrend_row(trio, i, close, atr14_pct)
    col, dist_top_pct = cloud_column(close, float(ich.cloud_top[i]),
                                     float(ich.cloud_bottom[i]), closes, ich.cloud_top, i)

    if col is None:
        return State(row_code=row, col_code="n/a", state_code="rejected",
                     green_count=detail["green_count"], last_turned=detail["last_turned"],
                     red_line_gap_pct=detail["red_line_gap_pct"],
                     near_limit_pct=detail["near_limit_pct"],
                     reasons=list(reject_reasons or []) + ["BAD_DATA"])

    cell = MAP[row][col]
    state = State(
        row_code=row,
        col_code=col,
        state_code=cell,
        green_count=detail["green_count"],
        last_turned=detail["last_turned"],
        red_line_gap_pct=detail["red_line_gap_pct"],
        near_limit_pct=detail["near_limit_pct"],
        dist_top_pct=dist_top_pct,
    )

    # Spec 8.5, in order; first match wins.

    # 1. rejected: stored with reasons, shown in its own table, never in a group
    if reject_reasons:
        state.state_code = "rejected"
        state.base_setup = cell
        state.reasons = list(reject_reasons)
        return state

    # 2. X weakening: separates "2 green, 3rd near" coming DOWN from the same coming UP
    state.weakening = is_weakening(trio, i)
    if state.weakening or cell == "X":
        state.state_code = "X"
        state.base_setup = cell if cell != "X" else None
        return state

    # 3. H warning: a Main setup that fails `fail_threshold` or more of the six checks.
    # Note this runs BEFORE G, as the spec orders it, and K is not a Main setup -- so a
    # cell that step 4 turns into G is never downgraded to H, making G the one Main
    # setup the checklist cannot gate. That follows the spec as written; worth the
    # owner's decision in phase 3 when setups are reviewed.
    if (checks_passed is not None and group_of(cell) == "Main"
            and (6 - checks_passed) >= int(CFG.checks.fail_threshold)):
        state.state_code = "H"
        state.base_setup = cell
        return state

    # 4. G replaces K when the retest rule is met
    if cell == "K":
        state.retest = is_retest(closes, lows, ich.cloud_top, ich.kijun, i)
        if state.retest:
            state.state_code = "G"
            return state

    # 5. otherwise the map cell
    state.state_code = cell
    return state


def empty_counts() -> dict[str, int]:
    """Every code the classifier can produce, at zero. Keeps the sum test honest."""
    codes = list(SETUPS) + ["rejected"]
    return {code: 0 for code in codes}

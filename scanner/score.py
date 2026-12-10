"""Score 0-100 (spec 10). It only sorts; it never hides a stock.

Each component is scaled to 0-1 and multiplied by its weight from config. The weights
sum to 100, so a perfect stock scores 100.

`setup_quality` uses the pre-backtest table below. Phase 3 replaces it with each setup's
backtested average result per trade, min-max scaled across setups.
"""

from __future__ import annotations

import numpy as np

from .config import CFG

#: spec 10, the pre-backtest ranking. Phase 3 replaces these with measured results.
SETUP_QUALITY = {
    "D": 1.0, "E": 0.9, "G": 0.9, "L": 0.8, "B": 0.8, "F": 0.7,
    "I": 0.7, "J": 0.6, "C": 0.5, "A": 0.4, "K": 0.3, "W": 0.2,
}

#: which component carries freshness for which setup (spec 10)
FRESHNESS_FLIP_SETUPS = {"B", "D", "L"}       # the 3rd Supertrend's flip
FRESHNESS_BREAKOUT_SETUPS = {"D", "E"}        # the cloud breakout
FRESHNESS_RETEST_SETUPS = {"G"}               # the retest touch
#: these use the distance component instead, and take a flat 0.5 for freshness
DISTANCE_INSTEAD_OF_FRESHNESS = {"A", "C", "F", "I", "J"}


def _clamp01(value: float) -> float:
    if not np.isfinite(value):
        return 0.0
    return float(min(1.0, max(0.0, value)))


def setup_quality(setup: str) -> float:
    return SETUP_QUALITY.get(setup, 0.0)


def freshness(setup: str, *, flip_age: int | None, breakout_age: int | None,
              retest_age: int | None) -> float:
    """1.0 the day the defining event happened, falling to 0 at the window's edge."""
    if setup in DISTANCE_INSTEAD_OF_FRESHNESS:
        return 0.5

    windows = []
    if setup in FRESHNESS_FLIP_SETUPS and flip_age is not None:
        windows.append((flip_age, int(CFG.windows.fresh_flip_candles)))
    if setup in FRESHNESS_BREAKOUT_SETUPS and breakout_age is not None:
        windows.append((breakout_age, int(CFG.windows.fresh_breakout_candles)))
    if setup in FRESHNESS_RETEST_SETUPS and retest_age is not None:
        windows.append((retest_age, int(CFG.windows.retest_lookback)))
    if not windows:
        return 0.5
    # D has two defining events; the fresher one decides
    return max(_clamp01(1.0 - age / window) if window > 0 else 0.0 for age, window in windows)


def distance(setup: str, *, red_line_gap_pct: float, near_limit_pct: float,
             dist_top_pct: float) -> float:
    """Closeness to whichever trigger the setup is waiting on (spec 10)."""
    parts: list[float] = []
    if setup in ("A", "C", "F") and near_limit_pct > 0:
        parts.append(_clamp01(1.0 - red_line_gap_pct / near_limit_pct))
    if setup in ("A", "B", "I"):
        near = float(CFG.distance.cloud_near_pct)
        if near > 0:
            parts.append(_clamp01(1.0 - dist_top_pct / near))
    if not parts:
        return 0.5
    return float(np.mean(parts))


def volume(vol_surge: float) -> float:
    cap = float(CFG.score.volume_cap)
    if not np.isfinite(vol_surge) or cap <= 0:
        return 0.0
    return _clamp01(min(vol_surge, cap) / cap)


def speed(atr14_pct: float) -> float:
    return _clamp01(min(atr14_pct, 5.0) / 5.0) if np.isfinite(atr14_pct) else 0.0


def room(room_pct: float) -> float:
    # Phase 5 measured the opposite of this: in both halves of the study, *less* room
    # below the 1-year high went with better forward returns, and the 0-100 score did
    # not rank outcomes at all (data/backtest/cohorts.parquet). Left as the spec has
    # it until a study of its own says what the weights should be; the Today page sorts
    # by room_pct directly rather than by score.
    return _clamp01(min(room_pct, 30.0) / 30.0) if np.isfinite(room_pct) else 0.0


def market(nifty_above_cloud: bool | None, sector_above_cloud: bool | None) -> float:
    """0.5 for Nifty above its cloud, plus 0.5 for the sector (0.25 if unknown)."""
    total = 0.0
    if nifty_above_cloud:
        total += 0.5
    if sector_above_cloud is None:
        total += 0.25
    elif sector_above_cloud:
        total += 0.5
    return _clamp01(total)


def components(setup: str, *, checks_passed: int, flip_age: int | None,
               breakout_age: int | None, retest_age: int | None,
               red_line_gap_pct: float, near_limit_pct: float, dist_top_pct: float,
               vol_surge: float, atr14_pct: float, room_pct: float,
               nifty_above_cloud: bool | None = None,
               sector_above_cloud: bool | None = None) -> dict[str, float]:
    return {
        "setup_quality": setup_quality(setup),
        "checklist": _clamp01(checks_passed / 6.0),
        "freshness": freshness(setup, flip_age=flip_age, breakout_age=breakout_age,
                               retest_age=retest_age),
        "distance": distance(setup, red_line_gap_pct=red_line_gap_pct,
                             near_limit_pct=near_limit_pct, dist_top_pct=dist_top_pct),
        "volume": volume(vol_surge),
        "speed": speed(atr14_pct),
        "room": room(room_pct),
        "market": market(nifty_above_cloud, sector_above_cloud),
    }


def score(setup: str, **kwargs) -> float:
    """Weighted total, 0-100."""
    weights = CFG.score.weights
    parts = components(setup, **kwargs)
    total = sum(float(getattr(weights, name)) * value for name, value in parts.items())
    return round(total, 2)

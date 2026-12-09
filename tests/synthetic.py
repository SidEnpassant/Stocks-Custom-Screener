"""Builders for state-classifier tests (spec 18.2).

Two kinds, because they answer different questions:

`price_series()` composes OHLC segments (downtrend, base, rally, pullback, breakout) and
runs the real indicators over them. That is what spec 18.2 describes, and it tests the
indicators -> classifier wiring end to end. The trick that makes it controllable: keep
the oldest bars flat-ish, so the cloud sitting under the newest candles (which comes
from `plot_offset` bars earlier) is a known, near-flat level, and the recent path can
then be placed above, inside or below it on purpose.

`cell_state()` builds the indicator objects directly. Covering all 30 cells and every
precedence case from prices alone would mean hand-tuning 30 brittle series whose outcome
shifts whenever a config threshold moves; constructing the indicator state instead makes
the matrix exhaustive and deterministic. Both are used: the matrix from the second, the
realism from the first.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd

from scanner.indicators import Ichimoku, Supertrend
from scanner.config import CFG


# --------------------------------------------------------------- price-based builders

def segment(n: int, start: float, end: float, *, wobble: float = 0.004,
            rng: np.random.Generator) -> np.ndarray:
    """`n` closes drifting from `start` to `end` with a little noise."""
    path = np.linspace(start, end, n)
    return path * (1.0 + rng.normal(0.0, wobble, n))


def ohlc_from_closes(closes: np.ndarray, *, spread: float = 0.012,
                     rng: np.random.Generator) -> pd.DataFrame:
    """Wrap a close path in plausible open/high/low, keeping the OHLC relation valid."""
    closes = np.asarray(closes, dtype="float64")
    n = len(closes)
    opens = np.empty(n)
    opens[0] = closes[0]
    opens[1:] = closes[:-1] * (1.0 + rng.normal(0.0, spread / 3.0, n - 1))
    half = np.abs(rng.normal(spread, spread / 3.0, n))
    highs = np.maximum(opens, closes) * (1.0 + half)
    lows = np.minimum(opens, closes) * (1.0 - half)
    return pd.DataFrame(
        {
            "open": opens, "high": highs, "low": lows, "close": closes,
            "volume": rng.integers(80_000, 200_000, n).astype("float64"),
        }
    )


def price_series(*segments: tuple[int, float, float], seed: int = 7,
                 base_bars: int = 140, base_level: float = 100.0) -> pd.DataFrame:
    """A series long enough for the cloud, then the given segments.

    `base_bars` flat-ish bars come first so the cloud under the final candles is a known
    level near `base_level`; each segment is `(n, start, end)` as a multiple of it.
    """
    rng = np.random.default_rng(seed)
    parts = [segment(base_bars, base_level, base_level, wobble=0.006, rng=rng)]
    for n, start, end in segments:
        parts.append(segment(n, base_level * start, base_level * end, rng=rng))
    return ohlc_from_closes(np.concatenate(parts), rng=rng)


def arrays(df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    return (df["high"].to_numpy(dtype="float64"),
            df["low"].to_numpy(dtype="float64"),
            df["close"].to_numpy(dtype="float64"))


# ------------------------------------------------------ direct indicator construction

def fake_supertrend(n: int, *, green: bool, line: float, bars_since_flip: int = 50,
                    last_flip_dir: int = 1) -> Supertrend:
    """One Supertrend line held in a fixed state for the whole series."""
    direction = np.full(n, -1 if green else 1, dtype="int8")
    return Supertrend(
        line=np.full(n, line, dtype="float64"),
        green=direction == -1,
        direction=direction,
        upper=np.full(n, line, dtype="float64"),
        lower=np.full(n, line, dtype="float64"),
        bars_since_flip=np.full(n, bars_since_flip, dtype="int32"),
        last_flip_dir=np.full(n, last_flip_dir, dtype="int8"),
        atr=np.full(n, line * 0.02, dtype="float64"),
    )


def fake_ichimoku(n: int, *, cloud_top: float, cloud_bottom: float,
                  tenkan: float | None = None, kijun: float | None = None,
                  future_green: bool = True) -> Ichimoku:
    top = np.full(n, cloud_top, dtype="float64")
    bottom = np.full(n, cloud_bottom, dtype="float64")
    mid = (cloud_top + cloud_bottom) / 2.0
    return Ichimoku(
        tenkan=np.full(n, mid if tenkan is None else tenkan, dtype="float64"),
        kijun=np.full(n, mid if kijun is None else kijun, dtype="float64"),
        span_a=np.full(n, cloud_top if future_green else cloud_bottom, dtype="float64"),
        span_b=np.full(n, cloud_bottom if future_green else cloud_top, dtype="float64"),
        cloud_a=top, cloud_b=bottom, cloud_top=top, cloud_bottom=bottom,
        future_green=np.full(n, future_green, dtype=bool),
        plot_offset=int(CFG.ichimoku.plot_offset),
        lagging=int(CFG.ichimoku.lagging),
    )


#: how far below the close a green line sits, and above it a red one
_GREEN_LINE = 0.90
_RED_FAR = 1.30


def _red_line_for(close: float, near: bool, atr14_pct: float) -> float:
    """A red line placed just inside or well outside the "near" limit."""
    limit = min(float(CFG.distance.near_pct), float(CFG.distance.near_atr) * atr14_pct)
    gap = limit * 0.5 if near else limit + 5.0
    return close * (1.0 + gap / 100.0)


def cell_state(row: str, col: str, *, close: float = 100.0, n: int = 220,
               atr14_pct: float = 2.0, weakening: bool = False,
               fresh_flip: bool = True) -> dict:
    """Indicator state that lands in exactly `row` x `col`.

    Returns the kwargs `states.classify` needs, so a test reads as
    `classify(**cell_state("R2n", "C2"))`.
    """
    fresh = int(CFG.windows.fresh_flip_candles)
    weak_window = int(CFG.windows.weakening_lookback)
    near_cloud = float(CFG.distance.cloud_near_pct)

    # --- the Supertrend row
    greens = {"R0": 0, "R1": 1, "R2f": 2, "R2n": 2, "R3f": 3, "R3o": 3}[row]
    flip_age = (0 if fresh_flip else fresh + 5) if row == "R3f" else fresh + 5
    if row == "R3o":
        flip_age = fresh + 5

    trio: list[Supertrend] = []
    for slot in range(3):
        if slot < greens:
            trio.append(fake_supertrend(
                n, green=True, line=close * _GREEN_LINE,
                bars_since_flip=(flip_age if slot == greens - 1 else flip_age + 20),
                last_flip_dir=1))
        else:
            line = (_red_line_for(close, row == "R2n", atr14_pct) if greens == 2
                    else close * _RED_FAR)
            trio.append(fake_supertrend(n, green=False, line=line,
                                        bars_since_flip=weak_window + 10,
                                        last_flip_dir=-1))

    if weakening:
        # a line that flipped RED recently: precedence step 2 must catch this
        trio[0] = replace(trio[0],
                          bars_since_flip=np.zeros(n, dtype="int32"),
                          last_flip_dir=np.full(n, -1, dtype="int8"))

    # --- the cloud column, by placing the cloud relative to a fixed close
    if col == "C1":                     # below, far: top more than cloud_near_pct away
        top = close * (1.0 + (near_cloud + 8.0) / 100.0)
        bottom = top * 0.97
    elif col == "C2":                   # below, near
        top = close * (1.0 + (near_cloud * 0.4) / 100.0)
        bottom = top * 0.995
    elif col == "C3":                   # inside
        top, bottom = close * 1.03, close * 0.97
    else:                               # C4 / C5: above the cloud
        top, bottom = close * 0.95, close * 0.90
    ich = fake_ichimoku(n, cloud_top=top, cloud_bottom=bottom)

    closes = np.full(n, close, dtype="float64")
    lows = closes * 0.99
    if col in ("C2", "C1", "C3"):
        # keep the history where it is: nothing to arrange
        pass
    elif col == "C4":
        # a fresh breakout needs a recent close at or under its own cloud top
        window = int(CFG.windows.fresh_breakout_candles)
        closes[: n - window + 1] = top * 0.98
        closes[n - 1] = close
    else:                               # C5: above for longer than the fresh window
        closes[:] = close
    lows = closes * 0.99

    return {
        "trio": trio, "ich": ich, "closes": closes, "lows": lows,
        "i": n - 1, "atr14_pct": atr14_pct,
    }


def every_cell() -> list[tuple[str, str, str]]:
    """(row, col, expected code) for all 30 cells, read from the map itself."""
    from scanner.states import COLUMNS, MAP, ROWS

    return [(row, col, MAP[row][col]) for row in ROWS for col in COLUMNS]

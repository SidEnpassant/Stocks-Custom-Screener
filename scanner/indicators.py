"""Indicator engine (spec 7). Hand-written to match TradingView exactly.

Every function takes float64 arrays of **adjusted** prices and returns arrays of the
same length, NaN until enough data exists.

The four v1 differences spec 7.4 lists are fixed here:
  1. direction is decided against the CURRENT final band, not the previous bar's;
  2. ATR seeds with an SMA of the first n true ranges, not the first one;
  3. the cloud is read `plot_offset` bars back, from config, not a hard-coded 26;
  4. ATR(14) replaces the High-Low rolling mean.

One subtlety the spec's pseudocode leaves implicit: TradingView wraps the previous
bands in `nz()`, so on the first bar with an ATR the previous band reads as 0 and the
fresh band always wins. Treating it as NaN instead would make every band NaN forever.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from .config import CFG


def _f64(values) -> np.ndarray:
    return np.asarray(values, dtype="float64")


# ------------------------------------------------------------------- true range, ATR

def true_range(high, low, close) -> np.ndarray:
    """TradingView `ta.tr`: the first bar is simply high - low (spec 7.1)."""
    high, low, close = _f64(high), _f64(low), _f64(close)
    tr = np.empty(len(high), dtype="float64")
    if len(high) == 0:
        return tr
    tr[0] = high[0] - low[0]
    if len(high) > 1:
        prev = close[:-1]
        tr[1:] = np.maximum.reduce(
            [high[1:] - low[1:], np.abs(high[1:] - prev), np.abs(low[1:] - prev)]
        )
    return tr


def rma(values, n: int) -> np.ndarray:
    """TradingView `ta.rma`: SMA seed at index n-1, then Wilder smoothing (spec 7.1)."""
    values = _f64(values)
    out = np.full(len(values), np.nan, dtype="float64")
    if n <= 0 or len(values) < n:
        return out
    out[n - 1] = values[:n].mean()
    # sequential by definition; one pass, no pandas
    alpha = 1.0 / n
    previous = out[n - 1]
    for i in range(n, len(values)):
        previous = previous + alpha * (values[i] - previous)
        out[i] = previous
    return out


def atr(high, low, close, n: int) -> np.ndarray:
    """TradingView `ta.atr(n)` (spec 7.1)."""
    return rma(true_range(high, low, close), n)


# ----------------------------------------------------------------------- supertrend

@dataclass(frozen=True)
class Supertrend:
    """One Supertrend line and everything the state classifier needs from it."""

    line: np.ndarray            # the plotted line
    green: np.ndarray           # bool: direction is up
    direction: np.ndarray       # TradingView convention: -1 up (green), +1 down (red)
    upper: np.ndarray
    lower: np.ndarray
    bars_since_flip: np.ndarray   # 0 = flipped on this candle
    last_flip_dir: np.ndarray     # +1 red->green, -1 green->red, 0 before any flip
    atr: np.ndarray               # the ATR(length) these bands were built from

    def __len__(self) -> int:
        return len(self.line)


def rsi(close, n: int = 14) -> np.ndarray:
    """Wilder's RSI. NaN until there are `n` changes to average.

    Wilder's own smoothing, not a simple mean, so it matches what TradingView and
    every broker terminal draw -- `rma` is already here for ATR and does exactly that.
    A flat series has no losses to divide by; that is RSI 100 by convention, not a
    division error, and it happens on an intraday series far more often than a daily
    one because a quiet minute really can trade at one price.
    """
    close = _f64(close)
    out = np.full(len(close), np.nan)
    if len(close) < 2:
        return out

    # on the differences, then shifted back one: there are L-1 changes for L closes,
    # and rma seeds on its own first n values, so feeding it a leading NaN would
    # poison every value after it
    change = np.diff(close)
    avg_gain = np.concatenate(([np.nan], rma(np.maximum(change, 0.0), n)))
    avg_loss = np.concatenate(([np.nan], rma(np.maximum(-change, 0.0), n)))
    both = np.isfinite(avg_gain) & np.isfinite(avg_loss)
    rising = both & (avg_loss == 0)
    falling = both & (avg_gain == 0) & (avg_loss > 0)
    normal = both & (avg_loss > 0) & (avg_gain > 0)
    out[rising] = 100.0
    out[falling] = 0.0
    rs = avg_gain[normal] / avg_loss[normal]
    out[normal] = 100.0 - 100.0 / (1.0 + rs)
    return out


def supertrend(high, low, close, length: int, factor: float) -> Supertrend:
    """TradingView built-in `ta.supertrend(factor, atrPeriod)` (spec 7.2)."""
    high, low, close = _f64(high), _f64(low), _f64(close)
    n = len(close)
    band_atr = atr(high, low, close, length)
    src = (high + low) / 2.0
    upper_basic = src + factor * band_atr
    lower_basic = src - factor * band_atr

    upper = np.full(n, np.nan, dtype="float64")
    lower = np.full(n, np.nan, dtype="float64")
    direction = np.ones(n, dtype="int8")          # +1 = down (red) until proven otherwise
    line = np.full(n, np.nan, dtype="float64")

    for i in range(n):
        if i == 0:
            # nz(prev) == 0 on the first bar, so the fresh band always wins
            upper[i] = upper_basic[i]
            lower[i] = lower_basic[i]
            direction[i] = 1
            line[i] = upper[i]
            continue

        prev_upper = upper[i - 1] if not np.isnan(upper[i - 1]) else 0.0
        prev_lower = lower[i - 1] if not np.isnan(lower[i - 1]) else 0.0

        lb, ub = lower_basic[i], upper_basic[i]
        lower[i] = lb if (lb > prev_lower or close[i - 1] < prev_lower) else prev_lower
        upper[i] = ub if (ub < prev_upper or close[i - 1] > prev_upper) else prev_upper

        if np.isnan(band_atr[i - 1]):
            direction[i] = 1
        elif line[i - 1] == prev_upper:
            direction[i] = -1 if close[i] > upper[i] else 1
        else:
            direction[i] = 1 if close[i] < lower[i] else -1

        line[i] = lower[i] if direction[i] == -1 else upper[i]

    # the line means nothing before the ATR exists
    line[np.isnan(band_atr)] = np.nan
    green = direction == -1

    bars_since_flip = np.zeros(n, dtype="int32")
    last_flip_dir = np.zeros(n, dtype="int8")
    for i in range(1, n):
        if direction[i] != direction[i - 1]:
            bars_since_flip[i] = 0
            # a change to -1 (up) is a red->green flip
            last_flip_dir[i] = 1 if direction[i] == -1 else -1
        else:
            bars_since_flip[i] = bars_since_flip[i - 1] + 1
            last_flip_dir[i] = last_flip_dir[i - 1]
    return Supertrend(line, green, direction, upper, lower,
                      bars_since_flip, last_flip_dir, band_atr)


def supertrend_trio(high, low, close) -> list[Supertrend]:
    """The owner's three Supertrends, fast to slow, from config (spec 2)."""
    return [supertrend(high, low, close, int(length), float(mult))
            for length, mult in CFG.supertrend.trio]


# ------------------------------------------------------------------------- ichimoku

def donchian(high, low, length: int) -> np.ndarray:
    """(highest high + lowest low) / 2 over `length` bars (spec 7.3)."""
    high, low = _f64(high), _f64(low)
    out = np.full(len(high), np.nan, dtype="float64")
    if length <= 0 or len(high) < length:
        return out
    highs = sliding_window_view(high, length).max(axis=1)
    lows = sliding_window_view(low, length).min(axis=1)
    out[length - 1:] = (highs + lows) / 2.0
    return out


@dataclass(frozen=True)
class Ichimoku:
    """Ichimoku lines, plus the cloud as it sits under each candle."""

    tenkan: np.ndarray
    kijun: np.ndarray
    span_a: np.ndarray          # computed on bar i, plotted plot_offset bars ahead
    span_b: np.ndarray
    cloud_a: np.ndarray         # the cloud under bar i
    cloud_b: np.ndarray
    cloud_top: np.ndarray
    cloud_bottom: np.ndarray
    future_green: np.ndarray    # the newest plotted cloud: span_a > span_b
    plot_offset: int
    lagging: int

    def __len__(self) -> int:
        return len(self.tenkan)


def ichimoku(high, low, close) -> Ichimoku:
    """TradingView's built-in Ichimoku with the configured plot offset (spec 7.3).

    `plot_offset` is 25 by default: TradingView plots the leading spans at
    `displacement - 1`. Spec 19.3 is still open -- it must be checked against the
    owner's chart, and set to 26 if 25 does not match.
    """
    high, low, close = _f64(high), _f64(low), _f64(close)
    n = len(close)
    k = int(CFG.ichimoku.plot_offset)

    tenkan = donchian(high, low, int(CFG.ichimoku.conversion))
    kijun = donchian(high, low, int(CFG.ichimoku.base))
    span_a = (tenkan + kijun) / 2.0
    span_b = donchian(high, low, int(CFG.ichimoku.span_b))

    cloud_a = np.full(n, np.nan, dtype="float64")
    cloud_b = np.full(n, np.nan, dtype="float64")
    if n > k:
        cloud_a[k:] = span_a[: n - k]
        cloud_b[k:] = span_b[: n - k]

    return Ichimoku(
        tenkan=tenkan,
        kijun=kijun,
        span_a=span_a,
        span_b=span_b,
        cloud_a=cloud_a,
        cloud_b=cloud_b,
        # np.maximum, not np.fmax: if either span is missing the cloud is undefined,
        # and NaN must propagate so states.cloud_column reports BAD_DATA instead of
        # treating a half-built cloud as real (span_a exists from bar 26, span_b from 52)
        cloud_top=np.maximum(cloud_a, cloud_b),
        cloud_bottom=np.minimum(cloud_a, cloud_b),
        future_green=span_a > span_b,
        plot_offset=k,
        lagging=int(CFG.ichimoku.lagging),
    )


def min_candles_for_cloud() -> int:
    """52 + plot_offset: before this the cloud under today's candle does not exist."""
    return int(CFG.ichimoku.span_b) + int(CFG.ichimoku.plot_offset)


# -------------------------------------------------------------------- other measures

def rolling_mean_excluding_today(values, window: int) -> np.ndarray:
    """Mean of the `window` bars BEFORE each bar (spec 7.5: vol_avg20 excludes today)."""
    values = _f64(values)
    out = np.full(len(values), np.nan, dtype="float64")
    if window <= 0 or len(values) <= window:
        return out
    means = sliding_window_view(values, window).mean(axis=1)
    out[window:] = means[:-1]
    return out


def rolling_max(values, window: int) -> np.ndarray:
    values = _f64(values)
    out = np.full(len(values), np.nan, dtype="float64")
    if window <= 0 or len(values) < window:
        return out
    out[window - 1:] = sliding_window_view(values, window).max(axis=1)
    return out


def rolling_count(mask, window: int) -> np.ndarray:
    """How many of the last `window` bars (including this one) satisfy `mask`."""
    mask = np.asarray(mask, dtype="float64")
    out = np.full(len(mask), np.nan, dtype="float64")
    if window <= 0 or len(mask) < window:
        return out
    out[window - 1:] = sliding_window_view(mask, window).sum(axis=1)
    return out


def crossed_above(fast, slow, within: int) -> np.ndarray:
    """True where `fast` rose above `slow` within the last `within` bars (inclusive)."""
    fast, slow = _f64(fast), _f64(slow)
    above = fast > slow
    crossed = np.zeros(len(fast), dtype=bool)
    crossed[1:] = above[1:] & ~above[:-1]
    if within <= 1:
        return crossed
    out = np.zeros(len(fast), dtype=bool)
    for shift in range(within):
        if shift == 0:
            out |= crossed
        else:
            out[shift:] |= crossed[:-shift]
    return out

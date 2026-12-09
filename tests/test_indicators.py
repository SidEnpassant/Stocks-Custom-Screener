"""Indicator unit tests (spec 18.1).

The values here are worked out by hand from the formulas in spec 7, not read back from
the implementation. Agreement with TradingView itself is covered by
`test_golden_tradingview.py`.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

import synthetic
from scanner import indicators as I
from scanner.config import CFG

FIXTURES = Path(__file__).parent / "fixtures"


# ---------------------------------------------------------------- true range and ATR

def test_true_range_first_bar_is_high_minus_low():
    high = [10.0, 11.0]
    low = [9.0, 10.5]
    close = [9.5, 11.0]
    tr = I.true_range(high, low, close)
    assert tr[0] == pytest.approx(1.0)
    # max(11-10.5, |11-9.5|, |10.5-9.5|) = 1.5
    assert tr[1] == pytest.approx(1.5)


def test_true_range_uses_the_previous_close():
    high = [10.0, 12.0]
    low = [9.0, 11.5]
    close = [9.5, 12.0]
    # the gap up makes |high - prev close| the widest leg
    assert I.true_range(high, low, close)[1] == pytest.approx(2.5)


def test_rma_seeds_with_a_simple_average_then_wilder_smooths():
    """Spec 7.1: out[n-1] = mean of the first n, then out += (x - out) / n."""
    out = I.rma([2.0, 1.0, 4.0, 1.0, 1.0], 2)
    assert np.isnan(out[0])
    assert out[1] == pytest.approx(1.5)        # mean(2, 1)
    assert out[2] == pytest.approx(2.75)       # 1.5 + (4 - 1.5)/2
    assert out[3] == pytest.approx(1.875)
    assert out[4] == pytest.approx(1.4375)


def test_rma_is_nan_until_the_seed_bar():
    out = I.rma([1.0] * 10, 4)
    assert np.isnan(out[:3]).all()
    assert out[3] == pytest.approx(1.0)


def test_rma_not_enough_data_is_all_nan():
    assert np.isnan(I.rma([1.0, 2.0], 5)).all()


def test_atr_seed_is_the_mean_of_the_first_n_true_ranges():
    rng = np.random.default_rng(3)
    df = synthetic.ohlc_from_closes(np.linspace(100, 120, 40), rng=rng)
    high, low, close = synthetic.arrays(df)
    n = 14
    tr = I.true_range(high, low, close)
    atr = I.atr(high, low, close, n)
    assert np.isnan(atr[n - 2])
    assert atr[n - 1] == pytest.approx(tr[:n].mean())


def test_atr_does_not_seed_from_the_first_true_range():
    """v1 seeded with tr[0] via ewm; TradingView seeds with an SMA (spec 7.4 item 2)."""
    tr_like = [10.0] + [1.0] * 20          # a big first bar, then calm
    out = I.rma(tr_like, 5)
    assert out[4] == pytest.approx((10.0 + 1.0 * 4) / 5)
    assert out[4] != pytest.approx(10.0)


# ------------------------------------------------------------------------ supertrend

def test_supertrend_lower_band_ratchets_up_in_an_uptrend():
    """The final lower band never falls while price holds above it (spec 7.2)."""
    df = synthetic.price_series((60, 1.0, 1.6), seed=5)
    high, low, close = synthetic.arrays(df)
    st = I.supertrend(high, low, close, 10, 1.0)
    tail = st.lower[-40:]
    rising_or_flat = np.diff(tail) >= -1e-9
    assert rising_or_flat.mean() > 0.95


def test_supertrend_line_is_below_price_when_green_and_above_when_red():
    df = synthetic.price_series((50, 1.0, 1.5), (50, 1.5, 0.9), seed=6)
    high, low, close = synthetic.arrays(df)
    st = I.supertrend(high, low, close, 10, 1.0)
    valid = np.isfinite(st.line)
    green = valid & st.green
    red = valid & ~st.green
    assert (close[green] >= st.line[green]).mean() > 0.97
    assert (close[red] <= st.line[red]).mean() > 0.97


def test_supertrend_direction_uses_the_current_band_not_the_previous_one():
    """Spec 7.4 item 1: v1 compared close against the PREVIOUS bar's band.

    On a bar where the fresh band tightens, the two rules disagree, and TradingView
    follows the current band. Checked by replaying the rule over a real series.
    """
    import pandas as pd

    df = pd.read_csv(FIXTURES / "eternal_ohlc.csv")
    high, low, close = (df[c].to_numpy(dtype="float64") for c in ("high", "low", "close"))
    dates = list(df["date"].astype(str))

    divergent: list[tuple[str, int, int]] = []
    for length, factor in CFG.supertrend.trio:
        st = I.supertrend(high, low, close, int(length), float(factor))
        for i in range(1, len(close)):
            if not np.isfinite(st.atr[i - 1]):
                continue
            if st.line[i - 1] == st.upper[i - 1]:
                current = -1 if close[i] > st.upper[i] else 1
                previous = -1 if close[i] > st.upper[i - 1] else 1
            else:
                current = 1 if close[i] < st.lower[i] else -1
                previous = 1 if close[i] < st.lower[i - 1] else -1
            # the implementation must follow the CURRENT band on every one of 869 bars
            assert int(st.direction[i]) == current, f"{dates[i]} ST({length},{factor})"
            if current != previous:
                divergent.append((dates[i], int(length), i))

    # The rules diverge only when the close lands between the fresh and the held band,
    # which is rare -- exactly one bar in 869 on ETERNAL, on the fast line. Pinning it
    # is what gives the assertion above teeth: v1's rule would have called this bar red
    # and flipped the line a day late.
    assert [(day, length) for day, length, _ in divergent] == [("2024-06-04", 10)]


def test_bars_since_flip_and_last_flip_dir():
    df = synthetic.price_series((40, 1.0, 1.4), (40, 1.4, 0.95), seed=4)
    high, low, close = synthetic.arrays(df)
    st = I.supertrend(high, low, close, 10, 1.0)

    flips = [i for i in range(1, len(close)) if st.direction[i] != st.direction[i - 1]]
    assert len(flips) >= 2
    for i in flips:
        assert st.bars_since_flip[i] == 0
        assert st.last_flip_dir[i] == (1 if st.green[i] else -1)
        # the counter climbs by one per bar until the next flip
        nxt = next((j for j in flips if j > i), len(close))
        for offset, j in enumerate(range(i, nxt)):
            assert st.bars_since_flip[j] == offset
            assert st.last_flip_dir[j] == st.last_flip_dir[i]


def test_supertrend_line_is_nan_before_the_atr_exists():
    df = synthetic.price_series((5, 1.0, 1.1), seed=2, base_bars=20)
    high, low, close = synthetic.arrays(df)
    st = I.supertrend(high, low, close, 10, 1.0)
    assert np.isnan(st.line[:9]).all()
    assert np.isfinite(st.line[9:]).all()


def test_the_trio_comes_from_config_fast_to_slow():
    df = synthetic.price_series((60, 1.0, 1.3), seed=8)
    high, low, close = synthetic.arrays(df)
    trio = I.supertrend_trio(high, low, close)
    assert len(trio) == 3
    assert [list(p) for p in CFG.supertrend.trio] == [[10, 1.0], [11, 2.0], [12, 3.0]]
    # a wider factor sits further from price, so in an uptrend fast > middle > slow
    i = -1
    assert trio[0].line[i] > trio[1].line[i] > trio[2].line[i]


# -------------------------------------------------------------------------- ichimoku

def test_donchian_is_the_midpoint_of_the_window():
    high = [10.0, 12.0, 11.0, 15.0]
    low = [8.0, 9.0, 7.0, 10.0]
    out = I.donchian(high, low, 3)
    assert np.isnan(out[:2]).all()
    assert out[2] == pytest.approx((12.0 + 7.0) / 2)      # max 12, min 7
    assert out[3] == pytest.approx((15.0 + 7.0) / 2)


def test_ichimoku_window_lengths_come_from_config():
    df = synthetic.price_series((60, 1.0, 1.3), seed=10)
    high, low, close = synthetic.arrays(df)
    ich = I.ichimoku(high, low, close)
    assert np.allclose(ich.tenkan[30:], I.donchian(high, low, 9)[30:], equal_nan=True)
    assert np.allclose(ich.kijun[30:], I.donchian(high, low, 26)[30:], equal_nan=True)
    assert np.allclose(ich.span_b[60:], I.donchian(high, low, 52)[60:], equal_nan=True)
    assert np.allclose(ich.span_a[60:], ((ich.tenkan + ich.kijun) / 2)[60:], equal_nan=True)


def test_the_cloud_under_a_candle_is_plot_offset_bars_back():
    """Spec 7.4 item 3: the offset is config, not a hard-coded 26."""
    df = synthetic.price_series((80, 1.0, 1.4), seed=12)
    high, low, close = synthetic.arrays(df)
    ich = I.ichimoku(high, low, close)
    k = int(CFG.ichimoku.plot_offset)
    assert k == 25
    assert ich.plot_offset == k
    i = len(close) - 1
    assert ich.cloud_a[i] == pytest.approx(ich.span_a[i - k])
    assert ich.cloud_b[i] == pytest.approx(ich.span_b[i - k])
    assert np.isnan(ich.cloud_a[:k]).all()


def test_cloud_top_and_bottom_order_their_inputs():
    df = synthetic.price_series((80, 1.0, 0.7), seed=13)
    high, low, close = synthetic.arrays(df)
    ich = I.ichimoku(high, low, close)
    valid = np.isfinite(ich.cloud_top) & np.isfinite(ich.cloud_bottom)
    assert (ich.cloud_top[valid] >= ich.cloud_bottom[valid]).all()
    assert np.allclose(ich.cloud_top[valid],
                       np.maximum(ich.cloud_a[valid], ich.cloud_b[valid]))


def test_future_cloud_is_green_when_span_a_leads():
    df = synthetic.price_series((80, 1.0, 1.5), seed=14)
    high, low, close = synthetic.arrays(df)
    ich = I.ichimoku(high, low, close)
    i = len(close) - 1
    assert bool(ich.future_green[i]) == bool(ich.span_a[i] > ich.span_b[i])
    assert ich.future_green[i]        # a long rally leaves the future cloud green


def test_min_candles_for_cloud_is_span_b_plus_offset():
    assert I.min_candles_for_cloud() == 52 + int(CFG.ichimoku.plot_offset)
    assert I.min_candles_for_cloud() < int(CFG.universe.min_candles)


# ------------------------------------------------------------------- other measures

def test_rolling_mean_excludes_today():
    values = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    out = I.rolling_mean_excluding_today(values, 3)
    assert np.isnan(out[:3]).all()
    assert out[3] == pytest.approx(2.0)        # mean(1, 2, 3), not mean(2, 3, 4)
    assert out[4] == pytest.approx(3.0)
    assert out[5] == pytest.approx(4.0)


def test_rolling_max_includes_today():
    out = I.rolling_max([1.0, 5.0, 3.0, 2.0], 2)
    assert np.isnan(out[0])
    assert list(out[1:]) == [5.0, 5.0, 3.0]


def test_rolling_count():
    out = I.rolling_count([True, False, True, True], 3)
    assert np.isnan(out[:2]).all()
    assert out[2] == pytest.approx(2.0)
    assert out[3] == pytest.approx(2.0)


def test_crossed_above_window():
    fast = [1.0, 1.0, 3.0, 3.0, 3.0, 3.0]
    slow = [2.0, 2.0, 2.0, 2.0, 2.0, 2.0]
    out = I.crossed_above(fast, slow, within=3)
    assert not out[1]
    assert out[2] and out[3] and out[4]       # the cross at index 2, for three bars
    assert not out[5]


def test_atr14_percent_replaces_the_high_minus_low_mean():
    """Spec 7.4 item 4: ATR(14) is a real ATR, not a High-Low rolling mean."""
    df = synthetic.price_series((60, 1.0, 1.3), seed=15)
    high, low, close = synthetic.arrays(df)
    atr14 = I.atr(high, low, close, 14)
    naive = np.convolve(high - low, np.ones(14) / 14, mode="valid")
    assert np.isfinite(atr14[-1])
    assert abs(atr14[-1] - naive[-1]) > 1e-9


def test_empty_input_is_safe():
    assert len(I.true_range([], [], [])) == 0
    assert len(I.donchian([], [], 9)) == 0
    assert len(I.supertrend([], [], [], 10, 1.0)) == 0

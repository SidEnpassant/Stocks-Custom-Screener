"""Backtest correctness (spec 14, 18.4).

The most important test here is `test_the_vectorized_series_agrees_with_the_live
_classifier`: the backtest computes state a second, faster way, and a backtest that
quietly disagrees with the live scanner is worse than no backtest at all.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import synthetic
from scanner import backtest, checks as checks_mod, indicators as I, states
from scanner.config import CFG

FIXTURES = Path(__file__).parent / "fixtures"


def series_for(df: pd.DataFrame, *, board: str = "main",
               turnover: float = 1e9) -> tuple:
    """Run both paths over one OHLC frame and hand back everything needed to compare."""
    high, low, close = synthetic.arrays(df)
    volume = df["volume"].to_numpy(dtype="float64")
    trio = I.supertrend_trio(high, low, close)
    ich = I.ichimoku(high, low, close)
    atr14 = I.atr(high, low, close, 14)
    with np.errstate(divide="ignore", invalid="ignore"):
        atr14_pct = atr14 / close * 100.0
    vol_avg20 = I.rolling_mean_excluding_today(volume, 20)
    turnover_avg20 = np.full(len(close), turnover)

    table = backtest.state_series(trio, ich, high, low, close, volume, board=board,
                                  turnover_avg20=turnover_avg20, vol_avg20=vol_avg20,
                                  atr14_pct=atr14_pct)
    return table, trio, ich, close, low, atr14_pct, volume, vol_avg20, turnover_avg20


# ------------------------------------------------- the two implementations must agree

@pytest.mark.parametrize("symbol", ["eternal_ohlc.csv"])
def test_the_vectorized_series_agrees_with_the_live_classifier(symbol):
    """Bar for bar, on 869 real candles."""
    df = pd.read_csv(FIXTURES / symbol)
    table, trio, ich, close, low, atr14_pct, volume, vol_avg20, turnover_avg20 = \
        series_for(df)

    start = int(CFG.universe.min_candles)
    mismatches = []
    for i in range(start, len(close)):
        row, detail = states.supertrend_row(trio, i, float(close[i]), float(atr14_pct[i]))
        col, _ = states.cloud_column(float(close[i]), float(ich.cloud_top[i]),
                                     float(ich.cloud_bottom[i]), close, ich.cloud_top, i)
        cell = states.MAP[row][col] if col else "none"
        run = checks_mod.run_checks(cell, trio, ich, close, i, volume=float(volume[i]),
                                    vol_avg20=float(vol_avg20[i]))
        reject = checks_mod.rejections(trio, ich, close,
                                       df["high"].to_numpy(dtype="float64"),
                                       low, i, atr12=float(trio[-1].atr[i]),
                                       turnover_avg20=float(turnover_avg20[i]),
                                       board="main", is_penny=False)
        state = states.classify(trio, ich, close, low, i, float(atr14_pct[i]),
                                checks_passed=run.passed, reject_reasons=reject)

        got = table.iloc[i]
        if (got["row_code"] != row or got["col_code"] != col or got["cell"] != cell
                or int(got["checks_passed"]) != run.passed
                or got["state_code"] != state.state_code):
            mismatches.append(
                (i, str(df["date"].iloc[i]),
                 (row, col, cell, run.passed, state.state_code),
                 (got["row_code"], got["col_code"], got["cell"],
                  int(got["checks_passed"]), got["state_code"])))

    assert not mismatches, f"{len(mismatches)} disagreement(s), first: {mismatches[0]}"


def test_the_series_covers_every_bar_with_a_known_code():
    df = pd.read_csv(FIXTURES / "eternal_ohlc.csv")
    table, *_ = series_for(df)
    known = set(states.empty_counts())
    assert set(table["state_code"]) <= known
    assert len(table) == len(df)


# ------------------------------------------------------------------- no look-ahead

def gap_up_series() -> pd.DataFrame:
    """A calm rally, then a signal day followed by a large gap up."""
    rng = np.random.default_rng(31)
    closes = synthetic.segment(200, 100.0, 130.0, wobble=0.004, rng=rng)
    df = synthetic.ohlc_from_closes(closes, rng=rng)
    # the day after the last bar opens 25% higher and keeps going
    last = float(df["close"].iloc[-1])
    extra = pd.DataFrame(
        [{"open": last * 1.25, "high": last * 1.30, "low": last * 1.24,
          "close": last * 1.28, "volume": 500_000.0}]
    )
    return pd.concat([df, extra], ignore_index=True)


def test_entry_is_the_next_open_not_the_signal_close():
    """Spec 18.4's look-ahead trap: the gap must be paid for, not captured."""
    df = gap_up_series()
    open_, high, low, close = (df[c].to_numpy(dtype="float64")
                               for c in ("open", "high", "low", "close"))
    slow = I.supertrend(high, low, close, 12, 3.0).line
    dates = [date(2025, 1, 1) + timedelta(days=n) for n in range(len(close))]

    i = len(close) - 2                      # the signal day, one before the gap
    outcome = backtest.evaluate_signal(i, "D", dates, open_, high, low, close, slow)
    assert outcome is not None
    assert outcome["entry_price"] == pytest.approx(open_[i + 1])
    assert outcome["entry_price"] > close[i] * 1.2        # the gap is in the entry
    assert outcome["entry_date"] == dates[i + 1]
    # and the signal's own close is recorded separately, never used as the entry
    assert outcome["close_at_signal"] == pytest.approx(close[i])


def test_a_signal_on_the_last_bar_has_no_entry():
    df = gap_up_series()
    open_, high, low, close = (df[c].to_numpy(dtype="float64")
                               for c in ("open", "high", "low", "close"))
    slow = I.supertrend(high, low, close, 12, 3.0).line
    dates = [date(2025, 1, 1) + timedelta(days=n) for n in range(len(close))]
    assert backtest.evaluate_signal(len(close) - 1, "D", dates, open_, high, low,
                                    close, slow) is None


def build_outcome(prices: list[tuple[float, float, float, float]],
                  slow: list[float]) -> dict | None:
    """Evaluate a signal at bar 0 over hand-written candles."""
    open_, high, low, close = (np.array([p[k] for p in prices], dtype="float64")
                               for k in range(4))
    dates = [date(2025, 1, 1) + timedelta(days=n) for n in range(len(prices))]
    return backtest.evaluate_signal(0, "D", dates, open_, high, low, close,
                                    np.array(slow, dtype="float64"))


def test_target_and_stop_on_the_same_candle_is_a_failure():
    """Spec 14.2: conservative when both happen on one candle."""
    # entry 100 on bar 1; bar 1 reaches 110 (+10%) and also closes below the slow line
    outcome = build_outcome(
        [(100, 100, 100, 100),          # signal day
         (100, 112, 85, 88)],           # entry day: target hit AND close below stop
        slow=[90, 90])
    assert outcome is not None
    assert not outcome["success_10"]


def test_target_without_a_stop_is_a_success():
    outcome = build_outcome(
        [(100, 100, 100, 100),
         (100, 112, 99, 111)],
        slow=[90, 90])
    assert outcome["success_10"]
    assert outcome["days_to_target"] == 1


def test_the_stop_exit_is_the_next_open_and_can_gap_below_the_line():
    """Spec 15.1's principle, applied in the study: the fill is the open, not the line."""
    outcome = build_outcome(
        [(100, 100, 100, 100),
         (100, 101, 99, 100),           # entry at 100
         (100, 100, 85, 86),            # closes below the slow line of 90
         (70, 72, 69, 71)],             # next open gaps well below the line
        slow=[90, 90, 90, 90])
    assert outcome["exit_price"] == pytest.approx(70.0)
    assert outcome["result_pct"] == pytest.approx(-30.0)


def test_lower_targets_are_reported_too():
    outcome = build_outcome(
        [(100, 100, 100, 100),
         (100, 106, 99, 105)],
        slow=[90, 90])
    assert outcome["success_5"]
    assert not outcome["success_10"]
    assert not outcome["success_15"]


def test_not_fillable_when_the_entry_day_is_locked_up():
    outcome = build_outcome(
        [(100, 100, 100, 100),
         (120, 120, 120, 120)],         # open == high == low, and up on the day
        slow=[90, 90])
    assert not outcome["fillable"]


def test_a_normal_entry_day_is_fillable():
    outcome = build_outcome(
        [(100, 100, 100, 100),
         (101, 104, 100, 103)],
        slow=[90, 90])
    assert outcome["fillable"]


def test_max_favourable_and_adverse_are_measured_from_the_entry():
    outcome = build_outcome(
        [(100, 100, 100, 100),
         (100, 120, 95, 100),
         (100, 105, 80, 100)],
        slow=[1, 1, 1])                 # a slow line far below, so no stop fires
    assert outcome["max_favourable_pct"] == pytest.approx(20.0)
    assert outcome["max_adverse_pct"] == pytest.approx(-20.0)


# --------------------------------------------------------------- de-duplication

def test_five_consecutive_days_in_one_setup_is_one_signal():
    """Spec 18.4: a new signal needs at least one day out of the setup."""
    dates = [date(2025, 1, n + 1) for n in range(10)]
    codes = ["none", "D", "D", "D", "D", "D", "none", "none", "D", "D"]
    table = pd.DataFrame({"state_code": codes})
    window = backtest.Window(start=dates[0], split=dates[5], end=dates[-1])
    found = backtest.find_signals(table, dates, window, ["D"])
    assert [i for i, _ in found] == [1, 8]


def test_signals_outside_the_window_are_ignored():
    dates = [date(2025, 1, n + 1) for n in range(6)]
    table = pd.DataFrame({"state_code": ["none", "none", "D", "D", "D", "D"]})
    window = backtest.Window(start=dates[2], split=dates[3], end=dates[4])
    found = backtest.find_signals(table, dates, window, ["D"])
    assert [i for i, _ in found] == [2]      # index 2 is the entry into the setup


def test_a_setup_entered_before_the_window_is_not_a_new_signal():
    """De-duplication looks at the previous bar, window or not: a stock already in the
    setup when the window opens is a continuation, not a fresh entry."""
    dates = [date(2025, 1, n + 1) for n in range(6)]
    table = pd.DataFrame({"state_code": ["D"] * 6})
    window = backtest.Window(start=dates[2], split=dates[3], end=dates[4])
    assert backtest.find_signals(table, dates, window, ["D"]) == []


def test_only_the_requested_setups_are_returned():
    dates = [date(2025, 1, n + 1) for n in range(4)]
    table = pd.DataFrame({"state_code": ["D", "none", "W", "none"]})
    window = backtest.Window(start=dates[0], split=dates[1], end=dates[-1])
    assert [c for _, c in backtest.find_signals(table, dates, window, ["D"])] == ["D"]
    assert backtest.find_signals(table, dates, window, ["E"]) == []


# ---------------------------------------------------------------- the window split

def test_the_window_splits_two_thirds_in_sample():
    sessions = [date(2023, 1, 1) + timedelta(days=n) for n in range(0, 1100, 1)]
    window = backtest.Window.from_sessions(sessions, years=3)
    assert window.start >= sessions[0]
    assert window.start < window.split < window.end
    in_sample = [d for d in sessions if window.start <= d <= window.split]
    out_sample = [d for d in sessions if window.split < d <= window.end]
    assert len(out_sample) > 0
    # roughly two thirds in, one third out
    assert 0.6 < len(in_sample) / (len(in_sample) + len(out_sample)) < 0.72


def test_the_sweep_picks_on_in_sample_only():
    """Spec 18.4: assert on the dates used to choose the cell."""
    window = backtest.Window(start=date(2024, 1, 1), split=date(2025, 12, 31),
                             end=date(2026, 12, 9))
    rows = []
    for fresh in (2, 3):
        for near in (2.0, 3.0):
            # cell (3, 3.0) is terrible in-sample but wonderful out-of-sample
            in_result = 5.0 if (fresh, near) == (2, 2.0) else -1.0
            out_result = -9.0 if (fresh, near) == (2, 2.0) else 9.0
            for n in range(10):
                rows.append({"fresh_flip": fresh, "near_pct": near, "fillable": True,
                             "success_10": True,
                             "signal_date": date(2024, 6, 1) + timedelta(days=n),
                             "result_pct_after_costs": in_result})
                rows.append({"fresh_flip": fresh, "near_pct": near, "fillable": True,
                             "success_10": False,
                             "signal_date": date(2026, 6, 1) + timedelta(days=n),
                             "result_pct_after_costs": out_result})
    table = backtest.sweep_table(pd.DataFrame(rows), window)

    best = table.iloc[0]
    assert (int(best["fresh_flip"]), float(best["near_pct"])) == (2, 2.0)
    assert best["in_avg_result_after_costs"] == pytest.approx(5.0)
    # the out-of-sample column must report the truth beside it, not be used to choose
    assert best["out_avg_result_after_costs"] == pytest.approx(-9.0)
    assert len(table) == 4


# ---------------------------------------------------------------------- aggregation

def fake_signals(n: int = 10, setup: str = "D", **over) -> pd.DataFrame:
    rows = []
    for i in range(n):
        row = {
            "setup": setup, "fillable": True, "success_10": i % 2 == 0,
            "success_5": True, "success_15": False,
            "signal_date": date(2025, 1, 1) + timedelta(days=i),
            "result_pct": 10.0 if i % 2 == 0 else -5.0,
            "result_pct_after_costs": 9.75 if i % 2 == 0 else -5.25,
            "days_to_target": 7.0 if i % 2 == 0 else np.nan,
            "max_favourable_pct": 12.0, "max_adverse_pct": -6.0,
            "ret_5d": 2.0, "ret_10d": 3.0, "ret_20d": 4.0,
            "nifty_ret_5d": 1.0, "nifty_ret_10d": 1.0, "nifty_ret_20d": 1.0,
            "bucket": "large", "regime": "above",
        }
        row.update(over)
        rows.append(row)
    return pd.DataFrame(rows)


def test_summarise_counts_and_averages():
    summary = backtest.summarise(fake_signals(10))
    row = summary.iloc[0]
    assert row["signals"] == 10
    assert row["successes_per_100"] == pytest.approx(50.0)
    assert row["avg_gain_on_success"] == pytest.approx(10.0)
    assert row["avg_loss_on_failure"] == pytest.approx(-5.0)
    assert row["avg_result_after_costs"] == pytest.approx(2.25)
    assert row["vs_nifty_20d"] == pytest.approx(3.0)
    assert row["ret_20d_pct_positive"] == pytest.approx(100.0)


def test_not_fillable_signals_are_counted_but_excluded_from_the_averages():
    signals = fake_signals(10)
    signals.loc[0:3, "fillable"] = False
    summary = backtest.summarise(signals)
    row = summary.iloc[0]
    assert row["signals"] == 10
    assert row["not_fillable"] == 4
    # only the 6 fillable ones feed the rate
    assert row["successes_per_100"] == pytest.approx(
        round(sum(signals.loc[signals["fillable"], "success_10"]) / 6 * 100, 1))


def test_summarise_can_split_by_bucket():
    signals = pd.concat([fake_signals(6, bucket="large"),
                         fake_signals(4, bucket="penny")], ignore_index=True)
    summary = backtest.summarise(signals, by=["bucket"])
    assert set(summary["bucket"]) == {"large", "penny"}
    assert summary["signals"].sum() == 10


def test_summarise_of_nothing_is_empty():
    assert backtest.summarise(pd.DataFrame()).empty


def test_bucket_assignment():
    assert backtest._bucket("SME", 500.0, 1) == "SME"
    assert backtest._bucket("main", 9.0, 1) == "penny"
    assert backtest._bucket("main", 100.0, 50) == "large"
    assert backtest._bucket("main", 100.0, 150) == "mid"
    assert backtest._bucket("main", 100.0, 900) == "small"
    assert backtest._bucket("main", 100.0, float("nan")) == "small"


def test_markdown_table_needs_no_tabulate():
    out = backtest._md_table(pd.DataFrame({"a": [1, 2], "b": [1.5, np.nan]}))
    assert out.startswith("| a | b |")
    assert "| 1 | 1.5 |" in out
    assert "| 2 | - |" in out        # NaN renders as a dash
    assert backtest._md_table(pd.DataFrame()) == "_no rows_"


# ----------------------------------------------------------------- cohort filters

def _cohort_rows(setup, regime, bucket, signal_date, result):
    """One signal row with only the columns cohort_table reads."""
    return {"setup": setup, "regime": regime, "bucket": bucket,
            "signal_date": signal_date, "fillable": True, "success_10": result > 0,
            "result_pct_after_costs": result, "ret_20d": result,
            "nifty_ret_20d": 0.0}


def test_cohorts_score_each_filter_on_both_halves():
    window = backtest.Window(start=date(2024, 1, 1), split=date(2025, 12, 31),
                             end=date(2026, 12, 9))
    early, late = date(2024, 6, 1), date(2026, 6, 1)
    rows = []
    for when in (early, late):
        # the conviction cohort wins in both halves; everything else loses late
        rows += [_cohort_rows("L", "above", "small", when, 4.0) for _ in range(5)]
        rows += [_cohort_rows("A", "below", "penny", when, -6.0 if when is late else 1.0)
                 for _ in range(5)]
    table = backtest.cohort_table(pd.DataFrame(rows), window)

    assert list(table["cohort"])[0] == "every signal"
    assert list(table["cohort"])[-1] == str(backtest.CFG.conviction.label)
    conviction = table.iloc[-1]
    assert conviction["in_signals"] == 5 and conviction["out_signals"] == 5
    assert conviction["in_avg_result_after_costs"] > 0
    assert conviction["out_avg_result_after_costs"] > 0
    assert bool(conviction["held_up"]) is True
    # a cohort that only works in-sample is not allowed to claim it held up
    everything = table.iloc[0]
    assert everything["out_avg_result_after_costs"] < 0
    assert bool(everything["held_up"]) is False


def test_cohorts_need_the_out_of_sample_half_to_be_positive_too():
    window = backtest.Window(start=date(2024, 1, 1), split=date(2025, 12, 31),
                             end=date(2026, 12, 9))
    rows = ([_cohort_rows("L", "above", "small", date(2024, 6, 1), 9.0)] * 5
            + [_cohort_rows("L", "above", "small", date(2026, 6, 1), -9.0)] * 5)
    table = backtest.cohort_table(pd.DataFrame(rows), window)
    assert not table["held_up"].any()


def test_cohorts_of_nothing_are_empty():
    window = backtest.Window(start=date(2024, 1, 1), split=date(2025, 1, 1),
                             end=date(2026, 1, 1))
    assert backtest.cohort_table(pd.DataFrame(), window).empty

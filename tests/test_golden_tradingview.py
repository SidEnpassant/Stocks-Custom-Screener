"""The owner's TradingView values, reproduced from stored data (spec 18.6, 2).

Spec section 2 gave two ETERNAL candles by OHLC but not by date, and left finding the
dates to phase 2. Matching OHLC against the backfilled history pins them:

    Candle 1  O 345.40 H 350.20 L 344.00 C 349.45  ->  2026-11-03
    Candle 2  O 382.00 H 405.65 L 381.75 C 402.50  ->  2026-12-09

Candle 2's open and high match the bhavcopy exactly, but its low and close do not:
the file says L 381.50 C 402.35. The screenshot was taken from a live chart before the
official close settled. That difference is the entire reason candle 2 lands at ~0.033%
instead of ~0.001%, which `test_candle2_is_near_exact_on_the_owners_own_ohlc` proves by
feeding the owner's own numbers back in.

The spec's third screenshot (O 347.60 H 348.95 L 340.00 C 344.50) is 2026-11-04, and it
really does carry the same Supertrend values as candle 1 -- the lines did not move
between the two sessions, so the spec's worry about the status line showing the cursor
bar's values does not arise.

Runs off tests/fixtures/eternal_ohlc.csv, so it needs no data/ directory.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from scanner import indicators as I

FIXTURE = Path(__file__).parent / "fixtures" / "eternal_ohlc.csv"

#: date -> the three Supertrend lines as TradingView showed them
GOLDEN = {
    "2026-11-03": (337.09, 327.12, 317.22),
    "2026-12-09": (382.63, 371.77, 361.09),
}
#: what the owner's screenshot showed for the live candle
OWNER_CANDLE2 = {"open": 382.00, "high": 405.65, "low": 381.75, "close": 402.50}

SPEC_TOLERANCE_PCT = 0.1     # spec 18.6
EXACT_TOLERANCE_PCT = 0.01   # "exact to 2 decimals is the goal", spec phase 2 acceptance


@pytest.fixture(scope="module")
def eternal() -> pd.DataFrame:
    df = pd.read_csv(FIXTURE)
    df["date"] = df["date"].astype(str)
    return df


def lines_at(df: pd.DataFrame, day: str) -> tuple[list[float], list[bool]]:
    high, low, close = (df[c].to_numpy(dtype="float64") for c in ("high", "low", "close"))
    trio = I.supertrend_trio(high, low, close)
    i = list(df["date"]).index(day)
    return [float(st.line[i]) for st in trio], [bool(st.green[i]) for st in trio]


def test_the_golden_dates_are_present_with_the_expected_ohlc(eternal):
    row = eternal.loc[eternal["date"] == "2026-11-03"].iloc[0]
    assert (row["open"], row["high"], row["low"], row["close"]) == (345.40, 350.20, 344.00, 349.45)
    row = eternal.loc[eternal["date"] == "2026-12-09"].iloc[0]
    assert (row["open"], row["high"]) == (382.00, 405.65)
    # the live-chart difference that explains candle 2's residual
    assert (row["low"], row["close"]) == (381.50, 402.35)


@pytest.mark.parametrize("day", list(GOLDEN))
def test_supertrends_match_within_the_spec_tolerance(eternal, day):
    got, _ = lines_at(eternal, day)
    for n, (value, expected) in enumerate(zip(got, GOLDEN[day]), start=1):
        error = abs(value - expected) / expected * 100
        assert error < SPEC_TOLERANCE_PCT, f"ST{n} on {day}: {value} vs {expected} ({error:.4f}%)"


def test_candle1_is_exact_to_two_decimals(eternal):
    """Settled end-of-day data, so this one should be essentially exact."""
    got, _ = lines_at(eternal, "2026-11-03")
    for n, (value, expected) in enumerate(zip(got, GOLDEN["2026-11-03"]), start=1):
        error = abs(value - expected) / expected * 100
        assert error < EXACT_TOLERANCE_PCT, f"ST{n}: {value} vs {expected} ({error:.4f}%)"
        assert round(value, 2) == pytest.approx(expected, abs=0.02)


def test_candle2_is_near_exact_on_the_owners_own_ohlc(eternal):
    """Feed back the live low and close the owner saw: the residual disappears.

    This is what shows the remaining ~0.03% is data vintage, not a formula difference.
    """
    df = eternal.copy()
    i = list(df["date"]).index("2026-12-09")
    for column, value in OWNER_CANDLE2.items():
        df.loc[i, column] = value
    got, _ = lines_at(df, "2026-12-09")
    for n, (value, expected) in enumerate(zip(got, GOLDEN["2026-12-09"]), start=1):
        error = abs(value - expected) / expected * 100
        assert error < EXACT_TOLERANCE_PCT, f"ST{n}: {value} vs {expected} ({error:.4f}%)"


@pytest.mark.parametrize("day", list(GOLDEN))
def test_all_three_supertrends_are_green_on_both_candles(eternal, day):
    """Spec section 2 states this explicitly; colour must match exactly."""
    _, green = lines_at(eternal, day)
    assert green == [True, True, True]


def test_the_third_screenshot_is_the_next_session_with_unmoved_lines(eternal):
    """O 347.60 H 348.95 L 340.00 C 344.50 is 2026-11-04, carrying candle 1's values."""
    row = eternal.loc[eternal["date"] == "2026-11-04"].iloc[0]
    assert (row["open"], row["high"], row["low"], row["close"]) == (347.60, 348.95, 340.00, 344.50)
    got, green = lines_at(eternal, "2026-11-04")
    for value, expected in zip(got, GOLDEN["2026-11-03"]):
        assert abs(value - expected) / expected * 100 < EXACT_TOLERANCE_PCT
    assert green == [True, True, True]


def test_supertrend_ordering_is_fast_above_slow_in_an_uptrend(eternal):
    """(10,1) sits closest to price, (12,3) furthest below, while all three are green."""
    got, green = lines_at(eternal, "2026-11-03")
    assert green == [True, True, True]
    assert got[0] > got[1] > got[2]

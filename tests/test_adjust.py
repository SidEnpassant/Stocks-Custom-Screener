"""Corporate-action adjustment (spec 6.5 as corrected in phase 1, spec 18.1).

Spec 6.5 derived factors from NSE's `prev_close`. That was measured to be the previous
day's UNADJUSTED close in both bhavcopy formats, so factors now come from the
corporate-action list's `subject` text and prices only confirm them. The subject strings
used here are verbatim from the cached corporate-action files.
"""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import pytest

from conftest import make_history
from scanner import adjust, store


# ------------------------------------------------------- ratios out of subject text

def test_face_value_split_ratio():
    factor, kind = adjust.factor_from_subject(
        "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Re 1/- Per Share")
    assert kind == "split"
    assert factor == pytest.approx(0.1)


def test_face_value_split_five_to_one():
    factor, _ = adjust.factor_from_subject(
        "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share")
    assert factor == pytest.approx(0.2)


def test_bonus_one_for_one_halves_the_price():
    factor, kind = adjust.factor_from_subject("Bonus 1:1")
    assert kind == "bonus"
    assert factor == pytest.approx(0.5)


def test_bonus_three_for_five():
    """3 new shares for every 5 held: price x 5/8."""
    factor, _ = adjust.factor_from_subject("Bonus issue 3:5")
    assert factor == pytest.approx(0.625)


def test_consolidation_gives_a_factor_above_one():
    factor, kind = adjust.factor_from_subject(
        "Consolidation Of Equity Shares From Re 1 Per Share To Rs 10 Per Share")
    assert kind == "consolidation"
    assert factor == pytest.approx(10.0)


def test_rights_is_recognised_but_never_adjusted():
    """The price effect depends on the subscription price, which NSE's data does not give."""
    factor, kind = adjust.factor_from_subject("Rights 4:5 @ Premium Rs 14/-")
    assert kind == "rights"
    assert factor is None


def test_demerger_is_recognised_but_never_adjusted():
    factor, kind = adjust.factor_from_subject("Demerger")
    assert kind == "demerger"
    assert factor is None


def test_dividend_is_not_a_capital_action():
    factor, kind = adjust.factor_from_subject("Interim Dividend - Rs 2 Per Share")
    assert (factor, kind) == (None, "other")


def test_unparseable_capital_action_yields_no_factor():
    factor, kind = adjust.factor_from_subject("Bonus issue in some unstated ratio")
    assert kind == "bonus"
    assert factor is None


# ---------------------------------------------------------------- building factors

def split_store(temp_store, closes=(100, 100, 20, 21), ex_index=2,
                isin="INE000A01010", symbol="TESTCO"):
    """A stored history with a price break, and the ex-date of that break."""
    df = make_history(list(closes), isin=isin, symbol=symbol)
    with store.HistoryWriter(flush_every_days=1) as writer:
        writer.add_day(df)
    return df, df["date"].iloc[ex_index]


def actions_frame(isin, ex_date, subject, symbol="TESTCO"):
    return pd.DataFrame(
        [{"isin": isin, "symbol": symbol, "series": "EQ", "ex_date": ex_date,
          "subject": subject, "is_capital_action": True}]
    )


def test_build_factors_confirms_a_split_against_the_price_move(temp_store):
    _, ex = split_store(temp_store)
    actions = actions_frame("INE000A01010", ex,
                            "Face Value Split (Sub-Division) - From Rs 10/- To Re 1/-")
    factors = adjust.build_factors(actions)
    assert len(factors) == 1
    assert factors["factor"].iloc[0] == pytest.approx(0.1)
    assert factors["source"].iloc[0] == "split"
    # prices moved 20/100 = 0.2 against a stated 0.1: outside tolerance, so unconfirmed
    assert not bool(factors["confirmed"].iloc[0])


def test_build_factors_marks_a_matching_move_confirmed(temp_store):
    _, ex = split_store(temp_store, closes=(100, 100, 50, 51))
    actions = actions_frame("INE000A01010", ex, "Bonus 1:1")
    factors = adjust.build_factors(actions)
    assert bool(factors["confirmed"].iloc[0])
    assert factors["factor"].iloc[0] == pytest.approx(0.5)


def test_build_factors_uses_the_first_session_on_or_after_the_ex_date(temp_store):
    """An ex-date falling on a non-trading day maps forward to the next session."""
    df, _ = split_store(temp_store, closes=(100, 100, 100, 50))
    # the sample skips the weekend: Wed 1, Thu 2, Fri 3, then Mon 6 January
    assert list(df["date"]) == [date(2025, 1, 1), date(2025, 1, 2),
                                date(2025, 1, 3), date(2025, 1, 6)]
    actions = actions_frame("INE000A01010", date(2025, 1, 4), "Bonus 1:1")  # a Saturday
    factors = adjust.build_factors(actions)
    assert factors["ex_date"].iloc[0] == date(2025, 1, 6)
    assert bool(factors["confirmed"].iloc[0])


def test_build_factors_ignores_an_ex_date_far_from_any_session(temp_store):
    _, ex = split_store(temp_store)
    actions = actions_frame("INE000A01010", ex + timedelta(days=400), "Bonus 1:1")
    assert adjust.build_factors(actions).empty


def test_build_factors_skips_rights_and_demergers(temp_store):
    _, ex = split_store(temp_store, closes=(100, 100, 90, 91))
    for subject in ("Rights 4:5 @ Premium Rs 14/-", "Demerger"):
        assert adjust.build_factors(actions_frame("INE000A01010", ex, subject)).empty


def test_build_factors_skips_a_security_with_no_history(temp_store):
    _, ex = split_store(temp_store)
    actions = actions_frame("INE999Z01099", ex, "Bonus 1:1", symbol="NOSUCHCO")
    assert adjust.build_factors(actions).empty


def test_build_factors_with_no_actions_is_empty(temp_store):
    assert adjust.build_factors(pd.DataFrame()).empty


# ----------------------------------------------------------------- applying factors

def test_apply_factors_makes_the_series_continuous():
    df = make_history([100, 100, 20, 21])
    factors = pd.DataFrame(
        [{"isin": "INE000A01010", "ex_date": df["date"].iloc[2], "factor": 0.2,
          "confirmed": True, "source": "split"}]
    )
    out = adjust.apply_factors(df, factors)
    assert list(out["close"]) == pytest.approx([20.0, 20.0, 20.0, 21.0])
    # volume is divided by the same factor
    assert list(out["volume"]) == [5000, 5000, 1000, 1000]
    # rupees traded is invariant under a split
    assert list(out["turnover"]) == pytest.approx(list(df["turnover"]))
    assert (out["low"] <= out["close"]).all() and (out["close"] <= out["high"]).all()


def test_two_actions_compound():
    df = make_history([100, 20, 20, 10, 10])
    factors = pd.DataFrame(
        [
            {"isin": "INE000A01010", "ex_date": df["date"].iloc[1], "factor": 0.2,
             "confirmed": True, "source": "split"},
            {"isin": "INE000A01010", "ex_date": df["date"].iloc[3], "factor": 0.5,
             "confirmed": True, "source": "bonus"},
        ]
    )
    out = adjust.apply_factors(df, factors)
    assert out["close"].iloc[0] == pytest.approx(100 * 0.2 * 0.5)
    assert out["close"].iloc[-1] == pytest.approx(10.0)


def test_consolidation_scales_the_past_up():
    df = make_history([10, 100, 101])
    factors = pd.DataFrame(
        [{"isin": "INE000A01010", "ex_date": df["date"].iloc[1], "factor": 10.0,
          "confirmed": True, "source": "consolidation"}]
    )
    out = adjust.apply_factors(df, factors)
    assert out["close"].iloc[0] == pytest.approx(100.0)


def test_apply_factors_matches_a_reissued_isin():
    """The action may be filed against either ISIN of a re-issued security."""
    old = make_history([100, 100], isin="INE570A01014", symbol="IONEXCHANG",
                       start=date(2025, 1, 1))
    new = make_history([10, 11], isin="INE570A01022", symbol="IONEXCHANG",
                       start=date(2025, 1, 3))
    history = pd.concat([old, new], ignore_index=True)
    factors = pd.DataFrame(
        [{"isin": "INE570A01014", "ex_date": new["date"].iloc[0], "factor": 0.1,
          "confirmed": True, "source": "split"}]
    )
    out = adjust.apply_factors(history, factors)
    assert list(out["close"]) == pytest.approx([10.0, 10.0, 10.0, 11.0])


def test_apply_factors_with_no_factors_is_a_no_op():
    df = make_history([100, 101, 102])
    out = adjust.apply_factors(df, pd.DataFrame(columns=adjust.FACTOR_COLUMNS))
    assert list(out["close"]) == [100.0, 101.0, 102.0]


def test_factors_for_another_isin_are_ignored():
    df = make_history([100, 101])
    other = pd.DataFrame(
        [{"isin": "INE999Z01099", "ex_date": df["date"].iloc[1], "factor": 0.5,
          "confirmed": True, "source": "bonus"}]
    )
    assert list(adjust.apply_factors(df, other)["close"]) == [100.0, 101.0]


# ----------------------------------------------------------------------- big gaps

def test_unexplained_forty_percent_gap_is_flagged():
    df = make_history([100, 140, 141])
    assert adjust.detect_big_gaps(df) == [df["date"].iloc[1]]


def test_an_adjusted_action_is_not_also_flagged_as_a_gap():
    df = make_history([100, 100, 20, 21])
    factors = pd.DataFrame(
        [{"isin": "INE000A01010", "ex_date": df["date"].iloc[2], "factor": 0.2,
          "confirmed": True, "source": "split"}]
    )
    assert adjust.detect_big_gaps(df, factors) == []


def test_a_demerger_drop_stays_flagged_because_it_is_never_adjusted():
    df = make_history([100, 35, 36])
    assert adjust.detect_big_gaps(df, pd.DataFrame(columns=adjust.FACTOR_COLUMNS)) == [
        df["date"].iloc[1]]


def test_small_moves_are_not_flagged():
    assert adjust.detect_big_gaps(make_history([100, 110, 120])) == []


def test_short_history_is_safe():
    assert adjust.detect_big_gaps(make_history([100])) == []
    assert adjust.detect_big_gaps(pd.DataFrame()) == []


# --------------------------------------------------------------------- persistence

def test_save_and_load_factors(temp_store):
    factors = pd.DataFrame(
        [{"isin": "INE000A01010", "ex_date": date(2025, 1, 3), "factor": 0.5,
          "confirmed": True, "source": "bonus"}]
    )
    adjust.save_factors(factors)
    again = adjust.load_factors()
    assert len(again) == 1
    assert again["factor"].iloc[0] == pytest.approx(0.5)


def test_load_factors_missing_file_is_empty(temp_store):
    assert adjust.load_factors().empty


def test_store_load_applies_adjustment(temp_store):
    df, ex = split_store(temp_store, closes=(100, 100, 50, 51))
    adjust.save_factors(adjust.build_factors(actions_frame("INE000A01010", ex, "Bonus 1:1")))

    raw = store.load("TESTCO", adjusted=False)
    adjusted = store.load("TESTCO", adjusted=True)
    assert list(raw["close"]) == pytest.approx([100.0, 100.0, 50.0, 51.0])
    assert list(adjusted["close"]) == pytest.approx([50.0, 50.0, 50.0, 51.0])


# ------------------------------------------- same-date actions and other instruments

def test_a_bonus_of_preference_shares_is_not_an_equity_factor():
    """TVSHLTD: 'Scheme Of Arrangement - Bonus Ncrps 46:1' moved the close by 2.7%."""
    factor, kind = adjust.factor_from_subject("Scheme Of Arrangement - Bonus Ncrps 46:1")
    assert kind == "non_equity"
    assert factor is None
    for subject in ("Bonus Preference Shares 1:1", "Bonus Debenture 1:1",
                    "Issue Of Warrants 1:1"):
        assert adjust.factor_from_subject(subject)[0] is None


def test_two_actions_on_one_ex_date_multiply(temp_store):
    """SARVESHWAR did a 1:10 split and a 2:1 bonus on the same day: 0.1 x 1/3."""
    df, ex = split_store(temp_store, closes=(100, 100, 3.333, 3.3))
    actions = pd.concat(
        [
            actions_frame("INE000A01010", ex, "Bonus 2:1"),
            actions_frame("INE000A01010", ex,
                          "Face Value Split (Sub-Division) - From Rs 10/- To Re 1/-"),
        ],
        ignore_index=True,
    )
    factors = adjust.build_factors(actions)
    assert len(factors) == 1                       # one row per ex-date, not two
    assert factors["factor"].iloc[0] == pytest.approx(0.1 / 3)
    assert factors["source"].iloc[0] == "bonus+split"
    assert bool(factors["confirmed"].iloc[0])      # prices moved 3.33/100 = 0.0333


def test_apply_factors_multiplies_same_date_rows_instead_of_dropping_them():
    df = make_history([100, 100, 10, 11])
    factors = pd.DataFrame(
        [
            {"isin": "INE000A01010", "ex_date": df["date"].iloc[2], "factor": 0.2,
             "confirmed": True, "source": "split"},
            {"isin": "INE000A01010", "ex_date": df["date"].iloc[2], "factor": 0.5,
             "confirmed": True, "source": "bonus"},
        ]
    )
    out = adjust.apply_factors(df, factors)
    assert list(out["close"]) == pytest.approx([10.0, 10.0, 10.0, 11.0])

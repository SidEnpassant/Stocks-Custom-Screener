"""The 30-cell map, its precedence and its boundaries (spec 8, 18.2)."""

from __future__ import annotations

import numpy as np
import pytest

import synthetic
from scanner import states
from scanner.config import CFG


# -------------------------------------------------------------------- the 30 cells

@pytest.mark.parametrize("row,col,expected", synthetic.every_cell(),
                         ids=[f"{r}x{c}" for r, c, _ in synthetic.every_cell()])
def test_every_cell_of_the_map(row, col, expected):
    """All 6 rows x 5 columns land on exactly the code spec 8.3 prints."""
    state = states.classify(**synthetic.cell_state(row, col))
    assert state.row_code == row
    assert state.col_code == col
    assert state.state_code == expected


def test_the_map_covers_six_rows_by_five_columns():
    assert len(states.ROWS) == 6
    assert len(states.COLUMNS) == 5
    assert len(synthetic.every_cell()) == 30
    assert sum(1 for *_, code in synthetic.every_cell() if code != "none") == 25


def test_every_main_setup_is_reachable_from_the_map():
    reachable = {code for *_, code in synthetic.every_cell()}
    # G is reached by the retest rule rather than by a cell of its own
    assert set(states.MAIN_SETUPS) - {"G"} <= reachable


def test_groups_and_names_are_defined_for_every_code():
    for *_, code in synthetic.every_cell():
        assert states.name_of(code) != "" or code == "none"
        assert states.group_of(code) in {"Main", "Watch", "Trend running", "Warnings",
                                         "Not shown", "Rejected"}


# --------------------------------------------------------------------- precedence

def test_rejected_wins_over_everything():
    """Spec 8.5 step 1: a rejected stock is never shown in a group."""
    state = states.classify(**synthetic.cell_state("R3f", "C4"),
                            checks_passed=6, reject_reasons=["ILLIQUID"])
    assert state.state_code == "rejected"
    assert state.base_setup == "D"              # what it would have been
    assert state.reasons == ["ILLIQUID"]
    assert state.group == "Rejected"


def test_weakening_beats_a_main_setup_coming_down():
    """Spec 18.2(a): 2 green + 3rd near after coming DOWN from 3 green is X, not A."""
    state = states.classify(**synthetic.cell_state("R2n", "C2", weakening=True))
    assert state.state_code == "X"
    assert state.base_setup == "A"
    assert state.weakening


def test_the_same_colours_coming_up_are_a_setup():
    """Spec 18.2(b): the same cell, with no recent red flip, is A."""
    state = states.classify(**synthetic.cell_state("R2n", "C2", weakening=False))
    assert state.state_code == "A"
    assert not state.weakening


@pytest.mark.parametrize("col", ["C4", "C5"])
def test_an_all_red_stock_above_the_cloud_is_weakening(col):
    state = states.classify(**synthetic.cell_state("R0", col))
    assert state.state_code == "X"


def test_a_main_setup_failing_three_checks_becomes_h():
    """Spec 18.2(c): H carries the underlying setup as base_setup."""
    threshold = int(CFG.checks.fail_threshold)
    state = states.classify(**synthetic.cell_state("R3f", "C4"),
                            checks_passed=6 - threshold)
    assert state.state_code == "H"
    assert state.base_setup == "D"
    assert state.group == "Warnings"


def test_one_fewer_failure_keeps_the_setup():
    threshold = int(CFG.checks.fail_threshold)
    state = states.classify(**synthetic.cell_state("R3f", "C4"),
                            checks_passed=6 - threshold + 1)
    assert state.state_code == "D"


def test_a_watch_cell_is_never_turned_into_h():
    """H applies only to Main-group cells (spec 8.5 step 3)."""
    state = states.classify(**synthetic.cell_state("R1", "C2"), checks_passed=0)
    assert state.state_code == "W"


def test_weakening_is_checked_before_the_checklist():
    state = states.classify(**synthetic.cell_state("R3f", "C4", weakening=True),
                            checks_passed=0)
    assert state.state_code == "X"


# ------------------------------------------------------------------- the G retest

def kwargs_for_retest(*, touch: bool, close_dips_below: bool = False) -> dict:
    """An R3o x C5 state (cell K) with or without a qualifying retest touch."""
    kwargs = synthetic.cell_state("R3o", "C5", close=100.0)
    n, i = len(kwargs["closes"]), kwargs["i"]
    top = float(kwargs["ich"].cloud_top[i])
    closes = kwargs["closes"].copy()
    lows = closes * 0.995
    window = int(CFG.windows.retest_lookback)
    if touch:
        lows[i - 2] = top * 1.002          # within the 0.5% tolerance of the cloud top
    if close_dips_below:
        closes[i - 2] = top * 0.98         # a close below the cloud breaks the rule
    kwargs["closes"], kwargs["lows"] = closes, lows
    return kwargs


def test_retest_turns_k_into_g():
    """Spec 18.2(d)."""
    state = states.classify(**kwargs_for_retest(touch=True))
    assert state.state_code == "G"
    assert state.retest


def test_no_touch_stays_k():
    state = states.classify(**kwargs_for_retest(touch=False))
    assert state.state_code == "K"
    assert not state.retest


def test_a_close_below_the_cloud_disqualifies_the_retest():
    """The G rule's "every close stayed above the cloud top" clause (spec 8.4).

    Tested on `is_retest` directly, because it cannot be reached through `classify`
    with the shipped config: `retest_lookback` and `fresh_breakout_candles` are both 5,
    so any close at or under the cloud top inside the retest window also makes the
    column C4, whose cell is E rather than K -- and G only ever replaces K. The clause
    starts to matter the moment the owner sets retest_lookback above
    fresh_breakout_candles, which the phase 3 sweep may well do.
    """
    assert int(CFG.windows.retest_lookback) == int(CFG.windows.fresh_breakout_candles)

    kwargs = kwargs_for_retest(touch=True)
    closes, lows = kwargs["closes"].copy(), kwargs["lows"].copy()
    top = float(kwargs["ich"].cloud_top[kwargs["i"]])
    i = kwargs["i"]
    assert states.is_retest(closes, lows, kwargs["ich"].cloud_top,
                            kwargs["ich"].kijun, i)

    closes[i - 2] = top * 0.98          # a close below the cloud breaks the rule
    assert not states.is_retest(closes, lows, kwargs["ich"].cloud_top,
                                kwargs["ich"].kijun, i)

    # and through classify it becomes a fresh breakout instead, never K or G
    kwargs["closes"] = closes
    assert states.classify(**kwargs).state_code == "E"


# -------------------------------------------------------------------- boundaries

def test_near_limit_is_the_smaller_of_percent_and_atr():
    assert states.near_limit_pct(1.0) == pytest.approx(1.0)        # ATR binds
    assert states.near_limit_pct(10.0) == pytest.approx(CFG.distance.near_pct)
    assert states.near_limit_pct(float("nan")) == pytest.approx(CFG.distance.near_pct)


def test_exactly_at_the_near_limit_counts_as_near():
    """The spec's condition is <=, so the boundary is inclusive (spec 8.1)."""
    close, atr14_pct = 100.0, 2.0
    limit = states.near_limit_pct(atr14_pct)
    kwargs = synthetic.cell_state("R2f", "C3", close=close, atr14_pct=atr14_pct)
    exact = close * (1.0 + limit / 100.0)
    kwargs["trio"][2] = synthetic.fake_supertrend(
        len(kwargs["closes"]), green=False, line=exact,
        bars_since_flip=99, last_flip_dir=-1)
    state = states.classify(**kwargs)
    assert state.row_code == "R2n"
    assert state.state_code == "C"


def test_exactly_at_the_cloud_top_is_inside():
    kwargs = synthetic.cell_state("R3o", "C3", close=100.0)
    n, i = len(kwargs["closes"]), kwargs["i"]
    kwargs["ich"] = synthetic.fake_ichimoku(n, cloud_top=100.0, cloud_bottom=95.0)
    state = states.classify(**kwargs)
    assert state.col_code == "C3"
    assert state.state_code == "J"


def test_a_thin_cloud_just_overhead_is_near_not_far():
    """Spec 8.2's edge case: below the bottom but within 5% of the top is C2."""
    close = 100.0
    kwargs = synthetic.cell_state("R2n", "C1", close=close)
    n = len(kwargs["closes"])
    near = float(CFG.distance.cloud_near_pct)
    top = close * (1.0 + near * 0.5 / 100.0)
    kwargs["ich"] = synthetic.fake_ichimoku(n, cloud_top=top, cloud_bottom=top * 0.999)
    state = states.classify(**kwargs)
    assert state.col_code == "C2"
    assert state.state_code == "A"


@pytest.mark.parametrize("age,expected", [(0, "R3f"), (2, "R3f"), (3, "R3o"), (4, "R3o")])
def test_fresh_flip_window_boundary(age, expected):
    """fresh_flip_candles is 3, so ages 0-2 are fresh and 3 is not (spec 8.1)."""
    assert int(CFG.windows.fresh_flip_candles) == 3
    kwargs = synthetic.cell_state("R3f", "C3")
    n = len(kwargs["closes"])
    kwargs["trio"][2] = synthetic.fake_supertrend(
        n, green=True, line=90.0, bars_since_flip=age, last_flip_dir=1)
    state = states.classify(**kwargs)
    assert state.row_code == expected


def test_a_missing_cloud_is_bad_data_not_a_guessed_column():
    kwargs = synthetic.cell_state("R3o", "C3")
    n = len(kwargs["closes"])
    kwargs["ich"] = synthetic.fake_ichimoku(n, cloud_top=float("nan"),
                                            cloud_bottom=float("nan"))
    state = states.classify(**kwargs)
    assert state.state_code == "rejected"
    assert "BAD_DATA" in state.reasons
    assert state.col_code == "n/a"


# --------------------------------------------------------------------- invariants

def test_last_turned_names_the_most_recently_flipped_line():
    kwargs = synthetic.cell_state("R3o", "C3")
    n = len(kwargs["closes"])
    kwargs["trio"][1] = synthetic.fake_supertrend(
        n, green=True, line=92.0, bars_since_flip=1, last_flip_dir=1)
    state = states.classify(**kwargs)
    assert state.last_turned == 2


def test_every_stock_gets_exactly_one_state_over_a_random_sample():
    """Spec 18.2's invariant, over 500 random synthetic stocks."""
    rng = np.random.default_rng(11)
    counts = states.empty_counts()
    rows, cols = states.ROWS, states.COLUMNS
    for _ in range(500):
        row = rows[rng.integers(len(rows))]
        col = cols[rng.integers(len(cols))]
        kwargs = synthetic.cell_state(row, col,
                                      weakening=bool(rng.integers(2)),
                                      fresh_flip=bool(rng.integers(2)))
        checks_passed = int(rng.integers(0, 7))
        reasons = ["ILLIQUID"] if rng.random() < 0.15 else []
        state = states.classify(**kwargs, checks_passed=checks_passed,
                                reject_reasons=reasons)
        assert state.state_code in counts, state.state_code
        counts[state.state_code] += 1
    assert sum(counts.values()) == 500

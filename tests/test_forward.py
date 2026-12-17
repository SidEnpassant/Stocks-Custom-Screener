"""The live forward test (spec 17, phase 6).

The point of these tests is that the record cannot be rewritten and cannot settle a
pick early -- those are the two ways a forward test quietly turns into a backtest.
"""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from scanner import forward
from tests.conftest import make_history


@pytest.fixture
def temp_forward(tmp_path, monkeypatch):
    """Point the record and the results folder at a temp directory."""
    from scanner import calendar as calendar_mod

    results = tmp_path / "results"
    results.mkdir()
    monkeypatch.setattr(forward, "FORWARD_TEST_PATH", tmp_path / "forward_test.parquet")
    monkeypatch.setattr(forward, "RESULTS", results)
    monkeypatch.setattr(forward, "above_cloud_on", lambda day: True)
    # record() refuses a date scanned more than max_lag_days ago, counted in calendar
    # days. Without pinning "today", these tests pass while they are young and start
    # failing once the wall clock moves past the hardcoded 2026-12-09 -- and worse,
    # the below-the-cloud test would pass for the wrong reason in between.
    monkeypatch.setattr(calendar_mod, "today_ist", lambda: date(2026, 12, 10))
    return results


def write_results(folder, day, rows):
    frame = pd.DataFrame(rows)
    frame["date"] = day
    frame.to_parquet(folder / f"{day.isoformat()}.parquet", index=False)


def a_pick(symbol="TESTCO", state="L", board="main", flags=(), room=3.0, close=100.0):
    return {"isin": "INE000A01010", "symbol": symbol, "state_code": state,
            "group": "Main", "board": board, "flags": list(flags), "close": close,
            "room_pct": room, "score": 70.0}


# ------------------------------------------------------------------ the record

def test_a_date_is_recorded_once_and_never_rewritten(temp_forward):
    day = date(2026, 12, 9)
    write_results(temp_forward, day, [a_pick(), a_pick("OTHERCO", room=1.0)])
    assert forward.record(day) == 2

    # the rule changes and the same date is re-scanned: the old rows must stand
    write_results(temp_forward, day, [a_pick(), a_pick("OTHERCO"), a_pick("THIRDCO")])
    assert forward.record(day) == 0
    rows = forward.load()
    assert len(rows) == 2
    assert set(rows["symbol"]) == {"TESTCO", "OTHERCO"}
    assert rows["rule"].eq(forward.rule_text()).all()
    assert rows["recorded_at"].str.startswith("20").all()


def test_nothing_is_recorded_below_the_cloud(temp_forward, monkeypatch):
    monkeypatch.setattr(forward, "above_cloud_on", lambda day: False)
    day = date(2026, 12, 9)
    write_results(temp_forward, day, [a_pick()])
    assert forward.record(day) == 0
    assert forward.load().empty


def test_the_rule_drops_the_wrong_setups_penny_and_sme(temp_forward):
    day = date(2026, 12, 9)
    rows = pd.DataFrame([
        a_pick("KEEP", room=5.0), a_pick("TIGHT", state="G", room=1.0),
        a_pick("WRONGSETUP", state="E"), a_pick("SMEONE", board="SME"),
        a_pick("CHEAP", flags=["PENNY"]),
    ])
    picked = forward.pick(rows, day)
    assert list(picked["symbol"]) == ["TIGHT", "KEEP"]       # room_pct ascending


# ----------------------------------------------------------------- the outcomes

def _store_a_rising_stock(candles):
    from scanner import store

    with store.HistoryWriter(flush_every_days=1) as writer:
        writer.add_day(make_history(candles, start=date(2026, 1, 1)))


def test_a_pick_stays_pending_until_its_whole_window_has_passed(temp_forward, temp_store,
                                                               monkeypatch):
    from datetime import timedelta

    from scanner import calendar as calendar_mod
    from scanner.config import CFG

    def scanned_on(day):
        """Pretend each date is scanned the evening it happened."""
        monkeypatch.setattr(calendar_mod, "today_ist", lambda: day + timedelta(days=1))

    max_days = int(CFG.backtest.max_days)
    # a long quiet run, then the signal 5 candles from the end: not enough future
    candles = [100.0 + n * 0.3 for n in range(200)]
    _store_a_rising_stock(candles)

    from scanner import store

    signal_day = list(store.load("TESTCO")["date"])[-5]
    write_results(temp_forward, signal_day, [a_pick()])
    scanned_on(signal_day)
    assert forward.record(signal_day) == 1
    assert forward.fill_outcomes() == 0
    assert not forward.load()["resolved"].fillna(False).any()
    assert forward.scorecard()["pending"] == 1

    # far enough back that the full window exists: now it settles
    early = list(store.load("TESTCO")["date"])[-(max_days + 5)]
    write_results(temp_forward, early, [a_pick()])
    scanned_on(early)
    assert forward.record(early) == 1
    assert forward.fill_outcomes() == 1

    rows = forward.load()
    settled = rows.loc[rows["resolved"].fillna(False)]
    assert len(settled) == 1
    assert settled.iloc[0]["signal_date"] == early
    assert pd.notna(settled.iloc[0]["entry_price"])
    # entry is the open of the day after the signal, exactly as the backtest judges it
    history = store.load("TESTCO")
    after = history.loc[history["date"] > early].iloc[0]
    assert settled.iloc[0]["entry_price"] == pytest.approx(float(after["open"]))
    assert settled.iloc[0]["result_pct_after_costs"] == pytest.approx(
        settled.iloc[0]["result_pct"] - float(CFG.backtest.cost_round_trip_pct))


def test_the_scorecard_counts_only_settled_fillable_picks(temp_forward):
    rows = pd.DataFrame({
        "signal_date": [date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 4)],
        "isin": ["A", "B", "C"], "symbol": ["A", "B", "C"],
        "state_code": ["L", "L", "L"], "close_at_signal": [10.0, 10.0, 10.0],
        "room_pct": [1.0, 1.0, 1.0], "score": [70.0, 70.0, 70.0],
        "recorded_at": ["2026-11-02T18:00:00"] * 3, "rule": [forward.rule_text()] * 3,
        "entry_date": pd.to_datetime(["2026-11-03", "2026-11-04", None]),
        "entry_price": [10.0, 10.0, float("nan")],
        "fillable": pd.Series([True, False, None], dtype="boolean"),
        "success_10": pd.Series([True, True, None], dtype="boolean"),
        "exit_date": pd.to_datetime(["2026-12-01", "2026-12-02", None]),
        "exit_price": [12.0, 12.0, float("nan")],
        "result_pct": [20.0, 20.0, float("nan")],
        "result_pct_after_costs": [19.75, 19.75, float("nan")],
        "ret_20d": [20.0, 20.0, float("nan")],
        "resolved": pd.Series([True, True, False], dtype="boolean"),
    })
    rows[forward.FORWARD_COLUMNS].to_parquet(forward.FORWARD_TEST_PATH, index=False)

    card = forward.scorecard()
    assert card["picks"] == 3
    assert card["resolved"] == 1          # the unfillable one does not count
    assert card["pending"] == 2
    assert card["dates"] == 3
    assert card["successes_per_100"] == 100.0
    assert card["wins_per_100"] == 100.0
    assert card["avg_result_after_costs"] == pytest.approx(19.75)


def test_an_empty_record_reports_zero_not_an_error(temp_forward):
    card = forward.scorecard()
    assert card == {"picks": 0, "resolved": 0, "pending": 0, "dates": 0, "weeks": 0.0,
                    "weeks_target": card["weeks_target"], "rules": [],
                    "expectation": card["expectation"]}
    assert forward.fill_outcomes() == 0


def test_a_date_scanned_long_after_the_fact_is_refused(temp_forward, monkeypatch):
    """Backfilling the forward test with known outcomes would make it a backtest."""
    from scanner import calendar as calendar_mod

    monkeypatch.setattr(calendar_mod, "today_ist", lambda: date(2026, 12, 10))
    stale = date(2026, 10, 1)
    write_results(temp_forward, stale, [a_pick()])
    assert forward.record(stale) == 0
    assert forward.load().empty

    fresh = date(2026, 12, 9)             # yesterday: its outcome is not known yet
    write_results(temp_forward, fresh, [a_pick()])
    assert forward.record(fresh) == 1


def test_touching_the_target_is_not_the_same_as_making_money(temp_forward):
    """No profit-taking exit, so a pick can hit +10% and still exit at a loss."""
    rows = pd.DataFrame({
        "signal_date": [date(2026, 11, 2), date(2026, 11, 3)],
        "isin": ["A", "B"], "symbol": ["A", "B"], "state_code": ["G", "G"],
        "close_at_signal": [10.0, 10.0], "room_pct": [1.0, 1.0],
        "score": [70.0, 70.0], "recorded_at": ["2026-11-02T18:00:00"] * 2,
        "rule": [forward.rule_text()] * 2,
        "entry_date": pd.to_datetime(["2026-11-03", "2026-11-04"]),
        "entry_price": [10.0, 10.0],
        "fillable": pd.Series([True, True], dtype="boolean"),
        "success_10": pd.Series([True, True], dtype="boolean"),
        "exit_date": pd.to_datetime(["2026-12-01", "2026-12-02"]),
        "exit_price": [12.0, 8.0],
        "result_pct": [20.0, -20.0],
        "result_pct_after_costs": [19.75, -20.25],
        "ret_20d": [20.0, -20.0],
        "resolved": pd.Series([True, True], dtype="boolean"),
    })
    rows[forward.FORWARD_COLUMNS].to_parquet(forward.FORWARD_TEST_PATH, index=False)

    card = forward.scorecard()
    assert card["successes_per_100"] == 100.0      # both touched +10%
    assert card["wins_per_100"] == 50.0            # only one exited in profit

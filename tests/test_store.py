"""History store (spec 6.4, 18.1)."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from conftest import make_history
from scanner import store


def test_append_and_load_round_trip(temp_store):
    df = make_history([100, 101, 102])
    with store.HistoryWriter(flush_every_days=1) as w:
        w.add_day(df)
    assert w.rows_written == 3
    out = store.load_raw("TESTCO")
    assert len(out) == 3
    assert list(out["close"]) == [100.0, 101.0, 102.0]
    assert store.read_index() == {"INE000A01010": "TESTCO"}


def test_a_new_date_appends(temp_store):
    first = make_history([100, 101])
    with store.HistoryWriter(flush_every_days=1) as w:
        w.add_day(first)
    later = make_history([100, 101, 102]).tail(1)
    with store.HistoryWriter(flush_every_days=1) as w:
        w.add_day(later)
    assert len(store.load_raw("TESTCO")) == 3


def test_duplicate_date_keeps_the_newer_value(temp_store):
    """NSE does reissue a corrected bhavcopy; the new value must win (spec 6.4)."""
    with store.HistoryWriter(flush_every_days=1) as w:
        w.add_day(make_history([100, 101]))

    corrected = make_history([100, 999]).tail(1)
    with store.HistoryWriter(flush_every_days=1) as w:
        w.add_day(corrected)

    out = store.load_raw("TESTCO")
    assert len(out) == 2
    assert out["close"].iloc[-1] == 999.0


def test_out_of_order_days_are_sorted_not_dropped(temp_store):
    """Deviation from spec 18.1: an out-of-order append is sorted, not rejected.

    Rejecting would break a resumed backfill, which can revisit dates in any order.
    Nothing is lost: the stored history is still strictly increasing by date.
    """
    days = make_history([100, 101, 102])
    with store.HistoryWriter(flush_every_days=10) as w:
        w.add_day(days.tail(1))
        w.add_day(days.head(1))
        w.add_day(days.iloc[[1]])
    out = store.load_raw("TESTCO")
    assert list(out["close"]) == [100.0, 101.0, 102.0]
    assert out["date"].is_monotonic_increasing


def test_integrity_drops_a_bad_ohlc_row_without_crashing(temp_store):
    df = make_history([100, 101, 102])
    df.loc[1, "high"] = 50.0  # high below the close: impossible
    with store.HistoryWriter(flush_every_days=1) as w:
        w.add_day(df)
    out = store.load_raw("TESTCO")
    assert len(out) == 2
    assert 101.0 not in list(out["close"])
    assert any("OHLC" in p for p in w.problems)


def test_integrity_drops_non_positive_prices(temp_store):
    df = make_history([100, 101])
    df.loc[0, "close"] = 0.0
    with store.HistoryWriter(flush_every_days=1) as w:
        w.add_day(df)
    assert len(store.load_raw("TESTCO")) == 1


def test_check_integrity_is_pure_and_reports():
    df = make_history([100, 101])
    df.loc[0, "low"] = 500.0
    clean, problems = store.check_integrity(df, "TESTCO")
    assert len(clean) == 1
    assert problems and "TESTCO" in problems[0]


def test_symbol_change_keeps_one_history_under_the_new_name(temp_store):
    """Keyed by ISIN, so ZOMATO -> ETERNAL continues one file (spec 6.4)."""
    isin = "INE758T01015"
    with store.HistoryWriter(flush_every_days=1) as w:
        w.add_day(make_history([100, 101], isin=isin, symbol="ZOMATO"))
    assert (temp_store / "ZOMATO.parquet").exists()

    renamed = make_history([100, 101, 102], isin=isin, symbol="ETERNAL").tail(1)
    with store.HistoryWriter(flush_every_days=1) as w:
        w.add_day(renamed)

    assert not (temp_store / "ZOMATO.parquet").exists()
    assert (temp_store / "ETERNAL.parquet").exists()
    out = store.load_raw("ETERNAL")
    assert len(out) == 3                       # the pre-rename candles are still there
    assert store.read_index() == {isin: "ETERNAL"}


def test_series_change_eq_to_be_keeps_one_history(temp_store):
    isin = "INE000A01010"
    with store.HistoryWriter(flush_every_days=1) as w:
        w.add_day(make_history([100, 101], isin=isin, series="EQ"))
        w.add_day(make_history([100, 101, 102], isin=isin, series="BE").tail(1))
    out = store.load_raw("TESTCO")
    assert len(out) == 3
    assert list(out["series"]) == ["EQ", "EQ", "BE"]


def test_two_isins_sharing_a_symbol_do_not_overwrite_each_other(temp_store):
    """NSE reuses a symbol after a delisting; neither history may be lost."""
    with store.HistoryWriter(flush_every_days=1) as w:
        w.add_day(make_history([100, 101], isin="INE111A01011", symbol="DUPE"))
    with store.HistoryWriter(flush_every_days=1) as w:
        w.add_day(make_history([200, 201], isin="INE222B01022", symbol="DUPE"))

    files = sorted(p.name for p in temp_store.glob("DUPE*.parquet"))
    assert files == ["DUPE.parquet", "DUPE__B01022.parquet"]
    assert list(pd.read_parquet(temp_store / "DUPE.parquet")["close"]) == [100.0, 101.0]
    assert list(pd.read_parquet(temp_store / "DUPE__B01022.parquet")["close"]) == [200.0, 201.0]


def test_buffer_flushes_only_after_the_batch_size(temp_store):
    days = make_history([100, 101, 102, 103])
    w = store.HistoryWriter(flush_every_days=3)
    with w:
        for i in range(3):
            w.add_day(days.iloc[[i]])
            if i < 2:
                assert not list(temp_store.glob("*.parquet"))  # still buffered
        assert (temp_store / "TESTCO.parquet").exists()        # flushed at 3


def test_safe_name_keeps_real_nse_symbols():
    assert store.safe_name("M&M") == "M&M"
    assert store.safe_name("BAJAJ-AUTO") == "BAJAJ-AUTO"
    assert store.safe_name("A/B") == "A_B"
    assert store.safe_name("  ") == "UNKNOWN"


def test_all_symbols_skips_the_index_file(temp_store):
    with store.HistoryWriter(flush_every_days=1) as w:
        w.add_day(make_history([100]))
    assert store.all_symbols() == ["TESTCO"]


def test_empty_day_is_ignored(temp_store):
    with store.HistoryWriter(flush_every_days=1) as w:
        w.add_day(pd.DataFrame())
        w.add_day(None)
    assert w.rows_written == 0


def test_load_missing_symbol_returns_empty(temp_store):
    out = store.load_raw("NOSUCHCO")
    assert out.empty
    assert list(out.columns) == store.DAILY_COLUMNS


def test_same_security_recognises_a_reissued_isin():
    """Only the last three characters change when NSE re-issues after a split."""
    assert store.same_security("INE570A01014", "INE570A01022")   # IONEXCHANG, real case
    assert store.same_security("INE200M01013", "INE200M01021")   # VBL, real case
    assert not store.same_security("INE111A01011", "INE222B01022")
    assert not store.same_security("", "INE222B01022")


def test_reissued_isin_keeps_one_continuous_history(temp_store):
    """A face-value split changes the ISIN but not the symbol (208 cases in 3.5 years).

    Splitting those into two files would hide the split from adjust.py, so the series
    would never be adjusted. They must share one history.
    """
    from datetime import date as _date

    before = make_history([100, 100], isin="INE570A01014", symbol="IONEXCHANG",
                          start=_date(2025, 1, 1))
    after = make_history([20, 21], prev_closes=[20, 20], isin="INE570A01022",
                         symbol="IONEXCHANG", start=_date(2025, 1, 3))
    with store.HistoryWriter(flush_every_days=1) as w:
        w.add_day(before)
        w.add_day(after)

    assert sorted(p.name for p in temp_store.glob("*.parquet")) == ["IONEXCHANG.parquet"]
    out = store.load_raw("IONEXCHANG")
    assert len(out) == 4
    assert set(out["isin"]) == {"INE570A01014", "INE570A01022"}
    assert out["date"].is_monotonic_increasing

    # and the split's ex-date now sits inside one history, so it can be adjusted
    from scanner import adjust

    actions = pd.DataFrame(
        [{"isin": "INE570A01014", "symbol": "IONEXCHANG", "series": "EQ",
          "ex_date": after["date"].iloc[0],
          "subject": "Face Value Split (Sub-Division) - From Rs 10/- To Rs 2/-",
          "is_capital_action": True}]
    )
    factors = adjust.build_factors(actions)
    assert len(factors) == 1
    assert float(factors["factor"].iloc[0]) == pytest.approx(0.2)
    assert bool(factors["confirmed"].iloc[0])             # prices moved 20/100, as stated
    assert adjust.apply_factors(out, factors)["close"].iloc[0] == pytest.approx(20.0)

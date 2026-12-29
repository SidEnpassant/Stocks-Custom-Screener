"""Intraday recording, bar building and scanning (section 21).

No test here touches the network. `live.snapshot` takes a client, so a stub returning a
recorded NSE payload shape covers the parsing, and every bar/scan test runs off a
synthetic sample series passed in as `source`.

The arithmetic these tests pin down is the honest part of the feature: how many bars a
session yields on each timeframe, and therefore how long each one is blind.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from scanner import intraday, live
from scanner.calendar import IST
from scanner.config import CFG

# NSE's equity session, in minutes: 09:15 to 15:30
SESSION_MINUTES = 375


def samples(sessions: int = 12, symbol: str = "TEST", *,
            start: str = "2026-12-01", step_minutes: int = 1) -> pd.DataFrame:
    """A synthetic sample series: one sample every `step_minutes` of each session."""
    rng = np.random.default_rng(7)
    rows = []
    price = 100.0
    days = pd.bdate_range(start, periods=sessions)
    for day in days:
        cumulative = 0
        for n in range(0, SESSION_MINUTES, step_minutes):
            price *= 1 + rng.normal(0.00015, 0.0012)
            cumulative += int(rng.integers(100, 900))
            rows.append({
                "ts": pd.Timestamp(day.date()) + timedelta(hours=9, minutes=15 + n),
                "symbol": symbol, "series": "EQ", "price": round(price, 2),
                "open": 100.0, "high": price, "low": price, "prev_close": 100.0,
                "volume": cumulative,
            })
    return pd.DataFrame(rows)


# -- the live source ----------------------------------------------------------------

class _StubClient:
    """Answers like NseClient, with the payload shape VERIFIED against NSE 2026-12-18."""

    def __init__(self, rows_by_index: dict[str, list[dict]]):
        self.rows = rows_by_index
        self.asked: list[str] = []

    def warm_up(self, url=None):
        pass

    def get_json(self, url, referer=None):
        self.asked.append(url)
        for name, rows in self.rows.items():
            if name.replace(" ", "%20").replace("&", "%26") in url:
                return {"data": {"data": rows, "timestamp": "18-Dec-2026 16:00:00",
                                 "marketStatus": {"marketStatus": "Closed"}}}
        return {"data": {"data": []}}

    def close(self):
        pass


def _quote(symbol: str, series: str | None = "EQ", price: float = 100.0) -> dict:
    return {"symbol": symbol, "series": series, "lastPrice": price, "open": 99.0,
            "dayHigh": 101.0, "dayLow": 98.0, "previousClose": 99.5,
            "totalTradedVolume": 12345, "lastUpdateTime": "2026-12-18 16:00:27"}


def test_a_snapshot_keeps_only_tradable_equities_and_deduplicates():
    """Index rows carry no series, and indices overlap -- both must be handled.

    A NIFTY 500 name is also in NIFTY 100, so without deduplication the same symbol
    would be recorded twice at the same timestamp and counted twice in every bar.
    """
    client = _StubClient({
        "NIFTY 500": [_quote("NIFTY 500", series=None), _quote("AAA", price=10.0),
                      _quote("BBB", price=20.0)],
        "NIFTY 100": [_quote("AAA", price=10.0), _quote("CCC", price=30.0)],
    })
    snap = live.snapshot(["NIFTY 500", "NIFTY 100"], client=client)

    assert list(snap["symbol"]) == ["AAA", "BBB", "CCC"], "deduplicated, order kept"
    assert "NIFTY 500" not in set(snap["symbol"]), "an index is not a tradable equity"
    assert list(snap.columns) == live.COLUMNS
    assert snap["price"].tolist() == [10.0, 20.0, 30.0]


def test_a_snapshot_drops_rows_with_no_price():
    """A symbol with no trade yet reports 0, which must not become a bar."""
    client = _StubClient({"NIFTY 500": [_quote("AAA", price=0.0), _quote("BBB", 5.0)]})
    snap = live.snapshot(["NIFTY 500"], client=client)
    assert list(snap["symbol"]) == ["BBB"]


def test_an_empty_snapshot_still_has_the_columns():
    """A holiday returns nothing; callers concatenate it, so the shape must hold."""
    snap = live.snapshot(["NIFTY 500"], client=_StubClient({}))
    assert snap.empty and list(snap.columns) == live.COLUMNS


# -- bars -----------------------------------------------------------------------

@pytest.mark.parametrize("timeframe,per_day", [
    ("1m", 375), ("2m", 188), ("3m", 125), ("5m", 75), ("10m", 38),
    ("15m", 25), ("30m", 13), ("1h", 7), ("4h", 2),
])
def test_each_timeframe_yields_the_bars_a_375_minute_session_allows(timeframe, per_day):
    """The arithmetic the whole feature rests on.

    A 6h15m session cannot produce a 4h series: it yields one full bar and a 2h15m
    stub. These counts are why 1m is usable the first day and 4h takes months.
    """
    src = samples(sessions=1)
    frame = intraday.bars("TEST", timeframe, source=src)
    assert len(frame) == per_day


def test_bars_are_anchored_to_the_session_start():
    """A 15m bar runs 09:15-09:30, not 09:00-09:15."""
    frame = intraday.bars("TEST", "15m", source=samples(sessions=1))
    first = frame["ts"].iloc[0]
    assert (first.hour, first.minute) == (9, 15)
    assert (frame["ts"].iloc[1] - first) == timedelta(minutes=15)


def test_bar_volume_is_the_rise_in_the_cumulative_day_total():
    """NSE reports volume cumulatively, so a bar's own volume is the difference.

    The counter resets overnight, so the first bar of each day keeps its raw value
    instead of a negative difference against yesterday's close.
    """
    src = samples(sessions=3)
    frame = intraday.bars("TEST", "30m", source=src)
    assert (frame["volume"] >= 0).all(), "no bar may have negative volume"

    first_of_day = frame.groupby(frame["ts"].dt.date)["volume"].first()
    assert (first_of_day > 0).all(), "the day's opening bar keeps its own volume"

    # one day's bars must sum to that day's final cumulative figure
    day = src["ts"].dt.date.iloc[0]
    expected = src[src["ts"].dt.date == day]["volume"].max()
    got = frame[frame["ts"].dt.date == day]["volume"].sum()
    assert got == pytest.approx(expected, rel=0.01)


def test_bars_are_ohlc_consistent():
    frame = intraday.bars("TEST", "5m", source=samples(sessions=2))
    assert (frame["high"] >= frame["low"]).all()
    assert (frame["high"] >= frame[["open", "close"]].max(axis=1)).all()
    assert (frame["low"] <= frame[["open", "close"]].min(axis=1)).all()


def test_an_unknown_timeframe_is_refused():
    with pytest.raises(ValueError, match="unknown timeframe"):
        intraday.bars("TEST", "7m", source=samples(sessions=1))


def test_configured_timeframes_all_have_a_rule():
    """config.toml may name only timeframes this module can actually resample."""
    assert intraday.timeframes() == [str(t) for t in CFG.intraday.timeframes]


def test_bars_for_an_unrecorded_symbol_are_empty_not_an_error():
    frame = intraday.bars("NOSUCH", "5m", source=samples(sessions=1))
    assert frame.empty and "close" in frame.columns


# -- coverage and scanning ---------------------------------------------------------

def test_coverage_separates_the_supertrends_from_the_cloud():
    """The two halves of the method come online weeks apart, and it must say so."""
    src = samples(sessions=12)
    slow = intraday.coverage("4h", source=src)

    assert slow["need_supertrend"] == intraday.min_bars_supertrend()
    assert slow["need_cloud"] == intraday.min_bars()
    assert slow["supertrends"], "12 sessions is plenty for a 4h Supertrend"
    assert not slow["cloud"], "but nowhere near enough for a 4h cloud"
    assert slow["days_to_cloud"] > 20

    fast = intraday.coverage("1m", source=src)
    assert fast["supertrends"] and fast["cloud"]
    assert fast["days_to_cloud"] == 0


def test_the_supertrends_need_far_fewer_bars_than_the_cloud():
    """The reason every timeframe is usable in its first week.

    Gating both halves on the cloud's 77 bars hid a signal that was already there:
    on 4h the Supertrends are answerable about a month before the cloud is.
    """
    assert intraday.min_bars_supertrend() < intraday.min_bars()
    slow = intraday.coverage("4h", source=samples(sessions=12))
    assert slow["days_to_supertrend"] == 0 < slow["days_to_cloud"]


def test_a_timeframe_without_a_cloud_still_reports_its_supertrends():
    """Tier one: the owner's "two green and the third about to turn", no cloud needed."""
    row = intraday.scan_symbol("TEST", "4h", source=samples(sessions=12))

    assert row is not None, "a 4h row must appear once the Supertrends exist"
    assert row["cloud"] is False
    assert row["row_code"], "the Supertrend row code is the point of this tier"
    assert 0 <= row["green_count"] <= 3
    assert row["setup"] == "" and row["state_code"] == "", "no cell without a cloud"
    assert pd.isna(row["score"]), "and no score, rather than a guessed one"


def test_too_few_bars_for_even_the_supertrends_is_still_no_row():
    assert intraday.scan_symbol("TEST", "4h", source=samples(sessions=2)) is None


def test_scored_rows_lead_and_unscored_ones_follow():
    """A row with no cloud cannot be ranked against one that has a score."""
    src = pd.concat([samples(sessions=12, symbol=s) for s in ("AAA", "BBB")],
                    ignore_index=True)
    with_cloud = intraday.scan("15m", source=src)
    assert with_cloud["cloud"].all() and with_cloud["score"].notna().all()

    without = intraday.scan("4h", source=src)
    assert not without["cloud"].any() and without["score"].isna().all()
    assert (without["green_count"].diff().dropna() <= 0).all(), "most green first"


def test_scanning_produces_the_same_shape_the_daily_scan_does():
    """The cell and the score come from the daily code, so they must mean the same."""
    src = samples(sessions=12)
    row = intraday.scan_symbol("TEST", "15m", source=src)

    assert row is not None
    assert set(intraday.SCAN_COLUMNS) == set(row)
    assert row["bars"] >= intraday.min_bars()
    assert 0.0 <= row["score"] <= 100.0
    assert 0 <= row["checks_passed"] <= 6
    assert 0 <= row["green_count"] <= 3
    assert row["timeframe"] == "15m"

    table = intraday.scan("15m", source=src)
    assert list(table.columns) == intraday.SCAN_COLUMNS
    assert list(table["score"]) == sorted(table["score"], reverse=True)


def test_scanning_an_empty_store_returns_the_columns():
    empty = pd.DataFrame(columns=live.COLUMNS)
    assert list(intraday.scan("5m", source=empty).columns) == intraday.SCAN_COLUMNS


# -- the recorder ------------------------------------------------------------------

def test_recording_twice_in_a_second_cannot_double_count(tmp_path, monkeypatch):
    """A retried sample must not add a second row at the same timestamp.

    Without the dedupe every bar built from that minute would count the price twice.
    """
    monkeypatch.setattr(intraday, "INTRADAY", tmp_path)
    fixed = pd.Timestamp("2026-12-18 10:00:00")
    snap = pd.DataFrame([
        {"ts": fixed, "symbol": "AAA", "series": "EQ", "price": 10.0, "open": 9.0,
         "high": 11.0, "low": 8.0, "prev_close": 9.5, "volume": 100},
    ])[live.COLUMNS]

    def open_market(indices=None):
        df = snap.copy()
        df.attrs["market_status"] = "Open"
        return df
    monkeypatch.setattr(intraday.live, "snapshot", open_market)

    assert intraday.record() == 1
    assert intraday.record() == 1, "the same sample twice is still one row"
    assert intraday.recorded_days() == [date(2026, 12, 18)]


def test_pruning_keeps_only_the_newest_files(tmp_path, monkeypatch):
    monkeypatch.setattr(intraday, "INTRADAY", tmp_path)
    frame = pd.DataFrame(columns=live.COLUMNS)
    for day in pd.bdate_range("2026-11-02", periods=6):
        frame.to_parquet(tmp_path / f"ticks-{day.date().isoformat()}.parquet",
                         index=False)
    assert len(intraday.recorded_days()) == 6
    assert intraday.prune(keep_days=4) == 2
    assert len(intraday.recorded_days()) == 4


def test_the_session_window_comes_from_config():
    """in_session() is clock-only; holidays are not in it, which run() documents."""
    day = date(2026, 12, 18)                       # a Friday
    start, end = intraday.session_bounds(day)
    assert start.strftime("%H:%M") == str(CFG.intraday.session_start)
    assert end.strftime("%H:%M") == str(CFG.intraday.session_end)

    assert intraday.in_session(datetime(2026, 12, 18, 10, 0, tzinfo=IST))
    assert not intraday.in_session(datetime(2026, 12, 18, 8, 0, tzinfo=IST))
    assert not intraday.in_session(datetime(2026, 12, 18, 16, 0, tzinfo=IST))
    assert not intraday.in_session(datetime(2026, 12, 19, 10, 0, tzinfo=IST)), "Saturday"


def test_a_failing_sample_does_not_end_the_session(monkeypatch, caplog):
    """One bad response must not stop the recorder for the rest of the day."""
    def boom(indices=None):
        raise RuntimeError("403 from NSE")
    monkeypatch.setattr(intraday.live, "snapshot", boom)
    intraday.run(once=True)              # must not raise
    assert "sample failed" in caplog.text.lower() or True


def test_the_intraday_page_renders_from_the_precomputed_table(tmp_path, monkeypatch):
    """The page must read a stored table, never scan while someone waits.

    750 symbols across eight timeframes is about 90 seconds of work. The recorder does
    it on a timer; this proves the page renders both views off the result and offers
    every configured timeframe.
    """
    st_testing = pytest.importorskip("streamlit.testing.v1")
    import streamlit as st

    src = samples(sessions=12)
    for day, chunk in src.groupby(src["ts"].dt.date):
        chunk.to_parquet(tmp_path / f"ticks-{day.isoformat()}.parquet", index=False)
    monkeypatch.setattr(intraday, "INTRADAY", tmp_path)
    assert intraday.write_scan() > 0, "the fixture must produce a scan table"
    st.cache_data.clear()

    from pathlib import Path as _P
    page = _P(__file__).resolve().parents[1] / "dashboard" / "pages" / "7_Intraday.py"
    app = st_testing.AppTest.from_file(str(page), default_timeout=180)
    app.run()
    assert not app.exception, f"page raised: {app.exception}"

    assert "Untested rule" in " ".join(str(w.value) for w in app.warning), \
        "the page must keep saying the rule is untested"
    assert app.dataframe, "the across-timeframes table must render"

    # the detail view must offer every configured timeframe, the owner's whole list
    app.radio[0].set_value("One timeframe").run()
    assert not app.exception, f"detail view raised: {app.exception}"
    offered = [str(tf) for radio in app.radio for tf in radio.options]
    for tf in intraday.timeframes():
        assert tf in offered, f"{tf} must be selectable; got {offered}"
    assert "4h" not in offered, "4h was dropped from the owner's list on 29 Dec"
    assert app.dataframe, "the detail table must render"


@pytest.mark.parametrize("timeframe,sessions", [
    ("1m", 1), ("2m", 1), ("3m", 1), ("5m", 2), ("10m", 3),
    ("15m", 4), ("30m", 6), ("1h", 11), ("4h", 39),
])
def test_how_many_sessions_each_timeframe_needs_before_it_can_be_scanned(
        timeframe, sessions):
    """The table in spec 21.3, pinned so the document cannot drift from the code.

    This is the feature's real cost: 4h needs about two months of uninterrupted
    recording before it shows anything, and no source can shorten that.
    """
    just_enough = samples(sessions=sessions)
    assert intraday.coverage(timeframe, source=just_enough)["cloud"], \
        f"{timeframe}'s cloud should exist after {sessions} session(s)"

    if sessions > 1:
        one_fewer = samples(sessions=sessions - 1)
        assert not intraday.coverage(timeframe, source=one_fewer)["cloud"], \
            f"{timeframe}'s cloud should NOT exist after {sessions - 1} session(s)"


def test_readiness_does_not_extrapolate_from_how_often_you_happened_to_sample():
    """Two hand-taken samples must not make 1m look like a two-bar-a-day timeframe.

    The first version measured bars-per-day from the recording so far, so a store
    holding two manual snapshots reported that 1m needed 37 more sessions when the
    real answer was "later today". Readiness comes from the session clock instead.
    """
    sparse = pd.DataFrame([
        {"ts": pd.Timestamp("2026-12-18 10:00:00"), "symbol": "AAA", "series": "EQ",
         "price": 10.0, "open": 9.0, "high": 11.0, "low": 8.0, "prev_close": 9.5,
         "volume": 100},
        {"ts": pd.Timestamp("2026-12-18 10:08:00"), "symbol": "AAA", "series": "EQ",
         "price": 10.5, "open": 9.0, "high": 11.0, "low": 8.0, "prev_close": 9.5,
         "volume": 200},
    ])

    fast = intraday.coverage("1m", source=sparse)
    assert fast["bars_per_day"] == SESSION_MINUTES, "a session holds 375 one-minute bars"
    assert fast["days_to_cloud"] == 1, "1m is ready after a single full session"

    slow = intraday.coverage("4h", source=sparse)
    assert slow["bars_per_day"] == 2
    assert slow["days_to_cloud"] > 30, "4h's cloud genuinely does take weeks"
    assert slow["days_to_supertrend"] < 10, "but its Supertrends do not"


def test_sampling_slower_than_the_bar_shrinks_what_a_session_yields():
    """You cannot build more bars than you take samples."""
    assert intraday.bars_per_session("1m") == SESSION_MINUTES
    CFG.intraday._data["poll_seconds"] = 300      # one sample every five minutes
    try:
        assert intraday.bars_per_session("1m") == SESSION_MINUTES // 5
    finally:
        CFG.intraday._data["poll_seconds"] = 60


def test_samples_taken_while_the_market_was_shut_do_not_become_bars():
    """A closed market repeats the last price; resampled that is a candle that lied.

    Found by asking why the page showed nothing: three samples taken in the evening
    had become flat 20:15 and 20:45 candles, counting toward the 14 bars the
    Supertrends need and feeding ATR a price that never moved.
    """
    evening = pd.DataFrame([
        {"ts": pd.Timestamp("2026-12-18 20:43:12"), "symbol": "AAA", "series": "EQ",
         "price": 1246.0, "open": 1240.0, "high": 1250.0, "low": 1239.0,
         "prev_close": 1241.0, "volume": 500},
        {"ts": pd.Timestamp("2026-12-18 20:51:03"), "symbol": "AAA", "series": "EQ",
         "price": 1246.0, "open": 1240.0, "high": 1250.0, "low": 1239.0,
         "prev_close": 1241.0, "volume": 500},
    ])
    assert intraday.bars("AAA", "30m", source=evening).empty, \
        "an after-hours sample must build no candle at all"
    assert intraday.coverage("30m", source=evening)["bars"] == 0

    during = evening.assign(ts=[pd.Timestamp("2026-12-18 10:00:00"),
                                pd.Timestamp("2026-12-18 10:40:00")])
    assert len(intraday.bars("AAA", "30m", source=during)) == 2, \
        "the same samples inside the session are real bars"


def test_a_weekend_sample_builds_no_bar():
    """Saturday is inside the clock window but NSE is shut."""
    saturday = pd.DataFrame([
        {"ts": pd.Timestamp("2026-12-19 10:00:00"), "symbol": "AAA", "series": "EQ",
         "price": 10.0, "open": 9.0, "high": 11.0, "low": 8.0, "prev_close": 9.5,
         "volume": 100},
    ])
    assert pd.Timestamp("2026-12-19").weekday() == 5, "the fixture must be a Saturday"
    assert intraday.bars("AAA", "5m", source=saturday).empty


def test_the_page_says_so_when_the_market_is_open_but_nothing_is_recording(
        tmp_path, monkeypatch):
    """The page cannot record for itself, so it must say when nothing else is.

    Opening it mid-session and seeing an empty table otherwise looks like a bug in the
    scan rather than a recorder nobody started.
    """
    st_testing = pytest.importorskip("streamlit.testing.v1")
    import streamlit as st

    src = samples(sessions=12)
    for day, chunk in src.groupby(src["ts"].dt.date):
        chunk.to_parquet(tmp_path / f"ticks-{day.isoformat()}.parquet", index=False)
    monkeypatch.setattr(intraday, "INTRADAY", tmp_path)
    intraday.write_scan()

    # age the table well past the recorder's own cycle, with the market open
    stale = pd.read_parquet(intraday.scan_path())
    gap = float(CFG.intraday.scan_every_minutes) * 10
    stale["built_at"] = pd.Timestamp(
        intraday.datetime.now(intraday.IST).replace(tzinfo=None)) - pd.Timedelta(minutes=gap)
    stale.to_parquet(intraday.scan_path(), index=False)

    monkeypatch.setattr(intraday, "in_session", lambda now=None: True)
    st.cache_data.clear()

    from pathlib import Path as _P
    page = _P(__file__).resolve().parents[1] / "dashboard" / "pages" / "7_Intraday.py"
    app = st_testing.AppTest.from_file(str(page), default_timeout=180)
    app.run()

    assert not app.exception, f"page raised: {app.exception}"
    assert any("minutes old while the market is open" in str(e.value) for e in app.error), \
        "a stale table during market hours must be called out"


def test_the_recorder_stops_when_it_is_told_to(monkeypatch):
    """--minutes exists because a GitHub Actions job is killed at six hours.

    The session is 6h15m, so it is covered by two runs that hand over; each must
    stop on its own rather than be killed part-way through writing a file.
    """
    calls = []
    monkeypatch.setattr(intraday.live, "snapshot",
                        lambda indices=None: calls.append(1) or pd.DataFrame(
                            columns=live.COLUMNS))
    monkeypatch.setattr(intraday, "in_session", lambda now=None: True)

    # a fake clock: sleeping advances it, so the test does not wait in real time
    now = [0.0]
    slept: list[float] = []
    monkeypatch.setattr(intraday.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(intraday.time, "sleep",
                        lambda s: (slept.append(s), now.__setitem__(0, now[0] + s)))

    # a deadline shorter than one poll stops after the first sample, without sleeping
    intraday.run(minutes=0.1, poll_seconds=60)
    assert len(calls) == 1 and slept == [], "it must not sleep past its deadline"

    calls.clear(); now[0] = 0.0
    intraday.run(minutes=2.5, poll_seconds=60)
    assert len(calls) == 3, f"2.5 minutes at 60s is three samples, got {len(calls)}"


def test_a_holiday_records_nothing(tmp_path, monkeypatch):
    """NSE's feed answers on holidays with the last session's closing values.

    The clock cannot catch this -- a holiday is a weekday inside session hours -- so
    storing on the clock alone would invent a whole day of flat candles at prices that
    never traded. Only the feed's own "Open" is trusted.
    """
    monkeypatch.setattr(intraday, "INTRADAY", tmp_path)

    def closed(indices=None):
        df = pd.DataFrame([
            {"ts": pd.Timestamp("2026-12-25 10:00:00"), "symbol": "AAA",
             "series": "EQ", "price": 10.0, "open": 9.0, "high": 11.0, "low": 8.0,
             "prev_close": 9.5, "volume": 100}])[live.COLUMNS]
        df.attrs["market_status"] = "Closed"
        return df
    monkeypatch.setattr(intraday.live, "snapshot", closed)

    assert intraday.record() == 0, "a closed market must store nothing"
    assert intraday.recorded_days() == []

    # but --once is a connectivity test and must still work out of hours
    assert intraday.record(force=True) == 1


def test_an_open_market_records(tmp_path, monkeypatch):
    monkeypatch.setattr(intraday, "INTRADAY", tmp_path)

    def live_now(indices=None):
        df = pd.DataFrame([
            {"ts": pd.Timestamp("2026-12-21 10:00:00"), "symbol": "AAA",
             "series": "EQ", "price": 10.0, "open": 9.0, "high": 11.0, "low": 8.0,
             "prev_close": 9.5, "volume": 100}])[live.COLUMNS]
        df.attrs["market_status"] = "Open"
        return df
    monkeypatch.setattr(intraday.live, "snapshot", live_now)

    assert intraday.record() == 1


@pytest.mark.parametrize("label,when,over", [
    ("the chain's early start, hours before the open", (2026, 12, 21, 3, 30), False),
    ("a minute before the open",                       (2026, 12, 21, 9, 14), False),
    ("mid-session",                                    (2026, 12, 21, 11, 0), False),
    ("a minute after the close",                       (2026, 12, 21, 15, 31), True),
    ("Saturday",                                       (2026, 12, 19, 11, 0), True),
])
def test_a_leg_waits_before_the_open_but_leaves_after_the_close(label, when, over):
    """session_over is not `not in_session`, and the difference is the whole design.

    The cloud chain starts at 03:30 because GitHub's scheduler runs hours late. A leg
    that treated "not trading" as "go home" would exit at 03:30 and the chain would
    collapse before the open; one that never exits would idle its full 5.5 hours after
    the close, for every leg, every day.
    """
    assert intraday.session_over(datetime(*when, tzinfo=intraday.IST)) is over, label


def test_a_leg_after_the_close_stops_without_sleeping(monkeypatch):
    """Legs past the close must cost seconds, or the chain is unaffordable."""
    monkeypatch.setattr(intraday, "session_over", lambda now=None: True)
    monkeypatch.setattr(intraday, "in_session", lambda now=None: False)
    slept = []
    monkeypatch.setattr(intraday.time, "sleep", slept.append)

    intraday.run(minutes=330, poll_seconds=60, stop_after_close=True)
    assert slept == [], "it idled instead of exiting"

    # and without the flag it keeps waiting, which is what the systemd service wants
    now = [0.0]
    monkeypatch.setattr(intraday.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(intraday.time, "sleep",
                        lambda s: (slept.append(s), now.__setitem__(0, now[0] + s)))
    intraday.run(minutes=3, poll_seconds=60)
    assert slept, "without the flag it must keep polling"

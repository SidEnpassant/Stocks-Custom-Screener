"""Trading calendar (spec 6.7).

The point of these tests is the verified fact that NSE traded on Sunday 08-Nov-2026, so
"weekdays minus holidays" is not the rule and weekend dates must still be tried.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from scanner.calendar import (IST, TradingCalendar, backfill_start, latest_possible_session)


def test_candidates_include_weekends():
    """A weekend date must be offered, or the Sunday Muhurat session is missed."""
    cal = TradingCalendar()
    days = cal.candidates(date(2026, 11, 6), date(2026, 11, 9))
    assert date(2026, 11, 7) in days  # Saturday
    assert date(2026, 11, 8) in days  # Sunday -- the Muhurat session
    assert len(days) == 4


def test_star_marked_holiday_is_not_a_closure():
    cal = TradingCalendar(closures={date(2026, 12, 25)}, special={date(2026, 11, 8)})
    assert cal.is_known_closure(date(2026, 12, 25))
    assert not cal.is_known_closure(date(2026, 11, 8))
    assert date(2026, 11, 8) in cal.candidates(date(2026, 11, 8), date(2026, 11, 8))
    assert date(2026, 12, 25) not in cal.candidates(date(2026, 12, 24), date(2026, 12, 26))


def test_a_special_session_still_wins_if_listed_as_both():
    cal = TradingCalendar(closures={date(2026, 11, 8)}, special={date(2026, 11, 8)})
    assert not cal.is_known_closure(date(2026, 11, 8))


def test_known_results_are_not_offered_again():
    cal = TradingCalendar(sessions={date(2026, 12, 8)}, no_session={date(2026, 12, 6)})
    days = cal.candidates(date(2026, 12, 6), date(2026, 12, 9))
    assert days == [date(2026, 12, 7), date(2026, 12, 9)]


def test_no_session_is_not_cached_for_an_unsettled_date():
    """Today's missing file may just be unpublished, so it stays re-checkable."""
    cal = TradingCalendar()
    today = date(2026, 12, 9)
    cal.record_no_session(today, today=today)
    cal.record_no_session(today - timedelta(days=1), today=today)
    assert cal.no_session == set()

    cal.record_no_session(today - timedelta(days=3), today=today)
    assert cal.no_session == {date(2026, 12, 6)}


def test_recording_a_session_clears_a_wrong_negative():
    cal = TradingCalendar(no_session={date(2026, 11, 8)})
    cal.record_session(date(2026, 11, 8))
    assert cal.sessions == {date(2026, 11, 8)}
    assert cal.no_session == set()


def test_save_and_load_round_trip(tmp_path):
    path = tmp_path / "trading_days.json"
    cal = TradingCalendar(sessions={date(2026, 11, 8), date(2026, 12, 9)},
                          no_session={date(2026, 12, 6)})
    cal.save(path)
    again = TradingCalendar.load(path)
    assert again.sessions == cal.sessions
    assert again.no_session == cal.no_session


def test_latest_possible_session_waits_for_the_evening_publish():
    before = datetime(2026, 12, 9, 17, 0, tzinfo=IST)
    after = datetime(2026, 12, 9, 19, 30, tzinfo=IST)
    assert latest_possible_session(before) == date(2026, 12, 8)
    assert latest_possible_session(after) == date(2026, 12, 9)


def test_missing_trading_days_from_a_stored_date():
    cal = TradingCalendar()
    now = datetime(2026, 12, 9, 19, 30, tzinfo=IST)
    days = cal.missing_trading_days(date(2026, 12, 6), now=now)
    assert days == [date(2026, 12, 7), date(2026, 12, 8), date(2026, 12, 9)]


def test_missing_trading_days_is_empty_when_up_to_date():
    cal = TradingCalendar()
    now = datetime(2026, 12, 9, 19, 30, tzinfo=IST)
    assert cal.missing_trading_days(date(2026, 12, 9), now=now) == []


def test_backfill_start_is_years_plus_months_back():
    assert backfill_start(date(2026, 12, 9)) == date(2023, 6, 9)
    # a month underflow must roll the year back, not produce month 0
    assert backfill_start(date(2026, 3, 31)) == date(2022, 9, 28)

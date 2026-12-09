"""NSE trading days (spec 6.7).

The important verified fact: **trading days are not "weekdays minus holidays"**. NSE
published a full bhavcopy for Sunday 08-Nov-2026 (the Muhurat session), and budget-day
Saturdays are sessions too. The holiday master marks these with a trailing '*' on the
description -- and it only covers the current calendar year, so it cannot be the source
of truth for the 2023-2025 backfill.

So the authority on whether a date traded is **whether a bhavcopy exists for it**. This
module keeps that answer in data/raw/lists/trading_days.json:

  sessions    dates NSE published a bhavcopy for  -> the real trading calendar
  no_session  dates confirmed to have none        -> negative cache, so a re-run is quiet

Because weekend sessions are real, candidate dates include weekends. The first backfill
therefore spends about 400 extra requests discovering that most weekends are closed; the
negative cache means it only ever pays that once, and no session can be missed by a
calendar rule that guessed wrong.
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .config import CFG, RAW_LISTS, TRADING_DAYS_PATH
from .sources import parse_holidays

log = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))

#: A bhavcopy for today only exists after NSE publishes it in the evening.
PUBLISH_HOUR_IST = 18

#: Do not cache "no session" for a date this recent: it may just be unpublished.
_UNSETTLED_DAYS = 2


def now_ist() -> datetime:
    return datetime.now(IST)


def today_ist() -> date:
    return now_ist().date()


def latest_possible_session(now: datetime | None = None) -> date:
    """The most recent date that could have a published bhavcopy."""
    now = now or now_ist()
    return now.date() if now.hour >= PUBLISH_HOUR_IST else now.date() - timedelta(days=1)


def _iso(days: set[date]) -> list[str]:
    return sorted(d.isoformat() for d in days)


class TradingCalendar:
    """The set of dates NSE actually traded, learned from the downloads."""

    def __init__(self, sessions: set[date] | None = None, no_session: set[date] | None = None,
                 closures: set[date] | None = None, special: set[date] | None = None) -> None:
        self.sessions: set[date] = set(sessions or ())
        self.no_session: set[date] = set(no_session or ())
        self.closures: set[date] = set(closures or ())
        self.special: set[date] = set(special or ())

    # -- persistence ------------------------------------------------------------

    @classmethod
    def load(cls, path: Path = TRADING_DAYS_PATH) -> TradingCalendar:
        sessions: set[date] = set()
        no_session: set[date] = set()
        if path.exists():
            blob = json.loads(path.read_text(encoding="utf-8"))
            sessions = {date.fromisoformat(d) for d in blob.get("sessions", [])}
            no_session = {date.fromisoformat(d) for d in blob.get("no_session", [])}

        closures: set[date] = set()
        special: set[date] = set()
        holiday_file = RAW_LISTS / "holiday_master_trading.json"
        if holiday_file.exists():
            try:
                closures, special = parse_holidays(holiday_file.read_bytes())
            except Exception as e:
                log.warning("could not read the holiday master: %s", e)
        else:
            log.info("no holiday master on disk yet; relying on which bhavcopies exist")
        return cls(sessions, no_session, closures, special)

    def save(self, path: Path = TRADING_DAYS_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "note": "sessions = dates NSE published a bhavcopy for. Derived, not guessed.",
                    "sessions": _iso(self.sessions),
                    "no_session": _iso(self.no_session),
                },
                indent=1,
            ),
            encoding="utf-8",
        )

    # -- learning ---------------------------------------------------------------

    def record_session(self, day: date) -> None:
        self.sessions.add(day)
        self.no_session.discard(day)

    def record_no_session(self, day: date, *, today: date | None = None) -> None:
        """Remember that a date has no bhavcopy -- but only once it is settled.

        Today's and yesterday's missing file may simply not be published yet, so those
        stay re-checkable (daily.py turns that into its exit-code-2 retry).
        """
        if day in self.sessions:
            return
        if (today or today_ist()) - day < timedelta(days=_UNSETTLED_DAYS):
            return
        self.no_session.add(day)

    # -- queries ----------------------------------------------------------------

    def is_known_closure(self, day: date) -> bool:
        """A holiday-master closure for a year the master actually covers."""
        if day in self.special:
            return False
        if day in self.closures:
            return True
        return False

    def candidates(self, start: date, end: date) -> list[date]:
        """Dates worth trying to download, oldest first.

        Includes weekends on purpose (see the module docstring). Skips what is already
        known either way, and skips holiday-master closures for covered years.
        """
        out: list[date] = []
        day = start
        while day <= end:
            if (day not in self.sessions
                    and day not in self.no_session
                    and not self.is_known_closure(day)):
                out.append(day)
            day += timedelta(days=1)
        return out

    def known_sessions(self, start: date | None = None, end: date | None = None) -> list[date]:
        days = sorted(self.sessions)
        if start:
            days = [d for d in days if d >= start]
        if end:
            days = [d for d in days if d <= end]
        return days

    def last_session(self) -> date | None:
        return max(self.sessions) if self.sessions else None

    def missing_trading_days(self, last_stored: date | None,
                             now: datetime | None = None) -> list[date]:
        """Dates to fetch to bring the store up to date (spec 6.7).

        Today is included only after NSE's publishing hour.
        """
        end = latest_possible_session(now)
        if last_stored is None:
            return self.candidates(backfill_start(end), end)
        if last_stored >= end:
            return []
        return self.candidates(last_stored + timedelta(days=1), end)


def backfill_start(end: date | None = None) -> date:
    """First date of the backfill window: years + extra_months back from `end`."""
    end = end or latest_possible_session()
    years = int(CFG.backfill.years)
    months = int(CFG.backfill.extra_months)
    year = end.year - years
    month = end.month - months
    while month <= 0:
        month += 12
        year -= 1
    day = min(end.day, 28)  # 28 keeps every month valid without a calendar lookup
    return date(year, month, day)

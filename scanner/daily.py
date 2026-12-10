"""Entry point: catch up on missing trading days, then (from phase 2) scan them.

    python -m scanner.daily --backfill        first run: 3 years + 6 months
    python -m scanner.daily                   catch up to the latest session
    python -m scanner.daily --date 2026-12-09 one date

Exit codes (spec 13 step 5): 0 done, 2 today's file is not published yet (the scheduler
retries), 1 something failed.

Resumable: a raw file already on disk is never downloaded again, and the trading
calendar caches both the dates that had a session and the dates that did not, so a
second run makes almost no requests.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from datetime import date, datetime, timedelta

import pandas as pd

from . import adjust, forward, sources, store, universe
from .calendar import TradingCalendar, backfill_start, latest_possible_session, today_ist
from .config import CFG, INDEX_HISTORY_PATH, LOCK_PATH, RAW_LISTS, ensure_dirs
from .nse_client import NotPublished, NseClient, setup_logging

log = logging.getLogger(__name__)


class Lock:
    """A simple lock file so the scheduler and the dashboard button cannot overlap."""

    def __init__(self, path=LOCK_PATH, stale_after: timedelta = timedelta(hours=6)) -> None:
        self.path = path
        self.stale_after = stale_after
        self.held = False

    def __enter__(self) -> Lock:
        ensure_dirs()
        if self.path.exists():
            age = datetime.now() - datetime.fromtimestamp(self.path.stat().st_mtime)
            if age < self.stale_after:
                raise RuntimeError(
                    f"another scan is running (lock {self.path} is {age} old). "
                    f"Delete the file if you are sure it is not."
                )
            log.warning("ignoring a stale lock file (%s old)", age)
        self.path.write_text(f"{os.getpid()} {datetime.now().isoformat()}", encoding="utf-8")
        self.held = True
        return self

    def __exit__(self, *exc: object) -> None:
        if self.held:
            self.path.unlink(missing_ok=True)


def _progress(done: int, total: int, label: str, started: float) -> None:
    """One-line progress on stderr. No dependency, works in a plain console."""
    width = 28
    filled = int(width * done / total) if total else width
    elapsed = time.monotonic() - started
    rate = done / elapsed if elapsed > 0 else 0
    eta = (total - done) / rate if rate > 0 else 0
    sys.stderr.write(
        f"\r  [{'#' * filled}{'.' * (width - filled)}] {done}/{total}  {label}  "
        f"eta {int(eta // 60)}m{int(eta % 60):02d}s   "
    )
    sys.stderr.flush()


def fetch_corporate_actions(client: NseClient, start: date, end: date) -> int:
    """Cache the corporate-action list in 6-month chunks (the API range is limited).

    Only used to confirm factors (spec 6.5), so a failure is logged and skipped.
    """
    saved = 0
    chunk_start = start
    while chunk_start <= end:
        chunk_end = min(chunk_start + timedelta(days=180), end)
        name = f"corporate_actions_{chunk_start.isoformat()}_{chunk_end.isoformat()}.json"
        try:
            client.download(
                sources.corporate_actions_url(chunk_start, chunk_end),
                RAW_LISTS / name,
                api=True,
                referer=CFG.nse.corporate_actions_warmup_url,
                refresh=False,
            )
            saved += 1
        except Exception as e:
            log.warning("corporate actions %s..%s unavailable: %s", chunk_start, chunk_end, e)
        chunk_start = chunk_end + timedelta(days=1)
    return saved


def load_days(client: NseClient, days: list[date], *, with_delivery: bool,
              with_index: bool, calendar: TradingCalendar) -> dict:
    """Download, parse and store a list of candidate dates. Returns a summary."""
    summary = {"sessions": 0, "no_session": 0, "rows": 0, "failed": [], "problems": [],
               "loaded_dates": []}
    if not days:
        return summary

    started = time.monotonic()
    flush_every = int(CFG.store.flush_every_days)
    today = today_ist()

    with store.HistoryWriter(flush_every_days=flush_every) as writer:
        for n, day in enumerate(days, start=1):
            _progress(n, len(days), day.isoformat(), started)
            try:
                frame = sources.fetch_bhavcopy(client, day, with_delivery=with_delivery)
            except Exception as e:
                log.error("%s failed: %s", day, e)
                summary["failed"].append(day.isoformat())
                continue

            if frame is None:
                calendar.record_no_session(day, today=today)
                summary["no_session"] += 1
                continue

            # Store exactly what the scan can use, via the universe's own filter: the
            # series whitelist plus the INF ETF rule. The bhavcopy also carries bonds and
            # debt (N*/GS/GB/TB), rights entitlements (RR), ETFs, and the block-deal
            # window (BL) -- and BL repeats an equity's ISIN on the same date at a
            # different price, which would otherwise overwrite that day's real close
            # (seen on PAYTM and BLACKBUCK, 2026-12-09). Changing [universe] series or
            # the ISIN prefix means re-running --backfill or --rebuild-store.
            frame = universe.filter_securities(frame)
            if frame.empty:
                log.warning("%s: no rows survived the universe filter", day)

            writer.add_day(frame)
            calendar.record_session(day)
            summary["sessions"] += 1
            summary["rows"] += len(frame)
            summary["loaded_dates"].append(day.isoformat())

            if with_index:
                try:
                    client.download(sources.index_close_url(day),
                                    sources.raw_dir(day) / f"ind_close_all_"
                                                           f"{day.strftime('%d%m%Y')}.csv")
                except NotPublished:
                    log.debug("no index file for %s", day)
                except Exception as e:
                    log.warning("index file for %s failed: %s", day, e)

            if n % 50 == 0:
                calendar.save()

        sys.stderr.write("\n")
        summary["problems"] = list(writer.problems)
        summary["written"] = writer.rows_written

    calendar.save()
    return summary


def rebuild_store() -> dict:
    """Re-parse every stored session from the raw files on disk. No network.

    Use after a parser or store fix: the raw files are the record, so nothing is
    re-downloaded (spec 6.2).
    """
    setup_logging()
    calendar = TradingCalendar.load()
    days = sorted(calendar.sessions)
    summary = {"sessions": 0, "no_session": 0, "rows": 0, "failed": [], "problems": []}
    if not days:
        log.error("no known sessions to rebuild from; run --backfill first")
        return summary

    log.info("rebuilding the store from %d raw session file(s)", len(days))
    started = time.monotonic()
    with store.HistoryWriter(flush_every_days=int(CFG.store.flush_every_days)) as writer:
        for n, day in enumerate(days, start=1):
            _progress(n, len(days), day.isoformat(), started)
            frame = sources.parse_local_bhavcopy(day)
            if frame is None:
                log.warning("%s: no raw file on disk; skipped", day)
                summary["failed"].append(day.isoformat())
                continue
            frame = universe.filter_securities(frame)
            writer.add_day(frame)
            summary["sessions"] += 1
            summary["rows"] += len(frame)
        sys.stderr.write("\n")
        summary["problems"] = list(writer.problems)

    factors = adjust.rebuild_factors()
    summary["factors"] = len(factors)
    summary["factors_confirmed"] = int(factors["confirmed"].sum()) if len(factors) else 0
    return summary


def backfill_index() -> dict:
    """Download the index close file for every stored session, then cache the history.

    One file per date is the only free route: NSE's historical-index API returns 503.
    Needed by the backtest for the Nifty comparison and the regime split (spec 14.3).
    """
    setup_logging()
    calendar = TradingCalendar.load()
    days = sorted(calendar.sessions)
    summary = {"sessions": 0, "no_session": 0, "rows": 0, "failed": [], "problems": []}
    if not days:
        log.error("no known sessions; run --backfill first")
        return summary

    started = time.monotonic()
    with NseClient() as client:
        for n, day in enumerate(days, start=1):
            _progress(n, len(days), day.isoformat(), started)
            try:
                client.download(sources.index_close_url(day),
                                sources.raw_dir(day) / sources.index_name(day))
                summary["sessions"] += 1
            except NotPublished:
                log.info("no index file for %s", day)
            except Exception as e:
                log.warning("index file for %s failed: %s", day, e)
                summary["failed"].append(day.isoformat())
        sys.stderr.write("\n")

    history = sources.build_index_history(days)
    if not history.empty:
        history.to_parquet(INDEX_HISTORY_PATH, index=False)
        log.info("cached %d index rows (%d indices) to %s",
                 len(history), history["index"].nunique(), INDEX_HISTORY_PATH.name)
    summary["rows"] = len(history)
    return summary


def scan_dates(days: list[date], *, progress: bool = True) -> dict:
    """Spec 13 step 4: classify each date, write its results file, refresh history.

    The universe is rebuilt per date from that date's own bhavcopy with stats truncated
    to it, so scanning a past date does not see a stock that had not listed yet.
    """
    from . import history, scan, universe

    summary = {"scanned": 0, "dates": [], "failed": [], "recorded": 0, "settled": 0}
    if not days:
        return summary

    lists = sources.read_lists()
    names = pd.concat(
        [f for f in (lists.get("equity_list"), lists.get("sme_equity_list"))
         if f is not None and not f.empty],
        ignore_index=True) if lists else pd.DataFrame()

    started = time.monotonic()
    for n, day in enumerate(sorted(days), start=1):
        if progress:
            _progress(n, len(days), f"scan {day}", started)
        frame = sources.parse_local_bhavcopy(day)
        if frame is None or frame.empty:
            log.warning("%s: no raw file to scan", day)
            summary["failed"].append(day.isoformat())
            continue
        try:
            stats = universe.history_stats(as_of=day)
            built = universe.build(universe.filter_securities(frame), names=names,
                                   stats=stats, day=day)
            result = scan.scan_date(day, built)
            scan.write_results(result)
            summary["recorded"] += forward.record(day)
            summary["scanned"] += 1
            summary["dates"].append(day.isoformat())
        except Exception as e:
            log.error("scan of %s failed: %r", day, e)
            summary["failed"].append(day.isoformat())
    if progress:
        sys.stderr.write("\n")

    if summary["scanned"]:
        history.rebuild()
        summary["settled"] = forward.fill_outcomes()
    return summary


def run(*, backfill: bool = False, only: date | None = None, with_delivery: bool | None = None,
        with_index: bool | None = None, refresh_lists: bool = True,
        no_scan: bool = False) -> tuple[int, dict]:
    """Do the whole catch-up. Returns (exit_code, summary)."""
    ensure_dirs()
    setup_logging()
    calendar = TradingCalendar.load()

    with NseClient() as client:
        if refresh_lists:
            log.info("refreshing the list, surveillance and holiday files")
            sources.refresh_lists(client)
            calendar = TradingCalendar.load()  # pick up a freshly downloaded holiday master

        end = latest_possible_session()
        if only is not None:
            days = [only]
            start = only
        elif backfill:
            start = backfill_start(end)
            days = calendar.candidates(start, end)
        else:
            start = store.last_stored_date()
            days = calendar.missing_trading_days(start)

        log.info("window %s .. %s: %d date(s) to try", start, end, len(days))
        if with_delivery is None:
            with_delivery = not backfill or bool(CFG.store.fetch_delivery_on_backfill)
        if with_index is None:
            with_index = not backfill or bool(CFG.store.fetch_index_on_backfill)

        summary = load_days(client, days, with_delivery=with_delivery,
                            with_index=with_index, calendar=calendar)

        if summary["sessions"]:
            log.info("rebuilding corporate-action factors")
            first = min(calendar.sessions) if calendar.sessions else end
            fetch_corporate_actions(client, first, end)
            factors = adjust.rebuild_factors()
            summary["factors"] = len(factors)
            summary["factors_confirmed"] = (int(factors["confirmed"].sum())
                                            if len(factors) else 0)

    # spec 13 step 4: classify every newly loaded date
    loaded = [date.fromisoformat(d) for d in summary.get("loaded_dates", [])]
    if loaded and not no_scan:
        summary.update(scan_dates(loaded))
    else:
        summary["scanned"] = 0

    today = today_ist()
    missing_today = (only is None and not backfill
                     and today not in calendar.sessions
                     and today == end
                     and summary["sessions"] == 0)
    return (2 if missing_today else 0), summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scanner.daily",
                                     description="Download and store NSE daily candles.")
    parser.add_argument("--backfill", action="store_true",
                        help="load the whole window from config ([backfill] years + extra_months)")
    parser.add_argument("--date", help="load one date only (YYYY-MM-DD)")
    parser.add_argument("--with-delivery", action="store_true",
                        help="also download the delivery-%% file for each date")
    parser.add_argument("--with-index", action="store_true",
                        help="also download the index close file for each date")
    parser.add_argument("--no-lists", action="store_true",
                        help="skip refreshing the equity/surveillance/holiday files")
    parser.add_argument("--no-scan", action="store_true",
                        help="download and store only; do not classify the new dates")
    parser.add_argument("--scan-dates", metavar="N", type=int,
                        help="re-scan the last N stored sessions (no network)")
    parser.add_argument("--index-backfill", action="store_true",
                        help="download the index close file for every stored session and "
                             "cache data/index_history.parquet (needed by the backtest)")
    parser.add_argument("--rebuild-store", action="store_true",
                        help="re-parse every stored session from the raw files on disk "
                             "(no network); use after a parser or store fix")
    args = parser.parse_args(argv)

    only = date.fromisoformat(args.date) if args.date else None
    try:
        with Lock():
            if args.scan_dates:
                setup_logging()
                sessions = sorted(TradingCalendar.load().sessions)
                code, summary = 0, scan_dates(sessions[-int(args.scan_dates):])
            elif args.index_backfill:
                code, summary = 0, backfill_index()
            elif args.rebuild_store:
                code, summary = 0, rebuild_store()
            else:
                code, summary = run(
                    backfill=args.backfill,
                    only=only,
                    with_delivery=True if args.with_delivery else None,
                    with_index=True if args.with_index else None,
                    refresh_lists=not args.no_lists,
                    no_scan=args.no_scan,
                )
    except RuntimeError as e:
        log.error("%s", e)
        return 1

    # each command fills a different subset of the summary, so read it defensively
    print(
        f"\nsessions loaded: {summary.get('sessions', 0)}"
        f"\nno session:      {summary.get('no_session', 0)}"
        f"\nrows parsed:     {summary.get('rows', 0):,}"
        f"\nfailed dates:    {len(summary.get('failed', []))}"
        f"\nfactors:         {summary.get('factors', 0)}"
        f" ({summary.get('factors_confirmed', 0)} confirmed)"
        f"\nintegrity notes: {len(summary.get('problems', []))}"
        f"\ndates scanned:   {summary.get('scanned', 0)}"
    )
    if summary.get("failed"):
        print(f"  retry these: {', '.join(summary['failed'][:10])}")
    if code == 2:
        print("today's bhavcopy is not published yet (exit 2); the scheduler will retry")
    return code


if __name__ == "__main__":
    raise SystemExit(main())

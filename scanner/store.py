"""History store: one Parquet file per security, named by its latest symbol (spec 6.4).

Keyed by ISIN, so a rename (ZOMATO -> ETERNAL, 09-Apr-2025) continues one history; the
file is renamed to follow the newest symbol and `_index.json` records isin -> filename.

Deviation from spec 6.4's "one file per ISIN": a company that splits its face value is
given a NEW ISIN by NSE while keeping its symbol (208 cases in the 3.5-year backfill).
Those share one file, so the file is per *security* and `isin` stays a column. Keeping
them apart would hide the split from `adjust.py` and leave the series unadjusted --
see `same_security()`.

Stored prices are **unadjusted**. Corporate-action adjustment is applied at read time by
`load(adjusted=True)` (spec 6.4/6.5), so a newly discovered action never requires
rewriting history.

Writes go through `HistoryWriter`, which buffers whole days and flushes them in batches.
That matters: touching 3,473 files once per trading day would mean millions of small
Parquet writes across an 870-day backfill.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date
from pathlib import Path

import pandas as pd

from .config import HISTORY
from .sources import DAILY_COLUMNS

log = logging.getLogger(__name__)

INDEX_PATH = HISTORY / "_index.json"
_UNSAFE = re.compile(r"[^A-Za-z0-9&_.-]")


def safe_name(symbol: str) -> str:
    """A symbol as a filename stem. NSE symbols contain '&' and '-', which are fine."""
    return _UNSAFE.sub("_", str(symbol).strip()) or "UNKNOWN"


def same_security(isin_a: str, isin_b: str) -> bool:
    """Whether two ISINs are the same company's same equity line.

    An Indian ISIN is 12 characters: `INE` + issuer code + security-type digits + a
    check digit, and only the **last three** change when a company re-issues its equity
    after a face-value split or consolidation (INE570A01014 -> INE570A01022 for
    IONEXCHANG). Across the 3.5-year backfill 208 symbols did exactly that, and all 208
    pairs agreed on the first nine characters.

    This matters a lot: treating a re-issue as a different security splits one company's
    history into two files, which hides the very split that caused it, so the price
    series never gets adjusted. A genuinely reused symbol has a different issuer code.
    """
    a, b = str(isin_a).strip(), str(isin_b).strip()
    return len(a) >= 9 and len(b) >= 9 and a[:9] == b[:9]


def _path_for_stem(stem: str) -> Path:
    return HISTORY / f"{stem}.parquet"


def _path_for(symbol: str) -> Path:
    """The file holding this symbol's history, including a disambiguated one.

    Two different ISINs can carry the same symbol (NSE reuses a symbol after a
    delisting), in which case the newcomer's file gets an ISIN suffix.
    """
    stem = safe_name(symbol)
    direct = _path_for_stem(stem)
    if direct.exists():
        return direct
    shared = sorted(HISTORY.glob(f"{stem}__*.parquet"))
    return shared[0] if shared else direct


# ------------------------------------------------------------------- isin index

def read_index() -> dict[str, str]:
    """isin -> filename stem of its history file."""
    if INDEX_PATH.exists():
        return json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    return {}


def write_index(index: dict[str, str]) -> None:
    INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
    INDEX_PATH.write_text(json.dumps(index, indent=1, sort_keys=True), encoding="utf-8")


# -------------------------------------------------------------- integrity checks

def check_integrity(df: pd.DataFrame, label: str) -> tuple[pd.DataFrame, list[str]]:
    """Drop rows that fail spec 6.4's checks. Never raises: a bad row must not stop a scan.

    Returns the clean frame and a list of human-readable problems.
    """
    problems: list[str] = []
    if df.empty:
        return df, problems

    prices = ["open", "high", "low", "close"]
    positive = (df[prices] > 0).all(axis=1)
    lo = df[["open", "close"]].min(axis=1)
    hi = df[["open", "close"]].max(axis=1)
    ordered = (df["low"] <= lo) & (hi <= df["high"]) & (df["low"] <= df["high"])
    ok = positive & ordered & df[prices].notna().all(axis=1)

    if not ok.all():
        bad = df.loc[~ok]
        problems.append(
            f"{label}: dropped {len(bad)} row(s) failing the OHLC check "
            f"(dates {sorted({str(d) for d in bad['date']})[:5]})"
        )
        df = df.loc[ok]

    dupes = df["date"].duplicated(keep="last")
    if dupes.any():
        problems.append(f"{label}: {int(dupes.sum())} duplicate date(s); kept the newest")
        df = df.loc[~dupes]

    df = df.sort_values("date").reset_index(drop=True)
    if not df["date"].is_monotonic_increasing:
        problems.append(f"{label}: dates not strictly increasing after sort")
    return df, problems


# -------------------------------------------------------------------- read paths

def all_symbols() -> list[str]:
    return sorted(p.stem for p in HISTORY.glob("*.parquet") if not p.stem.startswith("_"))


def load_raw(symbol: str) -> pd.DataFrame:
    """Unadjusted history for one symbol. Empty frame if it has none."""
    path = _path_for(symbol)
    if not path.exists():
        return pd.DataFrame(columns=DAILY_COLUMNS)
    df = pd.read_parquet(path)
    return df.sort_values("date").reset_index(drop=True)


def load(symbol: str, adjusted: bool = True,
         factors: pd.DataFrame | None = None) -> pd.DataFrame:
    """History for one symbol, corporate-action adjusted by default (spec 6.4)."""
    df = load_raw(symbol)
    if df.empty or not adjusted:
        return df
    from .adjust import apply_factors, load_factors

    return apply_factors(df, load_factors() if factors is None else factors)


def load_by_isin(isin: str) -> pd.DataFrame:
    """History for whichever security file holds this ISIN. Empty if unknown."""
    stem = read_index().get(str(isin).strip())
    if not stem:
        return pd.DataFrame(columns=DAILY_COLUMNS)
    path = _path_for_stem(stem)
    if not path.exists():
        return pd.DataFrame(columns=DAILY_COLUMNS)
    return pd.read_parquet(path).sort_values("date").reset_index(drop=True)


def last_stored_date() -> date | None:
    """The newest date anywhere in the store, read from the cheapest source available."""
    from .calendar import TradingCalendar

    sessions = TradingCalendar.load().sessions
    if sessions:
        return max(sessions)
    newest: date | None = None
    for path in HISTORY.glob("*.parquet"):
        if path.stem.startswith("_"):
            continue
        dates = pd.read_parquet(path, columns=["date"])["date"]
        if len(dates):
            day = max(dates)
            newest = day if newest is None or day > newest else newest
    return newest


# ------------------------------------------------------------------- write paths

class HistoryWriter:
    """Buffers whole days, then merges them into the per-ISIN Parquet files.

    Use as a context manager so the buffer is always flushed.
    """

    def __init__(self, flush_every_days: int = 60) -> None:
        self.flush_every_days = flush_every_days
        self._buffer: list[pd.DataFrame] = []
        self._days = 0
        self.index = read_index()
        # stem -> owning ISIN, so a symbol reused by another security never overwrites
        self._owner: dict[str, str] = {stem: isin for isin, stem in self.index.items()}
        self.problems: list[str] = []
        self.rows_written = 0

    def _stem_for(self, isin: str, symbol: str) -> str:
        """The filename stem this ISIN should own.

        A re-issued ISIN for the same security shares the file, so a face-value split
        stays inside one continuous history. Only a symbol genuinely reused by another
        issuer is given its own file.
        """
        stem = safe_name(symbol)
        owner = self._owner.get(stem)
        if owner is None or owner == isin:
            return stem
        if same_security(owner, isin):
            log.info("%s: ISIN re-issued %s -> %s (usually a face-value split); "
                     "keeping one history", symbol, owner, isin)
            return stem
        stem = f"{stem}__{str(isin)[-6:]}"
        log.warning("symbol %s is used by two different issuers (%s and %s); storing the "
                    "second as %s so neither history is overwritten", symbol, owner, isin, stem)
        return stem

    def __enter__(self) -> HistoryWriter:
        HISTORY.mkdir(parents=True, exist_ok=True)
        return self

    def __exit__(self, *exc: object) -> None:
        self.flush()

    def add_day(self, df_day: pd.DataFrame) -> None:
        if df_day is None or df_day.empty:
            return
        self._buffer.append(df_day)
        self._days += 1
        if self._days >= self.flush_every_days:
            self.flush()

    def flush(self) -> None:
        if not self._buffer:
            return
        incoming = pd.concat(self._buffer, ignore_index=True)
        self._buffer.clear()
        self._days = 0

        incoming = incoming.dropna(subset=["isin", "date"])
        # Newest symbol per ISIN decides the filename, which is how a rename follows through.
        newest = (incoming.sort_values("date")
                          .groupby("isin", observed=True)["symbol"].last())

        for isin, group in incoming.groupby("isin", observed=True, sort=False):
            symbol = str(newest.get(isin) or group["symbol"].iloc[-1])
            old_stem = self.index.get(isin)
            stem = self._stem_for(isin, symbol)

            if old_stem and old_stem != stem:
                src, dst = _path_for_stem(old_stem), _path_for_stem(stem)
                if src.exists() and not dst.exists():
                    src.rename(dst)
                    log.info("symbol change: %s -> %s (ISIN %s), history kept",
                             old_stem, stem, isin)
                elif src.exists():
                    # Both names exist: merge the old file in and drop it.
                    group = pd.concat([pd.read_parquet(src), group], ignore_index=True)
                    src.unlink()
                    log.warning("symbol change %s -> %s: merged two history files",
                                old_stem, stem)
                self._owner.pop(old_stem, None)

            path = _path_for_stem(stem)
            if path.exists():
                group = pd.concat([pd.read_parquet(path), group], ignore_index=True)

            # The newest row for a date wins: NSE does reissue corrected bhavcopies.
            before = len(group)
            group = group.drop_duplicates(subset=["date"], keep="last")
            if before != len(group):
                log.debug("%s: %d duplicate date rows replaced by newer values",
                          symbol, before - len(group))

            group, problems = check_integrity(group[DAILY_COLUMNS], symbol)
            self.problems.extend(problems)
            for p in problems:
                log.warning("%s", p)
            if group.empty:
                continue

            group.to_parquet(path, index=False)
            self.index[isin] = stem
            self._owner[stem] = isin
            self.rows_written += len(group)

        write_index(self.index)


def append_day(df_day: pd.DataFrame) -> HistoryWriter:
    """Write one day straight through (the normal evening scan)."""
    with HistoryWriter(flush_every_days=1) as writer:
        writer.add_day(df_day)
    return writer

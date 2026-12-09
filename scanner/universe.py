"""The daily stock list: main board + SME, with exclusions (spec 6.6).

Rebuilt from each date's own bhavcopy, never from today's equity list, so the backtest
sees the universe as it was (no survivorship bias, spec 6.8).

Two verified decisions shape the filters (docs/SOURCES.md s4):
  * The series whitelist already removes bonds (GS/GB/TB/N*/SG), rights entitlements
    (RR) and the IV/E1/BL/Y*/Z* oddities.
  * What is left to drop is funds and ETFs, which are exactly the ISINs starting INF.
    That prefix rule needs no list file, so a stale EQUITY_L.csv download cannot
    silently delete real stocks. The equity lists supply names only.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import pandas as pd

from .config import CFG

log = logging.getLogger(__name__)

STOCK_COLUMNS = ["isin", "symbol", "name", "series", "board", "close", "lot_size",
                 "is_penny", "t2t", "volume", "turnover"]


@dataclass
class Universe:
    """What the scan runs on, plus the two lists the dashboard shows beside it."""

    date: object
    stocks: pd.DataFrame
    excluded: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(
        columns=["isin", "symbol", "reason"]))
    too_new: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(
        columns=["isin", "symbol", "candles"]))

    @property
    def size(self) -> int:
        return len(self.stocks)

    def counts(self) -> dict[str, int]:
        board = self.stocks["board"].value_counts().to_dict() if self.size else {}
        return {
            "universe": self.size,
            "main": int(board.get("main", 0)),
            "sme": int(board.get("SME", 0)),
            "penny": int(self.stocks["is_penny"].sum()) if self.size else 0,
            "excluded": len(self.excluded),
            "too_new": len(self.too_new),
        }


def allowed_series() -> list[str]:
    series = list(CFG.universe.main_series)
    if CFG.universe.include_sme:
        series += list(CFG.universe.sme_series)
    return series


def filter_securities(day_df: pd.DataFrame) -> pd.DataFrame:
    """Steps 1-2: keep tradeable equities, drop funds/ETFs. Pure function."""
    if day_df.empty:
        return day_df
    keep = day_df["series"].isin(allowed_series())
    funds = day_df["isin"].astype("string").str.startswith(
        CFG.universe.exclude_isin_prefix, na=False
    )
    dropped_funds = int((keep & funds).sum())
    if dropped_funds:
        log.debug("dropped %d fund/ETF row(s) by ISIN prefix %s",
                  dropped_funds, CFG.universe.exclude_isin_prefix)
    return day_df.loc[keep & ~funds].copy()


def tag(df: pd.DataFrame) -> pd.DataFrame:
    """Step 3: board, is_penny, lot_size, t2t."""
    out = df.copy()
    sme_series = set(CFG.universe.sme_series)
    out["board"] = out["series"].map(lambda s: "SME" if s in sme_series else "main")
    out["is_penny"] = pd.to_numeric(out["close"], errors="coerce") < float(CFG.penny.max_price)
    # SME is treated as trade-to-trade. Spec VERIFY 5 is still open: no NSE file checked
    # in phase 1 states it, so this is an assumption, not a verified fact.
    out["t2t"] = out["series"].isin(["BE", "BZ"]) | (out["board"] == "SME")
    return out


def history_stats(symbols: list[str] | None = None,
                  as_of: object | None = None) -> pd.DataFrame:
    """Per-ISIN candle count and how many of the last N sessions actually traded.

    `as_of` truncates each history to that date, so a scan of a past date sees the
    universe as it was rather than as it is now (spec 6.6, and the no-look-ahead rule
    of 14.1 applied to the universe itself).
    """
    from . import store

    lookback = int(CFG.universe.no_trade_days_exclude)
    rows = []
    for name in (symbols if symbols is not None else store.all_symbols()):
        history = store.load_raw(name)
        if as_of is not None and not history.empty:
            history = history.loc[history["date"] <= as_of]
        if history.empty:
            continue
        recent = history.tail(lookback)
        rows.append(
            {
                "isin": history["isin"].iloc[-1],
                "candles": len(history),
                "traded_sessions": int((pd.to_numeric(recent["volume"],
                                                      errors="coerce").fillna(0) > 0).sum()),
            }
        )
    return pd.DataFrame(rows, columns=["isin", "candles", "traded_sessions"])


def build(day_df: pd.DataFrame, *, names: pd.DataFrame | None = None,
          stats: pd.DataFrame | None = None, day: object = None) -> Universe:
    """Build the universe for one date (spec 6.6 steps 1-5).

    `names` is the concatenated equity lists (for the company name only). `stats` is
    `history_stats()`; pass it in tests, or leave it out to read the store.
    """
    day = day if day is not None else (day_df["date"].iloc[0] if len(day_df) else None)
    kept = tag(filter_securities(day_df))
    if kept.empty:
        return Universe(date=day, stocks=pd.DataFrame(columns=STOCK_COLUMNS))

    kept["name"] = pd.NA
    if names is not None and not names.empty:
        lookup = names.drop_duplicates(subset=["isin"]).set_index("isin")["name"]
        kept["name"] = kept["isin"].map(lookup)

    if stats is None:
        stats = history_stats()

    excluded_rows, too_new_rows = [], []
    if not stats.empty:
        merged = kept.merge(stats, on="isin", how="left")

        # Step 4: nothing traded in the last N sessions -> suspended or illiquid.
        dead = merged["traded_sessions"].fillna(1) == 0
        for row in merged.loc[dead].itertuples(index=False):
            excluded_rows.append({"isin": row.isin, "symbol": row.symbol,
                                  "reason": f"no trades in last "
                                            f"{CFG.universe.no_trade_days_exclude} sessions"})

        # Step 5: not enough candles for the indicators -> listed, not scanned.
        min_candles = int(CFG.universe.min_candles)
        new = (~dead) & (merged["candles"].fillna(0) < min_candles)
        for row in merged.loc[new].itertuples(index=False):
            too_new_rows.append({"isin": row.isin, "symbol": row.symbol,
                                 "candles": int(row.candles or 0)})

        kept = merged.loc[~dead & ~new]
    else:
        log.warning("no history yet: universe not filtered for liquidity or candle count")

    for col in STOCK_COLUMNS:
        if col not in kept.columns:
            kept[col] = pd.NA

    return Universe(
        date=day,
        stocks=kept[STOCK_COLUMNS].sort_values("symbol").reset_index(drop=True),
        excluded=pd.DataFrame(excluded_rows, columns=["isin", "symbol", "reason"]),
        too_new=pd.DataFrame(too_new_rows, columns=["isin", "symbol", "candles"]),
    )

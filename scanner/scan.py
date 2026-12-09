"""Run the engine over every stock for one date (spec 11).

`scan_date()` produces one row per universe stock -- including the ones that classify as
"none" or "rejected", so the counts always add up to the universe size (spec 8.5).

What is deliberately NOT here: `data/match_history.parquet` (spec 11.2). Its forward
5/10/20-day outcomes belong to `history.py`, which phase 4 builds alongside the History
page, and every row of it can be rebuilt from the per-date results files.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from . import adjust, checks as checks_mod, indicators as I, score as score_mod, sources, states
from .config import CFG, RAW_LISTS, RESULTS, ensure_dirs
from .universe import Universe

log = logging.getLogger(__name__)

RESULT_COLUMNS = [
    "date", "isin", "symbol", "name", "series", "board", "lot_size", "close", "change_pct",
    "state_code", "base_setup", "group", "row_code", "col_code",
    "st1_green", "st2_green", "st3_green", "st1_line", "st2_line", "st3_line",
    "st1_bars_since_flip", "st2_bars_since_flip", "st3_bars_since_flip", "last_turned",
    "red_line_gap_pct", "cloud_top", "cloud_bottom", "dist_top_pct", "cloud_thickness_pct",
    "tenkan", "kijun",
    "chk1", "chk2", "chk3", "chk4", "chk5", "chk6", "checks_passed", "twist_recent",
    "vol_surge", "atr14_pct", "turnover_avg20", "room_pct", "score", "streak",
    "flags", "reject_reasons", "tv_url",
]


def tv_url(symbol: str, board: str) -> str:
    """TradingView chart link. Spec VERIFY 6 (the SME prefix) is still open, so SME
    uses the same NSE: prefix as the main board until the owner confirms otherwise."""
    return f"https://www.tradingview.com/chart/?symbol=NSE:{symbol}"


@dataclass
class ScanResult:
    date: date
    results: pd.DataFrame
    universe_size: int = 0
    excluded: int = 0
    too_new: int = 0
    run_seconds: float = 0.0
    warnings: list[str] = field(default_factory=list)

    @property
    def counts_by_state(self) -> dict[str, int]:
        counts = states.empty_counts()
        if not self.results.empty:
            for code, n in self.results["state_code"].value_counts().items():
                counts[str(code)] = int(n)
        return counts

    def summary(self) -> dict:
        counts = self.counts_by_state
        return {
            "data_date": self.date.isoformat(),
            "scanned": len(self.results),
            "universe_size": self.universe_size,
            "counts_by_state": counts,
            "excluded": self.excluded,
            "too_new": self.too_new,
            "rejected": counts.get("rejected", 0),
            "run_seconds": round(self.run_seconds, 1),
            "warnings": self.warnings,
        }


# ------------------------------------------------------------------- side inputs

@dataclass
class SideInputs:
    """Surveillance, bands and adjustment flags: all optional, all flags-only."""

    asm: dict[str, str] = field(default_factory=dict)
    gsm: dict[str, str] = field(default_factory=dict)
    surveillance_known: bool = False
    bands: dict[tuple[str, str], tuple[int | None, bool]] = field(default_factory=dict)
    band_file_present: bool = False
    factors: pd.DataFrame = field(default_factory=lambda: pd.DataFrame())
    big_gaps: dict[str, list[str]] = field(default_factory=dict)
    nifty_above_cloud: bool | None = None

    @classmethod
    def load(cls, day: date) -> SideInputs:
        side = cls(factors=adjust.load_factors())

        for name, target in (("asm.json", "asm"), ("gsm.json", "gsm")):
            path = RAW_LISTS / name
            if not path.exists():
                continue
            try:
                parser = sources.parse_asm if target == "asm" else sources.parse_gsm
                frame = parser(path.read_bytes())
                setattr(side, target,
                        {str(r.isin): str(r.stage) for r in frame.itertuples(index=False)
                         if r.isin})
                side.surveillance_known = True
            except Exception as e:
                log.warning("could not read %s: %s", name, e)

        band_path = (sources.raw_dir(day)
                     / ("sec_list_" + day.strftime("%d%m%Y") + ".csv"))
        if band_path.exists():
            try:
                frame = sources.parse_price_bands(
                    band_path.read_text(encoding="utf-8", errors="replace"))
                side.bands = {
                    (str(r.symbol), str(r.series)):
                        (None if pd.isna(r.band) else int(r.band), bool(r.no_band))
                    for r in frame.itertuples(index=False)
                }
                side.band_file_present = True
            except Exception as e:
                log.warning("could not read the price band file: %s", e)

        gaps = RAW_LISTS / "big_gaps.json"
        if gaps.exists():
            try:
                side.big_gaps = json.loads(gaps.read_text(encoding="utf-8"))
            except Exception as e:
                log.warning("could not read big_gaps.json: %s", e)

        index_path = sources.raw_dir(day) / ("ind_close_all_" + day.strftime("%d%m%Y") + ".csv")
        if index_path.exists():
            side.nifty_above_cloud = _index_above_cloud(index_path)
        return side


def _index_above_cloud(path: Path) -> bool | None:
    """Whether the market index closed above its own cloud top (spec 10, market factor).

    One file holds one date, so a full index history would need every date's file. The
    backfill does not download them, so this returns None until it does.
    """
    try:
        frame = sources.parse_index_close(path.read_text(encoding="utf-8", errors="replace"))
    except Exception as e:
        log.warning("could not read the index file: %s", e)
        return None
    row = frame.loc[frame["index"] == CFG.backfill.market_index]
    if row.empty:
        return None
    # shortcut: one date's file cannot give the index's own cloud, which needs 77 days
    # of index history. Upgrade when the backfill fetches index files (--with-index).
    return None


# ----------------------------------------------------------------------- one stock

def scan_stock(history: pd.DataFrame, day: date, meta: dict,
               side: SideInputs) -> dict | None:
    """One result row, or None when this stock has no candle on `day`."""
    dates = list(history["date"])
    if day not in dates:
        return None
    i = dates.index(day)
    if i < int(CFG.universe.min_candles) - 1:
        return None

    high = history["high"].to_numpy(dtype="float64")
    low = history["low"].to_numpy(dtype="float64")
    close = history["close"].to_numpy(dtype="float64")
    volume = pd.to_numeric(history["volume"], errors="coerce").to_numpy(dtype="float64")
    turnover = pd.to_numeric(history["turnover"], errors="coerce").to_numpy(dtype="float64")

    trio = I.supertrend_trio(high, low, close)
    ich = I.ichimoku(high, low, close)

    atr14 = I.atr(high, low, close, 14)
    atr14_pct = float(atr14[i] / close[i] * 100.0) if close[i] > 0 else float("nan")
    atr12 = float(trio[-1].atr[i])          # the slow line's own ATR, already computed

    vol_avg20 = I.rolling_mean_excluding_today(volume, 20)
    turnover_avg20 = I.rolling_mean_excluding_today(turnover, 20)
    vol_surge = (float(volume[i] / vol_avg20[i])
                 if np.isfinite(vol_avg20[i]) and vol_avg20[i] > 0 else float("nan"))

    high_63 = I.rolling_max(high, 63)
    high_252 = I.rolling_max(high, 252)
    ceiling = np.fmax(high_63[i], high_252[i])
    room_pct = (float((ceiling - close[i]) / close[i] * 100.0)
                if np.isfinite(ceiling) and close[i] > 0 else float("nan"))

    # upper-circuit closes in the last 10 sessions. Without a historical band file this
    # is the spec 7.5 fallback: close == high on an up day.
    window = int(CFG.penny.upper_circuit_lookback)
    start = max(1, i - window + 1)
    uc_days = int(sum(1 for j in range(start, i + 1)
                      if close[j] == high[j] and close[j] > close[j - 1]))

    row_code, detail = states.supertrend_row(trio, i, float(close[i]), atr14_pct)
    col_code, dist_top_pct = states.cloud_column(
        float(close[i]), float(ich.cloud_top[i]), float(ich.cloud_bottom[i]),
        close, ich.cloud_top, i)
    cell = states.MAP[row_code][col_code] if col_code else "none"

    run = checks_mod.run_checks(cell, trio, ich, close, i,
                                volume=float(volume[i]),
                                vol_avg20=float(vol_avg20[i]))

    band, no_band = side.bands.get((meta["symbol"], meta["series"]), (None, False))
    reject = checks_mod.rejections(
        trio, ich, close, high, low, i,
        atr12=atr12, turnover_avg20=float(turnover_avg20[i]),
        board=meta["board"], is_penny=bool(meta["is_penny"]),
        bad_data=False, band_pct=float(band) if band is not None else None)

    state = states.classify(trio, ich, close, low, i, atr14_pct,
                            checks_passed=run.passed, reject_reasons=reject)

    # adjustment flags, limited to the last 250 candles (spec 9.3)
    recent_from = dates[max(0, i - 249)]
    unconfirmed = False
    if not side.factors.empty:
        mine = side.factors[side.factors["isin"].isin(set(history["isin"].dropna()))]
        unconfirmed = bool(((~mine["confirmed"]) & (mine["ex_date"] >= recent_from)
                            & (mine["ex_date"] <= day)).any())
    gap_dates = side.big_gaps.get(meta["stem"], [])
    big_gap = any(recent_from <= date.fromisoformat(d) <= day for d in gap_dates)

    flags = checks_mod.flags(
        close=float(close[i]), board=meta["board"], series=meta["series"],
        lot_size=meta.get("lot_size"), deliv_pct=float(meta.get("deliv_pct", float("nan"))),
        asm_stage=side.asm.get(meta["isin"]), gsm_stage=side.gsm.get(meta["isin"]),
        surveillance_known=side.surveillance_known, band=band, no_band=no_band,
        in_band_file=(meta["symbol"], meta["series"]) in side.bands,
        uc_days=uc_days, unconfirmed_adj=unconfirmed, big_gap=big_gap)

    setup = state.base_setup if state.state_code in ("H", "rejected") else state.state_code
    breakout_age = None
    if col_code == "C4":
        tops = ich.cloud_top[max(0, i - int(CFG.windows.fresh_breakout_candles) + 1):i + 1]
        closes_win = close[max(0, i - int(CFG.windows.fresh_breakout_candles) + 1):i + 1]
        under = np.flatnonzero(np.isfinite(tops) & (closes_win <= tops))
        breakout_age = int(len(closes_win) - 1 - under[-1]) if len(under) else None

    total = score_mod.score(
        setup if setup in score_mod.SETUP_QUALITY else state.state_code,
        checks_passed=run.passed,
        flip_age=(detail["third_flip_age"] if detail["third_flip_age"] >= 0 else None),
        breakout_age=breakout_age,
        retest_age=0 if state.retest else None,
        red_line_gap_pct=state.red_line_gap_pct,
        near_limit_pct=state.near_limit_pct,
        dist_top_pct=dist_top_pct if dist_top_pct is not None else float("nan"),
        vol_surge=vol_surge, atr14_pct=atr14_pct, room_pct=room_pct,
        nifty_above_cloud=side.nifty_above_cloud, sector_above_cloud=None)

    thickness = (float((ich.cloud_top[i] - ich.cloud_bottom[i]) / close[i] * 100.0)
                 if close[i] > 0 else float("nan"))
    change_pct = (float((close[i] / close[i - 1] - 1.0) * 100.0)
                  if i > 0 and close[i - 1] > 0 else float("nan"))

    row = {
        "date": day, "isin": meta["isin"], "symbol": meta["symbol"], "name": meta.get("name"),
        "series": meta["series"], "board": meta["board"], "lot_size": meta.get("lot_size"),
        "close": float(close[i]), "change_pct": change_pct,
        "state_code": state.state_code, "base_setup": state.base_setup,
        "group": states.group_of(state.state_code),
        "row_code": state.row_code, "col_code": state.col_code,
        "last_turned": state.last_turned,
        "red_line_gap_pct": state.red_line_gap_pct,
        "cloud_top": float(ich.cloud_top[i]), "cloud_bottom": float(ich.cloud_bottom[i]),
        "dist_top_pct": dist_top_pct, "cloud_thickness_pct": thickness,
        "tenkan": float(ich.tenkan[i]), "kijun": float(ich.kijun[i]),
        "vol_surge": vol_surge, "atr14_pct": atr14_pct,
        "turnover_avg20": float(turnover_avg20[i]), "room_pct": room_pct,
        "score": total, "streak": 1,
        "flags": flags, "reject_reasons": state.reasons,
        "tv_url": tv_url(meta["symbol"], meta["board"]),
    }
    for n, st in enumerate(trio, start=1):
        row[f"st{n}_green"] = bool(st.green[i])
        row[f"st{n}_line"] = float(st.line[i])
        row[f"st{n}_bars_since_flip"] = int(st.bars_since_flip[i])
    row.update(run.as_row())
    row.pop("checks_na", None)
    return row


# ------------------------------------------------------------------------ one date

def scan_date(day: date, universe: Universe, *, side: SideInputs | None = None,
              histories: dict[str, pd.DataFrame] | None = None) -> ScanResult:
    """Classify every stock in `universe` for `day`."""
    from . import store

    started = time.monotonic()
    side = SideInputs.load(day) if side is None else side
    factors = side.factors
    index = store.read_index()
    warnings: list[str] = []
    rows: list[dict] = []

    for stock in universe.stocks.itertuples(index=False):
        stem = index.get(str(stock.isin)) or str(stock.symbol)
        history = (histories.get(stem) if histories is not None
                   else store.load(stem, adjusted=True, factors=factors))
        if history is None or history.empty:
            warnings.append(f"{stock.symbol}: no history")
            continue
        meta = {
            "isin": str(stock.isin), "symbol": str(stock.symbol), "stem": stem,
            "name": stock.name, "series": str(stock.series), "board": str(stock.board),
            "lot_size": (int(stock.lot_size) if pd.notna(stock.lot_size) else None),
            "is_penny": bool(stock.is_penny),
            "deliv_pct": float("nan"),
        }
        try:
            row = scan_stock(history, day, meta, side)
        except Exception as e:                      # one bad stock must not stop the scan
            warnings.append(f"{stock.symbol}: {e!r}")
            log.warning("%s failed to scan: %r", stock.symbol, e)
            continue
        if row is not None:
            rows.append(row)

    results = pd.DataFrame(rows, columns=RESULT_COLUMNS) if rows else pd.DataFrame(
        columns=RESULT_COLUMNS)
    results = _add_streaks(results, day)
    return ScanResult(
        date=day, results=results, universe_size=universe.size,
        excluded=len(universe.excluded), too_new=len(universe.too_new),
        run_seconds=time.monotonic() - started, warnings=warnings,
    )


def _add_streaks(results: pd.DataFrame, day: date) -> pd.DataFrame:
    """Consecutive scan dates with the same state_code (spec 10)."""
    if results.empty:
        return results
    previous = sorted(p for p in RESULTS.glob("*.parquet") if p.stem < day.isoformat())
    if not previous:
        return results
    try:
        before = pd.read_parquet(previous[-1], columns=["isin", "state_code", "streak"])
    except Exception as e:
        log.warning("could not read the previous results for streaks: %s", e)
        return results
    lookup = {r.isin: (r.state_code, int(r.streak)) for r in before.itertuples(index=False)}
    streaks = []
    for r in results.itertuples(index=False):
        was = lookup.get(r.isin)
        streaks.append(was[1] + 1 if was and was[0] == r.state_code else 1)
    return results.assign(streak=streaks)


def write_results(result: ScanResult) -> tuple[Path, Path]:
    """Write results/<date>.parquet and results/latest.json (spec 11.1, 11.3)."""
    ensure_dirs()
    out = RESULTS / f"{result.date.isoformat()}.parquet"
    frame = result.results.copy()
    for column in ("flags", "reject_reasons"):
        frame[column] = frame[column].apply(lambda v: list(v) if isinstance(v, list) else [])
    frame.to_parquet(out, index=False)

    # latest.json must describe the NEWEST scanned date, not whichever was written last:
    # re-scanning an old date would otherwise make the dashboard header report stale
    # data and the catch-up think it had fallen behind.
    latest = RESULTS / "latest.json"
    if latest.exists():
        try:
            current = json.loads(latest.read_text(encoding="utf-8")).get("data_date")
            if current and date.fromisoformat(current) > result.date:
                log.info("kept latest.json at %s; %s is older", current, result.date)
                return out, latest
        except (ValueError, json.JSONDecodeError) as e:
            log.warning("latest.json unreadable (%s); rewriting it", e)
    latest.write_text(json.dumps(result.summary(), indent=1), encoding="utf-8")
    return out, latest

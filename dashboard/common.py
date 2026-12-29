"""Shared dashboard pieces: loading, caching, the header and the match table (spec 12).

Caching is keyed on `latest.json`'s modification time, so a new scan invalidates every
cached frame without the owner having to think about it.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from scanner import forward, history as history_mod
from scanner.calendar import TradingCalendar, latest_possible_session, now_ist
from scanner.config import BACKTEST, CFG, RESULTS, ROOT, refresh as refresh_config
from scanner import bootstrap
from scanner.costs import round_trip_pct
from scanner.states import SETUPS, group_of, name_of

LATEST = RESULTS / "latest.json"

#: the table on the Today and Penny pages (spec 12, page 1)
TABLE_COLUMNS = [
    "symbol", "name", "state_code", "setup_name", "score", "close", "change_pct",
    "st_states", "flip_age", "dist_top_pct", "checks", "vol_surge", "atr14_pct",
    "room_pct", "streak", "flags",
]


def _stamp() -> float:
    """Cache key: changes whenever a scan finishes."""
    return LATEST.stat().st_mtime if LATEST.exists() else 0.0


@st.cache_data(show_spinner=False)
def load_summary(_stamp: float) -> dict:
    if not LATEST.exists():
        return {}
    try:
        return json.loads(LATEST.read_text(encoding="utf-8"))
    except Exception:
        return {}


@st.cache_data(show_spinner=False)
def load_results(_stamp: float, day: str | None = None) -> pd.DataFrame:
    """One date's results. Defaults to the newest file on disk."""
    files = sorted(RESULTS.glob("*.parquet"))
    if not files:
        return pd.DataFrame()
    path = (RESULTS / f"{day}.parquet") if day else files[-1]
    if not path.exists():
        return pd.DataFrame()
    return pd.read_parquet(path)


@st.cache_data(show_spinner=False)
def load_match_history(_stamp: float) -> pd.DataFrame:
    return history_mod.load()


@st.cache_data(show_spinner=False)
def load_backtest(_stamp: float, name: str) -> pd.DataFrame:
    path = BACKTEST / f"{name}.parquet"
    return pd.read_parquet(path) if path.exists() else pd.DataFrame()


@st.cache_data(show_spinner=False)
def load_csv(_stamp: float, name: str) -> pd.DataFrame:
    path = BACKTEST / name
    return pd.read_csv(path) if path.exists() else pd.DataFrame()


@st.cache_data(show_spinner=False)
def load_stock(_stamp: float, symbol: str) -> pd.DataFrame:
    from scanner import adjust, store

    return store.load(symbol, adjusted=True, factors=adjust.load_factors())


def available_dates() -> list[str]:
    return sorted((p.stem for p in RESULTS.glob("*.parquet")
                   if p.stem[:4].isdigit()), reverse=True)


def missing_days() -> list[date]:
    from scanner import store

    return TradingCalendar.load().missing_trading_days(store.last_stored_date())


def run_catch_up(*, scan: bool = True) -> tuple[int, str]:
    """Run `python -m scanner.daily` in a subprocess and hand back its output.

    A subprocess rather than an in-process call so the lock file in `daily.py` still
    does its job, and so a crash in the scan cannot take the dashboard down with it.
    """
    command = [sys.executable, "-m", "scanner.daily"]
    if not scan:
        command.append("--no-scan")
    finished = subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                              timeout=60 * 60)
    return finished.returncode, (finished.stdout or "") + (finished.stderr or "")


@st.cache_resource(show_spinner="Fetching the published data...")
def _bootstrap_data() -> list[str]:
    """On a fresh container with no data, fetch what the workflows published.

    cache_resource, not cache_data: this runs once per process, not once per rerun,
    and it returns nothing worth memoising. On a laptop it is a directory check and
    returns immediately -- see scanner/bootstrap.py for why it exists at all.
    """
    return bootstrap.fetch()


def header(title: str) -> dict:
    """The header every page shows (spec 12), and the summary it read."""
    # the dashboard outlives edits to config.toml; without this it keeps the thresholds
    # it was started with and an edit looks like it did nothing
    refresh_config()
    _bootstrap_data()
    st.set_page_config(page_title=f"NSE scanner - {title}", layout="wide",
                       page_icon="chart_with_upwards_trend")
    summary = load_summary(_stamp())
    data_date = summary.get("data_date")
    expected = latest_possible_session()

    st.title(title)
    columns = st.columns([2, 1, 1, 1, 1.4])
    with columns[0]:
        if not data_date:
            st.error("No scan has run yet. Press **Refresh data**.")
        elif date.fromisoformat(data_date) < expected:
            st.error(f"Data date **{data_date}** - older than the last trading day "
                     f"({expected})")
        else:
            st.success(f"Data date **{data_date}**")
    columns[1].metric("Universe", f"{summary.get('universe_size', 0):,}")
    columns[2].metric("Scanned", f"{summary.get('scanned', 0):,}")
    columns[3].metric("Rejected", f"{summary.get('rejected', 0):,}")
    with columns[4]:
        if st.button("Refresh data", width="stretch"):
            with st.spinner("Downloading and scanning. This can take a few minutes."):
                code, output = run_catch_up()
            st.cache_data.clear()
            (st.success if code in (0, 2) else st.error)(
                "Not published yet; try later." if code == 2
                else ("Done." if code == 0 else "Failed - see the log below."))
            with st.expander("Output"):
                st.code(output[-4000:] or "(no output)")

    warnings = summary.get("warnings") or []
    if warnings:
        with st.expander(f"{len(warnings)} warning(s) from the last scan"):
            st.code("\n".join(str(w) for w in warnings[:200]))
    if summary.get("too_new"):
        st.caption(f"{summary['too_new']:,} securities are listed but too new to scan "
                   f"(fewer than {CFG.universe.min_candles} candles), and "
                   f"{summary.get('excluded', 0):,} are excluded as untraded.")
    return summary


def catch_up_on_open() -> None:
    """Spec 12: offer the catch-up once per session when dates are missing."""
    if st.session_state.get("_catch_up_done"):
        return
    st.session_state["_catch_up_done"] = True
    missing = missing_days()
    if not missing:
        return
    ready = now_ist().hour >= 18 or missing[-1] < latest_possible_session()
    note = (f"{len(missing)} trading day(s) are missing: "
            f"{missing[0]} to {missing[-1]}.")
    if not ready:
        st.info(note + " Today's files are usually published after 18:00 IST.")
        return
    st.warning(note)
    if st.button(f"Load {len(missing)} missing day(s) now", type="primary"):
        with st.spinner("Downloading and scanning. This can take a few minutes."):
            code, output = run_catch_up()
        st.cache_data.clear()
        (st.success if code == 0 else st.warning)(
            "Done." if code == 0 else "Finished with warnings.")
        with st.expander("Output"):
            st.code(output[-4000:] or "(no output)")


def shown_only(results: pd.DataFrame) -> pd.DataFrame:
    """Rows that belong in a match table.

    Drops the downtrend cells ("Not shown") and the rejected stocks, which spec 8.5
    puts in their own table with their reasons rather than inside a group.
    """
    if results.empty:
        return results
    return results.loc[~results["group"].isin(["Not shown", "Rejected"])]


@st.cache_data(show_spinner=False)
def nifty_above_cloud(day: str) -> bool | None:
    """Was the Nifty 50 above its own cloud top on this date? Cached for the page."""
    return forward.above_cloud_on(date.fromisoformat(day))


def conviction_only(shown: pd.DataFrame, day: str) -> pd.DataFrame:
    """config.toml's [conviction] rule - the same call the evening scan records with.

    An empty frame is a real answer, not a failure: when the index is below its cloud
    the rule says there is nothing here worth acting on.
    """
    return forward.pick(shown, date.fromisoformat(day))


def conviction_note(_stamp: float) -> str:
    """One line quoting what the rule actually measured, from data/backtest."""
    cohorts = load_backtest(_stamp, "cohorts")
    label = str(CFG.conviction.label)
    if cohorts.empty or label not in set(cohorts["cohort"]):
        return ("No cohort measurement on disk yet - run the backtest from the "
                "Backtest page to see what this filter was worth.")
    row = cohorts.loc[cohorts["cohort"] == label].iloc[-1]
    return (f"Measured: {row['in_avg_result_after_costs']:+.2f}% per trade in-sample, "
            f"{row['out_avg_result_after_costs']:+.2f}% out-of-sample over "
            f"{int(row['out_signals']):,} signals, "
            f"{row['out_successes_per_100']:.0f} of 100 reaching +10% first, "
            f"{row['out_vs_nifty_20d']:+.2f}% against the Nifty over 20 days. "
            "The only cohort that stayed positive in both halves - a thin edge found "
            "by looking at this data, not a forecast.")


def watchlist(picked: pd.DataFrame) -> pd.DataFrame:
    """The head of [conviction]'s own ordering, with what [watchlist].capital_inr buys.

    Nothing here re-ranks anything: `picked` arrives sorted by the rule, and this takes
    the first [watchlist].size rows of it. The three added columns answer the question
    the ranking cannot - whether an account this size can hold the row at all. `shares`
    is whole lots an even slot affords, so 0 means the stock is priced out of a slot
    that small, not that the setup is poor. `cost_pct` is the round trip at that
    position value; it climbs as the slot shrinks because the DP charge is flat.
    """
    size = int(CFG.watchlist.size)
    out = picked.head(size).copy()
    if out.empty:
        return out
    slot = float(CFG.watchlist.capital_inr) / size
    lots = out["lot_size"].fillna(1).astype("int64").clip(lower=1)
    out["shares"] = (slot // (out["close"] * lots)).astype("int64") * lots
    out["position_inr"] = out["shares"] * out["close"]
    out["cost_pct"] = [round_trip_pct(v, v) if v > 0 else float("nan")
                       for v in out["position_inr"]]
    return out


def watchlist_note() -> str:
    """One line on what spreading the capital over the whole list costs."""
    size = int(CFG.watchlist.size)
    capital = float(CFG.watchlist.capital_inr)
    slot = capital / size
    return (f"Rs{capital:,.0f} spread evenly over {size} names is Rs{slot:,.0f} each, "
            f"a {round_trip_pct(slot, slot):.2f}% round trip. One name at the full "
            f"Rs{capital:,.0f} costs {round_trip_pct(capital, capital):.2f}%. The gap "
            "is the flat DP charge on each sell; weigh it against the measured edge "
            "above before deciding how many to hold.")


def st_states(row: pd.Series) -> str:
    """"G G R 1.8%" - the colours, plus how far the red line is (spec 12, page 1)."""
    letters = " ".join("G" if row.get(f"st{n}_green") else "R" for n in (1, 2, 3))
    gap = row.get("red_line_gap_pct")
    return f"{letters} {gap:.1f}%" if pd.notna(gap) else letters


def match_table(results: pd.DataFrame) -> pd.DataFrame:
    """Shape a results frame into the owner-facing table."""
    if results.empty:
        return pd.DataFrame(columns=TABLE_COLUMNS)
    out = results.copy()
    out["setup_name"] = out["state_code"].map(lambda c: name_of(str(c)))
    out["st_states"] = out.apply(st_states, axis=1)
    out["flip_age"] = out[["st1_bars_since_flip", "st2_bars_since_flip",
                           "st3_bars_since_flip"]].min(axis=1)
    out["checks"] = out["checks_passed"].map(lambda n: f"{int(n)}/6"
                                             if pd.notna(n) else "-")
    out["flags"] = out["flags"].map(
        lambda v: ", ".join(v) if isinstance(v, (list, tuple)) else "")
    for column in TABLE_COLUMNS:
        if column not in out.columns:
            out[column] = None
    return out[TABLE_COLUMNS]


def filters(results: pd.DataFrame, *, key: str) -> pd.DataFrame:
    """The sidebar filters of spec 12, page 1. Returns the filtered frame."""
    if results.empty:
        return results
    shown = shown_only(results).copy()

    with st.sidebar:
        st.header("Filters")
        groups = sorted(shown["group"].dropna().unique())
        chosen_groups = st.multiselect("Group", groups, default=groups,
                                       key=f"{key}_groups")
        codes = [c for c in SETUPS if c in set(shown["state_code"])]
        chosen_codes = st.multiselect(
            "Setup", codes, default=codes, key=f"{key}_codes",
            format_func=lambda c: f"{c} - {name_of(c)}")
        min_score = st.slider("Minimum score", 0, 100, 0, key=f"{key}_score")
        min_checks = st.slider("Minimum checks passed", 0, 6, 0, key=f"{key}_checks")
        min_streak = st.number_input("Minimum streak", 1, 100, 1, key=f"{key}_streak")
        # the top of the range comes from the data, not a round number: a fixed cap
        # would silently hide every stock above it from a page that says "every match"
        ceiling = int(shown["close"].max() or 0) + 1
        price = st.slider("Price range (Rs)", 0, ceiling, (0, ceiling),
                          step=max(1, ceiling // 500), key=f"{key}_price")
        boards = sorted(shown["board"].dropna().unique())
        chosen_boards = st.multiselect("Board", boards, default=boards,
                                       key=f"{key}_boards")
        include_penny = st.checkbox("Include penny stocks", value=True,
                                    key=f"{key}_penny")
        min_turnover = st.number_input("Minimum 20-day turnover (Rs)", 0,
                                       value=0, step=100_000, key=f"{key}_turnover")
        every_flag = sorted({f for row in shown["flags"] if isinstance(row, (list, tuple))
                             for f in row})
        excluded = st.multiselect("Exclude these flags", every_flag, default=[],
                                  key=f"{key}_flags")

    mask = (
        shown["group"].isin(chosen_groups)
        & shown["state_code"].isin(chosen_codes)
        & (shown["score"].fillna(0) >= min_score)
        & (shown["checks_passed"].fillna(0) >= min_checks)
        & (shown["streak"].fillna(1) >= min_streak)
        & shown["close"].between(price[0], price[1])
        & shown["board"].isin(chosen_boards)
        & (shown["turnover_avg20"].fillna(0) >= min_turnover)
    )
    if not include_penny:
        mask &= ~shown["flags"].map(
            lambda v: "PENNY" in v if isinstance(v, (list, tuple)) else False)
    if excluded:
        mask &= ~shown["flags"].map(
            lambda v: any(f in v for f in excluded) if isinstance(v, (list, tuple))
            else False)
    return shown.loc[mask]


def tiles(results: pd.DataFrame) -> None:
    """Count tiles per group, then per setup (spec 12, page 1)."""
    if results.empty:
        st.info("Nothing to show yet.")
        return
    order = ["Main", "Trend running", "Watch", "Warnings"]
    counts = results["group"].value_counts()
    columns = st.columns(len(order))
    for column, group in zip(columns, order):
        column.metric(group, int(counts.get(group, 0)))

    main = results.loc[results["group"] == "Main", "state_code"].value_counts()
    if not main.empty:
        st.caption("Main setups")
        codes = [c for c in SETUPS if c in main.index]
        for row_start in range(0, len(codes), 6):
            row = st.columns(6)
            for column, code in zip(row, codes[row_start:row_start + 6]):
                column.metric(f"{code} - {name_of(code)}", int(main[code]))


def show_table(table: pd.DataFrame, *, filename: str) -> None:
    """The sortable table plus its CSV download (spec 12, page 1)."""
    if table.empty:
        st.info("No matches with these filters.")
        return
    st.dataframe(
        table, width="stretch", hide_index=True,
        column_config={
            "symbol": st.column_config.TextColumn("Symbol", pinned=True),
            "state_code": st.column_config.TextColumn("Code", width="small"),
            "setup_name": st.column_config.TextColumn("Setup"),
            "score": st.column_config.NumberColumn("Score", format="%.1f"),
            "close": st.column_config.NumberColumn("Close", format="%.2f"),
            "change_pct": st.column_config.NumberColumn("Chg %", format="%.2f"),
            "st_states": st.column_config.TextColumn("ST", width="small"),
            "flip_age": st.column_config.NumberColumn("Flip age", format="%d"),
            "dist_top_pct": st.column_config.NumberColumn("Cloud %", format="%.2f"),
            "vol_surge": st.column_config.NumberColumn("Vol x", format="%.2f"),
            "atr14_pct": st.column_config.NumberColumn("ATR %", format="%.2f"),
            "room_pct": st.column_config.NumberColumn("Room %", format="%.1f"),
            # only on the watchlist table; Streamlit ignores config for absent columns
            "shares": st.column_config.NumberColumn("Shares", format="%d"),
            "position_inr": st.column_config.NumberColumn("Position", format="%.0f"),
            "cost_pct": st.column_config.NumberColumn("Cost %", format="%.2f"),
            # only on the intraday table
            "timeframe": st.column_config.TextColumn("TF", width="small"),
            "atr_pct": st.column_config.NumberColumn("ATR %", format="%.2f"),
            "red_line_gap_pct": st.column_config.NumberColumn("Red gap %", format="%.2f"),
            "checks_na": st.column_config.NumberColumn("n/a", format="%d"),
            "bars": st.column_config.NumberColumn("Bars", format="%d"),
            "cloud": st.column_config.CheckboxColumn("Cloud", disabled=True),
            "row_code": st.column_config.TextColumn("ST row", width="small"),
            "green_count": st.column_config.NumberColumn("Green", format="%d"),
            "rsi": st.column_config.NumberColumn("RSI", format="%.1f"),
            "rsi_state": st.column_config.TextColumn("RSI band", width="small"),
            "day_change_pct": st.column_config.NumberColumn("Day %", format="%.2f"),
            "aligned": st.column_config.NumberColumn("Aligned TFs", format="%d"),
            "best_tf": st.column_config.TextColumn("Best TF", width="small"),
        },
    )
    st.download_button("Download this table as CSV",
                       table.to_csv(index=False).encode("utf-8"),
                       file_name=filename, mime="text/csv")


def stock_link(symbol: str) -> str:
    return f"/Stock?symbol={symbol}"

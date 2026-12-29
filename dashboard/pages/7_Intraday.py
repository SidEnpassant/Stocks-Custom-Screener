"""Intraday tracking across every recorded timeframe (section 21).

Separate from every other page because the data behind it is different in kind: these
bars were recorded by this machine from a snapshot feed, not published by NSE, and the
rule shown on them has never been backtested. The page says so rather than letting the
table imply otherwise.

It reads a table the recorder precomputed. Scanning 750 symbols across eight
timeframes is about a minute and a half of work, which is not something to do while
someone waits for a page, so the recorder does it on a timer and this reads the answer.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pandas as pd
import streamlit as st

from dashboard.common import header, show_table
from scanner import bootstrap, intraday
from scanner.config import CFG

header("Intraday")

ALL_TF = intraday.timeframes()


@st.cache_data(ttl=120)
def _table(_bucket: int) -> tuple[pd.DataFrame, pd.Timestamp | None]:
    """Today's scan table, re-fetched from the cloud when running there.

    On a laptop the recorder writes straight to data/ and the fetch is a no-op. On
    Streamlit Community Cloud nothing writes to the container, so without pulling the
    published asset again the page would freeze at whatever it booted with.
    """
    if not intraday.scan_path().exists() or intraday.in_session():
        bootstrap.fetch_live()
    return intraday.latest_scan()


with st.expander("What this is, and what it is not", expanded=False):
    st.warning(
        "**Untested rule, recorded data.** The three Supertrends and the cloud were "
        "measured on daily candles. Nothing in this project has measured them on a "
        "5-minute candle, so a setup here carries no success rate, no backtest and no "
        "forward test.\n\n"
        f"The bars are built from NSE's live market-watch feed sampled every "
        f"{int(CFG.intraday.poll_seconds)}s. That is not tick data: a 1-minute bar "
        "holds about four samples, so its open and close are real but its high and "
        "low are only the extremes those samples caught — except where the feed's own "
        "running day high or low moved inside the bar, which is recovered exactly. "
        "The shorter the timeframe, the rougher the candle; 1m is the roughest."
    )

# a new bucket every two minutes, so the cache cannot outlive the data
table, built = _table(int(pd.Timestamp.now().timestamp() // 120))

if table.empty:
    st.info(
        "No scan table yet. The recorder writes one every "
        f"{int(CFG.intraday.scan_every_minutes)} minutes while the market is open "
        f"({CFG.intraday.session_start}–{CFG.intraday.session_end} IST, Mon–Fri)."
    )
    st.stop()

# -- freshness, stated plainly rather than implied ----------------------------------
now = pd.Timestamp(intraday.datetime.now(intraday.IST).replace(tzinfo=None))
age_min = (now - built).total_seconds() / 60.0 if built is not None else None
live = intraday.in_session()

cols = st.columns([1.3, 1, 1, 1])
cols[0].metric("Market", "Open" if live else "Closed")
cols[1].metric("Scan age", f"{age_min:.0f} min" if age_min is not None else "unknown")
cols[2].metric("Stocks", f"{table['symbol'].nunique():,}")
cols[3].metric("Timeframes", f"{table['timeframe'].nunique()}")

if age_min is not None and live and age_min > 3 * float(CFG.intraday.scan_every_minutes):
    st.error(
        f"This table is {age_min:.0f} minutes old while the market is open. The "
        "recorder has stopped, or the cloud has not published since it ran."
    )
elif not live:
    st.caption(
        "The market is shut, so this is where the session finished — which is what "
        "you want for planning tomorrow."
    )

view_mode = st.radio(
    "View", ["Across timeframes", "One timeframe"], horizontal=True,
    help="Across timeframes answers 'what is lining up'. One timeframe is the detail.",
)

# -- across timeframes: one row a stock, which is the decision view ------------------
if view_mode == "Across timeframes":
    st.caption(
        "One row a stock. **Aligned** counts the timeframes with all three Supertrends "
        "green — agreement across timeframes is the point of recording them all."
    )
    scored = table.dropna(subset=["score"])
    best = (scored.sort_values("score", ascending=False)
                  .groupby("symbol", as_index=False).first()
            if len(scored) else table.groupby("symbol", as_index=False).first())

    aligned = (table.assign(all_green=table["green_count"].eq(3))
                    .groupby("symbol")["all_green"].sum().rename("aligned"))
    greens = (table.pivot_table(index="symbol", columns="timeframe",
                                values="green_count", aggfunc="first")
                   .reindex(columns=ALL_TF))

    wide = (best[["symbol", "close", "day_change_pct", "setup", "group", "score",
                  "rsi", "rsi_state", "timeframe"]]
            .rename(columns={"timeframe": "best_tf"})
            .merge(aligned, on="symbol")
            .merge(greens, on="symbol")
            .sort_values(["aligned", "score"], ascending=[False, False]))

    left, mid, right = st.columns(3)
    min_aligned = left.select_slider("Minimum aligned timeframes",
                                     list(range(0, len(ALL_TF) + 1)), value=0)
    bands = mid.multiselect("RSI band", ["oversold", "neutral", "overbought", ""],
                            default=["oversold", "neutral", "overbought", ""],
                            format_func=lambda b: b or "not enough bars")
    only_up = right.checkbox("Up on the day only", value=False)

    shown = wide[wide["aligned"] >= min_aligned]
    shown = shown[shown["rsi_state"].isin(bands)]
    if only_up:
        shown = shown[shown["day_change_pct"] > 0]

    st.caption(f"{len(shown):,} of {len(wide):,} stocks. "
               f"Columns {', '.join(ALL_TF)} are Supertrends green on that timeframe.")
    show_table(shown, filename="intraday_across_timeframes.csv")

# -- one timeframe: every stock, every column ----------------------------------------
else:
    timeframe = st.radio("Timeframe", ALL_TF, horizontal=True,
                         index=ALL_TF.index("5m") if "5m" in ALL_TF else 0)
    part = table[table["timeframe"] == timeframe]
    if part.empty:
        st.info(f"Nothing recorded on {timeframe} yet.")
        st.stop()

    without_cloud = int((~part["cloud"]).sum())
    if without_cloud:
        st.info(
            f"{without_cloud:,} of {len(part):,} rows have no cloud yet — "
            f"{intraday.min_bars()} bars are needed for it against "
            f"{intraday.min_bars_supertrend()} for the Supertrends. Those rows carry "
            "the Supertrend half only, and no score."
        )

    left, mid, right = st.columns(3)
    groups = sorted(part["group"].dropna().unique())
    pick = left.multiselect("Groups", groups, default=groups)
    greens = mid.select_slider("Supertrends green", [0, 1, 2, 3], value=0)
    bands = right.multiselect("RSI band", ["oversold", "neutral", "overbought", ""],
                              default=["oversold", "neutral", "overbought", ""],
                              format_func=lambda b: b or "not enough bars")

    shown = part[part["group"].isin(pick)
                 & (part["green_count"] >= greens)
                 & part["rsi_state"].isin(bands)]
    st.caption(f"{len(shown):,} of {len(part):,} stocks on {timeframe}.")
    show_table(shown.drop(columns=["built_at"], errors="ignore"),
               filename=f"intraday_{timeframe}.csv")

    with st.expander("One stock's bars"):
        if len(shown):
            symbol = st.selectbox("Symbol", list(shown["symbol"]))
            frame = intraday.bars(symbol, timeframe)
            st.caption(f"{len(frame):,} bars on {timeframe}. "
                       "Open and close are sampled prices; see the note at the top "
                       "for what the high and low mean.")
            st.dataframe(frame.tail(120), width="stretch", hide_index=True)

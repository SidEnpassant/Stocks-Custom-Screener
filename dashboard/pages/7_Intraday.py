"""Live intraday tracking across all nine timeframes (section 21).

Separate from every other page because the data behind it is different in kind: these
bars were recorded by this machine, not published by NSE, and the rule shown on them has
never been backtested. The page says so rather than letting the table imply otherwise.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pandas as pd
import streamlit as st

from dashboard.common import header, show_table
from scanner import intraday
from scanner.config import CFG

header("Intraday")

st.warning(
    "**Untested rule, recorded data.** The three Supertrends and the cloud were measured "
    "on daily candles. Nothing in this project has ever measured them on a 5-minute "
    "candle, so a setup here carries no success rate, no backtest and no forward test. "
    "The bars are sampled from NSE's live market-watch feed every "
    f"{int(CFG.intraday.poll_seconds)}s, not taken from exchange bar files, so a move "
    "between two samples is not in them."
)


@st.cache_data(ttl=30, show_spinner=False)
def _ticks(_bust: int) -> pd.DataFrame:
    return intraday.ticks()


@st.cache_data(ttl=30, show_spinner=False)
def _scan(_bust: int, timeframe: str) -> pd.DataFrame:
    return intraday.scan(timeframe, source=intraday.ticks())


bust = int(st.session_state.get("intraday_bust", 0))
left, right = st.columns([3, 1])
with left:
    st.caption("Recording is a separate process: `python -m scanner.intraday` "
               "during market hours. This page reads what it has written.")
with right:
    if st.button("Sample now", width="stretch",
                 help="Takes one live sample immediately and adds it to today's file."):
        with st.spinner("Asking NSE..."):
            try:
                written = intraday.record()
                st.session_state["intraday_bust"] = bust + 1
                st.success(f"{written} rows stored.")
                st.cache_data.clear()
                st.rerun()
            except Exception as exc:
                st.error(f"Sample failed: {exc}")

ticks = _ticks(bust)
if ticks.empty:
    st.info(
        "Nothing recorded yet. Start the recorder during market hours "
        "(09:15-15:30 IST, Mon-Fri) with `python -m scanner.intraday`, or press "
        "**Sample now** to store a single snapshot."
    )
    st.stop()

# the question this answers: "the market is open, why is nothing moving?" -- almost
# always because the recorder is not running, which the page cannot do for itself
last = ticks["ts"].max()
stale_after = pd.Timedelta(seconds=int(CFG.intraday.poll_seconds) * 3)
if intraday.in_session() and (pd.Timestamp.now() - last) > stale_after:
    st.error(
        f"**The market is open and nothing is being recorded.** The last sample was "
        f"{last:%H:%M:%S}. This page only reads what the recorder writes -- start it "
        "with `run_intraday.bat`, or press **Sample now** for a single snapshot."
    )

sessions = sorted(ticks["ts"].dt.date.unique())
st.caption(
    f"{len(ticks):,} samples | {ticks['symbol'].nunique():,} symbols | "
    f"{len(sessions)} session(s), {sessions[0]} to {sessions[-1]} | "
    f"last sample {ticks['ts'].max():%Y-%m-%d %H:%M:%S} IST"
)

# -- what each timeframe can and cannot show yet ------------------------------------

st.subheader("Timeframe readiness")
st.caption(
    f"The two halves of the method need very different histories. The three "
    f"Supertrends need {intraday.min_bars_supertrend()} bars; the cloud needs "
    f"{intraday.min_bars()}, because Ichimoku looks 52 back and 26 forward. So every "
    "timeframe answers \"how many Supertrends are green\" within days, while its cloud "
    "can be weeks away. Days assume recording continues every session."
)
cover = pd.DataFrame([intraday.coverage(tf, source=ticks)
                      for tf in intraday.timeframes()])
st.dataframe(
    cover[["timeframe", "bars", "supertrends", "days_to_supertrend",
           "cloud", "days_to_cloud", "bars_per_day"]].rename(columns={
               "timeframe": "TF", "bars": "Bars", "supertrends": "Supertrends",
               "days_to_supertrend": "ST in (days)", "cloud": "Cloud",
               "days_to_cloud": "Cloud in (days)", "bars_per_day": "Bars/session"}),
    hide_index=True, width="stretch",
    column_config={
        "Supertrends": st.column_config.CheckboxColumn("Supertrends", disabled=True),
        "Cloud": st.column_config.CheckboxColumn("Cloud", disabled=True),
    },
)

ready = [row["timeframe"] for _, row in cover.iterrows() if row["ready"]]
if not ready:
    soonest = int(cover["days_to_supertrend"].min())
    st.info(
        f"No timeframe has the {intraday.min_bars_supertrend()} bars the Supertrends "
        f"need yet. The first becomes readable after about {soonest} more session(s) "
        "of recording."
    )
    st.stop()

# -- the scan on one timeframe -------------------------------------------------------

st.divider()
st.subheader("Live state map")
labels = {row["timeframe"]: (row["timeframe"] if row["cloud"]
                            else f"{row['timeframe']} (no cloud)")
          for _, row in cover.iterrows()}
timeframe = st.radio("Timeframe", ready, horizontal=True,
                     format_func=lambda tf: labels.get(tf, tf),
                     help="Every timeframe with enough bars for the Supertrends. "
                          "'(no cloud)' means the Ichimoku half is still filling, so "
                          "those rows carry the Supertrend state and no score.")

if not cover.set_index("timeframe").loc[timeframe, "cloud"]:
    days = int(cover.set_index("timeframe").loc[timeframe, "days_to_cloud"])
    st.info(
        f"**{timeframe} has no cloud yet** -- about {days} more session(s) of recording. "
        "Until then these rows show the Supertrend half of the method only: how many of "
        "the three are green and how far the red one is. There is no state map cell and "
        "no score, because both need the cloud, and neither is guessed."
    )

table = _scan(bust, timeframe)
if table.empty:
    st.info(f"No symbol has {intraday.min_bars_supertrend()} bars on {timeframe} yet.")
    st.stop()

groups = sorted(table["group"].unique())
pick = st.multiselect("Groups", groups, default=groups,
                      help="The same setup groups as the daily state map.")
view = table[table["group"].isin(pick)] if pick else table

greens = st.select_slider("Supertrends green", [0, 1, 2, 3], value=0,
                          help="The owner's own filter: two green with the third "
                               "about to turn. Works on every timeframe, cloud or not.")
view = view[view["green_count"] >= greens]

if view["cloud"].any():
    min_score = st.slider("Minimum score", 0, 100, 0, step=5,
                          help="Only rows that have a cloud carry a score; "
                               "rows without one are never hidden by this.")
    view = view[(view["score"] >= min_score) | (~view["cloud"])]

with_cloud = int(view["cloud"].sum())
st.caption(
    f"{len(view):,} of {len(table):,} symbols on {timeframe}; {with_cloud:,} have a "
    f"cloud and a score, {len(view) - with_cloud:,} have the Supertrends only. Score "
    "uses the same weights as the daily scan, with the market component neutral: no "
    "intraday index series is recorded.")

# no link to the Stock page on purpose: that page draws daily candles, which would
# quietly answer a different question than the row the reader clicked.
show_table(view, filename=f"intraday_{timeframe}_{sessions[-1]}.csv")

with st.expander("One symbol's bars"):
    symbol = st.selectbox("Symbol", list(view["symbol"]) or list(table["symbol"]))
    frame = intraday.bars(symbol, timeframe, source=ticks)
    st.caption(f"{len(frame)} bars on {timeframe}, built from recorded samples.")
    if not frame.empty:
        st.line_chart(frame.set_index("ts")["close"], height=240)
        st.dataframe(frame.tail(30), hide_index=True, width="stretch")

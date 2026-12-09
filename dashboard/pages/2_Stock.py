"""One stock: chart, state card, numbers and its own match history (spec 12, page 2)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pandas as pd
import streamlit as st

from dashboard.charts import stock_chart
from dashboard.common import (_stamp, available_dates, header, load_match_history,
                              load_results, load_stock)
from scanner import research_queue
from scanner.checks import CHECK_NAMES
from scanner.states import SETUPS, name_of

header("Stock")

dates = available_dates()
if not dates:
    st.info("No scan results yet.")
    st.stop()

results = load_results(_stamp(), dates[0])
symbols = sorted(results["symbol"].dropna().astype(str)) if not results.empty else []
wanted = st.query_params.get("symbol")
index = symbols.index(wanted) if wanted in symbols else 0
symbol = st.selectbox("Symbol", symbols, index=index) if symbols else None
if not symbol:
    st.stop()
st.query_params["symbol"] = symbol

row = results.loc[results["symbol"] == symbol]
row = row.iloc[0] if not row.empty else None
history = load_stock(_stamp(), symbol)
if history.empty:
    st.error(f"No stored history for {symbol}.")
    st.stop()

# -- state card
if row is not None:
    code = str(row["state_code"])
    setup = str(row["base_setup"]) if pd.notna(row.get("base_setup")) else code
    risk = SETUPS.get(setup, ("", "", ""))[2]
    columns = st.columns([2, 1, 1, 1, 1])
    columns[0].markdown(f"### {symbol} - {row.get('name') or ''}")
    columns[1].metric("Setup", code, help=name_of(code))
    columns[2].metric("Score", f"{row['score']:.1f}" if pd.notna(row["score"]) else "-")
    columns[3].metric("Close", f"{row['close']:.2f}",
                      f"{row['change_pct']:+.2f}%" if pd.notna(row["change_pct"]) else None)
    columns[4].metric("Risk", risk or "-")

    why = []
    gap = row.get("red_line_gap_pct")
    why.append(f"**{int(row['green_count']) if 'green_count' in row else '?'}** of 3 "
               f"Supertrends green ({row['row_code']})"
               if "green_count" in row else f"Supertrend row **{row['row_code']}**")
    if pd.notna(gap):
        why.append(f"the red line is **{gap:.2f}%** above the close")
    dist = row.get("dist_top_pct")
    if pd.notna(dist):
        side = "above" if dist < 0 else "below"
        why.append(f"the cloud top is **{abs(dist):.2f}% {side}** the close "
                   f"({row['col_code']})")
    if pd.notna(row.get("streak")):
        why.append(f"in this state for **{int(row['streak'])}** scan(s)")
    st.markdown("Why: " + ", ".join(why) + ".")

    reasons = row.get("reject_reasons")
    if isinstance(reasons, (list, tuple)) and len(reasons):
        st.error("Rejected: " + ", ".join(reasons)
                 + (f" (would have been {row['base_setup']})"
                    if pd.notna(row.get("base_setup")) else ""))
    flags = row.get("flags")
    if isinstance(flags, (list, tuple)) and len(flags):
        st.info("Flags: " + ", ".join(flags))

    # -- the six checks
    st.subheader("Checklist")
    check_columns = st.columns(6)
    for n, column in enumerate(check_columns, start=1):
        value = row.get(f"chk{n}")
        auto = ((n == 5 and setup not in {"A", "B", "C", "I", "J"})
                or (n == 6 and setup not in {"D", "E"}))
        mark = "n/a" if auto else ("pass" if bool(value) else "FAIL")
        column.metric(f"{n}. {CHECK_NAMES[n]}", mark)
    st.caption(f"{int(row['checks_passed'])} of 6 passed. Checks shown as n/a do not "
               f"apply to this setup and count as passed (spec 9.1).")

# -- chart
st.subheader("Chart")
controls = st.columns([1, 1, 3])
months = controls[0].selectbox("Window", [3, 6, 12, 24, 36], index=2,
                               format_func=lambda m: f"{m} months")
show_lines = controls[1].checkbox("Tenkan / Kijun", value=False)

matches = load_match_history(_stamp())
mine = matches.loc[matches["symbol"] == symbol] if not matches.empty else pd.DataFrame()
st.plotly_chart(
    stock_chart(history, months=months, show_lines=show_lines,
                match_dates=list(mine["date"]) if not mine.empty else None),
    width="stretch", config={"scrollZoom": True})
st.caption("Indicators are computed on the whole history and only the tail is drawn, "
           "so the values match what the scan used.")

if row is not None:
    st.link_button("Open in TradingView", str(row["tv_url"]))

# -- the numbers
if row is not None:
    with st.expander("Every stored number for this stock"):
        st.dataframe(pd.DataFrame({"field": row.index, "value": row.astype(str).values}),
                     width="stretch", hide_index=True, height=520)

# -- this stock's past matches and how they went
st.subheader("Past matches and their outcomes")
if mine.empty:
    st.info("No past matches recorded yet. This fills in as scans accumulate - it is "
            "the forward test, not a backtest.")
else:
    columns = ["date", "state_code", "close", "score", "ret_5d", "ret_10d", "ret_20d",
               "max_gain_20d", "max_drop_20d", "hit_10pct_before_stop"]
    st.dataframe(mine[[c for c in columns if c in mine.columns]].sort_values(
        "date", ascending=False), width="stretch", hide_index=True)

# -- Claude research (spec 16)
st.divider()
st.subheader("Claude research")

queued = {r.key: r for r in research_queue.load()}
scan_date = dates[0]
mine_key = (symbol.upper(), scan_date)
existing = queued.get(mine_key)

left, right = st.columns([1, 2])
with left:
    if existing is None:
        if st.button("Request Claude research", type="primary", width="stretch"):
            research_queue.add(symbol, str(row["isin"]) if row is not None else "",
                               scan_date,
                               str(row["state_code"]) if row is not None else "")
            st.rerun()
    elif existing.status == research_queue.PENDING:
        st.info("Queued and waiting.")
        if st.button("Remove from the queue", width="stretch"):
            research_queue.remove(symbol, scan_date)
            st.rerun()
    elif existing.status == research_queue.DONE:
        st.success("Researched.")
    else:
        st.error(f"Failed: {existing.error or 'unknown'}")
        if st.button("Queue it again", width="stretch"):
            research_queue.remove(symbol, scan_date)
            research_queue.add(symbol, str(row["isin"]) if row is not None else "",
                               scan_date,
                               str(row["state_code"]) if row is not None else "")
            st.rerun()

with right:
    waiting = research_queue.pending()
    if waiting:
        st.caption(
            f"{len(waiting)} stock(s) waiting: "
            + ", ".join(f"{r.symbol} ({r.scan_date})" for r in waiting[:12])
            + ". Open Claude in this project folder and say **\"research my picks\"**."
        )
    else:
        st.caption("Nothing waiting. Queue a stock and then tell Claude "
                   "**\"research my picks\"** in this folder.")

reports = research_queue.reports_for(symbol)
if reports:
    newest = reports[0]
    st.markdown(f"#### Analysis - {research_queue.report_date(newest)}")
    st.markdown(newest.read_text(encoding="utf-8"))
    if len(reports) > 1:
        st.markdown("#### Older reports")
        for path in reports[1:]:
            with st.expander(f"{research_queue.report_date(path)}"):
                st.markdown(path.read_text(encoding="utf-8"))
else:
    st.caption(f"No report for {symbol} yet. Reports are written to "
               f"`research/reports/<scan date>/{symbol.upper()}.md`.")

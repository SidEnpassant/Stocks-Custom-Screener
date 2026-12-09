"""Simulation: the same signals with real money and real costs (spec 12, page 6)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import streamlit as st

from dashboard.charts import equity_chart
from dashboard.common import _stamp, header, load_csv
from scanner.config import BACKTEST, CFG

header("Simulation")

trades = load_csv(_stamp(), "trades.csv")
equity = load_csv(_stamp(), "equity_curve.csv")
report = BACKTEST / "REPORT_SIMULATION.md"

if trades.empty:
    st.info("No simulation has been run yet. Use the button on the Backtest page.")
    st.stop()

wins = int((trades["pnl_inr"] > 0).sum())
start = float(CFG.simulation.start_capital_inr)
end = start + float(trades["pnl_inr"].sum())

st.subheader("Out of 100 trades")
columns = st.columns(5)
columns[0].metric("Trades", len(trades))
columns[1].metric("Profitable per 100", f"{wins / len(trades) * 100:.0f}")
columns[2].metric("Final capital", f"Rs {end:,.0f}",
                  f"{(end / start - 1) * 100:+.1f}%")
columns[3].metric("Costs paid", f"Rs {trades['costs_inr'].sum():,.0f}")
columns[4].metric("Avg holding days", f"{trades['holding_days'].mean():.0f}")

if end < start:
    st.error(
        f"This lost money: Rs {start:,.0f} became Rs {end:,.0f}. The signal study on "
        f"the Backtest page looks better than this because it caps every trade at "
        f"{CFG.backtest.max_days} days, while the exit rule here holds until the slow "
        f"Supertrend breaks - about "
        f"{trades['holding_days'].mean():.0f} days on average. Same signals, longer "
        f"holds, worse result."
    )

if not equity.empty:
    equity = equity.copy()
    equity["date"] = equity["date"].astype("datetime64[ns]")
    st.subheader("Equity and drawdown")
    st.plotly_chart(equity_chart(equity), width="stretch")

st.subheader("By setup")
by_setup = trades.groupby("setup").agg(
    trades=("pnl_inr", "size"),
    profit_per_100=("pnl_inr", lambda s: round((s > 0).mean() * 100, 1)),
    total_pnl_inr=("pnl_inr", "sum"),
    avg_result_pct=("result_pct", "mean"),
).reset_index().sort_values("total_pnl_inr", ascending=False)
st.dataframe(by_setup.round(2), width="stretch", hide_index=True)

st.subheader("By bucket")
by_bucket = trades.groupby("bucket").agg(
    trades=("pnl_inr", "size"),
    profit_per_100=("pnl_inr", lambda s: round((s > 0).mean() * 100, 1)),
    total_pnl_inr=("pnl_inr", "sum"),
    avg_result_pct=("result_pct", "mean"),
).reset_index().sort_values("total_pnl_inr", ascending=False)
st.dataframe(by_bucket.round(2), width="stretch", hide_index=True)

if report.exists():
    with st.expander("The full written report, luck check included"):
        st.markdown(report.read_text(encoding="utf-8"))

st.subheader("Every trade")
st.dataframe(trades.sort_values("entry_date", ascending=False), width="stretch",
             hide_index=True)
st.download_button("Download the trade list as CSV",
                   trades.to_csv(index=False).encode("utf-8"),
                   file_name="trades.csv", mime="text/csv")

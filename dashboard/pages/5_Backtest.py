"""Backtest: the signal study and the parameter sweep (spec 12, page 5)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import streamlit as st

from dashboard.common import _stamp, header, load_backtest
from scanner.config import BACKTEST, CFG, ROOT

header("Backtest")

summary = load_backtest(_stamp(), "summary")
sweep = load_backtest(_stamp(), "sweep")
report = BACKTEST / "REPORT.md"

if summary.empty:
    st.info("No backtest has been run yet. Use the button at the bottom of this page.")
else:
    cohorts = load_backtest(_stamp(), "cohorts")
    if not cohorts.empty:
        st.subheader("Which signals were worth acting on")
        st.dataframe(cohorts, width="stretch", hide_index=True)
        st.caption("Each row is a filter, scored on the in-sample half and then on the "
                   "out-of-sample half it was not chosen on. `held_up` is true only "
                   "when both are positive. The last row is `[conviction]` in "
                   "config.toml - the rule the Today page offers - and the rows above "
                   "it are its clauses, so you can see which one carries the result.")

    st.subheader("Per setup")
    st.dataframe(summary, width="stretch", hide_index=True)
    st.caption("`avg_result_after_costs` uses the flat "
               f"{CFG.backtest.cost_round_trip_pct}% approximation. The Simulation page "
               "charges the real cost table instead.")

    signals = load_backtest(_stamp(), "signals")
    if not signals.empty:
        from scanner.backtest import summarise

        st.subheader("By bucket")
        st.dataframe(summarise(signals, by=["bucket"]), width="stretch",
                     hide_index=True)
        st.caption("Penny and SME fills stay optimistic even with slippage.")
        if "regime" in signals.columns:
            st.subheader("By market regime")
            st.dataframe(summarise(signals, by=["regime"]), width="stretch",
                         hide_index=True)
            st.caption("`above` means the Nifty 50 closed above its own cloud top on "
                       "the signal day. In phase 3 this mattered far more than any "
                       "parameter.")

if not sweep.empty:
    st.subheader("Parameter sweep")
    best = sweep.iloc[0]
    positive = int((sweep["out_avg_result_after_costs"] > 0).sum())
    correlation = sweep["in_avg_result_after_costs"].corr(
        sweep["out_avg_result_after_costs"])
    columns = st.columns(3)
    columns[0].metric("Best in-sample cell",
                      f"fresh {int(best['fresh_flip'])}, near {best['near_pct']:g}%",
                      f"{best['in_avg_result_after_costs']:+.3f}% per trade")
    columns[1].metric("That cell out-of-sample",
                      f"{best['out_avg_result_after_costs']:+.3f}% per trade")
    columns[2].metric("Cells positive out-of-sample", f"{positive} of {len(sweep)}")
    if positive == 0:
        st.error(
            f"No cell was positive out-of-sample, and the in-sample to out-of-sample "
            f"correlation is {correlation:.2f}. The in-sample ranking is noise, so "
            f"changing `fresh_flip` or `near_pct` on this evidence would be "
            f"overfitting. `config.toml` is left alone."
        )
    st.dataframe(sweep, width="stretch", hide_index=True)

if report.exists():
    with st.expander("The full written report"):
        st.markdown(report.read_text(encoding="utf-8"))

st.divider()
st.warning("Re-running the study takes several minutes and uses no network.")
if st.button("Re-run the backtest with the current config"):
    with st.spinner("Running the signal study and the 16-cell sweep."):
        finished = subprocess.run(
            [sys.executable, "-c",
             "from scanner import backtest, simulate;"
             "r, p = backtest.run_and_report();"
             "simulate.run_and_report(r.signals);"
             "print('done', p)"],
            cwd=ROOT, capture_output=True, text=True, timeout=60 * 60)
    st.cache_data.clear()
    (st.success if finished.returncode == 0 else st.error)(
        "Done." if finished.returncode == 0 else "Failed.")
    with st.expander("Output"):
        st.code(((finished.stdout or "") + (finished.stderr or ""))[-4000:])

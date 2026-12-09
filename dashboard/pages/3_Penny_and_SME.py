"""Penny and SME, pre-filtered, with the extra columns (spec 12, page 3)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pandas as pd
import streamlit as st

from dashboard.common import (_stamp, available_dates, header, load_results,
                              match_table, show_table, shown_only)

header("Penny and SME")

st.warning(
    "These are the riskiest names here. Thin order books, circuits and operator "
    "activity make every backtest number for them optimistic, slippage included. "
    "Phase 3's study put penny setups among the worst performers."
)

dates = available_dates()
if not dates:
    st.info("No scan results yet.")
    st.stop()

chosen = st.selectbox("Scan date", dates, index=0)
results = load_results(_stamp(), chosen)
if results.empty:
    st.stop()


def has_flag(row, flag: str) -> bool:
    return flag in row if isinstance(row, (list, tuple)) else False


penny = results["flags"].map(lambda v: has_flag(v, "PENNY"))
sme = results["board"] == "SME"
shown = shown_only(results)
subset = shown.loc[penny.reindex(shown.index, fill_value=False)
                   | (shown["board"] == "SME")].copy()

which = st.radio("Show", ["Both", "Penny only", "SME only"], horizontal=True)
if which == "Penny only":
    subset = subset.loc[penny.reindex(subset.index, fill_value=False)]
elif which == "SME only":
    subset = subset.loc[subset["board"] == "SME"]

if subset.empty:
    st.info("Nothing in this list today.")
    st.stop()

columns = st.columns(4)
columns[0].metric("Penny", int(penny.sum()))
columns[1].metric("SME", int(sme.sum()))
columns[2].metric("Shown here", len(subset))
columns[3].metric("Main-group", int((subset["group"] == "Main").sum()))


def flag_value(row, prefix: str) -> str:
    if not isinstance(row, (list, tuple)):
        return ""
    for flag in row:
        if str(flag).startswith(prefix):
            return str(flag).split(":", 1)[-1]
    return ""


extra = pd.DataFrame(
    {
        "band": subset["flags"].map(lambda v: flag_value(v, "BAND:")),
        "uc_days": subset["flags"].map(lambda v: flag_value(v, "UC_DAYS:")),
        "t2t": subset["flags"].map(lambda v: "yes" if has_flag(v, "T2T") else ""),
        "surveillance": subset["flags"].map(
            lambda v: ", ".join(f for f in v if str(f).startswith(("ASM:", "GSM:", "SURV")))
            if isinstance(v, (list, tuple)) else ""),
        "lot_size": subset["lot_size"],
        "one_lot_inr": (subset["lot_size"].fillna(1) * subset["close"]).round(0),
    },
    index=subset.index,
)
table = pd.concat([match_table(subset), extra], axis=1).sort_values(
    "score", ascending=False)
show_table(table, filename=f"penny_sme_{chosen}.csv")
st.caption("`one_lot_inr` is what a single SME lot costs - compare it with your "
           f"Rs {int(subset['close'].max()):,} budget per slot before taking one.")

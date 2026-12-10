"""Streamlit entry point (spec 12). Run with `run_dashboard.bat`.

Streamlit discovers the numbered files in `pages/` by itself, so this file holds the
landing page: the header, the catch-up offer and where to go next.
"""

from __future__ import annotations

import sys
from pathlib import Path

# the project root, so `import scanner` works when Streamlit runs this file directly
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import streamlit as st

from dashboard.common import catch_up_on_open, header, load_results, shown_only, _stamp, tiles
from scanner.config import CFG

summary = header("NSE Supertrend + Ichimoku scanner")
catch_up_on_open()

results = load_results(_stamp())
if results.empty:
    st.info("No scan results yet. Press **Refresh data** above, or run "
            "`run_scan.bat`.")
else:
    tiles(shown_only(results))

st.divider()
left, right = st.columns(2)
with left:
    st.subheader("Where to look")
    st.markdown(
        "- **Today** - every match, with filters and a CSV download. It opens on "
        "the high-conviction list; untick that box to see all of them.\n"
        "- **Stock** - one stock's chart, state and history.\n"
        "- **Penny and SME** - the same table, pre-filtered, with lot sizes.\n"
        "- **History** - how past matches actually turned out, measured through the "
        "live scan path. Dates scanned on the evening they happened are a real "
        "forward test; the ones loaded retrospectively at setup are not.\n"
        "- **Backtest** - the signal study and the parameter sweep.\n"
        "- **Simulation** - the same signals with real money and real costs."
    )
with right:
    st.subheader("Settings in use")
    trio = ", ".join(f"({int(a)},{b:g})" for a, b in CFG.supertrend.trio)
    st.markdown(
        f"- Supertrends **{trio}**\n"
        f"- Ichimoku **{CFG.ichimoku.conversion}, {CFG.ichimoku.base}, "
        f"{CFG.ichimoku.span_b}**, plot offset **{CFG.ichimoku.plot_offset}**\n"
        f"- Fresh flip **{CFG.windows.fresh_flip_candles}** candles, fresh breakout "
        f"**{CFG.windows.fresh_breakout_candles}**\n"
        f"- Near **{CFG.distance.near_pct}%** or **{CFG.distance.near_atr} x ATR**, "
        f"whichever is smaller\n"
        f"- Every threshold lives in `config.toml`."
    )

st.divider()
st.caption(
    "This is a screener, not a buy signal. Phase 3's study found no out-of-sample edge "
    "over 2023-2026: see the Backtest page before acting on anything here."
)

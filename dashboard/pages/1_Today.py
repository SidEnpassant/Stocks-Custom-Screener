"""Today: every match, filterable and downloadable (spec 12, page 1)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import streamlit as st

from dashboard.common import (_stamp, available_dates, filters, header, load_results,
                              match_table, show_table,
                              shown_only, tiles)

header("Today")

dates = available_dates()
if not dates:
    st.info("No scan results yet. Press **Refresh data** above.")
    st.stop()

chosen = st.selectbox("Scan date", dates, index=0,
                      help="Older dates are kept so you can look back.")
results = load_results(_stamp(), chosen)
if results.empty:
    st.warning(f"No results stored for {chosen}.")
    st.stop()

tiles(shown_only(results))
st.divider()

shown = filters(results, key="today")
st.caption(f"{len(shown):,} of {len(results):,} securities match these filters. "
           f"Sorted by group, then score - click any column to re-sort.")

order = {"Main": 0, "Trend running": 1, "Watch": 2, "Warnings": 3}
shown = shown.assign(_order=shown["group"].map(order).fillna(9)).sort_values(
    ["_order", "score"], ascending=[True, False])
show_table(match_table(shown), filename=f"matches_{chosen}.csv")

st.divider()
with st.expander("Rejected securities and why"):
    rejected = results.loc[results["state_code"] == "rejected"]
    if rejected.empty:
        st.write("None.")
    else:
        table = rejected.assign(
            reasons=rejected["reject_reasons"].map(
                lambda v: ", ".join(v) if isinstance(v, (list, tuple)) else ""),
            would_have_been=rejected["base_setup"],
        )[["symbol", "close", "turnover_avg20", "would_have_been", "reasons"]]
        st.caption("Rejected stocks are stored but never shown in a group "
                   "(spec 8.5). The commonest reason is the liquidity floor.")
        st.dataframe(table.sort_values("turnover_avg20", ascending=False),
                     width="stretch", hide_index=True)

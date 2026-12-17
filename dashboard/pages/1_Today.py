"""Today: every match, filterable and downloadable (spec 12, page 1)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import streamlit as st

from scanner.config import CFG

from dashboard.common import (_stamp, available_dates, conviction_note,
                              conviction_only, filters, header, load_results,
                              match_table, nifty_above_cloud, show_table,
                              shown_only, tiles, watchlist, watchlist_note)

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

label = str(CFG.conviction.label)
only_conviction = st.checkbox(
    f"{label.capitalize()} only", value=True, key="today_conviction",
    help="config.toml's [conviction] rule: the one filter in the study that was "
         "positive on both halves of the data. Uncheck to see every match.")

if only_conviction:
    picked = conviction_only(shown, chosen)
    st.caption(f"{len(picked):,} of {len(shown):,} filtered securities pass the "
               f"{label} rule: setups {' '.join(str(s) for s in CFG.conviction.setups)}, "
               f"no {', '.join(str(b) for b in CFG.conviction.exclude_buckets)}, "
               f"Nifty above its own cloud. Sorted by {CFG.conviction.sort_by} - "
               "distance below the 1-year high - so the stocks nearest their highs "
               "come first, which is the ordering the study measured.")
    st.caption(conviction_note(_stamp()))
    if picked.empty and nifty_above_cloud(chosen) is not True:
        st.warning("The Nifty 50 was **not above its own cloud** on this date, so the "
                   "rule shows nothing. Over 2023-2026 the same signals averaged a "
                   "loss in that regime - see the Backtest page.")

    top = watchlist(picked)
    if not top.empty:
        st.subheader(f"Top {int(CFG.watchlist.size)}")
        st.caption("The head of the same list, in the same order - not a second "
                   "opinion, and not advice. " + watchlist_note())
        priced_out = int((top["shares"] == 0).sum())
        if priced_out:
            st.caption(f"{priced_out} of {len(top)} close above one slot, so an even "
                       "split buys no shares at all. Holding those means fewer, larger "
                       "positions - which is also the cheaper side of the cost table.")
        table = match_table(top).assign(
            shares=top["shares"].to_numpy(),
            position_inr=top["position_inr"].to_numpy(),
            cost_pct=top["cost_pct"].to_numpy())
        # the affordability columns are the point of this table, so they go up front
        front = ["symbol", "close", "shares", "position_inr", "cost_pct"]
        table = table[front + [c for c in table.columns if c not in front]]
        show_table(table, filename=f"watchlist_{chosen}.csv")
        st.divider()

    shown = picked
else:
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

"""History: how past matches actually turned out (spec 12, page 4).

Every row is a match the scanner produced for a date, measured afterwards through the
live scan path rather than the backtest's vectorized one -- so the two agreeing is a
cross-check worth having.

It becomes a true FORWARD test only for dates scanned on the evening they happened.
The dates loaded by `--scan-dates` at setup were scanned retrospectively; they use the
same data the backtest does and carry the same hindsight. The page says which is which.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import streamlit as st

import pandas as pd

from dashboard.common import _stamp, header, load_match_history
from scanner import forward
from scanner.config import CFG
from scanner.history import per_setup_record
from scanner.states import SETUPS, name_of

header("History")

# ---------------------------------------------------------------- the forward test
st.subheader("Forward test")
card = forward.scorecard()
if not card["picks"]:
    st.info("The forward test starts with the next evening scan. Each one appends what "
            "the high-conviction rule picked, and nothing ever rewrites those rows.")
else:
    columns = st.columns(5)
    columns[0].metric("Picks recorded", f"{card['picks']:,}")
    columns[1].metric("Settled", f"{card['resolved']:,}")
    columns[2].metric("Still pending", f"{card['pending']:,}")
    columns[3].metric("Scan dates", card["dates"])
    columns[4].metric("Weeks running", f"{card['weeks']:.1f} / {card['weeks_target']}")

    expected = card["expectation"]
    if card["resolved"] >= int(CFG.forward_test.min_resolved) and "successes_per_100" in card:
        rows = [{"": "forward test (live)",
                 "picks": card["resolved"],
                 "made money per 100": card["wins_per_100"],
                 "reached +10% first per 100": card["successes_per_100"],
                 "avg result after costs %": card["avg_result_after_costs"]}]
        if expected:
            rows.append({"": "what the study measured",
                         "picks": expected["out_signals"],
                         "made money per 100": None,
                         "reached +10% first per 100": expected["successes_per_100"],
                         "avg result after costs %": expected["avg_result_after_costs"]})
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
        st.caption(
            f"Best settled pick {card['best']:+.2f}%, worst {card['worst']:+.2f}%. "
            "**The two rates are different questions.** There is no profit-taking "
            "exit, so a pick can touch +10% and still exit below the entry once the "
            "slow Supertrend gives way - which is why *made money* is the column to "
            "read, and why the study's row leaves it blank: the backtest reported "
            "only the +10% rate. The study's row is the out-of-sample half of the "
            "backtest, which is what this is testing.")
    else:
        need = int(CFG.forward_test.min_resolved)
        st.warning(
            f"**{card['resolved']} of {need} settled picks**, "
            f"{card['weeks']:.1f} of {card['weeks_target']} weeks. No live rate is "
            "shown yet, on purpose: a pick counts only once its full 20-session window "
            "has passed, and a handful of early ones would say nothing. The study "
            + (f"measured {expected['successes_per_100']:.0f} of 100 reaching +10% "
               f"first and {expected['avg_result_after_costs']:+.2f}% per trade - "
               "that is the number this record has to beat or break."
               if expected else "has no measured row for this rule yet.")
        )
    if len(card["rules"]) > 1:
        st.warning("The rule changed while the test was running, so these rows are not "
                   "one experiment: " + " / ".join(card["rules"]))

    picks = forward.load()
    with st.expander(f"Every forward-test pick ({len(picks):,})"):
        st.dataframe(picks.sort_values(["signal_date", "room_pct"],
                                       ascending=[False, True]),
                     width="stretch", hide_index=True)
        st.download_button("Download the forward test as CSV",
                           picks.to_csv(index=False).encode("utf-8"),
                           file_name="forward_test.csv", mime="text/csv")

st.divider()

# ------------------------------------------------------- every match, with hindsight
st.subheader("Every match ever shown")
matches = load_match_history(_stamp())
if matches.empty:
    st.info("No match history yet. It builds up as evening scans run.")
    st.stop()

dates = sorted(matches["date"].unique())
columns = st.columns(4)
columns[0].metric("Matches recorded", f"{len(matches):,}")
columns[1].metric("Scan dates", len(dates))
columns[2].metric("With a 20-day outcome", int(matches["ret_20d"].notna().sum()))
columns[3].metric("First", str(dates[0]))

if matches["ret_20d"].notna().sum() == 0:
    st.warning(
        f"No match is 20 trading days old yet, so the outcome columns are still empty. "
        f"The record starts filling about a month after the first scan - that wait is "
        f"the point of a forward test."
    )

with st.sidebar:
    st.header("Filters")
    codes = [c for c in SETUPS if c in set(matches["state_code"])]
    chosen = st.multiselect("Setup", codes, default=codes,
                            format_func=lambda c: f"{c} - {name_of(c)}")
    span = st.date_input("Date range", value=(dates[0], dates[-1]),
                         min_value=dates[0], max_value=dates[-1])

subset = matches.loc[matches["state_code"].isin(chosen)]
if isinstance(span, tuple) and len(span) == 2:
    subset = subset.loc[(subset["date"] >= span[0]) & (subset["date"] <= span[1])]

st.info(
    "Dates scanned on the evening they happened are a genuine forward test. Dates "
    "loaded retrospectively at setup are not: they cover the same ground as the "
    "Backtest page. Judge this page on the rows dated after you installed the scanner."
)

st.subheader("Record per setup")
record = per_setup_record(subset)
st.dataframe(record, width="stretch", hide_index=True)
st.caption(
    "`measured_20d` and `decided` are how many of those matches have had a full 20 "
    "trading days to play out. A match is only judged once that window is complete - "
    "counting early winners sooner would flatter the rate, because the matches still "
    "pending are exactly the ones that have neither hit +10% nor stopped. Read the "
    "percentages only once those counts are large."
)

st.subheader("Every recorded match")
st.dataframe(subset.sort_values("date", ascending=False), width="stretch",
             hide_index=True)
st.download_button("Download the match history as CSV",
                   subset.to_csv(index=False).encode("utf-8"),
                   file_name="match_history.csv", mime="text/csv")

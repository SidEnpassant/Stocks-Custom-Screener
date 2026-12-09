"""Universe building (spec 6.6, 18.1).

Runs against the real 2026-12-09 bhavcopy as well as hand-made rows, because the
filters exist to deal with what is actually in that file: bonds, debt, rights
entitlements, the block-deal window and ETFs.
"""

from __future__ import annotations

import pandas as pd
import pytest

from conftest import read_fixture, read_fixture_bytes
from scanner import sources, universe
from scanner.config import CFG

UDIFF = "BhavCopy_NSE_CM_0_0_0_20261209_F_0000.csv.zip"


@pytest.fixture(scope="module")
def day():
    return sources.parse_udiff(read_fixture_bytes(UDIFF))


@pytest.fixture(scope="module")
def names():
    return pd.concat(
        [
            sources.parse_equity_list(read_fixture("EQUITY_L.csv")),
            sources.parse_sme_equity_list(read_fixture("SME_EQUITY_L.csv")),
        ],
        ignore_index=True,
    )


def all_tradeable(day):
    """Every security that passes the filters, with the liquidity checks skipped."""
    stats = pd.DataFrame(columns=["isin", "candles", "traded_sessions"])
    return universe.build(day, stats=stats)


def test_allowed_series_includes_the_third_sme_code():
    assert universe.allowed_series() == ["EQ", "BE", "BZ", "SM", "ST", "SZ"]
    assert "SZ" in CFG.universe.sme_series


def test_filter_keeps_only_equities(day):
    kept = universe.filter_securities(day)
    assert set(kept["series"]) <= set(universe.allowed_series())
    # bonds, debt, rights entitlements and the block-deal window are all gone
    for gone in ("GS", "GB", "TB", "N1", "N2", "RR", "BL", "IV", "E1"):
        assert gone not in set(kept["series"])
    # 3,473 rows are in the allowed series; 366 of those are INF ETFs
    assert len(kept) == 3107


def test_filter_removes_etfs_by_isin_prefix(day):
    """366 INF ISINs on this date -- exactly the rows absent from EQUITY_L.csv."""
    before = day.loc[day["series"].isin(universe.allowed_series())]
    assert int(before["isin"].str.startswith("INF").sum()) == 366
    kept = universe.filter_securities(day)
    assert not kept["isin"].str.startswith("INF").any()
    assert "GOLD360" not in set(kept["symbol"])
    assert "BSLNIFTY" not in set(kept["symbol"])


def test_filter_leaves_one_row_per_security(day):
    """The block-deal series repeats an equity's ISIN on the same date at a different
    price (PAYTM and BLACKBUCK on 2026-12-09). It must not survive the filter."""
    assert len(day.loc[day["symbol"] == "PAYTM"]) == 2
    kept = universe.filter_securities(day)
    assert len(kept.loc[kept["symbol"] == "PAYTM"]) == 1
    assert kept.loc[kept["symbol"] == "PAYTM", "series"].iloc[0] == "EQ"
    assert not kept["isin"].duplicated().any()
    assert not kept["symbol"].duplicated().any()


def test_tagging_board_and_lot_size(day):
    u = all_tradeable(day)
    counts = u.counts()
    assert counts["universe"] == 3107
    assert counts["main"] == 2635          # 3,001 main-series rows less 366 ETFs
    assert counts["sme"] == 472

    sme = u.stocks.loc[u.stocks["board"] == "SME"]
    assert (sme["lot_size"] > 1).all()           # SME lots come from the bhavcopy
    assert sme["t2t"].all()
    main = u.stocks.loc[u.stocks["board"] == "main"]
    assert (main["lot_size"] == 1).all()


def test_t2t_is_set_for_be_and_bz(day):
    u = all_tradeable(day)
    by_series = u.stocks.set_index("series")["t2t"]
    assert by_series.loc["BE"].all()
    assert by_series.loc["BZ"].all()
    assert not by_series.loc["EQ"].any()


def test_names_come_from_the_equity_lists(day, names):
    stats = pd.DataFrame(columns=["isin", "candles", "traded_sessions"])
    u = universe.build(day, names=names, stats=stats)
    row = u.stocks.loc[u.stocks["symbol"] == "ETERNAL"].iloc[0]
    assert row["name"] == "ETERNAL LIMITED"   # NSE's own casing, kept verbatim
    sme = u.stocks.loc[u.stocks["symbol"] == "AJPACK"].iloc[0]
    assert sme["name"] == "A J Packaging Limited"
    assert u.stocks["name"].notna().all()


def test_penny_boundary_is_strictly_under_ten():
    """9.99 is a penny stock, 10.00 is not (spec 18.1)."""
    rows = pd.DataFrame(
        [
            {"isin": "INE001A01011", "symbol": "LOW", "series": "EQ", "close": 9.99},
            {"isin": "INE002A01012", "symbol": "EDGE", "series": "EQ", "close": 10.00},
            {"isin": "INE003A01013", "symbol": "HIGH", "series": "EQ", "close": 10.01},
        ]
    )
    tagged = universe.tag(rows).set_index("symbol")["is_penny"]
    assert bool(tagged["LOW"])
    assert not bool(tagged["EDGE"])
    assert not bool(tagged["HIGH"])


def test_excluded_when_nothing_traded_recently(day):
    kept = universe.filter_securities(day)
    isin = kept["isin"].iloc[0]
    stats = pd.DataFrame(
        [{"isin": i, "candles": 500, "traded_sessions": 0 if i == isin else 5}
         for i in kept["isin"]]
    )
    u = universe.build(day, stats=stats)
    assert isin in set(u.excluded["isin"])
    assert isin not in set(u.stocks["isin"])
    assert "no trades" in u.excluded["reason"].iloc[0]


def test_too_new_below_min_candles(day):
    kept = universe.filter_securities(day)
    isin = kept["isin"].iloc[0]
    stats = pd.DataFrame(
        [{"isin": i, "candles": 100 if i == isin else 500, "traded_sessions": 5}
         for i in kept["isin"]]
    )
    u = universe.build(day, stats=stats)
    assert isin in set(u.too_new["isin"])
    assert isin not in set(u.stocks["isin"])
    assert u.too_new["candles"].iloc[0] == 100


def test_min_candles_boundary(day):
    kept = universe.filter_securities(day).head(2)
    limit = int(CFG.universe.min_candles)
    stats = pd.DataFrame(
        [
            {"isin": kept["isin"].iloc[0], "candles": limit - 1, "traded_sessions": 5},
            {"isin": kept["isin"].iloc[1], "candles": limit, "traded_sessions": 5},
        ]
    )
    u = universe.build(kept, stats=stats)
    assert set(u.too_new["isin"]) == {kept["isin"].iloc[0]}
    assert set(u.stocks["isin"]) == {kept["isin"].iloc[1]}


def test_every_security_lands_in_exactly_one_list(day):
    """Spec 8.5's invariant, at the universe level: nothing is lost or double-counted."""
    kept = universe.filter_securities(day)
    stats = pd.DataFrame(
        [
            {"isin": i, "candles": 500 if n % 3 else 50,
             "traded_sessions": 0 if n % 7 == 0 else 5}
            for n, i in enumerate(kept["isin"])
        ]
    )
    u = universe.build(day, stats=stats)
    assert u.size + len(u.excluded) + len(u.too_new) == len(kept)
    buckets = [set(u.stocks["isin"]), set(u.excluded["isin"]), set(u.too_new["isin"])]
    assert sum(len(b) for b in buckets) == len(set().union(*buckets))


def test_empty_day_is_safe():
    u = universe.build(pd.DataFrame(columns=sources.DAILY_COLUMNS))
    assert u.size == 0
    assert u.counts()["universe"] == 0

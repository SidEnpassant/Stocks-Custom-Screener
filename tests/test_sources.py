"""Parsers against the real NSE samples in tests/fixtures/ (spec 18.1).

These are the tests that catch NSE changing a file without notice. Every expected
number here was read off the live download on 2026-12-09 and is recorded in
docs/SOURCES.md.
"""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from conftest import read_fixture, read_fixture_bytes
from scanner import sources

UDIFF = "BhavCopy_NSE_CM_0_0_0_20261209_F_0000.csv.zip"
UDIFF_SUNDAY = "BhavCopy_NSE_CM_0_0_0_20261108_F_0000.csv.zip"
LEGACY = "cm15JUN2023bhav.csv.zip"


# ------------------------------------------------------------------ daily candles

def test_udiff_shape_and_schema():
    df = sources.parse_udiff(read_fixture_bytes(UDIFF))
    assert list(df.columns) == sources.DAILY_COLUMNS
    assert len(df) == 3755
    assert set(df["date"]) == {date(2026, 12, 9)}
    assert df["close"].dtype == "float64"
    assert str(df["volume"].dtype) == "Int64"


def test_udiff_known_values():
    """A main-board row and an SME row, exact to the paisa."""
    df = sources.parse_udiff(read_fixture_bytes(UDIFF)).set_index("symbol")
    eternal = df.loc["ETERNAL"]
    assert eternal["isin"] == "INE758T01015"
    assert eternal["series"] == "EQ"
    assert eternal["close"] == pytest.approx(402.35)
    assert eternal["lot_size"] == 1

    sme = df.loc["AAKAAR"]
    assert sme["series"] == "SM"
    assert sme["close"] == pytest.approx(61.65)
    assert sme["lot_size"] == 1600  # SME lot size comes from the bhavcopy, not SME_EQUITY_L


def test_udiff_series_counts_cover_main_and_sme():
    """SME is in the CM bhavcopy, under SM/ST/SZ -- there is no separate SME bhavcopy."""
    counts = sources.parse_udiff(read_fixture_bytes(UDIFF))["series"].value_counts()
    assert counts["EQ"] == 2797
    assert counts["BE"] == 172
    assert counts["BZ"] == 32
    assert counts["SM"] == 391
    assert counts["ST"] == 80
    assert counts["SZ"] == 1  # the third SME code, which the original spec missed


def test_udiff_turnover_is_rupees_not_lakhs():
    """TtlTrfVal must be close to price x volume, unlike sec_bhavdata_full's lakhs."""
    df = sources.parse_udiff(read_fixture_bytes(UDIFF))
    row = df.loc[df["symbol"] == "ETERNAL"].iloc[0]
    assert row["turnover"] > row["close"] * row["volume"] * 0.5


def test_udiff_ignores_reserved_column_renames():
    """NSE renamed Rsvd1 -> Rsvd01 between 2024 and 2026; neither may matter."""
    text = sources._zip_member(read_fixture_bytes(UDIFF))
    header, rest = text.split("\n", 1)
    renamed = header.replace("Rsvd1", "Rsvd01").replace("Rsvd2", "Rsvd02") + "\n" + rest
    assert len(sources.parse_udiff(renamed)) == 3755
    # an extra trailing blank column, as the 2024 files have, is also harmless
    padded = header + ",\n" + "\n".join(line + "," for line in rest.splitlines() if line)
    assert len(sources.parse_udiff(padded)) == 3755


def test_udiff_missing_real_column_raises():
    text = sources._zip_member(read_fixture_bytes(UDIFF)).replace("ClsPric", "Gone", 1)
    with pytest.raises(ValueError, match="ClsPric"):
        sources.parse_udiff(text)


def test_sunday_muhurat_session_parses_as_an_ordinary_date():
    """08-Nov-2026 was a Sunday AND a trading day (spec 6.7)."""
    df = sources.parse_udiff(read_fixture_bytes(UDIFF_SUNDAY))
    assert set(df["date"]) == {date(2026, 11, 8)}
    assert date(2026, 11, 8).weekday() == 6
    assert len(df) == 3550


def test_legacy_bhavcopy():
    df = sources.parse_legacy_bhav(read_fixture_bytes(LEGACY))
    assert list(df.columns) == sources.DAILY_COLUMNS
    assert len(df) == 2436
    assert set(df["date"]) == {date(2023, 6, 15)}
    row = df.loc[df["symbol"] == "20MICRONS"].iloc[0]
    assert row["close"] == pytest.approx(98.25)
    assert row["prev_close"] == pytest.approx(100.50)
    assert row["isin"] == "INE144J01027"
    # this format carries no lot size or delivery at all
    assert df["lot_size"].isna().all()
    assert df["deliv_pct"].isna().all()


def test_legacy_includes_sme():
    df = sources.parse_legacy_bhav(read_fixture_bytes(LEGACY))
    assert df["series"].value_counts()["SM"] == 125


def test_both_bhavcopy_formats_agree_on_schema():
    a = sources.parse_udiff(read_fixture_bytes(UDIFF))
    b = sources.parse_legacy_bhav(read_fixture_bytes(LEGACY))
    assert list(a.columns) == list(b.columns)
    assert a.dtypes.astype(str).to_dict() == b.dtypes.astype(str).to_dict()


# ----------------------------------------------------------------- delivery file

def test_bhavdata_full_strips_padding_and_handles_dash():
    df = sources.parse_bhavdata_full(read_fixture("sec_bhavdata_full_09122026.csv"))
    assert list(df.columns) == ["symbol", "series", "deliv_pct"]
    assert len(df) == 3587
    # headers and values are space-padded in this file
    assert df.loc[df["symbol"] == "20MICRONS", "deliv_pct"].iloc[0] == pytest.approx(67.07)
    # '-' on a trade-to-trade row becomes NaN, not 0
    assert pd.isna(df.loc[df["symbol"] == "21STCENMGM", "deliv_pct"].iloc[0])
    assert int(df["deliv_pct"].isna().sum()) == 204


# ------------------------------------------------------------------------- lists

def test_equity_list():
    df = sources.parse_equity_list(read_fixture("EQUITY_L.csv"))
    assert len(df) == 2644
    assert set(df["series"]) == {"EQ", "BE", "BZ"}
    assert (df["board"] == "main").all()
    assert df.loc[df["symbol"] == "20MICRONS", "listing_date"].iloc[0] == date(2008, 10, 6)
    # no funds in this file, which is why the INF prefix rule is the ETF filter
    assert not df["isin"].str.startswith("INF").any()


def test_sme_equity_list_has_no_lot_column_and_a_two_digit_year():
    text = read_fixture("SME_EQUITY_L.csv")
    assert "MARKET LOT" not in text.splitlines()[0].upper()
    df = sources.parse_sme_equity_list(text)
    assert len(df) == 584
    assert sorted(set(df["series"])) == ["SM", "ST", "SZ"]
    assert (df["board"] == "SME").all()
    # '08-Dec-26' must become 2026, not 1926
    assert df.loc[df["symbol"] == "AJPACK", "listing_date"].iloc[0] == date(2026, 12, 8)


def test_symbol_change_zomato_to_eternal():
    df = sources.parse_symbol_change(read_fixture("symbolchange.csv"))
    assert len(df) == 1090
    row = df.loc[df["old_symbol"] == "ZOMATO"].iloc[0]
    assert row["new_symbol"] == "ETERNAL"
    assert row["effective_date"] == date(2025, 4, 9)


def test_price_bands_handle_no_band():
    df = sources.parse_price_bands(read_fixture("sec_list_09122026.csv"))
    assert len(df) == 3630
    assert int(df["no_band"].sum()) == 566
    assert df.loc[df["no_band"], "band"].isna().all()
    assert df["band"].value_counts().to_dict() == {20: 2296, 5: 527, 10: 203, 2: 38}


def test_index_close_nifty_50():
    df = sources.parse_index_close(read_fixture("ind_close_all_09122026.csv"))
    assert len(df) == 153
    nifty = df.loc[df["index"] == "Nifty 50"].iloc[0]
    assert nifty["date"] == date(2026, 12, 9)
    assert nifty["close"] == pytest.approx(25963.35)
    assert nifty["open"] == pytest.approx(25937.90)


# --------------------------------------------------------------------- json apis

def test_corporate_actions_flags_capital_actions_from_free_text():
    df = sources.parse_corporate_actions(read_fixture_bytes("corporate_actions_sample.json"))
    assert len(df) == 184
    assert int(df["is_capital_action"].sum()) == 13
    bonus = df.loc[df["symbol"] == "CONCORDBIO"].iloc[0]
    assert bonus["ex_date"] == date(2026, 11, 4)
    assert bool(bonus["is_capital_action"])
    # an ordinary dividend is not a capital action
    dividends = df.loc[df["subject"].str.contains("Dividend", case=False)]
    assert not dividends["is_capital_action"].any()


def test_corporate_actions_empty_input():
    assert sources.parse_corporate_actions([]).empty


def test_asm_and_gsm():
    asm = sources.parse_asm(read_fixture_bytes("asm.json"))
    assert len(asm) == 168
    assert asm["term"].value_counts().to_dict() == {"longterm": 125, "shortterm": 43}
    assert (asm["isin"].str.len() == 12).all()

    gsm = sources.parse_gsm(read_fixture_bytes("gsm.json"))
    assert len(gsm) == 68
    # the stage is a Roman numeral and is kept verbatim
    assert "LXII" in set(gsm["stage"])


def test_holidays_treat_the_star_as_a_trading_day():
    closures, special = sources.parse_holidays(read_fixture_bytes("holiday_master_trading.json"))
    assert len(closures) == 19
    assert special == {date(2026, 11, 8)}          # "Diwali Laxmi Pujan*", a Sunday
    assert date(2026, 11, 8) not in closures
    assert date(2026, 12, 25) in closures          # Christmas, a real closure


# -------------------------------------------------------------------------- urls

def test_url_builders():
    day = date(2023, 6, 15)
    assert sources.udiff_url(date(2026, 12, 9)).endswith(
        "BhavCopy_NSE_CM_0_0_0_20261209_F_0000.csv.zip")
    assert sources.legacy_url(day).endswith("/2023/JUN/cm15JUN2023bhav.csv.zip")
    assert sources.bhavdata_full_url(day).endswith("sec_bhavdata_full_15062023.csv")
    assert sources.price_bands_url(day).endswith("sec_list_15062023.csv")
    assert sources.index_close_url(day).endswith("ind_close_all_15062023.csv")
    url = sources.corporate_actions_url(date(2026, 11, 1), date(2026, 12, 9))
    assert "from_date=01-11-2026" in url and "to_date=09-12-2026" in url

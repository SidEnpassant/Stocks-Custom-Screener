"""The six checks, the rejections and the flags (spec 9, 18.1, 18.3)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

import synthetic
from scanner import checks as C
from scanner import indicators as I
from scanner.config import CFG


def state_for(col: str = "C3", **kwargs) -> dict:
    return synthetic.cell_state("R3o", col, **kwargs)


# ------------------------------------------------------------------- the six checks

def base_kwargs(setup: str = "J", *, volume: float = 100.0, vol_avg20: float = 100.0,
                col: str = "C3", future_green: bool = True,
                tenkan: float = 101.0, kijun: float = 100.0,
                cloud_top: float = 103.0, cloud_bottom: float = 97.0) -> dict:
    n = 220
    ich = synthetic.fake_ichimoku(n, cloud_top=cloud_top, cloud_bottom=cloud_bottom,
                                 tenkan=tenkan, kijun=kijun, future_green=future_green)
    closes = np.full(n, 100.0, dtype="float64")
    trio = [synthetic.fake_supertrend(n, green=True, line=90.0) for _ in range(3)]
    return {"setup": setup, "trio": trio, "ich": ich, "closes": closes, "i": n - 1,
            "volume": volume, "vol_avg20": vol_avg20}


def test_check1_passes_when_tenkan_is_above_kijun():
    assert C.run_checks(**base_kwargs(tenkan=105.0, kijun=100.0)).results[1]
    assert not C.run_checks(**base_kwargs(tenkan=95.0, kijun=100.0)).results[1]


def test_check1_also_passes_on_a_recent_cross():
    kwargs = base_kwargs(tenkan=95.0, kijun=100.0)
    i = kwargs["i"]
    tenkan = kwargs["ich"].tenkan.copy()
    kijun = kwargs["ich"].kijun.copy()
    # a cross three bars ago, even though tenkan is below kijun now
    tenkan[i - 4] = 99.0
    tenkan[i - 3] = 101.0
    kwargs["ich"] = synthetic.fake_ichimoku(len(tenkan), cloud_top=103.0, cloud_bottom=97.0)
    object.__setattr__(kwargs["ich"], "tenkan", tenkan)
    object.__setattr__(kwargs["ich"], "kijun", kijun)
    assert C.run_checks(**kwargs).results[1]


def test_check2_follows_the_future_cloud():
    assert C.run_checks(**base_kwargs(future_green=True)).results[2]
    assert not C.run_checks(**base_kwargs(future_green=False)).results[2]


def test_check2_reports_a_recent_twist():
    kwargs = base_kwargs(future_green=True)
    n, i = len(kwargs["closes"]), kwargs["i"]
    future = np.zeros(n, dtype=bool)
    future[i - 3:] = True                 # turned green three bars ago
    object.__setattr__(kwargs["ich"], "future_green", future)
    checks = C.run_checks(**kwargs)
    assert checks.results[2]
    assert checks.twist_recent


def test_check2_twist_is_false_when_green_for_ages():
    assert not C.run_checks(**base_kwargs(future_green=True)).twist_recent


def test_check3_chikou_needs_both_the_old_close_and_the_old_cloud():
    kwargs = base_kwargs()
    lagging = int(CFG.ichimoku.lagging)
    closes = kwargs["closes"].copy()
    i = kwargs["i"]
    closes[i - (lagging - 1)] = 90.0      # today's 100 is above it
    kwargs["closes"] = closes
    # cloud top back then is 103, so today's close of 100 is NOT clear of it
    assert not C.run_checks(**kwargs).results[3]

    kwargs2 = base_kwargs(cloud_top=95.0, cloud_bottom=90.0)
    closes2 = kwargs2["closes"].copy()
    closes2[i - (lagging - 1)] = 90.0
    kwargs2["closes"] = closes2
    assert C.run_checks(**kwargs2).results[3]


def test_check4_kijun_not_falling():
    kwargs = base_kwargs()
    kijun = kwargs["ich"].kijun.copy()
    i = kwargs["i"]
    kijun[i - 5] = 105.0                  # it has fallen since
    object.__setattr__(kwargs["ich"], "kijun", kijun)
    assert not C.run_checks(**kwargs).results[4]

    kijun[i - 5] = 95.0
    object.__setattr__(kwargs["ich"], "kijun", kijun)
    assert C.run_checks(**kwargs).results[4]


@pytest.mark.parametrize("setup", sorted(C.THIN_CLOUD_SETUPS))
def test_check5_applies_only_where_there_is_cloud_overhead(setup):
    thin = float(CFG.checks.thin_cloud_pct)
    fat = C.run_checks(**base_kwargs(setup, cloud_top=110.0, cloud_bottom=100.0))
    assert not fat.results[5]
    assert 5 not in fat.not_applicable

    slim = C.run_checks(**base_kwargs(setup, cloud_top=100.0 + thin / 4,
                                      cloud_bottom=100.0))
    assert slim.results[5]


@pytest.mark.parametrize("setup", ["D", "E", "F", "K", "W"])
def test_check5_auto_passes_elsewhere(setup):
    checks = C.run_checks(**base_kwargs(setup, cloud_top=200.0, cloud_bottom=100.0))
    assert checks.results[5]
    assert 5 in checks.not_applicable


@pytest.mark.parametrize("setup", sorted(C.BREAKOUT_VOLUME_SETUPS))
def test_check6_needs_breakout_volume(setup):
    mult = float(CFG.checks.breakout_volume_mult)
    assert C.run_checks(**base_kwargs(setup, volume=100.0 * mult,
                                      vol_avg20=100.0)).results[6]
    assert not C.run_checks(**base_kwargs(setup, volume=100.0 * mult - 1,
                                          vol_avg20=100.0)).results[6]


@pytest.mark.parametrize("setup", ["A", "B", "C", "I", "J", "K", "W"])
def test_check6_auto_passes_elsewhere(setup):
    checks = C.run_checks(**base_kwargs(setup, volume=1.0, vol_avg20=1000.0))
    assert checks.results[6]
    assert 6 in checks.not_applicable


def test_auto_passes_count_as_passed_but_are_reported_separately():
    """Spec 9.1: checks_passed counts all six; the UI shows auto-passes as n/a."""
    checks = C.run_checks(**base_kwargs("K", tenkan=105.0, kijun=100.0))
    assert checks.not_applicable == {5, 6}
    assert checks.passed + checks.failed == 6
    row = checks.as_row()
    assert row["checks_passed"] == checks.passed
    assert sorted(row["checks_na"]) == [5, 6]


# -------------------------------------------------------------------- rejections

def reject_kwargs(**over) -> dict:
    n = 220
    closes = np.full(n, 100.0, dtype="float64")
    highs, lows = closes * 1.01, closes * 0.99
    trio = [synthetic.fake_supertrend(n, green=True, line=95.0) for _ in range(3)]
    ich = synthetic.fake_ichimoku(n, cloud_top=98.0, cloud_bottom=95.0)
    kwargs = {
        "trio": trio, "ich": ich, "closes": closes, "highs": highs, "lows": lows,
        "i": n - 1, "atr12": 2.0,
        "turnover_avg20": float(CFG.liquidity.main_min_turnover_inr) * 2,
        "board": "main", "is_penny": False,
    }
    kwargs.update(over)
    return kwargs


def test_a_healthy_stock_is_not_rejected():
    assert C.rejections(**reject_kwargs()) == []


def test_illiquid_uses_the_bucket_floor():
    main_floor = float(CFG.liquidity.main_min_turnover_inr)
    sme_floor = float(CFG.liquidity.sme_min_turnover_inr)
    assert "ILLIQUID" in C.rejections(**reject_kwargs(turnover_avg20=main_floor - 1))
    # the same turnover is fine for SME, which has a lower floor
    assert "ILLIQUID" not in C.rejections(
        **reject_kwargs(board="SME", turnover_avg20=sme_floor + 1))
    assert "ILLIQUID" in C.rejections(
        **reject_kwargs(board="SME", turnover_avg20=sme_floor - 1))


def test_penny_uses_the_penny_floor():
    penny_floor = float(CFG.penny.min_turnover_inr)
    assert "ILLIQUID" not in C.rejections(
        **reject_kwargs(is_penny=True, turnover_avg20=penny_floor + 1))


def test_stretched_cloud():
    limit = float(CFG.distance.stretched_cloud_pct)
    n = 220
    closes = np.full(n, 100.0)
    top = 100.0 * (1.0 - (limit + 2) / 100.0)
    ich = synthetic.fake_ichimoku(n, cloud_top=top, cloud_bottom=top * 0.98)
    assert "STRETCHED_CLOUD" in C.rejections(**reject_kwargs(ich=ich, closes=closes))


def test_stretched_supertrend():
    atr12 = 2.0
    limit = float(CFG.distance.stretched_slow_st_atr)
    n = 220
    trio = [synthetic.fake_supertrend(n, green=True, line=95.0) for _ in range(2)]
    trio.append(synthetic.fake_supertrend(n, green=True, line=100.0 - limit * atr12 - 1))
    assert "STRETCHED_ST" in C.rejections(**reject_kwargs(trio=trio, atr12=atr12))


def test_upper_circuit_locked():
    n = 220
    closes = np.full(n, 100.0)
    closes[-1] = 110.0                     # a 10% jump, locked
    highs, lows = closes.copy(), closes.copy()
    assert "UPPER_CIRCUIT_LOCKED" in C.rejections(
        **reject_kwargs(closes=closes, highs=highs, lows=lows))


def test_a_locked_candle_that_did_not_rise_is_not_an_upper_circuit():
    n = 220
    closes = np.full(n, 100.0)
    highs, lows = closes.copy(), closes.copy()
    assert "UPPER_CIRCUIT_LOCKED" not in C.rejections(
        **reject_kwargs(closes=closes, highs=highs, lows=lows))


def test_upper_circuit_needs_to_reach_a_known_band():
    n = 220
    closes = np.full(n, 100.0)
    closes[-1] = 102.0                     # locked, but only +2% against a 20% band
    highs, lows = closes.copy(), closes.copy()
    assert "UPPER_CIRCUIT_LOCKED" not in C.rejections(
        **reject_kwargs(closes=closes, highs=highs, lows=lows, band_pct=20.0))
    assert "UPPER_CIRCUIT_LOCKED" in C.rejections(
        **reject_kwargs(closes=closes, highs=highs, lows=lows, band_pct=2.0))


def test_whipsaw_needs_two_flips_and_a_red_slow_line():
    n = 220
    window = int(CFG.windows.whipsaw_lookback)
    slow = synthetic.fake_supertrend(n, green=False, line=105.0)
    direction = slow.direction.copy()
    direction[-window + 1:-window + 4] = -1      # red -> green -> red inside the window
    object.__setattr__(slow, "direction", direction)
    object.__setattr__(slow, "green", direction == -1)
    trio = [synthetic.fake_supertrend(n, green=True, line=95.0) for _ in range(2)] + [slow]
    assert "WHIPSAW" in C.rejections(**reject_kwargs(trio=trio))


def test_bad_data_is_passed_through():
    assert "BAD_DATA" in C.rejections(**reject_kwargs(bad_data=True))


# ------------------------------------------------------------------------- flags

def flag_kwargs(**over) -> dict:
    kwargs = dict(close=100.0, board="main", series="EQ", lot_size=1, deliv_pct=50.0,
                  asm_stage=None, gsm_stage=None, surveillance_known=True, band=20,
                  no_band=False, in_band_file=True, uc_days=0, unconfirmed_adj=False,
                  big_gap=False)
    kwargs.update(over)
    return kwargs


def test_penny_flag_boundary():
    assert "PENNY" in C.flags(**flag_kwargs(close=9.99))
    assert "PENNY" not in C.flags(**flag_kwargs(close=10.00))


def test_sme_flag_carries_the_lot_size():
    out = C.flags(**flag_kwargs(board="SME", series="SM", lot_size=1200))
    assert "SME:1200" in out
    assert "T2T" in out              # SME is treated as trade-to-trade (spec VERIFY 5)


def test_t2t_for_be_and_bz():
    assert "T2T" in C.flags(**flag_kwargs(series="BE"))
    assert "T2T" in C.flags(**flag_kwargs(series="BZ"))
    assert "T2T" not in C.flags(**flag_kwargs(series="EQ"))


def test_surveillance_unknown_is_not_the_same_as_clean():
    """Spec 6.1: a failed download must never read as "not in ASM"."""
    assert "SURV:unknown" in C.flags(**flag_kwargs(surveillance_known=False))
    assert "SURV:unknown" not in C.flags(**flag_kwargs(surveillance_known=True))
    out = C.flags(**flag_kwargs(asm_stage="Stage I", gsm_stage="LXII"))
    assert "ASM:Stage I" in out and "GSM:LXII" in out


def test_band_flags_including_no_band():
    assert "BAND:20" in C.flags(**flag_kwargs(band=20, no_band=False))
    assert "BAND:none" in C.flags(**flag_kwargs(band=None, no_band=True))
    # absent from the file entirely means no flag at all, not BAND:none
    out = C.flags(**flag_kwargs(band=None, no_band=False, in_band_file=False))
    assert not any(f.startswith("BAND:") for f in out)


def test_low_delivery_and_uc_days():
    assert "LOW_DELIVERY" in C.flags(**flag_kwargs(deliv_pct=19.9))
    assert "LOW_DELIVERY" not in C.flags(**flag_kwargs(deliv_pct=20.0))
    assert "LOW_DELIVERY" not in C.flags(**flag_kwargs(deliv_pct=float("nan")))
    assert "UC_DAYS:5" in C.flags(**flag_kwargs(uc_days=5))
    assert not any(f.startswith("UC_DAYS") for f in C.flags(**flag_kwargs(uc_days=0)))


def test_adjustment_flags():
    assert "UNCONFIRMED_ADJ" in C.flags(**flag_kwargs(unconfirmed_adj=True))
    assert "BIG_GAP" in C.flags(**flag_kwargs(big_gap=True))


# ----------------------------------------------- spec 18.3: a split must not fake a flip

def test_an_adjusted_split_does_not_create_a_false_supertrend_flip():
    """Spec 18.3's first edge case, and the whole reason adjustment matters here.

    The same uptrend, with a 1:5 split halfway through: on the adjusted series the
    Supertrend must stay green across the ex-date, because nothing really happened.
    """
    rng = np.random.default_rng(21)
    closes = synthetic.segment(240, 100.0, 200.0, wobble=0.004, rng=rng)
    df = synthetic.ohlc_from_closes(closes, rng=rng)
    high, low, close = synthetic.arrays(df)

    clean = I.supertrend(high, low, close, 12, 3.0)
    assert clean.green[-1]
    flips_before = int((np.diff(clean.direction[120:]) != 0).sum())

    # the raw series: everything before the ex-date is 5x the adjusted price
    ex = 160
    factor = 0.2
    raw = df.copy()
    for column in ("open", "high", "low", "close"):
        raw.loc[: ex - 1, column] = raw.loc[: ex - 1, column] / factor
    raw_high, raw_low, raw_close = synthetic.arrays(raw)
    unadjusted = I.supertrend(raw_high, raw_low, raw_close, 12, 3.0)

    # unadjusted, the 80% drop at the ex-date flips the line red
    assert not unadjusted.green[ex]
    # adjusted, it does not, and no extra flips appear
    assert clean.green[ex]
    assert int((np.diff(clean.direction[120:]) != 0).sum()) == flips_before

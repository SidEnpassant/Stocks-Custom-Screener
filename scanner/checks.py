"""The six-check confirmation list, rejections and flags (spec 9).

Checks that do not apply to a setup auto-pass and count as passed, but are reported
separately so the dashboard can show them as "n/a" rather than a tick (spec 9.1).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .config import CFG
from .indicators import Ichimoku, Supertrend

#: check 5 only matters when there is cloud overhead; check 6 only on a breakout
THIN_CLOUD_SETUPS = {"A", "B", "C", "I", "J"}
BREAKOUT_VOLUME_SETUPS = {"D", "E"}

CHECK_NAMES = {
    1: "Tenkan above Kijun",
    2: "Future cloud green",
    3: "Chikou clear",
    4: "Kijun not falling",
    5: "Thin cloud overhead",
    6: "Breakout volume",
}


@dataclass
class Checks:
    """The six checks for one candle."""

    results: dict[int, bool] = field(default_factory=dict)
    not_applicable: set[int] = field(default_factory=set)
    twist_recent: bool = False

    @property
    def passed(self) -> int:
        """All six counted, auto-passes included (spec 9.1)."""
        return sum(1 for value in self.results.values() if value)

    @property
    def failed(self) -> int:
        return 6 - self.passed

    def as_row(self) -> dict:
        row = {f"chk{n}": bool(self.results.get(n, False)) for n in range(1, 7)}
        row["checks_passed"] = self.passed
        row["checks_na"] = sorted(self.not_applicable)
        row["twist_recent"] = self.twist_recent
        return row


def run_checks(setup: str, trio: list[Supertrend], ich: Ichimoku, closes: np.ndarray,
               i: int, *, volume: float, vol_avg20: float) -> Checks:
    """Spec 9.1. `setup` is the map cell, which decides checks 5 and 6."""
    checks = Checks()
    lagging = int(CFG.ichimoku.lagging)

    # 1. tenkan above kijun now, or crossed above within the last 5 candles
    tenkan, kijun = ich.tenkan, ich.kijun
    crossed = False
    for back in range(1, 6):
        j = i - back
        if j < 1:
            break
        if (np.isfinite(tenkan[j]) and np.isfinite(kijun[j])
                and np.isfinite(tenkan[j - 1]) and np.isfinite(kijun[j - 1])
                and tenkan[j] > kijun[j] and tenkan[j - 1] <= kijun[j - 1]):
            crossed = True
            break
    now_above = bool(np.isfinite(tenkan[i]) and np.isfinite(kijun[i]) and tenkan[i] > kijun[i])
    checks.results[1] = now_above or crossed

    # 2. the future cloud is green, plus whether it turned green recently
    checks.results[2] = bool(ich.future_green[i])
    window = 10
    start = max(1, i - window + 1)
    twist = ich.future_green[start:i + 1] & ~ich.future_green[start - 1:i]
    checks.twist_recent = bool(twist.any())

    # 3. chikou clear: above the close AND the cloud top of lagging-1 bars back
    j = i - (lagging - 1)
    if j >= 0 and np.isfinite(ich.cloud_top[j]):
        checks.results[3] = bool(closes[i] > closes[j] and closes[i] > ich.cloud_top[j])
    else:
        checks.results[3] = False

    # 4. kijun not falling over the last 5 candles
    j = i - 5
    checks.results[4] = bool(j >= 0 and np.isfinite(kijun[i]) and np.isfinite(kijun[j])
                             and kijun[i] >= kijun[j])

    # 5. thin cloud overhead -- only where there IS cloud overhead
    if setup in THIN_CLOUD_SETUPS:
        top, bottom, close = ich.cloud_top[i], ich.cloud_bottom[i], closes[i]
        thickness = (top - bottom) / close * 100.0 if close > 0 else float("nan")
        checks.results[5] = bool(np.isfinite(thickness)
                                 and thickness < float(CFG.checks.thin_cloud_pct))
    else:
        checks.results[5] = True
        checks.not_applicable.add(5)

    # 6. breakout volume -- only on a breakout
    if setup in BREAKOUT_VOLUME_SETUPS:
        checks.results[6] = bool(np.isfinite(vol_avg20) and vol_avg20 > 0
                                 and volume >= float(CFG.checks.breakout_volume_mult) * vol_avg20)
    else:
        checks.results[6] = True
        checks.not_applicable.add(6)

    return checks


# ------------------------------------------------------------------------ rejections

def rejections(trio: list[Supertrend], ich: Ichimoku, closes: np.ndarray,
               highs: np.ndarray, lows: np.ndarray, i: int, *,
               atr12: float, turnover_avg20: float, board: str, is_penny: bool,
               bad_data: bool = False, band_pct: float | None = None) -> list[str]:
    """Spec 9.2. Any reason returned means the stock is rejected for this date."""
    reasons: list[str] = []
    close = float(closes[i])
    slow = trio[-1]

    # WHIPSAW: the slow line went red -> green -> red inside the lookback
    window = int(CFG.windows.whipsaw_lookback)
    start = max(1, i - window + 1)
    flips = [int(slow.direction[j]) != int(slow.direction[j - 1]) for j in range(start, i + 1)]
    if sum(flips) >= 2 and not bool(slow.green[i]):
        reasons.append("WHIPSAW")

    # STRETCHED_CLOUD: too far above the cloud top to be worth entering
    top = float(ich.cloud_top[i])
    if np.isfinite(top) and close > 0:
        above_pct = (close - top) / close * 100.0
        if above_pct > float(CFG.distance.stretched_cloud_pct):
            reasons.append("STRETCHED_CLOUD")

    # STRETCHED_ST: too far above the slow Supertrend, in ATR terms
    line = float(slow.line[i])
    if np.isfinite(line) and np.isfinite(atr12) and atr12 > 0:
        if (close - line) > float(CFG.distance.stretched_slow_st_atr) * atr12:
            reasons.append("STRETCHED_ST")

    # UPPER_CIRCUIT_LOCKED: high == low == close, so there is nothing to buy
    if (np.isfinite(highs[i]) and np.isfinite(lows[i])
            and highs[i] == lows[i] == closes[i] and i > 0 and closes[i - 1] > 0):
        move = (closes[i] / closes[i - 1] - 1.0) * 100.0
        # with a known band, require the move to reach it; without one, any locked
        # candle that moved up counts
        if band_pct is None:
            if move > 0:
                reasons.append("UPPER_CIRCUIT_LOCKED")
        elif move >= band_pct - 0.5:
            reasons.append("UPPER_CIRCUIT_LOCKED")

    if bad_data:
        reasons.append("BAD_DATA")

    # ILLIQUID: below the minimum for its bucket
    if board == "SME":
        floor = float(CFG.liquidity.sme_min_turnover_inr)
    elif is_penny:
        floor = float(CFG.penny.min_turnover_inr)
    else:
        floor = float(CFG.liquidity.main_min_turnover_inr)
    if not np.isfinite(turnover_avg20) or turnover_avg20 < floor:
        reasons.append("ILLIQUID")

    return reasons


# ----------------------------------------------------------------------------- flags

def flags(*, close: float, board: str, series: str, lot_size: int | None,
          deliv_pct: float, asm_stage: str | None, gsm_stage: str | None,
          surveillance_known: bool, band: int | None, no_band: bool,
          in_band_file: bool, uc_days: int, unconfirmed_adj: bool, big_gap: bool,
          too_new: bool = False) -> list[str]:
    """Spec 9.3. Flags are shown beside a stock; they never change its state."""
    out: list[str] = []
    if np.isfinite(close) and close < float(CFG.penny.max_price):
        out.append("PENNY")
    if board == "SME":
        out.append(f"SME:{int(lot_size)}" if lot_size else "SME")
    if series in ("BE", "BZ") or board == "SME":
        out.append("T2T")

    if asm_stage:
        out.append(f"ASM:{asm_stage}")
    if gsm_stage:
        out.append(f"GSM:{gsm_stage}")
    if not surveillance_known:
        # never report "not in ASM" from a failed download (spec 6.1)
        out.append("SURV:unknown")

    if in_band_file:
        out.append("BAND:none" if no_band else f"BAND:{int(band)}")

    if uc_days:
        out.append(f"UC_DAYS:{int(uc_days)}")
    if np.isfinite(deliv_pct) and deliv_pct < 20.0:
        out.append("LOW_DELIVERY")
    if unconfirmed_adj:
        out.append("UNCONFIRMED_ADJ")
    if big_gap:
        out.append("BIG_GAP")
    if too_new:
        out.append("TOO_NEW")
    return out

"""Corporate-action adjustment factors (spec 6.5, as corrected in phase 1).

**Why this does not follow spec 6.5's method.** The spec derives factors from NSE's own
`prev_close`:

    raw_factor[t] = prev_close[t] / close[t-1]

That assumes NSE adjusts `prev_close` on an ex-date. It does not. Measured across the
whole 3.5-year store on 2026-12-09, of 450 single-day close-to-close moves beyond
±40%, **437 had `prev_close[t] / close[t-1]` exactly 1.0** -- in the UDiFF format and
the legacy format alike. Worked example, IONEXCHANG's 1:10 split:

    2023-06-09  close 4322.50
    2023-06-12  close  412.75   prev_close 4322.50   <- unadjusted

So the spec's method finds almost nothing, and a split left unadjusted puts a false
flip in every Supertrend that crosses it.

**What this does instead.** Factors come from the corporate-action list, with the ratio
read out of its `subject` text, and the observed close-to-close ratio used to confirm
the result rather than to produce it. This inverts spec 6.5's "never compute a factor
from `subject`", which was written on the assumption that `prev_close` would do the job.

Only actions whose text states a price ratio are adjusted:

    Face Value Split (Sub-Division) - From Rs 10/- To Re 1/-   -> 0.1
    Bonus 1:1                                                  -> 0.5
    Consolidation Of Equity Shares From Re 1 To Rs 10          -> 10.0

**Never adjusted, only flagged** -- neither states a factor derivable from NSE data:

    Rights 4:5 @ Premium Rs 14/-   depends on the subscription price
    Demerger                       depends on the spun-off entity's value

A large move with no applied factor stays a real price move and is flagged `BIG_GAP`,
as spec 6.5 requires. On the 2026-12-09 store that leaves 168 such moves unadjusted;
they are mostly penny and SME names, where a 50% day is ordinary.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from .config import CFG, FACTORS_PATH, RAW_LISTS
from .sources import parse_corporate_actions

log = logging.getLogger(__name__)

FACTOR_COLUMNS = ["isin", "ex_date", "factor", "confirmed", "source"]
_PRICE_COLUMNS = ["open", "high", "low", "close", "prev_close"]

#: "From Rs 10/- Per Share To Re 1/- Per Share" -> ('10', '1')
_FACE_VALUE = re.compile(
    r"from\s*(?:rs|re)?\.?\s*([0-9]*\.?[0-9]+).*?to\s*(?:rs|re)?\.?\s*([0-9]*\.?[0-9]+)",
    re.I | re.S,
)
#: "Bonus 1:1", "Bonus Issue 3:5" -> ('1', '1')
_BONUS = re.compile(r"bonus[^0-9]{0,20}([0-9]+)\s*:\s*([0-9]+)", re.I)

#: Instruments other than the equity share. A bonus issue of preference shares pays
#: shareholders in a different security, so the equity price does not fall for it --
#: "Scheme Of Arrangement - Bonus Ncrps 46:1" moved TVSHLTD's close by 2.7%, not 98%.
_NON_EQUITY = re.compile(r"ncrps|ncrp|ncd\b|preference|debenture|warrant", re.I)


def classify(subject: str) -> str:
    """The kind of action a corporate-action subject describes."""
    text = (subject or "").lower()
    if _NON_EQUITY.search(text):
        return "non_equity"
    if "bonus" in text:
        return "bonus"
    if "consolidat" in text:
        return "consolidation"
    if "sub-division" in text or "split" in text or "face value" in text:
        return "split"
    if "rights" in text:
        return "rights"
    if "demerger" in text:
        return "demerger"
    return "other"


def factor_from_subject(subject: str) -> tuple[float | None, str]:
    """(price factor, kind) for one corporate action. None when not derivable.

    A factor below 1 means past prices are scaled down, which is what a split or bonus
    does; a consolidation gives a factor above 1.
    """
    kind = classify(subject)

    if kind == "bonus":
        match = _BONUS.search(subject)
        if match:
            new, held = float(match.group(1)), float(match.group(2))
            if new > 0 and held > 0:
                # `new` extra shares for every `held` held: price x held/(new+held)
                return held / (new + held), kind
        return None, kind

    if kind in ("split", "consolidation"):
        match = _FACE_VALUE.search(subject)
        if match:
            old, new = float(match.group(1)), float(match.group(2))
            if old > 0 and new > 0:
                return new / old, kind
        return None, kind

    # rights and demergers do not state a factor that NSE's data can pin down
    return None, kind


# ---------------------------------------------------------------- corporate actions

def load_corporate_actions() -> pd.DataFrame:
    """Every cached corporate_actions_*.json on disk, parsed and concatenated."""
    frames = [
        parse_corporate_actions(path.read_bytes())
        for path in sorted(RAW_LISTS.glob("corporate_actions_*.json"))
    ]
    frames = [f for f in frames if not f.empty]
    if not frames:
        return pd.DataFrame(columns=["isin", "symbol", "series", "ex_date",
                                     "subject", "is_capital_action"])
    return pd.concat(frames, ignore_index=True).drop_duplicates(
        subset=["isin", "ex_date", "subject"]
    )


# ------------------------------------------------------------------- build factors

def _session_on_or_after(dates: list[date], target: date, slack_days: int) -> date | None:
    """The first stored session on or after an ex-date, within `slack_days`."""
    limit = target + timedelta(days=slack_days)
    for day in dates:
        if day >= target:
            return day if day <= limit else None
    return None


def build_factors(actions: pd.DataFrame | None = None) -> pd.DataFrame:
    """Turn the corporate-action list into applied factors, confirmed against prices."""
    from . import store

    actions = load_corporate_actions() if actions is None else actions
    if actions.empty:
        log.warning("no corporate-action files cached: nothing can be adjusted")
        return pd.DataFrame(columns=FACTOR_COLUMNS)

    tolerance = float(CFG.adjust.ratio_tolerance)
    slack = int(CFG.adjust.ca_match_days)
    min_change = float(CFG.adjust.min_factor_change)

    skipped: dict[str, int] = {}
    histories: dict[str, pd.DataFrame] = {}
    # (isin, ex-date) -> [factors, kinds]. A company can do a split AND a bonus on the
    # same ex-date (SARVESHWAR: 1:10 split x 2:1 bonus = 0.0333, and prices moved
    # 0.0338), so same-date actions must MULTIPLY, never replace one another.
    combined: dict[tuple[str, date], list] = {}

    for action in actions.itertuples(index=False):
        factor, kind = factor_from_subject(action.subject)
        if factor is None:
            if kind != "other":
                skipped[kind] = skipped.get(kind, 0) + 1
            continue
        if abs(1.0 - factor) <= min_change:
            continue

        isin = str(action.isin)
        if isin not in histories:
            histories[isin] = store.load_by_isin(isin)
        history = histories[isin]
        if history.empty:
            continue

        ex_session = _session_on_or_after(list(history["date"]), action.ex_date, slack)
        if ex_session is None:
            continue

        entry = combined.setdefault((isin, ex_session), [1.0, []])
        entry[0] *= factor
        entry[1].append(kind)

    rows: list[dict] = []
    for (isin, ex_session), (factor, kinds) in combined.items():
        history = histories[isin]
        dates = list(history["date"])
        position = dates.index(ex_session)

        # confirm against what prices actually did on the ex-date
        confirmed = False
        observed = float("nan")
        if position > 0:
            closes = pd.to_numeric(history["close"], errors="coerce").to_numpy(dtype="float64")
            if closes[position - 1] > 0:
                observed = closes[position] / closes[position - 1]
                confirmed = abs(observed / factor - 1.0) <= tolerance
        if not confirmed and np.isfinite(observed):
            log.debug("%s on %s: text says %.4f, prices moved %.4f",
                      isin, ex_session, factor, observed)

        rows.append(
            {
                "isin": isin,
                "ex_date": ex_session,
                "factor": factor,
                "confirmed": confirmed,
                "source": "+".join(sorted(set(kinds))),
            }
        )

    factors = pd.DataFrame(rows) if rows else pd.DataFrame(columns=FACTOR_COLUMNS)
    if skipped:
        log.info("not adjustable, flagged only: %s",
                 ", ".join(f"{n} {k}" for k, n in sorted(skipped.items())))
    log.info("%d factor(s) across %d securities; %d confirmed by the price move",
             len(factors), factors["isin"].nunique() if len(factors) else 0,
             int(factors["confirmed"].sum()) if len(factors) else 0)
    return factors


def detect_big_gaps(history: pd.DataFrame, factors: pd.DataFrame | None = None) -> list[date]:
    """Large overnight moves with NO factor applied: real price moves, flagged not adjusted."""
    if len(history) < 2:
        return []
    df = history.sort_values("date")
    closes = pd.to_numeric(df["close"], errors="coerce").to_numpy(dtype="float64")
    dates = list(df["date"])

    adjusted_on: set[date] = set()
    if factors is not None and not factors.empty:
        mine = factors.loc[factors["isin"].isin(set(df["isin"].dropna()))]
        adjusted_on = set(mine["ex_date"])

    with np.errstate(divide="ignore", invalid="ignore"):
        move = np.abs(closes[1:] / closes[:-1] - 1.0)

    limit = float(CFG.adjust.unexplained_gap_flag)
    flagged = np.isfinite(move) & (move > limit)
    return [dates[i + 1] for i in np.flatnonzero(flagged) if dates[i + 1] not in adjusted_on]


# ------------------------------------------------------------------- apply factors

def apply_factors(history: pd.DataFrame, factors: pd.DataFrame) -> pd.DataFrame:
    """Return `history` with prices and volume adjusted (spec 6.5).

    cumulative[d] = product of factors whose ex-date is AFTER d, so the newest candle
    keeps its traded price and the past is restated onto today's share count.
    """
    if history.empty:
        return history
    df = history.sort_values("date").reset_index(drop=True)
    if factors is None or factors.empty:
        return df

    # match on every ISIN in the file: a face-value split re-issues the ISIN, and the
    # action may be listed against either one
    mine = factors.loc[factors["isin"].isin(set(df["isin"].dropna()))]
    if mine.empty:
        return df
    # Same-date factors multiply (and a re-issued ISIN can file the same action twice,
    # so drop exact duplicates first). Never discard a row: that would under-adjust.
    mine = (mine.drop_duplicates(subset=["isin", "ex_date", "factor"])
                .groupby("ex_date", sort=True)["factor"].prod().reset_index())

    values = mine["factor"].to_numpy(dtype="float64")
    # suffix[i] = product of values[i:], with a trailing 1.0 for "no later action"
    suffix = np.ones(len(values) + 1, dtype="float64")
    suffix[:-1] = np.cumprod(values[::-1])[::-1]

    idx = np.searchsorted(np.array(list(mine["ex_date"]), dtype="object"),
                          df["date"].to_numpy(dtype="object"), side="right")
    cumulative = suffix[idx]

    out = df.copy()
    for col in _PRICE_COLUMNS:
        out[col] = out[col].to_numpy(dtype="float64") * cumulative
    volume = pd.to_numeric(out["volume"], errors="coerce").to_numpy(dtype="float64") / cumulative
    out["volume"] = pd.Series(volume).round().astype("Int64")
    # turnover is rupees traded: unchanged by a split
    return out


# -------------------------------------------------------------------- persistence

def load_factors(path: Path | None = None) -> pd.DataFrame:
    # resolved at call time, not bound as a default, so the path stays overridable
    path = FACTORS_PATH if path is None else path
    if not path.exists():
        return pd.DataFrame(columns=FACTOR_COLUMNS)
    return pd.read_parquet(path)


def save_factors(factors: pd.DataFrame, path: Path | None = None) -> Path:
    path = FACTORS_PATH if path is None else path
    path.parent.mkdir(parents=True, exist_ok=True)
    out = factors[FACTOR_COLUMNS] if not factors.empty else pd.DataFrame(columns=FACTOR_COLUMNS)
    out.to_parquet(path, index=False)
    return path


def rebuild_factors(symbols: list[str] | None = None) -> pd.DataFrame:
    """Build, confirm and store factors, then record the unexplained gaps (spec 13 step 3)."""
    from . import store

    factors = build_factors()
    save_factors(factors)

    gaps: dict[str, list[str]] = {}
    for name in (symbols if symbols is not None else store.all_symbols()):
        history = store.load_raw(name)
        if history.empty:
            continue
        flagged = detect_big_gaps(history, factors)
        if flagged:
            gaps[name] = [d.isoformat() for d in flagged]
    if gaps:
        (RAW_LISTS / "big_gaps.json").write_text(json.dumps(gaps, indent=1), encoding="utf-8")
    log.info("%d security(ies) carry a BIG_GAP flag", len(gaps))
    return factors

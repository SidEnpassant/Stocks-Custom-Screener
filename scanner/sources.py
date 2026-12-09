"""One function per NSE file: download, then parse to a DataFrame (spec 6.1, 6.3).

Every parser here was written against a real sample in tests/fixtures/ and the column
lists recorded in docs/SOURCES.md. Rules that came out of that verification:

  * Select columns by NAME, never by position, and never assert a column count. NSE
    renamed the UDiFF reserved columns (Rsvd1 -> Rsvd01) between 2024 and 2026.
  * Parse each file's dates with that file's own explicit format. Five different formats
    appear across these files; guessing silently mangles them.
  * sec_bhavdata_full pads every header and value with spaces, and has no ISIN.
  * TURNOVER_LACS is in lakhs; UDiFF's TtlTrfVal is in rupees.
"""

from __future__ import annotations

import io
import json
import logging
import zipfile
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from .config import CFG, RAW_BHAVCOPY, RAW_LISTS
from .nse_client import NotPublished, NseClient

log = logging.getLogger(__name__)

# The normalised daily schema (spec 6.3), in order.
DAILY_COLUMNS = [
    "date", "isin", "symbol", "series",
    "open", "high", "low", "close", "prev_close",
    "volume", "turnover", "trades", "deliv_pct", "lot_size",
]
_FLOAT = ["open", "high", "low", "close", "prev_close", "turnover", "deliv_pct"]
_INT = ["volume", "trades", "lot_size"]

_MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN",
           "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]


# --------------------------------------------------------------------------- urls

def _fill(template: str, **values: object) -> str:
    """Substitute {token} placeholders in a config URL template."""
    out = template
    for key, value in values.items():
        out = out.replace("{" + key + "}", str(value))
    return out


def udiff_url(day: date) -> str:
    return _fill(CFG.sources.udiff_bhavcopy, ymd=day.strftime("%Y%m%d"))


def legacy_url(day: date) -> str:
    mon = _MONTHS[day.month - 1]
    return _fill(CFG.sources.legacy_bhavcopy, yyyy=day.year, mon=mon,
                 ddmonyyyy=f"{day.day:02d}{mon}{day.year}")


def bhavdata_full_url(day: date) -> str:
    return _fill(CFG.sources.bhavdata_full, dmy=day.strftime("%d%m%Y"))


def price_bands_url(day: date) -> str:
    return _fill(CFG.sources.price_bands, dmy=day.strftime("%d%m%Y"))


def index_close_url(day: date) -> str:
    return _fill(CFG.sources.index_close, dmy=day.strftime("%d%m%Y"))


def corporate_actions_url(start: date, end: date) -> str:
    return _fill(CFG.sources.corporate_actions,
                 from_date=start.strftime("%d-%m-%Y"), to_date=end.strftime("%d-%m-%Y"))


def raw_dir(day: date) -> Path:
    return RAW_BHAVCOPY / str(day.year)


def udiff_name(day: date) -> str:
    return f"BhavCopy_NSE_CM_0_0_0_{day.strftime('%Y%m%d')}_F_0000.csv.zip"


def legacy_name(day: date) -> str:
    mon = _MONTHS[day.month - 1]
    return f"cm{day.day:02d}{mon}{day.year}bhav.csv.zip"


# ------------------------------------------------------------------------ helpers

def _zip_member(blob: bytes) -> str:
    """Read the single CSV out of an NSE zip."""
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        names = [n for n in z.namelist() if n.lower().endswith(".csv")]
        if not names:
            raise ValueError(f"no CSV inside zip (members: {z.namelist()})")
        return z.read(names[0]).decode("utf-8", "replace")


def _read_csv(text: str) -> pd.DataFrame:
    """Read a CSV as all-strings, then strip whitespace from headers and cells.

    sec_bhavdata_full and the equity lists pad both, so this runs on every file.
    """
    df = pd.read_csv(io.StringIO(text), dtype="string")
    df = df.rename(columns=lambda c: str(c).strip())
    for col in df.columns:
        df[col] = df[col].str.strip()
    return df


def _require(df: pd.DataFrame, cols: list[str], what: str) -> None:
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise ValueError(f"{what}: missing expected columns {missing}; got {list(df.columns)}")


def _num(series: pd.Series) -> pd.Series:
    """To float, treating NSE's '-' placeholder and blanks as missing."""
    return pd.to_numeric(series.replace({"-": None, "": None}), errors="coerce")


def _normalise(df: pd.DataFrame) -> pd.DataFrame:
    """Give every daily frame the same columns, order and dtypes."""
    for col in DAILY_COLUMNS:
        if col not in df.columns:
            df[col] = np.nan
    df = df[DAILY_COLUMNS].copy()
    for col in _FLOAT:
        df[col] = pd.to_numeric(df[col], errors="coerce").astype("float64")
    for col in _INT:
        df[col] = pd.to_numeric(df[col], errors="coerce").round().astype("Int64")
    for col in ("isin", "symbol", "series"):
        df[col] = df[col].astype("string").str.strip()
    return df.reset_index(drop=True)


# ------------------------------------------------------------------ daily candles

def parse_udiff(source: str | bytes) -> pd.DataFrame:
    """UDiFF CM bhavcopy -> normalised daily schema. Equities only (FinInstrmTp STK)."""
    text = _zip_member(source) if isinstance(source, bytes) else source
    raw = _read_csv(text)
    needed = ["TradDt", "ISIN", "TckrSymb", "SctySrs", "OpnPric", "HghPric", "LwPric",
              "ClsPric", "PrvsClsgPric", "TtlTradgVol", "TtlTrfVal", "TtlNbOfTxsExctd",
              "NewBrdLotQty"]
    _require(raw, needed, "UDiFF bhavcopy")

    if "FinInstrmTp" in raw.columns:
        raw = raw[raw["FinInstrmTp"] == "STK"]

    out = pd.DataFrame(
        {
            "date": pd.to_datetime(raw["TradDt"], format="%Y-%m-%d").dt.date,
            "isin": raw["ISIN"],
            "symbol": raw["TckrSymb"],
            "series": raw["SctySrs"],
            "open": _num(raw["OpnPric"]),
            "high": _num(raw["HghPric"]),
            "low": _num(raw["LwPric"]),
            "close": _num(raw["ClsPric"]),
            "prev_close": _num(raw["PrvsClsgPric"]),
            "volume": _num(raw["TtlTradgVol"]),
            "turnover": _num(raw["TtlTrfVal"]),       # already rupees
            "trades": _num(raw["TtlNbOfTxsExctd"]),
            "lot_size": _num(raw["NewBrdLotQty"]),
        }
    )
    return _normalise(out)


def parse_legacy_bhav(source: str | bytes) -> pd.DataFrame:
    """Pre-2024 cm<DDMONYYYY>bhav.csv -> normalised daily schema.

    No lot size and no delivery in this format; both come out as missing. Lot size for
    display always comes from the current day's bhavcopy, so that costs nothing.
    """
    text = _zip_member(source) if isinstance(source, bytes) else source
    raw = _read_csv(text)
    needed = ["SYMBOL", "SERIES", "OPEN", "HIGH", "LOW", "CLOSE", "PREVCLOSE",
              "TOTTRDQTY", "TOTTRDVAL", "TIMESTAMP", "ISIN"]
    _require(raw, needed, "legacy bhavcopy")

    out = pd.DataFrame(
        {
            "date": pd.to_datetime(raw["TIMESTAMP"], format="%d-%b-%Y").dt.date,
            "isin": raw["ISIN"],
            "symbol": raw["SYMBOL"],
            "series": raw["SERIES"],
            "open": _num(raw["OPEN"]),
            "high": _num(raw["HIGH"]),
            "low": _num(raw["LOW"]),
            "close": _num(raw["CLOSE"]),
            "prev_close": _num(raw["PREVCLOSE"]),
            "volume": _num(raw["TOTTRDQTY"]),
            "turnover": _num(raw["TOTTRDVAL"]),      # rupees, same as UDiFF
            "trades": _num(raw["TOTALTRADES"]) if "TOTALTRADES" in raw.columns else np.nan,
        }
    )
    return _normalise(out)


def parse_bhavdata_full(text: str) -> pd.DataFrame:
    """sec_bhavdata_full -> symbol, series, deliv_pct (the only column worth having).

    This file has no ISIN, so it is joined onto the bhavcopy on symbol+series within one
    date. '-' in DELIV_PER (trade-to-trade rows) becomes NaN.
    """
    raw = _read_csv(text)
    _require(raw, ["SYMBOL", "SERIES", "DELIV_PER"], "sec_bhavdata_full")
    return pd.DataFrame(
        {
            "symbol": raw["SYMBOL"],
            "series": raw["SERIES"],
            "deliv_pct": _num(raw["DELIV_PER"]).astype("float64"),
        }
    ).reset_index(drop=True)


def parse_local_bhavcopy(day: date) -> pd.DataFrame | None:
    """Parse one date from the raw files already on disk, with no network at all.

    Spec 6.2 requires that re-parsing never needs the network; this is what makes a
    store rebuild (after a parser or store fix) cost nothing.
    """
    out = raw_dir(day)
    udiff, legacy = out / udiff_name(day), out / legacy_name(day)
    if udiff.exists():
        df = parse_udiff(udiff.read_bytes())
    elif legacy.exists():
        df = parse_legacy_bhav(legacy.read_bytes())
    else:
        return None

    deliv_path = out / ("sec_bhavdata_full_" + day.strftime("%d%m%Y") + ".csv")
    if deliv_path.exists():
        try:
            deliv = parse_bhavdata_full(deliv_path.read_text(encoding="utf-8", errors="replace"))
            df = _normalise(
                df.drop(columns=["deliv_pct"]).merge(deliv, on=["symbol", "series"], how="left")
            )
        except ValueError as e:
            log.warning("delivery file for %s unreadable (%s)", day, e)
    return df


def fetch_bhavcopy(client: NseClient, day: date, *,
                   with_delivery: bool = False) -> pd.DataFrame | None:
    """Download and parse one trading date. None means NSE published no session.

    Tries UDiFF first and falls back to the legacy format on 404, so the changeover
    date (2024-01-01) never has to be maintained in code.
    """
    out = raw_dir(day)
    try:
        path = client.download(udiff_url(day), out / udiff_name(day))
        df = parse_udiff(path.read_bytes())
    except NotPublished:
        try:
            path = client.download(legacy_url(day), out / legacy_name(day))
            df = parse_legacy_bhav(path.read_bytes())
        except NotPublished:
            log.info("no bhavcopy for %s in either format: no session", day)
            return None

    if with_delivery:
        try:
            deliv_path = client.download(
                bhavdata_full_url(day),
                out / f"sec_bhavdata_full_{day.strftime('%d%m%Y')}.csv",
            )
            deliv = parse_bhavdata_full(deliv_path.read_text(encoding="utf-8", errors="replace"))
            df = _normalise(
                df.drop(columns=["deliv_pct"]).merge(deliv, on=["symbol", "series"], how="left")
            )
        except (NotPublished, ValueError) as e:
            log.warning("delivery data unavailable for %s (%s); deliv_pct stays NaN", day, e)

    wrong = [d for d in df["date"].unique() if d != day]
    if wrong:
        log.warning("%s: file also contains dates %s", day, wrong[:3])
    return df


def index_name(day: date) -> str:
    return "ind_close_all_" + day.strftime("%d%m%Y") + ".csv"


def build_index_history(days: list[date]) -> pd.DataFrame:
    """Concatenate the per-date index files already on disk into one frame.

    NSE publishes one file per date holding every index, and its historical-index API
    returns 503, so the only free route is one file per session. Reading 869 CSVs on
    every backtest run would be wasteful, hence this is cached as a single Parquet.
    """
    frames = []
    for day in days:
        path = raw_dir(day) / index_name(day)
        if not path.exists():
            continue
        try:
            frames.append(parse_index_close(path.read_text(encoding="utf-8", errors="replace")))
        except Exception as e:
            log.warning("index file for %s unreadable: %s", day, e)
    if not frames:
        return pd.DataFrame(columns=["index", "date", "open", "high", "low", "close"])
    out = pd.concat(frames, ignore_index=True).dropna(subset=["date"])
    return out.drop_duplicates(subset=["index", "date"]).sort_values(["index", "date"])


# -------------------------------------------------------------------------- lists

def parse_equity_list(text: str) -> pd.DataFrame:
    """EQUITY_L.csv -> isin, symbol, series, name, listing_date, face_value, board."""
    raw = _read_csv(text)
    _require(raw, ["SYMBOL", "NAME OF COMPANY", "SERIES", "ISIN NUMBER"], "EQUITY_L.csv")
    return pd.DataFrame(
        {
            "isin": raw["ISIN NUMBER"],
            "symbol": raw["SYMBOL"],
            "series": raw["SERIES"],
            "name": raw["NAME OF COMPANY"],
            "listing_date": pd.to_datetime(raw.get("DATE OF LISTING"),
                                           format="%d-%b-%Y", errors="coerce").dt.date,
            "face_value": _num(raw["FACE VALUE"]) if "FACE VALUE" in raw.columns else np.nan,
            "board": "main",
        }
    ).reset_index(drop=True)


def parse_sme_equity_list(text: str) -> pd.DataFrame:
    """SME_EQUITY_L.csv -> same shape as the main list.

    Underscored headers, no leading spaces, NO market-lot column (lot size comes from
    the bhavcopy's NewBrdLotQty), and a TWO-DIGIT year in DATE_OF_LISTING.
    """
    raw = _read_csv(text)
    _require(raw, ["SYMBOL", "NAME_OF_COMPANY", "SERIES", "ISIN_NUMBER"], "SME_EQUITY_L.csv")
    return pd.DataFrame(
        {
            "isin": raw["ISIN_NUMBER"],
            "symbol": raw["SYMBOL"],
            "series": raw["SERIES"],
            "name": raw["NAME_OF_COMPANY"],
            "listing_date": pd.to_datetime(raw.get("DATE_OF_LISTING"),
                                           format="%d-%b-%y", errors="coerce").dt.date,
            "face_value": _num(raw["FACE_VALUE"]) if "FACE_VALUE" in raw.columns else np.nan,
            "board": "SME",
        }
    ).reset_index(drop=True)


def parse_symbol_change(text: str) -> pd.DataFrame:
    """symbolchange.csv -> name, old_symbol, new_symbol, effective_date."""
    raw = _read_csv(text)
    _require(raw, ["OLD SYMBOL", "NEW SYMBOL", "EFFECTIVE DATE"], "symbolchange.csv")
    return pd.DataFrame(
        {
            "name": raw.get("NAME OF THE COMPANY"),
            "old_symbol": raw["OLD SYMBOL"],
            "new_symbol": raw["NEW SYMBOL"],
            "effective_date": pd.to_datetime(raw["EFFECTIVE DATE"],
                                             format="%d-%b-%Y", errors="coerce").dt.date,
        }
    ).reset_index(drop=True)


def parse_price_bands(text: str) -> pd.DataFrame:
    """sec_list_<DDMMYYYY>.csv -> symbol, series, band, no_band.

    `band` is the numeric percentage; `no_band` marks the file's literal 'No Band'
    value, which is the majority value for large liquid stocks.
    """
    raw = _read_csv(text)
    _require(raw, ["Symbol", "Series", "Band"], "sec_list price bands")
    band_text = raw["Band"]
    return pd.DataFrame(
        {
            "symbol": raw["Symbol"],
            "series": raw["Series"],
            "band": pd.to_numeric(band_text, errors="coerce").astype("Int64"),
            "no_band": band_text.str.lower().eq("no band").fillna(False).astype(bool),
        }
    ).reset_index(drop=True)


def parse_index_close(text: str) -> pd.DataFrame:
    """ind_close_all_<DDMMYYYY>.csv -> index, date, open, high, low, close.

    Values can omit the leading zero ('.11', '-.13'), which to_numeric handles.
    """
    raw = _read_csv(text)
    _require(raw, ["Index Name", "Index Date", "Closing Index Value"], "ind_close_all")
    return pd.DataFrame(
        {
            "index": raw["Index Name"],
            "date": pd.to_datetime(raw["Index Date"], format="%d-%m-%Y", errors="coerce").dt.date,
            "open": _num(raw["Open Index Value"]),
            "high": _num(raw["High Index Value"]),
            "low": _num(raw["Low Index Value"]),
            "close": _num(raw["Closing Index Value"]),
        }
    ).reset_index(drop=True)


# ---------------------------------------------------------------------- json apis

def parse_corporate_actions(blob: bytes | str | list) -> pd.DataFrame:
    """Corporate actions API -> isin, symbol, series, ex_date, subject, is_capital_action.

    The API has no structured action type or ratio: both live only in free-text
    `subject`. So this only flags whether the text mentions a capital action, which is
    all 6.5 needs it for (confirming a factor, never computing one).
    """
    records = blob if isinstance(blob, list) else json.loads(blob)
    cols = ["isin", "symbol", "series", "ex_date", "subject", "is_capital_action"]
    if not records:
        return pd.DataFrame(columns=cols)

    raw = pd.DataFrame(records).rename(columns=lambda c: str(c).strip())
    n = len(raw)
    blank = pd.Series([None] * n, dtype="string")

    def col(name: str) -> pd.Series:
        return (raw[name].astype("string").str.strip() if name in raw.columns else blank)

    subject = col("subject").fillna("")
    keywords = "|".join(CFG.adjust.ca_keywords)
    return pd.DataFrame(
        {
            "isin": col("isin"),
            "symbol": col("symbol"),
            "series": col("series"),
            "ex_date": pd.to_datetime(col("exDate").replace({"-": None}),
                                      format="%d-%b-%Y", errors="coerce").dt.date,
            "subject": subject,
            "is_capital_action": subject.str.contains(keywords, case=False, regex=True).fillna(False),
        }
    ).dropna(subset=["ex_date"]).reset_index(drop=True)


def parse_asm(blob: bytes | str | dict) -> pd.DataFrame:
    """ASM API -> isin, symbol, stage, term. `series` in this feed is often null."""
    data = blob if isinstance(blob, dict) else json.loads(blob)
    rows = []
    for term in ("longterm", "shortterm"):
        section = data.get(term) or {}
        for rec in (section.get("data") or []):
            rows.append(
                {
                    "isin": (rec.get("isin") or "").strip(),
                    "symbol": (rec.get("symbol") or "").strip(),
                    "stage": (rec.get("asmSurvIndicator") or "").strip(),
                    "term": term,
                }
            )
    return pd.DataFrame(rows, columns=["isin", "symbol", "stage", "term"])


def parse_gsm(blob: bytes | str | list) -> pd.DataFrame:
    """GSM API -> isin, symbol, stage. `gsmStage` is a Roman numeral; keep it verbatim."""
    records = blob if isinstance(blob, list) else json.loads(blob)
    rows = [
        {
            "isin": (rec.get("isin") or "").strip(),
            "symbol": (rec.get("symbol") or "").strip(),
            "stage": str(rec.get("gsmStage") or "").strip(),
        }
        for rec in (records or [])
    ]
    return pd.DataFrame(rows, columns=["isin", "symbol", "stage"])


def parse_holidays(blob: bytes | str | dict, segment: str = "CM") -> tuple[set[date], set[date]]:
    """Holiday master -> (closures, special_sessions).

    A trailing '*' on the description marks a special session (Muhurat), which is a
    TRADING day, not a closure. Verified: 08-Nov-2026 is such a row, and it is a Sunday
    with a full bhavcopy.
    """
    data = blob if isinstance(blob, dict) else json.loads(blob)
    closures: set[date] = set()
    special: set[date] = set()
    for rec in (data.get(segment) or []):
        raw_day = (rec.get("tradingDate") or "").strip()
        if not raw_day:
            continue
        try:
            day = pd.to_datetime(raw_day, format="%d-%b-%Y").date()
        except ValueError:
            log.warning("holiday master: unparseable date %r", raw_day)
            continue
        if (rec.get("description") or "").strip().endswith("*"):
            special.add(day)
        else:
            closures.add(day)
    return closures, special


# ------------------------------------------------------------------ list refreshes

#: name on disk, config key, whether it needs cookie warm-up
LIST_FILES = [
    ("EQUITY_L.csv", "equity_list", False),
    ("SME_EQUITY_L.csv", "sme_equity_list", False),
    ("symbolchange.csv", "symbol_change", False),
    ("holiday_master_trading.json", "holidays", True),
    ("asm.json", "asm", True),
    ("gsm.json", "gsm", True),
]


def refresh_lists(client: NseClient, *, refresh: bool = True) -> dict[str, Path]:
    """Download the list, surveillance and holiday files into data/raw/lists/.

    A failure here is logged and skipped: a missing list must never stop a scan
    (spec 6.1 — surveillance unavailable means "unknown", not "not in ASM").
    """
    saved: dict[str, Path] = {}
    for name, key, api in LIST_FILES:
        try:
            saved[key] = client.download(getattr(CFG.sources, key), RAW_LISTS / name,
                                         api=api, refresh=refresh)
        except Exception as e:
            log.warning("could not refresh %s: %s", name, e)
    return saved


def read_lists() -> dict[str, pd.DataFrame]:
    """Parse whatever list files are on disk. A missing one comes back empty."""
    specs = [
        ("equity_list", "EQUITY_L.csv", parse_equity_list),
        ("sme_equity_list", "SME_EQUITY_L.csv", parse_sme_equity_list),
        ("symbol_change", "symbolchange.csv", parse_symbol_change),
    ]
    out: dict[str, pd.DataFrame] = {}
    for key, name, parser in specs:
        path = RAW_LISTS / name
        if path.exists():
            out[key] = parser(path.read_text(encoding="utf-8", errors="replace"))
        else:
            log.warning("%s not downloaded yet", name)
            out[key] = pd.DataFrame()
    return out

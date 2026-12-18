"""Live NSE snapshots from NSE's own public market-watch API (spec 1, non-goal waived).

VERIFIED 2026-12-18. NSE moved its site to **www.nseindia.in** and replaced the old
per-symbol endpoints with a Next.js API. The two that matter here:

  * `/api/NextApi/apiClient/marketWatchApi?functionName=getIndicesData&symbol=<index>`
    returns **every constituent of an index in one call** with last price, the day's
    open/high/low, previous close and cumulative volume. NIFTY 500 returns 501 rows in
    about a second, so a wide universe costs a couple of requests, not one per symbol.
  * `/api/NextApi/apiClient/marketWatchApi?functionName=getIndexList` lists the index
    names this accepts.

The old `/api/chart-databyindex` (one symbol, true minute series) still answers but is
cleared outside market hours and costs one request per symbol, so it does not scale to a
scanner. `/api/quote-equity` now returns 403 to any scripted client. Neither is used.

This is NSE's own published data, free, no key, no account: it breaks none of the
project's "never use" rules (no Yahoo, no broker, no paid API). It is a **snapshot**,
not a tick feed -- `intraday.py` samples it on a timer to build minute bars.
"""

from __future__ import annotations

import urllib.parse as up
from datetime import datetime

import pandas as pd

from scanner.calendar import IST
from scanner.config import CFG
from scanner.nse_client import NseClient

BASE = "https://www.nseindia.in"
MARKET_WATCH = BASE + "/api/NextApi/apiClient/marketWatchApi"
WARMUP = BASE + "/market-data/live-equity-market"

#: the columns every snapshot has, so an empty one still joins and concatenates
COLUMNS = ["ts", "symbol", "series", "price", "open", "high", "low",
           "prev_close", "volume"]


def _rows(payload: object) -> list[dict]:
    """The constituent list, wherever this payload keeps it."""
    data = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(data, dict):
        inner = data.get("data")
        return inner if isinstance(inner, list) else []
    return data if isinstance(data, list) else []


def _status_of(payload: object) -> str:
    """"Open", "Closed", or whatever NSE calls it, out of a payload already fetched."""
    data = payload.get("data") if isinstance(payload, dict) else None
    status = (data or {}).get("marketStatus") if isinstance(data, dict) else None
    if isinstance(status, dict):
        return str(status.get("marketStatus") or "unknown")
    return str(status or "unknown")


def market_status(client: NseClient | None = None) -> str:
    """"Open", "Closed", or whatever NSE calls it -- straight from the same payload."""
    close_after = client is None
    client = client or NseClient()
    try:
        client.warm_up(WARMUP)
        payload = client.get_json(
            f"{MARKET_WATCH}?functionName=getIndicesData&symbol={up.quote('NIFTY 50')}",
            referer=WARMUP)
        return _status_of(payload)
    finally:
        if close_after:
            client.close()


def snapshot(indices: list[str] | None = None,
             client: NseClient | None = None) -> pd.DataFrame:
    """One row per equity in `indices`, deduplicated, as of now.

    Index membership overlaps (a NIFTY 500 name is also in NIFTY 100), so rows are
    deduplicated on symbol, keeping the first. Index rows themselves carry no `series`
    and are dropped -- only tradable equities are returned.
    """
    names = list(indices if indices is not None else CFG.intraday.indices)
    close_after = client is None
    client = client or NseClient()
    frames: list[pd.DataFrame] = []
    statuses: list[str] = []
    try:
        client.warm_up(WARMUP)
        for name in names:
            url = (f"{MARKET_WATCH}?functionName=getIndicesData"
                   f"&symbol={up.quote(name)}")
            payload = client.get_json(url, referer=WARMUP)
            rows = _rows(payload)
            if rows:
                frames.append(pd.DataFrame(rows))
                statuses.append(_status_of(payload))
    finally:
        if close_after:
            client.close()

    if not frames:
        return pd.DataFrame(columns=COLUMNS)

    raw = pd.concat(frames, ignore_index=True)
    status = statuses[0] if statuses else "unknown"
    raw = raw[raw["series"].notna() & (raw["series"].astype(str) != "")]
    if raw.empty:
        return pd.DataFrame(columns=COLUMNS)

    out = pd.DataFrame({
        "ts": pd.Timestamp(datetime.now(IST)).tz_localize(None).floor("s"),
        "symbol": raw["symbol"].astype(str),
        "series": raw["series"].astype(str),
        "price": pd.to_numeric(raw["lastPrice"], errors="coerce"),
        "open": pd.to_numeric(raw["open"], errors="coerce"),
        "high": pd.to_numeric(raw["dayHigh"], errors="coerce"),
        "low": pd.to_numeric(raw["dayLow"], errors="coerce"),
        "prev_close": pd.to_numeric(raw["previousClose"], errors="coerce"),
        "volume": pd.to_numeric(raw["totalTradedVolume"], errors="coerce"),
    })
    out = out[out["price"] > 0]
    out = out.drop_duplicates(subset="symbol", keep="first")[COLUMNS] \
             .reset_index(drop=True)
    # The feed answers on holidays too, with the previous session's closing values.
    # Callers need to know that, so it rides along rather than costing another request.
    out.attrs["market_status"] = status
    return out

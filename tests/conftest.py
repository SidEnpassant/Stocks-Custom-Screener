"""Shared fixtures. Real NSE samples live in tests/fixtures/ (saved in phase 1, task 1)."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def fixtures() -> Path:
    return FIXTURES


def read_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8", errors="replace")


def read_fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


@pytest.fixture
def temp_store(tmp_path, monkeypatch):
    """Point the store and the factors file at a temp directory."""
    from scanner import adjust, store

    history = tmp_path / "history"
    history.mkdir()
    monkeypatch.setattr(store, "HISTORY", history)
    monkeypatch.setattr(store, "INDEX_PATH", history / "_index.json")
    monkeypatch.setattr(adjust, "FACTORS_PATH", tmp_path / "factors.parquet")
    return history


def make_history(closes, *, prev_closes=None, isin="INE000A01010", symbol="TESTCO",
                 series="EQ", start=date(2025, 1, 1), volume=1000) -> pd.DataFrame:
    """A minimal valid history frame.

    `prev_closes[i]` defaults to `closes[i-1]` (no corporate action). Open/high/low are
    derived so the OHLC integrity check always passes.
    """
    closes = [float(c) for c in closes]
    if prev_closes is None:
        prev_closes = [closes[0]] + closes[:-1]
    rows = []
    day = start
    for i, close in enumerate(closes):
        while day.weekday() >= 5:  # keep the sample dates on weekdays
            day += timedelta(days=1)
        rows.append(
            {
                "date": day,
                "isin": isin,
                "symbol": symbol,
                "series": series,
                "open": close,
                "high": close * 1.01,
                "low": close * 0.99,
                "close": close,
                "prev_close": float(prev_closes[i]),
                "volume": volume,
                "turnover": close * volume,
                "trades": 10,
                "deliv_pct": 50.0,
                "lot_size": 1,
            }
        )
        day += timedelta(days=1)

    from scanner.sources import DAILY_COLUMNS

    df = pd.DataFrame(rows)[DAILY_COLUMNS]
    for col in ("volume", "trades", "lot_size"):
        df[col] = df[col].astype("Int64")
    for col in ("isin", "symbol", "series"):
        df[col] = df[col].astype("string")
    return df

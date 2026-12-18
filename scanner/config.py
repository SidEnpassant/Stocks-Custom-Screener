"""Loads config.toml once into `CFG`, read-only, with attribute access.

Every threshold in the project lives in config.toml (CLAUDE.md rule: no magic numbers
in code). Import `CFG` and read e.g. `CFG.universe.sme_series`.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.toml"

# Every path the project writes to. Created on demand by ensure_dirs().
DATA = ROOT / "data"
RAW = DATA / "raw"
RAW_BHAVCOPY = RAW / "bhavcopy"
RAW_LISTS = RAW / "lists"
HISTORY = DATA / "history"
RESULTS = DATA / "results"
LOGS = DATA / "logs"
BACKTEST = DATA / "backtest"
INTRADAY = DATA / "intraday"      # recorded live snapshots, one file a day
FACTORS_PATH = DATA / "factors.parquet"
INDEX_HISTORY_PATH = DATA / "index_history.parquet"
MATCH_HISTORY_PATH = DATA / "match_history.parquet"
# The live forward test (spec 17, phase 6). The one file here that is appended to
# and never rebuilt, so it survives a change to config.toml.
FORWARD_TEST_PATH = DATA / "forward_test.parquet"
TRADING_DAYS_PATH = RAW_LISTS / "trading_days.json"
LOCK_PATH = DATA / ".scan.lock"

# Claude research (spec 16). Kept outside data/ because the reports are written work
# worth committing, not derived data that can be rebuilt from NSE.
RESEARCH = ROOT / "research"
RESEARCH_QUEUE_PATH = RESEARCH / "queue.json"
RESEARCH_REPORTS = RESEARCH / "reports"


class Section:
    """A read-only, attribute-access view of one config.toml table."""

    __slots__ = ("_name", "_data")

    def __init__(self, name: str, data: dict[str, Any]) -> None:
        object.__setattr__(self, "_name", name)
        object.__setattr__(
            self,
            "_data",
            {k: Section(f"{name}.{k}", v) if isinstance(v, dict) else v for k, v in data.items()},
        )

    def __getattr__(self, key: str) -> Any:
        try:
            return self._data[key]
        except KeyError:
            raise AttributeError(
                f"config.toml has no '{self._name}.{key}'. Add it there, not in code."
            ) from None

    def __setattr__(self, key: str, value: Any) -> None:
        raise AttributeError(f"config is read-only; edit config.toml to change {self._name}.{key}")

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)

    def __contains__(self, key: str) -> bool:
        return key in self._data

    def keys(self):
        return self._data.keys()

    def items(self):
        return self._data.items()

    def __repr__(self) -> str:
        return f"Section({self._name}: {', '.join(self._data)})"


def load(path: Path = CONFIG_PATH) -> Section:
    with path.open("rb") as fh:
        return Section("config", tomllib.load(fh))


def refresh(path: Path = CONFIG_PATH) -> Section:
    """Re-read config.toml into the existing CFG when the file has changed.

    A long-running process (the dashboard) otherwise keeps the config it started with,
    so an edit to config.toml looks like it did nothing -- or, when the edit adds a
    table that new code reads, raises "config.toml has no ..." against a file that
    plainly has it.

    The data is swapped inside the existing object rather than returning a new one:
    every module binds the same CFG (`from scanner.config import CFG`), so rebinding
    here would update this module's name and nothing else.

    A config.toml that no longer parses raises, which is the loud answer an unreadable
    config deserves; the page shows the TOML error and a re-run recovers.
    """
    global _MTIME
    mtime = path.stat().st_mtime
    if mtime != _MTIME:
        object.__setattr__(CFG, "_data", load(path)._data)
        _MTIME = mtime
    return CFG


def ensure_dirs() -> None:
    for d in (DATA, RAW, RAW_BHAVCOPY, RAW_LISTS, HISTORY, RESULTS, LOGS, BACKTEST,
              INTRADAY):
        d.mkdir(parents=True, exist_ok=True)


CFG = load()
#: mtime of the file CFG was read from, so refresh() can tell when it changed
_MTIME = CONFIG_PATH.stat().st_mtime

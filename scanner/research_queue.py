"""The queue the dashboard writes and Claude reads (spec 16.1).

Deliberately a plain JSON file rather than anything cleverer: the owner presses a button,
then later tells Claude "research my picks". Two processes never need to write at the
same moment, and a file he can open and read himself is worth more here than a database.

The write is atomic (temp file then replace), so an interrupted save cannot leave a
half-written queue. It is not locked: if the dashboard and Claude did write in the same
instant, one request could be lost. That is accepted -- the fix would be a lock file for
a problem that needs two hands on two keyboards.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path

from .calendar import IST
from .config import RESEARCH, RESEARCH_QUEUE_PATH, RESEARCH_REPORTS

log = logging.getLogger(__name__)

PENDING = "pending"
DONE = "done"
FAILED = "failed"


@dataclass(frozen=True)
class Request:
    symbol: str
    isin: str
    scan_date: str
    state_code: str
    requested_at: str
    status: str = PENDING
    report_path: str | None = None
    error: str | None = None

    @classmethod
    def from_dict(cls, raw: dict) -> Request:
        return cls(
            symbol=str(raw.get("symbol", "")),
            isin=str(raw.get("isin", "")),
            scan_date=str(raw.get("scan_date", "")),
            state_code=str(raw.get("state_code", "")),
            requested_at=str(raw.get("requested_at", "")),
            status=str(raw.get("status", PENDING)),
            report_path=raw.get("report_path"),
            error=raw.get("error"),
        )

    def as_dict(self) -> dict:
        out = {
            "symbol": self.symbol, "isin": self.isin,
            "requested_at": self.requested_at, "scan_date": self.scan_date,
            "state_code": self.state_code, "status": self.status,
        }
        if self.report_path:
            out["report_path"] = self.report_path
        if self.error:
            out["error"] = self.error
        return out

    @property
    def key(self) -> tuple[str, str]:
        """What makes a request a duplicate: the same symbol on the same scan date."""
        return (self.symbol.upper(), self.scan_date)


def load() -> list[Request]:
    if not RESEARCH_QUEUE_PATH.exists():
        return []
    try:
        blob = json.loads(RESEARCH_QUEUE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        log.warning("research queue unreadable (%s); treating it as empty", e)
        return []
    return [Request.from_dict(r) for r in blob.get("requests", [])]


def save(requests: list[Request]) -> Path:
    RESEARCH_QUEUE_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "note": "Written by the dashboard's Request Claude research button. "
                "Claude reads this when asked to research your picks; see "
                "RESEARCH_INSTRUCTIONS.md.",
        "requests": [r.as_dict() for r in requests],
    }
    temp = RESEARCH_QUEUE_PATH.with_suffix(".json.part")
    temp.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    temp.replace(RESEARCH_QUEUE_PATH)
    return RESEARCH_QUEUE_PATH


def add(symbol: str, isin: str, scan_date: str | date, state_code: str) -> bool:
    """Queue one stock. False if it is already queued for that scan date (spec 16.1)."""
    scan_date = scan_date.isoformat() if isinstance(scan_date, date) else str(scan_date)
    requests = load()
    candidate = Request(
        symbol=str(symbol).upper(), isin=str(isin), scan_date=scan_date,
        state_code=str(state_code),
        requested_at=datetime.now(IST).isoformat(timespec="seconds"),
    )
    if any(r.key == candidate.key for r in requests):
        return False
    requests.append(candidate)
    save(requests)
    log.info("queued %s (%s) for research", candidate.symbol, scan_date)
    return True


def remove(symbol: str, scan_date: str) -> bool:
    key = (str(symbol).upper(), str(scan_date))
    requests = load()
    kept = [r for r in requests if r.key != key]
    if len(kept) == len(requests):
        return False
    save(kept)
    return True


def pending() -> list[Request]:
    return [r for r in load() if r.status == PENDING]


def _update(symbol: str, scan_date: str, **changes) -> bool:
    key = (str(symbol).upper(), str(scan_date))
    requests = load()
    out = [replace(r, **changes) if r.key == key else r for r in requests]
    found = any(r.key == key for r in requests)
    if found:
        save(out)
    return found


def mark_done(symbol: str, scan_date: str, report_path: str | Path) -> bool:
    return _update(symbol, scan_date, status=DONE,
                   report_path=_relative(report_path), error=None)


def _relative(path: str | Path) -> str:
    """Store the path relative to the project root, with forward slashes.

    An absolute path would put the owner's home directory into a file that gets
    committed, and would break the moment the project folder moved.
    """
    from .config import ROOT

    candidate = Path(path)
    try:
        candidate = candidate.resolve().relative_to(ROOT.resolve())
    except ValueError:
        pass
    return candidate.as_posix()


def mark_failed(symbol: str, scan_date: str, error: str) -> bool:
    return _update(symbol, scan_date, status=FAILED, error=str(error),
                   report_path=None)


# -------------------------------------------------------------------------- reports

def report_path(scan_date: str | date, symbol: str) -> Path:
    """research/reports/YYYY-MM-DD/SYMBOL.md (spec 16.2)."""
    scan_date = scan_date.isoformat() if isinstance(scan_date, date) else str(scan_date)
    return RESEARCH_REPORTS / scan_date / f"{str(symbol).upper()}.md"


def reports_for(symbol: str) -> list[Path]:
    """Every report for a symbol, newest scan date first."""
    if not RESEARCH_REPORTS.exists():
        return []
    name = f"{str(symbol).upper()}.md"
    found = [day / name for day in sorted(RESEARCH_REPORTS.iterdir(), reverse=True)
             if day.is_dir() and (day / name).exists()]
    return found


def newest_report(symbol: str) -> Path | None:
    found = reports_for(symbol)
    return found[0] if found else None


def report_date(path: Path) -> str:
    """The scan date a report belongs to, taken from its folder."""
    return path.parent.name


def instructions_path() -> Path:
    return RESEARCH / "RESEARCH_INSTRUCTIONS.md"

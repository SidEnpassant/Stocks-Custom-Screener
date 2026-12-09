"""One rate-limited, cookie-warmed requests.Session for every NSE download (spec 6.2).

Verified behaviour this implements (docs/SOURCES.md s0):
  * https://www.nseindia.com/ returns 403 even with browser headers. The warm-up page is
    /all-reports, which returns 200 and sets AKA_A2, _abck, bm_sz, nsit.
  * Plain file downloads from nsearchives.nseindia.com need no cookies; only
    www.nseindia.com/api/* do.
  * A 404 body is gzipped HTML. requests decodes it, so a 404 is detected by status only.

Every raw file is saved unchanged before any parsing, so re-parsing never needs the
network, and a half-finished backfill resumes by skipping files that already exist.
"""

from __future__ import annotations

import logging
import time
from datetime import date
from pathlib import Path
from typing import Any

import requests

from .config import CFG, LOGS, ensure_dirs

log = logging.getLogger(__name__)


class NseError(RuntimeError):
    """A request failed after every retry."""


class NotPublished(NseError):
    """404: the file does not exist (holiday, pre-dates the format, or not published yet)."""


def setup_logging(day: date | None = None, console: bool = True) -> Path:
    """Send this run's log to data/logs/scan_YYYY-MM-DD.log. Returns the path."""
    ensure_dirs()
    path = LOGS / f"scan_{(day or date.today()).isoformat()}.log"
    root = logging.getLogger()
    if any(getattr(h, "_nse_scanner", False) for h in root.handlers):
        return path
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    fh = logging.FileHandler(path, encoding="utf-8")
    fh.setFormatter(fmt)
    fh._nse_scanner = True  # type: ignore[attr-defined]
    root.addHandler(fh)
    if console:
        sh = logging.StreamHandler()
        sh.setFormatter(logging.Formatter("%(message)s"))
        sh.setLevel(logging.INFO)
        sh._nse_scanner = True  # type: ignore[attr-defined]
        root.addHandler(sh)
    root.setLevel(logging.DEBUG)
    return path


class NseClient:
    """Rate-limited NSE downloader. Use as a context manager, or call close()."""

    def __init__(self, *, rate_limit: float | None = None) -> None:
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": CFG.nse.user_agent,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
                "Referer": "https://www.nseindia.com/",
                "Connection": "keep-alive",
            }
        )
        self._rate = CFG.nse.min_seconds_between_requests if rate_limit is None else rate_limit
        self._last_request = 0.0
        self._warmed: set[str] = set()

    # -- plumbing ---------------------------------------------------------------

    def __enter__(self) -> NseClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self.session.close()

    def _wait(self) -> None:
        gap = time.monotonic() - self._last_request
        if gap < self._rate:
            time.sleep(self._rate - gap)
        self._last_request = time.monotonic()

    def warm_up(self, url: str | None = None) -> None:
        """GET a normal page so the session picks up cookies. Idempotent per URL."""
        target = url or CFG.nse.warmup_url
        if target in self._warmed:
            return
        self._wait()
        try:
            r = self.session.get(target, timeout=CFG.nse.timeout_seconds)
            log.debug("warm-up %s -> %s %dB", target, r.status_code, len(r.content))
            if r.ok:
                self._warmed.add(target)
            else:
                log.warning("warm-up %s returned %s", target, r.status_code)
        except requests.RequestException as e:
            log.warning("warm-up %s failed: %s", target, e)

    # -- requests ---------------------------------------------------------------

    def get(self, url: str, *, api: bool = False, referer: str | None = None) -> bytes:
        """GET one URL with retries. Raises NotPublished on 404, NseError otherwise."""
        if api:
            self.warm_up(referer or CFG.nse.warmup_url)
        headers: dict[str, str] = {}
        if api:
            headers |= {"Accept": "application/json, text/plain, */*",
                        "X-Requested-With": "XMLHttpRequest"}
        if referer:
            headers["Referer"] = referer

        backoff = list(CFG.nse.retry_backoff_seconds)
        attempts = CFG.nse.max_retries
        last = ""
        for attempt in range(1, attempts + 1):
            self._wait()
            t0 = time.monotonic()
            try:
                r = self.session.get(url, headers=headers, timeout=CFG.nse.timeout_seconds)
                secs = time.monotonic() - t0
                log.debug("GET %s -> %s %dB %.1fs", url, r.status_code, len(r.content), secs)

                if r.status_code == 200:
                    return r.content
                if r.status_code == 404:
                    raise NotPublished(f"404 {url}")
                if r.status_code in (401, 403):
                    # Cookies went stale: drop them, re-warm, retry.
                    last = f"HTTP {r.status_code}"
                    self._warmed.discard(referer or CFG.nse.warmup_url)
                    self.session.cookies.clear()
                    self.warm_up(referer or CFG.nse.warmup_url)
                elif r.status_code == 429 or r.status_code >= 500:
                    last = f"HTTP {r.status_code}"
                else:
                    raise NseError(f"HTTP {r.status_code} {url}")
            except requests.RequestException as e:
                last = repr(e)
                log.debug("GET %s failed: %s", url, last)

            if attempt < attempts:
                pause = backoff[min(attempt - 1, len(backoff) - 1)]
                log.info("retry %d/%d in %ds (%s) %s", attempt, attempts - 1, pause, last, url)
                time.sleep(pause)

        raise NseError(f"gave up after {attempts} attempts ({last}) {url}")

    def get_json(self, url: str, *, referer: str | None = None) -> Any:
        import json

        return json.loads(self.get(url, api=True, referer=referer))

    def download(self, url: str, dest: Path, *, api: bool = False,
                 referer: str | None = None, refresh: bool = False) -> Path:
        """Save a URL to dest unchanged. Skips the request if dest already exists.

        That skip is what makes the backfill resumable (spec 6.8).
        """
        if dest.exists() and not refresh and dest.stat().st_size > 0:
            log.debug("have %s, skipping download", dest.name)
            return dest
        body = self.get(url, api=api, referer=referer)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        tmp.write_bytes(body)
        tmp.replace(dest)  # atomic, so an interrupted run never leaves a truncated file
        log.info("saved %s (%d bytes)", dest.name, len(body))
        return dest

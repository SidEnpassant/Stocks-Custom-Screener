"""Fetch the stored data when starting with an empty `data/` (section 21.6).

Streamlit Community Cloud gives the app a fresh container on every restart, holding
only what is in the git repository -- and the scanner's data is not in the repository,
because one evening scan rewrites ~132 MB of per-symbol history files and git keeps
every version forever. The GitHub Actions workflows publish it as release assets
instead, and this fetches those on first use.

It does nothing when `data/` already has results in it, so a laptop or a server with
its own data never touches the network here.
"""

from __future__ import annotations

import logging
import tarfile
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from scanner.config import CFG, DATA, RESULTS, ROOT, ensure_dirs

log = logging.getLogger(__name__)

#: the assets data.sh publishes, in the order they are unpacked.
#: live last, so today's ticks and scan table land on top of the archive.
ASSETS = ("core.tar.gz", "intraday.tar.gz", "live.tar.gz")

#: the one that changes during a session, and so the only one worth re-fetching
LIVE_ASSET = "live.tar.gz"


def _base_url() -> str:
    try:
        return str(CFG.cloud.data_release_url).rstrip("/")
    except AttributeError:
        return ""


def have_data() -> bool:
    """True when this machine already has scan results of its own."""
    return RESULTS.exists() and any(RESULTS.glob("*.parquet"))


def fetch(force: bool = False) -> list[str]:
    """Download and unpack the release assets. Returns the ones that arrived.

    Safe to call on every start: it returns immediately when data is already present.
    A missing asset is not an error -- the first ever run has published none yet.
    """
    if not force and have_data():
        return []
    base = _base_url()
    if not base:
        log.info("bootstrap: no [cloud].data_release_url; nothing to fetch")
        return []

    ensure_dirs()
    got: list[str] = []
    for name in ASSETS:
        url = f"{base}/{name}"
        try:
            with tempfile.NamedTemporaryFile(suffix=".tar.gz", delete=False) as tmp:
                path = Path(tmp.name)
            urllib.request.urlretrieve(url, path)          # noqa: S310 - https, from config
            with tarfile.open(path) as tar:
                # `data` refuses absolute paths, "..", links and device files: the
                # tarball is fetched over the network and is not trusted to be tame.
                tar.extractall(ROOT, filter="data")
            got.append(name)
            log.info("bootstrap: unpacked %s", name)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                log.info("bootstrap: %s not published yet", name)
            else:
                log.warning("bootstrap: %s failed: %s", name, exc)
        except Exception as exc:
            log.warning("bootstrap: %s failed: %s", name, exc)
        finally:
            path.unlink(missing_ok=True)
    return got


def fetch_live() -> bool:
    """Re-fetch only today's ticks and scan table. True if something arrived.

    `fetch` runs once, when a container starts with nothing. That is no use during a
    session: the recorder republishes this asset every few minutes, and without
    pulling it again the dashboard would show whatever happened to be published when
    its container booted, for the rest of the day.
    """
    base = _base_url()
    if not base:
        return False
    ensure_dirs()
    url = f"{base}/{LIVE_ASSET}"
    path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".tar.gz", delete=False) as tmp:
            path = Path(tmp.name)
        urllib.request.urlretrieve(url, path)          # noqa: S310 - https, from config
        with tarfile.open(path) as tar:
            tar.extractall(ROOT, filter="data")
        return True
    except urllib.error.HTTPError as exc:
        if exc.code != 404:                            # 404 = nothing published today
            log.warning("bootstrap: %s failed: %s", LIVE_ASSET, exc)
        return False
    except Exception as exc:
        log.warning("bootstrap: %s failed: %s", LIVE_ASSET, exc)
        return False
    finally:
        if path is not None:
            path.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Fetch published scanner data.")
    parser.add_argument("--force", action="store_true",
                        help="fetch even when data/ already has results")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    got = fetch(force=args.force)
    print(f"fetched: {', '.join(got) if got else 'nothing'}"
          f" (data present: {have_data()})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

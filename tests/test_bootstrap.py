"""Fetching published data, and the workflows that publish it (spec 21.6).

Nothing here reaches the network: the download is pointed at a file:// URL built in a
temporary directory, which exercises the same urlretrieve/tarfile path.
"""

from __future__ import annotations

import re
import subprocess
import tarfile
from pathlib import Path

import pytest

from scanner import bootstrap

ROOT = Path(__file__).resolve().parents[1]


def _tarball(where: Path, name: str, inside: dict[str, str]) -> Path:
    """A .tar.gz shaped like the ones data.sh publishes."""
    staging = where / "staging"
    for rel, text in inside.items():
        f = staging / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    path = where / name
    with tarfile.open(path, "w:gz") as tar:
        for rel in inside:
            tar.add(staging / rel, arcname=rel)
    return path


def test_nothing_is_fetched_when_this_machine_has_its_own_data(monkeypatch, tmp_path):
    """A laptop or server must never touch the network for this."""
    results = tmp_path / "results"
    results.mkdir()
    (results / "2026-12-18.parquet").write_bytes(b"not really a parquet")
    monkeypatch.setattr(bootstrap, "RESULTS", results)

    called = []
    monkeypatch.setattr(bootstrap.urllib.request, "urlretrieve",
                        lambda *a, **k: called.append(a))
    assert bootstrap.fetch() == []
    assert called == [], "it must not download when data is already present"
    assert bootstrap.have_data()


def test_an_empty_machine_unpacks_what_was_published(monkeypatch, tmp_path):
    served = tmp_path / "served"
    served.mkdir()
    _tarball(served, "core.tar.gz", {"data/results/2026-12-18.parquet": "core"})
    _tarball(served, "intraday.tar.gz", {"data/intraday/ticks-2026-12-18.parquet": "ticks"})

    target = tmp_path / "root"
    target.mkdir()
    monkeypatch.setattr(bootstrap, "ROOT", target)
    monkeypatch.setattr(bootstrap, "RESULTS", target / "data" / "results")
    monkeypatch.setattr(bootstrap, "ensure_dirs", lambda: None)
    monkeypatch.setattr(bootstrap, "_base_url", lambda: served.as_uri())

    got = bootstrap.fetch()
    assert got == ["core.tar.gz", "intraday.tar.gz"]
    assert (target / "data" / "results" / "2026-12-18.parquet").read_text() == "core"
    assert (target / "data" / "intraday" / "ticks-2026-12-18.parquet").exists()


def test_an_asset_that_was_never_published_is_not_an_error(monkeypatch, tmp_path):
    """The first ever run has published nothing; the scanner just backfills."""
    served = tmp_path / "served"
    served.mkdir()                                   # deliberately empty
    target = tmp_path / "root"
    target.mkdir()
    monkeypatch.setattr(bootstrap, "ROOT", target)
    monkeypatch.setattr(bootstrap, "RESULTS", target / "data" / "results")
    monkeypatch.setattr(bootstrap, "ensure_dirs", lambda: None)
    monkeypatch.setattr(bootstrap, "_base_url", lambda: served.as_uri())

    assert bootstrap.fetch() == []                   # and no exception


def test_a_tarball_cannot_write_outside_the_project(monkeypatch, tmp_path):
    """It is fetched over the network, so it is not trusted to be tame.

    tarfile's `data` filter refuses absolute paths, `..`, links and device files.
    Without it a malicious or corrupted asset could overwrite anything the process can.
    """
    served = tmp_path / "served"
    served.mkdir()

    staging = tmp_path / "evil"
    staging.mkdir()
    (staging / "payload").write_text("pwned", encoding="utf-8")
    with tarfile.open(served / "core.tar.gz", "w:gz") as tar:
        tar.add(staging / "payload", arcname="../../escaped.txt")

    target = tmp_path / "root"
    target.mkdir()
    monkeypatch.setattr(bootstrap, "ROOT", target)
    monkeypatch.setattr(bootstrap, "RESULTS", target / "data" / "results")
    monkeypatch.setattr(bootstrap, "ensure_dirs", lambda: None)
    monkeypatch.setattr(bootstrap, "_base_url", lambda: served.as_uri())

    bootstrap.fetch()                                 # must not raise, must not escape
    assert not (tmp_path / "escaped.txt").exists(), "the tarball escaped the project"
    assert not (tmp_path.parent / "escaped.txt").exists()


def test_no_url_configured_means_no_fetch(monkeypatch, tmp_path):
    monkeypatch.setattr(bootstrap, "RESULTS", tmp_path / "nothing")
    monkeypatch.setattr(bootstrap, "_base_url", lambda: "")
    assert bootstrap.fetch() == []


# -- the workflows that publish it --------------------------------------------------

WORKFLOWS = ROOT / ".github" / "workflows"


def test_the_workflows_and_their_helper_exist():
    for name in ("scan.yml", "intraday.yml", "data.sh"):
        assert (WORKFLOWS / name).exists(), f"{name} is missing"
    raw = (WORKFLOWS / "data.sh").read_bytes()
    assert b"\r\n" not in raw, "data.sh has CRLF; a runner will not execute it"
    assert raw.startswith(b"#!"), "data.sh needs a shebang"

    # The workflows call ./data.sh on a fresh checkout, where no chmod step can run,
    # so the bit has to be in git. Windows sets core.filemode=false and silently
    # commits 100644, which fails on the runner with "Permission denied".
    mode = subprocess.run(["git", "ls-files", "-s", ".github/workflows/data.sh"],
                          cwd=ROOT, capture_output=True, text=True).stdout.split()
    assert mode and mode[0] == "100755", f"data.sh is not executable in git: {mode}"


def test_the_intraday_chain_starts_early_enough_to_survive_a_late_scheduler():
    """Two caps shape this, and the test exists so neither is quietly broken.

    A job dies at 6 hours against a 6h15m session. And GitHub's scheduler ran this
    repo's workflows 3h21m to 4h12m late on 18-19 Dec 2026, so a cron set for the open
    would have missed the morning. The chain therefore starts hours early and hands
    over until a leg is alive at 09:15.
    """
    text = (WORKFLOWS / "intraday.yml").read_text(encoding="utf-8")
    leg = (WORKFLOWS / "_record.yml").read_text(encoding="utf-8")

    assert "needs: leg1" in text and "needs: leg2" in text, "the legs must hand over"
    assert text.count("if: always()") >= 2, "a dead leg must not end the chain"
    assert "--stop-after-close" in leg, "legs past the close must exit, not idle"

    # a leg must fit inside the 6-hour kill, with room left to store what it recorded
    timeout = int(re.search(r"timeout-minutes:\s*(\d+)", leg).group(1))
    assert timeout < 360, f"timeout {timeout} would be killed mid-run"
    per_leg = int(re.search(r"default: '(\d+)'", text).group(1))
    assert per_leg < timeout, f"a leg records {per_leg}m inside a {timeout}m job"

    # the chain must still reach the close from a start this far before the open
    cron_h = int(re.search(r"cron: '0 (\d+) \* \* ", text).group(1))
    starts_ist = (cron_h + 5.5) % 24                       # UTC -> IST
    legs = text.count("uses: ./.github/workflows/_record.yml")
    covered_until = starts_ist + legs * per_leg / 60.0
    assert covered_until >= 15.5, (
        f"{legs} legs of {per_leg}m from {starts_ist:.1f} IST stop at "
        f"{covered_until:.1f}, before the 15:30 close")
    # and it must begin before the open, or the open is missed even when cron is punctual
    assert starts_ist < 9.25, f"the chain starts at {starts_ist:.1f} IST, after the open"
    headroom = 9.25 - starts_ist
    assert headroom >= 4.0, (
        f"only {headroom:.1f}h of slack against a scheduler measured 4.2h late")


def test_the_scan_workflow_tolerates_nse_not_having_published():
    text = (WORKFLOWS / "scan.yml").read_text(encoding="utf-8")
    assert "status -eq 2" in text, "exit 2 is 'not published yet', not a failure"
    assert text.count("cron:") >= 2, "it must retry later, like the Windows task"
    assert "contents: write" in text, "or it cannot replace the release asset"
    assert "concurrency:" in text, "two scans must not write the release at once"


def test_the_data_helper_never_stores_the_re_downloadable_raw_files():
    """data/raw is 159 MB of bhavcopies the scan can fetch again."""
    text = (WORKFLOWS / "data.sh").read_text(encoding="utf-8")
    assert "--clobber" in text, "the asset is replaced in place, not piled up"
    core = text.split("core)")[1].split(";;")[0]
    assert "history" in core and "results" in core
    assert "raw" not in core, "raw must never be stored"


def test_the_live_asset_is_refetched_not_just_fetched_once(monkeypatch, tmp_path):
    """fetch() runs once per container; a session needs the newer file each time.

    Without this the cloud dashboard would show whatever was published at the moment
    its container happened to boot, for the rest of the trading day.
    """
    served = tmp_path / "served"
    served.mkdir()
    target = tmp_path / "root"
    target.mkdir()
    monkeypatch.setattr(bootstrap, "ROOT", target)
    monkeypatch.setattr(bootstrap, "ensure_dirs", lambda: None)
    monkeypatch.setattr(bootstrap, "_base_url", lambda: served.as_uri())

    # nothing published today is normal before the first scan, and not an error
    assert bootstrap.fetch_live() is False

    _tarball(served, "live.tar.gz", {"data/intraday/scan-2026-12-29.parquet": "first"})
    assert bootstrap.fetch_live() is True
    out = target / "data" / "intraday" / "scan-2026-12-29.parquet"
    assert out.read_text() == "first"

    # the recorder republishes every few minutes; a second call must take the newer one
    (served / "live.tar.gz").unlink()
    _tarball(served, "live.tar.gz", {"data/intraday/scan-2026-12-29.parquet": "second"})
    assert bootstrap.fetch_live() is True
    assert out.read_text() == "second", "the page would be stuck on the boot-time copy"


def test_the_live_set_carries_only_today(monkeypatch):
    """The point of a separate live asset is that it is small enough to send often."""
    text = (WORKFLOWS / "data.sh").read_text(encoding="utf-8")
    live = text.split('if [ "$what" = "live" ]')[1].split("else")[0]
    assert "ticks-$today" in live and "scan-$today" in live
    assert "history" not in live, "the live asset must not drag the archive with it"

    leg = (WORKFLOWS / "_record.yml").read_text(encoding="utf-8")
    assert "push live" in leg, "nothing would publish during the leg"
    assert "sleep 300" in leg, "it must publish while recording, not only at the end"

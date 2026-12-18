"""Every dashboard page must render without raising (spec 18.7).

Streamlit's AppTest runs a page in-process, so this catches the mistakes that are
otherwise only visible in a browser: a bad column name, a missing file, an API that
changed. It does not check how anything looks.
"""

from __future__ import annotations

from pathlib import Path

import pytest

st_testing = pytest.importorskip("streamlit.testing.v1")
AppTest = st_testing.AppTest

ROOT = Path(__file__).resolve().parents[1]
PAGES = [
    "dashboard/app.py",
    "dashboard/pages/1_Today.py",
    "dashboard/pages/2_Stock.py",
    "dashboard/pages/3_Penny_and_SME.py",
    "dashboard/pages/4_History.py",
    "dashboard/pages/5_Backtest.py",
    "dashboard/pages/6_Simulation.py",
    "dashboard/pages/7_Intraday.py",
]


@pytest.mark.parametrize("page", PAGES, ids=[Path(p).stem for p in PAGES])
def test_the_page_renders(page):
    app = AppTest.from_file(str(ROOT / page), default_timeout=120)
    app.run()
    assert not app.exception, f"{page} raised: {app.exception}"


def test_every_spec_page_exists():
    """Spec 12 names six pages, plus the intraday page from section 21."""
    found = sorted(p.name for p in (ROOT / "dashboard" / "pages").glob("*.py"))
    assert found == ["1_Today.py", "2_Stock.py", "3_Penny_and_SME.py", "4_History.py",
                     "5_Backtest.py", "6_Simulation.py",
                     # section 21, added after the spec's original six
                     "7_Intraday.py"]


def test_the_batch_wrappers_exist():
    for name in ("run_scan.bat", "run_dashboard.bat"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert ".venv" in text
        assert "%~dp0" in text          # runs from its own folder, wherever it is called
        # a stray control byte once ate the backslash of dashboard\app.py, and the
        # terminal printed the result as "dashboardpp.py"
        assert not [c for c in text if ord(c) < 32 and c not in "\r\n\t"]
    assert "dashboard\\app.py" in (ROOT / "run_dashboard.bat").read_text(encoding="utf-8")
    assert "scanner.daily" in (ROOT / "run_scan.bat").read_text(encoding="utf-8")


def test_the_scheduler_script_points_at_the_scan_wrapper():
    """The scheduled task is what keeps the forward test fed."""
    text = (ROOT / "tools" / "schedule_scan.ps1").read_text(encoding="utf-8")
    assert "run_scan.bat" in text
    assert "Register-ScheduledTask" in text
    assert "Unregister-ScheduledTask" in text          # -Remove must really undo it
    # the two defaults that would silently skip runs
    assert "-AllowStartIfOnBatteries" in text
    assert "-StartWhenAvailable" in text


def test_conviction_rule_needs_the_regime_and_drops_penny_and_sme(monkeypatch):
    """config.toml's [conviction] rule, which the Today page offers by default."""
    from datetime import date

    import pandas as pd

    from scanner import forward

    rows = pd.DataFrame([
        {"symbol": "KEEP", "state_code": "L", "board": "main", "flags": [],
         "room_pct": 5.0},
        {"symbol": "TIGHT", "state_code": "G", "board": "main", "flags": [],
         "room_pct": 1.0},
        {"symbol": "WRONGSETUP", "state_code": "E", "board": "main", "flags": [],
         "room_pct": 2.0},
        {"symbol": "SMEONE", "state_code": "L", "board": "SME", "flags": [],
         "room_pct": 2.0},
        {"symbol": "CHEAP", "state_code": "L", "board": "main", "flags": ["PENNY"],
         "room_pct": 2.0},
    ])
    monkeypatch.setattr(forward, "above_cloud_on", lambda day: True)
    kept = forward.pick(rows, date(2026, 12, 9))
    assert list(kept["symbol"]) == ["TIGHT", "KEEP"]      # sorted by room_pct ascending

    # below the cloud the rule shows nothing rather than a weaker list
    monkeypatch.setattr(forward, "above_cloud_on", lambda day: False)
    assert forward.pick(rows, date(2026, 12, 9)).empty
    monkeypatch.setattr(forward, "above_cloud_on", lambda day: None)
    assert forward.pick(rows, date(2026, 12, 9)).empty


def test_latest_json_keeps_the_newest_date(tmp_path, monkeypatch):
    """Re-scanning an old date must not make the header report stale data."""
    import json
    from datetime import date

    import pandas as pd

    from scanner import scan

    monkeypatch.setattr(scan, "RESULTS", tmp_path)
    monkeypatch.setattr(scan, "ensure_dirs", lambda: None)
    empty = pd.DataFrame(columns=scan.RESULT_COLUMNS)

    scan.write_results(scan.ScanResult(date=date(2026, 12, 9), results=empty))
    assert json.loads((tmp_path / "latest.json").read_text())["data_date"] == "2026-12-09"

    # an older date still writes its own results file, but does not take over latest.json
    scan.write_results(scan.ScanResult(date=date(2026, 11, 3), results=empty))
    assert (tmp_path / "2026-11-03.parquet").exists()
    assert json.loads((tmp_path / "latest.json").read_text())["data_date"] == "2026-12-09"

    # a newer one does
    scan.write_results(scan.ScanResult(date=date(2026, 12, 10), results=empty))
    assert json.loads((tmp_path / "latest.json").read_text())["data_date"] == "2026-12-10"


def test_the_linux_deploy_files_would_actually_run():
    """docs/DEPLOY.md installs these on a server, where a CRLF is fatal.

    A shell script with CRLF line endings fails as `bad interpreter: ...bash^M`,
    and the systemd units must point at the script's real path. .gitattributes
    keeps git from reintroducing CRLF on a Windows checkout.
    """
    deploy = ROOT / "deploy"
    script = deploy / "run_scan.sh"
    units = [deploy / n for n in ("nse-scan.service", "nse-scan.timer",
                                  "nse-dashboard.service", "nse-intraday.service")]

    for path in [script, *units]:
        raw = path.read_bytes()
        assert b"\r\n" not in raw, f"{path.name} has CRLF; it will not run on Linux"

    text = script.read_text(encoding="utf-8")
    assert text.startswith("#!"), "run_scan.sh needs a shebang"
    assert "scanner.daily" in text
    assert ".venv/bin/python" in text                  # not Scripts/, not bare python

    service = (deploy / "nse-scan.service").read_text(encoding="utf-8")
    assert "deploy/run_scan.sh" in service             # the unit finds the script
    assert "SuccessExitStatus=0 2" in service          # exit 2 is "NSE not published"

    timer = (deploy / "nse-scan.timer").read_text(encoding="utf-8")
    assert "19:00:00" in timer                         # same hour as the Windows task
    assert "Persistent=true" in timer                  # a missed run still happens
    assert "WantedBy=timers.target" in timer           # or `enable` does nothing

    # Streamlit has no login of its own: it must not be reachable from outside.
    dash = (deploy / "nse-dashboard.service").read_text(encoding="utf-8")
    assert "--server.address 127.0.0.1" in dash
    directives = [ln for ln in dash.splitlines() if not ln.lstrip().startswith("#")]
    assert "0.0.0.0" not in "\n".join(directives)   # the comment may mention it

    # the recorder runs itself on a clock, so it must be a plain long-running
    # service -- a timer pair here could be left half-enabled
    rec = (deploy / "nse-intraday.service").read_text(encoding="utf-8")
    assert "scanner.intraday" in rec
    assert ".venv/bin/python" in rec
    assert "Restart=always" in rec
    assert not (deploy / "nse-intraday.timer").exists(), \
        "the recorder is clock-aware in Python; a timer would duplicate that"

    # pruning has to be wired to something, or keep_days never takes effect
    assert "scanner.intraday --prune" in text
    assert "exit $status" in text, "housekeeping must not mask the scan's exit code"

    attrs = (ROOT / ".gitattributes").read_text(encoding="utf-8")
    for pattern in ("*.sh", "*.service", "*.timer"):
        assert f"{pattern}" in attrs and "eol=lf" in attrs


def test_the_lock_file_pins_what_the_server_installs():
    """requirements.txt has no upper bounds; the server must not drift off it."""
    lock = (ROOT / "requirements.lock.txt").read_text(encoding="utf-8")
    pinned = dict(line.split("==", 1) for line in lock.splitlines()
                  if "==" in line and not line.startswith("#"))
    for package in ("pandas", "numpy", "pyarrow", "streamlit", "plotly", "requests"):
        assert package in pinned, f"{package} is not pinned in requirements.lock.txt"


def test_the_watchlist_says_what_the_capital_can_actually_hold():
    """The top-N cut plus its affordability columns (config.toml [watchlist]).

    The point of the three added columns is the small-account arithmetic, so that is
    what is checked: whole lots only, zero when the close is above one slot, and a
    round trip that matches the cost model at the position actually taken.
    """
    import pandas as pd

    from dashboard.common import watchlist
    from scanner.config import CFG
    from scanner.costs import round_trip_pct

    size = int(CFG.watchlist.size)
    slot = float(CFG.watchlist.capital_inr) / size
    picked = pd.DataFrame({
        "symbol": [f"S{i}" for i in range(size + 5)],
        # cheap, exactly one slot, priced out, then a lot of 10 -- the rest filler
        "close": [10.0, slot, slot * 2, slot / 50] + [50.0] * (size + 1),
        "lot_size": [1, 1, 1, 10] + [1] * (size + 1),
    })

    top = watchlist(picked)
    assert len(top) == size, "the view must cut to [watchlist].size"
    assert list(top["symbol"]) == list(picked["symbol"][:size]), "order must not change"

    rows = top.set_index("symbol")
    assert rows.loc["S0", "shares"] == int(slot // 10.0)
    assert rows.loc["S1", "shares"] == 1                  # exactly one slot buys one
    assert rows.loc["S2", "shares"] == 0                  # priced out of a slot
    assert rows.loc["S2", "position_inr"] == 0.0
    assert pd.isna(rows.loc["S2", "cost_pct"])            # no trade, no cost
    assert rows.loc["S3", "shares"] % 10 == 0, "must buy whole lots"
    assert rows.loc["S3", "position_inr"] <= slot

    for symbol in ("S0", "S1", "S3"):
        value = float(rows.loc[symbol, "position_inr"])
        assert rows.loc[symbol, "cost_pct"] == pytest.approx(
            round_trip_pct(value, value))

    # The reason the view exists: splitting small costs more than holding one name.
    whole = round_trip_pct(float(CFG.watchlist.capital_inr),
                           float(CFG.watchlist.capital_inr))
    assert round_trip_pct(slot, slot) > whole

    assert watchlist(picked.iloc[0:0]).empty


def test_a_running_dashboard_picks_up_an_edit_to_config_toml(tmp_path):
    """header() calls config.refresh(), so a page never serves stale thresholds.

    Lives here because the dashboard is the only long-running process in the project
    and so the only one this matters to: the scan reads config.toml fresh each run.
    The real failure it prevents is a page raising "config.toml has no ..." against a
    file that plainly has it, because the process started before the table was added.
    """
    from scanner import config as config_mod

    original = config_mod.CONFIG_PATH.read_text(encoding="utf-8")
    before = int(config_mod.CFG.watchlist.size)   # whatever config.toml says today
    block = f"[watchlist]\nsize = {before}"
    assert original.count(block) == 1, "the test edits this block; it moved"

    edited = tmp_path / "config.toml"
    edited.write_text(original.replace(block, f"[watchlist]\nsize = {before + 1}"),
                      encoding="utf-8")
    try:
        same = config_mod.refresh(edited)
        assert same is config_mod.CFG, "callers hold this object; it must not be swapped"
        assert int(config_mod.CFG.watchlist.size) == before + 1, "edit not picked up"
    finally:
        config_mod._MTIME = 0.0          # force the restore even on an equal mtime
        config_mod.refresh(config_mod.CONFIG_PATH)

    assert int(config_mod.CFG.watchlist.size) == before
    assert config_mod.CONFIG_PATH.read_text(encoding="utf-8") == original

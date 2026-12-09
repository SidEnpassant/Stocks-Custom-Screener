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
]


@pytest.mark.parametrize("page", PAGES, ids=[Path(p).stem for p in PAGES])
def test_the_page_renders(page):
    app = AppTest.from_file(str(ROOT / page), default_timeout=120)
    app.run()
    assert not app.exception, f"{page} raised: {app.exception}"


def test_every_spec_page_exists():
    """Spec 12 names six pages; all six must be present and numbered."""
    found = sorted(p.name for p in (ROOT / "dashboard" / "pages").glob("*.py"))
    assert found == ["1_Today.py", "2_Stock.py", "3_Penny_and_SME.py", "4_History.py",
                     "5_Backtest.py", "6_Simulation.py"]


def test_the_batch_wrappers_exist():
    for name in ("run_scan.bat", "run_dashboard.bat"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert ".venv" in text
        assert "%~dp0" in text          # runs from its own folder, wherever it is called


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

"""The research queue (spec 16.1) and the Analysis panel's inputs."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from scanner import research_queue as queue


@pytest.fixture
def temp_queue(tmp_path, monkeypatch):
    """Point the queue and the reports folder at a temp directory."""
    research = tmp_path / "research"
    reports = research / "reports"
    reports.mkdir(parents=True)
    monkeypatch.setattr(queue, "RESEARCH", research)
    monkeypatch.setattr(queue, "RESEARCH_QUEUE_PATH", research / "queue.json")
    monkeypatch.setattr(queue, "RESEARCH_REPORTS", reports)
    return research


# ------------------------------------------------------------------------ the queue

def test_an_empty_queue_reads_as_empty(temp_queue):
    assert queue.load() == []
    assert queue.pending() == []


def test_adding_three_stocks_gives_three_pending_requests(temp_queue):
    """Spec phase 5 acceptance: pressing the button on 3 stocks queues 3."""
    for symbol, isin, code in [("TCS", "INE467B01029", "D"),
                               ("BSE", "INE118H01025", "L"),
                               ("ETERNAL", "INE758T01015", "G")]:
        assert queue.add(symbol, isin, "2026-12-09", code)
    waiting = queue.pending()
    assert len(waiting) == 3
    assert {r.symbol for r in waiting} == {"TCS", "BSE", "ETERNAL"}
    assert all(r.status == "pending" for r in waiting)
    assert all(r.scan_date == "2026-12-09" for r in waiting)


def test_the_same_stock_on_the_same_date_is_not_queued_twice(temp_queue):
    assert queue.add("TCS", "INE467B01029", "2026-12-09", "D")
    assert not queue.add("TCS", "INE467B01029", "2026-12-09", "D")
    assert not queue.add("tcs", "INE467B01029", "2026-12-09", "D")   # case ignored
    assert len(queue.load()) == 1


def test_the_same_stock_on_a_different_date_is_a_new_request(temp_queue):
    assert queue.add("TCS", "INE467B01029", "2026-12-08", "D")
    assert queue.add("TCS", "INE467B01029", "2026-12-09", "L")
    assert len(queue.load()) == 2


def test_a_date_object_is_accepted(temp_queue):
    assert queue.add("TCS", "INE467B01029", date(2026, 12, 9), "D")
    assert queue.load()[0].scan_date == "2026-12-09"


def test_marking_done_records_the_report_path(temp_queue):
    queue.add("TCS", "INE467B01029", "2026-12-09", "D")
    path = queue.report_path("2026-12-09", "TCS")
    assert queue.mark_done("TCS", "2026-12-09", path)
    request = queue.load()[0]
    assert request.status == "done"
    assert request.report_path == queue._relative(path)
    assert queue.pending() == []


def test_marking_failed_records_the_error(temp_queue):
    queue.add("TCS", "INE467B01029", "2026-12-09", "D")
    assert queue.mark_failed("TCS", "2026-12-09", "no history stored")
    request = queue.load()[0]
    assert request.status == "failed"
    assert request.error == "no history stored"
    assert request.report_path is None
    assert queue.pending() == []


def test_marking_an_unknown_request_changes_nothing(temp_queue):
    queue.add("TCS", "INE467B01029", "2026-12-09", "D")
    assert not queue.mark_done("NOSUCH", "2026-12-09", "x.md")
    assert not queue.mark_failed("TCS", "1999-01-01", "x")
    assert queue.load()[0].status == "pending"


def test_removing_a_request(temp_queue):
    queue.add("TCS", "INE467B01029", "2026-12-09", "D")
    queue.add("BSE", "INE118H01025", "2026-12-09", "L")
    assert queue.remove("tcs", "2026-12-09")
    assert [r.symbol for r in queue.load()] == ["BSE"]
    assert not queue.remove("TCS", "2026-12-09")


def test_the_file_is_readable_json_with_the_spec_fields(temp_queue):
    queue.add("TCS", "INE467B01029", "2026-12-09", "D")
    blob = json.loads(queue.RESEARCH_QUEUE_PATH.read_text(encoding="utf-8"))
    request = blob["requests"][0]
    for field in ("symbol", "isin", "requested_at", "scan_date", "state_code",
                  "status"):
        assert field in request
    # requested_at carries the IST offset, so a reader can tell when it was queued
    assert request["requested_at"].endswith("+05:30")


def test_a_corrupt_queue_does_not_crash_the_dashboard(temp_queue):
    queue.RESEARCH_QUEUE_PATH.write_text("{not json", encoding="utf-8")
    assert queue.load() == []
    # and adding still works, replacing the broken file
    assert queue.add("TCS", "INE467B01029", "2026-12-09", "D")
    assert len(queue.load()) == 1


def test_saving_is_atomic_and_leaves_no_part_file(temp_queue):
    queue.add("TCS", "INE467B01029", "2026-12-09", "D")
    assert not list(temp_queue.glob("*.part"))


# ----------------------------------------------------------------------- reports

def write_report(temp_queue, scan_date: str, symbol: str, text: str) -> Path:
    folder = temp_queue / "reports" / scan_date
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{symbol}.md"
    path.write_text(text, encoding="utf-8")
    return path


def test_report_path_follows_the_spec_layout(temp_queue):
    path = queue.report_path("2026-12-09", "tcs")
    assert path.parent.name == "2026-12-09"
    assert path.name == "TCS.md"


def test_reports_are_listed_newest_first(temp_queue):
    write_report(temp_queue, "2026-11-03", "TCS", "older")
    write_report(temp_queue, "2026-12-09", "TCS", "newest")
    found = queue.reports_for("TCS")
    assert [queue.report_date(p) for p in found] == ["2026-12-09", "2026-11-03"]
    assert queue.newest_report("TCS").read_text(encoding="utf-8") == "newest"


def test_no_reports_for_an_unresearched_stock(temp_queue):
    write_report(temp_queue, "2026-12-09", "TCS", "x")
    assert queue.reports_for("BSE") == []
    assert queue.newest_report("BSE") is None


def test_reports_folder_missing_is_safe(tmp_path, monkeypatch):
    monkeypatch.setattr(queue, "RESEARCH_REPORTS", tmp_path / "nothing")
    assert queue.reports_for("TCS") == []


# ------------------------------------------------------------------- instructions

def test_the_instructions_exist_and_carry_the_template():
    text = queue.instructions_path().read_text(encoding="utf-8")
    for heading in ("## Chart read", "## News and announcements",
                    "## Results and events ahead", "## Red flags",
                    "## Trade plan", "## Sources"):
        assert heading in text
    assert "research my picks" in text
    # it must not read like a tip sheet
    assert "Never give buy or sell instructions" in text


def test_the_report_path_is_stored_relative_to_the_project():
    """An absolute path would commit the owner's home directory into the queue file."""
    from scanner.config import ROOT

    stored = queue._relative(ROOT / "research" / "reports" / "2026-12-09" / "TCS.md")
    assert stored == "research/reports/2026-12-09/TCS.md"
    assert not Path(stored).is_absolute()
    assert "\\" not in stored                      # forward slashes, so it is portable

    # a path outside the project is left as it is rather than mangled
    outside = queue._relative(Path("/somewhere/else/TCS.md"))
    assert outside.endswith("TCS.md")

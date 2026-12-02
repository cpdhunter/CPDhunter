"""Tests for Daily CPD freshness rules and the 10:00 recovery guard.

Run: python scraper/test_daily_freshness.py

Does not trigger GitHub Actions, does not scrape, and does not write
events.json or source_health.json. Covers the 16 required cases plus
workflow structure checks.
"""
from __future__ import annotations

import hashlib
import os
import re
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import daily_freshness as df

EVENTS_JSON = os.path.join(ROOT, "events.json")
HEALTH_JSON = os.path.join(ROOT, "source_health.json")
UPDATE_YML = os.path.join(ROOT, ".github", "workflows", "update.yml")
GUARD_YML = os.path.join(ROOT, ".github", "workflows", "daily-freshness-guard.yml")
HKT = ZoneInfo("Asia/Hong_Kong")


def _sha(path: str) -> str:
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def _hkt(year, month, day, hour=0, minute=0, second=0) -> datetime:
    return datetime(year, month, day, hour, minute, second, tzinfo=HKT)


def _job_block(text: str, job: str) -> str:
    match = re.search(
        rf"^  {re.escape(job)}:\n(.*?)(?=^  [A-Za-z0-9_-]+:|\Z)",
        text,
        re.M | re.S,
    )
    assert match, f"job {job} not found"
    return match.group(1)


# --- 1-3, 14: freshness rule and timezone ---

def test_1_events_updated_today_fresh():
    now = _hkt(2026, 12, 2, 10, 0)
    assert df.dataset_is_fresh("2026-12-02T06:53+08:00", now) is True
    print("1 events updated today -> fresh OK")


def test_2_events_updated_yesterday_stale():
    now = _hkt(2026, 12, 2, 10, 0)
    assert df.dataset_is_fresh("2026-12-01T18:43+08:00", now) is False
    print("2 events updated yesterday -> stale OK")


def test_3_yesterday_2359_stale_after_midnight_hk():
    now = _hkt(2026, 12, 2, 0, 0, 30)
    assert df.dataset_is_fresh("2026-12-01T23:59+08:00", now) is False
    # Still fresh just before midnight.
    before = _hkt(2026, 12, 1, 23, 59, 30)
    assert df.dataset_is_fresh("2026-12-01T23:59+08:00", before) is True
    print("3 23:59 yesterday -> stale after midnight HK OK")


def test_14_timezone_uses_asia_hong_kong():
    # now is 2026-12-02 16:00 HKT = 2026-12-02 08:00 UTC.
    # updated 2026-12-02 00:30 HKT = 2026-12-01 16:30 UTC.
    # Hong Kong dates match (FRESH). A UTC calendar-date rule would call this STALE.
    now = datetime(2026, 12, 2, 8, 0, tzinfo=ZoneInfo("UTC"))
    updated = "2026-12-02T00:30+08:00"
    assert df.dataset_is_fresh(updated, now) is True
    assert df.hong_kong_date(now).isoformat() == "2026-12-02"
    assert df.hong_kong_date(updated).isoformat() == "2026-12-02"
    assert now.astimezone(ZoneInfo("UTC")).date().isoformat() == "2026-12-02"
    assert df.parse_timestamp(updated).astimezone(ZoneInfo("UTC")).date().isoformat() == "2026-12-01"
    # Brief example: 2026-12-01T23:50+08:00 is stale on 2026-12-02, even morning UTC.
    assert df.dataset_is_fresh("2026-12-01T23:50+08:00", now) is False
    # Now still 1 Dec UTC, already 2 Dec in Hong Kong.
    boundary = datetime(2026, 12, 1, 16, 30, tzinfo=ZoneInfo("UTC"))  # 2026-12-02 00:30 HKT
    assert df.hong_kong_date(boundary).isoformat() == "2026-12-02"
    assert boundary.date().isoformat() == "2026-12-01"
    assert df.dataset_is_fresh("2026-12-01T23:50+08:00", boundary) is False
    assert df.dataset_is_fresh("2026-12-02T00:10+08:00", boundary) is True
    assert df.TZ_NAME == "Asia/Hong_Kong"
    assert df.HONG_KONG.key == "Asia/Hong_Kong"
    print("14 timezone logic uses Asia/Hong_Kong OK")


# --- 4-8, 12-13: Daily CPD scrape decisions ---

def test_4_scheduled_run_fresh_scraper_skipped():
    decision = df.decide_scrape(
        updated="2026-12-02T06:53+08:00",
        now=_hkt(2026, 12, 2, 11, 15),
        event_name="schedule",
        force_refresh=False,
        pages_match=True,
    )
    assert decision.fresh is True
    assert decision.should_scrape is False
    assert decision.status == df.STATUS_DAILY_ALREADY_FRESH
    assert decision.should_skip_pages is True
    print("4 scheduled run + fresh -> scraper skipped OK")


def test_5_scheduled_run_stale_scrape_allowed():
    decision = df.decide_scrape(
        updated="2026-12-01T18:43+08:00",
        now=_hkt(2026, 12, 2, 6, 20),
        event_name="schedule",
        force_refresh=False,
    )
    assert decision.fresh is False
    assert decision.should_scrape is True
    assert decision.status == "DAILY_WILL_SCRAPE"
    print("5 scheduled run + stale -> scrape allowed OK")


def test_6_manual_normal_fresh_skipped():
    decision = df.decide_scrape(
        updated="2026-12-02T06:53+08:00",
        now=_hkt(2026, 12, 2, 15, 0),
        event_name="workflow_dispatch",
        force_refresh=False,
        pages_match=True,
    )
    assert decision.fresh is True
    assert decision.should_scrape is False
    assert decision.status == df.STATUS_DAILY_ALREADY_FRESH
    print("6 manual normal + fresh -> skipped OK")


def test_7_manual_normal_stale_scrape():
    decision = df.decide_scrape(
        updated="2026-12-01T18:43+08:00",
        now=_hkt(2026, 12, 2, 15, 0),
        event_name="workflow_dispatch",
        force_refresh=False,
    )
    assert decision.fresh is False
    assert decision.should_scrape is True
    print("7 manual normal + stale -> scrape OK")


def test_8_manual_force_refresh_fresh_scrape():
    decision = df.decide_scrape(
        updated="2026-12-02T06:53+08:00",
        now=_hkt(2026, 12, 2, 15, 0),
        event_name="workflow_dispatch",
        force_refresh=True,
        pages_match=True,
    )
    assert decision.fresh is True
    assert decision.should_scrape is True
    assert decision.force_refresh is True
    assert decision.should_skip_pages is False
    print("8 manual force_refresh + fresh -> scrape OK")


def test_12_delayed_original_schedule_after_recovery_skipped():
    # Recovery already wrote today's dataset; the late 06:00 run must skip.
    decision = df.decide_scrape(
        updated="2026-12-02T10:12+08:00",
        now=_hkt(2026, 12, 2, 11, 15),
        event_name="schedule",
        force_refresh=False,
        pages_match=True,
    )
    assert decision.fresh is True
    assert decision.should_scrape is False
    assert decision.status == df.STATUS_DAILY_ALREADY_FRESH
    assert df.finalize_update_status(decision, True) == df.STATUS_DAILY_ALREADY_FRESH
    print("12 delayed original schedule after recovery -> skipped OK")


def test_13_pages_stale_data_fresh_no_scrape():
    decision = df.decide_scrape(
        updated="2026-12-02T06:53+08:00",
        now=_hkt(2026, 12, 2, 10, 30),
        event_name="schedule",
        force_refresh=False,
        pages_match=False,
    )
    assert decision.fresh is True
    assert decision.should_scrape is False
    assert decision.status == df.STATUS_DATA_FRESH_PAGES_STALE
    assert decision.should_skip_pages is False
    # Recovery guard must also refuse a scrape dispatch.
    guard = df.decide_recovery(
        updated="2026-12-02T06:53+08:00",
        now=_hkt(2026, 12, 2, 10, 30),
        pages_match=False,
    )
    assert guard.should_dispatch is False
    assert guard.status == df.STATUS_DATA_FRESH_PAGES_STALE
    print("13 Pages stale + data fresh -> no scrape OK")


# --- 9-11: 10:00 freshness guard ---

def test_9_guard_fresh_no_dispatch():
    decision = df.decide_recovery(
        updated="2026-12-02T06:53+08:00",
        now=_hkt(2026, 12, 2, 10, 0),
        pages_match=True,
        daily_run_today=True,
    )
    assert decision.fresh is True
    assert decision.should_dispatch is False
    assert decision.recovery_dispatched is False
    assert decision.status == df.STATUS_DAILY_ALREADY_FRESH
    print("9 10:00 guard + fresh -> no dispatch OK")


def test_10_guard_stale_one_dispatch():
    now = _hkt(2026, 12, 2, 10, 0)
    first = df.decide_recovery(
        updated="2026-12-01T18:43+08:00",
        now=now,
        scrape_active=False,
        recovery_already_dispatched=False,
    )
    assert first.fresh is False
    assert first.should_dispatch is True
    assert first.recovery_dispatched is True
    assert first.status == df.STATUS_DAILY_RECOVERY_TRIGGERED
    # A second guard pass the same day must not dispatch again.
    second = df.decide_recovery(
        updated="2026-12-01T18:43+08:00",
        now=now,
        scrape_active=False,
        recovery_already_dispatched=True,
        daily_run_today=True,
    )
    assert second.should_dispatch is False
    assert second.recovery_dispatched is False
    print("10 10:00 guard + stale -> one dispatch OK")


def test_11_scrape_already_running_no_second_dispatch():
    decision = df.decide_recovery(
        updated="2026-12-01T18:43+08:00",
        now=_hkt(2026, 12, 2, 10, 0),
        scrape_active=True,
        daily_run_today=True,
    )
    assert decision.should_dispatch is False
    assert decision.status == df.STATUS_DAILY_IN_PROGRESS
    assert decision.recovery_dispatched is False
    # Queued late schedule also counts as active.
    runs = [
        df.RunSnapshot(
            event="schedule",
            status="queued",
            created_at="2026-12-01T22:00:00Z",
        )
    ]
    inspection = df.inspect_runs(runs, now=_hkt(2026, 12, 2, 10, 0))
    assert inspection.scrape_active is True
    print("11 scrape already running -> no second dispatch OK")


# --- 15-16: skip does not rewrite production data files ---

def test_15_16_production_files_unchanged_on_freshness_skip():
    import json
    import tempfile
    from pathlib import Path as _Path

    events_before = _sha(EVENTS_JSON)
    health_before = _sha(HEALTH_JSON)
    production_updated = df.read_updated(EVENTS_JSON)
    now = _hkt(2026, 12, 2, 15, 0)
    # Use a throwaway catalogue so the skip path can be exercised without
    # depending on whether production events.json is already fresh today.
    with tempfile.TemporaryDirectory() as tmp:
        events_copy = _Path(tmp) / "events.json"
        payload = json.loads(_Path(EVENTS_JSON).read_text(encoding="utf-8"))
        payload["updated"] = "2026-12-02T06:53+08:00"
        events_copy.write_text(json.dumps(payload), encoding="utf-8")
        updated = df.read_updated(str(events_copy))
        decision = df.decide_scrape(
            updated=updated,
            now=now,
            event_name="schedule",
            force_refresh=False,
            pages_match=True,
        )
        assert decision.should_scrape is False
        assert decision.status == df.STATUS_DAILY_ALREADY_FRESH
        # Re-read production files: the skip path must not have touched them.
        assert df.read_updated(EVENTS_JSON) == production_updated
    assert _sha(EVENTS_JSON) == events_before
    assert _sha(HEALTH_JSON) == health_before
    source = os.path.join(os.path.dirname(os.path.abspath(__file__)), "daily_freshness.py")
    with open(source, encoding="utf-8") as handle:
        helper = handle.read()
    assert 'open(events_path, "w"' not in helper
    assert 'open("events.json"' not in helper
    assert "source_health.json" in helper  # documented as a file this helper must not write
    # json.dump is used only for GitHub API request bodies, never catalogue files.
    for label in ("events.json", "source_health.json"):
        assert f"dump({label}" not in helper
        assert f'open({label}' not in helper
    print("15 source_health unchanged on freshness skip OK")
    print("16 events.json unchanged on freshness skip OK")


def test_inspect_runs_ignores_push_and_deploy_only():
    now = _hkt(2026, 12, 2, 10, 0)
    runs = [
        df.RunSnapshot(
            event="push",
            status="in_progress",
            created_at="2026-12-02T02:00:00Z",
        ),
        df.RunSnapshot(
            event="workflow_dispatch",
            status="in_progress",
            created_at="2026-12-02T02:05:00Z",
            deploy_only=True,
            scrape_job_skipped=True,
        ),
    ]
    inspection = df.inspect_runs(runs, now=now)
    assert inspection.scrape_active is False
    assert inspection.daily_run_today is False
    # A completed recovery dispatch today is remembered.
    runs = [
        df.RunSnapshot(
            event="workflow_dispatch",
            status="completed",
            conclusion="success",
            created_at="2026-12-02T02:10:00Z",
        )
    ]
    inspection = df.inspect_runs(runs, now=now)
    assert inspection.recovery_dispatched_today is True
    assert inspection.successful_data_run_today is True
    assert inspection.daily_run_today is True
    print("inspect runs ignores push and deploy-only OK")


def test_update_workflow_freshness_structure():
    events_before = _sha(EVENTS_JSON)
    health_before = _sha(HEALTH_JSON)
    with open(UPDATE_YML, encoding="utf-8") as handle:
        text = handle.read()
    update = _job_block(text, "update")
    build = _job_block(text, "pages-build")

    assert 'cron: "0 22 * * *"' in text
    assert "force_refresh:" in text
    assert "deploy_only:" in text
    assert "type: boolean" in text
    assert "Check daily freshness" in update
    assert "scraper/daily_freshness.py check" in update
    assert "ref: main" in update
    assert "steps.freshness.outputs.should_scrape == 'YES'" in update
    assert "python scraper/fetch.py" in update
    assert "playwright" in update
    # Playwright / fetch only run when the freshness check allows a scrape.
    scrape_idx = update.find("python scraper/fetch.py")
    scrape_window = update[max(0, scrape_idx - 400):scrape_idx]
    assert "should_scrape == 'YES'" in scrape_window
    playwright_idx = update.lower().find("playwright")
    assert "should_scrape == 'YES'" in update[max(0, playwright_idx - 500):playwright_idx]
    # Job-level data-update concurrency, no cancel-in-progress.
    assert re.search(
        r"^    concurrency:\n      group: cpd-update\n      cancel-in-progress: false",
        update,
        re.M,
    )
    assert "cancel-in-progress: true" not in text
    # Pages may be skipped when hashes already match; deploy-only still works.
    assert "needs.update.outputs.skip_pages != 'YES'" in build
    assert "needs.update.result == 'skipped'" in build
    assert "needs.update.result == 'success'" in build
    assert "DAILY_ALREADY_FRESH" in update
    assert "DAILY_UPDATED" in update or "report-update" in update
    assert _sha(EVENTS_JSON) == events_before
    assert _sha(HEALTH_JSON) == health_before
    print("update.yml freshness structure OK")


def test_guard_workflow_structure():
    events_before = _sha(EVENTS_JSON)
    health_before = _sha(HEALTH_JSON)
    with open(GUARD_YML, encoding="utf-8") as handle:
        text = handle.read()
    assert "name: Daily CPD Freshness Guard" in text
    assert 'cron: "0 2 * * *"' in text
    assert "workflow_dispatch:" in text
    assert "scraper/fetch.py" not in text
    assert "playwright" not in text.lower()
    assert "git commit" not in text
    assert "git push" not in text
    assert "scraper/daily_freshness.py guard" in text
    assert "force_refresh" in text
    # The guard must not share the scrape concurrency group.
    assert "group: cpd-update" not in text
    assert "group: cpd-freshness-guard" in text
    assert "cancel-in-progress: false" in text
    assert "actions: write" in text
    assert "Hong Kong current time" in text or "daily_freshness.py guard" in text
    assert "newsletter" not in text.lower()
    assert "hkie-cpd" not in text
    assert "scrapling" not in text.lower()
    assert _sha(EVENTS_JSON) == events_before
    assert _sha(HEALTH_JSON) == health_before
    print("freshness guard workflow structure OK")


def main() -> int:
    events_before = _sha(EVENTS_JSON)
    health_before = _sha(HEALTH_JSON)
    tests = [
        test_1_events_updated_today_fresh,
        test_2_events_updated_yesterday_stale,
        test_3_yesterday_2359_stale_after_midnight_hk,
        test_4_scheduled_run_fresh_scraper_skipped,
        test_5_scheduled_run_stale_scrape_allowed,
        test_6_manual_normal_fresh_skipped,
        test_7_manual_normal_stale_scrape,
        test_8_manual_force_refresh_fresh_scrape,
        test_9_guard_fresh_no_dispatch,
        test_10_guard_stale_one_dispatch,
        test_11_scrape_already_running_no_second_dispatch,
        test_12_delayed_original_schedule_after_recovery_skipped,
        test_13_pages_stale_data_fresh_no_scrape,
        test_14_timezone_uses_asia_hong_kong,
        test_15_16_production_files_unchanged_on_freshness_skip,
        test_inspect_runs_ignores_push_and_deploy_only,
        test_update_workflow_freshness_structure,
        test_guard_workflow_structure,
    ]
    for test in tests:
        test()
    assert _sha(EVENTS_JSON) == events_before
    assert _sha(HEALTH_JSON) == health_before
    print("ALL daily freshness tests passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

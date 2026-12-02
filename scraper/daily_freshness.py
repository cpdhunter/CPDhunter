"""Daily CPD freshness rules for Asia/Hong_Kong calendar dates.

Scheduling / recovery helper only. Does not scrape, does not rewrite
events.json, and does not rewrite source_health.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Callable, Iterable
from zoneinfo import ZoneInfo

HONG_KONG = ZoneInfo("Asia/Hong_Kong")
TZ_NAME = "Asia/Hong_Kong"
LIVE_EVENTS_URL = "https://cpdhunter.github.io/CPDhunter/events.json"
DAILY_WORKFLOW_FILE = "update.yml"
DAILY_WORKFLOW_NAME = "Daily CPD update"

STATUS_DAILY_UPDATED = "DAILY_UPDATED"
STATUS_DAILY_ALREADY_FRESH = "DAILY_ALREADY_FRESH"
STATUS_DAILY_RECOVERY_TRIGGERED = "DAILY_RECOVERY_TRIGGERED"
STATUS_DAILY_IN_PROGRESS = "DAILY_IN_PROGRESS"
STATUS_DATA_FRESH_PAGES_STALE = "DATA_FRESH_PAGES_STALE"
STATUS_DAILY_FAILED = "DAILY_FAILED"

ACTIVE_RUN_STATUSES = frozenset(
    {"queued", "in_progress", "waiting", "requested", "pending"}
)
DATA_EVENTS = frozenset({"schedule", "workflow_dispatch"})
YES = "YES"
NO = "NO"


def now_hong_kong(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(tz=HONG_KONG)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return now.astimezone(HONG_KONG)


def parse_timestamp(value: str) -> datetime:
    text = (value or "").strip()
    if not text:
        raise ValueError("empty timestamp")
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=HONG_KONG)
    return dt


def hong_kong_date(value: datetime | str) -> date:
    if isinstance(value, str):
        value = parse_timestamp(value)
    if value.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(HONG_KONG).date()


def format_hong_kong(dt: datetime) -> str:
    local = now_hong_kong(dt)
    # Match events.json style when seconds are zero: YYYY-MM-DDTHH:MM+08:00
    if local.second == 0 and local.microsecond == 0:
        return local.strftime("%Y-%m-%dT%H:%M%z")
    stamp = local.strftime("%Y-%m-%dT%H:%M:%S%z")
    return stamp


def _normalize_offset(stamp: str) -> str:
    if len(stamp) >= 5 and (stamp[-5] in "+-") and stamp[-3] != ":":
        return stamp[:-2] + ":" + stamp[-2:]
    return stamp


def format_hong_kong_iso(dt: datetime) -> str:
    return _normalize_offset(format_hong_kong(dt))


def parse_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}


def yes_no(value: bool | None) -> str:
    if value is None:
        return "UNKNOWN"
    return YES if value else NO


def dataset_is_fresh(updated: str | datetime | None, now: datetime | None = None) -> bool:
    """A dataset is FRESH when its updated timestamp shares today's HK date."""
    current = now_hong_kong(now)
    if updated is None or updated == "":
        return False
    try:
        return hong_kong_date(updated) == hong_kong_date(current)
    except (ValueError, TypeError, OSError):
        return False


def read_updated(events_path: str) -> str | None:
    with open(events_path, encoding="utf-8") as f:
        payload = json.load(f)
    updated = payload.get("updated") if isinstance(payload, dict) else None
    if updated is None:
        return None
    return str(updated)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str) -> str:
    with open(path, "rb") as f:
        return sha256_bytes(f.read())


def compare_pages_hash(
    local_path: str,
    live_url: str | None = LIVE_EVENTS_URL,
    fetcher: Callable[[str], bytes] | None = None,
) -> bool | None:
    """Return True/False when the live catalogue is readable, else None."""
    if not live_url:
        return None
    try:
        if fetcher is None:
            data = _http_get(live_url)
        else:
            data = fetcher(live_url)
    except Exception:
        return None
    try:
        return sha256_bytes(data) == sha256_file(local_path)
    except OSError:
        return None


@dataclass(frozen=True)
class ScrapeDecision:
    fresh: bool
    should_scrape: bool
    should_skip_pages: bool
    status: str
    updated: str | None
    hong_kong_now: str
    hong_kong_date: str
    pages_match: bool | None
    force_refresh: bool
    event_name: str

    def as_outputs(self) -> dict[str, str]:
        return {
            "fresh": yes_no(self.fresh),
            "should_scrape": yes_no(self.should_scrape),
            "should_skip_pages": yes_no(self.should_skip_pages),
            "status": self.status,
            "updated": self.updated or "",
            "hong_kong_now": self.hong_kong_now,
            "hong_kong_date": self.hong_kong_date,
            "pages_match": yes_no(self.pages_match),
            "force_refresh": yes_no(self.force_refresh),
            "event_name": self.event_name,
        }


def decide_scrape(
    *,
    updated: str | None,
    now: datetime | None = None,
    event_name: str = "schedule",
    force_refresh: bool = False,
    deploy_only: bool = False,
    pages_match: bool | None = None,
) -> ScrapeDecision:
    current = now_hong_kong(now)
    fresh = dataset_is_fresh(updated, current)
    force = bool(force_refresh)
    if deploy_only or event_name == "push":
        should_scrape = False
    elif force:
        should_scrape = True
    else:
        should_scrape = not fresh

    if should_scrape:
        # Reported as DAILY_UPDATED only after a successful scrape in the workflow.
        status = "DAILY_WILL_SCRAPE"
    elif fresh and pages_match is False:
        status = STATUS_DATA_FRESH_PAGES_STALE
    elif fresh:
        status = STATUS_DAILY_ALREADY_FRESH
    else:
        status = "DAILY_NO_SCRAPE"

    should_skip_pages = (not should_scrape) and fresh and pages_match is True
    return ScrapeDecision(
        fresh=fresh,
        should_scrape=should_scrape,
        should_skip_pages=should_skip_pages,
        status=status,
        updated=updated,
        hong_kong_now=format_hong_kong_iso(current),
        hong_kong_date=hong_kong_date(current).isoformat(),
        pages_match=pages_match,
        force_refresh=force,
        event_name=event_name,
    )


def finalize_update_status(decision: ScrapeDecision, job_success: bool) -> str:
    if decision.should_scrape:
        return STATUS_DAILY_UPDATED if job_success else STATUS_DAILY_FAILED
    if decision.status in {STATUS_DAILY_ALREADY_FRESH, STATUS_DATA_FRESH_PAGES_STALE}:
        return decision.status
    return decision.status if job_success else STATUS_DAILY_FAILED


@dataclass(frozen=True)
class RunSnapshot:
    event: str
    status: str
    conclusion: str | None = None
    created_at: str | None = None
    deploy_only: bool = False
    scrape_job_skipped: bool | None = None
    html_url: str | None = None
    id: int | str | None = None


@dataclass(frozen=True)
class RunInspection:
    scrape_active: bool
    daily_run_today: bool
    recovery_dispatched_today: bool
    successful_data_run_today: bool


def is_data_run(run: RunSnapshot) -> bool:
    if run.event not in DATA_EVENTS:
        return False
    if run.deploy_only:
        return False
    if run.scrape_job_skipped is True:
        return False
    return True


def inspect_runs(runs: Iterable[RunSnapshot], now: datetime | None = None) -> RunInspection:
    current = now_hong_kong(now)
    today = hong_kong_date(current)
    scrape_active = False
    daily_run_today = False
    recovery_dispatched_today = False
    successful_data_run_today = False
    for run in runs:
        try:
            created_day = hong_kong_date(run.created_at) if run.created_at else None
        except (ValueError, TypeError, OSError):
            created_day = None
        on_today = created_day == today
        data_run = is_data_run(run)
        status = (run.status or "").lower()
        conclusion = (run.conclusion or "").lower()
        if data_run and status in ACTIVE_RUN_STATUSES:
            scrape_active = True
        if data_run and on_today:
            daily_run_today = True
            if run.event == "workflow_dispatch":
                recovery_dispatched_today = True
            if conclusion == "success":
                successful_data_run_today = True
    return RunInspection(
        scrape_active=scrape_active,
        daily_run_today=daily_run_today,
        recovery_dispatched_today=recovery_dispatched_today,
        successful_data_run_today=successful_data_run_today,
    )


@dataclass(frozen=True)
class GuardDecision:
    fresh: bool
    should_dispatch: bool
    status: str
    updated: str | None
    hong_kong_now: str
    hong_kong_date: str
    pages_match: bool | None
    daily_run_today: bool
    scrape_active: bool
    recovery_dispatched: bool
    reason: str

    def as_outputs(self) -> dict[str, str]:
        return {
            "fresh": yes_no(self.fresh),
            "should_dispatch": yes_no(self.should_dispatch),
            "status": self.status,
            "updated": self.updated or "",
            "hong_kong_now": self.hong_kong_now,
            "hong_kong_date": self.hong_kong_date,
            "pages_match": yes_no(self.pages_match),
            "daily_run_today": yes_no(self.daily_run_today),
            "scrape_active": yes_no(self.scrape_active),
            "recovery_dispatched": yes_no(self.recovery_dispatched),
            "reason": self.reason,
        }


def decide_recovery(
    *,
    updated: str | None,
    now: datetime | None = None,
    scrape_active: bool = False,
    recovery_already_dispatched: bool = False,
    daily_run_today: bool = False,
    pages_match: bool | None = None,
) -> GuardDecision:
    current = now_hong_kong(now)
    fresh = dataset_is_fresh(updated, current)
    if fresh:
        status = (
            STATUS_DATA_FRESH_PAGES_STALE
            if pages_match is False
            else STATUS_DAILY_ALREADY_FRESH
        )
        reason = (
            "dataset already fresh for today's Hong Kong date; no scrape dispatch"
            if status == STATUS_DAILY_ALREADY_FRESH
            else "dataset already fresh; Pages stale; no scrape dispatch"
        )
        return GuardDecision(
            fresh=True,
            should_dispatch=False,
            status=status,
            updated=updated,
            hong_kong_now=format_hong_kong_iso(current),
            hong_kong_date=hong_kong_date(current).isoformat(),
            pages_match=pages_match,
            daily_run_today=daily_run_today,
            scrape_active=scrape_active,
            recovery_dispatched=False,
            reason=reason,
        )
    if scrape_active:
        return GuardDecision(
            fresh=False,
            should_dispatch=False,
            status=STATUS_DAILY_IN_PROGRESS,
            updated=updated,
            hong_kong_now=format_hong_kong_iso(current),
            hong_kong_date=hong_kong_date(current).isoformat(),
            pages_match=pages_match,
            daily_run_today=daily_run_today,
            scrape_active=True,
            recovery_dispatched=False,
            reason="a Daily CPD scrape is already in progress or queued; no second dispatch",
        )
    if recovery_already_dispatched:
        return GuardDecision(
            fresh=False,
            should_dispatch=False,
            status=STATUS_DAILY_IN_PROGRESS if scrape_active else STATUS_DAILY_FAILED,
            updated=updated,
            hong_kong_now=format_hong_kong_iso(current),
            hong_kong_date=hong_kong_date(current).isoformat(),
            pages_match=pages_match,
            daily_run_today=daily_run_today,
            scrape_active=scrape_active,
            recovery_dispatched=False,
            reason="a recovery dispatch already exists today; only one is allowed",
        )
    return GuardDecision(
        fresh=False,
        should_dispatch=True,
        status=STATUS_DAILY_RECOVERY_TRIGGERED,
        updated=updated,
        hong_kong_now=format_hong_kong_iso(current),
        hong_kong_date=hong_kong_date(current).isoformat(),
        pages_match=pages_match,
        daily_run_today=daily_run_today,
        scrape_active=False,
        recovery_dispatched=True,
        reason="dataset stale; dispatch Daily CPD once with force_refresh=false",
    )


def _http_get(url: str, token: str | None = None, timeout: int = 30) -> bytes:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "cpdhunter-daily-freshness",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
        headers["X-GitHub-Api-Version"] = "2022-11-28"
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def _http_json(url: str, token: str | None = None):
    payload = _http_get(url, token=token)
    return json.loads(payload.decode("utf-8"))


def _http_post_json(url: str, body: dict, token: str) -> None:
    data = json.dumps(body).encode("utf-8")
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "Content-Type": "application/json",
        "User-Agent": "cpdhunter-daily-freshness",
    }
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=30) as response:
        response.read()


def fetch_scrape_job_state(repo: str, run_id: int | str, token: str) -> tuple[bool | None, bool]:
    """Return (scrape_job_skipped, deploy_only_inferred)."""
    url = f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/jobs?per_page=100"
    try:
        payload = _http_json(url, token=token)
    except Exception:
        return None, False
    jobs = payload.get("jobs") or []
    scrape = None
    for job in jobs:
        name = (job.get("name") or "").lower()
        if name == "scrape and commit" or name == "update":
            scrape = job
            break
    if scrape is None:
        return None, False
    conclusion = (scrape.get("conclusion") or "").lower()
    skipped = conclusion == "skipped"
    return skipped, skipped


def fetch_daily_runs(repo: str, token: str, workflow_file: str = DAILY_WORKFLOW_FILE) -> list[RunSnapshot]:
    url = (
        f"https://api.github.com/repos/{repo}/actions/workflows/{workflow_file}/runs"
        "?per_page=50"
    )
    payload = _http_json(url, token=token)
    snapshots: list[RunSnapshot] = []
    for run in payload.get("workflow_runs") or []:
        event = run.get("event") or ""
        status = (run.get("status") or "").lower()
        run_id = run.get("id")
        scrape_skipped = None
        deploy_only = False
        needs_jobs = event == "workflow_dispatch" or status in ACTIVE_RUN_STATUSES
        if needs_jobs and run_id is not None:
            scrape_skipped, deploy_only = fetch_scrape_job_state(repo, run_id, token)
        snapshots.append(
            RunSnapshot(
                event=event,
                status=status,
                conclusion=run.get("conclusion"),
                created_at=run.get("created_at"),
                deploy_only=deploy_only,
                scrape_job_skipped=scrape_skipped,
                html_url=run.get("html_url"),
                id=run_id,
            )
        )
    return snapshots


def dispatch_daily_update(
    repo: str,
    token: str,
    *,
    ref: str = "main",
    force_refresh: bool = False,
    workflow_file: str = DAILY_WORKFLOW_FILE,
) -> None:
    url = f"https://api.github.com/repos/{repo}/actions/workflows/{workflow_file}/dispatches"
    _http_post_json(
        url,
        {
            "ref": ref,
            "inputs": {
                "force_refresh": "true" if force_refresh else "false",
            },
        },
        token,
    )


def write_github_output(mapping: dict[str, str]) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            for key, value in mapping.items():
                handle.write(f"{key}={value}\n")
    for key, value in mapping.items():
        print(f"{key}={value}")


def write_step_summary(lines: Iterable[str]) -> None:
    text = "\n".join(lines) + "\n"
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text)
    print(text, end="")


def _summary_lines_for_guard(decision: GuardDecision) -> list[str]:
    return [
        f"## Daily CPD Freshness Guard: {decision.status}",
        "",
        f"- Hong Kong current time: `{decision.hong_kong_now}` ({TZ_NAME})",
        f"- Hong Kong current date: `{decision.hong_kong_date}`",
        f"- events.json updated timestamp: `{decision.updated or ''}`",
        f"- dataset fresh: {yes_no(decision.fresh)}",
        f"- Daily run today found: {yes_no(decision.daily_run_today)}",
        f"- Daily run currently active: {yes_no(decision.scrape_active)}",
        f"- recovery dispatched: {yes_no(decision.recovery_dispatched)}",
        f"- Pages live/repo SHA match: {yes_no(decision.pages_match)}",
        f"- reason: {decision.reason}",
    ]


def _summary_lines_for_update(decision: ScrapeDecision, status: str) -> list[str]:
    return [
        f"## Daily CPD status: {status}",
        "",
        f"- Hong Kong current time: `{decision.hong_kong_now}` ({TZ_NAME})",
        f"- Hong Kong current date: `{decision.hong_kong_date}`",
        f"- events.json updated timestamp: `{decision.updated or ''}`",
        f"- dataset fresh: {yes_no(decision.fresh)}",
        f"- force_refresh: {yes_no(decision.force_refresh)}",
        f"- event: `{decision.event_name}`",
        f"- scrape: {yes_no(decision.should_scrape)}",
        f"- Pages live/repo SHA match: {yes_no(decision.pages_match)}",
        f"- Pages deploy skipped: {yes_no(decision.should_skip_pages)}",
    ]


def cmd_check(args: argparse.Namespace) -> int:
    updated = read_updated(args.events)
    pages_match = compare_pages_hash(args.events, live_url=args.live_url)
    decision = decide_scrape(
        updated=updated,
        event_name=args.event_name,
        force_refresh=parse_bool(args.force_refresh),
        deploy_only=parse_bool(args.deploy_only),
        pages_match=pages_match,
    )
    if args.github_output:
        write_github_output(decision.as_outputs())
        write_step_summary(_summary_lines_for_update(decision, decision.status))
    else:
        print(json.dumps(decision.as_outputs(), indent=2, ensure_ascii=False))
    return 0


def cmd_report_update(args: argparse.Namespace) -> int:
    decision = decide_scrape(
        updated=args.updated or None,
        event_name=args.event_name,
        force_refresh=parse_bool(args.force_refresh),
        deploy_only=False,
        pages_match={
            "YES": True,
            "NO": False,
            "UNKNOWN": None,
            "": None,
        }.get((args.pages_match or "UNKNOWN").upper(), None),
    )
    # Re-apply should_scrape from the already-computed workflow output when given.
    if args.should_scrape:
        should = parse_bool(args.should_scrape)
        decision = ScrapeDecision(
            fresh=decision.fresh,
            should_scrape=should,
            should_skip_pages=decision.should_skip_pages,
            status=decision.status,
            updated=decision.updated,
            hong_kong_now=decision.hong_kong_now,
            hong_kong_date=decision.hong_kong_date,
            pages_match=decision.pages_match,
            force_refresh=decision.force_refresh,
            event_name=decision.event_name,
        )
    job_success = (args.job_result or "success").lower() == "success"
    status = args.freshness_status or decision.status
    if decision.should_scrape or (args.should_scrape and parse_bool(args.should_scrape)):
        status = finalize_update_status(
            ScrapeDecision(
                fresh=decision.fresh,
                should_scrape=True,
                should_skip_pages=False,
                status=decision.status,
                updated=decision.updated,
                hong_kong_now=decision.hong_kong_now,
                hong_kong_date=decision.hong_kong_date,
                pages_match=decision.pages_match,
                force_refresh=decision.force_refresh,
                event_name=decision.event_name,
            ),
            job_success,
        )
    elif status in {"DAILY_WILL_SCRAPE", ""}:
        status = finalize_update_status(decision, job_success)
    write_github_output({"status": status})
    write_step_summary(_summary_lines_for_update(decision, status))
    return 0 if status != STATUS_DAILY_FAILED else 1


def cmd_guard(args: argparse.Namespace) -> int:
    updated = read_updated(args.events)
    pages_match = compare_pages_hash(args.events, live_url=args.live_url)
    token = args.token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    repo = args.repo or os.environ.get("GITHUB_REPOSITORY") or ""
    try:
        if not repo or not token:
            raise RuntimeError("repository and token are required to inspect Daily CPD runs")
        runs = fetch_daily_runs(repo, token)
        inspection = inspect_runs(runs)
    except Exception as exc:
        decision = GuardDecision(
            fresh=dataset_is_fresh(updated),
            should_dispatch=False,
            status=STATUS_DAILY_FAILED,
            updated=updated,
            hong_kong_now=format_hong_kong_iso(now_hong_kong()),
            hong_kong_date=hong_kong_date(now_hong_kong()).isoformat(),
            pages_match=pages_match,
            daily_run_today=False,
            scrape_active=False,
            recovery_dispatched=False,
            reason=f"failed to inspect Daily CPD runs; no dispatch ({exc})",
        )
        write_github_output(decision.as_outputs())
        write_step_summary(_summary_lines_for_guard(decision))
        return 1

    decision = decide_recovery(
        updated=updated,
        scrape_active=inspection.scrape_active,
        recovery_already_dispatched=inspection.recovery_dispatched_today,
        daily_run_today=inspection.daily_run_today,
        pages_match=pages_match,
    )
    dispatched = False
    if decision.should_dispatch:
        try:
            dispatch_daily_update(repo, token, ref=args.ref, force_refresh=False)
            dispatched = True
        except Exception as exc:
            decision = GuardDecision(
                fresh=decision.fresh,
                should_dispatch=False,
                status=STATUS_DAILY_FAILED,
                updated=decision.updated,
                hong_kong_now=decision.hong_kong_now,
                hong_kong_date=decision.hong_kong_date,
                pages_match=decision.pages_match,
                daily_run_today=decision.daily_run_today,
                scrape_active=decision.scrape_active,
                recovery_dispatched=False,
                reason=f"recovery dispatch failed ({exc})",
            )
            write_github_output(decision.as_outputs())
            write_step_summary(_summary_lines_for_guard(decision))
            return 1
    if dispatched:
        # already reflected in decision.recovery_dispatched
        pass
    write_github_output(decision.as_outputs())
    write_step_summary(_summary_lines_for_guard(decision))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Daily CPD freshness helper")
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="Decide whether Daily CPD should scrape")
    check.add_argument("--events", default="events.json")
    check.add_argument("--event-name", default="schedule")
    check.add_argument("--force-refresh", default="false")
    check.add_argument("--deploy-only", default="false")
    check.add_argument("--live-url", default=LIVE_EVENTS_URL)
    check.add_argument("--github-output", action="store_true")
    check.set_defaults(func=cmd_check)

    report = sub.add_parser("report-update", help="Finalize Daily CPD status after the job")
    report.add_argument("--updated", default="")
    report.add_argument("--event-name", default="schedule")
    report.add_argument("--force-refresh", default="false")
    report.add_argument("--should-scrape", default="")
    report.add_argument("--freshness-status", default="")
    report.add_argument("--pages-match", default="UNKNOWN")
    report.add_argument("--job-result", default="success")
    report.set_defaults(func=cmd_report_update)

    guard = sub.add_parser("guard", help="Inspect freshness and dispatch one recovery if stale")
    guard.add_argument("--events", default="events.json")
    guard.add_argument("--repo", default="")
    guard.add_argument("--token", default="")
    guard.add_argument("--ref", default="main")
    guard.add_argument("--live-url", default=LIVE_EVENTS_URL)
    guard.set_defaults(func=cmd_guard)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

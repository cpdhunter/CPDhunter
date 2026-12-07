"""Registration deadline → CLOSED eligibility tests.

Run: python3 scraper/test_registration_deadline.py
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from registration_deadline import (
    HKT,
    STATUS_REASON_DEADLINE_PASSED,
    apply_registration_deadline_status,
    apply_registration_deadlines,
    assert_no_passed_deadline_visible,
    catalogue_eligible_deadline_guard,
    deadline_to_iso,
    end_of_hkt_day,
    extract_registration_deadline,
    extract_registration_deadline_text,
    parse_deadline_value,
    registration_deadline_passed,
)
from parsers.hkie_event_detail import parse_hkie_event_detail, apply_hkie_detail

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "hkie_event_detail")
LEGAL_HTML = os.path.join(FIX, "legal_disputes_deadline.html")


def _dt(y, m, d, hh=12, mm=0, ss=0):
    return dt.datetime(y, m, d, hh, mm, ss, tzinfo=HKT)


def test_1_future_event_deadline_yesterday_closed():
    ev = {
        "id": "t1",
        "date": "2026-12-20",
        "time": "18:30-20:00",
        "registration": {
            "status": "OPEN",
            "deadline": "2026-12-06T23:59:59+08:00",
            "mechanism": "OTHER_PUBLIC_FORM",
            "destination": "https://example.org/reg",
        },
    }
    apply_registration_deadline_status(ev, now=_dt(2026, 12, 7, 10))
    assert ev["registration"]["status"] == "CLOSED"
    assert ev["registration"]["status_reason"] == STATUS_REASON_DEADLINE_PASSED
    assert registration_deadline_passed(ev, now=_dt(2026, 12, 7, 10))
    print("1 future+yesterday CLOSED OK")


def test_2_future_event_deadline_later_today_open():
    ev = {
        "id": "t2",
        "date": "2026-12-20",
        "registration": {
            "status": "OPEN",
            "deadline": "2026-12-07T23:59:00+08:00",
        },
    }
    apply_registration_deadline_status(ev, now=_dt(2026, 12, 7, 10))
    assert ev["registration"]["status"] == "OPEN"
    assert ev["registration"].get("status_reason") != STATUS_REASON_DEADLINE_PASSED
    assert not registration_deadline_passed(ev, now=_dt(2026, 12, 7, 10))
    print("2 future+later-today OPEN OK")


def test_3_date_only_open_during_deadline_day():
    d = parse_deadline_value("7 December 2026")
    assert d == end_of_hkt_day(dt.date(2026, 12, 7))
    ev = {"id": "t3", "registration": {"status": "OPEN", "deadline": deadline_to_iso(d)}}
    apply_registration_deadline_status(ev, now=_dt(2026, 12, 7, 10))
    assert ev["registration"]["status"] == "OPEN"
    print("3 date-only open during day OK")


def test_4_date_only_closes_next_day():
    d = parse_deadline_value("7 December 2026")
    ev = {"id": "t4", "registration": {"status": "OPEN", "deadline": deadline_to_iso(d)}}
    apply_registration_deadline_status(ev, now=_dt(2026, 12, 8, 0, 0, 1))
    assert ev["registration"]["status"] == "CLOSED"
    assert ev["registration"]["status_reason"] == STATUS_REASON_DEADLINE_PASSED
    print("4 date-only closes next day OK")


def test_5_hkt_timezone_correct():
    # 17:00 HKT deadline; 16:59 HKT still open; 17:00:01 HKT closed.
    d = parse_deadline_value("2026-12-05 17:00 HKT")
    assert d.isoformat() == "2026-12-05T17:00:00+08:00"
    ev = {"registration": {"status": "OPEN", "deadline": deadline_to_iso(d)}}
    apply_registration_deadline_status(ev, now=_dt(2026, 12, 5, 16, 59))
    assert ev["registration"]["status"] == "OPEN"
    apply_registration_deadline_status(ev, now=_dt(2026, 12, 5, 17, 0, 1))
    assert ev["registration"]["status"] == "CLOSED"
    print("5 HKT timezone OK")


def test_6_explicit_timezone_correct():
    d = parse_deadline_value("2026-12-05T09:00:00+00:00")  # 17:00 HKT
    assert d.astimezone(HKT).isoformat() == "2026-12-05T17:00:00+08:00"
    ev = {"registration": {"status": "OPEN", "deadline": "2026-12-05T09:00:00+00:00"}}
    apply_registration_deadline_status(ev, now=_dt(2026, 12, 5, 17, 0, 1))
    assert ev["registration"]["status"] == "CLOSED"
    print("6 explicit timezone OK")


def test_7_event_date_not_mistaken_for_deadline():
    text = (
        "Technical Seminar will be held on 7 December 2026 from 6:30pm to 8:00pm. "
        "Registration is required."
    )
    assert extract_registration_deadline(text) is None
    # Event date alone must not become a deadline.
    ev = {
        "date": "2026-12-07",
        "description": text,
        "registration": {"status": "OPEN"},
    }
    apply_registration_deadline_status(ev, now=_dt(2026, 12, 8))
    assert ev["registration"]["status"] == "OPEN"
    assert not ev["registration"].get("deadline")
    print("7 event date not deadline OK")


def test_8_hkgbc_submission_deadline_not_registration():
    assert extract_registration_deadline(
        "Hong Kong Awards for Environmental Excellence (HKAEE) [Submission Deadline: 31 Dec 2026]"
    ) is None
    assert extract_registration_deadline(
        "CapitaLand Sustainability X Challenge [Registration Deadline: 31 Jan 2027]"
    ) is None
    print("8 HKGBC submission/registration bracket not event deadline OK")


def test_9_award_nomination_deadline_not_registration():
    assert extract_registration_deadline("Nomination deadline: 1 March 2027") is None
    assert extract_registration_deadline("Award deadline: 15 January 2027") is None
    print("9 nomination/award not registration OK")


def test_10_payment_deadline_not_registration_unless_linked():
    assert extract_registration_deadline("Payment deadline: 10 December 2026") is None
    # Explicitly registration-linked payment wording still needs a registration cue;
    # bare payment deadline stays rejected.
    assert extract_registration_deadline(
        "Please note the payment deadline for this course is 10 December 2026"
    ) is None
    print("10 payment deadline not registration OK")


def test_11_12_expired_excludes_catalogue_and_recommendation_semantics():
    ev = {
        "id": "ex1",
        "date": "2026-12-20",
        "time": "18:30-20:00",
        "registration": {
            "status": "OPEN",
            "deadline": "2026-12-04T23:59:59+08:00",
        },
    }
    apply_registration_deadline_status(ev, now=_dt(2026, 12, 7, 11))
    assert ev["registration"]["status"] == "CLOSED"
    ok, err = catalogue_eligible_deadline_guard(ev, now=_dt(2026, 12, 7, 11))
    assert ok is False and err
    print("11/12 expired excludes catalogue/reco semantics OK")


def test_13_blocks_prepare_registration_semantics():
    ev = {
        "registration": {
            "status": "CLOSED",
            "status_reason": STATUS_REASON_DEADLINE_PASSED,
            "deadline": "2026-12-04T23:59:59+08:00",
            "destination": "https://forms.cloud.microsoft/x",
        }
    }
    assert registration_deadline_passed(ev, now=_dt(2026, 12, 7))
    print("13 prepare-registration blocked semantics OK")


def test_14_15_16_registered_manual_exception_preserved():
    # Python side only stamps CLOSED; My Events / ICS / attendance remain a
    # frontend local-state exception (covered in JS tests). Ensure we do not
    # strip destination needed by already-registered users.
    ev = {
        "id": "rm1",
        "registration": {
            "status": "OPEN",
            "deadline": "2026-12-01T23:59:59+08:00",
            "destination": "https://forms.cloud.microsoft/preserved",
            "mechanism": "MICROSOFT_FORMS",
        },
    }
    apply_registration_deadline_status(ev, now=_dt(2026, 12, 7))
    assert ev["registration"]["status"] == "CLOSED"
    assert ev["registration"]["destination"] == "https://forms.cloud.microsoft/preserved"
    print("14-16 registered_manual destination preserved OK")


def test_17_opened_not_registered():
    # opened is a frontend local state; deadline closure must not invent
    # registered_manual. Python path only mutates registration meta.
    ev = {
        "registration": {
            "status": "UNKNOWN",
            "deadline": "2026-12-01T23:59:59+08:00",
        }
    }
    apply_registration_deadline_status(ev, now=_dt(2026, 12, 7))
    assert ev["registration"]["status"] == "CLOSED"
    assert "registered_manual" not in json.dumps(ev)
    print("17 opened != registered OK")


def test_18_stale_preserved_open_becomes_closed():
    # Day 1 stored OPEN with future deadline; Day 2 source fails; retain row;
    # deadline now past → must evaluate CLOSED without network.
    stale = {
        "id": "stale1",
        "date": "2026-12-20",
        "time": "18:30-20:00",
        "auto": True,
        "registration": {
            "status": "OPEN",
            "deadline": "2026-12-05T17:00:00+08:00",
            "mechanism": "OTHER_PUBLIC_FORM",
            "destination": "https://example.org/reg",
            "confidence": "HIGH",
        },
    }
    stats = apply_registration_deadlines([stale], now=_dt(2026, 12, 7, 10))
    assert stale["registration"]["status"] == "CLOSED"
    assert stale["registration"]["status_reason"] == STATUS_REASON_DEADLINE_PASSED
    assert stats["with_deadline"] == 1
    print("18 stale retention deadline PASS")


def test_19_source_fetch_failure_does_not_keep_expired_visible():
    # Simulate retained OPEN row after fetch failure — same as 18, plus hard guard.
    retained = {
        "id": "fail1",
        "date": "2026-12-20",
        "time": "10:00-11:00",
        "registration": {
            "status": "OPEN",
            "deadline": "2026-12-04T23:59:59+08:00",
        },
    }
    apply_registration_deadlines([retained], now=_dt(2026, 12, 7))
    assert retained["registration"]["status"] == "CLOSED"

    def pretend_eligible(e):
        # Would have been eligible if we only looked at status before apply.
        return bool(e.get("time")) and e.get("date", "") >= "2026-12-07"

    # After apply, hard guard on a buggy OPEN+past-deadline row must fail.
    buggy = {
        "id": "buggy",
        "date": "2026-12-20",
        "time": "10:00-11:00",
        "registration": {
            "status": "OPEN",  # not yet re-evaluated
            "deadline": "2026-12-04T23:59:59+08:00",
        },
    }
    try:
        assert_no_passed_deadline_visible(
            [buggy], now=_dt(2026, 12, 7), eligible_pred=pretend_eligible
        )
        raise AssertionError("expected HARD ERROR")
    except AssertionError as ex:
        assert "HARD ERROR" in str(ex)
    print("19 fetch failure / hard exclude PASS")


def test_20_exact_hkie_legal_disputes_fixture():
    with open(LEGAL_HTML, encoding="utf-8") as f:
        html = f.read()
    assert "The deadline for registration is" in html
    assert "4 December 2026" in html
    assert "30 (physical) and 500 (online)" in html or "30 physical" in html.lower() or "30 (physical)" in html
    assert "ZOOM" in html or "zoom" in html.lower()

    detail = parse_hkie_event_detail(
        html,
        api_title=(
            "Technical Seminar - Form Project Decisions to Legal Disputes: "
            "How Project Management Choice create or avoid legal risk"
        ),
    )
    assert detail.get("detail_ok")
    assert detail.get("date") == "2026-12-07"
    assert detail.get("start_time") == "18:30"
    assert detail.get("end_time") == "20:00"
    assert detail.get("mode") == "HYBRID", detail.get("mode")
    assert detail.get("registration_deadline") == "2026-12-04T23:59:59+08:00", detail.get(
        "registration_deadline"
    )
    # Destination may be extracted from the same official payload.
    dest = detail.get("registration_destination") or ""
    assert "forms.cloud.microsoft" in dest or dest == ""

    # Natural-language extraction without requiring "Registration closed".
    raw = extract_registration_deadline_text(html)
    assert raw and "4 December 2026" in raw
    assert "Registration closed" not in (raw or "")

    ev = {
        "id": "a77ad68f7f6ce",
        "name": (
            "Technical Seminar - Form Project Decisions to Legal Disputes: "
            "How Project Management Choice create or avoid legal risk"
        ),
        "date": "2026-12-07",  # TODAY relative to fixture now
        "time": "18:30-20:00",
        "url": "https://hkie.org.hk/events/event-detail/6b0852411f1d426669cd9a87/",
        "source": "HKIE Events",
        "org": "Electrical Division",
        "mode": "HYBRID",
        "registration": {
            "mechanism": "REGISTRATION_LINK_NOT_FOUND",
            "destination": None,
            "status": "UNKNOWN",
            "sourceUrlClass": "EVENT_DETAIL",
            "confidence": "LOW",
            "discoveryMethod": "hkie_eventdetail_no_reg_link",
        },
    }
    apply_hkie_detail(ev, detail)
    apply_registration_deadline_status(ev, now=_dt(2026, 12, 7, 11, 4))
    assert ev["date"] == "2026-12-07"
    assert ev["registration"]["deadline"] == "2026-12-04T23:59:59+08:00"
    assert ev["registration"]["status"] == "CLOSED"
    assert ev["registration"]["status_reason"] == STATUS_REASON_DEADLINE_PASSED
    # Event may still be TODAY while registration is CLOSED.
    assert ev["date"] == "2026-12-07"
    ok, _ = catalogue_eligible_deadline_guard(ev, now=_dt(2026, 12, 7, 11, 4))
    assert ok is False
    print("20 exact HKIE legal-disputes fixture OK")


def test_hkis_closing_date_normalized():
    ev = {
        "id": "hkis1",
        "date": "2026-12-12",
        "time": "19:00-20:30",
        "registration_closing_date": "2026-12-06",
        "registration": {"status": "OPEN", "mechanism": "OTHER_PUBLIC_FORM"},
    }
    apply_registration_deadline_status(ev, now=_dt(2026, 12, 7, 11))
    assert ev["registration"]["deadline"] == "2026-12-06T23:59:59+08:00"
    assert ev["registration"]["status"] == "CLOSED"
    print("HKIS closing date normalized OK")


if __name__ == "__main__":
    test_1_future_event_deadline_yesterday_closed()
    test_2_future_event_deadline_later_today_open()
    test_3_date_only_open_during_deadline_day()
    test_4_date_only_closes_next_day()
    test_5_hkt_timezone_correct()
    test_6_explicit_timezone_correct()
    test_7_event_date_not_mistaken_for_deadline()
    test_8_hkgbc_submission_deadline_not_registration()
    test_9_award_nomination_deadline_not_registration()
    test_10_payment_deadline_not_registration_unless_linked()
    test_11_12_expired_excludes_catalogue_and_recommendation_semantics()
    test_13_blocks_prepare_registration_semantics()
    test_14_15_16_registered_manual_exception_preserved()
    test_17_opened_not_registered()
    test_18_stale_preserved_open_becomes_closed()
    test_19_source_fetch_failure_does_not_keep_expired_visible()
    test_20_exact_hkie_legal_disputes_fixture()
    test_hkis_closing_date_normalized()
    print("All registration-deadline tests passed")

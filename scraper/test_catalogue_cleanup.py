"""Regression tests for the 2026-12-04 catalogue cleanup sprint.

Dates are fixture-fixed; tests must not depend on the real current date.
"""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(__file__))

from bs4 import BeautifulSoup

from fetch import dedup_events, extract_csb, parse_date
from parsers.csb_pdf import (
    enrich_csb_official_pdfs,
    parse_csb_seminar_pdf,
    parse_labour_public_talk_flyer,
)
from parsers.hkis import (
    drop_hkis_ghost_rows,
    extract_hkis,
    is_code_title,
    is_generic_reservation_form,
)
from parsers.oshc_activity import parse_oshc_activity_detail, parse_oshc_official_hours
from social_filter import classify_non_cpd_event, reject_social_reason
from testing_support import clean as clean_event
from title_quality import is_good_title, title_quality_reason

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, "fixtures")
REFERENCE_TODAY = date(2026, 11, 1)

HKIE_SRC = {"name": "HKIE Events", "group": "HKIE", "region": "HK", "url": "https://hkie.org.hk/events/"}
HKIS_SRC = {
    "name": "HKIS CPD",
    "group": "HKIS",
    "region": "HK",
    "url": "https://www.hkis.org.hk/en/professional_cpd.html",
    "accept_paid": True,
}
CSB_SRC = {
    "name": "公務員事務局 職安健活動 (勞工處/OSHC)",
    "group": "Labour Dept",
    "region": "HK",
    "url": "https://www.csb.gov.hk/english/oshcs/events/coming-events.html",
}


def _html(rel):
    with open(os.path.join(FIX, rel), encoding="utf-8") as f:
        return f.read()


def _bytes(rel):
    with open(os.path.join(FIX, rel), "rb") as f:
        return f.read()


# ---------- HKIS ----------

def test_hkis_code_is_not_title():
    assert title_quality_reason("2027005A") == "course_code"
    assert not is_good_title("2027005A")
    assert is_code_title("2027005A")
    soup = BeautifulSoup(_html("hkis/listing_table.html"), "html.parser")
    rows = extract_hkis(soup, "https://www.hkis.org.hk/en/professional_cpd.html")
    ev = next(r for r in rows if r["url"].endswith("id=6904"))
    assert ev["title"].startswith("QSD PQSL Contract Administration")
    assert ev.get("course_code") == "2027005A"
    assert "2027005A" not in ev["title"]
    print("HKIS code is not title OK")


def test_hkis_deadline_is_not_event():
    soup = BeautifulSoup(_html("hkis/listing_table.html"), "html.parser")
    rows = extract_hkis(soup, "https://www.hkis.org.hk/en/professional_cpd.html")
    ev = next(r for r in rows if r["url"].endswith("id=6904"))
    assert ev["date"] == "2027-01-11"
    assert ev.get("registration_closing_date") == "2027-01-07"
    assert ev.get("registration_open") is True
    dates = [r["date"] for r in rows if r["url"].endswith("id=6904")]
    assert dates == ["2027-01-11"]
    print("HKIS deadline is not event OK")


def test_hkis_one_logical_course_one_event():
    soup = BeautifulSoup(_html("hkis/listing_table.html"), "html.parser")
    rows = extract_hkis(soup, "https://www.hkis.org.hk/en/professional_cpd.html")
    ids = [r["url"].rsplit("id=", 1)[-1] for r in rows]
    assert len(ids) == len(set(ids))
    ghosts = [
        {
            "name": "2027005A",
            "date": "2027-01-07",
            "time": "",
            "url": "https://www.hkis.org.hk/en/professional_cpd2.html?id=6904",
        },
        {
            "name": "QSD PQSL Contract Administration Series 2027 (1) – Time Is Money?",
            "date": "2027-01-11",
            "time": "19:00-20:30",
            "url": "https://www.hkis.org.hk/en/professional_cpd2.html?id=6904",
            "hrs": 1.5,
            "hrs_est": True,
        },
        {
            "name": "Visit to TGT Smart Data Centre: AIoT Powering Hong Kong’s Digital Future",
            "date": "2026-12-06",
            "time": "",
            "url": "https://www.hkis.org.hk/en/professional_cpd2.html?id=6897",
        },
        {
            "name": "Visit to TGT Smart Data Centre: AIoT Powering Hong Kong’s Digital Future",
            "date": "2026-12-12",
            "time": "10:15-11:45",
            "url": "https://www.hkis.org.hk/en/professional_cpd2.html?id=6897",
            "hrs": 1.5,
            "hrs_est": False,
        },
    ]
    out = drop_hkis_ghost_rows(ghosts)
    assert len(out) == 2
    assert {e["date"] for e in out} == {"2027-01-11", "2026-12-12"}
    print("HKIS one course one event / ghost drop OK")


def test_hkis_registration_status_hours_fee():
    soup = BeautifulSoup(_html("hkis/listing_table.html"), "html.parser")
    rows = extract_hkis(soup, "https://www.hkis.org.hk/en/professional_cpd.html")
    full = next(r for r in rows if r["url"].endswith("id=6896"))
    assert full.get("registration_closed") is True
    ev = {
        "title": full["title"],
        "date": full["date"],
        "url": full["url"],
        "organizer": "HKIS",
        "is_free": False,
        "registration_closed": True,
        "cpd_hours": 3,
        "start_time": "09:00",
        "end_time": "12:00",
        "course_code": full.get("course_code"),
    }
    c = clean_event(ev, HKIS_SRC, {}, today=REFERENCE_TODAY)
    assert c is not None
    assert c["free"] is False
    assert c["hrs"] == 3 and c["hrs_est"] is False and c["hrs_source"] == "organiser"
    assert c["registration"]["status"] == "CLOSED"
    assert c["registration"]["confidence"] == "HIGH"
    assert c.get("course_code") == full.get("course_code")
    dest = "https://www.hkis.org.hk/en/pdf/Standard_Reservation_Form_2026.pdf"
    assert is_generic_reservation_form(dest)
    print("HKIS registration/hours/fee OK")


# ---------- HKIE social ----------

def _hkie_clean(title, rejects=None):
    rejects = rejects if rejects is not None else {}
    ev = {
        "title": title,
        "date": "2026-12-11",
        "url": "https://hkie.org.hk/events/event-detail/test-social/",
        "organizer": "HKIE",
        "is_free": True,
    }
    return clean_event(ev, HKIE_SRC, rejects, today=REFERENCE_TODAY), rejects


def test_hkie_christmas_party_reject():
    c, rejects = _hkie_clean("Joint Society Christmas Party 2026 – 80s Cantopop Night")
    assert c is None and rejects.get("social")
    assert classify_non_cpd_event("Joint Society Christmas Party 2026 – 80s Cantopop Night") == "SOCIAL_ONLY"
    print("HKIE Christmas party reject OK")


def test_hkie_annual_reception_reject():
    c, rejects = _hkie_clean("HKIE Environmental Division Annual Reception (session 2026/2027)")
    assert c is None and rejects.get("social")
    prize, prej = _hkie_clean("The HKIE Prize Presentation Ceremony cum New Members’ Reception")
    assert prize is None and prej.get("social")
    print("HKIE annual/prize reception reject OK")


def test_hkie_sports_only_reject():
    for title in (
        "HKIE Badminton and Table Tennis Tournament & Fun Day [Registration for Badminton]",
        "HKIE Badminton and Table Tennis Tournament & Fun Day [Registration for Table Tennis]",
        "Bouldering Fun Day",
    ):
        c, rejects = _hkie_clean(title)
        assert c is None and rejects.get("social"), title
        assert classify_non_cpd_event(title) == "SPORT_ONLY"
    print("HKIE sports-only reject OK")


def test_hkie_technical_seminar_plus_networking_keep():
    title = "Technical Seminar on River Biodiversity followed by networking"
    c, rejects = _hkie_clean(title)
    assert c is not None
    assert not rejects.get("social")
    assert reject_social_reason(title) is None
    mixed = "International Conference on Bridges cum Cocktail Reception"
    c2, r2 = _hkie_clean(mixed)
    assert c2 is not None and not r2.get("social")
    assert classify_non_cpd_event(mixed) == "MIXED_TECHNICAL_SOCIAL"
    print("HKIE seminar + networking keep OK")


def test_hkie_technical_event_containing_sports_keep():
    title = "Safety in Sports Facility Design"
    c, rejects = _hkie_clean(title)
    assert c is not None and not rejects.get("social")
    transport = "Technical Visit to the Airport Transport Interchange"
    c2, r2 = _hkie_clean(transport)
    assert c2 is not None and not r2.get("social")
    print("HKIE technical sports/transport keep OK")


# ---------- OSHC / CSB hours and dedup ----------

def test_oshc_lifting_1_25_official():
    wording = "1.25 CPD units under relevant accreditation services of the Hong Kong Safety and Health Certification Scheme"
    assert parse_oshc_official_hours(wording) == 1.25
    det = parse_oshc_activity_detail(_html("oshc_detail/lifting_9924.html"))
    assert det["cpd_hours"] == 1.25
    assert det["start_time"] == "19:00" and det["end_time"] == "21:30"
    assert det["registration_closed"] is True
    print("OSHC Lifting 1.25 official OK")


def test_oshc_oh_conference_2_75_official():
    wording = "2.75 CPD units under relevant accreditation services of the Hong Kong Safety and Health Certification Scheme"
    assert parse_oshc_official_hours(wording) == 2.75
    det = parse_oshc_activity_detail(_html("oshc_detail/oh_conference_9930.html"))
    assert det["cpd_hours"] == 2.75
    assert det["start_time"] == "14:30" and det["end_time"] == "17:45"
    assert det["registration_closed"] is True
    print("OSHC OH Conference 2.75 official OK")


def test_oshc_csb_lifting_and_cardiovascular_merge():
    oshc_lift = {
        "name": "Physical Seminar on Construction Lifting Safety (4 December 2026)",
        "org": "OSHC",
        "date": "2026-12-04",
        "source": "OSHC 職安局 研討會",
        "url": "https://sms.oshc.hk/online/activityE.aspx?activityid=9924",
        "time": "19:00-21:30",
        "hrs": 2.5,
        "hrs_est": True,
        "hrs_source": "duration",
    }
    csb_lift = {
        "name": 'Physical Seminar on "Construction Lifting Safety"',
        "org": "Occupational Safety and Health Council",
        "date": "2026-12-04",
        "source": "公務員事務局 職安健活動 (勞工處/OSHC)",
        "url": "https://sms.oshc.hk/online/activityE.aspx?activityid=9924",
        "hrs": 1.25,
        "hrs_est": False,
        "hrs_source": "organiser",
        "time": "19:00-21:30",
    }
    merged = dedup_events([oshc_lift, csb_lift])
    assert len(merged) == 1
    assert merged[0]["hrs"] == 1.25
    assert merged[0]["hrs_est"] is False
    assert merged[0]["time"] == "19:00-21:30"

    cardio_a = {
        "name": "Physical Seminar on Work and Cardiovascular and Cerebrovascular Diseases",
        "org": "OSHC",
        "date": "2027-01-14",
        "source": "OSHC Seminars & Conferences",
        "url": "https://sms.oshc.hk/online/activityE.aspx?activityid=9945",
        "hrs": 1.25,
        "hrs_est": False,
        "hrs_source": "organiser",
        "time": "",
    }
    cardio_b = {
        "name": "Physical Seminar on Work and Cardiovascular and Cerebrovascular Diseases",
        "org": "Occupational Safety and Health Council",
        "date": "2027-01-14",
        "source": "公務員事務局 職安健活動 (勞工處/OSHC)",
        "url": "https://sms.oshc.hk/online/activityE.aspx?activityid=9945",
        "hrs": 1.25,
        "hrs_est": False,
        "time": "18:45-20:30",
    }
    cardio = dedup_events([cardio_a, cardio_b])
    assert len(cardio) == 1
    assert cardio[0]["hrs"] == 1.25 and cardio[0]["hrs_est"] is False
    assert cardio[0]["time"] == "18:45-20:30"
    print("OSHC/CSB lifting + cardiovascular merge OK")


def test_oshc_unrelated_and_online_twin_remain_separate():
    person = {
        "name": 'OH Conference with Heart Caring Charter Signing Ceremony - "Caring Hearts at Work" [Attend in person]',
        "org": "Occupational Safety and Health Council",
        "date": "2026-12-07",
        "source": "公務員事務局 職安健活動 (勞工處/OSHC)",
        "url": "https://sms.oshc.hk/online/activityE.aspx?activityid=9930",
        "hrs": 2.75,
        "hrs_est": False,
        "time": "14:30-17:45",
    }
    online = {
        "name": 'OH Conference with Heart Caring Charter Signing Ceremony - "Caring Hearts at Work" [Attend Online]',
        "org": "Occupational Safety and Health Council",
        "date": "2026-12-07",
        "source": "公務員事務局 職安健活動 (勞工處/OSHC)",
        "url": "https://sms.oshc.hk/online/activityE.aspx?activityid=9939",
        "hrs": 2.75,
        "hrs_est": False,
        "time": "14:30-17:45",
    }
    other = {
        "name": "Online Open Seminar on Professional Ethics and Integrity of Safety Officers",
        "org": "Occupational Safety and Health Council",
        "date": "2026-12-08",
        "source": "公務員事務局 職安健活動 (勞工處/OSHC)",
        "url": "https://sms.oshc.hk/online/activityE.aspx?activityid=9926",
        "hrs": 1.25,
        "hrs_est": False,
    }
    result = dedup_events([person, online, other])
    assert len(result) == 3
    print("OSHC unrelated / online twin remain separate OK")


# ---------- CSB / Labour times ----------

def test_csb_title_preserved_and_time_extracted():
    soup = BeautifulSoup(_html("csb_pdf/coming_events.html"), "html.parser")
    rows = extract_csb(soup, "https://www.csb.gov.hk/english/oshcs/events/coming-events.html")
    violence = next(r for r in rows if "Workplace Violence" in r["title"])
    assert violence["date"] == "2026-12-14"
    assert "14:30" not in violence["title"] and "2:30" not in violence["title"]
    typo = next(r for r in rows if "Attend Online" in r["title"] and "OH Conference" in r["title"])
    assert typo["date"] == "2026-12-07"
    assert typo["url"].endswith("activityid=9939")

    text = _html("csb_pdf/workplace_violence.txt")
    parsed = parse_csb_seminar_pdf(text)
    assert parsed["date"] == "2026-12-14"
    assert parsed["time"] == "14:30-17:30"
    assert "Workplace Violence" in parsed["topic"]

    ev = {
        "title": violence["title"],
        "date": violence["date"],
        "url": "https://www.csb.gov.hk/english/oshcs/events/files/1412.2026R.pdf",
    }
    enrich_csb_official_pdfs([ev], lambda u: _bytes("csb_pdf/workplace_violence.pdf"), sleep_s=0)
    assert ev["start_time"] == "14:30" and ev["end_time"] == "17:30"
    # Time must not become the title
    c = clean_event(
        {
            "title": ev["title"],
            "date": ev["date"],
            "url": ev["url"],
            "organizer": "Civil Service Bureau",
            "is_free": True,
            "start_time": ev["start_time"],
            "end_time": ev["end_time"],
        },
        CSB_SRC,
        {},
        today=REFERENCE_TODAY,
    )
    assert c is not None
    assert "Workplace Violence" in c["name"]
    assert c["time"] == "14:30-17:30"
    print("CSB title preserved / time extracted OK")


def test_csb_labour_time_not_title_and_no_cross_pair():
    talks = parse_labour_public_talk_flyer(_html("csb_pdf/labour_public_talk_flyer.txt"))
    infection = [t for t in talks if t["date"] == "2026-12-21" and "Infection Control" in t["topic"]]
    manual = [t for t in talks if t["date"] == "2026-12-01"]
    assert len(infection) == 1 and infection[0]["time"] == "15:30-16:45"
    assert manual and manual[0]["time"] == "15:30-17:00"
    events = [
        {
            "title": 'Talk on "Infection Control in the Workplace"',
            "date": "2026-12-21",
            "url": "https://www.labour.gov.hk/common/osh/pdf/OHPT/Public_Talk_Flyer_EN.pdf",
        },
        {
            "title": 'Talk on "Manual Handling Operations and Prevention of Back Injuries"',
            "date": "2026-12-01",
            "url": "https://www.labour.gov.hk/common/osh/pdf/OHPT/Public_Talk_Flyer_EN.pdf",
        },
    ]
    # Wrong date must not receive the neighbouring talk's time.
    mismatch = {
        "title": 'Talk on "Infection Control in the Workplace"',
        "date": "2026-12-01",
        "url": "https://www.labour.gov.hk/common/osh/pdf/OHPT/Public_Talk_Flyer_EN.pdf",
    }
    flyer = _bytes("csb_pdf/labour_public_talk_flyer.pdf")
    enrich_csb_official_pdfs(events + [mismatch], lambda u: flyer, sleep_s=0)
    assert events[0]["time"] == "15:30-16:45"
    assert events[1]["time"] == "15:30-17:00"
    assert "time" not in mismatch
    print("Labour flyer no cross-pair / time not title OK")


def test_csb_date_typo_still_parsed():
    assert parse_date("7 December2026") == "2026-12-07"
    print("CSB typo date OK")


if __name__ == "__main__":
    test_hkis_code_is_not_title()
    test_hkis_deadline_is_not_event()
    test_hkis_one_logical_course_one_event()
    test_hkis_registration_status_hours_fee()
    test_hkie_christmas_party_reject()
    test_hkie_annual_reception_reject()
    test_hkie_sports_only_reject()
    test_hkie_technical_seminar_plus_networking_keep()
    test_hkie_technical_event_containing_sports_keep()
    test_oshc_lifting_1_25_official()
    test_oshc_oh_conference_2_75_official()
    test_oshc_csb_lifting_and_cardiovascular_merge()
    test_oshc_unrelated_and_online_twin_remain_separate()
    test_csb_title_preserved_and_time_extracted()
    test_csb_labour_time_not_title_and_no_cross_pair()
    test_csb_date_typo_still_parsed()
    print("All catalogue cleanup regression tests passed")

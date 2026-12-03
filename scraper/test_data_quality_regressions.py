"""Regression tests for the 2026-12-03 data-quality mega sprint.

Run: python scraper/test_data_quality_regressions.py
Dates are fixture-fixed; tests must not depend on the real current date.
"""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(__file__))

from bs4 import BeautifulSoup

from event_mode import infer_mode
from fetch import extract_official_cpd_hours, parse_date
from parsers.hkgbc_detail import parse_hkgbc_detail
from parsers.hkie_event_detail import disciplines_from_hkie_division
from parsers.hkicm import parse_hkicm_detail
from parsers.hkis import extract_hkis, parse_hkis_detail, is_generic_reservation_form
from parsers.oshc_activity import parse_oshc_activity_detail, parse_oshc_official_hours
from testing_support import clean as clean_event
from reg_discover import merge_registration as merge_reg

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, "fixtures")

REFERENCE_TODAY = date(2026, 11, 1)


def _html(rel):
    with open(os.path.join(FIX, rel), encoding="utf-8") as f:
        return f.read()


def test_official_hours_units_and_suggested():
    assert extract_official_cpd_hours("1.25 CPD units under relevant accreditation services") == 1.25
    assert extract_official_cpd_hours("This event is suggested to contribute 1.5 CPD hours.") == 1.5
    assert extract_official_cpd_hours("Duration of the Visit : About 2 hours") is None
    print("official hours units/suggested OK")


def test_csb_date_typo():
    assert parse_date("7 December2026") == "2026-12-07"
    assert parse_date("7 December 2026") == "2026-12-07"
    print("CSB date typo OK")


def test_hkis_listing_uses_event_date_not_closing_date():
    soup = BeautifulSoup(_html("hkis/listing_table.html"), "html.parser")
    rows = extract_hkis(soup, "https://www.hkis.org.hk/en/professional_cpd.html")
    by_id = {r["url"].rsplit("id=", 1)[-1]: r for r in rows}
    ev = by_id["6904"]
    assert ev["date"] == "2027-01-11", ev
    assert ev["start_time"] == "19:00" and ev["end_time"] == "20:30"
    assert ev["title"].startswith("QSD PQSL Contract Administration")
    assert "2027005A" not in ev["title"]
    closed = by_id["6865"]
    assert closed["date"] == "2026-12-04"
    assert closed.get("registration_closed") is True
    full = by_id["6896"]
    assert full["date"] == "2027-01-30"
    assert full.get("registration_closed") is True
    print("HKIS listing date/title/closed OK")


def test_hkis_official_hours_and_paid_and_zero_pqsl():
    det = parse_hkis_detail(_html("hkis/detail_hours_text.html"))
    assert det["cpd_hours"] == 1.5
    assert det["date"] == "2026-12-04"
    assert det["start_time"] == "19:00"
    assert det["mode"] == "FACE_TO_FACE"
    assert det["is_free"] is False
    zero = parse_hkis_detail(_html("hkis/detail_pqsl_zero.html"))
    assert zero["cpd_hours"] is None
    assert zero["mode"] == "ONLINE"
    print("HKIS detail hours/mode/PQSL-zero OK")


def test_hkis_generic_reservation_form_rejected():
    assert is_generic_reservation_form(
        "https://www.hkis.org.hk/en/pdf/Standard_Reservation_Form_2026.pdf"
    )
    assert not is_generic_reservation_form(
        "https://www.hkis.org.hk/en/professional_cpd2.html?id=6865"
    )
    print("HKIS generic form rejected OK")


def test_hkgbc_suggested_hours_and_webinar_mode():
    det = parse_hkgbc_detail(_html("hkgbc_detail/suggested_hours.html"))
    assert det["cpd_hours"] == 1.5
    assert det["mode"] == "ONLINE"
    assert det["start_time"] == "19:00" and det["end_time"] == "20:30"
    assert det["is_free"] is True
    print("HKGBC suggested hours/mode OK")


def test_oshc_official_units_time_and_closed():
    assert parse_oshc_official_hours(
        "1.25 CPD units under relevant accreditation services of the Hong Kong Safety and Health Certification Scheme"
    ) == 1.25
    det = parse_oshc_activity_detail(_html("oshc_detail/cpd_units_closed.html"))
    assert det["cpd_hours"] == 1.25
    assert det["start_time"] == "19:00" and det["end_time"] == "21:30"
    assert det["mode"] == "FACE_TO_FACE"
    assert det["registration_closed"] is True
    print("OSHC units/time/closed OK")


def test_hkicm_labelled_hours():
    det = parse_hkicm_detail(_html("hkicm/cpd_hours_label.html"))
    assert det["cpd_hours"] == 1.5
    assert det["date"] == "2026-12-17"
    assert det["start_time"] == "19:00"
    assert det["mode"] == "FACE_TO_FACE"
    print("HKICM labelled hours OK")


def test_information_technology_division():
    discs, civil = disciplines_from_hkie_division("Information Technology Division")
    assert discs == ["Information"]
    assert civil is False
    print("IT division mapping OK")


def test_event_detail_site_venues_are_face_to_face():
    for venue in (
        "WENTX Tuen Mun Site",
        "Factory in Jinwan District, Zhuhai, Guangdong, China",
        "粉嶺龍躍頭交匯處一帶",
    ):
        inferred = infer_mode({"venue": venue, "venueSource": "event_detail"})
        assert inferred["mode"] == "FACE_TO_FACE", (venue, inferred)
    # listing-only venue still unknown
    listing = infer_mode({"venue": "WENTX Tuen Mun Site", "venueSource": "listing"})
    assert listing["mode"] == "UNKNOWN"
    print("event-detail site venues F2F OK")


def test_official_hours_beat_duration_in_clean():
    src = {"name": "OSHC 職安局 研討會", "group": "OSHC", "region": "HK", "url": "https://sms.oshc.hk/online/activitiesE.aspx"}
    ev = {
        "title": "Physical Seminar on Construction Lifting Safety",
        "date": "2026-12-04",
        "url": "https://sms.oshc.hk/online/activityE.aspx?activityid=9924",
        "organizer": "OSHC",
        "is_free": True,
        "start_time": "19:00",
        "end_time": "21:30",
        "cpd_hours": 1.25,
    }
    c = clean_event(ev, src, {}, today=REFERENCE_TODAY)
    assert c is not None
    assert c["hrs"] == 1.25
    assert c["hrs_est"] is False
    assert c["hrs_source"] == "organiser"
    print("official hours beat duration in clean OK")


def test_social_party_and_fun_day_filtered():
    src = {"name": "HKIE Events", "group": "HKIE", "region": "HK", "url": "https://hkie.org.hk/events/"}
    rejects = {}
    party = {
        "title": "Joint Society Christmas Party 2026 – 80s Cantopop Night",
        "date": "2026-12-11",
        "url": "https://hkie.org.hk/events/event-detail/party-test/",
        "organizer": "HKIE",
        "is_free": True,
    }
    assert clean_event(party, src, rejects, today=REFERENCE_TODAY) is None
    assert rejects.get("social")
    rejects = {}
    fun = {
        "title": "Bouldering Fun Day",
        "date": "2026-12-14",
        "url": "https://hkie.org.hk/events/event-detail/fun-day-test/",
        "organizer": "HKIE",
        "is_free": True,
    }
    assert clean_event(fun, src, rejects, today=REFERENCE_TODAY) is None
    print("social party/fun-day filter OK")


def test_closed_source_parser_not_overwritten_by_open_discovery():
    existing = {
        "mechanism": "REGISTRATION_CLOSED",
        "destination": None,
        "status": "CLOSED",
        "confidence": "HIGH",
        "discoveryMethod": "source_parser",
        "sourceUrlClass": "OFFICIAL_LISTING",
    }
    discovered = {
        "mechanism": "OTHER_PUBLIC_FORM",
        "destination": "https://www.hkis.org.hk/en/pdf/Standard_Reservation_Form_2026.pdf",
        "status": "OPEN",
        "confidence": "HIGH",
        "discoveryMethod": "generic",
        "sourceUrlClass": "EVENT_PAGE",
    }
    merged = merge_reg(existing, discovered)
    assert merged["status"] == "CLOSED"
    assert merged["mechanism"] == "REGISTRATION_CLOSED"
    print("CLOSED merge preserved OK")


def test_clean_stamps_closed_from_source_parser():
    src = {"name": "HKIS CPD", "group": "HKIS", "region": "HK", "url": "https://www.hkis.org.hk/en/professional_cpd.html", "accept_paid": True}
    ev = {
        "title": "From Site Supervision to Smart Safety: Practical Safety Management",
        "date": "2026-12-04",
        "url": "https://www.hkis.org.hk/en/professional_cpd2.html?id=6865",
        "organizer": "HKIS",
        "is_free": False,
        "registration_closed": True,
        "cpd_hours": 1.5,
        "start_time": "19:00",
        "end_time": "20:30",
    }
    c = clean_event(ev, src, {}, today=REFERENCE_TODAY)
    assert c is not None
    assert c["free"] is False
    assert c["hrs"] == 1.5 and c["hrs_est"] is False
    assert c["registration"]["status"] == "CLOSED"
    print("clean closed/paid official hours OK")


if __name__ == "__main__":
    test_official_hours_units_and_suggested()
    test_csb_date_typo()
    test_hkis_listing_uses_event_date_not_closing_date()
    test_hkis_official_hours_and_paid_and_zero_pqsl()
    test_hkis_generic_reservation_form_rejected()
    test_hkgbc_suggested_hours_and_webinar_mode()
    test_oshc_official_units_time_and_closed()
    test_hkicm_labelled_hours()
    test_information_technology_division()
    test_event_detail_site_venues_are_face_to_face()
    test_official_hours_beat_duration_in_clean()
    test_social_party_and_fun_day_filtered()
    test_closed_source_parser_not_overwritten_by_open_discovery()
    test_clean_stamps_closed_from_source_parser()
    print("All data-quality regression tests passed")

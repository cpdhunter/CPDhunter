"""CPD hours evidence tests. Run: python scraper/test_cpd_hours.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from fetch import extract_official_cpd_hours, stated_cpd_hours, hours_from_range, merge_confirmed_duplicates
from testing_support import clean

SRC = {"name": "HKIE Events", "group": "HKIE", "region": "HK", "url": "https://hkie.org.hk/events/"}


def _raw(**kwargs):
    ev = {
        "title": "Technical Seminar on Structural Safety",
        "date": "2026-12-20",
        "url": "https://hkie.org.hk/events/event-detail/hours-test/",
        "organizer": "HKIE",
        "is_free": True,
    }
    ev.update(kwargs)
    return ev


def test_explicit_english_hours():
    assert extract_official_cpd_hours("2 CPD hours") == 2
    assert extract_official_cpd_hours("The seminar carries CPD: 2 hours for participants.") == 2
    print("explicit English hours OK")


def test_explicit_chinese_hours():
    assert extract_official_cpd_hours("2 CPD 小時") == 2
    assert extract_official_cpd_hours("持續專業進修時數：2小時") == 2
    print("explicit Chinese hours OK")


def test_cpd_points_credits():
    assert extract_official_cpd_hours("2 CPD points") == 2
    assert extract_official_cpd_hours("2 CPD credits") == 2
    assert extract_official_cpd_hours("CPD Hour: 2") == 2
    print("CPD points/credits OK")


def test_certificate_hours():
    assert extract_official_cpd_hours("2 hours attendance CPD certificate") == 2
    assert extract_official_cpd_hours("CPD attendance certificate (6-hour credit) will be distributed") == 6
    print("certificate hours OK")


def test_duration_estimate():
    assert extract_official_cpd_hours("Duration of the Visit : About 2 hours") is None
    assert hours_from_range("18:30", "20:00") == 1.5
    c = clean(_raw(start_time="18:30", end_time="20:00"), SRC, {})
    assert c is not None
    assert c["hrs"] == 1.5
    assert c["hrs_est"] is True
    assert c["hrs_source"] == "duration"
    print("duration estimate OK")


def test_unknown():
    c = clean(_raw(), SRC, {})
    assert c is not None
    assert c["hrs"] is None
    assert c["hrs_source"] == "not_stated"
    print("unknown OK")


def test_official_beats_estimated_in_metadata_merge():
    official = {"name": "Same Seminar", "hrs": 1, "hrs_est": False, "hrs_source": "organiser"}
    estimated = {"name": "Same Seminar", "hrs": 2, "hrs_est": True, "hrs_source": "duration"}
    merged = merge_confirmed_duplicates(estimated, official)
    assert merged["hrs"] == 1 and merged["hrs_est"] is False
    print("official beats estimated in metadata merge OK")


def test_malformed_number_rejected():
    assert extract_official_cpd_hours("2.2.2 CPD hours") is None
    assert extract_official_cpd_hours("CPD hours:") is None
    assert stated_cpd_hours("Workshop any 3 hours extra") is None
    print("malformed number rejected OK")


def test_unrealistic_hours_rejected():
    assert extract_official_cpd_hours("0 CPD hours") is None
    assert extract_official_cpd_hours("100 CPD hours") is None
    assert extract_official_cpd_hours("-2 CPD hours") is None
    print("unrealistic hours rejected OK")


def test_official_description_beats_duration_in_clean():
    c = clean(
        _raw(
            start_time="09:00",
            end_time="17:30",
            description="CPD Certificate: CPD attendance certificate (6-hour credit) will be distributed to participants.",
        ),
        SRC,
        {},
    )
    assert c is not None
    assert c["hrs"] == 6
    assert c["hrs_est"] is False
    assert c["hrs_source"] == "organiser"
    print("official description beats duration in clean OK")


if __name__ == "__main__":
    test_explicit_english_hours()
    test_explicit_chinese_hours()
    test_cpd_points_credits()
    test_certificate_hours()
    test_duration_estimate()
    test_unknown()
    test_official_beats_estimated_in_metadata_merge()
    test_malformed_number_rejected()
    test_unrealistic_hours_rejected()
    test_official_description_beats_duration_in_clean()
    print("All CPD hours tests passed")

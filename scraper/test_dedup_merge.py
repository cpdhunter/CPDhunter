"""Confirmed-duplicate metadata merge tests. Detection thresholds stay frozen.

Run: python scraper/test_dedup_merge.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

from fetch import dedup_events, merge_confirmed_duplicates


DETAIL = "https://hkie.org.hk/events/event-detail/6af419991f1d426669c456b1/"
LISTING = "https://hkgbc.org.hk/eng/events.aspx"
TITLE = "Technical Seminar: Infrastructure Construction using Fibre Reinforced Concrete"


def _ev(**kwargs):
    ev = {
        "id": kwargs.pop("id", "a1"),
        "name": TITLE,
        "org": "HKIE",
        "date": "2026-11-26",
        "time": "",
        "hrs": None,
        "hrs_est": False,
        "type": "Technical",
        "disc": ["General"],
        "url": DETAIL,
        "source": "HKIE Events",
        "free": True,
        "region": "HK",
        "auto": True,
    }
    ev.update(kwargs)
    return ev


def _merge(a, b):
    return dedup_events([a, b])


def test_01_hkie_time_merges_into_hkgbc_survivor():
    # Slightly richer official title makes HKGBC the _prefer_source survivor.
    hkgbc = _ev(
        id="gbc",
        name=TITLE + " — Official Detail",
        source="HKGBC",
        url=DETAIL,
        time="",
        hrs=1,
        hrs_est=False,
    )
    hkie = _ev(id="hkie", source="HKIE Events", time="19:00-20:00", url=DETAIL, hrs=1, hrs_est=False)
    result = _merge(hkgbc, hkie)
    assert len(result) == 1, result
    assert result[0]["time"] == "19:00-20:00"
    assert "time" in (result[0].get("merged_fields") or [])
    print("1. HKIE richer time merges into HKGBC survivor OK")


def test_02_hkie_venue_merges():
    hkgbc = _ev(id="gbc", source="HKGBC", url=DETAIL, venue="")
    hkie = _ev(
        id="hkie",
        source="HKIE Events",
        url=DETAIL,
        venue="Chun Wo & Hsin Chong Room, 10/F, Island Beverley, No 1 Great George Street, Causeway Bay",
        venueSource="event_detail",
        time="19:00-20:00",
        hrs=1,
        hrs_est=False,
    )
    result = _merge(hkgbc, hkie)
    assert len(result) == 1
    assert "Island Beverley" in result[0]["venue"]
    assert result[0]["venueSource"] == "event_detail"
    print("2. HKIE venue merges OK")


def test_03_authoritative_division_merges():
    hkgbc = _ev(id="gbc", source="HKGBC", url=DETAIL, disc=["General"])
    hkie = _ev(id="hkie", source="HKIE Events", url=DETAIL, division="Civil Division", disc=["Civil"])
    result = _merge(hkgbc, hkie)
    assert len(result) == 1
    assert result[0].get("division") == "Civil Division"
    assert "Civil" in result[0]["disc"]
    print("3. authoritative division merges OK")


def test_04_explicit_mode_beats_unknown():
    unknown = _ev(id="gbc", source="HKGBC", url=DETAIL, mode="UNKNOWN")
    explicit = _ev(
        id="hkie",
        source="HKIE Events",
        url=DETAIL,
        mode="HYBRID",
        modeText="Hybrid with Webinar",
        attendanceMode="Hybrid with Webinar",
    )
    result = _merge(unknown, explicit)
    assert len(result) == 1
    assert result[0]["mode"] == "HYBRID"
    print("4. explicit mode beats UNKNOWN OK")


def test_05_hybrid_explicit_beats_physical_inference():
    physical = _ev(
        id="gbc",
        source="HKGBC",
        url=DETAIL,
        mode="FACE_TO_FACE",
        venue="Chun Wo & Hsin Chong Room, 10/F, Island Beverley, Causeway Bay",
        venueSource="event_detail",
    )
    hybrid = _ev(
        id="hkie",
        source="HKIE Events",
        url=DETAIL,
        mode="HYBRID",
        modeText="Hybrid with Webinar",
        attendanceMode="Hybrid with Webinar",
    )
    result = _merge(physical, hybrid)
    assert len(result) == 1
    assert result[0]["mode"] == "HYBRID"
    print("5. HYBRID explicit beats physical-only inference OK")


def test_06_official_hours_beat_estimated():
    est = _ev(id="gbc", source="HKGBC", url=DETAIL, hrs=2, hrs_est=True)
    official = _ev(id="hkie", source="HKIE Events", url=DETAIL, hrs=1, hrs_est=False)
    result = _merge(est, official)
    assert len(result) == 1
    assert result[0]["hrs"] == 1
    assert result[0]["hrs_est"] is False
    print("6. official hours beat estimated hours OK")


def test_07_direct_open_registration_beats_listing_url():
    listing = _ev(
        id="gbc",
        source="HKGBC",
        url=DETAIL,
        registration={
            "mechanism": "OTHER_PUBLIC_FORM",
            "destination": LISTING,
            "status": "UNKNOWN",
            "sourceUrlClass": "LISTING",
            "confidence": "LOW",
        },
    )
    direct = _ev(
        id="hkie",
        source="HKIE Events",
        url=DETAIL,
        registration={
            "mechanism": "GOOGLE_FORMS",
            "destination": "https://docs.google.com/forms/d/e/1FAIpQLScErtdzIwNadmPRQ8z11eece5xkizYKOstkxfoISuqQEWSCLw/viewform",
            "status": "OPEN",
            "sourceUrlClass": "DIRECT_REGISTRATION",
            "confidence": "HIGH",
            "requiresManualCompletion": True,
        },
    )
    result = _merge(listing, direct)
    assert len(result) == 1
    reg = result[0]["registration"]
    assert reg["status"] == "OPEN"
    assert reg["mechanism"] == "GOOGLE_FORMS"
    assert "docs.google.com/forms" in reg["destination"]
    print("7. direct OPEN registration beats listing URL OK")


def test_08_supported_disciplines_union():
    a = _ev(id="a", source="HKIE Events", url=DETAIL, disc=["Civil"])
    b = _ev(id="b", source="HKIE Events", url=DETAIL, disc=["Geotechnical"])
    result = _merge(a, b)
    assert len(result) == 1
    assert set(result[0]["disc"]) == {"Civil", "Geotechnical"}
    print("8. supported disciplines union OK")


def test_09_general_removed_when_stronger_exists():
    a = _ev(id="a", source="HKIE Events", url=DETAIL, disc=["General"])
    b = _ev(id="b", source="HKIE Events", url=DETAIL, disc=["Civil"])
    result = _merge(a, b)
    assert len(result) == 1
    assert result[0]["disc"] == ["Civil"]
    assert "General" not in result[0]["disc"]
    print("9. General removed when stronger discipline exists OK")


def test_10_conflicting_dates_do_not_silently_merge():
    a = _ev(id="a", date="2026-11-26", url=DETAIL)
    b = _ev(id="b", date="2026-12-03", url=DETAIL)
    result = dedup_events([a, b])
    assert len(result) == 2
    # Safety net on the merge helper itself
    merged = merge_confirmed_duplicates(a, b)
    assert merged["date"] == "2026-11-26"
    assert "date" in (merged.get("merge_conflicts") or [])
    print("10. conflicting dates do not silently merge OK")


def test_11_conflicting_strong_mode_flagged():
    online = _ev(
        id="a",
        source="HKIE Events",
        url=DETAIL,
        mode="ONLINE",
        modeText="Online webinar only",
        attendanceMode="ONLINE",
    )
    face = _ev(
        id="b",
        source="HKGBC",
        url=DETAIL,
        mode="FACE_TO_FACE",
        modeText="Face-to-face seminar",
        attendanceMode="ONSITE",
    )
    result = _merge(online, face)
    assert len(result) == 1
    assert "mode" in (result[0].get("merge_conflicts") or [])
    # Survivor mode is preserved (not guessed).
    assert result[0]["mode"] in ("ONLINE", "FACE_TO_FACE")
    print("11. conflicting strong mode flagged OK")


def test_12_different_nec_sessions_remain_separate():
    a = {
        "name": "NEC4 ECC Contract Administration Workshop — Compensation Events",
        "org": "HKIE",
        "date": "2026-12-01",
        "source": "HKIE",
        "url": "https://hkie.org.hk/a",
        "hrs": None,
        "hrs_est": False,
    }
    b = {
        "name": "NEC4 ECC Contract Administration Workshop — Early Warning Notices",
        "org": "HKIE",
        "date": "2026-12-01",
        "source": "HKIE",
        "url": "https://hkie.org.hk/b",
        "hrs": None,
        "hrs_est": False,
    }
    result = dedup_events([a, b])
    assert len(result) == 2
    print("12. different NEC sessions remain separate OK")


def test_13_temporary_works_sessions_remain_separate():
    a = {
        "name": "Temporary Works Safety Seminar — Design and Management",
        "org": "CIC",
        "date": "2026-12-01",
        "source": "CIC",
        "url": "https://cic.hk/a",
        "hrs": None,
        "hrs_est": False,
    }
    b = {
        "name": "Temporary Works Safety Seminar — Inspection and Monitoring",
        "org": "CIC",
        "date": "2026-12-01",
        "source": "CIC",
        "url": "https://cic.hk/b",
        "hrs": None,
        "hrs_est": False,
    }
    result = dedup_events([a, b])
    assert len(result) == 2
    print("13. Temporary Works sessions remain separate OK")


def test_14_oshc_csb_existing_duplicate_still_merges():
    oshc = {
        "name": "辦公室僱員職業健康系列(II) 辦公室僱員 - 預防肌骨骼疾病",
        "org": "OSHC",
        "date": "2026-11-06",
        "source": "OSHC Seminars & Conferences",
        "url": "https://www.oshc.org.hk/oshc_data/files/events/x.pdf",
        "hrs": 2,
        "hrs_est": False,
        "time": "15:30-17:00",
    }
    csb = {
        "name": "辦公室僱員職業健康系列(II) 辦公室僱員 - 預防肌骨骼疾病",
        "org": "OSHC",
        "date": "2026-11-06",
        "source": "公務員事務局 職安健活動 (勞工處/OSHC)",
        "url": "https://www.oshc.org.hk/oshc_data/files/events/x.pdf",
        "hrs": 2,
        "hrs_est": False,
        "time": "15:30-17:00",
    }
    result = dedup_events([oshc, csb])
    assert len(result) == 1
    assert "OSHC Seminars" in result[0]["source"]
    print("14. OSHC/CSB existing duplicate still merges correctly OK")


def test_15_no_duplicate_inflation():
    a = _ev(id="a", source="HKIE Events", url=DETAIL, time="19:00-20:00", hrs=1, hrs_est=False)
    b = _ev(id="b", source="HKGBC", url=DETAIL, venue="Island Beverley, Causeway Bay", venueSource="event_detail")
    c = _ev(id="c", source="HKIE Events", url=DETAIL, mode="HYBRID", modeText="Hybrid with Webinar")
    result = dedup_events([a, b, c])
    assert len(result) == 1
    # A fourth unrelated event must not be absorbed
    other = _ev(
        id="d",
        name="Unrelated Evening Talk on Contract Law Practice",
        org="HKIE",
        date="2026-11-26",
        url="https://hkie.org.hk/events/event-detail/unrelated/",
        time="18:00-19:00",
    )
    result2 = dedup_events([a, b, c, other])
    assert len(result2) == 2
    print("15. no duplicate inflation OK")


def test_16_provenance_bounded():
    a = _ev(id="a", source="HKIE Events", url=DETAIL, time="19:00-20:00")
    b = _ev(id="b", source="HKGBC", url=DETAIL, venue="Island Beverley", venueSource="event_detail")
    result = _merge(a, b)
    assert len(result) == 1
    sources = result[0].get("sources") or result[0].get("merged_sources") or []
    assert "HKIE Events" in sources
    assert "HKGBC" in sources
    assert len(sources) <= 8
    assert len(result[0].get("merged_fields") or []) <= 16
    print("16. provenance bounded OK")


if __name__ == "__main__":
    test_01_hkie_time_merges_into_hkgbc_survivor()
    test_02_hkie_venue_merges()
    test_03_authoritative_division_merges()
    test_04_explicit_mode_beats_unknown()
    test_05_hybrid_explicit_beats_physical_inference()
    test_06_official_hours_beat_estimated()
    test_07_direct_open_registration_beats_listing_url()
    test_08_supported_disciplines_union()
    test_09_general_removed_when_stronger_exists()
    test_10_conflicting_dates_do_not_silently_merge()
    test_11_conflicting_strong_mode_flagged()
    test_12_different_nec_sessions_remain_separate()
    test_13_temporary_works_sessions_remain_separate()
    test_14_oshc_csb_existing_duplicate_still_merges()
    test_15_no_duplicate_inflation()
    test_16_provenance_bounded()
    print("All dedup merge tests passed")

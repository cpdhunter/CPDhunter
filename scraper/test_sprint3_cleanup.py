"""Regression tests for Data Cleanup Mega Sprint III (2026-12-04).

Dates are fixture-fixed; tests must not depend on the real current date.
"""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(__file__))

from event_mode import infer_mode, mode_of, attach_mode
from fetch import dedup_events
from parsers.csb_pdf import enrich_csb_official_pdfs, parse_csb_seminar_pdf
from parsers.hkgbc_detail import (
    classify_hkgbc_listing,
    reject_hkgbc_pseudo_event,
    PROFESSIONAL_CPD_EVENT,
    AWARD_CEREMONY,
    SUBMISSION_DEADLINE_ONLY,
    COMPETITION_CHALLENGE,
)
from parsers.oshc_activity import parse_oshc_activity_detail
from social_filter import (
    classify_non_cpd_event,
    reject_social_reason,
    SOCIAL_ONLY,
    RECREATIONAL_ONLY,
)
from testing_support import clean as clean_event

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, "fixtures")
REFERENCE_TODAY = date(2026, 11, 1)

HKIE_SRC = {"name": "HKIE Events", "group": "HKIE", "region": "HK", "url": "https://hkie.org.hk/events/"}
HKGBC_SRC = {
    "name": "HKGBC 綠建環評",
    "group": "HKGBC",
    "region": "HK",
    "url": "https://www.hkgbc.org.hk/eng/news-events/events-trainings/",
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


def _hkie_clean(title, description="", rejects=None):
    rejects = rejects if rejects is not None else {}
    ev = {
        "title": title,
        "date": "2026-12-12",
        "url": "https://hkie.org.hk/events/event-detail/test-sprint3/",
        "organizer": "HKIE",
        "is_free": True,
        "description": description,
    }
    return clean_event(ev, HKIE_SRC, rejects, today=REFERENCE_TODAY), rejects


# ---------- HKIE social + mode ----------

BOARD_DESC = (
    "Programme Highlights: Join fellow SYEA members for a relaxing and festive "
    "evening of board games, food, and casual networking to celebrate the Christmas "
    "season. Prior online registration is required. Please submit your registration "
    "online via https://forms.gle/example on or before 7 December 2026."
)

TREE_DESC = (
    "Get into the festive spirit with our Handcrafted Christmas Tree Workshop! "
    "Guided by an experienced instructor, participants will learn how to create a "
    "fresh Christmas tree decoration from scratch. "
    "CPD Certificate: CPD attendance certificate (2-hour credit) will be distributed "
    "to the participants after the activity by email."
)


def test_board_game_dinner_rejected():
    title = "[HKIE-MMNC SYEA] Christmas Board Game & Dinner Gathering"
    assert classify_non_cpd_event(title, BOARD_DESC) == SOCIAL_ONLY
    c, rejects = _hkie_clean(title, BOARD_DESC)
    assert c is None and rejects.get("social")
    print("Board Game & Dinner reject OK")


def test_christmas_tree_workshop_recreational():
    title = "Handcrafted Christmas Tree Workshop"
    assert classify_non_cpd_event(title, TREE_DESC) == RECREATIONAL_ONLY
    c, rejects = _hkie_clean(title, TREE_DESC)
    assert c is None and rejects.get("social")
    # Do not auto-reject merely because Christmas appears in a technical title.
    keep, krej = _hkie_clean("Christmas Lighting Safety Technical Seminar")
    assert keep is not None and not krej.get("social")
    print("Christmas Tree recreational / Christmas technical keep OK")


def test_online_registration_not_mode():
    # Root cause fixture: "registration online" must not stamp ONLINE.
    ev = {
        "name": "[HKIE-MMNC SYEA] Christmas Board Game & Dinner Gathering",
        "description": BOARD_DESC,
        "venue": "觀塘",
        "venueSource": "event_detail",
    }
    assert mode_of(ev) == "UNKNOWN"
    assert infer_mode(ev)["mode_evidence"] == "unknown"
    assert mode_of({"description": "Please submit your registration online via forms.gle"}) == "UNKNOWN"
    assert mode_of({"description": "Registration: Online Registration"}) == "UNKNOWN"
    # Real online attendance still works.
    assert mode_of({"name": "Online Webinar on Safety"}) == "ONLINE"
    print("Online Registration not mode OK")


# ---------- OSHC times ----------

def test_oshc_time_enrichment_parenthetical():
    det = parse_oshc_activity_detail(_html("oshc_detail/ethics_9926.html"))
    assert det["start_time"] == "18:45" and det["end_time"] == "20:00"
    assert det["cpd_hours"] == 1.25
    assert det["mode"] == "ONLINE"
    assert det["registration_closed"] is False
    marine = parse_oshc_activity_detail(_html("oshc_detail/marine_9927.html"))
    assert marine["time"] == "18:45-20:15"
    assert marine["cpd_hours"] == 1.5
    print("OSHC parenthetical time enrichment OK")


def test_oshc_closed_stays_invisible_after_time():
    det = parse_oshc_activity_detail(_html("oshc_detail/cardiovascular_9945.html"))
    assert det["time"] == "19:00-21:30"
    assert det["cpd_hours"] == 1.25
    assert det["registration_closed"] is True
    assert det["mode"] == "FACE_TO_FACE"
    # Catalogue visibility: CLOSED is filtered by registration status, not by missing time.
    print("OSHC closed stays closed after time OK")


# ---------- Bilingual ----------

def test_bilingual_infection_control_merges():
    en = {
        "name": 'Talk on "Infection Control in the Workplace"',
        "org": "Labour Department",
        "date": "2026-12-21",
        "time": "15:30-16:45",
        "source": "公務員事務局 職安健活動 (勞工處/OSHC)",
        "url": "https://www.labour.gov.hk/common/osh/pdf/OHPT/Public_Talk_Flyer_EN.pdf",
    }
    zh = {
        "name": "工作間的感染控制",
        "org": "Labour Dept",
        "date": "2026-12-21",
        "time": "15:30-16:45",
        "source": "勞工處 職業健康公開講座",
        "url": "https://www1.oshsreg.gov.hk/ocrs/talk/view.xhtml?selectedTalkHdr=236",
        "mode": "FACE_TO_FACE",
        "venue": "勞工處粉嶺職業健康診所 講座室",
        "venueSource": "event_detail",
    }
    merged = dedup_events([en, zh])
    assert len(merged) == 1
    assert "Infection Control" in merged[0]["name"]
    assert merged[0].get("mode") == "FACE_TO_FACE"
    print("Bilingual Infection Control merge OK")


def test_bilingual_different_sessions_and_topics_separate():
    en = {
        "name": 'Talk on "Infection Control in the Workplace"',
        "org": "Labour Department",
        "date": "2026-12-21",
        "time": "15:30-16:45",
        "source": "公務員事務局 職安健活動 (勞工處/OSHC)",
        "url": "https://www.labour.gov.hk/common/osh/pdf/OHPT/Public_Talk_Flyer_EN.pdf",
    }
    other_time = dict(en, time="18:00-19:15")
    upper = {
        "name": "預防上肢勞損",
        "org": "Labour Dept",
        "date": "2026-12-21",
        "time": "15:30-16:45",
        "source": "勞工處 職業健康公開講座",
        "url": "https://www1.oshsreg.gov.hk/ocrs/talk/view.xhtml?selectedTalkHdr=237",
    }
    assert len(dedup_events([en, other_time])) == 2
    assert len(dedup_events([en, upper])) == 2
    print("Bilingual different sessions/topics remain separate OK")


# ---------- CSB modes ----------

def test_csb_physical_venue_face_to_face():
    text = _html("csb_pdf/workplace_violence.txt")
    parsed = parse_csb_seminar_pdf(text)
    assert "Space Museum" in (parsed.get("venue") or "") or "太空館" in (parsed.get("venue") or "")
    ev = {
        "title": 'Seminar on "Prevention and Handling of Workplace Violence"',
        "date": "2026-12-14",
        "url": "https://www.csb.gov.hk/english/oshcs/events/files/1412.2026R.pdf",
    }
    enrich_csb_official_pdfs([ev], lambda u: _bytes("csb_pdf/workplace_violence.pdf"), sleep_s=0)
    assert ev["venueSource"] == "event_detail"
    assert ev["time"] == "14:30-17:30"
    attach_mode(ev)
    assert ev["mode"] == "FACE_TO_FACE"
    print("CSB physical venue -> F2F OK")


def test_csb_physical_plus_online_hybrid():
    venue = (
        "Lecture Hall, Hong Kong Space Museum, 10 Salisbury Road, "
        "Tsim Sha Tsui, Kowloon, Hong Kong"
    )
    assert mode_of({
        "venue": venue,
        "venueSource": "event_detail",
        "description": "Also available on Zoom",
    }) == "HYBRID"
    print("CSB physical + online -> Hybrid OK")


# ---------- HKGBC ----------

def test_hkgbc_award_and_deadline_rejection():
    award = (
        "ECC, EEB & 9 related organisations - 2026 Hong Kong Awards for "
        "Environmental Excellence (HKAEE) [Submission Deadline: 31 Dec 2026]"
    )
    challenge = (
        "CSXC - CapitaLand Sustainability X Challenge 5th Edition "
        "[Registration Deadline: 31 Jan 2027]"
    )
    assert classify_hkgbc_listing(award) == AWARD_CEREMONY
    assert classify_hkgbc_listing(challenge) == COMPETITION_CHALLENGE
    assert reject_hkgbc_pseudo_event(award)
    assert reject_hkgbc_pseudo_event(challenge)
    for title in (award, challenge):
        c = clean_event(
            {
                "title": title,
                "date": "2026-12-31",
                "url": "https://www.hkgbc.org.hk/eng/news-events/events-trainings/events-detail?eventId=1103",
                "organizer": "HKGBC",
                "is_free": True,
            },
            HKGBC_SRC,
            {},
            today=REFERENCE_TODAY,
        )
        assert c is None
    print("HKGBC award/deadline rejection OK")


def test_hkgbc_real_technical_seminar_remains():
    forum = "2026 HKGBC Regional Forum X WorldGBC AP Leadership Awards Showcase (9 - 10 Dec 2026)"
    course = (
        "EIHK - Training Course on Energy Audit for Building Energy Efficiency "
        "(21st Intake) (12, 14, 19 & 21 Jan 2027)"
    )
    seminar = (
        "Environment and Conservation Fund Green Building Education and Capacity "
        "Building Programmes - Micro-course on Retro-commissioning"
    )
    assert classify_hkgbc_listing(forum) == PROFESSIONAL_CPD_EVENT
    assert classify_hkgbc_listing(course) == PROFESSIONAL_CPD_EVENT
    assert reject_hkgbc_pseudo_event(forum) is None
    assert reject_hkgbc_pseudo_event(course) is None
    c = clean_event(
        {
            "title": seminar,
            "date": "2026-12-15",
            "url": "https://www.hkgbc.org.hk/eng/news-events/events-trainings/events-detail?eventId=1102",
            "organizer": "HKGBC",
            "is_free": True,
            "start_time": "16:00",
            "end_time": "18:00",
            "cpd_hours": 2,
        },
        HKGBC_SRC,
        {},
        today=REFERENCE_TODAY,
    )
    assert c is not None
    assert "Micro-course" in c["name"] or "Retro" in c["name"] or "Education" in c["name"]
    print("HKGBC real technical seminar remains OK")


def test_hkgbc_deadline_not_event_date_class():
    # Classification must treat deadline brackets as deadline/challenge rows, not learning events.
    title = (
        "CSXC - CapitaLand Sustainability X Challenge 5th Edition "
        "[Registration Deadline: 31 Jan 2027]"
    )
    assert classify_hkgbc_listing(title) == COMPETITION_CHALLENGE
    assert reject_hkgbc_pseudo_event(title) == COMPETITION_CHALLENGE
    award = (
        "ECC, EEB & 9 related organisations - 2026 Hong Kong Awards for "
        "Environmental Excellence (HKAEE) [Submission Deadline: 31 Dec 2026]"
    )
    assert classify_hkgbc_listing(award) == AWARD_CEREMONY
    assert reject_hkgbc_pseudo_event(award) == AWARD_CEREMONY
    print("HKGBC deadline not event OK")


if __name__ == "__main__":
    test_board_game_dinner_rejected()
    test_christmas_tree_workshop_recreational()
    test_online_registration_not_mode()
    test_oshc_time_enrichment_parenthetical()
    test_oshc_closed_stays_invisible_after_time()
    test_bilingual_infection_control_merges()
    test_bilingual_different_sessions_and_topics_separate()
    test_csb_physical_venue_face_to_face()
    test_csb_physical_plus_online_hybrid()
    test_hkgbc_award_and_deadline_rejection()
    test_hkgbc_real_technical_seminar_remains()
    test_hkgbc_deadline_not_event_date_class()
    print("All sprint3 cleanup regressions passed")

"""HKGBC official event-detail enrichment.

Listing discovery stays in fetch.extract_hkgbc. This layer reads the official
events-detail page (labelled Format / Date / Time / Venue / Fee / Credits)
and updates the same discovered record. It never appends events.

Official hours come from organiser wording such as
"This event is suggested to contribute 1.5 CPD hours."
Ordinary duration is never treated as official CPD.
GET only.
"""
from __future__ import annotations

import re
import time
from typing import Any, Callable, Dict, List, Optional

from bs4 import BeautifulSoup

MAX_DETAIL_FETCHES = 40

DETAIL_RE = re.compile(r"events-detail.*?eventId=\d+", re.I)

# Pseudo-event classes for HKGBC listing rows that are not CPD sessions.
PROFESSIONAL_CPD_EVENT = "PROFESSIONAL_CPD_EVENT"
AWARD_CEREMONY = "AWARD_CEREMONY"
SUBMISSION_DEADLINE_ONLY = "SUBMISSION_DEADLINE_ONLY"
COMPETITION_CHALLENGE = "COMPETITION_CHALLENGE"
MIXED_HKGBC = "MIXED"

_DEADLINE_MARK_RE = re.compile(
    r"(?i)\[\s*(?:registration|submission|nomination|application)\s+deadline\s*:"
    r"|\b(?:registration|submission|nomination|application)\s+deadline\b"
)
_AWARD_RE = re.compile(
    r"(?i)\bawards?\s+for\b|\bawards?\s+ceremony\b|"
    r"香港環境卓越大獎|\benvironmental\s+excellence\b"
)
_CHALLENGE_RE = re.compile(
    r"(?i)\bchallenge\b|\bcompetition\b|可持續發展挑戰|創意挑戰"
)
_LEARNING_RE = re.compile(
    r"(?i)\b(?:seminar|conference|symposium|forum|workshop|training\s+course|"
    r"webinar|lecture|briefing|micro-?course|education\s+and\s+capacity)\b|"
    r"研討會|論壇|工作坊|培訓|課程|大會"
)


def classify_hkgbc_listing(title: str, description: str = "") -> str:
    """Classify an HKGBC listing row for catalogue eligibility."""
    text = (title or "").strip()
    blob = f"{text} {description or ''}".strip()
    if not text:
        return SUBMISSION_DEADLINE_ONLY
    has_deadline = bool(_DEADLINE_MARK_RE.search(text))
    has_learning = bool(_LEARNING_RE.search(text) or _LEARNING_RE.search(blob))
    has_award = bool(_AWARD_RE.search(text))
    has_challenge = bool(_CHALLENGE_RE.search(text))

    if has_deadline and not has_learning:
        if has_challenge:
            return COMPETITION_CHALLENGE
        if has_award:
            return AWARD_CEREMONY
        return SUBMISSION_DEADLINE_ONLY

    if has_learning and (has_award or has_challenge or has_deadline):
        return MIXED_HKGBC

    if has_challenge and not has_learning:
        return COMPETITION_CHALLENGE
    if has_award and not has_learning:
        return AWARD_CEREMONY
    return PROFESSIONAL_CPD_EVENT


def reject_hkgbc_pseudo_event(title: str, description: str = "") -> Optional[str]:
    """Return a reject class for award/deadline/challenge pseudo-events."""
    cls = classify_hkgbc_listing(title, description)
    if cls in {AWARD_CEREMONY, SUBMISSION_DEADLINE_ONLY, COMPETITION_CHALLENGE}:
        return cls
    return None



def _clean(text: Optional[str]) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()


def _parse_date(s: Optional[str]):
    from fetch import parse_date  # type: ignore

    return parse_date(s)


def _parse_time(s: Optional[str]):
    from fetch import parse_time_range  # type: ignore

    return parse_time_range(s)


def _official_hours(text: Optional[str]):
    from fetch import extract_official_cpd_hours  # type: ignore

    return extract_official_cpd_hours(text)


_HKGBC_LABEL_RE = re.compile(
    r"news-events-event-(date|time|venue|credits|fee|format)-title",
    re.I,
)


def _labelled(soup: BeautifulSoup) -> Dict[str, str]:
    fields: Dict[str, str] = {}
    # Official event-info rows use data-localize="news-events-event-*-title".
    for span in soup.find_all(attrs={"data-localize": True}):
        loc = span.get("data-localize") or ""
        m = _HKGBC_LABEL_RE.search(loc)
        if not m:
            continue
        key = m.group(1).lower()
        td = span.find_parent("td") or span.find_parent("th")
        row = span.find_parent("tr")
        value = ""
        if row:
            tds = row.find_all(["td", "th"])
            if td in tds and tds.index(td) + 1 < len(tds):
                value = _clean(tds[tds.index(td) + 1].get_text(" ", strip=True))
        if key and value and key not in fields:
            fields[key] = value
    if not fields:
        for tr in soup.find_all("tr"):
            tds = tr.find_all(["td", "th"])
            if len(tds) < 2:
                continue
            label = _clean(tds[0].get_text(" ", strip=True)).rstrip(":").lower()
            value = _clean(tds[1].get_text(" ", strip=True))
            if label in {"date", "time", "venue", "credits", "fee", "format", "mode"} and value and label not in fields:
                fields[label] = value
    return fields


def _mode_from_fields(fields: Dict[str, str]) -> Optional[str]:
    fmt = _clean(fields.get("format") or fields.get("mode") or "")
    venue = _clean(fields.get("venue") or fields.get("location") or "")
    blob = " ".join(p for p in (fmt, venue) if p)
    if not blob:
        return None
    low = blob.lower()
    online = bool(re.search(r"\bonline\b|\bwebinar\b|\bzoom\b|網上|線上", low))
    physical = bool(re.search(
        r"room|street|avenue|road|building|centre|center|hall|樓|道|街|室|大學",
        blob,
        re.I,
    ))
    if re.search(r"(?i)\bhybrid\b", blob):
        return "HYBRID"
    if online and physical:
        return "HYBRID"
    if online:
        return "ONLINE"
    if physical:
        return "FACE_TO_FACE"
    if re.search(r"(?i)^\s*(?:online|webinar|virtual)\s*$", fmt):
        return "ONLINE"
    return None


def parse_hkgbc_detail(html: str) -> Dict[str, Any]:
    soup = BeautifulSoup(html or "", "html.parser")
    fields = _labelled(soup)
    text = soup.get_text(" ", strip=True)
    hours = _official_hours(
        fields.get("credits") or fields.get("cpd") or fields.get("cpd hours") or text
    )
    # Prefer the "suggested to contribute" phrasing over role-conditional claims.
    suggested = re.search(
        r"(?i)suggested to contribute\s+(\d+(?:\.\d+)?)\s*CPD\s+hours?",
        text,
    )
    if suggested:
        try:
            v = float(suggested.group(1))
            if 0 < v <= 24:
                hours = int(v) if v == int(v) else v
        except ValueError:
            pass
    venue = fields.get("venue")
    fmt = fields.get("format") or fields.get("mode")
    mode = _mode_from_fields(fields)
    trange = _parse_time(fields.get("time"))
    out: Dict[str, Any] = {
        "date": _parse_date(fields.get("date")),
        "venue": _clean(venue) or None,
        "venueSource": "event_detail" if venue else None,
        "mode": mode,
        "modeText": _clean(fmt or venue) or None,
        "attendanceMode": _clean(fmt) or None,
        "cpd_hours": hours,
        "detail_ok": bool(fields) or hours is not None,
    }
    fee = fields.get("fee") or ""
    if re.search(r"(?i)free of charge|\bfree\b|免費", fee) and not re.search(r"HK\$\s*[1-9]", fee):
        out["is_free"] = True
    elif re.search(r"HK\$\s*[1-9]", fee):
        out["is_free"] = False
    if trange:
        out["start_time"] = trange[0]
        out["end_time"] = trange[1]
        out["time"] = f"{trange[0]}-{trange[1]}"
    return out


def apply_hkgbc_detail(event: Dict[str, Any], detail: Dict[str, Any]) -> Dict[str, Any]:
    if not event or not detail or not detail.get("detail_ok"):
        return event
    if detail.get("date") and not event.get("date"):
        event["date"] = detail["date"]
    if detail.get("start_time") and detail.get("end_time"):
        event["start_time"] = detail["start_time"]
        event["end_time"] = detail["end_time"]
        event["time"] = detail.get("time")
    if detail.get("cpd_hours") is not None:
        event["cpd_hours"] = detail["cpd_hours"]
    if detail.get("venue"):
        event["venue"] = detail["venue"]
        event["venueSource"] = "event_detail"
    if detail.get("mode"):
        event["mode"] = detail["mode"]
        event["modeText"] = detail.get("modeText")
        event["attendanceMode"] = detail.get("attendanceMode")
    if detail.get("is_free") is not None and event.get("is_free") is None:
        event["is_free"] = detail["is_free"]
    return event


def is_hkgbc_detail_url(url: Optional[str]) -> bool:
    return bool(url and DETAIL_RE.search(url))


def enrich_hkgbc_events(
    events: List[dict],
    fetch_html: Callable[[str], str],
    *,
    sleep_s: float = 0.2,
) -> List[dict]:
    fetches = 0
    for ev in events or []:
        url = ev.get("url") or ""
        if not is_hkgbc_detail_url(url):
            continue
        if fetches >= MAX_DETAIL_FETCHES:
            break
        try:
            html = fetch_html(url)
        except Exception:
            continue
        fetches += 1
        if sleep_s:
            time.sleep(sleep_s)
        if not html:
            continue
        apply_hkgbc_detail(ev, parse_hkgbc_detail(html))
    return events

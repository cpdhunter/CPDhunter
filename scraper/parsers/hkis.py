"""HKIS CPD listing table and official event-detail enrichment.

Listing: https://www.hkis.org.hk/en/professional_cpd.html
Detail:  https://www.hkis.org.hk/en/professional_cpd2.html?id=...

Use the official Date and Time column, never the Closing-on date.
Use the Event Name column, never the CPD code (2027005A).
Official CPD Hour(s) is a labelled field; 0 is not treated as hours.
PQSL hours are not CPD hours.
Generic Standard Reservation Form PDFs are not event-specific destinations.
GET only — never login, pay, or submit.
"""
from __future__ import annotations

import re
import time
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

MAX_DETAIL_FETCHES = 80

CODE_TITLE_RE = re.compile(r"^\d{6,8}[A-Z]?$")
STATUS_CLOSED_RE = re.compile(r"(?i)^\s*(?:closed|full)\b|fully\s+booked|名額已滿|額滿")
TIME_RE = re.compile(
    r"(\d{1,2}:\d{2}\s*(?:am|pm)?\s*[-–—]\s*\d{1,2}:\d{2}\s*(?:am|pm)?)",
    re.I,
)
ZOOM_ONLY_RE = re.compile(
    r"(?i)^\s*(?:by\s+online\s+media\s*[-–—]?\s*)?ZOOM\s*$"
)
ZOOM_OPTION_RE = re.compile(r"(?i)\bzoom\b|online\s+media|網上")
PHYSICAL_RE = re.compile(
    r"(?i)street|road|avenue|room|centre|center|floor|樓|道|街|路|大廈|室"
)
GENERIC_FORM_RE = re.compile(
    r"(?i)Standard_Reservation_Form"
)
DETAIL_URL_RE = re.compile(r"professional_cpd2\.html\?id=(\d+)", re.I)
LABEL_RE = re.compile(
    r"^(Code|Event Name|CPD Code|Speaker|Event Date|Event Time|"
    r"Registration Closing Date|CPD Hour\(s\)|Division|Venue|Fee|"
    r"Language|Capacity|Quota|Remark|Remarks|Status|Organiser|Organizer|"
    r"Event Mode|Mode|Format|Duration)$",
    re.I,
)
PAID_FEE_RE = re.compile(r"(?:HK\$|RMB|人民幣|USD)\s*\d", re.I)


def _clean(text: Optional[str]) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()


def _parse_date(s: Optional[str]):
    from fetch import parse_date  # type: ignore

    return parse_date(s)


def _parse_time(s: Optional[str]):
    from fetch import parse_time_range  # type: ignore

    text = _clean(s)
    if not text:
        return None
    m = TIME_RE.search(text)
    chunk = m.group(1) if m else text
    return parse_time_range(chunk)


def _official_cpd_hours(raw: Optional[str]) -> Optional[float]:
    """Labelled CPD Hour(s) only. Ignore 0 and Divisional PQSL values."""
    if not raw:
        return None
    # Stop before a PQSL sub-label if the listing/detail concatenates fields.
    head = re.split(r"(?i)divisional\s+pqsl|pqsl\s+hour", raw, maxsplit=1)[0]
    m = re.search(r"(\d+(?:\.\d+)?)", head)
    if not m:
        return None
    try:
        v = float(m.group(1))
    except ValueError:
        return None
    if not (0 < v <= 24):
        return None
    return int(v) if v == int(v) else v


def _mode_from_venue(venue: Optional[str]) -> Optional[str]:
    text = _clean(venue)
    if not text:
        return None
    has_zoom = bool(ZOOM_OPTION_RE.search(text))
    has_physical = bool(PHYSICAL_RE.search(text)) and not ZOOM_ONLY_RE.search(text)
    if has_zoom and has_physical:
        return "HYBRID"
    if has_zoom and not has_physical:
        return "ONLINE"
    if has_physical:
        return "FACE_TO_FACE"
    return None


def _fee_is_free(fee: Optional[str]) -> Optional[bool]:
    text = _clean(fee)
    if not text:
        return None
    if PAID_FEE_RE.search(text):
        return False
    if re.search(r"(?i)free of charge|\bfree\b|免費", text):
        return True
    return None


def parse_label_fields(table_text: str) -> Dict[str, str]:
    lines = [ln.strip() for ln in (table_text or "").splitlines() if ln.strip()]
    fields: Dict[str, str] = {}
    i = 0
    while i < len(lines):
        if LABEL_RE.match(lines[i]) and i + 1 < len(lines) and lines[i + 1] in (":", "："):
            key = lines[i]
            i += 2
            vals = []
            while i < len(lines) and not (
                LABEL_RE.match(lines[i])
                and i + 1 < len(lines)
                and lines[i + 1] in (":", "：")
            ):
                vals.append(lines[i])
                i += 1
            fields[key] = " | ".join(vals)
        else:
            i += 1
    return fields


def extract_hkis(soup: BeautifulSoup, base: str) -> List[dict]:
    """Parse the official HKIS CPD listing table."""
    out: List[dict] = []
    table = None
    for cand in soup.find_all("table"):
        header = " ".join(th.get_text(" ", strip=True) for th in cand.find_all(["th", "td"])[:8])
        if re.search(r"(?i)event\s+name", header) and re.search(r"(?i)date\s+and\s+time", header):
            table = cand
            break
    if table is None:
        return out
    rows = table.find_all("tr")
    if not rows:
        return out
    headers = [_clean(th.get_text(" ", strip=True)) for th in rows[0].find_all(["th", "td"])]
    seen = set()
    for tr in rows[1:]:
        tds = tr.find_all("td")
        if len(tds) < 3:
            continue
        cols = [_clean(td.get_text(" ", strip=True)) for td in tds]
        rec = dict(zip(headers, cols)) if len(headers) == len(cols) else {}
        title = _clean(rec.get("Event Name") or "")
        if not title:
            # Prefer the event-name anchor, never a bare code.
            for a in tr.find_all("a", href=True):
                txt = _clean(a.get_text(" ", strip=True))
                if txt and not CODE_TITLE_RE.match(txt) and txt.lower() not in ("open", "closed", "full"):
                    title = txt
                    break
        if not title or CODE_TITLE_RE.match(title) or len(title) < 8:
            continue
        href = ""
        for a in tr.find_all("a", href=True):
            if DETAIL_URL_RE.search(a.get("href") or ""):
                href = a["href"]
                break
        url = urljoin(base, href) if href else base
        raw_dt = rec.get("Date and Time") or (cols[2] if len(cols) > 2 else "")
        date = _parse_date(raw_dt)
        if not date:
            continue
        trange = _parse_time(raw_dt)
        status = rec.get("Status") or (cols[-1] if cols else "")
        ev: Dict[str, Any] = {
            "title": title,
            "date": date,
            "url": url,
            "organizer": "HKIS",
            "division": rec.get("Division") or None,
        }
        if trange:
            ev["start_time"] = trange[0]
            ev["end_time"] = trange[1]
            ev["time"] = f"{trange[0]}-{trange[1]}"
        if STATUS_CLOSED_RE.search(status or ""):
            ev["registration_closed"] = True
            ev["registration_status_text"] = status
        key = (date, url)
        if key in seen:
            continue
        seen.add(key)
        out.append(ev)
    return out[:40]


def parse_hkis_detail(html: str) -> Dict[str, Any]:
    soup = BeautifulSoup(html or "", "html.parser")
    tables = soup.find_all("table")
    fields = parse_label_fields(tables[0].get_text("\n", strip=True) if tables else "")
    venue = _clean(fields.get("Venue"))
    mode = _mode_from_venue(venue)
    hours = _official_cpd_hours(fields.get("CPD Hour(s)"))
    date = _parse_date(fields.get("Event Date"))
    trange = _parse_time(fields.get("Event Time"))
    fee = fields.get("Fee")
    title = _clean(fields.get("Event Name"))
    out: Dict[str, Any] = {
        "title": title or None,
        "date": date,
        "venue": venue or None,
        "venueSource": "event_detail" if venue else None,
        "mode": mode,
        "modeText": venue if mode else None,
        "attendanceMode": venue if mode else None,
        "cpd_hours": hours,
        "division": _clean(fields.get("Division")) or _clean(fields.get("Organizer")) or None,
        "is_free": _fee_is_free(fee),
        "detail_ok": bool(fields),
        "registration_closing_date": _parse_date(fields.get("Registration Closing Date")),
    }
    if trange:
        out["start_time"] = trange[0]
        out["end_time"] = trange[1]
        out["time"] = f"{trange[0]}-{trange[1]}"
    return out


def apply_hkis_detail(event: Dict[str, Any], detail: Dict[str, Any]) -> Dict[str, Any]:
    if not event or not detail or not detail.get("detail_ok"):
        return event
    if detail.get("title") and not CODE_TITLE_RE.match(detail["title"]):
        event["title"] = detail["title"]
    if detail.get("date"):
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
    if detail.get("division") and not event.get("division"):
        event["division"] = detail["division"]
    if detail.get("is_free") is not None:
        event["is_free"] = detail["is_free"]
    return event


def enrich_hkis_events(
    events: List[dict],
    fetch_html: Callable[[str], str],
    *,
    sleep_s: float = 0.2,
) -> List[dict]:
    fetches = 0
    for ev in events or []:
        url = ev.get("url") or ""
        if not DETAIL_URL_RE.search(url):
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
        apply_hkis_detail(ev, parse_hkis_detail(html))
    return events


def is_generic_reservation_form(url: Optional[str]) -> bool:
    return bool(url and GENERIC_FORM_RE.search(url))

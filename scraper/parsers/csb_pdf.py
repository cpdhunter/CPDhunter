"""Extract date/time from official CSB and Labour seminar flyers.

Apply times only when the flyer topic and date match the same listing row.
Never use a time string as a title. Never invent values. GET only.
"""
from __future__ import annotations

import re
import time
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

# Event-specific CSB seminar flyers, not the shared Labour multi-talk leaflet.
CSB_SEMINAR_PDF_RE = re.compile(
    r"(?i)csb\.gov\.hk/.+/oshcs/events/files/.+\.pdf$"
)
LABOUR_FLYER_RE = re.compile(
    r"(?i)labour\.gov\.hk/.+/Public_Talk_Flyer(?:_EN|_TC)?\.pdf$"
)

_TIME_LINE_RE = re.compile(
    r"(?i)(?:時間|time)\s*[:：]?\s*(?:[^\n]*?)?(\d{1,2}\s*:\s*\d{2}\s*(?:a\.?m\.?|p\.?m\.?)?\s*(?:to|[-–—]|至)\s*\d{1,2}(?:\s*:\s*\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)?)",
)
_BARE_TIME_RE = re.compile(
    r"(?i)(\d{1,2}\s*:\s*\d{2}\s*(?:a\.?m\.?|p\.?m\.?)\s*(?:to|[-–—]|至)\s*\d{1,2}(?:\s*:\s*\d{2})?\s*(?:a\.?m\.?|p\.?m\.?))"
)


def _pdf_text(data: bytes) -> str:
    if not data or not data.startswith(b"%PDF"):
        return ""
    try:
        from pypdf import PdfReader
        import io
        reader = PdfReader(io.BytesIO(data))
        parts = []
        for page in reader.pages:
            parts.append(page.extract_text() or "")
        return "\n".join(parts)
    except Exception:
        return ""


def _norm_time_phrase(raw: str) -> str:
    t = re.sub(r"\s+", " ", raw or "").strip()
    t = re.sub(r"(?i)\s+to\s+|\s+至\s+", " - ", t)
    t = t.replace("：", ":")
    return t


def _parse_clock(raw: Optional[str]):
    from fetch import parse_time_range  # type: ignore

    if not raw:
        return None
    return parse_time_range(_norm_time_phrase(raw))


def _parse_date(raw: Optional[str]):
    from fetch import parse_date  # type: ignore

    return parse_date(raw) if raw else None


def _clean(text: Optional[str]) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()


def _norm_words(text: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", (text or "").lower()).strip()


def _title_matches(event_title: str, topic: str) -> bool:
    a, b = _norm_words(event_title), _norm_words(topic)
    if not a or not b:
        return False
    if a in b or b in a:
        return True
    # English content words of length >= 4
    aw = {w for w in a.split() if len(w) >= 4 and w not in {"talk", "seminar", "workshop", "online", "open"}}
    bw = {w for w in b.split() if len(w) >= 4 and w not in {"talk", "seminar", "workshop", "online", "open"}}
    if aw and bw and (aw <= bw or bw <= aw or len(aw & bw) >= max(2, min(len(aw), len(bw)) // 2)):
        return True
    # Chinese overlap
    ac = re.sub(r"[^\u4e00-\u9fff]", "", event_title or "")
    bc = re.sub(r"[^\u4e00-\u9fff]", "", topic or "")
    if len(ac) >= 4 and len(bc) >= 4 and (ac in bc or bc in ac):
        return True
    return False


def parse_csb_seminar_pdf(text: str) -> Dict[str, Any]:
    """Parse a single-seminar CSB official flyer."""
    blob = text or ""
    topic = ""
    m = re.search(
        r"(?is)題目\s*topic\s*[:：]\s*(.+?)(?:\n\s*日期|\n\s*date\s*[:：])",
        blob,
    )
    if m:
        topic = _clean(m.group(1))
    date_s = None
    dm = re.search(r"(?i)(?:日期|date)\s*[:：]\s*([^\n]+)", blob)
    if dm:
        date_s = _parse_date(dm.group(1))
    time_m = _TIME_LINE_RE.search(blob) or _BARE_TIME_RE.search(blob)
    trange = _parse_clock(time_m.group(1) if time_m else None)
    venue = None
    vm = re.search(
        r"(?is)(?:地點|venue)\s*[:：]\s*(.+?)(?:\n\s*內容|\n\s*content\s*[:：]|\n\s*語言|\n\s*language\s*[:：])",
        blob,
    )
    if vm:
        venue = _clean(vm.group(1))
        # Prefer the English venue line when both are present.
        lines = [ln.strip() for ln in vm.group(1).splitlines() if ln.strip()]
        eng = [ln for ln in lines if re.search(r"[A-Za-z]{3,}", ln)]
        if eng:
            venue = _clean(" ".join(eng))
    out: Dict[str, Any] = {"topic": topic or None, "date": date_s, "venue": venue or None}
    if trange:
        out["start_time"], out["end_time"] = trange
        out["time"] = f"{trange[0]}-{trange[1]}"
    return out


def parse_labour_public_talk_flyer(text: str) -> List[Dict[str, Any]]:
    """Parse all talks in the official Labour public-talk flyer."""
    blob = text or ""
    # Split on Topic: headings so neighbouring talks cannot share a time.
    chunks = re.split(r"(?i)(?=Topic\s*:)", blob)
    talks: List[Dict[str, Any]] = []
    seen = set()
    for chunk in chunks:
        if not re.search(r"(?i)^Topic\s*:", chunk.strip()):
            continue
        tm = re.search(r"(?is)Topic\s*:\s*(.+?)(?:\n\s*Content\s*:|\n\s*Date\s*:)", chunk)
        topic = _clean(tm.group(1) if tm else "")
        dm = re.search(r"(?i)Date\s*:\s*([^\n]+)", chunk)
        date_s = _parse_date(dm.group(1) if dm else None)
        time_m = re.search(r"(?i)Time\s*:\s*([^\n]+)", chunk)
        trange = _parse_clock(time_m.group(1) if time_m else None)
        if not topic or not date_s or not trange:
            continue
        key = (date_s, topic.lower(), trange)
        if key in seen:
            continue
        seen.add(key)
        talks.append({
            "topic": topic,
            "date": date_s,
            "start_time": trange[0],
            "end_time": trange[1],
            "time": f"{trange[0]}-{trange[1]}",
        })
    return talks


def _apply_times(event: Dict[str, Any], parsed: Dict[str, Any]) -> None:
    if parsed.get("start_time") and parsed.get("end_time"):
        if not (event.get("start_time") and event.get("end_time")):
            event["start_time"] = parsed["start_time"]
            event["end_time"] = parsed["end_time"]
            event["time"] = parsed.get("time")
    if parsed.get("venue") and not event.get("venue"):
        event["venue"] = parsed["venue"]
        # Event-specific official flyer is detail evidence (not listing/footer).
        event["venueSource"] = "event_detail"


def enrich_csb_official_pdfs(
    events: List[dict],
    fetch_bytes: Callable[[str], bytes],
    *,
    sleep_s: float = 0.2,
    max_fetches: int = 20,
) -> List[dict]:
    """Attach times from official flyers already linked on CSB/Labour rows."""
    cache: Dict[str, Any] = {}
    fetches = 0
    for ev in events or []:
        url = (ev.get("url") or "").strip()
        if not url.startswith("http"):
            continue
        path = urlparse(url).path.lower()
        if not path.endswith(".pdf"):
            continue
        is_csb = bool(CSB_SEMINAR_PDF_RE.search(url))
        is_labour = bool(LABOUR_FLYER_RE.search(url))
        if not is_csb and not is_labour:
            continue
        if ev.get("start_time") and ev.get("end_time"):
            continue
        if url not in cache:
            if fetches >= max_fetches:
                break
            try:
                data = fetch_bytes(url)
            except Exception:
                cache[url] = None
                continue
            fetches += 1
            if sleep_s:
                time.sleep(sleep_s)
            text = _pdf_text(data)
            cache[url] = text or None
        text = cache.get(url)
        if not text:
            continue
        ev_date = str(ev.get("date") or "")[:10]
        ev_title = ev.get("title") or ev.get("name") or ""
        if is_csb:
            parsed = parse_csb_seminar_pdf(text)
            if parsed.get("date") != ev_date:
                continue
            if parsed.get("topic") and not _title_matches(ev_title, parsed["topic"]):
                continue
            if not parsed.get("start_time"):
                continue
            _apply_times(ev, parsed)
        else:
            talks = parse_labour_public_talk_flyer(text)
            matches = [
                t for t in talks
                if t.get("date") == ev_date and _title_matches(ev_title, t.get("topic") or "")
            ]
            # Require a unique title+date match so a neighbouring talk is never used.
            if len(matches) != 1:
                continue
            _apply_times(ev, matches[0])
    return events

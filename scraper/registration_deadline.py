"""Authoritative event-specific registration deadline evaluation.

Rules:
- Explicit CLOSED wording remains strongest.
- Official event-specific registration deadline + now (Asia/Hong_Kong) >
  deadline => CLOSED with status_reason=deadline_passed, even if the event
  date is still future/today.
- Date-only deadlines remain open through 23:59:59 that Hong Kong calendar day.
- Never treat award/submission/nomination/payment/certificate/CPD-log/
  neighbouring deadlines as registration deadlines.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Dict, List, Optional, Tuple

HKT = dt.timezone(dt.timedelta(hours=8))

STATUS_REASON_DEADLINE_PASSED = "deadline_passed"

_MONTHS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}

# Context that means the nearby date is NOT an event registration deadline.
_NON_REG_DEADLINE_CTX = re.compile(
    r"(?i)\b(?:"
    r"submission\s+deadline|nomination\s+deadline|award\s+deadline|"
    r"application\s+deadline\s+for\s+(?:the\s+)?(?:award|competition|challenge)|"
    r"payment\s+deadline|fee\s+deadline|certificate\s+(?:collection|deadline)|"
    r"cpd\s+log\s+deadline|flyer\s+(?:publication|updated)|page\s+updated|"
    r"registration\s+deadline\s*:\s*\d{1,2}\s+[A-Za-z]+\s+\d{4}\s*\]|"  # HKGBC [Registration Deadline: …] pseudo rows
    r"hkaee|capitaland\s+sustainability|challenge\s+registration\s+deadline"
    r")\b"
)

# Positive registration-deadline cues (same-event registration only).
_REG_DEADLINE_LABEL = re.compile(
    r"(?i)(?:"
    r"(?:the\s+)?deadline\s+for\s+registration\s+is|"
    r"registration\s+(?:deadline|closing(?:\s+date)?|closes?(?:\s+on)?)|"
    r"application\s+deadline|"
    r"enrol+ment\s+deadline|"
    r"enrollment\s+deadline|"
    r"報名截止(?:日期|日|時間)?|"
    r"截止報名(?:日期|日|時間)?"
    r")"
    r"\s*[:：]?\s*"
)

_DATE_ONLY = re.compile(
    r"(?:"
    r"(?P<ymd>\d{4}-\d{2}-\d{2})"
    r"|(?P<dmy>\d{1,2}\s+[A-Za-z]+\s+\d{4})"
    r"|(?P<mdy>[A-Za-z]+\s+\d{1,2},?\s+\d{4})"
    r"|(?P<zh>\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)"
    r"|(?P<dmy_slash>\d{1,2}[./]\d{1,2}[./]\d{4})"
    r")"
)

_TIME_PART = re.compile(
    r"(?P<h>\d{1,2})(?::(?P<m>\d{2}))?(?::(?P<s>\d{2}))?\s*(?P<ampm>[ap]\.?m\.?)?",
    re.I,
)

_TZ_PART = re.compile(
    r"(?P<tz>HKT|Hong\s*Kong|UTC(?P<utc_off>[+-]\d{2}(?::?\d{2})?)|[+-]\d{2}:?\d{2})",
    re.I,
)

_ISO_FULL = re.compile(
    r"^(?P<date>\d{4}-\d{2}-\d{2})[T\s]"
    r"(?P<h>\d{2}):(?P<m>\d{2})(?::(?P<s>\d{2}))?"
    r"(?P<off>Z|[+-]\d{2}:?\d{2})?$"
)


def now_hkt(now: Optional[dt.datetime] = None) -> dt.datetime:
    if now is None:
        return dt.datetime.now(HKT)
    if now.tzinfo is None:
        return now.replace(tzinfo=HKT)
    return now.astimezone(HKT)


def _parse_month_token(tok: str) -> Optional[int]:
    return _MONTHS.get((tok or "").lower()[:3]) or _MONTHS.get((tok or "").lower())


def _date_from_match(m: re.Match) -> Optional[dt.date]:
    if m.groupdict().get("ymd"):
        y, mo, d = m.group("ymd").split("-")
        try:
            return dt.date(int(y), int(mo), int(d))
        except ValueError:
            return None
    if m.groupdict().get("dmy"):
        parts = m.group("dmy").split()
        day, mon, year = int(parts[0]), _parse_month_token(parts[1]), int(parts[2])
        if not mon:
            return None
        try:
            return dt.date(year, mon, day)
        except ValueError:
            return None
    if m.groupdict().get("mdy"):
        raw = m.group("mdy").replace(",", " ")
        parts = raw.split()
        mon, day, year = _parse_month_token(parts[0]), int(parts[1]), int(parts[2])
        if not mon:
            return None
        try:
            return dt.date(year, mon, day)
        except ValueError:
            return None
    if m.groupdict().get("zh"):
        zm = re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", m.group("zh"))
        if not zm:
            return None
        try:
            return dt.date(int(zm.group(1)), int(zm.group(2)), int(zm.group(3)))
        except ValueError:
            return None
    if m.groupdict().get("dmy_slash"):
        a, b, y = re.split(r"[./]", m.group("dmy_slash"))
        d, mo = int(a), int(b)
        try:
            return dt.date(int(y), mo, d)
        except ValueError:
            return None
    return None


def _parse_offset(raw: Optional[str]) -> dt.tzinfo:
    if not raw:
        return HKT
    s = raw.strip()
    if s.upper() in ("HKT", "HONG KONG", "HONGKONG"):
        return HKT
    if s.upper() == "Z":
        return dt.timezone.utc
    m = re.match(r"UTC([+-]\d{2}(?::?\d{2})?)", s, re.I)
    if m:
        s = m.group(1)
    m = re.match(r"([+-])(\d{2}):?(\d{2})?", s)
    if not m:
        return HKT
    sign = 1 if m.group(1) == "+" else -1
    hours = int(m.group(2))
    mins = int(m.group(3) or 0)
    return dt.timezone(sign * dt.timedelta(hours=hours, minutes=mins))


def end_of_hkt_day(day: dt.date) -> dt.datetime:
    return dt.datetime(day.year, day.month, day.day, 23, 59, 59, tzinfo=HKT)


def parse_deadline_value(raw: Optional[str], *, default_tz: dt.tzinfo = HKT) -> Optional[dt.datetime]:
    """Parse an official registration deadline into an aware datetime.

    Date-only values become 23:59:59 in Asia/Hong_Kong (or default_tz when that
    is HKT). Explicit offsets are respected. Naive clock times use default_tz.
    """
    if raw is None:
        return None
    text = re.sub(r"\s+", " ", str(raw)).strip()
    if not text:
        return None

    # Already-normalized ISO with offset / Z.
    iso = _ISO_FULL.match(text.replace(" ", "T", 1) if " " in text and "T" not in text else text)
    if iso and (iso.group("off") or "T" in text or re.search(r"\dT\d", text)):
        day = dt.date.fromisoformat(iso.group("date"))
        h = int(iso.group("h"))
        mi = int(iso.group("m"))
        s = int(iso.group("s") or 0)
        tz = _parse_offset(iso.group("off")) if iso.group("off") else default_tz
        return dt.datetime(day.year, day.month, day.day, h, mi, s, tzinfo=tz)

    # YYYY-MM-DD alone
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return end_of_hkt_day(dt.date.fromisoformat(text))

    # Strip trailing timezone token for separate handling.
    tzinfo = default_tz
    tz_m = _TZ_PART.search(text)
    rest = text
    if tz_m:
        tzinfo = _parse_offset(tz_m.group("tz"))
        rest = (text[: tz_m.start()] + " " + text[tz_m.end() :]).strip()

    dm = _DATE_ONLY.search(rest)
    if not dm:
        return None
    day = _date_from_match(dm)
    if not day:
        return None

    after = rest[dm.end() :].strip(" ,;-–—")
    h = mi = s = None
    ampm = ""
    if after:
        tm = re.match(
            r"(?:at|by|before)?\s*"
            r"(\d{1,2})(?::(\d{2}))?(?::(\d{2}))?\s*([ap]\.?m\.?)?",
            after,
            re.I,
        )
        if tm:
            h = int(tm.group(1))
            mi = int(tm.group(2) or 0)
            s = int(tm.group(3) or 0)
            ampm = (tm.group(4) or "").lower().replace(".", "")

    if h is None:
        # Date-only → end of that Hong Kong calendar day.
        return end_of_hkt_day(day)

    if ampm.startswith("p") and h < 12:
        h += 12
    if ampm.startswith("a") and h == 12:
        h = 0
    try:
        return dt.datetime(day.year, day.month, day.day, h, mi, s, tzinfo=tzinfo)
    except ValueError:
        return None


def deadline_to_iso(value: dt.datetime) -> str:
    aware = value if value.tzinfo else value.replace(tzinfo=HKT)
    return aware.isoformat(timespec="seconds")


def _context_rejected(window: str) -> bool:
    return bool(_NON_REG_DEADLINE_CTX.search(window or ""))


def extract_registration_deadline_text(text: Optional[str]) -> Optional[str]:
    """Return the raw official registration-deadline phrase value, or None.

    Rejects award/submission/nomination/payment/certificate contexts and
    HKGBC-style bracketed listing deadlines that are not event registration.
    """
    if not text:
        return None
    # Work on a plain string; callers may pass HTML — strip tags lightly.
    plain = re.sub(r"<[^>]+>", " ", text)
    plain = re.sub(r"\s+", " ", plain)

    for m in _REG_DEADLINE_LABEL.finditer(plain):
        start = max(0, m.start() - 80)
        end = min(len(plain), m.end() + 80)
        window = plain[start:end]
        # HKGBC pseudo-event titles: "[Registration Deadline: 31 Jan 2027]"
        if re.search(r"\[\s*registration\s+deadline", window, re.I):
            continue
        if _context_rejected(window):
            continue
        # Payment deadline unless explicitly registration-linked.
        if re.search(r"(?i)payment\s+deadline", window) and not re.search(
            r"(?i)registration|enrol|enroll|報名", window
        ):
            continue
        after = plain[m.end() : m.end() + 80]
        dm = _DATE_ONLY.search(after)
        if not dm:
            continue
        # Capture date + optional time/tz that immediately follow.
        chunk = after[: dm.end()]
        trailing = after[dm.end() : dm.end() + 40]
        tm = re.match(
            r"\s*(?:at|by|before)?\s*\d{1,2}(?::\d{2})?(?::\d{2})?\s*(?:[ap]\.?m\.?)?"
            r"(?:\s*(?:HKT|Hong\s*Kong|UTC[+-]\d{2}(?::?\d{2})?|[+-]\d{2}:?\d{2}))?",
            trailing,
            re.I,
        )
        if tm:
            chunk = chunk + trailing[: tm.end()]
        else:
            tz_only = re.match(
                r"\s*(?:HKT|Hong\s*Kong|UTC[+-]\d{2}(?::?\d{2})?|[+-]\d{2}:?\d{2})",
                trailing,
                re.I,
            )
            if tz_only:
                chunk = chunk + trailing[: tz_only.end()]
        return chunk.strip(" .;,:")
    return None


def extract_registration_deadline(text: Optional[str]) -> Optional[dt.datetime]:
    raw = extract_registration_deadline_text(text)
    return parse_deadline_value(raw) if raw else None


def coerce_event_deadline(event: Dict[str, Any]) -> Optional[dt.datetime]:
    """Resolve a stored deadline from registration.deadline or legacy fields."""
    if not isinstance(event, dict):
        return None
    reg = event.get("registration") if isinstance(event.get("registration"), dict) else {}
    for key in ("deadline",):
        if reg.get(key):
            parsed = parse_deadline_value(str(reg.get(key)))
            if parsed:
                return parsed
    # Legacy top-level fields from HKIS / OSHC / CIPHE parsers.
    for key in ("registration_closing_date", "registration_deadline"):
        if event.get(key):
            parsed = parse_deadline_value(str(event.get(key)))
            if parsed:
                return parsed
    return None


def registration_deadline_passed(
    event: Dict[str, Any],
    now: Optional[dt.datetime] = None,
) -> bool:
    deadline = coerce_event_deadline(event)
    if not deadline:
        return False
    return now_hkt(now) > deadline.astimezone(HKT)


def apply_registration_deadline_status(
    event: Dict[str, Any],
    now: Optional[dt.datetime] = None,
    *,
    extracted_deadline: Optional[dt.datetime] = None,
) -> Dict[str, Any]:
    """Normalize registration.deadline and stamp CLOSED when past.

    Explicit CLOSED status is preserved. A newly discovered deadline is stored
    even when still open. Mutates event in place and returns it.
    """
    if not isinstance(event, dict):
        return event

    reg = event.get("registration") if isinstance(event.get("registration"), dict) else {}
    reg = dict(reg)

    if extracted_deadline is not None:
        deadline = extracted_deadline
    elif reg.get("deadline"):
        deadline = parse_deadline_value(str(reg["deadline"]))
    else:
        deadline = coerce_event_deadline(event)

    if deadline is not None:
        reg["deadline"] = deadline_to_iso(deadline)

    was_closed = (reg.get("status") or "").upper() == "CLOSED"
    if deadline is not None and now_hkt(now) > deadline.astimezone(HKT):
        if not was_closed:
            reg["status"] = "CLOSED"
            reg["status_reason"] = STATUS_REASON_DEADLINE_PASSED
            if not reg.get("confidence") or reg.get("confidence") == "LOW":
                reg["confidence"] = "HIGH"
            if not reg.get("discoveryMethod"):
                reg["discoveryMethod"] = "registration_deadline"
            if not reg.get("sourceUrlClass"):
                reg["sourceUrlClass"] = reg.get("sourceUrlClass") or "EVENT_DETAIL"
        elif not reg.get("status_reason"):
            # Already CLOSED (explicit wording / listing) and deadline also past.
            reg["status_reason"] = STATUS_REASON_DEADLINE_PASSED

    event["registration"] = reg
    return event


def apply_registration_deadlines(
    events: List[dict],
    now: Optional[dt.datetime] = None,
) -> Dict[str, int]:
    """Apply deadline evaluation to every event. Safe for stale retention."""
    stats = {"scanned": 0, "with_deadline": 0, "closed_by_deadline": 0}
    for ev in events or []:
        if not isinstance(ev, dict):
            continue
        stats["scanned"] += 1
        before = (ev.get("registration") or {}).get("status") if isinstance(ev.get("registration"), dict) else None
        apply_registration_deadline_status(ev, now=now)
        reg = ev.get("registration") if isinstance(ev.get("registration"), dict) else {}
        if reg.get("deadline"):
            stats["with_deadline"] += 1
        if (
            reg.get("status") == "CLOSED"
            and reg.get("status_reason") == STATUS_REASON_DEADLINE_PASSED
            and before != "CLOSED"
        ):
            stats["closed_by_deadline"] += 1
        elif (
            reg.get("status") == "CLOSED"
            and reg.get("status_reason") == STATUS_REASON_DEADLINE_PASSED
        ):
            # Count retained/already-closed-by-deadline too for diagnostics.
            pass
    # Recount closed-by-deadline including already stamped.
    stats["closed_by_deadline"] = sum(
        1
        for ev in (events or [])
        if isinstance(ev, dict)
        and isinstance(ev.get("registration"), dict)
        and ev["registration"].get("status") == "CLOSED"
        and ev["registration"].get("status_reason") == STATUS_REASON_DEADLINE_PASSED
    )
    return stats


def catalogue_eligible_deadline_guard(
    event: Dict[str, Any],
    now: Optional[dt.datetime] = None,
) -> Tuple[bool, Optional[str]]:
    """HARD guard: passed deadline must never remain catalogue-eligible.

    Returns (ok, error). ok=False means the event must be excluded.
    """
    if registration_deadline_passed(event, now=now):
        return False, "registration.deadline is past; event must be CLOSED / excluded"
    return True, None


def assert_no_passed_deadline_visible(
    events: List[dict],
    now: Optional[dt.datetime] = None,
    *,
    eligible_pred=None,
) -> None:
    """Raise AssertionError if any catalogue-eligible event has a past deadline."""
    for ev in events or []:
        if not isinstance(ev, dict):
            continue
        if eligible_pred is not None and not eligible_pred(ev):
            continue
        ok, err = catalogue_eligible_deadline_guard(ev, now=now)
        if not ok:
            raise AssertionError(
                f"HARD ERROR: catalogue-eligible event {ev.get('id')} has passed deadline: {err}"
            )

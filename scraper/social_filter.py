"""Classify social / sport / networking / recreational-only events.

Used by clean() and stale-row retention so social titles that appear only
after HKIE detail enrichment cannot re-enter the catalogue.

Do not treat a technical subject that merely contains words such as
"sports" or "transport" as a social event.
Do not auto-reject merely because "Christmas" appears — require social /
recreational substance, or a craft workshop with no professional CPD content.
"""
from __future__ import annotations

import re
from typing import Optional

SOCIAL_ONLY = "SOCIAL_ONLY"
SPORT_ONLY = "SPORT_ONLY"
NETWORKING_ONLY = "NETWORKING_ONLY"
RECREATIONAL_ONLY = "RECREATIONAL_ONLY"
MIXED_TECHNICAL_SOCIAL = "MIXED_TECHNICAL_SOCIAL"
TECHNICAL_CPD = "TECHNICAL_CPD"
PROFESSIONAL_DEVELOPMENT = "PROFESSIONAL_DEVELOPMENT"

REJECT_CLASSES = frozenset({
    SOCIAL_ONLY,
    SPORT_ONLY,
    NETWORKING_ONLY,
    RECREATIONAL_ONLY,
})

# Technical / professional substance — keeps mixed conference+reception events.
_TECHNICAL_RE = re.compile(
    r"(?i)\b(?:technical\s+(?:seminar|visit|talk|webinar|briefing|workshop)|"
    r"seminar|conference|symposium|congress|webinar|workshop|"
    r"lecture|briefing|forum|training\s+course|cpd\b|"
    r"site\s+visit|technical\s+visit)\b|"
    r"研討會|技術講座|技術研討|技術參觀|工作坊|會議"
)

# Stronger than bare "workshop" — used when recreational craft wording is present.
_STRONG_TECHNICAL_RE = re.compile(
    r"(?i)\b(?:technical\s+(?:seminar|visit|talk|webinar|briefing|workshop)|"
    r"seminar|conference|symposium|congress|webinar|"
    r"lecture|briefing|forum|training\s+course|cpd\b|"
    r"site\s+visit|technical\s+visit|"
    r"professional\s+development|engineering\s+workshop)\b|"
    r"研討會|技術講座|技術研討|技術參觀|會議"
)

# Explicit technical subjects that mention sport / social as a topic, not an activity.
_TECHNICAL_SUBJECT_RE = re.compile(
    r"(?i)safety\s+in\s+sports?(?:\s+facility)?(?:\s+design)?|"
    r"sports?\s+facility\s+design|"
    r"sport(?:s)?\s+(?:science|engineering|architecture|medicine)|"
    r"third[\s-]party|"
    r"party\s+wall"
)

_SPORT_RE = re.compile(
    r"(?i)(?:\bbadminton\b|\btable\s+tennis\b|\bbouldering\b|"
    r"\bgolf\s+tournament\b|\bgolf\s+day\b|"
    r"\bsports?\s+competition\b|\bsports?\s+day\b|\btournament\s*&\s*fun\s+day\b|"
    r"\bfun\s+day\b|羽毛球|乒乓球|抱石|同樂日|運動會|高爾夫球公開賽)"
)

_SOCIAL_RE = re.compile(
    r"(?i)(?:christmas\s+party|new\s+year(?:'s)?\s+party|"
    r"cantopop|\bsocial\s+gathering\b|\bfamily\s+day\b|"
    r"\bboard\s+games?\b|\bdinner\s+gathering\b|"
    r"\bboard\s+game\s*&\s*dinner\b|"
    r"festive\s+evening\s+of\s+board\s+games|"
    r"聖誕派對|聯歡晚会|聯歡晚會|聯歡)"
)

_NETWORK_RE = re.compile(
    r"(?i)(?:annual\s+reception|annual\s+dinner|cocktail\s+reception|"
    r"gala\s+dinner|farewell\s+dinner|"
    r"prize\s+presentation(?:\s+ceremony)?|"
    r"new\s+members['’]?\s+reception|"
    r"周年晚宴|周年酒會|(?<!開)酒會)"
)

# Craft / hobby workshops with no engineering CPD substance.
_RECREATIONAL_RE = re.compile(
    r"(?i)(?:handcrafted\s+christmas\s+tree|"
    r"christmas\s+tree\s+workshop|"
    r"floral\s+(?:arrangement|workshop)|"
    r"cookery\s+(?:class|workshop)|"
    r"\bcraft\s+workshop\b|"
    r"diy\s+workshop|"
    r"手作聖誕樹|花藝工作坊)"
)


_CERT_BOILERPLATE_RE = re.compile(
    r"(?i)cpd\s+(?:attendance\s+)?certificate|"
    r"attendance\s+certificate|"
    r"\b\d+(?:\.\d+)?-?hour(?:s)?\s+credit\b|"
    r"cpd\s+attendance\s+certificate"
)


def _strip_certificate_boilerplate(text: str) -> str:
    return _CERT_BOILERPLATE_RE.sub(" ", text or "")


def classify_non_cpd_event(title: str, description: str = "") -> Optional[str]:
    """Return a social-class label, or None if this is not a social/sport event."""
    text = (title or "").strip()
    if not text:
        return None
    if _TECHNICAL_SUBJECT_RE.search(text):
        return TECHNICAL_CPD

    blob = f"{text} {description or ''}"

    # Recreational craft activities: bare "workshop" / a CPD attendance
    # certificate line is not enough to keep them as professional MIXED.
    if _RECREATIONAL_RE.search(text) or _RECREATIONAL_RE.search(blob):
        substance = _strip_certificate_boilerplate(blob)
        if _STRONG_TECHNICAL_RE.search(substance):
            return MIXED_TECHNICAL_SOCIAL
        return RECREATIONAL_ONLY

    sport = bool(_SPORT_RE.search(text))
    social = bool(_SOCIAL_RE.search(text) or _SOCIAL_RE.search(blob))
    network = bool(_NETWORK_RE.search(text))
    if not (sport or social or network):
        return None

    # Conference / seminar + reception is mixed professional content — keep.
    if _TECHNICAL_RE.search(text):
        return MIXED_TECHNICAL_SOCIAL

    if _TECHNICAL_RE.search(blob) and (network or social):
        return MIXED_TECHNICAL_SOCIAL

    if sport:
        return SPORT_ONLY
    if social:
        return SOCIAL_ONLY
    return NETWORKING_ONLY


def reject_social_reason(title: str, description: str = "") -> Optional[str]:
    """Return a reject class when the event should be excluded, else None."""
    cls = classify_non_cpd_event(title, description)
    if cls in REJECT_CLASSES:
        return cls
    return None

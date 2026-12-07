"""
CPD Hunter - daily CPD collector v2.1
- Source-family parsers (HKIE, CIC, ICE, HKGBC, CSB/Labour, OSHC, CIPHE, HKICM, TQM)
- Better date parsing for common formats
- Status: OK_WITH_EVENTS / VERIFIED_EMPTY / EMPTY_UNVERIFIED / FAIL
- Per-source diagnostics + source_health.json
- Auto GitHub Issue after 3 consecutive FAIL/EMPTY_UNVERIFIED
- Cloudflare AI only for ambiguous classification
- Playwright for JS/SSL cases
"""
import json, os, re, sys, time, hashlib, datetime as dt, copy
from urllib.parse import urljoin, urlparse
import urllib.robotparser

import requests
from bs4 import BeautifulSoup

from event_mode import attach_mode
from title_quality import (
    clamp_title,
    is_date_only_title,
    is_filter_or_badge_title,
    is_good_title,
    is_time_only_title,
    strip_hkgbc_badges,
    strip_cic_type_prefix,
    strip_page_chrome,
    title_quality_reason,
    CIC_EVENT_TYPE_LABELS,
)
from social_filter import reject_social_reason
from parsers.hkgbc_detail import reject_hkgbc_pseudo_event

try:
    from playwright.sync_api import sync_playwright
    PLAYWRIGHT_OK = True
except ImportError:
    PLAYWRIGHT_OK = False

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "events.json")
SOURCES = os.path.join(ROOT, "sources.json")
MANUAL = os.path.join(ROOT, "manual.json")
HEALTH = os.path.join(ROOT, "source_health.json")

BOT = "CPDHunterBot"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36 (compatible; CPDHunterBot/2.2; free CPD calendar)",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-GB,en;q=0.9,zh-HK;q=0.8",
}
HKT = dt.timezone(dt.timedelta(hours=8))
TODAY = dt.datetime.now(HKT).date()
KEEP_DAYS_AHEAD = 180
KEEP_DAYS_PAST = 31

TYPES = ["Technical", "GPM", "H&S"]
DISCS = ["Aircraft", "Biomedical", "Building", "Building Services", "Chemical", "Civil",
         "Control, Automation & Instrumentation", "Electrical", "Electronics", "Energy",
         "Environmental", "Fire", "Gas", "Geotechnical", "Information", "Logistics & Transportation",
         "Manufacturing, Industrial & Systems", "Marine & Naval Architecture", "Materials",
         "Mechanical", "Nuclear", "Structural", "General"]

HS_KW = re.compile(r"safety|health|hazard|accident|risk assessment|confined space|lifting|crane|scaffold|work at height|heat stress|職安|安全|健康|意外|吊運|棚架|高空工作", re.I)
GPM_KW = re.compile(r"contract|NEC|management|law|legal|ethics|integrity|leadership|communication|dispute|arbitration|procurement|合約|管理|法律|道德|誠信|溝通|仲裁|採購", re.I)

MONTHS = {"jan":1,"feb":2,"mar":3,"apr":4,"may":5,"jun":6,"jul":7,"aug":8,"sep":9,"oct":10,"nov":11,"dec":12,
          "january":1,"february":2,"march":3,"april":4,"june":6,"july":7,"august":8,"september":9,"october":10,"november":11,"december":12}

_robots = {}
CF_ACCOUNT = os.getenv("CLOUDFLARE_ACCOUNT_ID")
CF_TOKEN = os.getenv("CLOUDFLARE_AI_TOKEN")
CF_API = f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT}/ai/run/@cf/meta/llama-3.1-8b-instruct-fast" if CF_ACCOUNT else None

class StepError(Exception):
    pass

def log(*a):
    print(*a, file=sys.stderr, flush=True)

def allowed(url):
    # tqm.com.hk allows Googlebot but Disallow: / for other agents.
    # A narrow exception covers only the approved upcoming listing and
    # official /course/ detail pages (user-authorized CPD source).
    try:
        from parsers.tqm import _is_tqm_public_source_url
        if _is_tqm_public_source_url(url):
            return True
    except Exception:
        pass
    p = urlparse(url)
    base = f"{p.scheme}://{p.netloc}"
    if base not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        try:
            r = requests.get(base + "/robots.txt", headers=HEADERS, timeout=15)
            rp.parse(r.text.splitlines() if r.status_code == 200 else [])
        except Exception:
            rp.parse([])
        _robots[base] = rp
    return _robots[base].can_fetch(BOT, url)

def _usable_html_response(status_code, text):
    """Accept rare non-200 responses that still carry a full HTML document.
    GitHub Actions IPs sometimes receive HTTP 202 from tqm.com.hk / CloudFront
    with the complete course page in the body.
    """
    if status_code not in (202,) or not isinstance(text, str) or len(text) < 4000:
        return False
    low = text.lower()
    return "<html" in low or "<!doctype html" in low

def fetch_html(url, use_playwright=False, session=None):
    if not allowed(url):
        raise StepError("robots.txt 唔准讀取")
    if use_playwright and PLAYWRIGHT_OK:
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page()
                page.set_extra_http_headers(HEADERS)
                page.goto(url, timeout=50000, wait_until="domcontentloaded")
                page.wait_for_timeout(3000)
                html = page.content()
                browser.close()
                return html
        except Exception as ex:
            raise StepError(f"Playwright 失敗：{type(ex).__name__}")
    last = None
    http = session or requests
    for attempt in range(2):
        try:
            r = http.get(url, headers=HEADERS, timeout=40, verify=True)
        except requests.exceptions.SSLError:
            raise StepError("讀取網頁失敗：SSL 憑證問題")
        except requests.exceptions.Timeout:
            last = "讀取網頁失敗：逾時"; time.sleep(5); continue
        except Exception as ex:
            last = f"讀取網頁失敗：{type(ex).__name__}"; time.sleep(5); continue
        if r.status_code == 200 or _usable_html_response(r.status_code, r.text):
            r.encoding = r.apparent_encoding or r.encoding
            return r.text
        last = f"讀取網頁失敗：HTTP {r.status_code}" + ("（網站封鎖咗雲端伺服器）" if r.status_code in (401,403,429) else "")
        if r.status_code in (401,403,404): break
        time.sleep(5)
    raise StepError(last or "讀取網頁失敗")

def fetch_bytes(url, session=None):
    """GET public bytes (official flyers). Never login or submit."""
    if not allowed(url):
        raise StepError("robots.txt 唔准讀取")
    http = session or requests
    r = http.get(url, headers=HEADERS, timeout=40, verify=True)
    if r.status_code != 200:
        raise StepError(f"讀取檔案失敗：HTTP {r.status_code}")
    return r.content

def parse_date(s):
    if not s: return None
    s = str(s).strip()
    # Official CSB listing typo: "7 December2026"
    s = re.sub(r"([A-Za-z])(\d{4})\b", r"\1 \2", s)
    m = re.search(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})", s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try: return dt.date(y, mo, d).isoformat()
        except: pass
    m = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
    if m:
        try: return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except: pass
    # "4 & 7-11 December 2026" / "28 & 29 December 2026" → first day
    m = re.search(r"(\d{1,2})\s*&\s*\d{1,2}(?:[-\u2013]\d{1,2})?\s+([A-Za-z]+)\s+(\d{4})", s)
    if m:
        day, mon, year = int(m.group(1)), m.group(2).lower()[:3], int(m.group(3))
        if mon in MONTHS:
            try: return dt.date(year, MONTHS[mon], day).isoformat()
            except: pass
    m = re.search(r"(\d{1,2})(?:[-\u2013]\d{1,2})?\s+([A-Za-z]+)\s+(\d{4})", s)
    if m:
        day, mon, year = int(m.group(1)), m.group(2).lower()[:3], int(m.group(3))
        if mon in MONTHS:
            try: return dt.date(year, MONTHS[mon], day).isoformat()
            except: pass
    m = re.search(r"(\d{1,2})\s+([A-Za-z]+),?\s+(\d{4})", s)
    if m:
        day, mon, year = int(m.group(1)), m.group(2).lower()[:3], int(m.group(3))
        if mon in MONTHS:
            try: return dt.date(year, MONTHS[mon], day).isoformat()
            except: pass
    # "November 13, 2026" / "June 18, 2027"
    m = re.search(r"\b([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})\b", s)
    if m:
        mon, day, year = m.group(1).lower()[:3], int(m.group(2)), int(m.group(3))
        if mon in MONTHS:
            try: return dt.date(year, MONTHS[mon], day).isoformat()
            except: pass
    return None


def parse_time_range(text):
    """Parse a start–end clock range → ('HH:MM','HH:MM') or None.
    Supports 9:30 – 17:30, 09:30-17:30, 0900 - 1700, 9:30am - 6:30pm,
    1:30pm - 5:00pm, en/em dashes.
    """
    if not text:
        return None
    t = re.sub(r"\s+", " ", str(text)).strip()
    # Compact military-style HHMM - HHMM (no colon)
    m4 = re.match(r"^(\d{2})(\d{2})\s*[-–—]\s*(\d{2})(\d{2})$", t)
    if m4:
        sh, sm, eh, em = (int(m4.group(i)) for i in range(1, 5))
        if 0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59:
            return f"{sh:02d}:{sm:02d}", f"{eh:02d}:{em:02d}"
        return None
    m = re.match(
        r"^(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?\s*[-–—]\s*"
        r"(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?$",
        t,
        re.I,
    )
    if not m:
        return None
    sh, sm, sap, eh, em, eap = m.groups()
    # Require minutes on both sides when no am/pm (avoid matching bare date fragments)
    if not sap and not eap and (sm is None or em is None):
        return None

    def _hhmm(h, mi, ap, peer_ap=None):
        h = int(h)
        mi = int(mi or 0)
        ap = (ap or peer_ap or "").lower().replace(".", "")
        if ap.startswith("p") and h != 12:
            h += 12
        elif ap.startswith("a") and h == 12:
            h = 0
        if not (0 <= h <= 23 and 0 <= mi <= 59):
            return None
        return f"{h:02d}:{mi:02d}"

    # If only one side has am/pm, reuse it for the other when that side looks 12h-ish
    start = _hhmm(sh, sm, sap, eap if not sap else None)
    end = _hhmm(eh, em, eap, sap if not eap else None)
    if not start or not end:
        return None
    return start, end


def hours_from_range(start, end):
    """Minutes end-start (overnight if end < start); accept 20..720; round to nearest 0.5h."""
    if not start or not end:
        return None
    try:
        s = dt.datetime.strptime(str(start).strip(), "%H:%M")
        e = dt.datetime.strptime(str(end).strip(), "%H:%M")
    except Exception:
        return None
    mins = (e - s).total_seconds() / 60.0
    if mins < 0:
        mins += 24 * 60
    if 20 <= mins <= 720:
        return round(mins / 30) / 2
    return None


# Official CPD hours must be a single realistic figure for one event.
_OFFICIAL_HRS_MAX = 24

def _valid_official_hours(value):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v != v:  # NaN
        return None
    # Reject malformed values such as 2.0 from "2.2.2" by requiring a clean number.
    if not (0 < v <= _OFFICIAL_HRS_MAX):
        return None
    # Keep half-hour granularity already used by duration estimates.
    if abs(v * 2 - round(v * 2)) > 1e-9:
        # Allow 1/4 hours only when explicitly stated as a clean decimal (1.25).
        if abs(v * 4 - round(v * 4)) > 1e-9:
            return None
    return v if v == int(v) else v


_OFFICIAL_CPD_PATTERNS = (
    re.compile(r"(?i)(?:持續專業進修時數|持續專業進修)\s*[:：]?\s*(\d+(?:\.\d+)?)\s*小時?"),
    re.compile(r"(?i)(\d+(?:\.\d+)?)\s*CPD\s*(?:hours?|points?|credits?|units?|小時|時數)"),
    re.compile(r"(?i)CPD\s*(?:hour|hours?|points?|credits?|units?|時數|小時)\s*[:：]?\s*(\d+(?:\.\d+)?)"),
    re.compile(r"(?i)CPD\s*[:：]\s*(\d+(?:\.\d+)?)\s*(?:hours?|小時)?"),
    re.compile(r"(?i)(\d+(?:\.\d+)?)\s*hours?\s+attendance\s+CPD\s+certificate"),
    re.compile(r"(?i)CPD\s+attendance\s+certificate\s*\(\s*(\d+(?:\.\d+)?)\s*[- ]?hours?\s*credit"),
    re.compile(r"(?i)CPD\s+attendance\s+certificate\s*\(\s*(\d+(?:\.\d+)?)\s*[- ]?hour\s*credit"),
    re.compile(r"(?i)(\d+(?:\.\d+)?)\s*小時(?:的)?(?:持續專業進修|CPD)"),
    re.compile(r"(?i)suggested to contribute\s+(\d+(?:\.\d+)?)\s*CPD\s+hours?"),
    re.compile(r"(?i)建議\s*CPD\s*(?:時數|小時)?\s*[:：]?\s*(\d+(?:\.\d+)?)"),
)



def extract_official_cpd_hours(text):
    """Extract organiser-stated CPD hours from a longer official text.

    Requires an explicit CPD / 持續專業進修 / CPD-certificate context.
    Event duration alone is never treated as confirmed CPD hours.
    """
    if not text:
        return None
    blob = re.sub(r"\s+", " ", str(text)).strip()
    if not blob:
        return None
    # Malformed numbers like 2.2.2 must not be parsed as 2.2
    if re.search(r"\d+\.\d+\.\d+", blob):
        # Still allow a later well-formed figure; skip the malformed token only.
        blob = re.sub(r"\d+(?:\.\d+){2,}", " ", blob)
    for pat in _OFFICIAL_CPD_PATTERNS:
        for m in pat.finditer(blob):
            start = m.start(1)
            # Reject signed/malformed prefixes such as "-2 CPD hours" or "2.2.2".
            if start > 0 and blob[start - 1] in "-.":
                continue
            v = _valid_official_hours(m.group(1))
            if v is not None:
                return int(v) if float(v) == int(v) else v
    return None


def stated_cpd_hours(text):
    """Organiser-stated duration like 'any 3 hours' or a clear 'N hours' line.

    Whole-line matches keep the historical HKIE CPD-card behaviour.
    Longer text is accepted only when it explicitly states CPD hours.
    """
    if not text:
        return None
    t = re.sub(r"\s+", " ", str(text)).strip()
    m = re.match(r"(?i)^any\s+(\d+(?:\.\d+)?)\s*hours?$", t)
    if m:
        return _valid_official_hours(m.group(1)) if _valid_official_hours(m.group(1)) is not None else (float(m.group(1)) if 0 < float(m.group(1)) < 50 else None)
    m = re.match(r"(?i)^(\d+(?:\.\d+)?)\s*hours?$", t)
    if m:
        v = _valid_official_hours(m.group(1))
        if v is not None:
            return v
        try:
            raw = float(m.group(1))
        except ValueError:
            return None
        return raw if 0 < raw < 50 else None
    return extract_official_cpd_hours(t)


def extract_oshc(soup, base):
    out = []
    # Prefer explicit activity links from OSHC seminars JS helpers
    html = str(soup)
    js_map = {}
    for m in re.finditer(
        r"checkButtonClick\(\s*'eng'\s*,\s*'seminars_conferences'\s*,\s*'((?:\\'|[^'])*)'\s*,\s*'((?:\\'|[^'])*)'",
        html,
        re.I,
    ):
        title = m.group(1).replace("\\'", "'")
        href = m.group(2).replace("\\'", "'").strip()
        if href.startswith("http"):
            js_map[re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", title.lower())] = href
    for table in soup.find_all("table"):
        for tr in table.find_all("tr")[1:]:
            tds = tr.find_all("td")
            if len(tds) < 2: continue
            date_s = tds[0].get_text(strip=True)
            title = tds[1].get_text(strip=True)
            d = parse_date(date_s)
            if d and title:
                url = base
                key = re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", title.lower())
                if key in js_map:
                    url = js_map[key]
                else:
                    # fuzzy: longest js title contained / containing
                    for jt, href in js_map.items():
                        if key and (key in jt or jt in key) and len(key) > 20:
                            url = href
                            break
                out.append({"title": title, "date": d, "url": url, "organizer": "OSHC", "is_online": "Online" in title or None})
    return out

def extract_hkie_cpd(soup, base):
    """Parse one Elementor CPD card/container at a time (title+date+url same card)."""
    out = []
    cards = soup.select(".e-loop-item")
    if not cards:
        # Fallback: populated widget wraps that contain a CPD code heading
        cards = []
        for wrap in soup.select(".elementor-widget-wrap"):
            txt = wrap.get_text("\n", strip=True)
            if re.search(r"\bCPD\d{3,}/\d{4}\b", txt):
                cards.append(wrap)
    for card in cards:
        lines = [ln.strip() for ln in card.get_text("\n", strip=True).splitlines() if ln.strip()]
        if not lines:
            continue
        title = None
        date_s = None
        start_t = None
        end_t = None
        cpd_h = None
        # Prefer explicit heading
        for h in card.select("h1, h2, h3, h4, .elementor-heading-title"):
            ht = re.sub(r"\s+", " ", h.get_text(" ", strip=True)).strip()
            if not ht:
                continue
            if re.match(r"^CPD\d", ht, re.I):
                continue
            if is_date_only_title(ht) or is_time_only_title(ht) or parse_time_range(ht) or stated_cpd_hours(ht) is not None:
                continue
            if len(ht) >= 15:
                title = ht
                break
        # Line scan inside THIS card only
        for ln in lines:
            if re.match(r"^CPD\d", ln, re.I):
                continue
            sh = stated_cpd_hours(ln)
            if sh is not None:
                cpd_h = sh
                continue
            tr = parse_time_range(ln)
            if tr or is_time_only_title(ln):
                if tr:
                    start_t, end_t = tr
                continue
            if is_date_only_title(ln) or parse_date(ln):
                if date_s is None and parse_date(ln):
                    date_s = ln
                continue
            if title is None and len(ln) >= 15 and not is_filter_or_badge_title(ln):
                title = ln
        if not title or not date_s:
            continue
        if is_date_only_title(title) or is_time_only_title(title) or parse_time_range(title) or stated_cpd_hours(title) is not None:
            continue
        d = parse_date(date_s)
        if not d:
            continue
        a = card.find("a", href=True)
        url = urljoin(base, a["href"]) if a else base
        ev = {"title": title, "date": d, "url": url, "organizer": "HKIE"}
        if start_t and end_t:
            ev["start_time"] = start_t
            ev["end_time"] = end_t
        if cpd_h is not None:
            ev["cpd_hours"] = cpd_h
        out.append(ev)
    # Dedup by date+title
    seen = set()
    uniq = []
    for e in out:
        k = (e["date"], e["title"][:80])
        if k not in seen:
            seen.add(k)
            uniq.append(e)
    return uniq[:40]


def _labour_venue_line(ln):
    return bool(re.search(r"圖書館|演講廳|講座室|診所|太空館|港鐵|銅鑼灣|尖沙咀|粉嶺|中央", ln or ""))


def _clean_labour_venue(text):
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()


def extract_labour(soup, base):
    """Parse Labour OSH talk datatable rows: date/time/topic from SAME row."""
    out = []
    rows = soup.select("tr.ui-widget-content") or []
    if not rows:
        # Generic table fallback
        for table in soup.find_all("table"):
            rows.extend(table.find_all("tr")[1:])
    for tr in rows:
        lines = [ln.strip() for ln in tr.get_text("\n", strip=True).splitlines() if ln.strip()]
        if not lines:
            continue
        date_s = None
        time_s = None
        title_parts = []
        venue_parts = []
        venue_started = False
        for ln in lines:
            if ln in ("現正接受報名", "報名", "講座題目", "講座地點", "Accepting registration"):
                continue
            if date_s is None and parse_date(ln):
                date_s = ln
                continue
            if time_s is None and (is_time_only_title(ln) or parse_time_range(ln)):
                time_s = ln
                continue
            if is_time_only_title(ln) or parse_time_range(ln) or is_date_only_title(ln):
                continue
            # Venue heuristics — stop collecting title once venue-like line appears
            if _labour_venue_line(ln):
                venue_started = True
            if venue_started:
                venue_parts.append(ln)
                continue
            if parse_date(ln):
                continue
            title_parts.append(ln)
        if not date_s:
            continue
        title = re.sub(r"\s+", " ", " ".join(title_parts)).strip()
        # Prefer structured topic link text when present (keeps venue out of title)
        link = tr.select_one("a[href*='view.xhtml'], a.spinner-trigger[href]")
        if link:
            link_title = re.sub(r"\s+", " ", link.get_text(" ", strip=True)).strip()
            if link_title and not is_time_only_title(link_title) and not is_date_only_title(link_title) and len(link_title) >= 4:
                title = link_title
        if not title or is_time_only_title(title) or is_date_only_title(title) or is_filter_or_badge_title(title):
            continue
        if len(title) < 4:
            continue
        d = parse_date(date_s)
        if not d:
            continue
        url = base
        if link and link.get("href"):
            url = urljoin(base, link["href"])
        ev = {"title": title, "date": d, "url": url, "organizer": "Labour Dept"}
        venue_el = tr.select_one(".talkVenue")
        if venue_el:
            venue = _clean_labour_venue(venue_el.get_text(" ", strip=True))
        else:
            venue = _clean_labour_venue(" ".join(venue_parts))
        if venue:
            ev["venue"] = venue
        if time_s:
            times = parse_time_range(time_s)
            if times:
                ev["start_time"], ev["end_time"] = times
        out.append(ev)
    # Fallback: line-scan but NEVER accept time-only as title; stay within block
    if not out:
        lines = soup.get_text("\n", strip=True).splitlines()
        i = 0
        while i < len(lines):
            d = parse_date(lines[i])
            if not d:
                i += 1
                continue
            time_s = None
            title_parts = []
            venue = ""
            j = i + 1
            while j < len(lines) and j < i + 10:
                ln = lines[j].strip()
                if parse_date(ln) and j > i + 1:
                    break
                if is_time_only_title(ln) or parse_time_range(ln):
                    if time_s is None:
                        time_s = ln
                    j += 1
                    continue
                if ln in ("現正接受報名", "報名"):
                    j += 1
                    break
                if _labour_venue_line(ln):
                    venue_parts = [ln]
                    j += 1
                    while j < len(lines) and j < i + 20:
                        ln2 = lines[j].strip()
                        if parse_date(ln2) and j > i + 1:
                            break
                        if ln2 in ("現正接受報名", "報名"):
                            break
                        if ln2:
                            venue_parts.append(ln2)
                        j += 1
                    venue = _clean_labour_venue(" ".join(venue_parts))
                    break
                if ln and not is_date_only_title(ln):
                    title_parts.append(ln)
                j += 1
            title = re.sub(r"\s+", " ", " ".join(title_parts)).strip()
            if title and not is_time_only_title(title) and len(title) >= 4:
                ev = {"title": title, "date": d, "url": base, "organizer": "Labour Dept"}
                if venue:
                    ev["venue"] = venue
                if time_s:
                    times = parse_time_range(time_s)
                    if times:
                        ev["start_time"], ev["end_time"] = times
                out.append(ev)
            i = j if j > i + 1 else i + 1
    seen = set()
    uniq = []
    for e in out:
        k = (e["date"], e["title"][:80])
        if k not in seen:
            seen.add(k)
            uniq.append(e)
    return uniq[:20]



_LABOUR_REG_CHROME_RE = re.compile(
    r"職業健康公開講座\s*[-–—]?\s*網上報名(?:須知)?|網上報名(?:須知)?"
)


def _strip_labour_registration_chrome(text):
    """網上報名 is registration, not an online joining option."""
    return re.sub(r"\s+", " ", _LABOUR_REG_CHROME_RE.sub(" ", text or "")).strip()


def parse_labour_talk_detail(html):
    """Extract labelled talk fields from an official OSHSREG talk detail page."""
    soup = BeautifulSoup(html or "", "html.parser")
    venue = None
    date_s = None
    time_s = None
    table = soup.select_one("table.tableTalkView")
    if table:
        for tr in table.find_all("tr"):
            tds = tr.find_all(["td", "th"])
            if len(tds) < 2:
                continue
            label = re.sub(r"\s+", " ", tds[0].get_text(" ", strip=True)).strip()
            value = re.sub(r"\s+", " ", tds[1].get_text(" ", strip=True)).strip()
            if "講座地點" in label or label.lower() in ("地點", "venue"):
                venue = value
            elif "講座日期" in label:
                date_s = value
            elif "講座時間" in label:
                time_s = value
    title = ""
    description = ""
    content = soup.select_one("#content")
    if content:
        parts = []
        for child in content.children:
            name = getattr(child, "name", None)
            classes = child.get("class") if getattr(child, "get", None) else None
            if name == "table" and classes and "tableTalkView" in classes:
                break
            if not getattr(child, "get_text", None):
                continue
            t = re.sub(r"\s+", " ", child.get_text(" ", strip=True)).strip()
            if t and t != "講座詳情":
                parts.append(t)
        if parts:
            title = parts[0]
            description = " ".join(parts[1:])
    return {
        "title": title,
        "venue": venue or "",
        "description": _strip_labour_registration_chrome(description),
        "date": date_s,
        "time": time_s,
    }


def enrich_labour_talk_details(events, fetch_detail):
    """Classify Labour talks from each official talk detail page, not the listing venue."""
    from event_mode import infer_mode, MODE_UNKNOWN

    out = []
    for ev in events or []:
        item = dict(ev)
        url = item.get("url") or ""
        if "selectedTalkHdr=" not in url or not callable(fetch_detail):
            out.append(item)
            continue
        try:
            html = fetch_detail(url)
        except Exception:
            out.append(item)
            continue
        if not html:
            out.append(item)
            continue
        detail = parse_labour_talk_detail(html)
        detail_venue = (detail.get("venue") or "").strip()
        if not detail_venue:
            log(f"  labour detail has no labelled 講座地點: {url}")
        if detail_venue:
            item["venueSource"] = "event_detail"
            if not item.get("venue"):
                item["venue"] = detail_venue
        desc = (detail.get("description") or "").strip()
        if desc and not item.get("description"):
            item["description"] = desc
        evidence = {
            "name": detail.get("title") or item.get("title"),
            "venue": detail_venue or None,
            "description": desc or None,
            "venueSource": "event_detail" if detail_venue else "",
        }
        inferred = infer_mode(evidence)
        if inferred["mode"] != MODE_UNKNOWN:
            item["mode"] = inferred["mode"]
        out.append(item)
    return out


def extract_ice(soup, base):
    out = []
    for art in soup.find_all(["article", "div", "li"]):
        text = art.get_text("\n", strip=True)
        if "Date" not in text and "date" not in text.lower(): continue
        title_el = art.find(["h2", "h3", "h4", "a"])
        title = title_el.get_text(strip=True) if title_el else ""
        if len(title) < 10: continue
        if not is_good_title(title):
            continue
        d = parse_date(text)
        if d:
            a = art.find("a", href=True)
            url = urljoin(base, a["href"]) if a else base
            online = "Online" in text or "Webinar" in text
            free = "Free" in text and "From £" not in text and "$" not in text
            out.append({"title": title, "date": d, "url": url, "organizer": "ICE", "is_online": online, "is_free": free or None})
    seen = set()
    uniq = []
    for e in out:
        k = e["title"][:80]
        if k not in seen:
            seen.add(k)
            uniq.append(e)
    return uniq[:40]



def _cic_clean_title(title: str) -> str:
    """Strip leading dd.mm.yyyy (or ranges) and Event Types prefixes; reject pure labels."""
    t = re.sub(r"\s+", " ", (title or "")).strip()
    t = re.sub(r"^\d{2}\.\d{2}\.\d{4}(?:\s*-\s*\d{2}\.\d{2}\.\d{4})?\s+", "", t).strip()
    t = re.sub(r"^\d{4}-\d{2}-\d{2}\s+", "", t).strip()
    t = strip_cic_type_prefix(t)
    if not t or is_filter_or_badge_title(t) or is_date_only_title(t) or is_time_only_title(t):
        return ""
    return t

def extract_cic(soup, base):
    """CIC events: require real calendar/card titles; reject Event Types filter labels."""
    out = []
    # Prefer event anchors / cards with a date in the same container
    for a in soup.find_all("a", href=True):
        href = (a.get("href") or "").strip()
        # Skip pure filter/navigation chrome
        parent = a.find_parent(["option", "select"])
        if parent:
            continue
        title = _cic_clean_title(a.get_text(" ", strip=True))
        # Prefer headings inside a card when present
        card = a.find_parent(["article", "li", "div", "td", "tr"])
        if card:
            for h in card.find_all(["h1", "h2", "h3", "h4"]):
                ht = _cic_clean_title(h.get_text(" ", strip=True))
                if ht and len(ht) >= 5:
                    title = ht
                    break
            ctx = card.get_text(" ", strip=True)
        else:
            ctx = a.get_text(" ", strip=True)
        if not title or len(title) < 5:
            continue
        d = parse_date(ctx) or parse_date(a.get_text(" ", strip=True))
        if not d:
            continue
        out.append({"title": title, "date": d, "url": urljoin(base, href), "organizer": "CIC"})
    # Legacy dd.mm.yyyy line scan — still reject filter labels
    if not out:
        text = soup.get_text("\n", strip=True)
        for m in re.finditer(r"(\d{2}\.\d{2}\.\d{4}(?:\s*-\s*\d{2}\.\d{2}\.\d{4})?)\s+(.+?)(?:\n|$)", text):
            d = parse_date(m.group(1).split("-")[0].strip())
            title = _cic_clean_title(m.group(2).strip())
            if not d or not title or len(title) < 5:
                continue
            out.append({"title": title, "date": d, "url": base, "organizer": "CIC"})
    seen = set()
    uniq = []
    for e in out:
        k = (e["date"], e["title"][:80])
        if k not in seen:
            seen.add(k)
            uniq.append(e)
    return uniq[:40]


def extract_rstcs(soup, base):
    """RSTCS events page: Zoom webinar/register links and dated cards."""
    out = []
    html = str(soup)
    # Zoom registration links with nearby title
    for a in soup.find_all("a", href=True):
        href = (a.get("href") or "").strip()
        if "zoom.us" not in href.lower() or "register" not in href.lower():
            continue
        parent = a.find_parent(["div", "li", "article", "tr", "section"])
        title = a.get_text(strip=True) or (parent.get_text(" ", strip=True)[:200] if parent else "")
        title = strip_page_chrome(title)
        ctx = parent.get_text(" ", strip=True) if parent else title
        d = parse_date(ctx)
        # Summit 2026 without a clear day — skip undated rather than invent
        if not d:
            # try year-only future placeholder from title
            ym = re.search(r"(20\d{2})", title)
            if ym and int(ym.group(1)) >= TODAY.year:
                # Without a real day, do not invent a date
                continue
            continue
        if not is_good_title(title):
            continue
        out.append({
            "title": clamp_title(title) or "RSTCS event",
            "date": d,
            "url": urljoin(base, href),
            "organizer": "CIC RSTCS",
            "is_online": True,
            "is_free": True,
        })
    # Also generic dated anchors on the page
    if not out:
        for a in soup.find_all("a", href=True):
            parent = a.find_parent(["div", "li", "article", "tr"])
            ctx = (parent.get_text(" ", strip=True) if parent else "") + " " + a.get_text()
            d = parse_date(ctx)
            title = strip_page_chrome(a.get_text(strip=True))
            if d and title and len(title) > 12 and is_good_title(title) and "facebook" not in (a.get("href") or "").lower():
                out.append({"title": clamp_title(title), "date": d, "url": urljoin(base, a["href"]), "organizer": "CIC RSTCS"})
    seen = set()
    uniq = []
    for e in out:
        k = (e["date"], e["title"][:60])
        if k not in seen:
            seen.add(k)
            uniq.append(e)
    return uniq[:20]


def extract_csb(soup, base):
    out = []
    for table in soup.find_all("table"):
        for tr in table.find_all("tr")[1:]:
            tds = tr.find_all(["td", "th"])
            if len(tds) < 2: continue
            date_s = tds[0].get_text(strip=True)
            title = tds[1].get_text(strip=True)
            # Never treat a time or date cell as the activity title.
            if is_time_only_title(title) or is_date_only_title(title):
                continue
            d = parse_date(date_s)
            if d and title:
                a = tds[1].find("a", href=True)
                href = (a.get("href") or "").strip() if a else ""
                url = urljoin(base, href) if href else base
                organizer = tds[2].get_text(strip=True) if len(tds)>2 else "CSB/Labour"
                out.append({"title": title, "date": d, "url": url, "organizer": organizer})
    return out


def _hkgbc_detail_title(html: str) -> str:
    """Prefer H1 → heading → og:title → page title minus site chrome."""
    soup = BeautifulSoup(html, "html.parser")
    for sel in ["h1", "h2.event-title", ".event-title", "h2", "h3"]:
        el = soup.select_one(sel) if "." in sel or sel.startswith("h") else None
        if sel.startswith("h") and "." not in sel:
            el = soup.find(sel)
        if not el:
            continue
        t = strip_hkgbc_badges(el.get_text(" ", strip=True))
        t = strip_page_chrome(t)
        if t and is_good_title(t) and len(t) >= 8:
            return t
    og = soup.find("meta", property="og:title")
    if og and og.get("content"):
        t = strip_hkgbc_badges(og["content"])
        t = re.sub(r"\s*\|\s*HKGBC.*$", "", t, flags=re.I).strip()
        t = strip_page_chrome(t)
        if t and is_good_title(t) and len(t) >= 8:
            return t
    if soup.title:
        t = strip_hkgbc_badges(soup.title.get_text(strip=True))
        t = re.sub(r"\s*\|\s*HKGBC.*$", "", t, flags=re.I).strip()
        t = strip_page_chrome(t)
        if t and is_good_title(t) and len(t) >= 8:
            return t
    return ""


def extract_hkgbc(soup, base, fetch_detail=None):
    extract_hkgbc._detail_fetches = 0
    """
    HKGBC listing: prefer p.title; strip badge chrome; never store badge-only titles.
    Optional fetch_detail(url)->html for badge-only rows needing a detail H1/og:title.
    """
    out = []
    for a in soup.find_all("a", href=True):
        href = (a.get("href") or "").strip()
        if "events-detail" not in href.lower() and "eventid=" not in href.lower():
            continue
        parent = a.find_parent(["div", "li", "article", "tr", "section"])
        d = None
        title = ""
        if parent:
            # Structured fields
            date_el = parent.select_one("span.eventDate, .eventDate, p.date span.eventDate")
            title_el = parent.select_one("p.title, .title")
            if date_el:
                d = parse_date(date_el.get_text(" ", strip=True))
            if title_el:
                title = title_el.get_text(" ", strip=True)
            if not d:
                d = parse_date(parent.get_text(" ", strip=True))
        if not title:
            title = a.get_text(" ", strip=True) or ""
        title = strip_hkgbc_badges(title)
        title = re.sub(r"\s+", " ", title).strip()
        if "|" in title:
            bits = [b.strip() for b in title.split("|") if b.strip()]
            # Drop badge-only bits
            bits = [b for b in bits if not is_filter_or_badge_title(b) and not (parse_date(b) and len(b) < 24)]
            bits = sorted(bits, key=len, reverse=True)
            title = bits[0] if bits else title
        title = strip_hkgbc_badges(title)
        detail_url = urljoin(base, href)
        # Detail fetch only for badge-only/empty titles; cap to avoid listing timeouts.
        if (not title or not is_good_title(title) or len(title) < 8) and fetch_detail:
            n_detail = getattr(extract_hkgbc, "_detail_fetches", 0)
            if n_detail < 8:
                try:
                    html = fetch_detail(detail_url)
                    title = _hkgbc_detail_title(html) or title
                    extract_hkgbc._detail_fetches = n_detail + 1
                except Exception:
                    pass
        if not d or not title or not is_good_title(title) or len(title) < 8:
            continue
        if parse_date(title) and len(title) < 24:
            continue
        out.append({"title": clamp_title(title), "date": d, "url": detail_url, "organizer": "HKGBC"})
    if not out:
        text = soup.get_text("\n", strip=True)
        for m in re.finditer(r"(\d{1,2}\s+[A-Za-z]+\s+\d{4}|\d{4}年\d{1,2}月\d{1,2}日)\s*\|\s*(.+?)(?:\n|$)", text):
            d = parse_date(m.group(1))
            title = strip_hkgbc_badges(m.group(2).strip())
            if d and title and len(title) > 8 and is_good_title(title):
                out.append({"title": clamp_title(title), "date": d, "url": base, "organizer": "HKGBC"})
    # Dedup by date+title
    seen = set()
    uniq = []
    for e in out:
        k = (e["date"], e["title"][:80])
        if k not in seen:
            seen.add(k)
            uniq.append(e)
    return uniq[:40]


def extract_hkie_div(soup, base):
    out = []
    for art in soup.find_all(["article", "div", "li"]):
        title_el = art.find(["h2", "h3", "a"])
        if not title_el: continue
        title = title_el.get_text(strip=True)
        if len(title) < 15: continue
        if not is_good_title(title):
            continue
        text = art.get_text(" ", strip=True)
        d = parse_date(text)
        if d:
            a = art.find("a", href=True)
            url = urljoin(base, a["href"]) if a else base
            out.append({"title": title, "date": d, "url": url, "organizer": "HKIE Division"})
    return out[:20]


def generic_extract(soup, base):
    """Prefer H1/heading/og over chrome-filled anchor text; strip Begins/Find out more."""
    out = []
    # Detail-page style: single primary title
    h1 = soup.find("h1")
    og = soup.find("meta", property="og:title")
    page_primary = None
    if h1:
        page_primary = strip_page_chrome(h1.get_text(" ", strip=True))
    if (not page_primary or not is_good_title(page_primary)) and og and og.get("content"):
        page_primary = strip_page_chrome(re.sub(r"\s*\|.*$", "", og["content"]))
    for a in soup.find_all("a", href=True):
        txt = a.get_text(" ", strip=True)
        if not txt or len(txt) < 8: continue
        parent = a.find_parent(["li", "div", "article", "tr", "p", "section"])
        ctx = parent.get_text(" ", strip=True) if parent else txt
        d = parse_date(ctx) or parse_date(txt)
        if not d:
            continue
        title = None
        if parent:
            for h in parent.find_all(["h1", "h2", "h3", "h4"]):
                ht = strip_page_chrome(h.get_text(" ", strip=True))
                if ht and len(ht) >= 8 and is_good_title(ht):
                    title = ht
                    break
        if not title:
            title = strip_page_chrome(txt)
        # If still chrome-y but page has a clean primary and URL looks like a detail page
        if page_primary and is_good_title(page_primary):
            href = (a.get("href") or "")
            path_match = urlparse(urljoin(base, href)).path.rstrip("/") == urlparse(base).path.rstrip("/")
            contains_primary = bool(title) and page_primary.lower() in title.lower()
            chrome_extra = bool(title) and (
                "begins" in title.lower()
                or "find out more" in title.lower()
                or (contains_primary and len(title) > len(page_primary) + 10)
            )
            if (not title or not is_good_title(title) or chrome_extra) and (path_match or "event" in href.lower()):
                if contains_primary or page_primary.lower() in ctx.lower() or path_match:
                    title = page_primary
        if not title or not is_good_title(title) or len(title) < 8:
            continue
        out.append({"title": clamp_title(title), "date": d, "url": urljoin(base, a["href"]), "organizer": None})
    # Dedup preferring shorter clean titles for same URL+date
    best = {}
    for e in out:
        k = (e["date"], e["url"])
        prev = best.get(k)
        if prev is None:
            best[k] = e
            continue
        # Prefer title without chrome words / shorter reasonable title
        def score(t):
            s = 0
            if "begins" in t.lower() or "find out more" in t.lower():
                s -= 50
            s -= abs(len(t) - 60) / 10
            return s
        if score(e["title"]) > score(prev["title"]):
            best[k] = e
    return list(best.values())[:20]


def classify_rule(title):
    if HS_KW.search(title): return "H&S"
    if GPM_KW.search(title): return "GPM"
    return "Technical"

def ai_classify(title, org):
    if not CF_API or not CF_TOKEN: return None
    prompt = f'Return strict JSON only: {{"type":"Technical|GPM|H&S","disciplines":["one of {DISCS}"]}}. Event: {title} by {org}. No other text.'
    try:
        r = requests.post(CF_API, headers={"Authorization": f"Bearer {CF_TOKEN}", "Content-Type": "application/json"},
                          json={"messages": [{"role": "user", "content": prompt}]}, timeout=25)
        if r.status_code != 200: return None
        content = r.json().get("result", {}).get("response", "") or r.text
        m = re.search(r"\{.*\}", content, re.S)
        if m:
            data = json.loads(m.group(0))
            typ = data.get("type") if data.get("type") in TYPES else None
            discs = [x for x in (data.get("disciplines") or []) if x in DISCS]
            return typ, discs or ["General"]
    except Exception:
        pass
    return None

def source_allows_paid(src):
    """Paid events are excluded by default; TQM official courses are an exception."""
    if not isinstance(src, dict):
        return False
    if src.get("accept_paid") is True:
        return True
    return "tqm.com.hk" in (src.get("url") or "").lower()

def clean(e, src, rejects, today=None):
    try:
        title = clamp_title(strip_page_chrome((e.get("title") or "").strip()))
        # HKGBC badge prefixes may still arrive from older extract paths
        if "hkgbc" in (src.get("url") or "").lower() or (e.get("organizer") or "") == "HKGBC":
            title = clamp_title(strip_hkgbc_badges(title))
        date = parse_date(e.get("date")) or e.get("date")
        if not date:
            rejects["no_date"] = rejects.get("no_date", 0) + 1
            return None
        e["date"] = dt.date.fromisoformat(str(date)[:10]).isoformat()
        url = e.get("url") or src["url"]
        reason = title_quality_reason(title)
        if reason or not title or not str(url).startswith("http"):
            rejects["bad_title"] = rejects.get("bad_title", 0) + 1
            return None
        d = dt.date.fromisoformat(e["date"])
        # Optional today is a test/injection hook. Production callers omit it
        # and keep using the real Asia/Hong_Kong calendar date.
        as_of = TODAY if today is None else today
        if isinstance(as_of, str):
            as_of = dt.date.fromisoformat(as_of[:10])
        if d < as_of or d > as_of + dt.timedelta(days=KEEP_DAYS_AHEAD):
            rejects["date_range"] = rejects.get("date_range", 0) + 1
            return None
        if e.get("is_free") is False and not source_allows_paid(src):
            rejects["paid"] = rejects.get("paid", 0) + 1
            return None
        if src["region"] != "HK" and e.get("is_online") is False:
            rejects["overseas_physical"] = rejects.get("overseas_physical", 0) + 1
            return None
        social_reason = reject_social_reason(title, e.get("description") or "")
        if social_reason:
            rejects["social"] = rejects.get("social", 0) + 1
            return None
        if (
            "hkgbc" in (src.get("url") or "").lower()
            or (e.get("organizer") or "") == "HKGBC"
            or "HKGBC" in (src.get("name") or "")
        ):
            hkgbc_reason = reject_hkgbc_pseudo_event(title, e.get("description") or "")
            if hkgbc_reason:
                rejects["hkgbc_pseudo"] = rejects.get("hkgbc_pseudo", 0) + 1
                return None
        typ = e.get("type") or classify_rule(title)
        discs = e.get("disciplines") or ["General"]
        if typ not in TYPES or not any(x in DISCS for x in discs):
            ai = ai_classify(title, e.get("organizer") or src["name"])
            if ai:
                typ, discs = ai
            else:
                typ = typ if typ in TYPES else (src.get("type") or "Technical")
                discs = [x for x in discs if x in DISCS] or ["General"]
        hrs = e.get("cpd_hours")
        hrs = hrs if isinstance(hrs, (int, float)) and 0 < hrs < 50 else None
        est = False
        hrs_source = "organiser" if hrs is not None else "not_stated"
        s_hkt, e_hkt = e.get("start_time"), e.get("end_time")
        # If start/end missing, try raw time-ish fields (organiser listing text)
        if not (s_hkt and e_hkt):
            for raw in (e.get("time"), e.get("time_raw"), e.get("time_s")):
                tr = parse_time_range(raw) if raw else None
                if tr:
                    s_hkt, e_hkt = tr
                    break
        if hrs is None:
            # Official CPD wording in short fields or the official description.
            # Duration-only phrases are not treated as confirmed CPD hours.
            for raw in (e.get("hours_text"), e.get("duration"), e.get("time"), e.get("time_raw"), e.get("description")):
                sh = extract_official_cpd_hours(raw) if raw else None
                if sh is None and raw:
                    # Whole-line historical matches ("any 3 hours") stay official.
                    compact = re.sub(r"\s+", " ", str(raw)).strip()
                    if re.match(r"(?i)^(any\s+)?\d+(?:\.\d+)?\s*hours?$", compact):
                        sh = stated_cpd_hours(compact)
                if sh is not None:
                    hrs = sh
                    est = False
                    hrs_source = "organiser"
                    break
        if hrs is None and s_hkt and e_hkt:
            h = hours_from_range(s_hkt, e_hkt)
            if h is not None:
                hrs = h
                est = True
                hrs_source = "duration"
        out = {
            "id": "a" + hashlib.sha1((re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", title.lower()) + "|" + e["date"]).encode()).hexdigest()[:12],
            "name": clamp_title(title),
            "org": (e.get("organizer") or src["name"])[:120],
            "date": e["date"],
            "time": f"{s_hkt}-{e_hkt}" if s_hkt and e_hkt else (s_hkt or ""),
            "hrs": hrs,
            "hrs_est": est,
            "hrs_source": hrs_source,
            "type": typ,
            "disc": discs,
            "url": url,
            "region": src["region"],
            "online": e.get("is_online"),
            "free": e.get("is_free") if e.get("is_free") is not None else src.get("free"),
            "source": src["name"],
            "group": src.get("group") or src["name"],
            "auto": True,
        }
        # Optional non-PII destination hint from source parsers (Sprint 2C2).
        # Uses existing registration metadata shape; never stores profile values.
        dest = e.get("registration_destination")
        if isinstance(dest, str) and dest.startswith("http"):
            low = dest.lower()
            if "forms.gle" in low or "docs.google.com/forms" in low or "google.com/forms" in low:
                mech = "GOOGLE_FORMS"
            elif "forms.office.com" in low:
                mech = "MICROSOFT_FORMS"
            elif "eventbrite." in low:
                mech = "EVENTBRITE"
            elif "zoom.us" in low:
                mech = "ZOOM"
            elif "sms.oshc.hk" in low and "activity" in low:
                mech = "OSHC_PORTAL"
            else:
                mech = "OTHER_PUBLIC_FORM"
            out["registration"] = {
                "mechanism": mech,
                "destination": dest,
                "status": "OPEN",
                "sourceUrlClass": "DIRECT_REGISTRATION",
                "confidence": "HIGH",
                "discoveryMethod": "source_parser",
                "requiresManualCompletion": True,
            }
        if e.get("course_code"):
            out["course_code"] = str(e["course_code"])[:32]
        if e.get("registration_closing_date"):
            out["registration_closing_date"] = str(e["registration_closing_date"])[:10]
        # Persist parser-provided registration deadline text/date for later
        # normalization into registration.deadline (OSHC / CIPHE / HKIE).
        if e.get("registration_deadline") and not out.get("registration_deadline"):
            out["registration_deadline"] = str(e["registration_deadline"])[:80]
        if e.get("registration_closed") is True:
            existing_reg = out.get("registration") if isinstance(out.get("registration"), dict) else {}
            dest = existing_reg.get("destination")
            if isinstance(dest, str) and re.search(r"Standard_Reservation_Form", dest, re.I):
                dest = None
            out["registration"] = {
                **existing_reg,
                "mechanism": "REGISTRATION_CLOSED",
                "destination": dest,
                "status": "CLOSED",
                "sourceUrlClass": existing_reg.get("sourceUrlClass") or "OFFICIAL_LISTING",
                "confidence": "HIGH",
                "discoveryMethod": existing_reg.get("discoveryMethod") or "source_parser",
                "requiresManualCompletion": True,
            }
        elif e.get("registration_open") is True and not out.get("registration"):
            out["registration"] = {
                "mechanism": "REGISTRATION_LINK_NOT_FOUND",
                "destination": None,
                "status": "OPEN",
                "sourceUrlClass": "OFFICIAL_LISTING",
                "confidence": "HIGH",
                "discoveryMethod": "source_parser",
                "requiresManualCompletion": True,
            }
        # Optional evidence fields for conservative mode classification (non-PII).
        for key, limit in (
            ("venue", 160),
            ("location", 200),
            ("modeText", 200),
            ("attendanceMode", 80),
            ("description", 2000),
        ):
            raw = e.get(key)
            if isinstance(raw, str) and raw.strip():
                out[key] = raw.strip()[:limit]
        vs = e.get("venueSource")
        if isinstance(vs, str) and vs.strip():
            out["venueSource"] = vs.strip()[:40]
        division = e.get("division")
        if isinstance(division, str) and division.strip():
            out["division"] = division.strip()[:120]
        if e.get("civil_related") is True:
            out["civil_related"] = True
        explicit_mode = e.get("mode")
        if isinstance(explicit_mode, str) and explicit_mode.strip():
            out["mode"] = explicit_mode.strip()
        # Stamp mode only with reliable evidence. online=false / listing venue is not Face to Face.
        attach_mode(out)
        return out
    except Exception:
        rejects["exception"] = rejects.get("exception", 0) + 1
        return None

def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def is_cic_main_url(url):
    """True only for CIC Main (www.cic.hk / cic.hk), not BIM/CITAC/RSTCS/CIC UK."""
    host = (urlparse(url or "").netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host == "cic.hk"


# Public event-list containers on CIC Main. Filter <select> chrome is not a container.
CIC_MAIN_CONTAINER_SELECTOR = ",".join([
    "article.event-card",
    ".event-card",
    "div.calendar",
    ".calendar article",
    "[class*='event-card']",
    "[class*='eventList']",
    "[class*='event-list']",
    "[data-event-id]",
])


def cic_event_container_present(soup):
    """Whether the expected CIC Main event listing container is in the DOM."""
    if soup is None:
        return False
    try:
        matches = soup.select(CIC_MAIN_CONTAINER_SELECTOR)
    except Exception:
        matches = []
    for el in matches:
        if el.find_parent(["option", "select"]):
            continue
        return True
    return False


def _render_cic_main_with_playwright(url):
    """Render CIC Main with the existing public Playwright path, waiting for the event container."""
    if not allowed(url):
        raise StepError("robots.txt 唔准讀取")
    if not PLAYWRIGHT_OK:
        raise StepError("Playwright 不可用")
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.set_extra_http_headers(HEADERS)
                page.goto(url, timeout=50000, wait_until="domcontentloaded")
                try:
                    page.wait_for_selector(CIC_MAIN_CONTAINER_SELECTOR, timeout=8000)
                except Exception:
                    page.wait_for_timeout(3000)
                return page.content()
            finally:
                browser.close()
    except StepError:
        raise
    except Exception as ex:
        raise StepError(f"Playwright 失敗：{type(ex).__name__}")


def apply_cic_main_playwright_fallback(url, soup, raw, method="cic-list"):
    """CIC Main only: if static extract is empty or the event container is absent, try Playwright.

    Uses the same extract_cic rules after render. This production fallback does not use Scrapling.
    Playwright exceptions are isolated — the static result is kept and the scrape continues.
    """
    raw = raw or []
    container = cic_event_container_present(soup)
    if raw and container:
        log(f"  CIC Main static cic-list raw={len(raw)} container=yes; Playwright not needed")
        return raw, method
    log(
        f"  CIC Main static cic-list raw={len(raw)} container={'yes' if container else 'no'}; "
        "attempting Playwright fallback"
    )
    if not PLAYWRIGHT_OK:
        log("  CIC Main Playwright unavailable; keeping static cic-list result")
        return raw, method
    try:
        html2 = _render_cic_main_with_playwright(url)
        soup2 = BeautifulSoup(html2, "html.parser")
        raw2 = extract_cic(soup2, url)
        if raw2:
            log(f"  CIC Main Playwright recovered {len(raw2)} candidates")
            return raw2, "playwright+cic-list"
        log("  CIC Main Playwright fallback returned 0 candidates")
        # Render completed: record the method even when empty so health is not mistaken
        # for a skipped fallback. If static had legacy candidates, keep them.
        if raw:
            return raw, method
        return raw2, "playwright+cic-list"
    except Exception as ex:
        log(f"  CIC Main Playwright fallback isolated: {type(ex).__name__}: {ex}")
        return raw, method

def process_source(src):
    url = src["url"]
    use_pw = False
    if "localevents.theiet" in url or "istructe" in url:
        use_pw = True
    # OSHSREG talk views need the listing JSESSIONID; a bare GET of selectedTalkHdr
    # returns the listing chrome without 講座地點.
    labour_session = None
    if "oshsreg.gov.hk" in url:
        labour_session = requests.Session()
        labour_session.headers.update(HEADERS)
    try:
        html = fetch_html(url, use_playwright=use_pw, session=labour_session)
    except StepError:
        # HKGBC listing often times out from cloud IPs — one Playwright retry.
        # TQM / CloudFront may return HTTP 202 to GitHub Actions IPs.
        if (not use_pw) and PLAYWRIGHT_OK and ("hkgbc" in url or "tqm.com.hk" in url):
            html = fetch_html(url, use_playwright=True)
            use_pw = True
        else:
            raise
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else ""
    # Surface under-construction banners into title for status classification
    body_txt = soup.get_text(" ", strip=True)[:500].lower()
    if "page under construction" in body_txt and "under construction" not in title.lower():
        title = (title + " Page Under Construction").strip()
    raw = []
    method = "generic"
    if "sms.oshc.hk" in url and "activit" in url:
        from parsers.oshc_activity import (
            extract_oshc_activity,
            build_activity_url_index,
            attach_activity_urls,
        )
        raw = extract_oshc_activity(soup, url)
        method = "oshc-activity"
        # Resolve public activity detail URLs from OSHC seminars index (GET only).
        # Needed so frozen dedup can match against OSHC Seminars / CSB / Labour.
        try:
            idx_html = fetch_html(
                "https://www.oshc.org.hk/eng/main/training/seminars_conferences/",
                use_playwright=False,
            )
            raw = attach_activity_urls(raw, build_activity_url_index(idx_html))
        except Exception as ex:
            log(f"  oshc-activity url enrich skipped: {type(ex).__name__}")
        try:
            from parsers.oshc_activity import enrich_oshc_activity_details
            raw = enrich_oshc_activity_details(raw, lambda u: fetch_html(u, use_playwright=False))
            method = "oshc-activity+detail"
        except Exception as ex:
            log(f"  oshc-activity detail enrich skipped: {type(ex).__name__}")
    elif "oshc.org.hk" in url:
        raw = extract_oshc(soup, url)
        method = "oshc-table"
        try:
            from parsers.oshc_activity import enrich_oshc_activity_details
            raw = enrich_oshc_activity_details(raw, lambda u: fetch_html(u, use_playwright=False))
            method = "oshc-table+detail"
        except Exception as ex:
            log(f"  oshc seminar detail enrich skipped: {type(ex).__name__}")
    elif "csb.gov.hk" in url:
        raw = extract_csb(soup, url)
        method = "csb-table"
        try:
            from parsers.oshc_activity import enrich_oshc_activity_details, ACTIVITY_URL_RE
            if any(ACTIVITY_URL_RE.search((e or {}).get("url") or "") for e in raw):
                raw = enrich_oshc_activity_details(raw, lambda u: fetch_html(u, use_playwright=False))
                method = "csb-table+oshc-detail"
        except Exception as ex:
            log(f"  csb oshc-detail enrich skipped: {type(ex).__name__}")
        try:
            from parsers.csb_pdf import enrich_csb_official_pdfs
            raw = enrich_csb_official_pdfs(raw, fetch_bytes)
            if method == "csb-table":
                method = "csb-table+pdf"
            else:
                method = method + "+pdf"
        except Exception as ex:
            log(f"  csb pdf enrich skipped: {type(ex).__name__}")
    elif "oshsreg.gov.hk" in url or "labour.gov.hk" in url:
        raw = extract_labour(soup, url)
        method = "labour-list"
        if "oshsreg.gov.hk" in url:
            try:
                raw = enrich_labour_talk_details(
                    raw,
                    lambda u: fetch_html(u, use_playwright=False, session=labour_session),
                )
                method = "labour-list+detail"
            except Exception as ex:
                log(f"  labour detail enrich skipped: {type(ex).__name__}")
    elif "hkie.org.hk" in url and "cpd-calendar" in url:
        # HKIE CPD Scrapling canary: dual-extract + gates. Stage 1 always
        # returns the legacy set. Failures fall back to legacy and must not
        # abort Daily CPD. CIC / HKGBC are not on this path.
        try:
            from hkie_cpd_canary import extract_hkie_cpd_with_canary
            raw, method = extract_hkie_cpd_with_canary(soup, url, html=html)
        except Exception as ex:
            log(f"  HKIE canary hook failed, using legacy: {type(ex).__name__}: {ex}")
            raw = extract_hkie_cpd(soup, url)
            method = "hkie-cpd"
    elif "hkie" in url and ("bd.hkie" in url or "hkie-st" in url or "hkie-fe" in url):
        raw = extract_hkie_div(soup, url)
        method = "hkie-div"
    elif "hkie.org.hk" in url and "/events" in url.split("#")[0] and "cpd-calendar" not in url and "event-detail" not in url:
        from parsers.hkie_eventlist import discover_hkie_events_from_api, is_hkie_events_listing_url
        if not is_hkie_events_listing_url(url):
            raw = generic_extract(soup, url)
            method = "generic"
        else:
            try:
                raw, dstats = discover_hkie_events_from_api()
                method = "hkie-eventlist"
                log(
                    "  HKIE eventlist discover: "
                    f"unique={dstats.get('unique_events')} windows={dstats.get('windows_fetched')}/"
                    f"{dstats.get('windows_planned')} empty={dstats.get('empty_windows')} "
                    f"failed={dstats.get('failed_windows')} stopped={dstats.get('stopped')} "
                    f"ranges={dstats.get('dateranges')}"
                )
            except Exception as ex:
                # Last resort: existing playwright+generic path may still run.
                log(f"  HKIE eventlist discover failed: {type(ex).__name__}: {ex}")
                raw = []
                method = "generic"
    elif "ice.org.uk" in url:
        raw = extract_ice(soup, url)
        method = "ice-cards"
    elif "rstc.cic" in url:
        raw = extract_rstcs(soup, url)
        method = "rstcs"
        if not raw:
            raw = extract_cic(soup, url)
            method = "cic-list"
    elif "cic.hk" in url or "bim.cic" in url or "citac" in url:
        raw = extract_cic(soup, url)
        method = "cic-list"
        if is_cic_main_url(url):
            raw, method = apply_cic_main_playwright_fallback(url, soup, raw, method)
    elif "hkgbc" in url:
        def _hkgbc_fetch(detail_url):
            return fetch_html(detail_url, use_playwright=False)
        raw = extract_hkgbc(soup, url, fetch_detail=_hkgbc_fetch)
        method = "hkgbc"
        try:
            from parsers.hkgbc_detail import enrich_hkgbc_events, is_hkgbc_detail_url
            if any(is_hkgbc_detail_url((e or {}).get("url")) for e in raw):
                raw = enrich_hkgbc_events(raw, _hkgbc_fetch)
                method = "hkgbc+detail"
        except Exception as ex:
            log(f"  hkgbc detail enrich skipped: {type(ex).__name__}")
    elif "ciphe.org.hk" in url:
        from parsers.ciphe import extract_ciphe
        raw = extract_ciphe(soup, url)
        method = "ciphe"
    elif "hkicm.org.hk" in url:
        from parsers.hkicm import extract_hkicm
        raw = extract_hkicm(soup, url)
        method = "hkicm"
        try:
            from parsers.hkicm import enrich_hkicm_events
            raw = enrich_hkicm_events(raw, lambda u: fetch_html(u, use_playwright=False))
            method = "hkicm+detail"
        except Exception as ex:
            log(f"  hkicm detail enrich skipped: {type(ex).__name__}")
    elif "hkis.org.hk" in url:
        from parsers.hkis import extract_hkis, enrich_hkis_events
        raw = extract_hkis(soup, url)
        method = "hkis-list"
        try:
            raw = enrich_hkis_events(raw, lambda u: fetch_html(u, use_playwright=False))
            method = "hkis-list+detail"
        except Exception as ex:
            log(f"  hkis detail enrich skipped: {type(ex).__name__}")
    elif "tqm.com.hk" in url:
        from parsers.tqm import extract_tqm, enrich_tqm_course_details
        raw = extract_tqm(soup, url)
        method = "tqm-list"
        try:
            def _tqm_fetch(u):
                try:
                    return fetch_html(u, use_playwright=False)
                except StepError:
                    if PLAYWRIGHT_OK:
                        return fetch_html(u, use_playwright=True)
                    raise
            raw = enrich_tqm_course_details(raw, _tqm_fetch)
            method = "tqm-list+detail"
        except Exception as ex:
            log(f"  tqm detail enrich skipped: {type(ex).__name__}")
    else:
        raw = generic_extract(soup, url)
        method = "generic"
    # CIC Main already ran a deterministic Playwright fallback above. Do not
    # launch a second browser or swallow a second exception here.
    if not raw and method != "hkie-eventlist" and PLAYWRIGHT_OK and not use_pw and not is_cic_main_url(url) and ("hkie" in url or "ice" in url or "cic" in url or "hkgbc" in url or "tqm.com.hk" in url):
        try:
            html2 = fetch_html(url, use_playwright=True)
            soup2 = BeautifulSoup(html2, "html.parser")
            if "hkie.org.hk" in url and "cpd-calendar" in url:
                try:
                    from hkie_cpd_canary import extract_hkie_cpd_with_canary
                    raw, method = extract_hkie_cpd_with_canary(soup2, url, html=html2)
                except Exception as ex:
                    log(f"  HKIE canary hook failed, using legacy: {type(ex).__name__}: {ex}")
                    raw = extract_hkie_cpd(soup2, url)
                    method = "hkie-cpd"
            elif "hkie.org.hk" in url and "cpd" in url:
                raw = extract_hkie_cpd(soup2, url)
            elif "ice" in url:
                raw = extract_ice(soup2, url)
            elif "hkgbc" in url:
                raw = extract_hkgbc(soup2, url, fetch_detail=None)  # listing-only; no nested fetches
            elif "cic" in url:
                raw = extract_cic(soup2, url)
            elif "tqm.com.hk" in url:
                from parsers.tqm import extract_tqm
                raw = extract_tqm(soup2, url)
            else:
                raw = generic_extract(soup2, url)
            if raw:
                method = "playwright+" + method
        except Exception:
            pass
    # HKIE event-detail enrichment runs AFTER the selected discovery
    # result (legacy, playwright+generic, or Scrapling canary). It updates
    # already-discovered records and never appends duplicates. The canary
    # method name stays 'hkie-cpd'.
    if "hkie.org.hk" in url or "hkie" in url.lower():
        try:
            from parsers.hkie_event_detail import enrich_hkie_events_from_api
            raw, estats = enrich_hkie_events_from_api(raw)
            log(f"  HKIE detail enrich: {estats}")
            if estats.get("enriched") and method in (
                "generic",
                "playwright+generic",
                "hkie-div",
                "hkie-eventlist",
            ):
                method = method + "+detail"
        except Exception as ex:
            log(f"  HKIE detail enrich skipped: {type(ex).__name__}: {ex}")
    return raw, method, title

def _norm_org(org):
    o = (org or "").lower()
    if (
        "oshc" in o
        or "職安局" in o
        or "occupational safety and health council" in o
    ):
        return "oshc"
    if "csb" in o or "公務員" in o or "civil service" in o:
        return "csb"
    if "labour" in o or "labor dept" in o or "勞工處" in o:
        return "labour"
    return re.sub(r"[^a-z0-9]", "", o)[:40]

def _oshc_activity_id(url):
    m = re.search(r"(?i)activityid=(\d+)", url or "")
    return m.group(1) if m else None


def _norm_title(t):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", (t or "").lower())

def _title_sim(a, b):
    na, nb = _norm_title(a), _norm_title(b)
    if not na or not nb:
        return 0.0
    from difflib import SequenceMatcher
    return SequenceMatcher(None, na, nb).ratio()


# Labour / CSB bilingual public-talk pairs. Same date + same clock time +
# paired EN/ZH topic is strong identity without loosening the 0.90 title
# threshold. Chinese/English title difference alone is never enough.
_LABOUR_CSB_TOPIC_PAIRS = (
    (("infection control",), ("感染控制",)),
    (("manual handling", "back injur"), ("體力處理", "背部勞損")),
    (("upper limb",), ("上肢勞損",)),
    (("workplace violence",), ("職場暴力", "工作間暴力")),
    (("slip", "trip", "fall"), ("滑倒", "絆倒", "跌倒")),
    (("chemical safety",), ("化學品安全",)),
    (("security guard",), ("保安員",)),
)


def _labour_csb_source_family(event):
    org = _norm_org(event.get("org"))
    if org in ("labour", "csb"):
        return True
    src = event.get("source") or ""
    low = src.lower()
    return (
        "labour" in low
        or "勞工" in src
        or "公務員" in src
        or "csb" in low
        or "civil service" in low
    )


def _cjk_ratio(text):
    s = text or ""
    if not s:
        return 0.0
    return len(re.findall(r"[\u4e00-\u9fff]", s)) / max(len(s), 1)


def _labour_csb_topic_pair(a_name, b_name):
    a = (a_name or "").lower()
    b = (b_name or "").lower()
    for en_keys, zh_keys in _LABOUR_CSB_TOPIC_PAIRS:
        en_hit_a = any(k in a for k in en_keys)
        en_hit_b = any(k in b for k in en_keys)
        zh_hit_a = any(k in (a_name or "") for k in zh_keys)
        zh_hit_b = any(k in (b_name or "") for k in zh_keys)
        if (en_hit_a and zh_hit_b) or (en_hit_b and zh_hit_a):
            return True
    return False


def _bilingual_labour_csb_pair(a, b):
    """True only with strong Labour/CSB bilingual corroboration."""
    if not (_labour_csb_source_family(a) and _labour_csb_source_family(b)):
        return False
    if (a.get("date") or "") != (b.get("date") or ""):
        return False
    ta = (a.get("time") or "").strip()
    tb = (b.get("time") or "").strip()
    if not ta or not tb or ta != tb:
        return False
    na, nb = a.get("name") or "", b.get("name") or ""
    # Require one predominantly CJK title and one Latin title.
    ra, rb = _cjk_ratio(na), _cjk_ratio(nb)
    if not ((ra >= 0.3 and rb < 0.15) or (rb >= 0.3 and ra < 0.15)):
        return False
    return _labour_csb_topic_pair(na, nb)


def _strong_signal(a, b):
    ua, ub = a.get("url",""), b.get("url","")
    if ua and ub and ua == ub and ("event" in ua.lower() or "activity" in ua.lower() or "detail" in ua.lower()):
        return True
    if a.get("time") and a.get("time") == b.get("time") and a.get("hrs") and a.get("hrs") == b.get("hrs"):
        return True
    if a.get("hrs") and not a.get("hrs_est") and a.get("hrs") == b.get("hrs") and not b.get("hrs_est"):
        na, nb = _norm_title(a.get("name")), _norm_title(b.get("name"))
        for i in range(len(na)-19):
            phrase = na[i:i+20]
            if phrase in nb and len(set(phrase)) > 8:
                return True
    na, nb = _norm_title(a.get("name")), _norm_title(b.get("name"))
    campaigns = ["heartcaring", "joyfulhealthyworkplace", "joyful@healthy"]
    if any(c in na and c in nb for c in campaigns):
        subjects = ["cardiovascular", "mentalhealth", "breaks your heart", "breaksyourheart"]
        if any(s in na and s in nb for s in subjects):
            return True
    return False

def _prefer_source(a, b):
    sa = (a.get("source") or "").lower()
    sb = (b.get("source") or "").lower()
    def _oshc_family(s):
        return "oshc" in s or "職安局" in s
    def _csb_family(s):
        return "公務員" in s or "csb" in s or "civil service" in s
    if _oshc_family(sa) and _csb_family(sb):
        return a
    if _oshc_family(sb) and _csb_family(sa):
        return b
    def score(x):
        s = 0
        url = x.get("url","")
        if url and ("event-detail" in url or "/events/" in url or "activity" in url) and not url.endswith("/"):
            s += 2
        if x.get("hrs") is not None and not x.get("hrs_est"):
            s += 1
        s += len(x.get("name","")) / 100
        return s
    return a if score(a) >= score(b) else b

# Field-level merge for records the existing detector has already confirmed
# as duplicates. Detection thresholds and identity rules stay frozen.
_MERGE_SOURCE_CAP = 8
_MERGE_DIAG_CAP = 16
_DIRECT_REG_MECH = frozenset({
    "GOOGLE_FORMS", "MICROSOFT_FORMS", "EVENTBRITE", "ZOOM",
    "OSHC_PORTAL", "OTHER_PUBLIC_FORM",
})
_MODE_RANK = {
    "explicit_mode_field": 4,
    "explicit_attendance_text": 3,
    "explicit_online_text": 3,
    "explicit_face_text": 3,
    "physical_address_no_online": 2,
    "legacy_online_true": 1,
    "unknown": 0,
}


def _bounded_unique(items, cap):
    out = []
    for item in items:
        if item in (None, "", []):
            continue
        if item not in out:
            out.append(item)
        if len(out) >= cap:
            break
    return out


def _source_labels(event):
    labels = []
    for key in ("merged_sources", "sources"):
        val = event.get(key)
        if isinstance(val, list):
            labels.extend(val)
    if event.get("source"):
        labels.append(event.get("source"))
    return labels


def _title_score(name):
    from title_quality import title_quality_reason
    text = (name or "").strip()
    if not text:
        return (0, 0)
    if title_quality_reason(text):
        return (0, len(text))
    return (1, len(text))


def _time_score(event):
    time_s = (event.get("time") or "").strip()
    if not time_s:
        return 0
    if re.match(r"^\d{2}:\d{2}-\d{2}:\d{2}$", time_s):
        return 2
    if re.match(r"^\d{2}:\d{2}$", time_s):
        return 1
    return 1 if time_s else 0


def _venue_score(event):
    venue = (event.get("venue") or "").strip()
    if not venue:
        return 0
    src = (event.get("venueSource") or "").strip().lower()
    low = venue.lower()
    online_platform = any(tok in low for tok in ("zoom", "teams", "webinar", "webex", "google meet"))
    if src == "event_detail":
        return 4 if not online_platform else 3
    if len(venue) >= 24 and not online_platform:
        return 3
    if online_platform:
        return 2
    return 1


def _mode_evidence_rank(event):
    """Rank mode evidence without treating a stamped inferred mode as official."""
    try:
        from event_mode import infer_mode
    except Exception:
        infer_mode = None
    mode = (event.get("mode") or "UNKNOWN")
    mode_text = " ".join(
        str(event.get(k) or "") for k in ("modeText", "attendanceMode", "mode_text")
    ).strip()
    venue_src = (event.get("venueSource") or "").lower()
    # Official labelled Mode/Format text is the strongest evidence.
    if mode_text and mode not in (None, "", "UNKNOWN"):
        return 4, mode
    if mode_text:
        if infer_mode:
            probed = dict(event)
            probed.pop("mode", None)
            inferred = infer_mode(probed)
            return _MODE_RANK.get(inferred.get("mode_evidence") or "unknown", 0), inferred.get("mode") or mode
        return 3, mode
    if mode not in (None, "", "UNKNOWN") and venue_src == "event_detail" and mode == "FACE_TO_FACE" and not mode_text:
        return 2, mode
    if mode not in (None, "", "UNKNOWN") and event.get("online") is True and mode == "ONLINE" and not mode_text:
        return 1, mode
    if mode not in (None, "", "UNKNOWN"):
        # Bare stamped mode: treat as explicit field only when no weaker inference cues exist.
        if venue_src == "event_detail":
            return 2, mode
        return 3, mode
    if infer_mode:
        inferred = infer_mode(event)
        return _MODE_RANK.get(inferred.get("mode_evidence") or "unknown", 0), inferred.get("mode") or "UNKNOWN"
    return 0, "UNKNOWN"


def _hours_score(event):
    hrs = event.get("hrs")
    if hrs is None:
        return 0
    if event.get("hrs_est") is False:
        return 2
    if event.get("hrs_est") is True:
        return 1
    return 1


def _reg_rank(event):
    reg = event.get("registration") if isinstance(event.get("registration"), dict) else {}
    if not reg:
        return 0
    dest = (reg.get("destination") or "")
    mech = (reg.get("mechanism") or "")
    status = (reg.get("status") or "").upper()
    conf = (reg.get("confidence") or "").upper()
    cls = (reg.get("sourceUrlClass") or "")
    is_direct = cls == "DIRECT_REGISTRATION" or (
        mech in _DIRECT_REG_MECH and isinstance(dest, str) and dest.startswith("http")
    )
    is_listing = cls in ("LISTING", "LISTING_URL", "EVENT_LISTING") or (
        (not is_direct) and isinstance(dest, str) and dest.startswith("http")
    )
    is_portal = "PORTAL" in mech or "LOGIN" in mech or "MANUAL" in mech
    if is_direct and status == "OPEN" and conf == "HIGH":
        return 5
    if is_direct and status == "OPEN":
        return 4
    if is_direct and conf == "HIGH":
        return 3
    if is_direct:
        return 3
    if is_portal:
        return 2
    if is_listing or dest:
        return 1
    return 0


def _merge_disciplines(a, b):
    discs = []
    for ev in (a, b):
        val = ev.get("disc") or ev.get("disciplines") or []
        if isinstance(val, str):
            val = [val]
        for item in val:
            if item and item not in discs:
                discs.append(item)
    strong = [d for d in discs if d != "General"]
    return strong or discs or ["General"]


def _take(out, other, field, merged_fields):
    if field in other and other.get(field) not in (None, "", [], {}):
        if out.get(field) != other.get(field):
            out[field] = other[field]
            if field not in merged_fields:
                merged_fields.append(field)


def merge_confirmed_duplicates(preferred, other):
    """Build one canonical record from two already-confirmed duplicates.

    `preferred` is the existing _prefer_source survivor. Complementary fields
    from `other` are filled in by evidence strength. Dates that disagree are
    not overwritten. Returns a new dict.
    """
    out = copy.deepcopy(preferred) if isinstance(preferred, dict) else {}
    other = other if isinstance(other, dict) else {}
    merged_fields = list(out.get("merged_fields") or [])
    conflicts = list(out.get("merge_conflicts") or [])

    # TITLE: clean official, then richer official, then survivor. Never concatenate.
    p_score, p_len = _title_score(out.get("name"))
    o_score, o_len = _title_score(other.get("name"))
    if (o_score, o_len) > (p_score, p_len):
        out["name"] = other.get("name")
        if "name" not in merged_fields:
            merged_fields.append("name")

    # DATE: must already agree for identity. Never silently overwrite a conflict.
    if other.get("date") and out.get("date") and other.get("date") != out.get("date"):
        if "date" not in conflicts:
            conflicts.append("date")
    elif not out.get("date") and other.get("date"):
        _take(out, other, "date", merged_fields)

    # TIME: official start/end range > single official time > unknown
    if _time_score(other) > _time_score(out):
        out["time"] = other.get("time") or ""
        if "time" not in merged_fields:
            merged_fields.append("time")

    # VENUE
    if _venue_score(other) > _venue_score(out):
        for key in ("venue", "venueSource", "location"):
            if other.get(key) not in (None, ""):
                out[key] = other[key]
                if key not in merged_fields:
                    merged_fields.append(key)

    # MODE: stronger evidence wins; conflicting strong evidence is not guessed.
    p_rank, p_mode = _mode_evidence_rank(out)
    o_rank, o_mode = _mode_evidence_rank(other)
    strong = 3
    if o_rank >= strong and p_rank >= strong and o_mode not in (None, "", "UNKNOWN") and p_mode not in (None, "", "UNKNOWN") and o_mode != p_mode:
        if "mode" not in conflicts:
            conflicts.append("mode")
    elif o_rank > p_rank and o_mode not in (None, "", "UNKNOWN"):
        out["mode"] = o_mode
        if "mode" not in merged_fields:
            merged_fields.append("mode")
        for key in ("modeText", "attendanceMode"):
            if other.get(key) not in (None, ""):
                out[key] = other[key]
    elif (
        o_rank >= p_rank
        and o_mode not in (None, "", "UNKNOWN")
        and out.get("mode") in (None, "", "UNKNOWN")
        and other.get("mode") not in (None, "", "UNKNOWN")
    ):
        # Prefer an explicit mode from the peer when the survivor only has
        # inferred venue-level evidence and no stamped mode yet.
        out["mode"] = other.get("mode")
        if "mode" not in merged_fields:
            merged_fields.append("mode")
        for key in ("modeText", "attendanceMode"):
            if other.get(key) not in (None, ""):
                out[key] = other[key]

    # HOURS: official stated > estimated > unknown. Official 1h is not replaced by estimated 2h.
    if _hours_score(other) > _hours_score(out):
        out["hrs"] = other.get("hrs")
        out["hrs_est"] = other.get("hrs_est")
        if other.get("hrs_source") is not None:
            out["hrs_source"] = other.get("hrs_source")
        if "hrs" not in merged_fields:
            merged_fields.append("hrs")
    elif _hours_score(other) == _hours_score(out) == 2 and other.get("hrs") != out.get("hrs"):
        if "hrs" not in conflicts:
            conflicts.append("hrs")

    # DISCIPLINES: union independently supported values; drop General when stronger exist.
    merged_disc = _merge_disciplines(out, other)
    if merged_disc != (out.get("disc") or []):
        out["disc"] = merged_disc
        if "disc" not in merged_fields:
            merged_fields.append("disc")
    if other.get("division") and not out.get("division"):
        out["division"] = other["division"]
        if "division" not in merged_fields:
            merged_fields.append("division")
    if other.get("civil_related") is True:
        out["civil_related"] = True

    # REGISTRATION: OPEN direct official > direct UNKNOWN status > portal > listing URL
    if _reg_rank(other) > _reg_rank(out):
        out["registration"] = copy.deepcopy(other.get("registration"))
        if "registration" not in merged_fields:
            merged_fields.append("registration")

    # URL: prefer an event-specific official URL over a generic listing URL.
    def _url_score(url):
        u = (url or "").lower()
        if not u.startswith("http"):
            return 0
        if "event-detail" in u or "/event/" in u or "/course/" in u or "activity" in u:
            return 2
        if u.endswith("/") or "events" in u or "list" in u:
            return 1
        return 1
    if _url_score(other.get("url")) > _url_score(out.get("url")):
        out["url"] = other.get("url")
        if "url" not in merged_fields:
            merged_fields.append("url")

    # FREE: explicit paid is not overwritten by an unsupported free assumption.
    # Explicit free is stronger than unknown.
    p_free, o_free = out.get("free"), other.get("free")
    if p_free is False or o_free is False:
        if p_free is True and o_free is False:
            if "free" not in conflicts:
                conflicts.append("free")
        if p_free is not False:
            out["free"] = False
            if "free" not in merged_fields:
                merged_fields.append("free")
    elif p_free is None and o_free is True:
        out["free"] = True
        if "free" not in merged_fields:
            merged_fields.append("free")

    sources = _bounded_unique(_source_labels(out) + _source_labels(other), _MERGE_SOURCE_CAP)
    if sources:
        out["sources"] = sources
        out["merged_sources"] = sources
    merged_fields = _bounded_unique(merged_fields, _MERGE_DIAG_CAP)
    conflicts = _bounded_unique(conflicts, _MERGE_DIAG_CAP)
    if merged_fields:
        out["merged_fields"] = merged_fields
    elif "merged_fields" in out:
        out.pop("merged_fields", None)
    if conflicts:
        out["merge_conflicts"] = conflicts
    elif "merge_conflicts" in out:
        out.pop("merge_conflicts", None)
    return out


def dedup_events(events):
    out = []
    used = set()
    for i, e in enumerate(events):
        if i in used:
            continue
        best = e
        for j in range(i+1, len(events)):
            if j in used:
                continue
            o = events[j]
            if e.get("date") != o.get("date"):
                continue
            if _norm_org(e.get("org")) != _norm_org(o.get("org")):
                continue
            # Different official activity IDs are different events
            # (e.g. OH Conference attend-in-person vs attend-online).
            ida, idb = _oshc_activity_id(e.get("url")), _oshc_activity_id(o.get("url"))
            if ida and idb and ida != idb:
                continue
            # Same official activity ID on the same date/organiser is strong
            # identity, not a loosening of the 0.90 fuzzy title threshold.
            same_activity = bool(ida and idb and ida == idb)
            bilingual = _bilingual_labour_csb_pair(e, o)
            if not same_activity and not bilingual:
                sim = _title_sim(e.get("name"), o.get("name"))
                if sim < 0.90:
                    continue
                if not _strong_signal(e, o):
                    continue
            preferred = _prefer_source(best, o)
            other = o if preferred is best else best
            best = merge_confirmed_duplicates(preferred, other)
            used.add(j)
        out.append(best)
        used.add(i)
    return out



def backfill_hrs_from_time(events):
    """Fill missing hrs from stored HH:MM-HH:MM time (e.g. stale rows / raised duration cap)."""
    for e in events:
        if e.get("hrs") is not None:
            continue
        tr = parse_time_range(e.get("time") or "")
        if not tr:
            continue
        h = hours_from_range(tr[0], tr[1])
        if h is not None:
            e["hrs"] = h
            e["hrs_est"] = True
            e["hrs_source"] = "duration"
    return events

def main():
    sources = load(SOURCES, [])
    old = load(OUT, {}).get("events", [])
    found = {}
    status = []
    log(f"Playwright: {'yes' if PLAYWRIGHT_OK else 'no'}; CF AI: {'yes' if CF_API and CF_TOKEN else 'no'}")
    for src in sources:
        if src.get("disabled"): continue
        log(f"▶ {src['name']}")
        try:
            raw, method, page_title = process_source(src)
            rejects = {}
            n = 0
            for e in raw:
                c = clean(e, src, rejects)
                if c:
                    found[c["id"]] = c
                    n += 1
            if n > 0:
                st = "OK_WITH_EVENTS"
            elif rejects and all(k in ("date_range", "overseas_physical", "paid", "social") for k in rejects):
                st = "VERIFIED_EMPTY"
            elif "under construction" in (page_title or "").lower() or "page under construction" in (page_title or "").lower():
                st = "VERIFIED_EMPTY"
            else:
                st = "EMPTY_UNVERIFIED"
            log(f"  {st} {method}: raw={len(raw)} kept={n} rejects={rejects} title={page_title[:60]}")
            status.append({
                "source": src["name"], "status": st, "ok": st == "OK_WITH_EVENTS", "n": n,
                "method": method, "page_title": page_title[:80],
                "raw_candidates": len(raw), "rejects": rejects
            })
        except StepError as ex:
            log(f"  FAIL {ex}")
            status.append({"source": src["name"], "status": "FAIL", "ok": False, "n": 0, "err": str(ex)[:200]})
        except Exception as ex:
            log(f"  FAIL {type(ex).__name__}: {ex}")
            status.append({"source": src["name"], "status": "FAIL", "ok": False, "n": 0, "err": f"{type(ex).__name__}: {str(ex)[:150]}"})
        time.sleep(2)

    health = load(HEALTH, {})
    today_iso = TODAY.isoformat()
    for s in status:
        name = s["source"]
        prev = health.get(name, {})
        consec = prev.get("consecutive_fail", 0)
        if s["status"] in ("FAIL", "EMPTY_UNVERIFIED"):
            consec += 1
        else:
            consec = 0
        health[name] = {
            "last_status": s["status"],
            "last_n": s.get("n", 0),
            "last_method": s.get("method"),
            "last_error": s.get("err"),
            "raw_candidates": s.get("raw_candidates"),
            "rejects": s.get("rejects"),
            "consecutive_fail": consec,
            "last_success": today_iso if s["status"] == "OK_WITH_EVENTS" else prev.get("last_success"),
            "updated": today_iso,
        }
    # Compact HKIE canary diagnostics only. Does not change status, counts,
    # consecutive_fail, or Issue rules.
    try:
        from hkie_cpd_canary import attach_health_diagnostic
        attach_health_diagnostic(health)
    except Exception as ex:
        log(f"HKIE canary health attach skipped: {ex}")
    with open(HEALTH, "w", encoding="utf-8") as f:
        json.dump(health, f, ensure_ascii=False, indent=1)

    token = os.getenv("GITHUB_TOKEN")
    repo = os.getenv("GITHUB_REPOSITORY")
    if token and repo:
        try:
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
            r = requests.get(f"https://api.github.com/repos/{repo}/issues", params={"state": "open", "labels": "cpd-source-maintenance"}, headers=headers, timeout=20)
            open_issues = {i["title"]: i["number"] for i in r.json()} if r.status_code == 200 else {}
            for name, h in health.items():
                title = f"[CPD Source] {name} needs maintenance"
                if h["consecutive_fail"] >= 3 and h["last_status"] in ("FAIL", "EMPTY_UNVERIFIED"):
                    body = f"""Source: {name}\nStatus: {h['last_status']}\nMethod: {h.get('last_method')}\nLast success: {h.get('last_success') or 'never'}\nConsecutive failures: {h['consecutive_fail']}\nRaw candidates: {h.get('raw_candidates')}\nRejects: {h.get('rejects')}\nError: {h.get('last_error') or ''}\n"""
                    if title not in open_issues:
                        requests.post(f"https://api.github.com/repos/{repo}/issues", json={"title": title, "body": body, "labels": ["cpd-source-maintenance"]}, headers=headers, timeout=20)
                elif h["last_status"] in ("OK_WITH_EVENTS", "VERIFIED_EMPTY") and title in open_issues:
                    requests.patch(f"https://api.github.com/repos/{repo}/issues/{open_issues[title]}", json={"state": "closed", "state_reason": "completed"}, headers=headers, timeout=20)
        except Exception as ex:
            log(f"Issue sync skipped: {ex}")

    cutoff = (TODAY - dt.timedelta(days=KEEP_DAYS_PAST)).isoformat()
    stale_bad = 0
    stale_social = 0
    stale_hkgbc = 0
    for e in old:
        if e.get("auto") and e.get("date", "") >= cutoff and e.get("id") not in found:
            # Do not preserve contaminated titles from prior scrapes (title fixes change IDs).
            if not is_good_title(e.get("name") or ""):
                stale_bad += 1
                continue
            if reject_social_reason(e.get("name") or "", e.get("description") or ""):
                stale_social += 1
                continue
            src_name = e.get("source") or ""
            if (
                "HKGBC" in src_name
                or "hkgbc" in (e.get("url") or "").lower()
                or (e.get("org") or "") == "HKGBC"
            ) and reject_hkgbc_pseudo_event(e.get("name") or "", e.get("description") or ""):
                stale_hkgbc += 1
                continue
            found[e["id"]] = e
    if stale_bad:
        log(f"Dropped {stale_bad} stale contaminated title(s) from previous events.json")
    if stale_social:
        log(f"Dropped {stale_social} stale social/sport/networking event(s) from previous events.json")
    if stale_hkgbc:
        log(f"Dropped {stale_hkgbc} stale HKGBC award/deadline pseudo-event(s) from previous events.json")
    for e in load(MANUAL, []):
        if e.get("date", "") >= cutoff:
            e.setdefault("id", "m" + hashlib.sha1((e.get("url", "") + e["date"]).encode()).hexdigest()[:12])
            e["auto"] = False
            found[e["id"]] = e
    events = sorted(found.values(), key=lambda x: (x["date"], x.get("time") or ""))
    try:
        from parsers.hkis import drop_hkis_ghost_rows
        before_ghosts = len(events)
        events = drop_hkis_ghost_rows(events)
        dropped_ghosts = before_ghosts - len(events)
        if dropped_ghosts:
            log(f"Dropped {dropped_ghosts} HKIS ghost code/deadline row(s)")
    except Exception as ex:
        log(f"HKIS ghost-row cleanup skipped: {type(ex).__name__}: {ex}")
    raw_count = len(events)
    events = dedup_events(events)
    log(f"Dedup: {raw_count} -> {len(events)}")
    # Post-scrape title quality gate (detect only; scrapers already reject)
    bad_future = []
    for e in events:
        if e.get("date", "") < TODAY.isoformat():
            continue
        reason = title_quality_reason(e.get("name") or "")
        if reason:
            bad_future.append((e.get("id"), reason, (e.get("name") or "")[:60]))
    if bad_future:
        log(f"TITLE QUALITY FAIL: {len(bad_future)} future event(s) with impossible titles:")
        for i, r, n in bad_future[:20]:
            log(f"  {i} {r}: {n}")
    else:
        log("TITLE QUALITY: 0 date-only / time-only / filter-label / HKGBC-badge titles")
    # Sprint 2C: discover registration destinations first (no PII), then
    # Google Forms schema enrichment so newly found forms.gle links get fields.
    try:
        from reg_discover import enrich_registration_discovery
        dstats = enrich_registration_discovery(events)
        log(f"Registration discovery: {dstats}")
    except Exception as ex:
        log(f"Registration discovery skipped: {type(ex).__name__}: {ex}")
    try:
        from gforms import enrich_google_forms_registration
        gstats = enrich_google_forms_registration(events)
        log(f"Google Forms enrichment: {gstats}")
    except Exception as ex:
        log(f"Google Forms enrichment skipped: {type(ex).__name__}: {ex}")
    # Re-evaluate stored registration deadlines (including stale retained rows)
    # so a past deadline closes without requiring a fresh network fetch.
    try:
        from registration_deadline import apply_registration_deadlines

        dl_stats = apply_registration_deadlines(events)
        log(f"Registration deadlines: {dl_stats}")
    except Exception as ex:
        log(f"Registration deadline evaluation skipped: {type(ex).__name__}: {ex}")
    # Keep CLOSED events in the published dataset so My Events / eventById
    # still work for already-registered users. Frontend hides them from the
    # normal catalogue. Track the count as a rejection diagnostic only.
    try:
        from reg_discover import registration_closed_count
        closed_n = registration_closed_count(events)
    except Exception:
        closed_n = sum(
            1
            for e in events
            if isinstance(e.get("registration"), dict)
            and e["registration"].get("status") == "CLOSED"
        )
    log(f"registration_closed: {closed_n}")
    backfill_hrs_from_time(events)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"updated": dt.datetime.now(HKT).isoformat(timespec="minutes"), "status": status, "events": events}, f, ensure_ascii=False, indent=1)
    log("\n========== SUMMARY ==========")
    for s in status:
        log(f"{s.get('status','?')} {s['source']}: n={s.get('n',0)} via {s.get('method','')} raw={s.get('raw_candidates','-')}")
    log(f"Total events: {len(events)}")

if __name__ == "__main__":
    main()

# MAINTENANCE.md — CPD Hunter

## Architecture
- **Frontend**: Static HTML/JS on GitHub Pages (`index.html`). No server-side user data.
- **Data**: `events.json` (generated daily), `sources.json` (source list), `manual.json` (manual events).
- **Scraper**: `scraper/fetch.py` runs via GitHub Actions (`Daily CPD update` workflow).
  - After dedup: `reg_discover.py` attaches non-PII registration destination metadata; then `gforms.py` parses public Google Forms schemas.
  - Priority: official API/feed → JSON-LD → source-specific BeautifulSoup parser → Playwright → generic.
  - Classification: deterministic keyword rules first; optional Cloudflare Workers AI only for low-confidence cases.
  - Playwright Chromium used for JS-rendered pages.
- **Schedule**: Daily at 06:00 HKT (`cron: 0 22 * * *` UTC). Manual trigger available, with optional `force_refresh`.
- **Freshness guard**: If the 06:00 run has not produced today's catalogue by 10:00 HKT, the `Daily CPD Freshness Guard` workflow (`cron: 0 2 * * *` UTC) dispatches Daily CPD once with `force_refresh=false`. A late original schedule then sees today's dataset and skips the scrape.
- **Zero mandatory cost**: No paid APIs required. Cloudflare AI is optional within free tier.

## Source statuses
- `OK_WITH_EVENTS`: Parser extracted one or more valid upcoming events.
- `VERIFIED_EMPTY`: Page loaded and independently confirmed to have no upcoming events.
- `EMPTY_UNVERIFIED`: Page loaded but zero events extracted; absence not confirmed.
- `FAIL`: Access, runtime, or parser error.

A 0-event result is `EMPTY_UNVERIFIED` unless positively verified empty.

## Adding / disabling a source
Edit `sources.json`. Example entry:
```json
{"name": "Example Org", "group": "Example", "region": "HK", "url": "https://example.org/events", "type": "Technical"}
```
- `region`: `HK` or `Overseas`
- `type`: optional default (`Technical` / `GPM` / `H&S`)
- `free: true`: treat all events as free
- `disabled: true`: skip source

## Source parsers
Located in `scraper/fetch.py`:
- `extract_oshc` — OSHC seminars table
- `extract_hkie_cpd` — HKIE CPD Calendar
- `extract_hkie_div` — HKIE division pages
- `extract_ice` — ICE event cards
- `extract_cic` — CIC date lists
- `extract_csb` — CSB/Labour tables
- `extract_hkgbc` — HKGBC listings
- `parsers/ciphe.py` — CIPHE Hong Kong Events Calendar (free-first; paid/dinner/overseas visits excluded)
- `parsers/hkicm.py` — HKICM Learning/CPD (free-first; news/dinner/membership sessions excluded)
- Fallback: `generic_extract` or Playwright
- `title_quality.py` — post-extraction title validator (reject date-only / time-only / filter-label / HKGBC-badge titles; never rewrite). `clean()` rejects `bad_title`. Stale contaminated titles from prior `events.json` are not preserved when IDs change after a title fix.
- HKGBC: prefer `p.title`; iteratively strip Supporting/HKGBC/CPD Event badges; detail H1/og:title fallback; titles stored up to ~500 chars (UI truncates visually).
- Labour: datatable row parse; time-only never title.
- CIC: Event Types filter labels rejected as titles.
- HKIE CPD: one `.e-loop-item` card → title+date+url; date strings never titles.

### Sprint 2C2 source decisions
- **CIPHE Hong Kong** — ACCEPT_NOW (`https://ciphe.org.hk/Events_Calendar.html`)
- **HKICM Learning/CPD** — ACCEPT_NOW (`https://hkicm.org.hk/learning-cpd/`)
- **CIBSE Hong Kong Region** — PILOT only (listing/detail HTML does not expose fee/free; free-first policy forbids inferring free from missing fee; not added to `sources.json`)

## Running locally
```bash
cd scraper
pip install -r requirements.txt
python -m playwright install chromium
python fetch.py
```
Requires network. Outputs `../events.json` and `../source_health.json`.

## Running the GitHub workflow
Actions → **Daily CPD update** → **Run workflow**.

Manual inputs:
- `deploy_only` (default `false`): redeploy current `main` to GitHub Pages without scraping.
- `force_refresh` (default `false`): scrape even if today's dataset is already fresh. Use this for parser-development validation. Leave it off for a normal recovery.

## Daily freshness
Freshness uses the **Asia/Hong_Kong calendar date**, not a rolling 24-hour age. The dataset is **FRESH** when `events.json.updated` shares today's Hong Kong date; otherwise it is **STALE**.

At the start of a scheduled or normal manual Daily CPD run, the workflow reads the current `main` copy of `events.json` (not a stale triggering SHA). If today's dataset already exists and `force_refresh` is not set, it reports `DAILY_ALREADY_FRESH` and skips source scraping, Playwright, rewrites of `events.json` / `source_health.json`, and a further data commit. Pages deployment is skipped when the live and repo `events.json` hashes already match. If data is fresh but live Pages is stale, use **deploy-only** recovery; do not re-scrape.

The 10:00 HKT Freshness Guard does not scrape itself. If the catalogue is stale and no Daily CPD scrape is already in progress or queued, it dispatches Daily CPD once with `force_refresh=false` and reports `DAILY_RECOVERY_TRIGGERED`. If a scrape is already running it reports `DAILY_IN_PROGRESS` and does not dispatch. A delayed 06:00 schedule that appears after recovery must skip because the dataset is already fresh.

## Source health
`source_health.json` tracks per source:
- last successful extraction date
- latest status / event count
- consecutive failure count
- method, error, candidate/valid counts, rejection reasons

## Automated maintenance issues
If a source is `FAIL` or `EMPTY_UNVERIFIED` for **3 consecutive daily runs**, the scraper (when run in Actions with `GITHUB_TOKEN`) opens or updates one issue:
**Title**: `[CPD Source] <source name> needs maintenance`

Issue body includes URL, status, method, last success, consecutive failures, diagnostics.

When the source recovers (`OK_WITH_EVENTS` or `VERIFIED_EMPTY`), the open maintenance issue is closed.

## Manual events
Add objects to `manual.json`. They are preserved across runs if the date is still upcoming.

## Cloudflare fallback
Optional. Set secrets `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_AI_TOKEN` in repo Settings → Secrets. Used only for ambiguous classification. If unavailable or quota exceeded, deterministic rules are used.

## Recovering a failed deployment
1. Check Actions run logs.
2. If `events.json` was not updated, previous healthy data is retained.
3. Fix parser / source URL if needed.
4. Re-run workflow.

## events.json schema
```json
{
  "updated": "ISO-8601 HKT",
  "status": [ { "source": "...", "status": "OK_WITH_EVENTS|VERIFIED_EMPTY|EMPTY_UNVERIFIED|FAIL", "n": 0, "method": "...", "raw_candidates": 0, "rejects": {} } ],
  "events": [ { "id", "name", "org", "date", "time", "hrs", "hrs_est", "hrs_source", "type", "disc", "url", "region", "online", "free", "source", "sources", "group", "auto" } ]
}
```

## Scrapling Shadow Pilot (retired)

The isolated Scrapling Shadow scheduled pilot ran from **2026-11-16** to **2026-11-30** (Asia/Hong_Kong). A read-only final audit was issued **2026-11-30 08:44 Asia/Hong_Kong** after **14 complete GitHub Actions observation days** (2026-11-16 through 2026-11-29). No source was migrated to Scrapling. Production parsers, Playwright, requests, and BeautifulSoup were left unchanged. The shadow path did not write `events.json` or `source_health.json`, and did not deploy Pages (isolation held).

**Migration decisions:** CIC: **NO_GO**. HKIE CPD: **NO_GO**. HKGBC: **NO_GO**.

**Reasons (summary of the delivered audit):**
- CIC live shadow extracted 0 events every day and did not recover production empty runs; production Playwright did.
- HKIE CPD shadow was precise (10/10 title/date/URL daily) but added no material reliability over the existing production parser. The separate HKIE CPD production canary had already selected legacy (`hkie-cpd`) with reason `no_material_benefit` and recommendation `KEEP_CANARY`.
- HKGBC over-extracted about 900 extra live candidates versus the production listing cap of 40, and synthetic adaptive drift/decoy tests produced false positives.
- No real official-website DOM drift occurred during the observation period.
- No confirmed production miss was recovered by Scrapling.

**Retirement:** The scheduled workflow `.github/workflows/scrapling-shadow.yml` was removed so the pilot will not run on a schedule. Official and DOM-drift fixtures, plus optional local regression tests, are preserved under `scraper/shadow/` and `scraper/fixtures/`. Those tests are not run by a scheduled Actions job and must not require a scheduled Scrapling install.

The separate HKIE CPD production canary remains in place. It applies only to the HKIE CPD Calendar (`hkie-cpd`). The official HKIE Events `eventlist` API (`hkie-eventlist+detail`) is a different source and does not make the CPD canary redundant. Rollback remains `HKIE_SCRAPLING_CANARY=false`.

## Hours evidence
- `hrs_est=false` and `hrs_source=organiser`: official / organiser-stated CPD hours.
- `hrs_est=true` and `hrs_source=duration`: estimated from event start/end time. Never treat duration alone as confirmed CPD hours.
- `hrs` missing and `hrs_source=not_stated`: no usable hours evidence.
- `hrs_est` remains the backward-compatible official vs estimated flag.

## Confirmed-duplicate metadata merge
Duplicate *detection* stays conservative (same date, same normalised organisation, title similarity ≥ 0.90, and a strong signal). After identity is confirmed, the survivor is built with field-level best evidence (title, time, venue, mode, official hours, discipline union, registration, sources, free/paid). Bounded diagnostics may appear as `merged_sources`, `merged_fields`, and `merge_conflicts`. Do not loosen matching thresholds to force a merge.

## CIC i-Club newsletter pilot
Mailbox ingestion is **not** authorised. The isolated fixture pilot remains the only path. As of the 2026-12-02 consolidation review, only one real sanitized i-Club message was available on the box (CIExpo 2026 Main Stage). Five of the six named real `.msg` fixtures were still missing, so the recommendation remains **MORE_FIXTURES**. Do not write newsletter results into `events.json`.

## 2026-12-02 consolidation notes
- Scraper fixture tests are pinned to an explicit `REFERENCE_TODAY` of 2026-11-01 (Asia/Hong_Kong) via `clean(..., today=)` so they do not fail merely because the real calendar date moves. Production still uses the real Hong Kong date when `today` is omitted.
- Optional Scrapling tests must **SKIP** when Scrapling is not installed. Do not reinstall Scrapling into normal production Actions just to satisfy retired experimental tests. The HKIE CPD canary remains retained.
- A Civil Corporate Member re-audit after these data-quality changes found that unrelated events did **not** dominate the current Top 5. Simulated Civil ranking bonuses were **not** implemented and must not be applied without a separate authorisation.

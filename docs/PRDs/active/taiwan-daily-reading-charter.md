# Project Charter (專案章程): Taiwan Daily Reading

- **Owner:** CEO
- **Active WIP Slot:** 1 of 1 (`PERSONAL_PROFILE.yaml`)
- **Task Classification:** `AGENT`
- **CEO Approval:** Approved in OpenCode clarification flow on 2026-12-07
- **Phase 0 Gate:** `python3 guardrail_gate.py` → `[PGS v1 PASS]`

## Pre-Flight Checklist (起飛前檢查清單)

- [x] **Goal:** Taiwan news and local weather are available in one Burmese-language daily reading page.
- [x] **Problem:** The CEO needs one simple place for a daily Taiwan briefing instead of checking many sites.
- [x] **Success Metric:** Ten current, deduplicated stories; persistent read state; 08:00 reminder; current and seven-day weather for 臺中市北區; verified tests.
- [x] **DIY / BUY / AGENT / DELEGATE:** Use `AGENT` with public RSS/API services rather than building a news or weather data provider.
- [x] **WIP Limit:** This is the only active project slot.
- [x] **Time-Box:** Implement the smallest complete milestone before optional refinements.
- [x] **Protected Data:** No writes to `data/**`, `backups/**`, `migrations/**`, `*.db`, `*.sqlite*`, `*.sql`, or `.env*`.

## 1. Goal (目標 — ရည်ရွယ်ချက်)

- **Primary Goal:** Deliver a responsive Burmese-language website that aggregates ten recent Taiwan stories across seven requested categories and shows weather for 臺中市北區.
- **Success Metric (成功指標):** The website loads real RSS and Open-Meteo data, presents at most ten sorted/deduplicated stories with working source links, persists read progress locally, schedules an 08:00 Asia/Taipei browser reminder while open, and surfaces missed reminders on return.

## 2. Scope (範圍 — ပါဝင်မည့်အရာများ)

- **In-Scope:**
  - Isolated `taiwan_daily/` FastAPI application and browser frontend.
  - Technology, media, government, music, AI, cybersecurity, and student news queries.
  - Burmese interface and best-effort Burmese story translation using approved `gemini-3.1-flash-lite` as primary and MyMemory as backup, with an honest original-text fallback.
  - Gemini API key loaded from `.env` via `GEMINI_API_KEY`; sent only in `x-goog-api-key` and never printed or logged.
  - Read/unread state in browser `localStorage`; no account or database.
  - Browser notification permission and 08:00 Asia/Taipei reminder while the page is open.
  - Current and seven-day weather for 臺中市北區: WeatherAPI.com primary with Open-Meteo backup; WeatherAPI authentication is CEO-approved for backend query parameters only.
  - WorldNewsAPI primary news using `x-api-key`, with Google News RSS backup.
  - CSS animated weather icons with static reduced-motion behavior.
  - CEO-approved active SQLite translated-news cache at `instance/taiwan_daily.sqlite3`, created lazily with URL+language deduplication and non-blocking database failure behavior.
  - Unit/API tests using mocked external HTTP responses.
  - Honest loading, empty, stale-data, and service-error states.

## 3. Non-Goals (非目標 — ဤအဆင့်တွင် မလုပ်မည့်အရာများ)

- **Out-of-Scope (Scope Creep ကာကွယ်ရန်):**
  - School announcement integration; reserved for a later CEO-approved phase.
  - Active PostgreSQL and SQLite→PostgreSQL reconnect sync; storage protocol is prepared now for the next approved phase.
  - Publisher-name and full-article translation; explicitly deferred by the CEO.
  - User accounts, cloud sync, databases, push servers, or notifications while the browser is fully closed.
  - Scraping pages that disallow automated access.
  - Production DB schema changes without CEO approval.

## 4. Constraints, Time-Box & Risks

- **Time-Box:** 2 hours per milestone (`perfectionism.time_box_hours`).
- **Protected Paths:** `data/**`, `backups/**`, `migrations/**`, `*.db`, `*.sqlite*`, `*.sql`, `.env*`.
- **Key Risks & Mitigation:**
  - RSS/translation/weather outage → retain clear errors and never invent articles or forecasts.
  - Translation unavailable → label and show the original headline instead of claiming a Burmese translation.
  - Browser closed at reminder time → show a missed-reading reminder on the next visit; do not claim background push support.
  - Duplicate or old stories → normalize links, deduplicate, parse publication dates, sort newest first, and cap at ten.

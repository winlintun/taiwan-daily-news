# Taiwan Daily Reading — ထိုင်ဝမ် နေ့စဉ်သတင်း

A personal, Burmese-language daily reading website for Taiwan news and weather in **臺中市北區**.

## Features

- Ten newest deduplicated stories from seven Taiwan news queries: technology, media, government, music, AI, cybersecurity, and students. WorldNewsAPI is primary and Google News RSS is the backup.
- Traditional Chinese headlines translated into Burmese.
  - Primary: `gemini-3.1-flash-lite` through the Gemini API.
  - Approved backup: MyMemory.
  - If both fail, the original headline is shown with an honest translation warning.
- Read/unread progress stored only in the current browser with `localStorage`.
- Daily reminder at **08:00 Asia/Taipei**. Browser notifications work while the site is open; a missed reminder appears when the user returns.
- Current weather and a seven-day forecast from WeatherAPI.com with Open-Meteo backup, plus an official CWA link.
- CSS animated sun, cloud, rain, fog, snow, and thunder icons; animations stop when reduced motion is requested.
- Burmese titles and summaries are cached in `instance/taiwan_daily.sqlite3` using URL+language deduplication. Cache reuse reduces translation API calls, and SQLite failures do not block news reading.
- No account, tracking pixel, generated article, or school integration.

## Setup

From the repository root:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

Set the real key locally in `.env` (never paste it into chat or commit it):

```dotenv
GEMINI_API_KEY=your_real_key_here
WORLD_NEWS_API_KEY=your_worldnewsapi_key_here
WEAHTER_API_KEY=your_weatherapi_key_here
```

Optional model override:

```dotenv
TAIWAN_DAILY_GEMINI_MODEL=gemini-3.1-flash-lite
```

The Gemini key is sent only in the `x-goog-api-key` request header, and the WorldNewsAPI key uses `x-api-key`. WeatherAPI.com supports query-parameter authentication only; its key remains on the backend and is never sent to browser JavaScript or written to application logs. If any provider is absent or fails, its approved backup is used. WeatherAPI plans returning fewer than seven days fall back to Open-Meteo so the seven-day contract remains intact.

## Run

```bash
.venv/bin/python -m uvicorn taiwan_daily.app:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000** in a browser. Browser notification permission requires localhost or HTTPS.

## Test and quality checks

```bash
.venv/bin/python -m pytest tests/test_taiwan_daily.py -q
.venv/bin/python -m ruff check taiwan_daily tests/test_taiwan_daily.py
.venv/bin/python -m mypy taiwan_daily
.venv/bin/python -m bandit -q -r taiwan_daily
node --check taiwan_daily/static/app.js
```

External HTTP responses are mocked in unit tests. Live API checks are performed separately so tests never need the real API key.

## Storage

SQLite uses Python's standard library and is created lazily on the first live news fetch. Tests always use temporary database files. Existing rows are never overwritten: saving the same URL and language again is a no-op. A storage protocol is present for the next CEO-approved PostgreSQL phase.

## Later phase

- PostgreSQL primary storage using `DATABASE_URL`, with SQLite→PostgreSQL reconnect synchronization.
- Publisher-name and full-article translation, deferred by the CEO.
- School announcements are intentionally excluded. A school website URL and a new CEO-approved directive are required before that integration begins.

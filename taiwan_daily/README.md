# Taiwan Daily Reading — ထိုင်ဝမ် နေ့စဉ်သတင်း

A personal, Burmese-language daily reading website for Taiwan news and weather in **臺中市北區**.

## Features

- Ten newest deduplicated stories from seven Taiwan news queries: technology, media, government, music, AI, cybersecurity, and students. WorldNewsAPI is primary with sequential pacing, HTTP `429` retry, early stop on `401`/`402`/`403`, and automatic per-category Google News RSS fallback so no topic is dropped.
- Traditional Chinese headlines, summaries, and full source pages translated into Burmese:
  - **Primary (Auto-Translate):** Local `llama-server` (`LocalLlamaTranslator`, ported from `winlintun/my-news-reader`) at `http://127.0.0.1:9931/v1/chat/completions` with `/v1/models` health detection. When **`Hy-MT3-1.8B-Q8_0.gguf`** is running, all fetched posts are automatically translated (both title/summary and full source pages in the background) and saved to SQLite (`INSERT OR IGNORE`). When not running, `LocalLlamaTranslator` is skipped immediately and the default fallback chain is used.
  - **Fallback 1:** `gemini-3.1-flash-lite` through the Gemini API.
  - **Fallback 2:** MyMemory.
  - If all providers fail, the original headline is shown with an honest translation warning.
- **Full Source Page Translation (`POST /api/news/translate-page`):** Extracts clean article paragraphs from the source news page (ignoring scripts, nav, and footer; rejecting private/local SSRF targets), translates them into Burmese, and displays them in a responsive inline reader for Android phone, iPad, and Desktop.
- **Saved Translations Archive Page (`/translated` & `GET /api/news/translated?limit=20`):** Dedicated responsive re-read page linked from the main topbar displaying the latest 20 translated posts stored in SQLite (read-only), with search filtering, expandable full Burmese article reader, and original Chinese toggle.
- **Health Checks:** Both `GET /health` and `GET /api/health` return `200 OK` (`{"status": "ok"}`).
- Read/unread progress stored only in the current browser with `localStorage`.
- Daily reminder at **08:00 Asia/Taipei**. Browser notifications work while the site is open; a missed reminder appears when the user returns.
- Current weather and a seven-day forecast from WeatherAPI.com with Open-Meteo backup, plus an official CWA link.
- CSS animated sun, cloud, rain, fog, snow, and thunder icons; animations stop when reduced motion is requested.
- Burmese titles, summaries (`translated_news`), and full translated source pages (`translated_pages`) are persisted in `instance/taiwan_daily.sqlite3` using canonical URL + language deduplication (`INSERT OR IGNORE`, never overwriting existing rows). Cache reuse avoids redundant fetches and translation calls, and SQLite failures do not block news reading.
- No account, tracking pixel, generated article, or school integration.

## Setup

From the repository root:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

Set the real keys locally in `.env` using `KEY=VALUE` syntax (use `=`, not `:`, and never paste keys into chat or commit `.env`):

```dotenv
GEMINI_API_KEY=your_real_key_here
WORLD_NEWS_API_KEY=your_worldnewsapi_key_here
WEAHTER_API_KEY=your_weatherapi_key_here
```

Optional local `llama-server` and Gemini model overrides:

```dotenv
TAIWAN_DAILY_LLAMA_ENDPOINT=http://127.0.0.1:9931/v1/chat/completions
TAIWAN_DAILY_LLAMA_MODEL=Hy-MT3-1.8B
TAIWAN_DAILY_AUTO_TRANSLATE_MODEL=Hy-MT3-1.8B-Q8_0.gguf
TAIWAN_DAILY_GEMINI_MODEL=gemini-3.1-flash-lite
```

The Gemini key is sent only in the `x-goog-api-key` request header, and the WorldNewsAPI key uses `x-api-key`. WeatherAPI.com supports query-parameter authentication only; its key remains on the backend and is never sent to browser JavaScript or written to application logs. If any provider is absent or fails, its approved backup is used. WeatherAPI plans returning fewer than seven days fall back to Open-Meteo so the seven-day contract remains intact.

## Run

1. Start your local translation model server (optional; falls back to Gemini -> MyMemory if stopped), e.g. using `run-llama.sh` from `winlintun/my-news-reader` on port `9931`.
2. Start the website server from the repository root:

```bash
# Localhost only
.venv/bin/python -m uvicorn taiwan_daily.app:app --host 127.0.0.1 --port 8000

# Home Linux Server LAN access (Android phone / iPad / Desktop on the same Wi-Fi)
.venv/bin/python -m uvicorn taiwan_daily.app:app --host 0.0.0.0 --port 8000
```

Open **http://127.0.0.1:8000** (or `http://<linux-server-lan-ip>:8000`) in a browser, and visit **/translated** to re-read the latest 20 saved translated posts. Keep the website on port `8000` and `llama-server` on port `9931` so ports do not conflict. Browser notification permission requires localhost or HTTPS.

## Test and quality checks

```bash
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/ruff check taiwan_daily tests/test_taiwan_daily.py tests/test_taiwan_daily_storage.py
.venv/bin/mypy taiwan_daily
.venv/bin/bandit -q -r taiwan_daily
node --check taiwan_daily/static/app.js && node --check taiwan_daily/static/translated.js
```

External HTTP responses are mocked in unit tests. Live API checks are performed separately so tests never need the real API key.

## Storage

SQLite uses Python's standard library and is created lazily on the first live news fetch or source-page translation. Tests always use temporary database files. Two immutable tables are maintained in `instance/taiwan_daily.sqlite3`:
- `translated_news` — cached Burmese titles and summaries keyed by `(url, language)`.
- `translated_pages` — cached full-page original/Burmese article paragraphs keyed by `(url, language)`.

Existing rows are never overwritten (`INSERT OR IGNORE`): saving the same URL and language again is a no-op. A storage protocol (`ArticleStorage`) is present for the next CEO-approved PostgreSQL phase.

## Later phase

- PostgreSQL primary storage using `DATABASE_URL`, with SQLite→PostgreSQL reconnect synchronization.
- Publisher-name translation, deferred by the CEO.
- School announcements are intentionally excluded. A school website URL and a new CEO-approved directive are required before that integration begins.

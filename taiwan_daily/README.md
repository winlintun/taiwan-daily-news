# Taiwan Daily Reading — ထိုင်ဝမ် နေ့စဉ်သတင်း

A personal, Burmese-language daily reading website for Taiwan news and weather in **臺中市北區**.

## Features

- Ten newest deduplicated stories from six Taiwan external news queries (technology, media, government, music, AI, cybersecurity) plus `student` announcements sourced **exclusively** from **國立臺中科技大學 (NUTC)**. WorldNewsAPI is primary with sequential pacing, HTTP `429` retry, early stop on `401`/`402`/`403`, and automatic per-category Google News RSS fallback.
- **10-Minute Auto-Cleaning Cache (`快取自動清除`):** Fetched news and school responses are cached in memory for **10 minutes (`600s`)** and automatically cleared by a background timer once the 10-minute TTL expires (without deleting saved SQLite translations).
- **Translation Animations (`翻譯動畫`):** Spinner + shimmer skeleton loading animations appear during initial fetch, manual full-page translation, and background auto-translation (live status via `GET /api/news/translate-status` and `GET /api/school/translate-status`).
- **On-Demand 1-Hour `llama-server` Lifecycle (`定時啟停管理`):** `LlamaServerManager` (`taiwan_daily/llama_manager.py`) automatically starts `llama-server` (`TAIWAN_DAILY_LLAMA_START_CMD`) when a user opens `/`, `/school`, or `/translated`, keeps it running for **1 hour (`3600s`)**, shuts it down automatically after 1 hour, and restarts it with a fresh 1-hour timer when the user opens a page again (`GET /api/llama/status`).
- Traditional Chinese headlines, summaries, and full source pages translated into Burmese:
  - **Primary (Auto-Translate):** Local `llama-server` (`LocalLlamaTranslator`, ported from `winlintun/my-news-reader`) at `http://127.0.0.1:9931/v1/chat/completions` with `/v1/models` health detection. When **`Hy-MT3-1.8B-Q8_0.gguf`** is running, all fetched news and school posts are automatically translated (both title/summary and full source pages in the background) and saved to SQLite (`INSERT OR IGNORE`). When not running, `LocalLlamaTranslator` is skipped immediately and the default fallback chain is used.
  - **Fallback 1:** `gemini-3.1-flash-lite` through the Gemini API.
  - **Fallback 2:** MyMemory.
  - If all providers fail, the original headline is shown with an honest translation warning.
- **School Announcements Page (`/school` & `GET /api/school/news`):** Crawls NUTC official sites (`student.nutc.edu.tw`, `ga.nutc.edu.tw`, `www.nutc.edu.tw`, `csie.nutc.edu.tw`, `oia.nutc.edu.tw`, `wit.nutc.edu.tw`, `aca.nutc.edu.tw`) and Rpage category feeds with balanced topic selection across `課程`, `學費`, `宿舍`, `宿舍加點`, `獎學金`, and `活動`, plus background full-page auto-translation into SQLite.
- **Full Source Page Translation (`POST /api/news/translate-page`):** Extracts clean article paragraphs from the source news/school page (ignoring scripts, nav, and footer; rejecting private/local SSRF targets), translates them into Burmese, and displays them in a responsive inline reader for Android phone, iPad, and Desktop.
- **Saved Translations Archive Page (`/translated` & `GET /api/news/translated?limit=20`):** Dedicated responsive re-read page linked from the main topbar displaying **only finished full-page Burmese translations** stored in SQLite (`translated_pages`), with search filtering, expandable full Burmese article reader, and original Chinese toggle.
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
TAIWAN_DAILY_LLAMA_START_CMD=/path/to/run-llama.sh
TAIWAN_DAILY_LLAMA_RUN_SECONDS=3600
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

Open **http://127.0.0.1:8000** (or `http://<linux-server-lan-ip>:8000`) in a browser, and visit **/translated** or **/school**. Keep the website on port `8000` and `llama-server` on port `9931` so ports do not conflict. Browser notification permission requires localhost or HTTPS.

## Docker Development on Ubuntu Linux Server + Cloudflare Tunnel

The repository includes `Dockerfile`, `docker-compose.yml`, and `.dockerignore` configured for Ubuntu Linux Server development behind **Cloudflare Tunnel**:

1. Ensure `.env` exists at the repository root (copy from `.env.example` and add your keys).
2. Build and start the development container (live code reload + persistent `./instance` SQLite volume):

```bash
docker compose up -d --build
docker compose logs -f taiwan-daily
```

3. Verify local health on the Ubuntu server:

```bash
curl http://127.0.0.1:8000/health
# {"status":"ok"}
```

4. **Cloudflare Tunnel → Add Route:**
   - The container binds strictly to `127.0.0.1:8000:8000` so port `8000` is never exposed directly to the public internet.
   - In **Cloudflare Zero Trust Dashboard → Networks → Tunnels → Select your Tunnel → Public Hostname → Add a public hostname (Add Route)**:
     - **Subdomain / Domain:** e.g. `news.yourdomain.com`
     - **Service Type:** `HTTP`
     - **URL:** `127.0.0.1:8000`
   - `uvicorn` runs with `--proxy-headers --forwarded-allow-ips=*` to respect Cloudflare Tunnel proxy headers.
   - To reach a host-running `llama-server` (port `9931`) from inside Docker, `docker-compose.yml` configures `host.docker.internal:host-gateway` and sets `TAIWAN_DAILY_LLAMA_ENDPOINT=http://host.docker.internal:9931/v1/chat/completions` by default.

5. Stop the container when finished:

```bash
docker compose down
```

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

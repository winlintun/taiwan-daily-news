#!/usr/bin/env python3
"""Manual CLI to translate latest Taiwan news with local Ollama and save to SQLite + PostgreSQL."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from harness.env_loader import load_dotenv_file
from taiwan_daily.local_translator import LocalLlamaTranslator
from taiwan_daily.news import (
    NewsService,
    _normal_url,
    _validate_source_page_url,
    extract_source_page_paragraphs,
    select_latest_articles,
)
from taiwan_daily.storage import PostgresOllamaNewsStore, SQLiteStorage, build_postgres_dsn

logger = logging.getLogger(__name__)
DEFAULT_OLLAMA_BASE = "http://127.0.0.1:9931/v1"
DEFAULT_OLLAMA_API_KEY = "ollama"


def resolve_ollama_config(env: Mapping[str, str] | None = None) -> dict[str, str | None]:
    """Resolve Ollama OpenAI-compatible settings matching sagar_ollama_server.sh."""
    source = os.environ if env is None else env
    endpoint = (
        str(
            source.get("OPENAI_BASE_URL")
            or source.get("TAIWAN_DAILY_OLLAMA_ENDPOINT")
            or DEFAULT_OLLAMA_BASE
        ).strip()
        or DEFAULT_OLLAMA_BASE
    )
    api_key = str(source.get("OPENAI_API_KEY") or DEFAULT_OLLAMA_API_KEY).strip()
    model = str(source.get("OPENAI_MODEL") or "").strip() or None
    return {
        "endpoint": endpoint,
        "api_key": api_key or DEFAULT_OLLAMA_API_KEY,
        "model": model,
    }


def _normalize_completions_endpoint(endpoint: str) -> str:
    cleaned = endpoint.strip().rstrip("/")
    if cleaned.endswith("/chat/completions"):
        return cleaned
    if cleaned.endswith("/v1"):
        return f"{cleaned}/chat/completions"
    return f"{cleaned}/v1/chat/completions"


def _models_url(endpoint: str) -> str:
    cleaned = endpoint.strip().rstrip("/")
    if cleaned.endswith("/v1/chat/completions"):
        return cleaned[: -len("/chat/completions")] + "/models"
    if cleaned.endswith("/v1"):
        return f"{cleaned}/models"
    return f"{cleaned}/v1/models"


def _ps_url(endpoint: str) -> str:
    cleaned = endpoint.strip().rstrip("/")
    if cleaned.endswith("/v1/chat/completions"):
        return cleaned[: -len("/v1/chat/completions")] + "/api/ps"
    if cleaned.endswith("/v1"):
        return cleaned[: -len("/v1")] + "/api/ps"
    return f"{cleaned}/api/ps"


_PREFERRED_MODEL_TOKENS = (
    "gemma4",
    "gemma-4",
    "translategemma",
    "hy-mt",
    "hunyuan-mt",
    "qwen3",
    "qwen2.5",
)


def _select_preferred_model(model_ids: list[str]) -> str | None:
    if not model_ids:
        return None
    for token in _PREFERRED_MODEL_TOKENS:
        for model_id in model_ids:
            if token in model_id.lower():
                return model_id
    return model_ids[0]


async def detect_ollama_model(client: httpx.AsyncClient, endpoint: str) -> str:
    """Prefer currently loaded Ollama model via GET /api/ps, then preferred /v1/models."""
    ps_candidates = [_ps_url(endpoint)]
    ollama_base = str(os.getenv("OLLAMA_BASE_URL") or "").strip()
    if ollama_base:
        candidate = _ps_url(ollama_base)
        if candidate not in ps_candidates:
            ps_candidates.append(candidate)

    for ps_url in ps_candidates:
        try:
            ps_response = await client.get(ps_url, timeout=5.0)
            if ps_response.status_code == 200:
                ps_payload = ps_response.json()
                running = ps_payload.get("models") if isinstance(ps_payload, dict) else None
                if isinstance(running, list):
                    for entry in running:
                        if isinstance(entry, dict):
                            name = str(entry.get("name") or entry.get("model") or "").strip()
                            if name:
                                return name
        except (httpx.HTTPError, OSError, TimeoutError, ValueError, TypeError):
            continue

    response = await client.get(_models_url(endpoint), timeout=10.0)
    response.raise_for_status()
    payload = response.json()
    models = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(models, list):
        model_ids = [
            str(entry["id"]).strip()
            for entry in models
            if isinstance(entry, dict) and str(entry.get("id") or "").strip()
        ]
        chosen = _select_preferred_model(model_ids)
        if chosen:
            return chosen
    raise RuntimeError(
        f"No active model found at {_models_url(endpoint)}. Start your Ollama model first."
    )


async def translate_and_save_latest_news(
    *,
    endpoint: str = DEFAULT_OLLAMA_BASE,
    model: str | None = None,
    api_key: str = DEFAULT_OLLAMA_API_KEY,
    limit: int = 10,
    timeout_seconds: float = 180.0,
    max_retries: int = 2,
    retry_delay_seconds: float = 2.0,
    cooldown_seconds: float = 0.5,
    translate_source_pages: bool = True,
    force: bool = False,
    news_service: NewsService | None = None,
    sqlite_storage: SQLiteStorage | None = None,
    postgres_store: Any | None = None,
    client: httpx.AsyncClient | None = None,
    progress_callback: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """Fetch latest Taiwan news, translate via local Ollama, and save to SQLite & PostgreSQL."""
    load_dotenv_file(ROOT_DIR / ".env")
    storage = sqlite_storage or SQLiteStorage(ROOT_DIR / "instance" / "taiwan_daily.sqlite3")
    service = news_service or NewsService(storage=storage)

    def _emit(message: str) -> None:
        if progress_callback is not None:
            progress_callback(message)

    pg_store = postgres_store
    if pg_store is None:
        pg_dsn = build_postgres_dsn()
        if pg_dsn:
            pg_store = PostgresOllamaNewsStore(pg_dsn)

    async def _run(active_client: httpx.AsyncClient) -> dict[str, Any]:
        active_model = (model or "").strip() or await detect_ollama_model(active_client, endpoint)
        completions_url = _normalize_completions_endpoint(endpoint)
        _emit(f"[Ollama Translate] Model: {active_model} | Endpoint: {completions_url}")
        translator = LocalLlamaTranslator(
            active_client,
            endpoint=completions_url,
            model=active_model,
            auto_detect_model=False,
            max_retries=max_retries,
            retry_delay_seconds=retry_delay_seconds,
        )

        _emit("[Ollama Translate] Fetching latest Taiwan news...")
        raw_articles, errors, provider = await service._fetch_articles(active_client)
        selected = select_latest_articles(raw_articles, limit=max(1, int(limit)))
        total = len(selected)
        _emit(f"[Ollama Translate] Fetched {total} articles via {provider}")

        existing_news_by_url: dict[str, dict[str, Any]] = {}
        pg_news_urls: set[str] = set()
        pg_page_urls: set[str] = set()
        sqlite_page_urls: set[str] = set()
        pg_reachable = False
        if not force:
            selected_urls = [_normal_url(a.url) for a in selected if a.url]
            if pg_store is not None:
                pg_lister = getattr(pg_store, "list_ollama_news", None)
                if callable(pg_lister):
                    try:
                        for row in pg_lister(limit=200, language="my"):
                            key = _normal_url(str(row.get("url") or ""))
                            if key:
                                pg_news_urls.add(key)
                                existing_news_by_url[key] = row
                        pg_reachable = True
                    except (RuntimeError, OSError, ValueError, TypeError):
                        pg_reachable = False
                pg_has = getattr(pg_store, "has_translated_pages", None)
                if callable(pg_has) and selected_urls and pg_reachable:
                    try:
                        pg_page_urls.update(pg_has(selected_urls, "my"))
                    except (RuntimeError, OSError, ValueError, TypeError):
                        pass
            sqlite_lister = getattr(storage, "list_ollama_news", None)
            if callable(sqlite_lister):
                try:
                    for row in sqlite_lister(limit=200, language="my"):
                        key = _normal_url(str(row.get("url") or ""))
                        if key and key not in existing_news_by_url:
                            existing_news_by_url[key] = row
                except (RuntimeError, OSError, ValueError, TypeError):
                    pass
            sqlite_has = getattr(storage, "has_translated_pages", None)
            if callable(sqlite_has) and selected_urls:
                try:
                    sqlite_page_urls.update(sqlite_has(selected_urls, "my"))
                except (RuntimeError, OSError, ValueError, TypeError):
                    pass

        translated_rows: list[dict[str, Any]] = []
        pages_saved_sqlite = 0
        pages_saved_postgres = 0
        skipped_existing = 0
        now_iso = datetime.now(UTC).isoformat()
        for idx, article in enumerate(selected, start=1):
            article_key = _normal_url(article.url)
            existing_row = None if force else existing_news_by_url.get(article_key)
            in_target_news = (
                (article_key in pg_news_urls)
                if (pg_reachable and not force)
                else (existing_row is not None)
            )
            in_target_pages = (
                (article_key in pg_page_urls)
                if (pg_reachable and not force)
                else (not force and article_key in sqlite_page_urls)
            )
            if in_target_news and (not translate_source_pages or in_target_pages):
                skipped_existing += 1
                _emit(f"[{idx}/{total}] Already translated (skipped): {article.original_title}")
                continue

            # If local SQLite already has the full translated page but PostgreSQL is missing it,
            # sync directly to PostgreSQL without calling Ollama again.
            if (
                not force
                and translate_source_pages
                and pg_reachable
                and pg_store is not None
                and article_key in sqlite_page_urls
                and article_key not in pg_page_urls
            ):
                cached_sqlite_page = storage.get_translated_page(article_key, "my")
                if cached_sqlite_page is not None:
                    pg_page_saver = getattr(pg_store, "save_translated_page", None)
                    if callable(pg_page_saver):
                        try:
                            if pg_page_saver(
                                url=article_key,
                                language="my",
                                original_title=cached_sqlite_page["original_title"]
                                or article.original_title,
                                translated_title=cached_sqlite_page["translated_title"]
                                or str((existing_row or {}).get("title") or article.original_title),
                                original_content=cached_sqlite_page["original_content"],
                                translated_content=cached_sqlite_page["translated_content"],
                                translator_model=cached_sqlite_page["translator_model"]
                                or active_model,
                            ):
                                pages_saved_postgres += 1
                                _emit(
                                    f"[{idx}/{total}] Synced saved page SQLite -> PostgreSQL: "
                                    f"{article.original_title}"
                                )
                        except (RuntimeError, OSError, ValueError, TypeError) as exc:
                            _emit(
                                f"[{idx}/{total}] PostgreSQL page sync failed ({type(exc).__name__})"
                            )
                    first_burmese = next(
                        (
                            p.strip()
                            for p in cached_sqlite_page["translated_content"].split("\n\n")
                            if p.strip()
                        ),
                        "",
                    )
                    first_orig = next(
                        (
                            p.strip()
                            for p in cached_sqlite_page["original_content"].split("\n\n")
                            if p.strip()
                        ),
                        "",
                    )
                    translated_rows.append(
                        {
                            "url": article.url,
                            "article_id": article.id,
                            "original_title": article.original_title,
                            "translated_title": cached_sqlite_page["translated_title"]
                            or str((existing_row or {}).get("title") or article.original_title),
                            "original_summary": (article.original_summary or "").strip()
                            or first_orig,
                            "translated_summary": str((existing_row or {}).get("summary") or "").strip()
                            or first_burmese,
                            "source": article.source,
                            "category": article.category,
                            "published_at": article.published_at.isoformat(),
                            "provider": provider,
                            "translator_model": cached_sqlite_page["translator_model"]
                            or active_model,
                            "translated_at": now_iso,
                        }
                    )
                    continue

            if existing_row is not None and str(existing_row.get("title") or "").strip():
                translated_title = str(existing_row["title"]).strip()
                _emit(f"[{idx}/{total}] Title already saved (reused): {translated_title}")
            else:
                _emit(f"[{idx}/{total}] Translating title: {article.original_title}")
                started = time.monotonic()
                try:
                    translated_title = await translator(article.original_title)
                except (httpx.HTTPError, OSError, TimeoutError, ValueError, TypeError) as exc:
                    reason = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
                    logger.warning("Title translation skipped for %s: %s", article.id, reason)
                    _emit(f"[{idx}/{total}] SKIPPED title ({reason})")
                    continue
                elapsed = time.monotonic() - started
                _emit(f"[{idx}/{total}] Title OK ({elapsed:.1f}s): {translated_title}")

            translated_summary = ""
            original_summary = (article.original_summary or "").strip()
            if original_summary:
                if cooldown_seconds > 0:
                    await asyncio.sleep(cooldown_seconds)
                _emit(f"[{idx}/{total}] Translating summary...")
                sum_started = time.monotonic()
                try:
                    translated_summary = await translator(original_summary)
                except (httpx.HTTPError, OSError, TimeoutError, ValueError, TypeError) as exc:
                    reason = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
                    logger.warning("Summary translation skipped for %s: %s", article.id, reason)
                    _emit(f"[{idx}/{total}] Summary skipped ({reason})")
                else:
                    sum_elapsed = time.monotonic() - sum_started
                    _emit(f"[{idx}/{total}] Summary OK ({sum_elapsed:.1f}s)")

            if translate_source_pages and article.url:
                try:
                    validated_url = _validate_source_page_url(article.url)
                    canonical_url = _normal_url(validated_url)
                    _emit(f"[{idx}/{total}] Fetching source text: {canonical_url}")
                    try:
                        page_resp = await active_client.get(
                            validated_url, follow_redirects=True, timeout=25.0
                        )
                    except (httpx.ConnectTimeout, httpx.ConnectError):
                        if not validated_url.startswith("http://"):
                            raise
                        https_url = "https://" + validated_url[len("http://") :]
                        page_resp = await active_client.get(
                            https_url, follow_redirects=True, timeout=25.0
                        )
                    page_resp.raise_for_status()
                    paragraphs = extract_source_page_paragraphs(page_resp.text)
                except (httpx.HTTPError, OSError, TimeoutError, ValueError, TypeError) as exc:
                    paragraphs = []
                    _emit(f"[{idx}/{total}] Source fetch skipped ({type(exc).__name__})")

                if paragraphs:
                    translated_paragraphs: list[str] = []
                    translated_ok = 0
                    p_total = len(paragraphs)
                    for p_idx, paragraph in enumerate(paragraphs, start=1):
                        if cooldown_seconds > 0:
                            await asyncio.sleep(cooldown_seconds)
                        p_started = time.monotonic()
                        try:
                            burmese_para = await translator(paragraph)
                            translated_paragraphs.append(burmese_para)
                            translated_ok += 1
                            p_elapsed = time.monotonic() - p_started
                            _emit(f"[{idx}/{total}] Source [{p_idx}/{p_total}] OK ({p_elapsed:.1f}s)")
                        except (
                            httpx.HTTPError,
                            OSError,
                            TimeoutError,
                            ValueError,
                            TypeError,
                        ) as exc:
                            translated_paragraphs.append(paragraph)
                            _emit(
                                f"[{idx}/{total}] Source [{p_idx}/{p_total}] skipped ({type(exc).__name__})"
                            )
                    if translated_ok > 0:
                        original_content = "\n\n".join(paragraphs)
                        translated_content = "\n\n".join(translated_paragraphs)
                        if not translated_summary:
                            translated_summary = translated_paragraphs[0]
                            original_summary = original_summary or paragraphs[0]
                        if storage.save_translated_page(
                            url=canonical_url,
                            language="my",
                            original_title=article.original_title,
                            translated_title=translated_title,
                            original_content=original_content,
                            translated_content=translated_content,
                            translator_model=active_model,
                        ):
                            pages_saved_sqlite += 1
                        if pg_store is not None:
                            pg_page_saver = getattr(pg_store, "save_translated_page", None)
                            if callable(pg_page_saver):
                                try:
                                    if pg_page_saver(
                                        url=canonical_url,
                                        language="my",
                                        original_title=article.original_title,
                                        translated_title=translated_title,
                                        original_content=original_content,
                                        translated_content=translated_content,
                                        translator_model=active_model,
                                    ):
                                        pages_saved_postgres += 1
                                except (RuntimeError, OSError, ValueError, TypeError) as exc:
                                    _emit(
                                        f"[{idx}/{total}] PostgreSQL page save failed ({type(exc).__name__})"
                                    )

            if cooldown_seconds > 0:
                await asyncio.sleep(cooldown_seconds)
            translated_rows.append(
                {
                    "url": article.url,
                    "article_id": article.id,
                    "original_title": article.original_title,
                    "translated_title": translated_title,
                    "original_summary": original_summary,
                    "translated_summary": translated_summary,
                    "source": article.source,
                    "category": article.category,
                    "published_at": article.published_at.isoformat(),
                    "provider": provider,
                    "translator_model": active_model,
                    "translated_at": now_iso,
                }
            )

        _emit(
            f"[Ollama Translate] Saving {len(translated_rows)}/{total} translated articles to SQLite & PostgreSQL..."
        )
        sqlite_saved = storage.save_ollama_news(translated_rows, language="my")
        postgres_saved = 0
        postgres_error = ""
        if pg_store is not None and translated_rows:
            try:
                postgres_saved = int(pg_store.save_ollama_news(translated_rows, language="my"))
            except (RuntimeError, OSError, ValueError, TypeError) as exc:
                postgres_error = f"{type(exc).__name__}: {exc}"
                logger.warning("PostgreSQL save failed (SQLite backup saved): %s", type(exc).__name__)

        return {
            "model": active_model,
            "fetched": len(selected),
            "translated": len(translated_rows),
            "skipped_existing": skipped_existing,
            "sqlite_saved": sqlite_saved,
            "postgres_saved": postgres_saved,
            "pages_saved_sqlite": pages_saved_sqlite,
            "pages_saved_postgres": pages_saved_postgres,
            "postgres_error": postgres_error,
            "errors": errors,
        }

    if client is not None:
        return await _run(client)
    timeout = httpx.Timeout(max(10.0, float(timeout_seconds)), connect=10.0)
    headers = {
        "User-Agent": "TaiwanDailyReading/1.0 (manual ollama sync)",
        "Authorization": f"Bearer {api_key or DEFAULT_OLLAMA_API_KEY}",
    }
    async with httpx.AsyncClient(timeout=timeout, headers=headers) as owned_client:
        return await _run(owned_client)


def main(argv: list[str] | None = None) -> int:
    load_dotenv_file(ROOT_DIR / ".env")
    defaults = resolve_ollama_config()
    parser = argparse.ArgumentParser(
        description=(
            "Manually translate latest Taiwan news with local Sagar/Ollama server "
            "(http://127.0.0.1:9931/v1) and save to SQLite backup + PostgreSQL."
        )
    )
    parser.add_argument(
        "--endpoint",
        default=defaults["endpoint"],
        help=f"Local Ollama OpenAI-compatible base URL (default: {DEFAULT_OLLAMA_BASE})",
    )
    parser.add_argument(
        "--model",
        default=defaults["model"],
        help="Ollama model name (reads OPENAI_MODEL or auto-detects from /v1/models)",
    )
    parser.add_argument(
        "--api-key",
        default=defaults["api_key"],
        help="OpenAI-compatible API key header (default: ollama)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=10,
        help="Number of latest Taiwan news articles to translate (default: 10)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=180.0,
        help="Read timeout in seconds per Ollama request (default: 180.0)",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=2,
        help="Retry attempts on ReadTimeout or 502/503/504 errors (default: 2)",
    )
    parser.add_argument(
        "--cooldown",
        type=float,
        default=0.5,
        help="Cooldown seconds between Ollama requests to prevent proxy 502 spikes (default: 0.5)",
    )
    parser.add_argument(
        "--rss-only",
        action="store_true",
        help="Skip WorldNewsAPI (avoids HTTP 402 quota warning) and fetch directly from Google News RSS",
    )
    parser.add_argument(
        "--titles-only",
        action="store_true",
        help="Translate only titles/summaries without fetching full source article text",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-translate articles even if they are already saved in PostgreSQL/SQLite",
    )
    parser.add_argument(
        "--sqlite-path",
        default=str(ROOT_DIR / "instance" / "taiwan_daily.sqlite3"),
        help="SQLite backup database path",
    )
    args = parser.parse_args(argv)

    def _print_progress(message: str) -> None:
        print(message, flush=True)

    storage = SQLiteStorage(Path(args.sqlite_path))
    service = NewsService(storage=storage)
    if args.rss_only:
        service.world_news_api_key = ""
    report = asyncio.run(
        translate_and_save_latest_news(
            endpoint=str(args.endpoint),
            model=args.model,
            api_key=str(args.api_key),
            limit=args.limit,
            timeout_seconds=args.timeout,
            max_retries=args.retries,
            cooldown_seconds=args.cooldown,
            translate_source_pages=not args.titles_only,
            force=args.force,
            news_service=service,
            sqlite_storage=storage,
            progress_callback=_print_progress,
        )
    )
    print(f"[Ollama Translate] Model: {report['model']}")
    print(
        f"[Ollama Translate] Fetched: {report['fetched']} | Translated: {report['translated']} "
        f"| Skipped Existing: {report['skipped_existing']} "
        f"| SQLite Backup Saved: {report['sqlite_saved']} | PostgreSQL Saved: {report['postgres_saved']} "
        f"| Full Pages Saved (SQLite/PG): {report['pages_saved_sqlite']}/{report['pages_saved_postgres']}"
    )
    if report["postgres_error"]:
        print(f"[Ollama Translate] PostgreSQL Notice: {report['postgres_error']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

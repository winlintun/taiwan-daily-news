#!/usr/bin/env python3
"""Manual CLI to translate latest Taiwan news with local Ollama and save to SQLite + PostgreSQL."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sqlite3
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
    is_google_news_article_url,
    resolve_google_news_url,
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
    pending_only: bool = False,
    pending_limit: int = 100,
    news_service: NewsService | None = None,
    sqlite_storage: SQLiteStorage | None = None,
    postgres_store: Any | None = None,
    client: httpx.AsyncClient | None = None,
    progress_callback: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """Translate the pending queue (user-requested) first, then the latest Taiwan news.

    Pending items come from website button clicks saved in ``pending_translations``.
    All translations are saved to SQLite (backup) and PostgreSQL when reachable.
    """
    load_dotenv_file(ROOT_DIR / ".env")
    storage = sqlite_storage or SQLiteStorage(ROOT_DIR / "instance" / "taiwan_daily.sqlite3")
    service = news_service or NewsService(storage=storage)

    def _emit(message: str) -> None:
        if progress_callback is not None:
            progress_callback(message)

    # False explicitly disables PostgreSQL (tests / offline runs); None auto-detects from env.
    if postgres_store is False:
        pg_store = None
    else:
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

        pages_saved_sqlite = 0
        pages_saved_postgres = 0
        now_iso = datetime.now(UTC).isoformat()

        async def _fetch_and_save_full_page(
            *,
            validated_url: str,
            canonical_url: str,
            original_title: str,
            translated_title: str,
            label: str,
        ) -> dict[str, Any] | None:
            """Fetch the source page, translate its paragraphs, save to SQLite + PostgreSQL."""
            fetch_url = validated_url
            if is_google_news_article_url(validated_url):
                _emit(f"{label} Resolving Google News redirect: {validated_url}")
                resolved_url = await resolve_google_news_url(validated_url, active_client)
                if resolved_url:
                    _emit(f"{label} Resolved to publisher: {resolved_url}")
                    fetch_url = resolved_url
                else:
                    _emit(f"{label} Google News resolution failed; trying wrapper directly")
            try:
                try:
                    page_resp = await active_client.get(
                        fetch_url, follow_redirects=True, timeout=25.0
                    )
                except (httpx.ConnectTimeout, httpx.ConnectError):
                    if not fetch_url.startswith("http://"):
                        raise
                    https_url = "https://" + fetch_url[len("http://") :]
                    page_resp = await active_client.get(
                        https_url, follow_redirects=True, timeout=25.0
                    )
                page_resp.raise_for_status()
                paragraphs = extract_source_page_paragraphs(page_resp.text)
            except (httpx.HTTPError, OSError, TimeoutError, ValueError, TypeError) as exc:
                _emit(f"{label} Source fetch skipped ({type(exc).__name__})")
                return None
            if not paragraphs:
                _emit(f"{label} No source paragraphs found")
                return None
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
                    _emit(f"{label} Source [{p_idx}/{p_total}] OK ({p_elapsed:.1f}s)")
                except (
                    httpx.HTTPError,
                    OSError,
                    TimeoutError,
                    ValueError,
                    TypeError,
                ) as exc:
                    translated_paragraphs.append(paragraph)
                    _emit(f"{label} Source [{p_idx}/{p_total}] skipped ({type(exc).__name__})")
            if translated_ok == 0:
                _emit(f"{label} Full page not saved (no paragraph translated)")
                return None
            original_content = "\n\n".join(paragraphs)
            translated_content = "\n\n".join(translated_paragraphs)
            nonlocal pages_saved_sqlite, pages_saved_postgres
            if storage.save_translated_page(
                url=canonical_url,
                language="my",
                original_title=original_title,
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
                            original_title=original_title,
                            translated_title=translated_title,
                            original_content=original_content,
                            translated_content=translated_content,
                            translator_model=active_model,
                        ):
                            pages_saved_postgres += 1
                    except (RuntimeError, OSError, ValueError, TypeError) as exc:
                        _emit(f"{label} PostgreSQL page save failed ({type(exc).__name__})")
            return {
                "original_content": original_content,
                "translated_content": translated_content,
                "first_original": paragraphs[0],
                "first_burmese": next(
                    (part for part in translated_paragraphs if part.strip()), ""
                ),
            }

        # --- Pending queue first: articles the user requested from the website ---
        pending_rows: list[dict[str, Any]] = []
        pending_done_urls: list[str] = []
        pending_failed = 0
        pending_lister = getattr(storage, "list_pending_translations", None)
        pending_items = (
            pending_lister(limit=int(pending_limit), language="my")
            if callable(pending_lister)
            else []
        )
        pending_total = len(pending_items)
        if pending_total:
            _emit(
                f"[Ollama Translate] Pending queue first: translating {pending_total} "
                "user-requested article(s) from the website..."
            )
        for p_idx, pending in enumerate(pending_items, start=1):
            label = f"[Pending {p_idx}/{pending_total}]"
            raw_url = str(pending.get("url") or "").strip()
            if not raw_url:
                continue
            try:
                validated_url = _validate_source_page_url(raw_url)
            except ValueError:
                pending_failed += 1
                pending_done_urls.append(_normal_url(raw_url))
                _emit(f"{label} Invalid URL dropped from queue: {raw_url}")
                continue
            canonical_url = _normal_url(validated_url)
            try:
                cached_sqlite = storage.get_translated_page(canonical_url, "my")
            except (sqlite3.Error, OSError):
                cached_sqlite = None
            cached_pg = None
            if pg_store is not None:
                pg_getter = getattr(pg_store, "get_translated_page", None)
                if callable(pg_getter):
                    try:
                        cached_pg = pg_getter(canonical_url, "my")
                    except (RuntimeError, OSError, ValueError, TypeError):
                        cached_pg = None
            if cached_sqlite is not None or cached_pg is not None:
                pending_done_urls.append(canonical_url)
                _emit(
                    f"{label} Already translated (queue cleared): "
                    f"{str(pending.get('original_title') or '') or canonical_url}"
                )
                continue
            pending_title = str(pending.get("original_title") or "").strip()
            translated_title = ""
            if pending_title:
                if cooldown_seconds > 0:
                    await asyncio.sleep(cooldown_seconds)
                _emit(f"{label} Translating title: {pending_title}")
                try:
                    translated_title = await translator(pending_title)
                except (httpx.HTTPError, OSError, TimeoutError, ValueError, TypeError) as exc:
                    reason = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
                    _emit(f"{label} Title skipped ({reason})")
            page_data = None
            if translate_source_pages:
                _emit(f"{label} Fetching source text: {canonical_url}")
                page_data = await _fetch_and_save_full_page(
                    validated_url=validated_url,
                    canonical_url=canonical_url,
                    original_title=pending_title,
                    translated_title=translated_title or pending_title,
                    label=label,
                )
            if page_data is None and not translated_title:
                pending_failed += 1
                _emit(f"{label} Kept in queue for the next run: {pending_title or canonical_url}")
                continue
            translated_summary = ""
            original_summary = ""
            if page_data is not None:
                translated_summary = page_data["first_burmese"]
                original_summary = page_data["first_original"]
                pending_done_urls.append(canonical_url)
            pending_rows.append(
                {
                    "url": canonical_url,
                    "original_title": pending_title,
                    "translated_title": translated_title or pending_title,
                    "original_summary": original_summary,
                    "translated_summary": translated_summary,
                    "source": str(pending.get("source") or ""),
                    "category": str(pending.get("category") or ""),
                    "published_at": str(pending.get("published_at") or now_iso),
                    "provider": "Pending Queue",
                    "translator_model": active_model,
                    "translated_at": now_iso,
                }
            )

        # --- Latest Taiwan news (skipped in --pending-only mode) ---
        translated_rows: list[dict[str, Any]] = []
        selected: list[Any] = []
        total = 0
        errors: list[str] = []
        provider = "Pending Queue"
        if not pending_only:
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

        skipped_existing = 0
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
                page_data = None
                try:
                    validated_url = _validate_source_page_url(article.url)
                    canonical_url = _normal_url(validated_url)
                    _emit(f"[{idx}/{total}] Fetching source text: {canonical_url}")
                    page_data = await _fetch_and_save_full_page(
                        validated_url=validated_url,
                        canonical_url=canonical_url,
                        original_title=article.original_title,
                        translated_title=translated_title,
                        label=f"[{idx}/{total}]",
                    )
                except ValueError:
                    _emit(f"[{idx}/{total}] Source URL rejected")
                if page_data is not None and not translated_summary:
                    translated_summary = page_data["first_burmese"]
                    original_summary = original_summary or page_data["first_original"]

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

        all_rows = pending_rows + translated_rows
        _emit(
            f"[Ollama Translate] Saving {len(all_rows)}/{pending_total + total} translated articles to SQLite & PostgreSQL..."
        )
        sqlite_saved = storage.save_ollama_news(all_rows, language="my")
        postgres_saved = 0
        postgres_error = ""
        if pg_store is not None and all_rows:
            try:
                postgres_saved = int(pg_store.save_ollama_news(all_rows, language="my"))
            except (RuntimeError, OSError, ValueError, TypeError) as exc:
                postgres_error = f"{type(exc).__name__}: {exc}"
                logger.warning("PostgreSQL save failed (SQLite backup saved): %s", type(exc).__name__)
        if pending_done_urls:
            try:
                storage.remove_pending_translations(pending_done_urls)
            except (sqlite3.Error, OSError) as exc:
                logger.warning("Pending queue cleanup failed: %s", type(exc).__name__)

        return {
            "model": active_model,
            "fetched": len(selected),
            "translated": len(translated_rows),
            "pending_total": pending_total,
            "pending_translated": len(pending_rows),
            "pending_failed": pending_failed,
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
        "--pending-only",
        action="store_true",
        help="Translate only the user-requested pending queue (skip the latest news fetch)",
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
            pending_only=args.pending_only,
            news_service=service,
            sqlite_storage=storage,
            progress_callback=_print_progress,
        )
    )
    print(f"[Ollama Translate] Model: {report['model']}")
    print(
        f"[Ollama Translate] Pending Queue: {report['pending_total']} requested | "
        f"Translated: {report['pending_translated']} | Failed: {report['pending_failed']}"
    )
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

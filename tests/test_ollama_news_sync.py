"""TDD tests for ollama_translated_news table, PostgreSQL DSN builder, and manual Ollama CLI."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock

import httpx

from taiwan_daily.news import Article, NewsService
from taiwan_daily.storage import SQLiteStorage, build_postgres_dsn


class OllamaNewsSyncTests(unittest.TestCase):
    def test_sqlite_ollama_translated_news_table_saves_and_lists(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            storage = SQLiteStorage(Path(tmpdir) / "backup.sqlite3")
            saved = storage.save_ollama_news(
                [
                    {
                        "url": "https://example.com.tw/news/1",
                        "article_id": "tw-1",
                        "original_title": "台灣科技新突破",
                        "translated_title": "ထိုင်ဝမ် နည်းပညာ အောင်မြင်မှုအသစ်",
                        "original_summary": "台灣半導體產業創下新高。",
                        "translated_summary": "ထိုင်ဝမ် တစ်ပိုင်းလျှပ်ကူးပစ္စည်း လုပ်ငန်း စံချိန်သစ်တင်သည်။",
                        "source": "CNA",
                        "category": "tech",
                        "published_at": "2026-12-10T00:00:00+00:00",
                        "provider": "WorldNewsAPI",
                        "translator_model": "qwen2.5:7b",
                    }
                ]
            )
            self.assertEqual(saved, 1)

            rows = storage.list_ollama_news(limit=10)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["id"], "tw-1")
            self.assertEqual(rows[0]["title"], "ထိုင်ဝမ် နည်းပညာ အောင်မြင်မှုအသစ်")
            self.assertEqual(rows[0]["translator_model"], "qwen2.5:7b")
            self.assertTrue(rows[0]["translated"])

    def test_build_postgres_dsn_supports_url_and_separate_credentials(self) -> None:
        self.assertIsNone(build_postgres_dsn({}))

        full = build_postgres_dsn(
            {"DATABASE_URL": "postgresql://alice:secret@192.168.1.50:5432/taiwan_news"}
        )
        self.assertEqual(full, "postgresql://alice:secret@192.168.1.50:5432/taiwan_news")

        combined = build_postgres_dsn(
            {
                "DATABASE_URL": "postgresql://192.168.1.50:5432/taiwan_news",
                "DATABASE_USER": "newsuser",
                "DATABASE_PASSWORD": "p@ss/word",
            }
        )
        self.assertEqual(
            combined, "postgresql://newsuser:p%40ss%2Fword@192.168.1.50:5432/taiwan_news"
        )

    def test_news_service_serves_saved_ollama_translated_news_on_website(self) -> None:
        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                storage = SQLiteStorage(Path(tmpdir) / "site.sqlite3")
                storage.save_ollama_news(
                    [
                        {
                            "url": "https://example.com.tw/news/10",
                            "article_id": "tw-10",
                            "original_title": "台中捷運延伸計畫",
                            "translated_title": "ထိုင်ချုံး မြေအောက်ရထား တိုးချဲ့စီမံကိန်း",
                            "original_summary": "市政府宣布新進度。",
                            "translated_summary": "မြို့တော်အစိုးရက တိုးတက်မှုအသစ် ကြေညာသည်။",
                            "source": "UDN",
                            "category": "local",
                            "published_at": "2026-12-10T01:00:00+00:00",
                            "provider": "WorldNewsAPI",
                            "translator_model": "qwen2.5:7b",
                        }
                    ]
                )
                service = NewsService(storage=storage, postgres_store=False)
                service._fetch = AsyncMock(side_effect=AssertionError("Should read saved DB"))  # type: ignore[method-assign]

                payload = await service.get_news()
                self.assertEqual(payload["total"], 1)
                self.assertEqual(
                    payload["articles"][0]["title"],
                    "ထိုင်ချုံး မြေအောက်ရထား တိုးချဲ့စီမံကိန်း",
                )
                self.assertIn("Ollama", payload["provider"])

        asyncio.run(exercise())

    def test_manual_ollama_cli_translates_and_saves_to_sqlite_and_postgres(self) -> None:
        from scripts.translate_news_ollama import translate_and_save_latest_news

        class FakePostgresStore:
            def __init__(self) -> None:
                self.saved_items: list[dict[str, object]] = []

            def save_ollama_news(
                self, items: list[dict[str, object]], language: str = "my"
            ) -> int:
                del language
                self.saved_items.extend(items)
                return len(items)

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/v1/models"):
                return httpx.Response(200, json={"data": [{"id": "qwen2.5:7b"}]})
            if request.url.path.endswith("/v1/chat/completions"):
                return httpx.Response(
                    200,
                    json={
                        "choices": [
                            {"message": {"content": "ထိုင်ဝမ် နေ့စဉ်သတင်း မြန်မာဘာသာပြန်"}}
                        ]
                    },
                )
            return httpx.Response(404)

        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                storage = SQLiteStorage(Path(tmpdir) / "cli_backup.sqlite3")
                pg_store = FakePostgresStore()
                sample_articles = [
                    Article(
                        id="tw-cli-1",
                        title="台灣今日焦點新聞",
                        original_title="台灣今日焦點新聞",
                        summary="今日重點摘要內容。",
                        original_summary="今日重點摘要內容。",
                        url="https://example.com.tw/cli-1",
                        source="CNA",
                        source_url="https://example.com.tw",
                        category="general",
                        category_label="အထွေထွေ",
                        published_at=datetime(2026, 12, 10, 0, 0, tzinfo=UTC),
                    )
                ]
                service = NewsService(storage=storage)
                service._fetch_articles = AsyncMock(  # type: ignore[method-assign]
                    return_value=(sample_articles, [], "WorldNewsAPI")
                )

                async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                    report = await translate_and_save_latest_news(
                        endpoint="http://127.0.0.1:9931/v1",
                        model=None,
                        limit=10,
                        news_service=service,
                        sqlite_storage=storage,
                        postgres_store=pg_store,
                        client=client,
                    )

                self.assertEqual(report["model"], "qwen2.5:7b")
                self.assertEqual(report["sqlite_saved"], 1)
                self.assertEqual(report["postgres_saved"], 1)
                self.assertEqual(len(storage.list_ollama_news(limit=10)), 1)
                self.assertEqual(len(pg_store.saved_items), 1)

        asyncio.run(exercise())

    def test_hy_mt_auto_disabled_skips_llama_manager_on_page_routes(self) -> None:
        import os
        from unittest.mock import MagicMock, patch

        from fastapi.testclient import TestClient

        from taiwan_daily.app import create_app

        fake_llama = MagicMock()
        fake_llama.get_status.return_value = {
            "running": False,
            "pid": None,
            "remaining_seconds": 0,
            "duration_seconds": 3600,
            "configured": False,
        }
        with patch.dict(os.environ, {"TAIWAN_DAILY_ENABLE_HY_MT_AUTO": "false"}):
            client = TestClient(create_app(llama_manager=fake_llama))
            self.assertEqual(client.get("/").status_code, 200)
            self.assertEqual(client.get("/translated").status_code, 200)
            self.assertEqual(client.get("/school").status_code, 200)
            fake_llama.ensure_running_soon.assert_not_called()

    def test_ollama_cli_supports_sagar_openai_env_vars_and_bearer_header(self) -> None:
        from scripts.translate_news_ollama import resolve_ollama_config

        cfg = resolve_ollama_config(
            {
                "OPENAI_BASE_URL": "http://127.0.0.1:9931/v1",
                "OPENAI_API_KEY": "ollama",
                "OPENAI_MODEL": "qwen3:8b",
            }
        )
        self.assertEqual(cfg["endpoint"], "http://127.0.0.1:9931/v1")
        self.assertEqual(cfg["api_key"], "ollama")
        self.assertEqual(cfg["model"], "qwen3:8b")

    def test_ollama_cli_retries_on_502_and_read_timeout_and_preserves_model_id(self) -> None:
        import json

        from scripts.translate_news_ollama import translate_and_save_latest_news
        from taiwan_daily.local_translator import estimate_max_tokens

        # Short Chinese headline should not request 1024+ tokens (avoids local Ollama ReadTimeout)
        self.assertLessEqual(estimate_max_tokens("台灣今日焦點新聞", "zh"), 256)

        attempts = {"count": 0}
        seen_models: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/v1/models"):
                return httpx.Response(200, json={"data": [{"id": "hf.co/org/qwen3:8b"}]})
            if request.url.path.endswith("/v1/chat/completions"):
                attempts["count"] += 1
                payload = json.loads(request.content)
                seen_models.append(str(payload.get("model")))
                if attempts["count"] == 1:
                    raise httpx.ReadTimeout("simulated slow local proxy")
                if attempts["count"] == 2:
                    return httpx.Response(502, text="Bad Gateway")
                return httpx.Response(
                    200,
                    json={
                        "choices": [
                            {"message": {"content": "ထိုင်ဝမ် နေ့စဉ်သတင်း ဘာသာပြန်ပြီး"}}
                        ]
                    },
                )
            return httpx.Response(404)

        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                storage = SQLiteStorage(Path(tmpdir) / "retry_backup.sqlite3")
                sample_articles = [
                    Article(
                        id="tw-retry-1",
                        title="台灣今日焦點新聞",
                        original_title="台灣今日焦點新聞",
                        summary="",
                        original_summary="",
                        url="https://example.com.tw/retry-1",
                        source="CNA",
                        source_url="https://example.com.tw",
                        category="general",
                        category_label="အထွေထွေ",
                        published_at=datetime(2026, 12, 10, 0, 0, tzinfo=UTC),
                    )
                ]
                service = NewsService(storage=storage)
                service._fetch_articles = AsyncMock(  # type: ignore[method-assign]
                    return_value=(sample_articles, [], "WorldNewsAPI")
                )

                async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                    report = await translate_and_save_latest_news(
                        endpoint="http://127.0.0.1:9931/v1",
                        model="hf.co/org/qwen3:8b",
                        limit=10,
                        max_retries=2,
                        retry_delay_seconds=0.0,
                        cooldown_seconds=0.0,
                        news_service=service,
                        sqlite_storage=storage,
                        postgres_store=False,
                        client=client,
                    )

                self.assertEqual(report["translated"], 1)
                self.assertEqual(report["sqlite_saved"], 1)
                self.assertEqual(attempts["count"], 3)
                self.assertEqual(seen_models[0], "hf.co/org/qwen3:8b")

        asyncio.run(exercise())

    def test_postgres_operational_error_falls_back_to_sqlite_instead_of_500(self) -> None:
        from unittest.mock import patch

        from taiwan_daily.storage import PostgresOllamaNewsStore

        class FakePsycopgOperationalError(Exception):
            """Mimics psycopg.OperationalError which inherits directly from Exception."""

        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                storage = SQLiteStorage(Path(tmpdir) / "fallback.sqlite3")
                storage.save_ollama_news(
                    [
                        {
                            "url": "https://example.com.tw/news/pg-fallback",
                            "article_id": "tw-pg-fb",
                            "original_title": "台灣新聞測試",
                            "translated_title": "ထိုင်ဝမ် သတင်း စမ်းသပ်ချက်",
                            "original_summary": "摘要內容",
                            "translated_summary": "အကျဉ်းချုပ်",
                            "source": "CNA",
                            "category": "tech",
                            "published_at": "2026-12-10T01:00:00+00:00",
                            "provider": "WorldNewsAPI",
                            "translator_model": "qwen3:8b",
                        }
                    ]
                )
                pg_store = PostgresOllamaNewsStore("postgresql://user:pass@homeserver:5432/my_news")
                with patch.object(
                    pg_store,
                    "_connect",
                    side_effect=FakePsycopgOperationalError(
                        'could not translate host name "homeserver"'
                    ),
                ):
                    service = NewsService(storage=storage, postgres_store=pg_store)
                    payload = await service.get_news()

                self.assertEqual(payload["total"], 1)
                self.assertEqual(payload["articles"][0]["id"], "tw-pg-fb")
                self.assertIn("SQLite", payload["provider"])

        asyncio.run(exercise())

    def test_ollama_cli_emits_live_translation_progress_lines(self) -> None:
        from scripts.translate_news_ollama import translate_and_save_latest_news

        progress_lines: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/v1/models"):
                return httpx.Response(200, json={"data": [{"id": "qwen3:8b"}]})
            if request.url.path.endswith("/v1/chat/completions"):
                return httpx.Response(
                    200,
                    json={
                        "choices": [
                            {"message": {"content": "ထိုင်ဝမ် နေ့စဉ်သတင်း တိုက်ရိုက်ဘာသာပြန်"}}
                        ]
                    },
                )
            return httpx.Response(404)

        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                storage = SQLiteStorage(Path(tmpdir) / "live_progress.sqlite3")
                sample_articles = [
                    Article(
                        id="tw-live-1",
                        title="台灣半導體最新消息",
                        original_title="台灣半導體最新消息",
                        summary="重點摘要。",
                        original_summary="重點摘要。",
                        url="https://example.com.tw/live-1",
                        source="CNA",
                        source_url="https://example.com.tw",
                        category="tech",
                        category_label="နည်းပညာ",
                        published_at=datetime(2026, 12, 10, 0, 0, tzinfo=UTC),
                    )
                ]
                service = NewsService(storage=storage)
                service._fetch_articles = AsyncMock(  # type: ignore[method-assign]
                    return_value=(sample_articles, [], "Google News RSS")
                )

                async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                    await translate_and_save_latest_news(
                        endpoint="http://127.0.0.1:9931/v1",
                        model="qwen3:8b",
                        limit=10,
                        cooldown_seconds=0.0,
                        news_service=service,
                        sqlite_storage=storage,
                        postgres_store=False,
                        client=client,
                        progress_callback=progress_lines.append,
                    )

        asyncio.run(exercise())
        joined = "\n".join(progress_lines)
        self.assertIn("[1/1]", joined)
        self.assertIn("Google News RSS", joined)
        self.assertIn("ထိုင်ဝမ် နေ့စဉ်သတင်း တိုက်ရိုက်ဘာသာပြန်", joined)

    def test_detect_ollama_model_prefers_running_api_ps_model_and_gemma4_disables_thinking(
        self,
    ) -> None:
        from scripts.translate_news_ollama import detect_ollama_model
        from taiwan_daily.local_translator import build_llama_request

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/api/ps"):
                return httpx.Response(200, json={"models": [{"name": "gemma4:12b"}]})
            if request.url.path.endswith("/v1/models"):
                return httpx.Response(
                    200,
                    json={"data": [{"id": "inkling2-mini:latest"}, {"id": "gemma4:12b"}]},
                )
            return httpx.Response(404)

        async def exercise() -> str:
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                return await detect_ollama_model(client, "http://127.0.0.1:9931/v1")

        detected = asyncio.run(exercise())
        self.assertEqual(detected, "gemma4:12b")

        _, payload, is_completion = build_llama_request(
            "http://127.0.0.1:9931/v1/chat/completions", "gemma4:12b", "生輔組-學雜費減免"
        )
        self.assertFalse(is_completion)
        self.assertEqual(payload.get("think"), False)
        self.assertEqual(payload.get("reasoning_effort"), "none")

    def test_detect_ollama_model_prefers_gemma4_over_unrelated_first_model_when_ps_empty(
        self,
    ) -> None:
        from scripts.translate_news_ollama import detect_ollama_model

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/api/ps"):
                return httpx.Response(200, json={"models": []})
            if request.url.path.endswith("/v1/models"):
                return httpx.Response(
                    200,
                    json={"data": [{"id": "inkling2-mini:latest"}, {"id": "gemma4:12b"}]},
                )
            return httpx.Response(404)

        async def exercise() -> str:
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                return await detect_ollama_model(client, "http://127.0.0.1:9931/v1")

        self.assertEqual(asyncio.run(exercise()), "gemma4:12b")

    def test_ollama_cli_translates_full_source_text_and_saves_to_sqlite_and_postgres(self) -> None:
        from scripts.translate_news_ollama import translate_and_save_latest_news

        class FakePostgresStore:
            def __init__(self) -> None:
                self.saved_news: list[dict[str, object]] = []
                self.saved_pages: list[dict[str, object]] = []

            def save_ollama_news(
                self, items: list[dict[str, object]], language: str = "my"
            ) -> int:
                del language
                self.saved_news.extend(items)
                return len(items)

            def save_translated_page(self, **kwargs: object) -> bool:
                self.saved_pages.append(dict(kwargs))
                return True

        article_html = """<!doctype html>
        <html><body><article>
          <p>台灣半導體產業今年再度創下出口新高，多家科技公司擴大在台投資研發中心。</p>
          <p>經濟部表示，政府將持續推動人工智慧與綠能基礎建設，協助中小企業數位轉型。</p>
        </article></body></html>"""

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/v1/models"):
                return httpx.Response(200, json={"data": [{"id": "gemma4:12b"}]})
            if str(request.url) == "https://example.com.tw/full-story-1":
                return httpx.Response(200, text=article_html)
            if request.url.path.endswith("/v1/chat/completions"):
                return httpx.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "message": {
                                    "content": "ထိုင်ဝမ် တစ်ပိုင်းလျှပ်ကူးပစ္စည်း လုပ်ငန်း စံချိန်သစ်တင်သည်။"
                                }
                            }
                        ]
                    },
                )
            return httpx.Response(404)

        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                storage = SQLiteStorage(Path(tmpdir) / "full_source.sqlite3")
                pg_store = FakePostgresStore()
                sample_articles = [
                    Article(
                        id="tw-full-1",
                        title="台灣半導體出口創高",
                        original_title="台灣半導體出口創高",
                        summary="",
                        original_summary="",
                        url="https://example.com.tw/full-story-1",
                        source="CNA",
                        source_url="https://example.com.tw",
                        category="tech",
                        category_label="နည်းပညာ",
                        published_at=datetime(2026, 12, 10, 0, 0, tzinfo=UTC),
                    )
                ]
                service = NewsService(storage=storage)
                service._fetch_articles = AsyncMock(  # type: ignore[method-assign]
                    return_value=(sample_articles, [], "Google News RSS")
                )

                async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                    report = await translate_and_save_latest_news(
                        endpoint="http://127.0.0.1:9931/v1",
                        model="gemma4:12b",
                        limit=1,
                        cooldown_seconds=0.0,
                        news_service=service,
                        sqlite_storage=storage,
                        postgres_store=pg_store,
                        client=client,
                    )

                self.assertEqual(report["pages_saved_sqlite"], 1)
                self.assertEqual(report["pages_saved_postgres"], 1)
                self.assertEqual(len(pg_store.saved_pages), 1)
                cached_page = storage.get_translated_page("https://example.com.tw/full-story-1", "my")
                self.assertIsNotNone(cached_page)
                assert cached_page is not None
                self.assertIn("ထိုင်ဝမ်", cached_page["translated_content"])
                # Empty RSS summary should be filled from first translated source paragraph
                self.assertTrue(pg_store.saved_news[0]["translated_summary"])

        asyncio.run(exercise())

    def test_postgres_list_translated_posts_includes_title_and_has_full_page_and_refresh_reloads_db(
        self,
    ) -> None:
        from unittest.mock import MagicMock, patch

        from taiwan_daily.storage import PostgresOllamaNewsStore

        pg_store = PostgresOllamaNewsStore("postgresql://u:p@100.124.133.72:5432/my_news")
        pg_store._ready = True
        fake_cursor = MagicMock()
        fake_cursor.fetchall.return_value = [
            (
                "https://example.com.tw/p1",
                "台灣新聞標題",
                "ထိုင်ဝမ် သတင်း ခေါင်းစဉ်",
                "台灣新聞內容第一段。",
                "ထိုင်ဝမ် သတင်း အကြောင်းအရာ ပထမစာပိုဒ်။",
                "gemma4:12b",
                "2026-12-10T01:00:00+00:00",
            )
        ]
        fake_conn = MagicMock()
        fake_conn.__enter__.return_value = fake_conn
        fake_conn.cursor.return_value.__enter__.return_value = fake_cursor

        with patch.object(pg_store, "_connect", return_value=fake_conn):
            posts = pg_store.list_translated_posts(limit=10)

        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["title"], "ထိုင်ဝမ် သတင်း ခေါင်းစဉ်")
        self.assertTrue(posts[0]["has_full_page"])

        async def exercise_refresh() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                storage = SQLiteStorage(Path(tmpdir) / "refresh.sqlite3")
                storage.save_ollama_news(
                    [
                        {
                            "url": "https://example.com.tw/old",
                            "article_id": "old-1",
                            "original_title": "舊聞",
                            "translated_title": "သတင်းဟောင်း",
                            "original_summary": "",
                            "translated_summary": "အကျဉ်းဟောင်း",
                            "source": "CNA",
                            "category": "tech",
                            "published_at": "2026-12-10T00:00:00+00:00",
                            "provider": "Google News RSS",
                            "translator_model": "gemma4:12b",
                        }
                    ]
                )
                service = NewsService(storage=storage, postgres_store=False)
                first = await service.get_news()
                self.assertEqual(first["total"], 1)

                storage.save_ollama_news(
                    [
                        {
                            "url": "https://example.com.tw/new",
                            "article_id": "new-2",
                            "original_title": "新聞",
                            "translated_title": "သတင်းအသစ်",
                            "original_summary": "",
                            "translated_summary": "အကျဉ်းအသစ်",
                            "source": "CNA",
                            "category": "tech",
                            "published_at": "2026-12-10T02:00:00+00:00",
                            "provider": "Google News RSS",
                            "translator_model": "gemma4:12b",
                        }
                    ]
                )
                refreshed = await service.get_news(force_refresh=True)
                self.assertEqual(refreshed["total"], 2)

        asyncio.run(exercise_refresh())

    def test_translated_page_includes_ollama_news_and_reader_returns_burmese_only(self) -> None:
        from fastapi.testclient import TestClient

        from taiwan_daily.app import create_app

        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                storage = SQLiteStorage(Path(tmpdir) / "translated_view.sqlite3")
                storage.save_ollama_news(
                    [
                        {
                            "url": "https://example.com.tw/rss-only-1",
                            "article_id": "rss-1",
                            "original_title": "台灣科技新聞",
                            "translated_title": "ထိုင်ဝမ် နည်းပညာ သတင်း",
                            "original_summary": "台灣半導體新進展。",
                            "translated_summary": "ထိုင်ဝမ် တစ်ပိုင်းလျှပ်ကူးပစ္စည်း တိုးတက်မှုအသစ်။",
                            "source": "CNA",
                            "category": "tech",
                            "published_at": "2026-12-10T01:00:00+00:00",
                            "provider": "Google News RSS",
                            "translator_model": "gemma4:12b",
                        }
                    ]
                )
                storage.save_translated_page(
                    url="https://example.com.tw/mixed-1",
                    language="my",
                    original_title="混合段落新聞",
                    translated_title="မြန်မာဘာသာပြန် ခေါင်းစဉ်",
                    original_content="第一段中文\n\n第二段中文",
                    translated_content="မြန်မာဘာသာပြန် ပထမစာပိုဒ်။\n\n第二段中文",
                    translator_model="gemma4:12b",
                )

                service = NewsService(storage=storage, postgres_store=False)
                # 1. /api/news/translated should include BOTH translated_pages AND ollama_translated_news
                archive = service.get_translated_posts(limit=20)
                urls = [p["url"] for p in archive["posts"]]
                self.assertIn("https://example.com.tw/rss-only-1", urls)
                self.assertIn("https://example.com.tw/mixed-1", urls)

                # 2. translate_source_page should return ONLY Burmese translated paragraphs (no raw Chinese)
                page_data = await service.translate_source_page("https://example.com.tw/mixed-1")
                self.assertEqual(page_data["paragraphs"], ["မြန်မာဘာသာပြန် ပထမစာပိုဒ်။"])

                # 3. Redesign check: sticky topbar & active nav across /, /translated, /school
                client = TestClient(create_app(news_service=service))
                for route in ("/", "/translated", "/school"):
                    resp = client.get(route)
                    self.assertEqual(resp.status_code, 200)
                    self.assertIn('aria-current="page"', resp.text)

        asyncio.run(exercise())

    def test_translate_page_db_only_when_hy_mt_disabled_returns_saved_or_not_translated(
        self,
    ) -> None:
        import os
        from unittest.mock import patch

        from fastapi.testclient import TestClient

        from taiwan_daily.app import create_app

        with tempfile.TemporaryDirectory() as tmpdir:
            storage = SQLiteStorage(Path(tmpdir) / "db_only_reader.sqlite3")
            storage.save_translated_page(
                url="https://example.com.tw/already-translated",
                language="my",
                original_title="已翻譯新聞",
                translated_title="ဘာသာပြန်ပြီးသား သတင်း",
                original_content="原文內容。",
                translated_content="မြန်မာဘာသာပြန် အပြည့်အစုံ စာသား။",
                translator_model="gemma4:12b",
            )
            service = NewsService(storage=storage)
            with patch.dict(os.environ, {"TAIWAN_DAILY_ENABLE_HY_MT_AUTO": "false"}):
                client = TestClient(create_app(news_service=service))

                # 1. Translated article -> returns saved Burmese data immediately
                ok_resp = client.post(
                    "/api/news/translate-page",
                    json={"url": "https://example.com.tw/already-translated", "title": "已翻譯新聞"},
                )
                self.assertEqual(ok_resp.status_code, 200)
                self.assertEqual(
                    ok_resp.json()["paragraphs"],
                    ["မြန်မာဘာသာပြန် အပြည့်အစုံ စာသား။"],
                )

                # 2. Untranslated article -> does NOT call GGUF/HTTP, returns 200 with translated=False (no console 400)
                miss_resp = client.post(
                    "/api/news/translate-page",
                    json={"url": "https://example.com.tw/not-translated-yet", "title": "未翻譯"},
                )
                self.assertEqual(miss_resp.status_code, 200)
                self.assertFalse(miss_resp.json()["translated"])
                self.assertIn("မပြန်ရသေးပါ", miss_resp.json()["detail"])

    def test_ollama_cli_skips_already_translated_news_unless_force_is_set(self) -> None:
        from scripts.translate_news_ollama import translate_and_save_latest_news

        llm_calls = {"count": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/v1/models"):
                return httpx.Response(200, json={"data": [{"id": "gemma4:12b"}]})
            if request.url.path.endswith("/v1/chat/completions"):
                llm_calls["count"] += 1
                return httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": "ထိုင်ဝမ် သတင်းအသစ်"}}]},
                )
            return httpx.Response(404)

        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                storage = SQLiteStorage(Path(tmpdir) / "skip_existing.sqlite3")
                storage.save_ollama_news(
                    [
                        {
                            "url": "https://example.com.tw/already-done",
                            "article_id": "done-1",
                            "original_title": "已翻譯舊新聞",
                            "translated_title": "ဘာသာပြန်ပြီးသား သတင်းဟောင်း",
                            "original_summary": "舊摘要",
                            "translated_summary": "အကျဉ်းဟောင်း",
                            "source": "CNA",
                            "category": "tech",
                            "published_at": "2026-12-10T00:00:00+00:00",
                            "provider": "Google News RSS",
                            "translator_model": "gemma4:12b",
                        }
                    ]
                )
                storage.save_translated_page(
                    url="https://example.com.tw/already-done",
                    language="my",
                    original_title="已翻譯舊新聞",
                    translated_title="ဘာသာပြန်ပြီးသား သတင်းဟောင်း",
                    original_content="原文",
                    translated_content="ဘာသာပြန်ပြီးသား စာသား။",
                    translator_model="gemma4:12b",
                )
                sample_articles = [
                    Article(
                        id="done-1",
                        title="已翻譯舊新聞",
                        original_title="已翻譯舊新聞",
                        summary="",
                        original_summary="",
                        url="https://example.com.tw/already-done",
                        source="CNA",
                        source_url="https://example.com.tw",
                        category="tech",
                        category_label="နည်းပညာ",
                        published_at=datetime(2026, 12, 10, 0, 0, tzinfo=UTC),
                    )
                ]
                service = NewsService(storage=storage)
                service._fetch_articles = AsyncMock(  # type: ignore[method-assign]
                    return_value=(sample_articles, [], "Google News RSS")
                )

                async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                    report = await translate_and_save_latest_news(
                        endpoint="http://127.0.0.1:9931/v1",
                        model="gemma4:12b",
                        limit=10,
                        cooldown_seconds=0.0,
                        news_service=service,
                        sqlite_storage=storage,
                        postgres_store=False,
                        client=client,
                    )

                self.assertEqual(llm_calls["count"], 0)
                self.assertEqual(report["skipped_existing"], 1)
                self.assertEqual(report["translated"], 0)

        asyncio.run(exercise())

    def test_ollama_cli_syncs_local_sqlite_page_to_postgres_when_missing_in_postgres(self) -> None:
        from scripts.translate_news_ollama import translate_and_save_latest_news

        llm_calls = {"count": 0}

        class FakePostgresMissingPage:
            def __init__(self) -> None:
                self.saved_news: list[dict[str, object]] = []
                self.saved_pages: list[dict[str, object]] = []

            def list_ollama_news(
                self, limit: int = 200, language: str = "my"
            ) -> list[dict[str, object]]:
                del limit, language
                return [
                    {
                        "url": "https://example.com.tw/nutc-1",
                        "title": "ကျောင်းသားရေးရာဌာန - ကျောင်းလခလျှော့ပေါ့",
                        "summary": "",
                    }
                ]

            def has_translated_pages(self, urls: list[str], language: str = "my") -> set[str]:
                del urls, language
                return set()  # Missing in PostgreSQL!

            def save_ollama_news(
                self, items: list[dict[str, object]], language: str = "my"
            ) -> int:
                del language
                self.saved_news.extend(items)
                return len(items)

            def save_translated_page(self, **kwargs: object) -> bool:
                self.saved_pages.append(dict(kwargs))
                return True

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/v1/models"):
                return httpx.Response(200, json={"data": [{"id": "gemma4:12b"}]})
            if request.url.path.endswith("/v1/chat/completions"):
                llm_calls["count"] += 1
                return httpx.Response(200, json={"choices": [{"message": {"content": "unused"}}]})
            return httpx.Response(404)

        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                storage = SQLiteStorage(Path(tmpdir) / "sync_pg.sqlite3")
                storage.save_translated_page(
                    url="https://example.com.tw/nutc-1",
                    language="my",
                    original_title="生輔組-學雜費減免",
                    translated_title="ကျောင်းသားရေးရာဌာန - ကျောင်းလခလျှော့ပေါ့",
                    original_content="學雜費減免申請說明。",
                    translated_content="ကျောင်းလခလျှော့ပေါ့ခွင့် လျှောက်ထားပုံ အသေးစိတ်။",
                    translator_model="gemma4:12b",
                )
                pg_store = FakePostgresMissingPage()
                sample_articles = [
                    Article(
                        id="nutc-1",
                        title="生輔組-學雜費減免",
                        original_title="生輔組-學雜費減免",
                        summary="",
                        original_summary="",
                        url="https://example.com.tw/nutc-1",
                        source="學生事務處 (學務處)",
                        source_url="https://student.nutc.edu.tw",
                        category="student",
                        category_label="ကျောင်းသား",
                        published_at=datetime(2026, 12, 10, 0, 0, tzinfo=UTC),
                    )
                ]
                service = NewsService(storage=storage)
                service._fetch_articles = AsyncMock(  # type: ignore[method-assign]
                    return_value=(sample_articles, [], "Google News RSS")
                )

                async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                    report = await translate_and_save_latest_news(
                        endpoint="http://127.0.0.1:9931/v1",
                        model="gemma4:12b",
                        limit=1,
                        cooldown_seconds=0.0,
                        news_service=service,
                        sqlite_storage=storage,
                        postgres_store=pg_store,
                        client=client,
                    )

                self.assertEqual(llm_calls["count"], 0)
                self.assertEqual(report["pages_saved_postgres"], 1)
                self.assertEqual(len(pg_store.saved_pages), 1)
                self.assertEqual(len(pg_store.saved_news), 1)
                self.assertIn("ကျောင်းလခ", str(pg_store.saved_news[0]["translated_summary"]))

        asyncio.run(exercise())


if __name__ == "__main__":
    unittest.main()

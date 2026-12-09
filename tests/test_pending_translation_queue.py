"""TDD tests for the pending-translation queue (待翻譯佇列) and PG+SQLite merge fixes.

Covers the CEO-approved directive:
1. Website button clicks queue untranslated articles into ``pending_translations``.
2. ``scripts/translate_news_ollama.py`` translates the pending queue BEFORE latest news.
3. ``/api/news/translated`` merges PostgreSQL + SQLite rows so a partially synced
   PostgreSQL never masks locally saved translations.
"""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock

import httpx

from taiwan_daily.news import Article, NewsService
from taiwan_daily.storage import SQLiteStorage


def _queue_item(url: str, **overrides: str) -> dict[str, str]:
    item = {
        "url": url,
        "kind": "news",
        "original_title": "台灣科技新聞",
        "source": "CNA",
        "category": "tech",
        "published_at": "2026-12-10T00:00:00+00:00",
    }
    item.update(overrides)
    return item


class PendingTranslationQueueTests(unittest.TestCase):
    def test_sqlite_pending_translation_queue_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            storage = SQLiteStorage(Path(tmpdir) / "queue.sqlite3")

            added = storage.save_pending_translation(
                _queue_item(
                    "https://example.com.tw/queued-1",
                    kind="school",
                    original_title="學雜費減免申請",
                    category="school:tuition",
                )
            )
            self.assertTrue(added)

            # Duplicate queue entries must not overwrite or duplicate.
            self.assertFalse(storage.save_pending_translation(_queue_item("https://example.com.tw/queued-1")))

            items = storage.list_pending_translations(limit=10)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["url"], "https://example.com.tw/queued-1")
            self.assertEqual(items[0]["kind"], "school")
            self.assertEqual(items[0]["original_title"], "學雜費減免申請")
            self.assertEqual(items[0]["category"], "school:tuition")

            removed = storage.remove_pending_translations(["https://example.com.tw/queued-1"])
            self.assertEqual(removed, 1)
            self.assertEqual(storage.list_pending_translations(limit=10), [])

    def test_translate_page_endpoint_queues_untranslated_article(self) -> None:
        from fastapi.testclient import TestClient

        from taiwan_daily.app import create_app

        with tempfile.TemporaryDirectory() as tmpdir:
            storage = SQLiteStorage(Path(tmpdir) / "site.sqlite3")
            service = NewsService(storage=storage, postgres_store=False)
            client = TestClient(create_app(news_service=service))

            resp = client.post(
                "/api/news/translate-page",
                json={
                    "url": "https://example.com.tw/not-yet",
                    "title": "未翻譯新聞",
                    "kind": "news",
                    "source": "CNA",
                    "category": "tech",
                },
            )
            self.assertEqual(resp.status_code, 200)
            payload = resp.json()
            self.assertFalse(payload["translated"])
            self.assertTrue(payload["queued"])
            self.assertIn("စာရင်း", payload["detail"])

            pending = storage.list_pending_translations(limit=10)
            self.assertEqual(len(pending), 1)
            self.assertEqual(pending[0]["url"], "https://example.com.tw/not-yet")
            self.assertEqual(pending[0]["original_title"], "未翻譯新聞")
            self.assertEqual(pending[0]["kind"], "news")

            # A duplicate click must not create a second queue row.
            client.post(
                "/api/news/translate-page",
                json={"url": "https://example.com.tw/not-yet", "title": "未翻譯新聞"},
            )
            self.assertEqual(len(storage.list_pending_translations(limit=10)), 1)

    def test_translate_page_endpoint_returns_saved_page_without_queueing(self) -> None:
        from fastapi.testclient import TestClient

        from taiwan_daily.app import create_app

        with tempfile.TemporaryDirectory() as tmpdir:
            storage = SQLiteStorage(Path(tmpdir) / "saved.sqlite3")
            storage.save_translated_page(
                url="https://example.com.tw/already",
                language="my",
                original_title="已翻譯新聞",
                translated_title="ဘာသာပြန်ပြီးသား ခေါင်းစဉ်",
                original_content="原文。",
                translated_content="မြန်မာဘာသာပြန် အပြည့်အစုံ စာသား။",
                translator_model="gemma4:12b",
            )
            service = NewsService(storage=storage, postgres_store=False)
            client = TestClient(create_app(news_service=service))

            resp = client.post(
                "/api/news/translate-page",
                json={"url": "https://example.com.tw/already", "title": "已翻譯新聞"},
            )
            self.assertEqual(resp.status_code, 200)
            payload = resp.json()
            self.assertEqual(payload["paragraphs"], ["မြန်မာဘာသာပြန် အပြည့်အစုံ စာသား။"])
            self.assertFalse(payload.get("queued"))
            self.assertEqual(storage.list_pending_translations(limit=10), [])

    def test_get_translated_posts_merges_postgres_and_sqlite_without_masking(self) -> None:
        class FakePostgresStore:
            def list_translated_posts(self, limit: int = 20, language: str = "my") -> list[dict]:
                del limit, language
                return [
                    {
                        "url": "https://example.com.tw/pg-only",
                        "title": "PG ထဲမှ သိမ်းဆည်းထားသော သတင်း",
                        "original_title": "PG新聞",
                        "translated_content": "PG မှ မြန်မာဘာသာပြန် စာပိုဒ်။",
                        "paragraphs": ["PG မှ မြန်မာဘာသာပြန် စာပိုဒ်။"],
                        "has_full_page": True,
                        "translated_at": "2026-12-10T01:00:00+00:00",
                    }
                ]

        with tempfile.TemporaryDirectory() as tmpdir:
            storage = SQLiteStorage(Path(tmpdir) / "merge.sqlite3")
            storage.save_translated_page(
                url="https://example.com.tw/sqlite-only",
                language="my",
                original_title="SQLite新聞",
                translated_title="SQLite ထဲမှ သိမ်းဆည်းထားသော သတင်း",
                original_content="原文。",
                translated_content="SQLite မှ မြန်မာဘာသာပြန် စာပိုဒ်။",
                translator_model="gemma4:12b",
            )
            service = NewsService(storage=storage, postgres_store=FakePostgresStore())

            archive = service.get_translated_posts(limit=20)
            urls = [str(post["url"]) for post in archive["posts"]]
            self.assertIn("https://example.com.tw/pg-only", urls)
            self.assertIn("https://example.com.tw/sqlite-only", urls)

    def test_home_page_ollama_rows_merge_postgres_and_sqlite(self) -> None:
        class FakePostgresStore:
            def list_ollama_news(self, limit: int = 10, language: str = "my") -> list[dict]:
                del limit, language
                return [
                    {
                        "url": "https://example.com.tw/pg-row",
                        "title": "PG သတင်းခေါင်းစဉ်",
                        "original_title": "PG標題",
                        "summary": "PG အနှစ်ချုပ်",
                        "translated_at": "2026-12-10T01:00:00+00:00",
                        "translator_model": "gemma4:12b",
                    }
                ]

            def has_translated_pages(self, urls: list[str], language: str = "my") -> set[str]:
                del urls, language
                return set()

        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                storage = SQLiteStorage(Path(tmpdir) / "home_merge.sqlite3")
                storage.save_ollama_news(
                    [
                        {
                            "url": "https://example.com.tw/sqlite-row",
                            "article_id": "sq-1",
                            "original_title": "SQLite標題",
                            "translated_title": "SQLite သတင်းခေါင်းစဉ်",
                            "translated_summary": "SQLite အနှစ်ချုပ်",
                            "source": "CNA",
                            "category": "tech",
                            "published_at": "2026-12-10T00:00:00+00:00",
                            "translator_model": "gemma4:12b",
                        }
                    ]
                )
                service = NewsService(storage=storage, postgres_store=FakePostgresStore())
                service._fetch = AsyncMock(side_effect=AssertionError("Must read merged DB rows"))  # type: ignore[method-assign]

                payload = await service.get_news()
                urls = [str(article["url"]) for article in payload["articles"]]
                self.assertEqual(payload["total"], 2)
                self.assertIn("https://example.com.tw/pg-row", urls)
                self.assertIn("https://example.com.tw/sqlite-row", urls)

        asyncio.run(exercise())

    def test_ollama_cli_translates_pending_queue_before_latest_news(self) -> None:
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

        queued_html = """<!doctype html>
        <html><body><article>
          <p>台灣半導體產業今年再度創下出口新高，多家科技公司擴大在台投資研發中心。</p>
        </article></body></html>"""

        progress_lines: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/v1/models"):
                return httpx.Response(200, json={"data": [{"id": "gemma4:12b"}]})
            if str(request.url) == "https://example.com.tw/queued-story":
                return httpx.Response(200, text=queued_html)
            if request.url.path.endswith("/v1/chat/completions"):
                return httpx.Response(
                    200,
                    json={
                        "choices": [
                            {"message": {"content": "ထိုင်ဝမ် သတင်း မြန်မာဘာသာပြန်ပြီး"}}
                        ]
                    },
                )
            return httpx.Response(404)

        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                storage = SQLiteStorage(Path(tmpdir) / "cli_queue.sqlite3")
                storage.save_pending_translation(
                    _queue_item(
                        "https://example.com.tw/queued-story",
                        original_title="台灣半導體出口創高",
                    )
                )
                pg_store = FakePostgresStore()
                latest_articles = [
                    Article(
                        id="tw-latest-1",
                        title="台灣今日焦點",
                        original_title="台灣今日焦點",
                        summary="",
                        original_summary="",
                        url="https://example.com.tw/latest-1",
                        source="CNA",
                        source_url="https://example.com.tw",
                        category="general",
                        category_label="အထွေထွေ",
                        published_at=datetime(2026, 12, 10, 0, 0, tzinfo=UTC),
                    )
                ]
                service = NewsService(storage=storage, postgres_store=False)
                service._fetch_articles = AsyncMock(  # type: ignore[method-assign]
                    return_value=(latest_articles, [], "Google News RSS")
                )

                async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                    report = await translate_and_save_latest_news(
                        endpoint="http://127.0.0.1:9931/v1",
                        model="gemma4:12b",
                        limit=10,
                        cooldown_seconds=0.0,
                        news_service=service,
                        sqlite_storage=storage,
                        postgres_store=pg_store,
                        client=client,
                        progress_callback=progress_lines.append,
                    )

                self.assertEqual(report["pending_total"], 1)
                self.assertEqual(report["pending_translated"], 1)
                self.assertEqual(report["pending_failed"], 0)
                self.assertEqual(report["translated"], 1)
                # Pending row + latest row both saved to SQLite and PostgreSQL
                self.assertEqual(report["sqlite_saved"], 2)
                self.assertEqual(report["postgres_saved"], 2)

                # The queue entry is removed after successful translation
                self.assertEqual(storage.list_pending_translations(limit=10), [])
                saved_page = storage.get_translated_page(
                    "https://example.com.tw/queued-story", "my"
                )
                self.assertIsNotNone(saved_page)
                self.assertEqual(len(pg_store.saved_pages), 1)

        asyncio.run(exercise())

        joined = "\n".join(progress_lines)
        self.assertIn("[Pending 1/1]", joined)
        # Pending queue must be processed BEFORE latest news fetch
        self.assertLess(
            joined.index("[Pending 1/1]"), joined.index("Fetching latest Taiwan news")
        )

    def test_ollama_cli_pending_only_skips_latest_news(self) -> None:
        from scripts.translate_news_ollama import translate_and_save_latest_news

        queued_html = """<html><body><article>
          <p>台灣研究團隊今日發布最新成果，未來將持續深化在地產業與國際合作。</p>
        </article></body></html>"""

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/v1/models"):
                return httpx.Response(200, json={"data": [{"id": "gemma4:12b"}]})
            if str(request.url) == "https://example.com.tw/pending-only-1":
                return httpx.Response(200, text=queued_html)
            if request.url.path.endswith("/v1/chat/completions"):
                return httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": "မြန်မာ ဘာသာပြန် စာပိုဒ်"}}]},
                )
            return httpx.Response(404)

        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                storage = SQLiteStorage(Path(tmpdir) / "pending_only.sqlite3")
                storage.save_pending_translation(
                    _queue_item("https://example.com.tw/pending-only-1")
                )
                service = NewsService(storage=storage, postgres_store=False)
                service._fetch_articles = AsyncMock(  # type: ignore[method-assign]
                    side_effect=AssertionError("Latest news must not be fetched in pending-only mode")
                )

                async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                    report = await translate_and_save_latest_news(
                        endpoint="http://127.0.0.1:9931/v1",
                        model="gemma4:12b",
                        pending_only=True,
                        cooldown_seconds=0.0,
                        news_service=service,
                        sqlite_storage=storage,
                        postgres_store=False,
                        client=client,
                    )

                self.assertEqual(report["pending_total"], 1)
                self.assertEqual(report["pending_translated"], 1)
                self.assertEqual(report["fetched"], 0)
                self.assertEqual(report["translated"], 0)
                self.assertEqual(storage.list_pending_translations(limit=10), [])

        asyncio.run(exercise())

    def test_school_page_queue_kind_is_preserved_for_cli(self) -> None:
        from fastapi.testclient import TestClient

        from taiwan_daily.app import create_app

        with tempfile.TemporaryDirectory() as tmpdir:
            storage = SQLiteStorage(Path(tmpdir) / "school_queue.sqlite3")
            service = NewsService(storage=storage, postgres_store=False)
            client = TestClient(create_app(news_service=service))

            resp = client.post(
                "/api/news/translate-page",
                json={
                    "url": "https://student.nutc.edu.tw/p/406-1020-1,r1.php",
                    "title": "學雜費減免申請",
                    "kind": "school",
                    "source": "學生事務處 (學務處)",
                    "category": "school:tuition",
                },
            )
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(resp.json()["queued"])

            pending = storage.list_pending_translations(limit=10)
            self.assertEqual(pending[0]["kind"], "school")
            self.assertEqual(pending[0]["category"], "school:tuition")


if __name__ == "__main__":
    unittest.main()

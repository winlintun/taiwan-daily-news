"""TDD tests for translated-news SQLite persistence and cache fallback."""

from __future__ import annotations

import asyncio
import sqlite3
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock

from taiwan_daily.news import Article, translate_with_storage
from taiwan_daily.storage import SQLiteStorage


def make_article(article_id: str = "story-1") -> Article:
    return Article(
        id=article_id,
        title="台灣人工智慧新聞",
        original_title="台灣人工智慧新聞",
        summary="台灣研究團隊公布成果。",
        url=f"https://example.com.tw/{article_id}",
        source="中央社 CNA",
        source_url="https://www.cna.com.tw",
        category="ai",
        category_label="AI ဉာဏ်ရည်တု",
        published_at=datetime(2026, 12, 7, 8, tzinfo=UTC),
    )


class FailingStorage:
    backend_name = "SQLite"

    def get_translations(self, urls: list[str], language: str) -> dict[str, dict[str, str]]:
        raise sqlite3.OperationalError("database is locked")

    def save_articles(self, articles: list[Article], provider: str) -> int:
        raise sqlite3.OperationalError("database is locked")


class SQLiteStorageTests(unittest.TestCase):
    def test_schema_is_lazy_and_translations_are_stored_without_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "news.sqlite3"
            storage = SQLiteStorage(path)
            self.assertFalse(path.exists())
            self.assertEqual(storage.get_translations([], "my"), {})
            self.assertFalse(path.exists())

            article = make_article()
            article.title = "ထိုင်ဝမ် AI သတင်း"
            article.summary = "ထိုင်ဝမ် သုတေသသအဖွဲ့က ရလဒ်များ ထုတ်ပြန်ပါသည်။"
            article.translated = True
            self.assertEqual(storage.save_articles([article], "Google News RSS"), 1)
            self.assertEqual(storage.save_articles([article], "Google News RSS"), 0)
            self.assertTrue(path.exists())

            cached = storage.get_translations([article.url], "my")
            self.assertEqual(cached[article.url]["title"], "ထိုင်ဝမ် AI သတင်း")
            self.assertEqual(cached[article.url]["summary"], article.summary)
            with sqlite3.connect(path) as connection:
                count = connection.execute("SELECT COUNT(*) FROM translated_news").fetchone()[0]
            self.assertEqual(count, 1)

    def test_untranslated_articles_are_not_saved_as_burmese(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = SQLiteStorage(Path(tmp) / "news.sqlite3")
            article = make_article()
            article.translation_error = "ဘာသာပြန် မရသေးပါ"
            self.assertEqual(storage.save_articles([article], "Google News RSS"), 0)
            self.assertEqual(storage.get_translations([article.url], "my"), {})

    def test_cached_translation_avoids_another_translation_api_call(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = SQLiteStorage(Path(tmp) / "news.sqlite3")
            stored = make_article()
            stored.title = "ထိုင်ဝမ် AI သတင်း"
            stored.summary = "မြန်မာ အနှစ်ချုပ်"
            stored.translated = True
            storage.save_articles([stored], "Google News RSS")

            incoming = make_article()
            translator = AsyncMock(return_value="ဘာသာပြန်အသစ်")
            stats = asyncio.run(
                translate_with_storage([incoming], translator, storage, "Google News RSS")
            )
            self.assertEqual(incoming.title, "ထိုင်ဝမ် AI သတင်း")
            self.assertEqual(incoming.summary, "မြန်မာ အနှစ်ချုပ်")
            self.assertTrue(incoming.translated)
            self.assertEqual(stats["cached_count"], 1)
            self.assertEqual(stats["stored_count"], 0)
            self.assertEqual(stats["errors"], 0)
            translator.assert_not_awaited()

    def test_sqlite_failure_does_not_block_translation_or_news_reading(self) -> None:
        article = make_article()
        translator = AsyncMock(return_value="မြန်မာဘာသာပြန်")
        stats = asyncio.run(
            translate_with_storage([article], translator, FailingStorage(), "Google News RSS")
        )
        self.assertEqual(article.title, "မြန်မာဘာသာပြန်")
        self.assertTrue(article.translated)
        self.assertEqual(stats["cached_count"], 0)
        self.assertEqual(stats["stored_count"], 0)
        self.assertEqual(stats["errors"], 2)
        self.assertEqual(translator.await_count, 2)

    def test_list_translated_posts_returns_only_finished_full_pages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = SQLiteStorage(Path(tmp) / "news.sqlite3")
            articles = []
            for idx in range(25):
                article = make_article(f"story-{idx:02d}")
                article.published_at = datetime(2026, 12, 7, 0, idx, tzinfo=UTC)
                article.title = f"မြန်မာ ခေါင်းစဉ် {idx:02d}"
                article.summary = f"မြန်မာ အကျဉ်းချုပ် {idx:02d}"
                article.translated = True
                articles.append(article)
            storage.save_articles(articles, "Google News RSS")
            # Save full-page translations for 22 stories; 3 remain title-only (not finished)
            for idx in range(3, 25):
                storage.save_translated_page(
                    url=f"https://example.com.tw/story-{idx:02d}",
                    language="my",
                    original_title="台灣人工智慧新聞",
                    translated_title=f"မြန်မာ ခေါင်းစဉ် {idx:02d}",
                    original_content="第一段\n\n第二段",
                    translated_content="ပထမအပိုဒ်\n\nဒုတိယအပိုဒ်",
                    translator_model="Hy-MT3-1.8B-Q8_0.gguf",
                )

            posts = storage.list_translated_posts(limit=20, language="my")
            self.assertEqual(len(posts), 20)
            self.assertTrue(all(post["has_full_page"] for post in posts))
            self.assertEqual(posts[0]["title"], "မြန်မာ ခေါင်းစဉ် 24")
            self.assertEqual(posts[0]["paragraphs"], ["ပထမအပိုဒ်", "ဒုတိယအပိုဒ်"])
            self.assertEqual(posts[0]["translator_model"], "Hy-MT3-1.8B-Q8_0.gguf")
            self.assertEqual(posts[-1]["title"], "မြန်မာ ခေါင်းစဉ် 05")

    def test_list_translated_posts_excludes_unfinished_or_non_burmese_pages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = SQLiteStorage(Path(tmp) / "news.sqlite3")
            unfinished = make_article("unfinished-1")
            unfinished.title = "မြန်မာ ခေါင်းစဉ်သာ ရှိသေးသည်"
            unfinished.translated = True
            finished = make_article("finished-1")
            finished.title = "မြန်မာ အပြည့်အစုံ ပြီးစီးပြီး"
            finished.translated = True
            storage.save_articles([unfinished, finished], "Google News RSS")

            # Save a non-Burmese page (translation did not finish properly)
            storage.save_translated_page(
                url="https://example.com.tw/chinese-only",
                language="my",
                original_title="只有中文",
                translated_title="只有中文",
                original_content="這是一段中文新聞內容。",
                translated_content="這是一段中文新聞內容。",
                translator_model="Hy-MT3-1.8B-Q8_0.gguf",
            )
            # Save a properly finished Burmese full-page translation
            storage.save_translated_page(
                url=finished.url,
                language="my",
                original_title="台灣人工智慧新聞",
                translated_title="မြန်မာ အပြည့်အစုံ ပြီးစီးပြီး",
                original_content="第一段\n\n第二段",
                translated_content="ပထမအပိုဒ် မြန်မာဘာသာပြန်\n\nဒုတိယအပိုဒ် မြန်မာဘာသာပြန်",
                translator_model="Hy-MT3-1.8B-Q8_0.gguf",
            )

            posts = storage.list_translated_posts(limit=20, language="my")
            self.assertEqual(len(posts), 1)
            self.assertEqual(posts[0]["url"], finished.url)
            self.assertTrue(posts[0]["has_full_page"])

    def test_feed_cache_persists_and_expires_by_ttl(self) -> None:
        import time

        with tempfile.TemporaryDirectory() as tmp:
            storage = SQLiteStorage(Path(tmp) / "news.sqlite3")
            payload = {"articles": [{"id": "1"}], "total": 1}
            now = time.time()
            storage.save_feed_cache("world_news", payload, fetched_at_epoch=now)

            hit = storage.get_feed_cache("world_news", max_age_seconds=600)
            self.assertIsNotNone(hit)
            assert hit is not None
            cached_payload, remaining = hit
            self.assertEqual(cached_payload, payload)
            self.assertGreater(remaining, 0)
            self.assertLessEqual(remaining, 600)

            storage.save_feed_cache("world_news", payload, fetched_at_epoch=now - 605)
            expired = storage.get_feed_cache("world_news", max_age_seconds=600)
            self.assertIsNone(expired)


if __name__ == "__main__":
    unittest.main()

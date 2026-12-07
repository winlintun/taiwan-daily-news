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


if __name__ == "__main__":
    unittest.main()

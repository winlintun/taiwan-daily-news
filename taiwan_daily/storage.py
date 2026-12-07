"""Translated-news storage contract and lazy SQLite implementation."""

from __future__ import annotations

import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from taiwan_daily.news import Article

SCHEMA = """
CREATE TABLE IF NOT EXISTS translated_news (
    url TEXT NOT NULL,
    language TEXT NOT NULL,
    article_id TEXT NOT NULL,
    original_title TEXT NOT NULL,
    translated_title TEXT NOT NULL,
    original_summary TEXT NOT NULL DEFAULT '',
    translated_summary TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL,
    provider TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    postgres_synced_at TEXT,
    PRIMARY KEY (url, language)
);
CREATE INDEX IF NOT EXISTS idx_translated_news_published
ON translated_news(published_at DESC);
CREATE INDEX IF NOT EXISTS idx_translated_news_sync
ON translated_news(postgres_synced_at);
"""


class ArticleStorage(Protocol):
    """Storage boundary for SQLite now and PostgreSQL in the approved later phase."""

    backend_name: str

    def get_translations(self, urls: list[str], language: str) -> dict[str, dict[str, str]]:
        """Return cached Burmese titles and summaries keyed by canonical article URL."""

    def save_articles(self, articles: list[Article], provider: str) -> int:
        """Insert successful translations and return the number of new rows."""


class SQLiteStorage:
    """Store immutable URL+language translations without overwriting existing rows."""

    backend_name = "SQLite"

    def __init__(self, path: Path) -> None:
        self.path = path
        self._ready = False
        self._lock = threading.Lock()

    def _ensure_schema(self) -> None:
        if self._ready:
            return
        with self._lock:
            if self._ready:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(self.path, timeout=5.0) as connection:
                connection.execute("PRAGMA journal_mode=WAL")
                connection.execute("PRAGMA busy_timeout=5000")
                connection.executescript(SCHEMA)
            self._ready = True

    def get_translations(self, urls: list[str], language: str) -> dict[str, dict[str, str]]:
        if not urls:
            return {}
        self._ensure_schema()
        translations: dict[str, dict[str, str]] = {}
        with sqlite3.connect(self.path, timeout=5.0) as connection:
            for url in urls:
                row = connection.execute(
                    """
                    SELECT translated_title, translated_summary
                    FROM translated_news
                    WHERE language = ? AND url = ?
                    """,
                    (language, url),
                ).fetchone()
                if row:
                    translations[url] = {"title": row[0], "summary": row[1]}
        return translations

    def save_articles(self, articles: list[Article], provider: str) -> int:
        translated = [article for article in articles if article.translated]
        if not translated:
            return 0
        self._ensure_schema()
        fetched_at = datetime.now(UTC).isoformat()
        rows = [
            (
                article.url,
                "my",
                article.id,
                article.original_title,
                article.title,
                article.original_summary or "",
                article.summary,
                article.source,
                article.category,
                article.published_at.isoformat(),
                provider,
                fetched_at,
            )
            for article in translated
        ]
        with sqlite3.connect(self.path, timeout=5.0) as connection:
            before = connection.total_changes
            connection.executemany(
                """
                INSERT OR IGNORE INTO translated_news (
                    url, language, article_id, original_title, translated_title,
                    original_summary, translated_summary, source, category,
                    published_at, provider, fetched_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            return connection.total_changes - before

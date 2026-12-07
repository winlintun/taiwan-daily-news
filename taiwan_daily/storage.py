"""Translated-news storage contract and lazy SQLite implementation."""

from __future__ import annotations

import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import urlsplit, urlunsplit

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
CREATE TABLE IF NOT EXISTS translated_pages (
    url TEXT NOT NULL,
    language TEXT NOT NULL,
    original_title TEXT NOT NULL DEFAULT '',
    translated_title TEXT NOT NULL DEFAULT '',
    original_content TEXT NOT NULL,
    translated_content TEXT NOT NULL,
    translator_model TEXT NOT NULL DEFAULT '',
    translated_at TEXT NOT NULL,
    postgres_synced_at TEXT,
    PRIMARY KEY (url, language)
);
CREATE INDEX IF NOT EXISTS idx_translated_pages_time
ON translated_pages(translated_at DESC);
"""


class ArticleStorage(Protocol):
    """Storage boundary for SQLite now and PostgreSQL in the approved later phase."""

    backend_name: str

    def get_translations(self, urls: list[str], language: str) -> dict[str, dict[str, str]]:
        """Return cached Burmese titles and summaries keyed by canonical article URL."""

    def save_articles(self, articles: list[Article], provider: str) -> int:
        """Insert successful translations and return the number of new rows."""

    def get_translated_page(self, url: str, language: str = "my") -> dict[str, str] | None:
        """Return a cached full-page translation by canonical URL and language."""

    def save_translated_page(
        self,
        *,
        url: str,
        language: str,
        original_title: str,
        translated_title: str,
        original_content: str,
        translated_content: str,
        translator_model: str,
    ) -> bool:
        """Insert a full-page translation without overwriting existing rows."""

    def has_translated_pages(self, urls: list[str], language: str = "my") -> set[str]:
        """Return the subset of canonical URLs that already have saved full-page translations."""

    def list_translated_posts(
        self, limit: int = 20, language: str = "my"
    ) -> list[dict[str, Any]]:
        """Return the latest saved translated posts joined with any saved full pages."""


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

    def get_translated_page(self, url: str, language: str = "my") -> dict[str, str] | None:
        if not url:
            return None
        self._ensure_schema()
        with sqlite3.connect(self.path, timeout=5.0) as connection:
            row = connection.execute(
                """
                SELECT original_title, translated_title, original_content,
                       translated_content, translator_model, translated_at
                FROM translated_pages
                WHERE language = ? AND url = ?
                """,
                (language, url),
            ).fetchone()
        if not row:
            return None
        return {
            "url": url,
            "original_title": row[0],
            "translated_title": row[1],
            "original_content": row[2],
            "translated_content": row[3],
            "translator_model": row[4],
            "translated_at": row[5],
        }

    def save_translated_page(
        self,
        *,
        url: str,
        language: str,
        original_title: str,
        translated_title: str,
        original_content: str,
        translated_content: str,
        translator_model: str,
    ) -> bool:
        if not url or not translated_content.strip():
            return False
        self._ensure_schema()
        translated_at = datetime.now(UTC).isoformat()
        with sqlite3.connect(self.path, timeout=5.0) as connection:
            before = connection.total_changes
            connection.execute(
                """
                INSERT OR IGNORE INTO translated_pages (
                    url, language, original_title, translated_title,
                    original_content, translated_content, translator_model, translated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    url,
                    language,
                    original_title,
                    translated_title,
                    original_content,
                    translated_content,
                    translator_model,
                    translated_at,
                ),
            )
            return (connection.total_changes - before) > 0

    def has_translated_pages(self, urls: list[str], language: str = "my") -> set[str]:
        if not urls:
            return set()
        self._ensure_schema()
        found: set[str] = set()
        with sqlite3.connect(self.path, timeout=5.0) as connection:
            for url in urls:
                row = connection.execute(
                    "SELECT 1 FROM translated_pages WHERE language = ? AND url = ?",
                    (language, url),
                ).fetchone()
                if row:
                    found.add(url)
        return found

    @staticmethod
    def _canonical_url(url: str) -> str:
        parts = urlsplit(url.strip())
        return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, "", ""))

    def list_translated_posts(
        self, limit: int = 20, language: str = "my"
    ) -> list[dict[str, Any]]:
        if limit <= 0 or not self.path.exists():
            return []
        self._ensure_schema()
        with sqlite3.connect(self.path, timeout=5.0) as connection:
            news_rows = connection.execute(
                """
                SELECT url, article_id, original_title, translated_title,
                       original_summary, translated_summary, source, category,
                       published_at, provider, fetched_at
                FROM translated_news
                WHERE language = ?
                ORDER BY published_at DESC, fetched_at DESC
                LIMIT ?
                """,
                (language, limit),
            ).fetchall()
            page_rows = connection.execute(
                """
                SELECT url, original_title, translated_title, original_content,
                       translated_content, translator_model, translated_at
                FROM translated_pages
                WHERE language = ?
                ORDER BY translated_at DESC
                LIMIT ?
                """,
                (language, max(limit * 2, 50)),
            ).fetchall()

        pages_by_canonical: dict[str, dict[str, str]] = {}
        for row in page_rows:
            canonical = self._canonical_url(str(row[0]))
            pages_by_canonical[canonical] = {
                "url": str(row[0]),
                "original_title": str(row[1] or ""),
                "translated_title": str(row[2] or ""),
                "original_content": str(row[3] or ""),
                "translated_content": str(row[4] or ""),
                "translator_model": str(row[5] or ""),
                "translated_at": str(row[6] or ""),
            }

        posts: list[dict[str, Any]] = []
        seen_canonical: set[str] = set()
        for row in news_rows:
            url = str(row[0])
            canonical = self._canonical_url(url)
            seen_canonical.add(canonical)
            page = pages_by_canonical.get(canonical)
            translated_content = page["translated_content"] if page else ""
            paragraphs = [p for p in translated_content.split("\n\n") if p.strip()]
            posts.append(
                {
                    "url": url,
                    "article_id": str(row[1]),
                    "original_title": str(row[2]),
                    "title": str(row[3]),
                    "original_summary": str(row[4] or ""),
                    "summary": str(row[5] or ""),
                    "source": str(row[6] or ""),
                    "category": str(row[7] or ""),
                    "published_at": str(row[8] or ""),
                    "provider": str(row[9] or ""),
                    "fetched_at": str(row[10] or ""),
                    "has_full_page": bool(paragraphs),
                    "translated_content": translated_content,
                    "original_content": page["original_content"] if page else "",
                    "paragraphs": paragraphs,
                    "translator_model": page["translator_model"] if page else "",
                    "translated_at": page["translated_at"] if page else "",
                }
            )

        for canonical, page in pages_by_canonical.items():
            if canonical in seen_canonical:
                continue
            translated_content = page["translated_content"]
            paragraphs = [p for p in translated_content.split("\n\n") if p.strip()]
            posts.append(
                {
                    "url": page["url"],
                    "article_id": canonical,
                    "original_title": page["original_title"],
                    "title": page["translated_title"] or page["original_title"],
                    "original_summary": "",
                    "summary": paragraphs[0][:240] if paragraphs else "",
                    "source": "",
                    "category": "",
                    "published_at": page["translated_at"],
                    "provider": page["translator_model"] or "Local",
                    "fetched_at": page["translated_at"],
                    "has_full_page": bool(paragraphs),
                    "translated_content": translated_content,
                    "original_content": page["original_content"],
                    "paragraphs": paragraphs,
                    "translator_model": page["translator_model"],
                    "translated_at": page["translated_at"],
                }
            )

        posts.sort(
            key=lambda item: (
                str(item.get("published_at") or ""),
                str(item.get("translated_at") or ""),
                str(item.get("fetched_at") or ""),
            ),
            reverse=True,
        )
        return posts[:limit]

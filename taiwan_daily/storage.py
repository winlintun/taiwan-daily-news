"""Translated-news storage contract and lazy SQLite implementation."""

from __future__ import annotations

import importlib
import json
import os
import re
import sqlite3
import threading
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import quote, urlsplit, urlunsplit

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
CREATE TABLE IF NOT EXISTS feed_cache (
    cache_key TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL,
    fetched_at_epoch REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS ollama_translated_news (
    url TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'my',
    article_id TEXT NOT NULL,
    original_title TEXT NOT NULL,
    translated_title TEXT NOT NULL,
    original_summary TEXT NOT NULL DEFAULT '',
    translated_summary TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT 'Ollama',
    translator_model TEXT NOT NULL DEFAULT '',
    translated_at TEXT NOT NULL,
    PRIMARY KEY (url, language)
);
CREATE INDEX IF NOT EXISTS idx_ollama_translated_news_published
ON ollama_translated_news(published_at DESC);
CREATE TABLE IF NOT EXISTS pending_translations (
    url TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'my',
    kind TEXT NOT NULL DEFAULT 'news',
    original_title TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL DEFAULT '',
    requested_at TEXT NOT NULL,
    PRIMARY KEY (url, language)
);
CREATE INDEX IF NOT EXISTS idx_pending_translations_time
ON pending_translations(requested_at);
"""

POSTGRES_OLLAMA_SCHEMA = """
CREATE TABLE IF NOT EXISTS ollama_translated_news (
    url TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'my',
    article_id TEXT NOT NULL,
    original_title TEXT NOT NULL,
    translated_title TEXT NOT NULL,
    original_summary TEXT NOT NULL DEFAULT '',
    translated_summary TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT 'Ollama',
    translator_model TEXT NOT NULL DEFAULT '',
    translated_at TEXT NOT NULL,
    PRIMARY KEY (url, language)
);
CREATE INDEX IF NOT EXISTS idx_ollama_translated_news_published
ON ollama_translated_news(published_at DESC);
CREATE TABLE IF NOT EXISTS translated_pages (
    url TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'my',
    original_title TEXT NOT NULL DEFAULT '',
    translated_title TEXT NOT NULL DEFAULT '',
    original_content TEXT NOT NULL,
    translated_content TEXT NOT NULL,
    translator_model TEXT NOT NULL DEFAULT '',
    translated_at TEXT NOT NULL,
    PRIMARY KEY (url, language)
);
CREATE INDEX IF NOT EXISTS idx_pg_translated_pages_time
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

    @staticmethod
    def _has_burmese_text(text: str) -> bool:
        return bool(re.search(r"[\u1000-\u109f]", text))

    def list_translated_posts(
        self, limit: int = 20, language: str = "my"
    ) -> list[dict[str, Any]]:
        if limit <= 0 or not self.path.exists():
            return []
        self._ensure_schema()
        with sqlite3.connect(self.path, timeout=5.0) as connection:
            page_rows = connection.execute(
                """
                SELECT url, original_title, translated_title, original_content,
                       translated_content, translator_model, translated_at
                FROM translated_pages
                WHERE language = ?
                ORDER BY translated_at DESC
                LIMIT ?
                """,
                (language, max(limit * 4, 100)),
            ).fetchall()
            news_rows = connection.execute(
                """
                SELECT url, article_id, original_title, translated_title,
                       original_summary, translated_summary, source, category,
                       published_at, provider, fetched_at
                FROM translated_news
                WHERE language = ?
                """,
                (language,),
            ).fetchall()

        news_by_canonical: dict[str, dict[str, str]] = {}
        for row in news_rows:
            canonical = self._canonical_url(str(row[0]))
            news_by_canonical[canonical] = {
                "url": str(row[0]),
                "article_id": str(row[1]),
                "original_title": str(row[2] or ""),
                "title": str(row[3] or ""),
                "original_summary": str(row[4] or ""),
                "summary": str(row[5] or ""),
                "source": str(row[6] or ""),
                "category": str(row[7] or ""),
                "published_at": str(row[8] or ""),
                "provider": str(row[9] or ""),
                "fetched_at": str(row[10] or ""),
            }

        posts: list[dict[str, Any]] = []
        seen_canonical: set[str] = set()
        for row in page_rows:
            page_url = str(row[0])
            canonical = self._canonical_url(page_url)
            if canonical in seen_canonical:
                continue
            translated_content = str(row[4] or "")
            paragraphs = [p for p in translated_content.split("\n\n") if p.strip()]
            if not paragraphs or not self._has_burmese_text(translated_content):
                continue
            seen_canonical.add(canonical)
            news = news_by_canonical.get(canonical)
            original_title = (news["original_title"] if news else "") or str(row[1] or "")
            translated_title = (
                (news["title"] if news else "")
                or str(row[2] or "")
                or original_title
            )
            posts.append(
                {
                    "url": news["url"] if news else page_url,
                    "article_id": news["article_id"] if news else canonical,
                    "original_title": original_title,
                    "title": translated_title,
                    "original_summary": news["original_summary"] if news else "",
                    "summary": (
                        news["summary"]
                        if news and news["summary"]
                        else paragraphs[0][:240]
                    ),
                    "source": news["source"] if news else "",
                    "category": news["category"] if news else "",
                    "published_at": (news["published_at"] if news else "") or str(row[6] or ""),
                    "provider": (news["provider"] if news else "") or str(row[5] or "") or "Local",
                    "fetched_at": (news["fetched_at"] if news else "") or str(row[6] or ""),
                    "has_full_page": True,
                    "translated_content": translated_content,
                    "original_content": str(row[3] or ""),
                    "paragraphs": paragraphs,
                    "translator_model": str(row[5] or ""),
                    "translated_at": str(row[6] or ""),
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

    def get_feed_cache(
        self, cache_key: str, max_age_seconds: float
    ) -> tuple[dict[str, Any], float] | None:
        """Return (payload, remaining_seconds) if a non-expired cached feed exists."""
        if not cache_key or max_age_seconds <= 0 or not self.path.exists():
            return None
        self._ensure_schema()
        with sqlite3.connect(self.path, timeout=5.0) as connection:
            row = connection.execute(
                """
                SELECT payload_json, fetched_at_epoch
                FROM feed_cache
                WHERE cache_key = ?
                """,
                (cache_key,),
            ).fetchone()
        if not row:
            return None
        payload_json, fetched_at_epoch = str(row[0]), float(row[1])
        elapsed = max(0.0, time.time() - fetched_at_epoch)
        remaining = float(max_age_seconds) - elapsed
        if remaining <= 0:
            return None
        payload = json.loads(payload_json)
        if not isinstance(payload, dict):
            return None
        return payload, remaining

    def save_feed_cache(
        self,
        cache_key: str,
        payload: dict[str, Any],
        fetched_at_epoch: float | None = None,
    ) -> None:
        """Persist a serialized feed payload with its fetch timestamp."""
        if not cache_key:
            return
        self._ensure_schema()
        timestamp = time.time() if fetched_at_epoch is None else float(fetched_at_epoch)
        serialized = json.dumps(payload, ensure_ascii=False)
        with sqlite3.connect(self.path, timeout=5.0) as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO feed_cache (
                    cache_key, payload_json, fetched_at_epoch
                ) VALUES (?, ?, ?)
                """,
                (cache_key, serialized, timestamp),
            )

    def save_ollama_news(
        self, items: list[dict[str, Any]], language: str = "my"
    ) -> int:
        """Upsert locally translated Ollama news articles into ollama_translated_news."""
        valid = [item for item in items if str(item.get("url") or "").strip()]
        if not valid:
            return 0
        self._ensure_schema()
        now_iso = datetime.now(UTC).isoformat()
        rows = [
            (
                str(item["url"]).strip(),
                language,
                str(item.get("article_id") or item.get("id") or item["url"]).strip(),
                str(item.get("original_title") or item.get("title") or ""),
                str(item.get("translated_title") or item.get("title") or ""),
                str(item.get("original_summary") or ""),
                str(item.get("translated_summary") or item.get("summary") or ""),
                str(item.get("source") or ""),
                str(item.get("category") or "general"),
                str(item.get("published_at") or now_iso),
                str(item.get("provider") or "Ollama"),
                str(item.get("translator_model") or ""),
                str(item.get("translated_at") or now_iso),
            )
            for item in valid
        ]
        with sqlite3.connect(self.path, timeout=5.0) as connection:
            connection.executemany(
                """
                INSERT INTO ollama_translated_news (
                    url, language, article_id, original_title, translated_title,
                    original_summary, translated_summary, source, category,
                    published_at, provider, translator_model, translated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(url, language) DO UPDATE SET
                    article_id = excluded.article_id,
                    original_title = excluded.original_title,
                    translated_title = excluded.translated_title,
                    original_summary = excluded.original_summary,
                    translated_summary = excluded.translated_summary,
                    source = excluded.source,
                    category = excluded.category,
                    published_at = excluded.published_at,
                    provider = excluded.provider,
                    translator_model = excluded.translator_model,
                    translated_at = excluded.translated_at
                """,
                rows,
            )
        return len(rows)

    def list_ollama_news(
        self, limit: int = 10, language: str = "my"
    ) -> list[dict[str, Any]]:
        """Return latest Ollama-translated news rows formatted for the news website."""
        if limit <= 0 or not self.path.exists():
            return []
        self._ensure_schema()
        with sqlite3.connect(self.path, timeout=5.0) as connection:
            rows = connection.execute(
                """
                SELECT url, article_id, original_title, translated_title,
                       original_summary, translated_summary, source, category,
                       published_at, provider, translator_model, translated_at
                FROM ollama_translated_news
                WHERE language = ?
                ORDER BY published_at DESC, translated_at DESC
                LIMIT ?
                """,
                (language, int(limit)),
            ).fetchall()
        return [
            {
                "id": str(row[1]),
                "title": str(row[3] or row[2]),
                "original_title": str(row[2]),
                "summary": str(row[5] or row[4]),
                "original_summary": str(row[4]),
                "url": str(row[0]),
                "source": str(row[6]),
                "category": str(row[7] or "general"),
                "published_at": str(row[8]),
                "provider": str(row[9] or "Ollama"),
                "translator_model": str(row[10]),
                "translated_at": str(row[11]),
                "translated": True,
                "has_saved_page": False,
            }
            for row in rows
        ]

    def save_pending_translation(
        self, item: Mapping[str, Any], language: str = "my"
    ) -> bool:
        """Queue an untranslated article for the manual Ollama CLI (INSERT OR IGNORE)."""
        url = str(item.get("url") or "").strip()
        if not url:
            return False
        self._ensure_schema()
        now_iso = datetime.now(UTC).isoformat()
        with sqlite3.connect(self.path, timeout=5.0) as connection:
            before = connection.total_changes
            connection.execute(
                """
                INSERT OR IGNORE INTO pending_translations (
                    url, language, kind, original_title, source, category,
                    published_at, requested_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    url,
                    language,
                    str(item.get("kind") or "news"),
                    str(item.get("original_title") or ""),
                    str(item.get("source") or ""),
                    str(item.get("category") or ""),
                    str(item.get("published_at") or ""),
                    now_iso,
                ),
            )
            return (connection.total_changes - before) > 0

    def list_pending_translations(
        self, limit: int = 100, language: str = "my"
    ) -> list[dict[str, Any]]:
        """Return user-requested untranslated articles, oldest request first."""
        if limit <= 0 or not self.path.exists():
            return []
        self._ensure_schema()
        with sqlite3.connect(self.path, timeout=5.0) as connection:
            rows = connection.execute(
                """
                SELECT url, kind, original_title, source, category, published_at, requested_at
                FROM pending_translations
                WHERE language = ?
                ORDER BY requested_at ASC
                LIMIT ?
                """,
                (language, int(limit)),
            ).fetchall()
        return [
            {
                "url": str(row[0]),
                "kind": str(row[1] or "news"),
                "original_title": str(row[2] or ""),
                "source": str(row[3] or ""),
                "category": str(row[4] or ""),
                "published_at": str(row[5] or ""),
                "requested_at": str(row[6] or ""),
            }
            for row in rows
        ]

    def remove_pending_translations(self, urls: list[str], language: str = "my") -> int:
        """Remove queue entries after a successful translation."""
        cleaned = [str(url or "").strip() for url in urls if str(url or "").strip()]
        if not cleaned:
            return 0
        self._ensure_schema()
        with sqlite3.connect(self.path, timeout=5.0) as connection:
            before = connection.total_changes
            connection.executemany(
                "DELETE FROM pending_translations WHERE language = ? AND url = ?",
                [(language, url) for url in cleaned],
            )
            return connection.total_changes - before


def build_postgres_dsn(env: Mapping[str, str] | None = None) -> str | None:
    """Build a PostgreSQL DSN from .env variables without logging credentials."""
    source = os.environ if env is None else env
    raw_url = (
        str(source.get("DATABASE_URL") or source.get("TAIWAN_DAILY_POSTGRES_URL") or "").strip()
    )
    user = str(
        source.get("DATABASE_USER")
        or source.get("DATABASE_USERNAME")
        or source.get("POSTGRES_USER")
        or ""
    ).strip()
    password = str(
        source.get("DATABASE_PASSWORD") or source.get("POSTGRES_PASSWORD") or ""
    ).strip()

    if not raw_url:
        host = str(source.get("DATABASE_HOST") or source.get("POSTGRES_HOST") or "").strip()
        if not host:
            return None
        port = str(source.get("DATABASE_PORT") or source.get("POSTGRES_PORT") or "5432").strip()
        dbname = str(
            source.get("DATABASE_NAME") or source.get("POSTGRES_DB") or "taiwan_daily"
        ).strip()
        raw_url = f"postgresql://{host}:{port}/{dbname}"

    if "://" not in raw_url:
        raw_url = f"postgresql://{raw_url}"

    parts = urlsplit(raw_url)
    if parts.username is None and user:
        encoded_user = quote(user, safe="")
        auth = f"{encoded_user}:{quote(password, safe='')}" if password else encoded_user
        netloc = f"{auth}@{parts.netloc}"
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    return raw_url


class PostgresOllamaNewsStore:
    """Direct PostgreSQL writer/reader for ollama_translated_news (lazy driver import)."""

    backend_name = "PostgreSQL"

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self._ready = False
        self._lock = threading.Lock()

    def _connect(self) -> Any:
        for mod_name in ("psycopg", "psycopg2"):
            try:
                driver = importlib.import_module(mod_name)
                try:
                    return driver.connect(self.dsn, connect_timeout=10)
                except Exception as exc:
                    detail = re.sub(r"://[^@\s]+@", "://***@", str(exc)).strip()
                    short = detail.splitlines()[0][:180] if detail else type(exc).__name__
                    raise RuntimeError(
                        f"PostgreSQL connection failed ({type(exc).__name__}: {short})"
                    ) from exc
            except ImportError:
                continue
        raise RuntimeError(
            "PostgreSQL driver not installed. Install with: pip install 'psycopg[binary]'"
        )

    def _ensure_schema(self) -> None:
        if self._ready:
            return
        with self._lock:
            if self._ready:
                return
            try:
                with self._connect() as conn:
                    with conn.cursor() as cur:
                        for stmt in POSTGRES_OLLAMA_SCHEMA.strip().split(";"):
                            cleaned = stmt.strip()
                            if cleaned:
                                cur.execute(cleaned)
                    conn.commit()
            except RuntimeError:
                raise
            except Exception as exc:
                raise RuntimeError(
                    f"PostgreSQL schema init failed ({type(exc).__name__})"
                ) from exc
            self._ready = True

    def save_ollama_news(
        self, items: list[dict[str, Any]], language: str = "my"
    ) -> int:
        valid = [item for item in items if str(item.get("url") or "").strip()]
        if not valid:
            return 0
        self._ensure_schema()
        now_iso = datetime.now(UTC).isoformat()
        sql = """
            INSERT INTO ollama_translated_news (
                url, language, article_id, original_title, translated_title,
                original_summary, translated_summary, source, category,
                published_at, provider, translator_model, translated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT(url, language) DO UPDATE SET
                article_id = EXCLUDED.article_id,
                original_title = EXCLUDED.original_title,
                translated_title = EXCLUDED.translated_title,
                original_summary = EXCLUDED.original_summary,
                translated_summary = EXCLUDED.translated_summary,
                source = EXCLUDED.source,
                category = EXCLUDED.category,
                published_at = EXCLUDED.published_at,
                provider = EXCLUDED.provider,
                translator_model = EXCLUDED.translator_model,
                translated_at = EXCLUDED.translated_at
        """
        rows = [
            (
                str(item["url"]).strip(),
                language,
                str(item.get("article_id") or item.get("id") or item["url"]).strip(),
                str(item.get("original_title") or item.get("title") or ""),
                str(item.get("translated_title") or item.get("title") or ""),
                str(item.get("original_summary") or ""),
                str(item.get("translated_summary") or item.get("summary") or ""),
                str(item.get("source") or ""),
                str(item.get("category") or "general"),
                str(item.get("published_at") or now_iso),
                str(item.get("provider") or "Ollama"),
                str(item.get("translator_model") or ""),
                str(item.get("translated_at") or now_iso),
            )
            for item in valid
        ]
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.executemany(sql, rows)
                conn.commit()
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(f"PostgreSQL write failed ({type(exc).__name__})") from exc
        return len(rows)

    def list_ollama_news(
        self, limit: int = 10, language: str = "my"
    ) -> list[dict[str, Any]]:
        if limit <= 0:
            return []
        self._ensure_schema()
        try:
            with self._connect() as conn, conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT url, article_id, original_title, translated_title,
                           original_summary, translated_summary, source, category,
                           published_at, provider, translator_model, translated_at
                    FROM ollama_translated_news
                    WHERE language = %s
                    ORDER BY published_at DESC, translated_at DESC
                    LIMIT %s
                    """,
                    (language, int(limit)),
                )
                rows = cur.fetchall()
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(f"PostgreSQL read failed ({type(exc).__name__})") from exc
        return [
            {
                "id": str(row[1]),
                "title": str(row[3] or row[2]),
                "original_title": str(row[2]),
                "summary": str(row[5] or row[4]),
                "original_summary": str(row[4]),
                "url": str(row[0]),
                "source": str(row[6]),
                "category": str(row[7] or "general"),
                "published_at": str(row[8]),
                "provider": str(row[9] or "Ollama"),
                "translator_model": str(row[10]),
                "translated_at": str(row[11]),
                "translated": True,
                "has_saved_page": False,
            }
            for row in rows
        ]

    def save_translated_page(
        self,
        *,
        url: str,
        language: str = "my",
        original_title: str,
        translated_title: str,
        original_content: str,
        translated_content: str,
        translator_model: str = "",
    ) -> bool:
        cleaned_url = url.strip()
        if not cleaned_url or not translated_content.strip():
            return False
        self._ensure_schema()
        now_iso = datetime.now(UTC).isoformat()
        sql = """
            INSERT INTO translated_pages (
                url, language, original_title, translated_title,
                original_content, translated_content, translator_model, translated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT(url, language) DO UPDATE SET
                original_title = EXCLUDED.original_title,
                translated_title = EXCLUDED.translated_title,
                original_content = EXCLUDED.original_content,
                translated_content = EXCLUDED.translated_content,
                translator_model = EXCLUDED.translator_model,
                translated_at = EXCLUDED.translated_at
        """
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        sql,
                        (
                            cleaned_url,
                            language,
                            original_title,
                            translated_title,
                            original_content,
                            translated_content,
                            translator_model,
                            now_iso,
                        ),
                    )
                conn.commit()
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(f"PostgreSQL page write failed ({type(exc).__name__})") from exc
        return True

    def get_translated_page(
        self, url: str, language: str = "my"
    ) -> dict[str, str] | None:
        cleaned_url = url.strip()
        if not cleaned_url:
            return None
        self._ensure_schema()
        try:
            with self._connect() as conn, conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT original_title, translated_title, original_content,
                           translated_content, translator_model, translated_at
                    FROM translated_pages
                    WHERE url = %s AND language = %s
                    """,
                    (cleaned_url, language),
                )
                row = cur.fetchone()
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(f"PostgreSQL page read failed ({type(exc).__name__})") from exc
        if not row:
            return None
        return {
            "original_title": str(row[0] or ""),
            "translated_title": str(row[1] or ""),
            "original_content": str(row[2] or ""),
            "translated_content": str(row[3] or ""),
            "translator_model": str(row[4] or ""),
            "translated_at": str(row[5] or ""),
        }

    def has_translated_pages(self, urls: list[str], language: str = "my") -> set[str]:
        cleaned = [u.strip() for u in urls if u and u.strip()]
        if not cleaned:
            return set()
        self._ensure_schema()
        try:
            with self._connect() as conn, conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT url FROM translated_pages
                    WHERE language = %s AND url = ANY(%s)
                    """,
                    (language, cleaned),
                )
                rows = cur.fetchall()
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(f"PostgreSQL page lookup failed ({type(exc).__name__})") from exc
        return {str(row[0]) for row in rows if row and row[0]}

    def list_translated_posts(
        self, limit: int = 20, language: str = "my"
    ) -> list[dict[str, Any]]:
        if limit <= 0:
            return []
        self._ensure_schema()
        try:
            with self._connect() as conn, conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT url, original_title, translated_title, original_content,
                           translated_content, translator_model, translated_at
                    FROM translated_pages
                    WHERE language = %s
                    ORDER BY translated_at DESC
                    LIMIT %s
                    """,
                    (language, int(limit)),
                )
                rows = cur.fetchall()
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(f"PostgreSQL pages list failed ({type(exc).__name__})") from exc
        posts: list[dict[str, Any]] = []
        for row in rows:
            translated_content = str(row[4] or "")
            paragraphs = [p.strip() for p in translated_content.split("\n\n") if p.strip()]
            if not paragraphs:
                continue
            translated_title = str(row[2] or row[1] or "")
            posts.append(
                {
                    "url": str(row[0]),
                    "title": translated_title,
                    "original_title": str(row[1] or ""),
                    "translated_title": translated_title,
                    "summary": paragraphs[0],
                    "original_content": str(row[3] or ""),
                    "translated_content": translated_content,
                    "paragraphs": paragraphs,
                    "has_full_page": True,
                    "translator_model": str(row[5] or ""),
                    "translated_at": str(row[6] or ""),
                }
            )
        return posts

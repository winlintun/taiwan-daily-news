"""Google News RSS aggregation and best-effort Burmese translation."""

from __future__ import annotations

import asyncio
import hashlib
import html
import ipaddress
import json
import logging
import os
import re
import sqlite3
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

import defusedxml.ElementTree as ET
import httpx

from harness.env_loader import load_dotenv_file
from taiwan_daily.local_translator import (
    AUTO_TRANSLATE_LLAMA_MODEL,
    DEFAULT_LLAMA_ENDPOINT,
    DEFAULT_LLAMA_MODEL,
    LocalLlamaTranslator,
)
from taiwan_daily.storage import (
    ArticleStorage,
    PostgresOllamaNewsStore,
    SQLiteStorage,
    build_postgres_dsn,
)

logger = logging.getLogger(__name__)
GOOGLE_NEWS_URL = "https://news.google.com/rss/search"
GOOGLE_NEWS_BATCH_EXECUTE_URL = "https://news.google.com/_/DotsSplashUi/data/batchexecute"
WORLD_NEWS_URL = "https://api.worldnewsapi.com/search-news"
GEMINI_API_URL = "https://generativelanguage.googleapis.com/v1beta/models"
MYMEMORY_TRANSLATE_URL = "https://api.mymemory.translated.net/get"
DEFAULT_GEMINI_MODEL = "gemini-3.1-flash-lite"


@dataclass(frozen=True)
class CategorySpec:
    """A requested news category and its Google News query."""

    query: str
    label: str
    world_query: str = ""


CATEGORY_QUERIES: dict[str, CategorySpec] = {
    "technology": CategorySpec(
        "台灣 科技 when:2d", "နည်းပညာ", "(台灣 OR 臺灣) (科技 OR 技術)"
    ),
    "media": CategorySpec(
        "台灣 媒體 新聞 when:2d", "မီဒီယာ", "(台灣 OR 臺灣) (媒體 OR 新聞)"
    ),
    "government": CategorySpec(
        "台灣 政府 政策 when:2d", "အစိုးရ", "(台灣 OR 臺灣) (政府 OR 政策)"
    ),
    "music": CategorySpec(
        "台灣 音樂 when:3d", "ဂီတ", "(台灣 OR 臺灣) (音樂 OR 歌曲)"
    ),
    "ai": CategorySpec(
        "台灣 AI 人工智慧 when:2d", "AI ဉာဏ်ရည်တု", "(台灣 OR 臺灣) (AI OR 人工智慧)"
    ),
    "cybersecurity": CategorySpec(
        "台灣 資安 駭客 when:3d", "ဆိုက်ဘာလုံခြုံရေး", "(台灣 OR 臺灣) (資安 OR 駭客)"
    ),
    "student": CategorySpec(
        "台灣 國立臺中科技大學 學生", "ကျောင်းသား", ""
    ),
}

# External Taiwan news queries (student category is sourced exclusively from NUTC)
EXTERNAL_CATEGORY_QUERIES: dict[str, CategorySpec] = {
    key: spec for key, spec in CATEGORY_QUERIES.items() if key != "student"
}


@dataclass
class Article:
    """A real RSS story; no article content is generated locally."""

    id: str
    title: str
    original_title: str
    summary: str
    url: str
    source: str
    source_url: str
    category: str
    category_label: str
    published_at: datetime
    original_summary: str | None = None
    translated: bool = False
    translation_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "original_title": self.original_title,
            "summary": self.summary,
            "url": self.url,
            "source": self.source,
            "source_url": self.source_url,
            "category": self.category,
            "category_label": self.category_label,
            "published_at": self.published_at.isoformat(),
            "translated": self.translated,
            "translation_error": self.translation_error,
        }


def _plain_text(value: str) -> str:
    without_tags = re.sub(r"<[^>]*>", " ", html.unescape(value))
    return " ".join(html.unescape(without_tags).split())


def _normal_url(url: str) -> str:
    parts = urlsplit(url.strip())
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, "", ""))


class _SourcePageParser(HTMLParser):
    """Extract clean article blocks (p, h1-h6, li, td) while skipping boilerplate tags."""

    _SKIP_TAGS = frozenset(
        {"script", "style", "noscript", "nav", "header", "footer", "aside", "form", "svg", "iframe"}
    )
    _CONTAINER_TAGS = frozenset({"article", "main"})
    _BLOCK_TAGS = frozenset({"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "td"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._container_depth = 0
        self._block_stack: list[tuple[str, list[str]]] = []
        self.container_paragraphs: list[str] = []
        self.body_paragraphs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if lower in self._CONTAINER_TAGS:
            self._container_depth += 1
        elif lower in self._BLOCK_TAGS:
            self._block_stack.append((lower, []))

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in self._SKIP_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if lower in self._CONTAINER_TAGS and self._container_depth > 0:
            self._container_depth -= 1
        elif lower in self._BLOCK_TAGS and self._block_stack:
            for idx in range(len(self._block_stack) - 1, -1, -1):
                if self._block_stack[idx][0] == lower:
                    _tag, buf = self._block_stack.pop(idx)
                    text = " ".join("".join(buf).split())
                    if len(text) >= 12:
                        if self._container_depth > 0:
                            self.container_paragraphs.append(text)
                        self.body_paragraphs.append(text)
                    break

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and self._block_stack:
            self._block_stack[-1][1].append(data)


def extract_source_page_paragraphs(
    html_text: str, *, max_paragraphs: int = 25, max_chars: int = 8000
) -> list[str]:
    """Extract deduplicated main-content paragraphs from a source news HTML page."""

    parser = _SourcePageParser()
    parser.feed(html_text)
    parser.close()
    candidates = parser.container_paragraphs or parser.body_paragraphs
    paragraphs: list[str] = []
    seen: set[str] = set()
    total_chars = 0
    for paragraph in candidates:
        key = paragraph.casefold()
        if key in seen:
            continue
        if total_chars + len(paragraph) > max_chars and paragraphs:
            break
        seen.add(key)
        paragraphs.append(paragraph)
        total_chars += len(paragraph)
        if len(paragraphs) >= max_paragraphs:
            break
    return paragraphs


def is_google_news_article_url(url: str) -> bool:
    """Detect news.google.com article wrappers (RSS/read) that hide the publisher URL."""

    parts = urlsplit(url.strip())
    if (parts.hostname or "").lower() != "news.google.com":
        return False
    path = parts.path or ""
    return "/articles/" in path or "/read/" in path


def _google_news_article_id(url: str) -> str:
    parts = urlsplit(url.strip())
    return parts.path.rstrip("/").rpartition("/")[2] or ""


def _parse_garturlres(raw: str) -> str | None:
    """Extract the publisher URL from a batchexecute wrb.fr/Fbv4je response."""

    text = raw.strip()
    if text.startswith(")]}'"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
    # Skip the digit length line that precedes the JSON payload.
    body = text.lstrip()
    head, _, tail = body.partition("\n")
    if head.strip().isdigit():
        body = tail
    try:
        # raw_decode tolerates trailing length-prefixed chunks after the payload.
        envelopes = json.JSONDecoder().raw_decode(body)[0]
    except (json.JSONDecodeError, ValueError, IndexError):
        return None
    for envelope in envelopes if isinstance(envelopes, list) else []:
        if not (
            isinstance(envelope, list)
            and len(envelope) >= 3
            and envelope[0] == "wrb.fr"
            and envelope[1] == "Fbv4je"
        ):
            continue
        try:
            payload = json.loads(str(envelope[2]))
        except json.JSONDecodeError:
            continue
        if (
            isinstance(payload, list)
            and len(payload) >= 2
            and payload[0] == "garturlres"
            and isinstance(payload[1], str)
            and payload[1].startswith(("http://", "https://"))
        ):
            return payload[1]
    return None


async def resolve_google_news_url(
    url: str, client: httpx.AsyncClient, *, timeout: float = 15.0
) -> str | None:
    """Resolve a news.google.com wrapper to the real publisher URL (two HTTP steps).

    Step 1 fetches the article splash page for a per-article signature and
    timestamp; step 2 asks Google's ``batchexecute`` RPC (garturlreq/Fbv4je) for
    the destination. Returns None on any failure so callers can fall back.
    """

    article_id = _google_news_article_id(url)
    if not article_id or not is_google_news_article_url(url):
        return None
    try:
        page = await client.get(url, follow_redirects=True, timeout=timeout)
        page.raise_for_status()
    except (httpx.HTTPError, OSError, TimeoutError):
        return None
    signature = re.search(r'data-n-a-sg="([^"]+)"', page.text)
    timestamp = re.search(r'data-n-a-ts="([^"]+)"', page.text)
    if not signature or not timestamp or not timestamp.group(1).isdigit():
        return None
    rpc_inner = json.dumps(
        [
            "garturlreq",
            [
                [
                    "X",
                    "X",
                    ["X", "X"],
                    None,
                    None,
                    1,
                    1,
                    "US:en",
                    None,
                    1,
                    None,
                    None,
                    None,
                    None,
                    None,
                    0,
                    1,
                ],
                "X",
                "X",
                1,
                [1, 1, 1],
                1,
                1,
                None,
                0,
                0,
                None,
                0,
            ],
            article_id,
            int(timestamp.group(1)),
            signature.group(1),
        ],
        separators=(",", ":"),
    )
    f_req = json.dumps([[["Fbv4je", rpc_inner, None, "generic"]]], separators=(",", ":"))
    try:
        response = await client.post(
            GOOGLE_NEWS_BATCH_EXECUTE_URL,
            content=f"f.req={quote(f_req)}",
            headers={
                "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
                "Referer": "https://news.google.com/",
            },
            timeout=timeout,
        )
        response.raise_for_status()
    except (httpx.HTTPError, OSError, TimeoutError):
        return None
    return _parse_garturlres(response.text)


def _validate_source_page_url(url: str) -> str:
    """Reject non-HTTP(S) and local/private network targets before fetching."""

    cleaned = url.strip()
    parts = urlsplit(cleaned)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise ValueError("Invalid source page URL")
    host = parts.hostname.lower()
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local"):
        raise ValueError("Local source page URLs are not allowed")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return cleaned
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
        raise ValueError("Private IP source page URLs are not allowed")
    return cleaned


def _article_id(url: str, guid: str) -> str:
    identity = guid.strip() or _normal_url(url)
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20]


def _published_at(value: str) -> datetime:
    parsed = parsedate_to_datetime(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def parse_rss(xml_text: str, category: str) -> list[Article]:
    """Parse valid RSS items and skip incomplete entries without inventing data."""

    spec = CATEGORY_QUERIES.get(category, CategorySpec("", category))
    root = ET.fromstring(xml_text)
    articles: list[Article] = []
    for item in root.findall(".//item"):
        raw_title = (item.findtext("title") or "").strip()
        url = (item.findtext("link") or "").strip()
        published = (item.findtext("pubDate") or "").strip()
        if not raw_title or not url.startswith(("https://", "http://")) or not published:
            continue
        try:
            published_at = _published_at(published)
        except (TypeError, ValueError):
            continue
        source_node = item.find("source")
        source = (source_node.text or "").strip() if source_node is not None else ""
        source_url = source_node.get("url", "") if source_node is not None else ""
        title = raw_title
        if source and title.endswith(f" - {source}"):
            title = title[: -len(f" - {source}")].strip()
        summary = _plain_text(item.findtext("description") or "")
        if title.casefold() in summary.casefold():
            summary = ""
        guid = (item.findtext("guid") or "").strip()
        articles.append(
            Article(
                id=_article_id(url, guid),
                title=title,
                original_title=title,
                summary=summary,
                url=url,
                source=source or "အမည်မသိ သတင်းရင်းမြစ်",
                source_url=source_url,
                category=category,
                category_label=spec.label,
                published_at=published_at,
            )
        )
    return articles


def parse_world_news(payload: dict[str, Any], category: str) -> list[Article]:
    """Normalize WorldNewsAPI results into the shared article contract."""

    spec = CATEGORY_QUERIES.get(category, CategorySpec("", category))
    articles: list[Article] = []
    for item in payload.get("news", []):
        title = str(item.get("title") or "").strip()
        url = str(item.get("url") or "").strip()
        published = str(item.get("publish_date") or "").strip()
        if not title or not url.startswith(("https://", "http://")) or not published:
            continue
        try:
            published_at = datetime.strptime(published, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
        except ValueError:
            continue
        parts = urlsplit(url)
        source = parts.netloc.removeprefix("www.")
        articles.append(
            Article(
                id=_article_id(url, str(item.get("id") or "")),
                title=title,
                original_title=title,
                summary=_plain_text(str(item.get("summary") or ""))[:600],
                url=url,
                source=source or "WorldNewsAPI",
                source_url=f"{parts.scheme}://{parts.netloc}",
                category=category,
                category_label=spec.label,
                published_at=published_at,
            )
        )
    return articles


def select_latest_articles(articles: list[Article], limit: int = 10) -> list[Article]:
    """Sort newest first and remove duplicate links or same-source headlines."""

    ordered = sorted(articles, key=lambda article: article.published_at, reverse=True)
    selected: list[Article] = []
    seen_urls: set[str] = set()
    seen_stories: set[tuple[str, str]] = set()
    for article in ordered:
        url_key = _normal_url(article.url)
        story_key = (article.original_title.casefold(), article.source.casefold())
        if url_key in seen_urls or story_key in seen_stories:
            continue
        seen_urls.add(url_key)
        seen_stories.add(story_key)
        selected.append(article)
        if len(selected) == limit:
            break
    return selected


def parse_gemini_translate_response(payload: dict[str, Any]) -> str:
    """Extract translation text and reject blocked or empty Gemini responses."""

    if payload.get("promptFeedback", {}).get("blockReason"):
        raise ValueError("Gemini blocked the translation request")
    try:
        candidate = payload["candidates"][0]
        if candidate.get("finishReason") not in (None, "STOP"):
            raise ValueError("Gemini did not complete the translation")
        translated = "".join(
            str(part.get("text", "")) for part in candidate["content"]["parts"]
        ).strip()
    except (IndexError, KeyError, TypeError) as exc:
        raise ValueError("Unexpected Gemini translation response") from exc
    if not translated:
        raise ValueError("Empty Gemini translation response")
    return translated


def _require_burmese(text: str) -> str:
    """Reject model/provider responses that did not actually use Burmese script."""

    if not re.search(r"[\u1000-\u109f]", text):
        raise ValueError("Translation response is not Burmese")
    return text


def parse_mymemory_translate_response(payload: dict[str, Any]) -> str:
    """Validate and extract a MyMemory translation, including quota warnings."""

    if int(payload.get("responseStatus", 0)) != 200 or payload.get("quotaFinished"):
        raise ValueError("MyMemory translation unavailable")
    translated = str(payload.get("responseData", {}).get("translatedText", "")).strip()
    upper = translated.upper()
    if not translated or any(
        warning in upper
        for warning in ("MYMEMORY WARNING", "QUERY LENGTH LIMIT", "INVALID SOURCE", "INVALID TARGET")
    ):
        raise ValueError("MyMemory returned no usable translation")
    return _require_burmese(html.unescape(translated))


class MyMemoryTranslator:
    """Translate through MyMemory, serializing requests to reduce rate limiting."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client
        self._lock = asyncio.Lock()

    async def __call__(self, text: str) -> str:
        async with self._lock:
            response = await self.client.get(
                MYMEMORY_TRANSLATE_URL,
                params={"q": text, "langpair": "zh-TW|my"},
            )
            response.raise_for_status()
            translated = parse_mymemory_translate_response(response.json())
            if translated == text:
                raise ValueError("Translation provider returned the source text")
            return translated


class FallbackTranslator:
    """Try translation providers in order and report failure to the caller."""

    def __init__(self, translators: list[Callable[[str], Awaitable[str]]]) -> None:
        self.translators = translators

    async def __call__(self, text: str) -> str:
        last_error: Exception | None = None
        for translator in self.translators:
            try:
                return await translator(text)
            except (httpx.HTTPError, OSError, TimeoutError, ValueError, TypeError, KeyError, IndexError) as exc:
                last_error = exc
                logger.warning("Translation provider failed: %s", type(exc).__name__)
        raise ValueError("All translation providers failed") from last_error


class GeminiTranslator:
    """Translate with Gemini while keeping the API key out of URLs and logs."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        api_key: str,
        model: str = DEFAULT_GEMINI_MODEL,
    ) -> None:
        self.client = client
        self.api_key = api_key
        self.model = model

    async def __call__(self, text: str) -> str:
        if not self.api_key:
            raise OSError("Missing GEMINI_API_KEY")
        response = await self.client.post(
            f"{GEMINI_API_URL}/{self.model}:generateContent",
            headers={"Content-Type": "application/json", "x-goog-api-key": self.api_key},
            json={
                "system_instruction": {
                    "parts": [
                        {
                            "text": (
                                "You are a professional news translator. Translate the user's "
                                "Traditional Chinese (Taiwan) text into natural, concise Burmese "
                                "(my). Preserve names, numbers, and factual meaning. Return only "
                                "the Burmese translation with no notes or quotation marks."
                            )
                        }
                    ]
                },
                "contents": [{"role": "user", "parts": [{"text": text}]}],
                "generationConfig": {"temperature": 0, "maxOutputTokens": 512},
            },
        )
        response.raise_for_status()
        translated = _require_burmese(parse_gemini_translate_response(response.json()))
        if translated == text:
            raise ValueError("Gemini returned the source text")
        return translated


async def translate_articles(
    articles: list[Article], translator: Callable[[str], Awaitable[str]]
) -> list[Article]:
    """Translate selected stories, explicitly retaining originals on failure."""

    async def translate(article: Article) -> None:
        if article.original_summary is None:
            article.original_summary = article.summary
        try:
            title = await translator(article.original_title)
            summary = await translator(article.summary) if article.summary else ""
            article.title = title
            article.summary = summary
            article.translated = True
            article.translation_error = None
        except (httpx.HTTPError, OSError, TimeoutError, ValueError, TypeError, KeyError, IndexError):
            article.title = article.original_title
            article.translated = False
            article.translation_error = "ဘာသာပြန် မရသေးပါ"

    await asyncio.gather(*(translate(article) for article in articles))
    return articles


async def translate_with_storage(
    articles: list[Article],
    translator: Callable[[str], Awaitable[str]],
    storage: ArticleStorage,
    provider: str,
) -> dict[str, int]:
    """Reuse stored translations and keep database failures away from reading."""

    stats = {"cached_count": 0, "stored_count": 0, "errors": 0}
    try:
        cached = storage.get_translations([article.url for article in articles], "my")
    except (sqlite3.Error, OSError) as exc:
        logger.warning("Translation cache read failed: %s", type(exc).__name__)
        cached = {}
        stats["errors"] += 1

    pending: list[Article] = []
    for article in articles:
        if article.original_summary is None:
            article.original_summary = article.summary
        saved = cached.get(article.url)
        if saved:
            article.title = saved["title"]
            article.summary = saved["summary"]
            article.translated = True
            article.translation_error = None
            stats["cached_count"] += 1
        else:
            pending.append(article)

    await translate_articles(pending, translator)
    try:
        stats["stored_count"] = storage.save_articles(articles, provider)
    except (sqlite3.Error, OSError) as exc:
        logger.warning("Translation cache write failed: %s", type(exc).__name__)
        stats["errors"] += 1
    return stats


_BURMESE_SCRIPT_RE = re.compile(r"[\u1000-\u109f]")


def _filter_burmese_paragraphs(content: str) -> list[str]:
    """Return Burmese-translated paragraphs only (dropping untranslated raw source paragraphs)."""
    raw = [p.strip() for p in str(content or "").split("\n\n") if p.strip()]
    burmese = [p for p in raw if _BURMESE_SCRIPT_RE.search(p)]
    return burmese if burmese else raw


class NewsService:
    """Fetch all category feeds concurrently with a short in-memory cache."""

    def __init__(
        self,
        cache_seconds: float = 600,
        storage: ArticleStorage | None = None,
        postgres_store: Any | None = None,
    ) -> None:
        load_dotenv_file(Path(__file__).resolve().parents[1] / ".env")
        self.cache_seconds = cache_seconds
        self.llama_endpoint = os.getenv("TAIWAN_DAILY_LLAMA_ENDPOINT", DEFAULT_LLAMA_ENDPOINT)
        self.llama_model = os.getenv("TAIWAN_DAILY_LLAMA_MODEL", DEFAULT_LLAMA_MODEL)
        self.auto_translate_model = os.getenv(
            "TAIWAN_DAILY_AUTO_TRANSLATE_MODEL", AUTO_TRANSLATE_LLAMA_MODEL
        )
        self.gemini_api_key = os.getenv("GEMINI_API_KEY", "")
        self.gemini_model = os.getenv("TAIWAN_DAILY_GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
        self.world_news_api_key = os.getenv("WORLD_NEWS_API_KEY", "")
        self.world_news_retry_delay_seconds = 1.1
        self.storage = storage or SQLiteStorage(
            Path(__file__).resolve().parents[1] / "instance" / "taiwan_daily.sqlite3"
        )
        if postgres_store is False:
            # Explicit opt-out (tests / offline runs): never auto-detect PostgreSQL.
            self.postgres_store: Any | None = None
        elif postgres_store is not None:
            self.postgres_store = postgres_store
        else:
            pg_dsn = build_postgres_dsn()
            self.postgres_store = PostgresOllamaNewsStore(pg_dsn) if pg_dsn else None
        self._cached: dict[str, Any] | None = None
        self._expires_at = 0.0
        self._lock = asyncio.Lock()
        self._auto_translate_task: asyncio.Task[int] | None = None
        self._cache_cleanup_task: asyncio.Task[None] | None = None
        self._auto_translate_progress: dict[str, Any] = {
            "in_progress": False,
            "completed": 0,
            "total": 0,
            "model": None,
        }

    def clear_cache(self) -> None:
        """Clear the in-memory fetched news cache."""
        self._cached = None
        self._expires_at = 0.0

    def _schedule_cache_cleanup(self) -> None:
        """Automatically clean the in-memory cache once cache_seconds elapses."""
        if self._cache_cleanup_task is not None and not self._cache_cleanup_task.done():
            self._cache_cleanup_task.cancel()
        ttl = float(self.cache_seconds)
        if ttl <= 0:
            self.clear_cache()
            return
        expected_expiry = self._expires_at

        async def _cleanup() -> None:
            try:
                await asyncio.sleep(ttl)
                if self._expires_at <= expected_expiry and time.monotonic() >= self._expires_at:
                    self.clear_cache()
            except asyncio.CancelledError:
                return

        try:
            self._cache_cleanup_task = asyncio.create_task(_cleanup())
        except RuntimeError:
            self._cache_cleanup_task = None

    def get_translate_status(self) -> dict[str, Any]:
        """Return live status of background auto-translation."""
        in_progress = bool(
            self._auto_translate_progress.get("in_progress")
            and self._auto_translate_task is not None
            and not self._auto_translate_task.done()
        )
        return {
            "in_progress": in_progress,
            "completed": int(self._auto_translate_progress.get("completed", 0)),
            "total": int(self._auto_translate_progress.get("total", 0)),
            "model": self._auto_translate_progress.get("model"),
        }

    def _build_translator(
        self,
        client: httpx.AsyncClient,
        *,
        include_local: bool = True,
        local_llama: LocalLlamaTranslator | None = None,
    ) -> tuple[FallbackTranslator, LocalLlamaTranslator]:
        active_llama = local_llama or LocalLlamaTranslator(
            client,
            endpoint=self.llama_endpoint,
            model=self.llama_model,
        )
        gemini = GeminiTranslator(
            client,
            api_key=self.gemini_api_key,
            model=self.gemini_model,
        )
        providers: list[Callable[[str], Awaitable[str]]] = [gemini, MyMemoryTranslator(client)]
        if include_local:
            providers.insert(0, active_llama)
        return FallbackTranslator(providers), active_llama

    def _load_persistent_cache(self) -> tuple[dict[str, Any], float] | None:
        if self.cache_seconds <= 0:
            return None
        getter = getattr(self.storage, "get_feed_cache", None)
        if not callable(getter):
            return None
        try:
            return getter("world_news", self.cache_seconds)
        except (sqlite3.Error, OSError, ValueError, TypeError) as exc:
            logger.warning("Persistent news cache read failed: %s", type(exc).__name__)
            return None

    def _save_persistent_cache(self, result: dict[str, Any]) -> None:
        if self.cache_seconds <= 0:
            return
        saver = getattr(self.storage, "save_feed_cache", None)
        if not callable(saver):
            return
        try:
            saver("world_news", result)
        except (sqlite3.Error, OSError, ValueError, TypeError) as exc:
            logger.warning("Persistent news cache write failed: %s", type(exc).__name__)

    def _load_ollama_db_news(self, limit: int = 10) -> dict[str, Any] | None:
        """Read saved Ollama-translated news, merging PostgreSQL + SQLite with dedupe."""
        articles: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        pg_contributed = False
        sqlite_contributed = False
        if self.postgres_store is not None:
            pg_lister = getattr(self.postgres_store, "list_ollama_news", None)
            if callable(pg_lister):
                try:
                    for row in pg_lister(limit=limit, language="my"):
                        key = _normal_url(str(row.get("url") or ""))
                        if key and key not in seen_urls:
                            seen_urls.add(key)
                            articles.append(row)
                    pg_contributed = bool(articles)
                except (RuntimeError, OSError, ValueError, TypeError) as exc:
                    logger.warning(
                        "PostgreSQL ollama_translated_news read failed, using SQLite backup: %s",
                        type(exc).__name__,
                    )
        sqlite_lister = getattr(self.storage, "list_ollama_news", None)
        if callable(sqlite_lister):
            try:
                sqlite_rows = sqlite_lister(limit=limit, language="my")
                for row in sqlite_rows:
                    key = _normal_url(str(row.get("url") or ""))
                    if key and key not in seen_urls:
                        seen_urls.add(key)
                        articles.append(row)
                sqlite_contributed = bool(sqlite_rows)
            except (sqlite3.Error, OSError, ValueError, TypeError) as exc:
                logger.warning(
                    "SQLite ollama_translated_news read failed: %s", type(exc).__name__
                )
        if not articles:
            return None
        if pg_contributed and sqlite_contributed:
            backend_label = "PostgreSQL + SQLite"
        elif pg_contributed:
            backend_label = "PostgreSQL"
        else:
            backend_label = f"{self.storage.backend_name} Backup"
        normalized_urls = [_normal_url(str(item.get("url") or "")) for item in articles]
        saved_pages: set[str] = set()
        if self.postgres_store is not None:
            pg_has = getattr(self.postgres_store, "has_translated_pages", None)
            if callable(pg_has):
                try:
                    saved_pages.update(pg_has(normalized_urls, "my"))
                except (RuntimeError, OSError, ValueError, TypeError):
                    pass
        try:
            saved_pages.update(self.storage.has_translated_pages(normalized_urls, "my"))
        except (sqlite3.Error, OSError):
            pass
        for item in articles:
            item["has_saved_page"] = _normal_url(str(item.get("url") or "")) in saved_pages
        latest_ts = str(articles[0].get("translated_at") or datetime.now(UTC).isoformat())
        return {
            "articles": articles,
            "fetched_at": latest_ts,
            "errors": [],
            "provider": f"Ollama DB ({backend_label})",
            "storage": {"backend": backend_label, "cached_count": len(articles), "stored_count": 0},
            "auto_translate": {
                "active": False,
                "model": articles[0].get("translator_model") or None,
            },
            "total": len(articles),
            "stale": False,
        }

    async def get_news(self, force_refresh: bool = False) -> dict[str, Any]:
        if not force_refresh and self._cached is not None and time.monotonic() < self._expires_at:
            return self._cached
        async with self._lock:
            if (
                not force_refresh
                and self._cached is not None
                and time.monotonic() < self._expires_at
            ):
                return self._cached
            saved_ollama = self._load_ollama_db_news(limit=10)
            if saved_ollama is not None:
                self._cached = saved_ollama
                self._expires_at = time.monotonic() + self.cache_seconds
                self._schedule_cache_cleanup()
                return saved_ollama
            if self._cached is not None and time.monotonic() < self._expires_at:
                return self._cached
            persisted = self._load_persistent_cache()
            if persisted is not None:
                payload, remaining = persisted
                self._cached = payload
                self._expires_at = time.monotonic() + remaining
                self._schedule_cache_cleanup()
                return payload
            try:
                result = await self._fetch()
            except httpx.HTTPError:
                logger.exception("Taiwan news fetch failed")
                if self._cached:
                    return {
                        **self._cached,
                        "stale": True,
                        "errors": ["သတင်းအသစ် ယူ၍မရသေးသဖြင့် ယခင်သတင်းများကို ပြထားပါသည်။"],
                    }
                return {
                    "articles": [],
                    "fetched_at": datetime.now(UTC).isoformat(),
                    "errors": ["သတင်းရင်းမြစ်များကို ယခုအချိန်တွင် ချိတ်ဆက်၍မရပါ။"],
                    "total": 0,
                    "stale": False,
                }
            self._cached = result
            self._expires_at = time.monotonic() + self.cache_seconds
            self._save_persistent_cache(result)
            self._schedule_cache_cleanup()
            return result

    async def _fetch_world_news_with_failures(
        self, client: httpx.AsyncClient
    ) -> tuple[list[Article], list[str]]:
        if not self.world_news_api_key:
            raise OSError("Missing WORLD_NEWS_API_KEY")

        async def request_category(category: str, spec: CategorySpec) -> list[Article]:
            response = await client.get(
                WORLD_NEWS_URL,
                params={
                    "text": spec.world_query,
                    "source-country": "tw",
                    "language": "zh",
                    "sort": "publish-time",
                    "sort-direction": "DESC",
                    "number": 10,
                },
                headers={"x-api-key": self.world_news_api_key},
            )
            response.raise_for_status()
            return parse_world_news(response.json(), category)

        articles: list[Article] = []
        failed_categories: list[str] = []
        category_items = list(EXTERNAL_CATEGORY_QUERIES.items())
        for index, (category, spec) in enumerate(category_items):
            try:
                articles.extend(await request_category(category, spec))
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status in (401, 402, 403):
                    logger.warning(
                        "WorldNewsAPI category %s failed: HTTP %s (stopping early)",
                        category,
                        status,
                    )
                    failed_categories.extend(cat for cat, _ in category_items[index:])
                    break
                if status == 429:
                    if self.world_news_retry_delay_seconds > 0:
                        await asyncio.sleep(self.world_news_retry_delay_seconds)
                    try:
                        articles.extend(await request_category(category, spec))
                        continue
                    except (
                        httpx.HTTPError,
                        OSError,
                        TimeoutError,
                        ValueError,
                        TypeError,
                        KeyError,
                        IndexError,
                    ) as retry_exc:
                        retry_status = (
                            f"HTTP {retry_exc.response.status_code}"
                            if isinstance(retry_exc, httpx.HTTPStatusError)
                            else type(retry_exc).__name__
                        )
                        logger.warning(
                            "WorldNewsAPI category %s failed after retry: %s",
                            category,
                            retry_status,
                        )
                        failed_categories.append(category)
                        continue
                logger.warning("WorldNewsAPI category %s failed: HTTP %s", category, status)
                failed_categories.append(category)
            except (
                httpx.HTTPError,
                OSError,
                TimeoutError,
                ValueError,
                TypeError,
                KeyError,
                IndexError,
            ) as exc:
                logger.warning(
                    "WorldNewsAPI category %s failed: %s", category, type(exc).__name__
                )
                failed_categories.append(category)
        return articles, failed_categories

    async def _fetch_world_news(self, client: httpx.AsyncClient) -> list[Article]:
        articles, _failed = await self._fetch_world_news_with_failures(client)
        if not articles:
            raise ValueError("WorldNewsAPI returned no usable articles")
        return articles

    async def _fetch_google_news(
        self,
        client: httpx.AsyncClient,
        categories: list[str] | None = None,
    ) -> tuple[list[Article], list[str]]:
        target_specs = (
            [
                (cat, EXTERNAL_CATEGORY_QUERIES[cat])
                for cat in categories
                if cat in EXTERNAL_CATEGORY_QUERIES
            ]
            if categories is not None
            else list(EXTERNAL_CATEGORY_QUERIES.items())
        )
        if not target_specs:
            return [], []

        async def fetch_category(category: str, spec: CategorySpec) -> list[Article]:
            response = await client.get(
                GOOGLE_NEWS_URL,
                params={"q": spec.query, "hl": "zh-TW", "gl": "TW", "ceid": "TW:zh-Hant"},
            )
            response.raise_for_status()
            return parse_rss(response.text, category)

        results = await asyncio.gather(
            *(fetch_category(category, spec) for category, spec in target_specs),
            return_exceptions=True,
        )
        articles: list[Article] = []
        errors: list[str] = []
        for (category, spec), result in zip(target_specs, results, strict=True):
            if isinstance(result, BaseException):
                logger.warning("News category %s failed: %s", category, type(result).__name__)
                errors.append(f"{spec.label} သတင်းယူ၍မရပါ။")
            else:
                articles.extend(result)
        return articles, errors

    async def _fetch_nutc_student_articles(self, client: httpx.AsyncClient) -> list[Article]:
        """Fetch student-category items exclusively from 國立臺中科技大學 (NUTC)."""

        from taiwan_daily.school import (
            SCHOOL_PROFILE,
            SchoolNewsService,
            select_school_announcements,
        )

        school_service = SchoolNewsService(storage=self.storage)
        try:
            raw_items, _school_errors, provider = await school_service._fetch_sources(client)
        except (
            httpx.HTTPError,
            OSError,
            TimeoutError,
            ValueError,
            TypeError,
            KeyError,
            IndexError,
        ) as exc:
            logger.warning("NUTC student feed fetch failed: %s", type(exc).__name__)
            return []
        if provider != "NUTC Official":
            return []
        selected = select_school_announcements(raw_items, limit=3)
        now = datetime.now(UTC)
        articles: list[Article] = []
        for item in selected:
            published_at = now
            if item.date:
                try:
                    published_at = datetime.strptime(item.date, "%Y-%m-%d").replace(tzinfo=UTC)
                except ValueError:
                    published_at = now
            articles.append(
                Article(
                    id=item.id,
                    title=item.title,
                    original_title=item.original_title,
                    summary="",
                    url=item.url,
                    source=item.source,
                    source_url=SCHOOL_PROFILE["website_url"],
                    category="student",
                    category_label=CATEGORY_QUERIES["student"].label,
                    published_at=published_at,
                )
            )
        return articles

    async def _fetch_articles(
        self, client: httpx.AsyncClient
    ) -> tuple[list[Article], list[str], str]:
        errors: list[str] = []
        student_articles = await self._fetch_nutc_student_articles(client)
        if self.world_news_api_key:
            try:
                articles, failed_categories = await self._fetch_world_news_with_failures(client)
                if articles and not failed_categories:
                    return [*articles, *student_articles], errors, "WorldNewsAPI"
                if articles and failed_categories:
                    rss_articles, rss_errors = await self._fetch_google_news(
                        client, categories=failed_categories
                    )
                    return (
                        [*articles, *rss_articles, *student_articles],
                        [*errors, *rss_errors],
                        "WorldNewsAPI + Google News RSS",
                    )
                raise ValueError("WorldNewsAPI returned no usable articles")
            except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError, IndexError) as exc:
                logger.warning("WorldNewsAPI failed, using RSS: %s", type(exc).__name__)
                errors.append("WorldNewsAPI ချိတ်ဆက်မှု မရသဖြင့် Google News RSS ကို သုံးထားပါသည်။")
        articles, rss_errors = await self._fetch_google_news(client)
        return [*articles, *student_articles], [*errors, *rss_errors], "Google News RSS"

    def get_translated_posts(self, limit: int = 20) -> dict[str, Any]:
        """Return latest saved Burmese translated posts (full pages + Ollama news) from PG/SQLite."""

        safe_limit = max(1, min(int(limit), 100))
        pg_posts: list[dict[str, Any]] = []
        if self.postgres_store is not None:
            pg_lister = getattr(self.postgres_store, "list_translated_posts", None)
            if callable(pg_lister):
                try:
                    pg_posts = pg_lister(limit=safe_limit, language="my")
                except (RuntimeError, OSError, ValueError, TypeError) as exc:
                    logger.warning(
                        "PostgreSQL translated_pages read failed, using SQLite: %s",
                        type(exc).__name__,
                    )
        try:
            sqlite_posts = self.storage.list_translated_posts(limit=safe_limit, language="my")
        except (sqlite3.Error, OSError) as exc:
            logger.warning("Saved translated posts read failed: %s", type(exc).__name__)
            sqlite_posts = []

        # Merge instead of either/or so a partially synced PostgreSQL never masks
        # locally saved SQLite translations.
        posts: list[dict[str, Any]] = []
        seen_post_urls: set[str] = set()
        for post in [*pg_posts, *sqlite_posts]:
            key = _normal_url(str(post.get("url") or ""))
            if not key or key in seen_post_urls:
                continue
            seen_post_urls.add(key)
            posts.append(post)

        cleaned_posts: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        for post in posts:
            url_key = _normal_url(str(post.get("url") or ""))
            if not url_key or url_key in seen_urls:
                continue
            burmese_paras = _filter_burmese_paragraphs(
                str(post.get("translated_content") or "\n\n".join(post.get("paragraphs") or []))
            )
            post_copy = dict(post)
            post_copy["paragraphs"] = burmese_paras
            post_copy["translated_content"] = "\n\n".join(burmese_paras)
            post_copy["has_full_page"] = bool(burmese_paras)
            post_copy["title"] = str(
                post_copy.get("title")
                or post_copy.get("translated_title")
                or post_copy.get("original_title")
                or ""
            )
            seen_urls.add(url_key)
            cleaned_posts.append(post_copy)

        # Also include Burmese-translated items from ollama_translated_news,
        # merging PostgreSQL + SQLite rows instead of either/or.
        ollama_rows: list[dict[str, Any]] = []
        seen_ollama_urls: set[str] = set()
        if self.postgres_store is not None:
            pg_ollama = getattr(self.postgres_store, "list_ollama_news", None)
            if callable(pg_ollama):
                try:
                    for row in pg_ollama(limit=safe_limit, language="my"):
                        key = _normal_url(str(row.get("url") or ""))
                        if key and key not in seen_ollama_urls:
                            seen_ollama_urls.add(key)
                            ollama_rows.append(row)
                except (RuntimeError, OSError, ValueError, TypeError):
                    pass
        sqlite_ollama = getattr(self.storage, "list_ollama_news", None)
        if callable(sqlite_ollama):
            try:
                for row in sqlite_ollama(limit=safe_limit, language="my"):
                    key = _normal_url(str(row.get("url") or ""))
                    if key and key not in seen_ollama_urls:
                        seen_ollama_urls.add(key)
                        ollama_rows.append(row)
            except (sqlite3.Error, OSError):
                pass

        for row in ollama_rows:
            url_key = _normal_url(str(row.get("url") or ""))
            title = str(row.get("title") or "").strip()
            if not url_key or url_key in seen_urls or not _BURMESE_SCRIPT_RE.search(title):
                continue
            summary = str(row.get("summary") or "").strip()
            burmese_paras = _filter_burmese_paragraphs(summary) if summary else []
            seen_urls.add(url_key)
            cleaned_posts.append(
                {
                    "url": str(row.get("url") or ""),
                    "title": title,
                    "original_title": str(row.get("original_title") or ""),
                    "translated_title": title,
                    "summary": summary,
                    "source": str(row.get("source") or ""),
                    "category": str(row.get("category") or ""),
                    "published_at": str(row.get("published_at") or ""),
                    "translated_at": str(row.get("translated_at") or ""),
                    "translator_model": str(row.get("translator_model") or ""),
                    "original_content": str(row.get("original_summary") or ""),
                    "translated_content": "\n\n".join(burmese_paras),
                    "paragraphs": burmese_paras,
                    "has_full_page": bool(burmese_paras),
                }
            )

        cleaned_posts.sort(
            key=lambda item: (
                str(item.get("published_at") or ""),
                str(item.get("translated_at") or ""),
                str(item.get("fetched_at") or ""),
            ),
            reverse=True,
        )
        cleaned_posts = cleaned_posts[:safe_limit]
        return {
            "posts": cleaned_posts,
            "total": len(cleaned_posts),
            "limit": safe_limit,
        }

    async def translate_source_page(
        self,
        url: str,
        *,
        title: str = "",
        kind: str = "news",
        source: str = "",
        category: str = "",
        published_at: str = "",
        client: httpx.AsyncClient | None = None,
        queue_if_untranslated: bool = False,
    ) -> dict[str, Any]:
        """Fetch a news source page, translate its paragraphs into Burmese, and save to DB.

        When ``queue_if_untranslated`` is set (website button clicks), an untranslated
        page is queued into ``pending_translations`` for the manual Ollama CLI instead
        of attempting an inline translation. The background auto-translate task keeps
        the inline path by leaving the flag off.
        """

        validated_url = _validate_source_page_url(url)
        canonical_url = _normal_url(validated_url)
        cached: dict[str, str] | None = None
        if self.postgres_store is not None:
            pg_getter = getattr(self.postgres_store, "get_translated_page", None)
            if callable(pg_getter):
                try:
                    cached = pg_getter(canonical_url, "my")
                except (RuntimeError, OSError, ValueError, TypeError) as exc:
                    logger.warning(
                        "PostgreSQL translated_pages lookup failed, using SQLite: %s",
                        type(exc).__name__,
                    )
        if not cached:
            try:
                cached = self.storage.get_translated_page(canonical_url, "my")
            except (sqlite3.Error, OSError) as exc:
                logger.warning("Translated page cache read failed: %s", type(exc).__name__)
                cached = None
        if cached:
            paragraphs = _filter_burmese_paragraphs(cached["translated_content"])
            return {
                "url": canonical_url,
                "original_title": cached["original_title"],
                "translated_title": cached["translated_title"],
                "original_content": cached["original_content"],
                "translated_content": "\n\n".join(paragraphs),
                "paragraphs": paragraphs,
                "cached": True,
                "translator_model": cached["translator_model"] or self.llama_model,
            }

        # DB-only lookup of saved Ollama titles/summaries (no HTTP) for either MT mode.
        ollama_rows: list[dict[str, Any]] = []
        if self.postgres_store is not None:
            pg_ollama = getattr(self.postgres_store, "list_ollama_news", None)
            if callable(pg_ollama):
                try:
                    ollama_rows = pg_ollama(limit=50, language="my")
                except (RuntimeError, OSError, ValueError, TypeError):
                    ollama_rows = []
        if not ollama_rows:
            sqlite_ollama = getattr(self.storage, "list_ollama_news", None)
            if callable(sqlite_ollama):
                try:
                    ollama_rows = sqlite_ollama(limit=50, language="my")
                except (sqlite3.Error, OSError):
                    ollama_rows = []
        for row in ollama_rows:
            if _normal_url(str(row.get("url") or "")) != canonical_url:
                continue
            summary = str(row.get("summary") or "").strip()
            burmese_paras = _filter_burmese_paragraphs(summary) if summary else []
            if burmese_paras and _BURMESE_SCRIPT_RE.search(burmese_paras[0]):
                return {
                    "url": canonical_url,
                    "original_title": str(row.get("original_title") or title.strip()),
                    "translated_title": str(row.get("title") or title.strip()),
                    "original_content": str(row.get("original_summary") or ""),
                    "translated_content": "\n\n".join(burmese_paras),
                    "paragraphs": burmese_paras,
                    "cached": True,
                    "translator_model": str(row.get("translator_model") or "Ollama"),
                }

        if queue_if_untranslated:
            queued = False
            queue_saver = getattr(self.storage, "save_pending_translation", None)
            if callable(queue_saver):
                try:
                    queued = queue_saver(
                        {
                            "url": canonical_url,
                            "kind": kind,
                            "original_title": title.strip(),
                            "source": source,
                            "category": category,
                            "published_at": published_at,
                        },
                        "my",
                    )
                except (sqlite3.Error, OSError) as exc:
                    logger.warning(
                        "Pending translation queue write failed: %s", type(exc).__name__
                    )
            detail = (
                "ဤသတင်းကို မြန်မာဘာသာ မပြန်ရသေးပါ — ဘာသာပြန်ရန် စာရင်းထဲ သွင်းပြီးပါပြီ။ "
                "python3 scripts/translate_news_ollama.py ကို run ပြီးပါက မြန်မာဘာသာပြန် ဖတ်နိုင်ပါမည်။"
                if queued
                else "ဤသတင်းကို မြန်မာဘာသာ မပြန်ရသေးပါ။ နောက်မှ ပြန်စမ်းပါ။"
            )
            return {
                "url": canonical_url,
                "original_title": title.strip(),
                "translated_title": title.strip(),
                "original_content": "",
                "translated_content": "",
                "paragraphs": [],
                "cached": False,
                "translated": False,
                "queued": queued,
                "detail": detail,
                "translator_model": "",
            }

        async def run_with_client(active_client: httpx.AsyncClient) -> dict[str, Any]:
            fetch_url = validated_url
            if is_google_news_article_url(validated_url):
                resolved_url = await resolve_google_news_url(validated_url, active_client)
                if resolved_url:
                    logger.info(
                        "Resolved Google News wrapper %s -> %s", canonical_url, resolved_url
                    )
                    fetch_url = resolved_url
            try:
                response = await active_client.get(fetch_url, follow_redirects=True)
            except (httpx.ConnectTimeout, httpx.ConnectError):
                if not fetch_url.startswith("http://"):
                    raise
                https_url = "https://" + fetch_url[len("http://") :]
                response = await active_client.get(https_url, follow_redirects=True)
            response.raise_for_status()
            paragraphs = extract_source_page_paragraphs(response.text)
            if not paragraphs:
                raise ValueError("မူရင်းစာမျက်နှာမှ သတင်းစာသားများ ထုတ်ယူ၍မရပါ။")
            translator, local_llama = self._build_translator(active_client)
            translated_title = title.strip()
            if translated_title:
                try:
                    translated_title = await translator(translated_title)
                except (
                    httpx.HTTPError,
                    OSError,
                    TimeoutError,
                    ValueError,
                    TypeError,
                    KeyError,
                    IndexError,
                ):
                    translated_title = title.strip()
            translated_paragraphs: list[str] = []
            translated_ok = 0
            for paragraph in paragraphs:
                try:
                    translated_paragraphs.append(await translator(paragraph))
                    translated_ok += 1
                except (
                    httpx.HTTPError,
                    OSError,
                    TimeoutError,
                    ValueError,
                    TypeError,
                    KeyError,
                    IndexError,
                ):
                    translated_paragraphs.append(paragraph)
            if translated_ok == 0:
                raise ValueError("မူရင်းစာမျက်နှာကို ဘာသာပြန်၍မရသေးပါ။")
            original_content = "\n\n".join(paragraphs)
            translated_content = "\n\n".join(translated_paragraphs)
            model_name = local_llama.active_model
            try:
                self.storage.save_translated_page(
                    url=canonical_url,
                    language="my",
                    original_title=title.strip(),
                    translated_title=translated_title,
                    original_content=original_content,
                    translated_content=translated_content,
                    translator_model=model_name,
                )
            except (sqlite3.Error, OSError) as exc:
                logger.warning("Translated page cache write failed: %s", type(exc).__name__)
            return {
                "url": canonical_url,
                "original_title": title.strip(),
                "translated_title": translated_title,
                "original_content": original_content,
                "translated_content": translated_content,
                "paragraphs": translated_paragraphs,
                "cached": False,
                "translator_model": model_name,
            }

        if client is not None:
            return await run_with_client(client)
        timeout = httpx.Timeout(60.0, connect=12.0)
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
        }
        async with httpx.AsyncClient(timeout=timeout, headers=headers) as owned_client:
            return await run_with_client(owned_client)

    async def auto_translate_posts(
        self,
        articles: list[Article],
        *,
        client: httpx.AsyncClient | None = None,
    ) -> int:
        """Auto-translate all unsaved source pages using local llama-server and save to DB."""

        if not articles:
            return 0
        try:
            saved_pages = self.storage.has_translated_pages(
                [_normal_url(article.url) for article in articles], "my"
            )
        except (sqlite3.Error, OSError):
            saved_pages = set()
        pending = [article for article in articles if _normal_url(article.url) not in saved_pages]
        if not pending:
            return 0

        async def run_with_client(active_client: httpx.AsyncClient) -> int:
            translated_count = 0
            self._auto_translate_progress = {
                "in_progress": True,
                "completed": 0,
                "total": len(pending),
                "model": self.auto_translate_model,
            }
            try:
                for index, article in enumerate(pending, start=1):
                    try:
                        result = await self.translate_source_page(
                            article.url,
                            title=article.original_title,
                            client=active_client,
                        )
                        if not result.get("cached"):
                            translated_count += 1
                        if self._cached:
                            canonical = _normal_url(article.url)
                            for cached_article in self._cached.get("articles", []):
                                if _normal_url(str(cached_article.get("url", ""))) == canonical:
                                    cached_article["has_saved_page"] = True
                    except (
                        httpx.HTTPError,
                        OSError,
                        TimeoutError,
                        ValueError,
                        TypeError,
                        KeyError,
                        IndexError,
                    ) as exc:
                        logger.warning(
                            "Auto-translate skipped post %s: %s", article.id, type(exc).__name__
                        )
                    finally:
                        self._auto_translate_progress["completed"] = index
            finally:
                self._auto_translate_progress["in_progress"] = False
            return translated_count

        if client is not None:
            return await run_with_client(client)
        timeout = httpx.Timeout(45.0, connect=10.0)
        headers = {"User-Agent": "TaiwanDailyReading/1.0 (personal news reader)"}
        async with httpx.AsyncClient(timeout=timeout, headers=headers) as owned_client:
            return await run_with_client(owned_client)

    def _schedule_auto_translate(
        self,
        articles: list[Article],
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if self._auto_translate_task is not None and not self._auto_translate_task.done():
            return
        self._auto_translate_task = asyncio.create_task(
            self.auto_translate_posts(list(articles), client=client)
        )

    async def _fetch(self, *, client: httpx.AsyncClient | None = None) -> dict[str, Any]:
        async def run_with_client(active_client: httpx.AsyncClient) -> dict[str, Any]:
            articles, errors, provider = await self._fetch_articles(active_client)
            selected = select_latest_articles(articles, limit=10)
            local_llama = LocalLlamaTranslator(
                active_client,
                endpoint=self.llama_endpoint,
                model=self.llama_model,
            )
            hy_mt_enabled = (
                os.getenv("TAIWAN_DAILY_ENABLE_HY_MT_AUTO", "true").strip().lower()
                not in {"0", "false", "no", "off"}
            )
            hy_mt3_running = (
                await local_llama.is_model_running(self.auto_translate_model)
                if hy_mt_enabled
                else False
            )
            translator, _active_llama = self._build_translator(
                active_client,
                include_local=hy_mt3_running,
                local_llama=local_llama,
            )
            storage_stats = await translate_with_storage(
                selected, translator, self.storage, provider
            )
            if hy_mt3_running:
                self._schedule_auto_translate(selected, client=client)
            try:
                saved_pages = self.storage.has_translated_pages(
                    [_normal_url(article.url) for article in selected], "my"
                )
            except (sqlite3.Error, OSError):
                saved_pages = set()
            return {
                "articles": [
                    {
                        **article.to_dict(),
                        "has_saved_page": _normal_url(article.url) in saved_pages,
                    }
                    for article in selected
                ],
                "fetched_at": datetime.now(UTC).isoformat(),
                "errors": errors,
                "provider": provider,
                "storage": {"backend": self.storage.backend_name, **storage_stats},
                "auto_translate": {
                    "active": hy_mt3_running,
                    "model": local_llama.active_model if hy_mt3_running else None,
                },
                "total": len(selected),
                "stale": False,
            }

        if client is not None:
            return await run_with_client(client)
        timeout = httpx.Timeout(30.0, connect=8.0)
        headers = {"User-Agent": "TaiwanDailyReading/1.0 (personal news reader)"}
        async with httpx.AsyncClient(timeout=timeout, headers=headers) as owned_client:
            return await run_with_client(owned_client)

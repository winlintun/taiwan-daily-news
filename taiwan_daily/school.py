"""School announcements aggregator and Burmese translator for 國立臺中科技大學 (NUTC)."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import sqlite3
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit

import defusedxml.ElementTree as ET
import httpx

from harness.env_loader import load_dotenv_file
from taiwan_daily.local_translator import (
    AUTO_TRANSLATE_LLAMA_MODEL,
    DEFAULT_LLAMA_ENDPOINT,
    DEFAULT_LLAMA_MODEL,
    LocalLlamaTranslator,
)
from taiwan_daily.news import (
    DEFAULT_GEMINI_MODEL,
    GOOGLE_NEWS_URL,
    Article,
    FallbackTranslator,
    GeminiTranslator,
    MyMemoryTranslator,
    translate_with_storage,
)
from taiwan_daily.storage import ArticleStorage, SQLiteStorage

logger = logging.getLogger(__name__)

SCHOOL_PROFILE: dict[str, str] = {
    "name": "國立臺中科技大學",
    "major": "資訊工程系",
    "year": "大學一年級",
    "class_name": "資工-2",
    "semesters": "上學期 / 下學期",
    "website_url": "https://www.nutc.edu.tw/",
    "csie_url": "https://csie.nutc.edu.tw/",
    "oia_url": "https://oia.nutc.edu.tw/index.php",
    "wit_url": "https://wit.nutc.edu.tw/",
    "aca_url": "https://aca.nutc.edu.tw/index.php",
    "course_list_url": "https://aisap.nutc.edu.tw/public/day/course_list.aspx",
    "facebook_url": "https://www.facebook.com/TaichungTech/?locale=zh_TW",
}


@dataclass(frozen=True)
class SchoolTopicSpec:
    """Topic filter definition for school announcements."""

    key: str
    label: str
    zh: str
    keywords: tuple[str, ...]


SCHOOL_TOPICS: tuple[SchoolTopicSpec, ...] = (
    SchoolTopicSpec(
        key="course",
        label="ဘာသာရပ် / သင်တန်း",
        zh="課程",
        keywords=("課", "選課", "課表", "加退選", "學分", "期中", "期末", "考試", "修業", "實習"),
    ),
    SchoolTopicSpec(
        key="tuition",
        label="ကျောင်းလခ",
        zh="學費",
        keywords=("學費", "學雜費", "繳費", "減免", "就學貸款", "註冊", "退費"),
    ),
    SchoolTopicSpec(
        key="dorm",
        label="အဆောင်",
        zh="宿舍",
        keywords=("宿舍", "住宿", "床位", "搬宿", "宿網", "寢室"),
    ),
    SchoolTopicSpec(
        key="dorm_points",
        label="အဆောင်အမှတ်",
        zh="宿舍加點",
        keywords=("加點", "記點", "扣點", "宿舍點數", "生活點數", "服務學習"),
    ),
    SchoolTopicSpec(
        key="scholarship",
        label="ပညာသင်ဆု",
        zh="獎學金",
        keywords=("獎學金", "助學金", "補助", "清寒", "急難救助", "工讀"),
    ),
    SchoolTopicSpec(
        key="activity",
        label="ကျောင်းလှုပ်ရှားမှု",
        zh="活動",
        keywords=("活動", "講座", "競賽", "比賽", "研習", "社團", "徵才", "說明會", "營隊"),
    ),
)

_TOPIC_LABEL_MAP: dict[str, str] = {spec.key: spec.label for spec in SCHOOL_TOPICS}
_DATE_RE = re.compile(r"(20\d{2}[-/]\d{1,2}[-/]\d{1,2})")
_RPAGE_SITE_ID_RE = re.compile(r"/p/(?:412|403|404|406)-(\d+)-")
_RPAGE_RCG_NBR_RE = re.compile(r"mobile_rcg_mstr&(?:amp;)?Nbr=(\d+)")


@dataclass
class SchoolAnnouncement:
    """A normalized announcement from NUTC or CSIE."""

    id: str
    title: str
    original_title: str
    url: str
    source: str
    date: str = ""
    topics: list[str] = field(default_factory=list)
    translated: bool = False
    translation_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "original_title": self.original_title,
            "url": self.url,
            "source": self.source,
            "date": self.date,
            "topics": self.topics,
            "topic_labels": [
                _TOPIC_LABEL_MAP.get(key, "ကျောင်းကြေငြာချက်") for key in self.topics
            ],
            "translated": self.translated,
            "translation_error": self.translation_error,
        }


def classify_school_topics(text: str) -> list[str]:
    """Tag an announcement with matching school topic keys."""

    matched: list[str] = []
    for spec in SCHOOL_TOPICS:
        if any(keyword in text for keyword in spec.keywords):
            matched.append(spec.key)
    return matched or ["general"]


def _canonical_url(url: str) -> str:
    parts = urlsplit(url.strip())
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path, "", ""))


def _announcement_id(url: str) -> str:
    return hashlib.sha256(_canonical_url(url).encode("utf-8")).hexdigest()[:20]


class _SchoolLinkParser(HTMLParser):
    """Extract announcement anchor links while skipping nav/header/footer/script tags."""

    _SKIP_TAGS = frozenset({"script", "style", "noscript", "nav", "header", "footer", "svg"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_a = False
        self._href = ""
        self._title_attr = ""
        self._text_buf: list[str] = []
        self.links: list[tuple[str, str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if lower == "a":
            attr_map = dict(attrs)
            href = (attr_map.get("href") or "").strip()
            if href and not href.startswith(("#", "javascript:", "mailto:", "tel:")):
                self._in_a = True
                self._href = href
                self._title_attr = (attr_map.get("title") or "").strip()
                self._text_buf = []

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in self._SKIP_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if lower == "a" and self._in_a:
            text = " ".join("".join(self._text_buf).split())
            title = text if len(text) >= len(self._title_attr) else self._title_attr
            if len(title) >= 8:
                date_match = _DATE_RE.search(title)
                date_str = date_match.group(1).replace("/", "-") if date_match else ""
                self.links.append((self._href, title, date_str))
            self._in_a = False
            self._href = ""
            self._title_attr = ""
            self._text_buf = []

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and self._in_a:
            self._text_buf.append(data)


def _upgrade_nutc_https(url: str) -> str:
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    if parts.scheme.lower() == "http" and (host == "nutc.edu.tw" or host.endswith(".nutc.edu.tw")):
        return urlunsplit(("https", parts.netloc, parts.path, parts.query, parts.fragment))
    return url


def _is_school_nav_link(url: str, title: str) -> bool:
    lower_title = title.strip().lower()
    if lower_title.startswith("click to go") or lower_title in {
        "國立臺中科技大學",
        "資訊工程系",
        "網站資料開放宣告",
        "隱私權政策",
        "about us",
    }:
        return True
    parts = urlsplit(url)
    path = parts.path or "/"
    if path in {"/", "/index.php"} or "/p/412-" in path:
        return True
    host = (parts.hostname or "").lower()
    return host.startswith("sso.")


def discover_rpage_category_urls(
    html_text: str, *, base_url: str, max_categories: int = 3
) -> list[str]:
    """Discover Rpage /p/403-<site_id>-<nbr>.php announcement feeds from homepage HTML."""

    site_match = _RPAGE_SITE_ID_RE.search(html_text)
    if not site_match:
        return []
    site_id = site_match.group(1)
    parts = urlsplit(base_url.strip())
    origin = f"{parts.scheme or 'https'}://{parts.netloc}"
    urls: list[str] = []
    seen: set[str] = set()
    for nbr in _RPAGE_RCG_NBR_RE.findall(html_text):
        if nbr in seen:
            continue
        seen.add(nbr)
        urls.append(f"{origin}/p/403-{site_id}-{nbr}.php")
        if len(urls) >= max_categories:
            break
    return urls


def parse_school_html(
    html_text: str,
    *,
    base_url: str,
    source_label: str,
) -> list[SchoolAnnouncement]:
    """Extract deduplicated school announcement links from an HTML page."""

    parser = _SchoolLinkParser()
    parser.feed(html_text)
    parser.close()
    items: list[SchoolAnnouncement] = []
    seen: set[str] = set()
    for href, title, date_str in parser.links:
        full_url = _upgrade_nutc_https(urljoin(base_url, href))
        if not full_url.startswith(("https://", "http://")):
            continue
        if _is_school_nav_link(full_url, title):
            continue
        canonical = _canonical_url(full_url)
        if canonical in seen:
            continue
        seen.add(canonical)
        items.append(
            SchoolAnnouncement(
                id=_announcement_id(full_url),
                title=title,
                original_title=title,
                url=full_url,
                source=source_label,
                date=date_str,
                topics=classify_school_topics(title),
            )
        )
    return items


def parse_school_rss(xml_text: str) -> list[SchoolAnnouncement]:
    """Parse Google News RSS backup for 國立臺中科技大學."""

    root = ET.fromstring(xml_text)
    items: list[SchoolAnnouncement] = []
    seen: set[str] = set()
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        url = (item.findtext("link") or "").strip()
        pub_date = (item.findtext("pubDate") or "").strip()
        if not title or not url.startswith(("https://", "http://")):
            continue
        canonical = _canonical_url(url)
        if canonical in seen:
            continue
        seen.add(canonical)
        items.append(
            SchoolAnnouncement(
                id=_announcement_id(url),
                title=title,
                original_title=title,
                url=url,
                source="國立臺中科技大學 (RSS)",
                date=pub_date[:16],
                topics=classify_school_topics(title),
            )
        )
    return items


def select_school_announcements(
    items: list[SchoolAnnouncement], *, limit: int = 20
) -> list[SchoolAnnouncement]:
    """Prioritize announcements matching target student topics and deduplicate."""

    seen: set[str] = set()
    matched: list[SchoolAnnouncement] = []
    general: list[SchoolAnnouncement] = []
    for item in items:
        key = _canonical_url(item.url)
        if key in seen:
            continue
        seen.add(key)
        if any(topic != "general" for topic in item.topics):
            matched.append(item)
        else:
            general.append(item)
    return [*matched, *general][:limit]


class SchoolNewsService:
    """Fetch, classify, translate, and cache 國立臺中科技大學 announcements."""

    def __init__(
        self,
        cache_seconds: int = 1800,
        storage: ArticleStorage | None = None,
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
        self.storage = storage or SQLiteStorage(
            Path(__file__).resolve().parents[1] / "instance" / "taiwan_daily.sqlite3"
        )
        self._cached: dict[str, Any] | None = None
        self._expires_at = 0.0
        self._lock = asyncio.Lock()

    async def get_school_news(self, force_refresh: bool = False) -> dict[str, Any]:
        if not force_refresh and self._cached and time.monotonic() < self._expires_at:
            return self._cached
        async with self._lock:
            if not force_refresh and self._cached and time.monotonic() < self._expires_at:
                return self._cached
            result = await self._fetch()
            self._cached = result
            self._expires_at = time.monotonic() + self.cache_seconds
            return result

    async def _fetch_sources(
        self, client: httpx.AsyncClient
    ) -> tuple[list[SchoolAnnouncement], list[str], str]:
        sources = (
            (SCHOOL_PROFILE["website_url"], "國立臺中科技大學"),
            (SCHOOL_PROFILE["csie_url"], "資訊工程系 (CSIE)"),
            (SCHOOL_PROFILE["oia_url"], "國際事務處 (OIA)"),
            (SCHOOL_PROFILE["wit_url"], "學務處 (WIT)"),
            (SCHOOL_PROFILE["aca_url"], "教務處 (ACA)"),
        )
        collected: list[SchoolAnnouncement] = []
        errors: list[str] = []
        for url, label in sources:
            try:
                response = await client.get(url, follow_redirects=True)
                response.raise_for_status()
                direct_items = parse_school_html(
                    response.text, base_url=url, source_label=label
                )
                collected.extend(direct_items)
                if len(direct_items) < 5:
                    for feed_url in discover_rpage_category_urls(
                        response.text, base_url=url, max_categories=3
                    ):
                        try:
                            feed_resp = await client.get(feed_url, follow_redirects=True)
                            feed_resp.raise_for_status()
                            collected.extend(
                                parse_school_html(
                                    feed_resp.text, base_url=feed_url, source_label=label
                                )
                            )
                        except (httpx.HTTPError, OSError, TimeoutError, ValueError):
                            continue
            except (httpx.HTTPError, OSError, TimeoutError, ValueError) as exc:
                logger.warning("School source %s failed: %s", label, type(exc).__name__)
                errors.append(f"{label} ဝဘ်ဆိုဒ် ချိတ်ဆက်မှု မရသေးပါ။")

        if collected:
            return collected, errors, "NUTC Official"

        try:
            rss_response = await client.get(
                GOOGLE_NEWS_URL,
                params={
                    "q": "國立臺中科技大學 選課 OR 學費 OR 宿舍 OR 獎學金 OR 活動",
                    "hl": "zh-TW",
                    "gl": "TW",
                    "ceid": "TW:zh-Hant",
                },
            )
            rss_response.raise_for_status()
            rss_items = parse_school_rss(rss_response.text)
            if rss_items:
                return rss_items, errors, "Google News RSS (NUTC)"
        except (httpx.HTTPError, OSError, TimeoutError, ValueError) as exc:
            logger.warning("School RSS backup failed: %s", type(exc).__name__)
            errors.append("ကျောင်းသတင်း Backup RSS ချိတ်ဆက်မှု မရသေးပါ။")

        return [], errors, "NUTC Official"

    async def _fetch(self, *, client: httpx.AsyncClient | None = None) -> dict[str, Any]:
        async def run_with_client(active_client: httpx.AsyncClient) -> dict[str, Any]:
            raw_items, errors, provider = await self._fetch_sources(active_client)
            selected = select_school_announcements(raw_items, limit=20)

            local_llama = LocalLlamaTranslator(
                active_client,
                endpoint=self.llama_endpoint,
                model=self.llama_model,
            )
            hy_mt3_running = await local_llama.is_model_running(self.auto_translate_model)
            providers: list[Callable[[str], Awaitable[str]]] = [
                GeminiTranslator(
                    active_client,
                    api_key=self.gemini_api_key,
                    model=self.gemini_model,
                ),
                MyMemoryTranslator(active_client),
            ]
            if hy_mt3_running:
                providers.insert(0, local_llama)
            translator = FallbackTranslator(providers)

            now = datetime.now(UTC)
            as_articles = [
                Article(
                    id=item.id,
                    title=item.title,
                    original_title=item.original_title,
                    summary="",
                    url=item.url,
                    source=item.source,
                    source_url=SCHOOL_PROFILE["website_url"],
                    category=f"school:{item.topics[0]}",
                    category_label=_TOPIC_LABEL_MAP.get(item.topics[0], "ကျောင်းကြေငြာချက်"),
                    published_at=now,
                )
                for item in selected
            ]
            try:
                await translate_with_storage(as_articles, translator, self.storage, provider)
            except (sqlite3.Error, OSError) as exc:
                logger.warning("School translation storage error: %s", type(exc).__name__)

            for item, article in zip(selected, as_articles, strict=True):
                item.title = article.title
                item.translated = article.translated
                item.translation_error = article.translation_error

            return {
                "school": SCHOOL_PROFILE,
                "topics": [
                    {"key": spec.key, "label": spec.label, "zh": spec.zh}
                    for spec in SCHOOL_TOPICS
                ],
                "announcements": [item.to_dict() for item in selected],
                "total": len(selected),
                "provider": provider,
                "fetched_at": datetime.now(UTC).isoformat(),
                "errors": errors,
            }

        if client is not None:
            return await run_with_client(client)
        timeout = httpx.Timeout(25.0, connect=8.0)
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
        }
        async with httpx.AsyncClient(timeout=timeout, headers=headers) as owned_client:
            return await run_with_client(owned_client)

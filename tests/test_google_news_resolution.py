"""TDD tests for resolving Google News redirect wrappers to publisher URLs.

Google News RSS links to ``news.google.com/rss/articles/CBMi...`` wrappers whose
HTML contains no article text, so source-page translation must first resolve the
real publisher URL via the two-step ``batchexecute`` RPC before fetching content.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock

import httpx

from taiwan_daily.news import (
    NewsService,
    is_google_news_article_url,
    resolve_google_news_url,
)
from taiwan_daily.storage import SQLiteStorage

GOOGLE_WRAPPER = (
    "https://news.google.com/rss/articles/"
    "CBMiWEFVX3lxTE9iOGoyQ2NNa0tsRjJoU2ppUWp3YVN2LXhnOFd3U25yV1NhZXE1TmloN2xmVjMt"
    "ZDhLNTd3bDlldmF3SjVYZGpuVXNIWTd5N1NFcFdNMzhubXc"
)
PUBLISHER_URL = "https://stock.ltn.com.tw/article/kqfeknxxxhjt"
SPLASH_HTML = (
    "<!doctype html><html><body><c-wiz>"
    '<div data-n-a-ts="1796842222" data-n-a-sg="AdwtSYPZ-krDnCtuOWATI_ABqxtH">'
    "</div></c-wiz></body></html>"
)


def _batchexecute_body() -> str:
    """Build a realistic batchexecute response: )]}' guard, length lines, payload."""
    inner_payload = json.dumps(
        ["garturlres", PUBLISHER_URL, None, None, None, 0, None, None, None, "generic"]
    )
    envelope = [
        "wrb.fr",
        "Fbv4je",
        inner_payload,
        None,
        None,
        None,
        "generic",
        None,
        1,
    ]
    return (
        ")]}'\n\n"
        "168\n"
        + json.dumps([envelope])
        + "\n"
        + "24\n"
        + json.dumps([["di", 59], ["af.httprm", 59], ["e", 4]])
        + "\n"
    )
PUBLISHER_HTML = (
    """<!doctype html>
    <html><body><article>
      <p>台灣半導體產業今年再度創下出口新高，多家科技公司擴大在台投資研發中心。</p>
      <p>經濟部表示，政府將持續推動人工智慧與綠能基礎建設，協助中小企業數位轉型。</p>
    </article></body></html>"""
)


def _resolution_handler(request: httpx.Request) -> httpx.Response:
    if request.url.host == "news.google.com" and request.method == "POST":
        return httpx.Response(200, text=_batchexecute_body())
    if request.url.host == "news.google.com":
        return httpx.Response(200, text=SPLASH_HTML)
    if str(request.url) == PUBLISHER_URL:
        return httpx.Response(200, text=PUBLISHER_HTML)
    return httpx.Response(404)


class GoogleNewsUrlDetectionTests(unittest.TestCase):
    def test_is_google_news_article_url_detection(self) -> None:
        self.assertTrue(is_google_news_article_url(GOOGLE_WRAPPER))
        self.assertTrue(
            is_google_news_article_url(
                "https://news.google.com/read/CBMiabc123?hl=zh-TW"
            )
        )
        self.assertFalse(is_google_news_article_url(PUBLISHER_URL))
        self.assertFalse(is_google_news_article_url("https://news.google.com/home"))
        self.assertFalse(is_google_news_article_url("not a url"))


class GoogleNewsResolutionTests(unittest.TestCase):
    def test_resolve_google_news_url_two_step_rpc(self) -> None:
        async def exercise() -> None:
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(_resolution_handler)
            ) as client:
                resolved = await resolve_google_news_url(GOOGLE_WRAPPER, client)
            self.assertEqual(resolved, PUBLISHER_URL)

        asyncio.run(exercise())

    def test_resolve_google_news_url_returns_none_without_tokens(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text="<html><body>no tokens here</body></html>")

        async def exercise() -> None:
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                self.assertIsNone(await resolve_google_news_url(GOOGLE_WRAPPER, client))

        asyncio.run(exercise())

    def test_resolve_google_news_url_ignores_non_google_urls(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            raise AssertionError("Must not fetch a publisher URL through the resolver")

        async def exercise() -> None:
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                self.assertIsNone(await resolve_google_news_url(PUBLISHER_URL, client))

        asyncio.run(exercise())


class TranslateSourcePageResolutionTests(unittest.TestCase):
    def test_translate_source_page_resolves_wrapper_and_fetches_publisher(self) -> None:
        translate_calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal translate_calls
            if request.url.host == "127.0.0.1":
                if request.url.path.endswith("/chat/completions"):
                    translate_calls += 1
                return httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": "မြန်မာ ဘာသာပြန် စာပိုဒ်"}}]},
                )
            return _resolution_handler(request)

        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                storage = SQLiteStorage(Path(tmpdir) / "resolve.sqlite3")
                service = NewsService(storage=storage, postgres_store=False)
                async with httpx.AsyncClient(
                    transport=httpx.MockTransport(handler)
                ) as client:
                    payload = await service.translate_source_page(
                        GOOGLE_WRAPPER,
                        title="台灣半導體出口創高",
                        client=client,
                    )
                # Paragraphs must come from the publisher page, not the wrapper.
                self.assertEqual(len(payload["paragraphs"]), 2)
                self.assertEqual(translate_calls, 3)  # title + 2 publisher paragraphs
                # The translated page stays keyed under the RSS wrapper URL so
                # cache lookups from the feed remain consistent.
                saved = storage.get_translated_page(
                    "https://news.google.com/rss/articles/"
                    "CBMiWEFVX3lxTE9iOGoyQ2NNa0tsRjJoU2ppUWp3YVN2LXhnOFd3U25yV1NhZXE1TmloN2xmVjMt"
                    "ZDhLNTd3bDlldmF3SjVYZGpuVXNIWTd5N1NFcFdNMzhubXc",
                    "my",
                )
                self.assertIsNotNone(saved)
                assert saved is not None
                self.assertIn("မြန်မာ ဘာသာပြန် စာပိုဒ်", saved["translated_content"])

        asyncio.run(exercise())


class OllamaCliGoogleNewsResolutionTests(unittest.TestCase):
    def test_ollama_cli_translates_full_source_for_google_news_wrapper(self) -> None:
        from scripts.translate_news_ollama import translate_and_save_latest_news
        from taiwan_daily.news import Article

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.host == "127.0.0.1":
                return httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": "မြန်မာ ဘာသာပြန် စာပိုဒ်"}}]},
                )
            return _resolution_handler(request)

        with tempfile.TemporaryDirectory() as tmpdir:
            storage = SQLiteStorage(Path(tmpdir) / "cli_resolve.sqlite3")
            sample_articles = [
                Article(
                    id="gnews-1",
                    title="台灣半導體出口創高",
                    original_title="台灣半導體出口創高",
                    summary="",
                    original_summary="",
                    url=GOOGLE_WRAPPER,
                    source="自由時報",
                    source_url="https://www.ltn.com.tw",
                    category="technology",
                    category_label="နည်းပညာ",
                    published_at=datetime(2026, 12, 10, 0, 0, tzinfo=UTC),
                )
            ]
            service = NewsService(storage=storage, postgres_store=False)
            service._fetch_articles = AsyncMock(  # type: ignore[method-assign]
                return_value=(sample_articles, [], "Google News RSS")
            )

            async def exercise() -> dict[str, object]:
                async with httpx.AsyncClient(
                    transport=httpx.MockTransport(handler)
                ) as client:
                    return await translate_and_save_latest_news(
                        endpoint="http://127.0.0.1:9931/v1",
                        model="gemma4:12b",
                        limit=1,
                        cooldown_seconds=0.0,
                        news_service=service,
                        sqlite_storage=storage,
                        postgres_store=False,
                        client=client,
                    )

            report = asyncio.run(exercise())
            self.assertEqual(report["pages_saved_sqlite"], 1)
            saved = storage.get_translated_page(_canonical_wrapper(), "my")
            self.assertIsNotNone(saved)
            assert saved is not None
            # Publisher paragraphs (not wrapper text) must be translated.
            self.assertIn("台灣半導體產業今年再度創下出口新高", saved["original_content"])
            self.assertEqual(
                report["translated"], 1,
            )


def _canonical_wrapper() -> str:
    from taiwan_daily.news import _normal_url

    return _normal_url(GOOGLE_WRAPPER)


if __name__ == "__main__":
    unittest.main()

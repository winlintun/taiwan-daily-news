"""TDD tests for the isolated Taiwan Daily Reading application."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock

from defusedxml.common import EntitiesForbidden
from fastapi.testclient import TestClient

from taiwan_daily.app import create_app
from taiwan_daily.news import (
    CATEGORY_QUERIES,
    Article,
    FallbackTranslator,
    GeminiTranslator,
    NewsService,
    parse_gemini_translate_response,
    parse_mymemory_translate_response,
    parse_rss,
    parse_world_news,
    select_latest_articles,
    translate_articles,
)
from taiwan_daily.weather import (
    WeatherService,
    normalize_weather,
    normalize_weatherapi,
    weather_label,
)

RSS_FIXTURE = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Taiwan technology</title>
<item>
  <title>台灣人工智慧有新進展 - 中央社 CNA</title>
  <link>https://news.google.com/rss/articles/story-b?oc=5</link>
  <guid isPermaLink="false">story-b</guid>
  <pubDate>Mon, 07 Dec 2026 08:00:00 GMT</pubDate>
  <description>&lt;a href="https://example.test/b"&gt;台灣人工智慧有新進展&lt;/a&gt;</description>
  <source url="https://www.cna.com.tw">中央社 CNA</source>
</item>
<item>
  <title>台灣科技教育新聞 - 教育電台</title>
  <link>https://news.google.com/rss/articles/story-a?oc=5</link>
  <guid isPermaLink="false">story-a</guid>
  <pubDate>Mon, 07 Dec 2026 07:00:00 GMT</pubDate>
  <description>&lt;a href="https://example.test/a"&gt;台灣科技教育新聞&lt;/a&gt;</description>
  <source url="https://example.edu.tw">教育電台</source>
</item>
<item><title>Incomplete item without a date or URL</title></item>
</channel></rss>
"""

WORLD_NEWS_FIXTURE: dict[str, Any] = {
    "news": [
        {
            "id": 12345,
            "title": "台灣人工智慧有新進展",
            "summary": "台灣研究團隊公布人工智慧研究成果。",
            "url": "https://www.example.com.tw/news/12345",
            "publish_date": "2026-12-07 08:30:00",
            "language": "zh",
            "source_country": "tw",
        }
    ]
}

WEATHER_FIXTURE: dict[str, Any] = {
    "latitude": 24.147627,
    "longitude": 120.70138,
    "timezone": "Asia/Taipei",
    "current": {
        "time": "2026-12-07T17:00",
        "temperature_2m": 28.5,
        "relative_humidity_2m": 61,
        "apparent_temperature": 31.3,
        "weather_code": 3,
        "wind_speed_10m": 7.8,
    },
    "current_units": {
        "temperature_2m": "°C",
        "relative_humidity_2m": "%",
        "apparent_temperature": "°C",
        "wind_speed_10m": "km/h",
    },
    "daily": {
        "time": ["2026-12-07", "2026-12-08"],
        "weather_code": [3, 80],
        "temperature_2m_max": [31.9, 29.2],
        "temperature_2m_min": [22.1, 20.7],
        "precipitation_probability_max": [10, 76],
    },
}

WEATHERAPI_FIXTURE: dict[str, Any] = {
    "location": {
        "lat": 24.158,
        "lon": 120.68,
        "tz_id": "Asia/Taipei",
        "localtime": "2026-12-07 17:00",
    },
    "current": {
        "temp_c": 28.0,
        "feelslike_c": 30.5,
        "humidity": 64,
        "wind_kph": 7.9,
        "condition": {"code": 1000, "text": "Sunny"},
    },
    "forecast": {
        "forecastday": [
            {
                "date": "2026-12-07",
                "day": {
                    "maxtemp_c": 31.9,
                    "mintemp_c": 22.1,
                    "daily_chance_of_rain": 10,
                    "condition": {"code": 1000, "text": "Sunny"},
                },
            },
            {
                "date": "2026-12-08",
                "day": {
                    "maxtemp_c": 29.2,
                    "mintemp_c": 20.7,
                    "daily_chance_of_rain": 76,
                    "condition": {"code": 1180, "text": "Patchy light rain"},
                },
            },
        ]
    },
}


def make_article(
    story_id: str,
    published_at: datetime,
    *,
    title: str | None = None,
    category: str = "technology",
) -> Article:
    return Article(
        id=story_id,
        title=title or f"Headline {story_id}",
        original_title=title or f"Headline {story_id}",
        summary="",
        url=f"https://news.google.com/rss/articles/{story_id}?oc=5",
        source="Test Source",
        source_url="https://example.test",
        category=category,
        category_label="နည်းပညာ",
        published_at=published_at,
    )


class FakeNewsService:
    async def get_news(self, force_refresh: bool = False) -> dict[str, Any]:
        article = make_article("api-story", datetime(2026, 12, 7, 8, tzinfo=UTC))
        return {
            "articles": [article.to_dict()],
            "fetched_at": "2026-12-07T09:00:00+00:00",
            "errors": [],
            "total": 1,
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
        client: Any | None = None,
        queue_if_untranslated: bool = False,
    ) -> dict[str, Any]:
        return {
            "url": url,
            "original_title": title or "原標題",
            "translated_title": "မြန်မာ ခေါင်းစဉ်",
            "original_content": "台灣科技新聞第一段。\n\n台灣科技新聞第二段。",
            "translated_content": "ထိုင်ဝမ် နည်းပညာသတင်း ပထမပိုဒ်။\n\nထိုင်ဝမ် နည်းပညာသတင်း ဒုတိယပိုဒ်။",
            "paragraphs": [
                "ထိုင်ဝမ် နည်းပညာသတင်း ပထမပိုဒ်။",
                "ထိုင်ဝမ် နည်းပညာသတင်း ဒုတိယပိုဒ်။",
            ],
            "cached": False,
            "translator_model": "Hy-MT3-1.8B",
        }

    def get_translated_posts(self, limit: int = 20) -> dict[str, Any]:
        safe_limit = max(1, min(int(limit), 100))
        return {
            "posts": [
                {
                    "url": "https://news.example.com.tw/saved/1",
                    "article_id": "saved-1",
                    "original_title": "台灣科技新聞",
                    "title": "ထိုင်ဝမ် နည်းပညာသတင်း",
                    "original_summary": "摘要",
                    "summary": "ထိုင်ဝမ် နည်းပညာ အကျဉ်းချုပ်",
                    "source": "中央社",
                    "category": "technology",
                    "published_at": "2026-12-07T08:00:00+00:00",
                    "provider": "Google News RSS",
                    "fetched_at": "2026-12-07T08:05:00+00:00",
                    "has_full_page": True,
                    "translated_content": "ပထမပိုဒ်\n\nဒုတိယပိုဒ်",
                    "original_content": "第一段\n\n第二段",
                    "paragraphs": ["ပထမပိုဒ်", "ဒုတိယပိုဒ်"],
                    "translator_model": "Hy-MT3-1.8B-Q8_0.gguf",
                    "translated_at": "2026-12-07T08:06:00+00:00",
                }
            ],
            "total": 1,
            "limit": safe_limit,
        }


class FakeWeatherService:
    async def get_weather(self) -> dict[str, Any]:
        return normalize_weather(WEATHER_FIXTURE)


class TaiwanDailyParsingTests(unittest.TestCase):
    def test_requested_categories_cover_all_seven_topics(self) -> None:
        self.assertEqual(
            set(CATEGORY_QUERIES),
            {"technology", "media", "government", "music", "ai", "cybersecurity", "student"},
        )
        for category in CATEGORY_QUERIES.values():
            self.assertIn("台灣", category.query)
            self.assertTrue(category.label)

    def test_parse_rss_extracts_real_source_and_timezone_aware_date(self) -> None:
        articles = parse_rss(RSS_FIXTURE, "ai")
        self.assertEqual(len(articles), 2)
        self.assertEqual(articles[0].title, "台灣人工智慧有新進展")
        self.assertEqual(articles[0].original_title, "台灣人工智慧有新進展")
        self.assertEqual(articles[0].source, "中央社 CNA")
        self.assertEqual(articles[0].source_url, "https://www.cna.com.tw")
        self.assertEqual(articles[0].category, "ai")
        self.assertEqual(articles[0].published_at.tzinfo, UTC)
        self.assertTrue(articles[0].id)

    def test_world_news_response_extracts_summary_and_direct_url(self) -> None:
        articles = parse_world_news(WORLD_NEWS_FIXTURE, "ai")
        self.assertEqual(len(articles), 1)
        self.assertEqual(articles[0].title, "台灣人工智慧有新進展")
        self.assertEqual(articles[0].summary, "台灣研究團隊公布人工智慧研究成果。")
        self.assertEqual(articles[0].url, "https://www.example.com.tw/news/12345")
        self.assertEqual(articles[0].source, "example.com.tw")
        self.assertEqual(articles[0].published_at.tzinfo, UTC)

    def test_world_news_key_is_sent_in_header_not_url(self) -> None:
        import asyncio

        import httpx

        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(200, json=WORLD_NEWS_FIXTURE)

        async def exercise() -> None:
            service = NewsService()
            service.world_news_api_key = "world-test-secret"
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                articles = await service._fetch_world_news(client)
                self.assertEqual(len(articles), 6)

        asyncio.run(exercise())
        self.assertEqual(len(requests), 6)
        for request in requests:
            self.assertEqual(request.headers.get("x-api-key"), "world-test-secret")
            self.assertNotIn("api-key", request.url.params)
            self.assertEqual(request.url.params["source-country"], "tw")
            self.assertEqual(request.url.params["language"], "zh")
            self.assertNotIn("學生", request.url.params.get("text", ""))

    def test_world_news_partial_429_falls_back_per_category_to_google_rss(self) -> None:
        import asyncio

        import httpx

        world_calls = 0
        rss_queries: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal world_calls
            if request.url.host == "api.worldnewsapi.com":
                world_calls += 1
                text_param = request.url.params.get("text", "")
                if "政府" in text_param or "音樂" in text_param:
                    return httpx.Response(200, json=WORLD_NEWS_FIXTURE)
                return httpx.Response(429, json={"message": "rate limit"})
            if request.url.host and request.url.host.endswith("nutc.edu.tw"):
                return httpx.Response(
                    200,
                    text=(
                        "<html><body><main>"
                        '<a href="/p/406-1000-11111.php">國立臺中科技大學學生宿舍與獎學金申請公告</a>'
                        "</main></body></html>"
                    ),
                )
            rss_queries.append(request.url.params.get("q", ""))
            return httpx.Response(200, text=RSS_FIXTURE)

        async def exercise() -> None:
            service = NewsService()
            service.world_news_api_key = "world-test-secret"
            service.world_news_retry_delay_seconds = 0.0
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                articles, errors, provider = await service._fetch_articles(client)
                self.assertEqual(provider, "WorldNewsAPI + Google News RSS")
                self.assertEqual(len(rss_queries), 4)
                categories = {article.category for article in articles}
                self.assertEqual(categories, set(CATEGORY_QUERIES))
                student_articles = [a for a in articles if a.category == "student"]
                self.assertTrue(student_articles)
                self.assertTrue(
                    all("nutc.edu.tw" in a.url for a in student_articles)
                )
                self.assertEqual(errors, [])

        asyncio.run(exercise())
        self.assertGreaterEqual(world_calls, 6)

    def test_world_news_402_quota_stops_early_and_uses_google_rss(self) -> None:
        import asyncio

        import httpx

        world_calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal world_calls
            if request.url.host == "api.worldnewsapi.com":
                world_calls += 1
                return httpx.Response(402, json={"message": "quota exceeded"})
            return httpx.Response(200, text=RSS_FIXTURE)

        async def exercise() -> None:
            service = NewsService()
            service.world_news_api_key = "world-test-secret"
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                articles, errors, provider = await service._fetch_articles(client)
                self.assertEqual(provider, "Google News RSS")
                self.assertEqual(len(articles), 12)
                self.assertEqual(len(errors), 1)

        asyncio.run(exercise())
        self.assertEqual(world_calls, 1)

    def test_world_news_failure_uses_google_rss_backup(self) -> None:
        import asyncio

        import httpx

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.host == "api.worldnewsapi.com":
                return httpx.Response(401, json={"message": "invalid key"})
            return httpx.Response(200, text=RSS_FIXTURE)

        async def exercise() -> None:
            service = NewsService()
            service.world_news_api_key = "invalid-test-key"
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                articles, errors, provider = await service._fetch_articles(client)
                self.assertEqual(provider, "Google News RSS")
                self.assertEqual(len(articles), 12)
                self.assertEqual(len(errors), 1)

        asyncio.run(exercise())

    def test_rss_external_entities_are_rejected(self) -> None:
        malicious = """<!DOCTYPE rss [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>
        <rss><channel><item><title>&xxe;</title>
        <link>https://example.test/story</link>
        <pubDate>Mon, 07 Dec 2026 08:00:00 GMT</pubDate>
        </item></channel></rss>"""
        with self.assertRaises(EntitiesForbidden):
            parse_rss(malicious, "technology")

    def test_latest_selection_deduplicates_sorts_and_caps_at_ten(self) -> None:
        articles = [
            make_article(
                f"story-{index}",
                datetime(2026, 12, 7, index, tzinfo=UTC),
                title=f"Unique headline {index}",
            )
            for index in range(14)
        ]
        duplicate = make_article(
            "different-id",
            datetime(2026, 12, 7, 13, tzinfo=UTC),
            title="Unique headline 0",
        )
        duplicate.url = articles[0].url
        selected = select_latest_articles([*articles, duplicate], limit=10)
        self.assertEqual(len(selected), 10)
        self.assertEqual(len({article.url for article in selected}), 10)
        self.assertEqual(
            [article.published_at for article in selected],
            sorted((article.published_at for article in selected), reverse=True),
        )

    def test_gemini_translation_response_is_unpacked(self) -> None:
        payload = {
            "candidates": [
                {"content": {"parts": [{"text": "ထိုင်ဝမ် သတင်း"}]}, "finishReason": "STOP"}
            ]
        }
        self.assertEqual(parse_gemini_translate_response(payload), "ထိုင်ဝမ် သတင်း")
        with self.assertRaises(ValueError):
            parse_gemini_translate_response({"promptFeedback": {"blockReason": "SAFETY"}})

    def test_gemini_key_is_sent_only_in_header(self) -> None:
        import asyncio
        import json

        import httpx

        captured: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["api_key"] = request.headers.get("x-goog-api-key")
            captured["payload"] = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {"content": {"parts": [{"text": "မြန်မာဘာသာပြန်"}]}, "finishReason": "STOP"}
                    ]
                },
            )

        async def exercise() -> None:
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                translator = GeminiTranslator(client, api_key="test-secret-not-real")
                result = await translator("原標題")
                self.assertEqual(result, "မြန်မာဘာသာပြန်")

        asyncio.run(exercise())
        self.assertEqual(captured["api_key"], "test-secret-not-real")
        self.assertNotIn("key=", captured["url"])
        self.assertIn("gemini-3.1-flash-lite", captured["url"])
        instruction = captured["payload"]["system_instruction"]["parts"][0]["text"]
        self.assertIn("Burmese", instruction)

    def test_gemini_non_burmese_output_is_rejected(self) -> None:
        import asyncio

        import httpx

        client = AsyncMock(spec=httpx.AsyncClient)
        client.post.return_value = httpx.Response(
            200,
            request=httpx.Request("POST", "https://generativelanguage.googleapis.com/test"),
            json={
                "candidates": [
                    {"content": {"parts": [{"text": "白宮簡報室淪為戰場"}]}, "finishReason": "STOP"}
                ]
            },
        )
        translator = GeminiTranslator(client, api_key="test-secret")
        with self.assertRaises(ValueError):
            asyncio.run(translator("白宮簡報室變戰場"))

    def test_mymemory_translation_response_is_unpacked(self) -> None:
        payload = {
            "responseStatus": 200,
            "quotaFinished": False,
            "responseData": {"translatedText": "ထိုင်ဝမ် သတင်း"},
        }
        self.assertEqual(parse_mymemory_translate_response(payload), "ထိုင်ဝမ် သတင်း")

    def test_mymemory_non_burmese_output_is_rejected(self) -> None:
        payload = {
            "responseStatus": 200,
            "quotaFinished": False,
            "responseData": {"translatedText": "台灣人工智慧新聞"},
        }
        with self.assertRaises(ValueError):
            parse_mymemory_translate_response(payload)

    def test_mymemory_quota_response_is_rejected(self) -> None:
        payload = {
            "responseStatus": 200,
            "quotaFinished": True,
            "responseData": {"translatedText": "MYMEMORY WARNING: QUOTA FINISHED"},
        }
        with self.assertRaises(ValueError):
            parse_mymemory_translate_response(payload)

    def test_fallback_translator_tries_the_next_provider(self) -> None:
        import asyncio

        primary = AsyncMock(side_effect=TimeoutError("primary unavailable"))
        backup = AsyncMock(return_value="မြန်မာဘာသာပြန်")
        translator = FallbackTranslator([primary, backup])
        self.assertEqual(asyncio.run(translator("原標題")), "မြန်မာဘာသာပြန်")
        primary.assert_awaited_once_with("原標題")
        backup.assert_awaited_once_with("原標題")

    def test_translation_failure_keeps_original_and_marks_it_honestly(self) -> None:
        import asyncio

        article = make_article("translate", datetime(2026, 12, 7, 8, tzinfo=UTC))
        translator = AsyncMock(side_effect=TimeoutError("translation unavailable"))
        translated = asyncio.run(translate_articles([article], translator))
        self.assertEqual(translated[0].title, article.original_title)
        self.assertFalse(translated[0].translated)
        self.assertEqual(translated[0].translation_error, "ဘာသာပြန် မရသေးပါ")


class TaiwanDailyWeatherTests(unittest.TestCase):
    def test_weather_is_normalized_for_north_district_and_daily_forecast(self) -> None:
        weather = normalize_weather(WEATHER_FIXTURE)
        self.assertEqual(weather["location"], "臺中市北區")
        self.assertEqual(weather["timezone"], "Asia/Taipei")
        self.assertEqual(weather["current"]["temperature"], 28.5)
        self.assertEqual(weather["current"]["condition"], weather_label(3))
        self.assertEqual(len(weather["daily"]), 2)
        self.assertEqual(weather["daily"][1]["precipitation_probability"], 76)
        self.assertEqual(weather["daily"][1]["condition"], weather_label(80))
        self.assertEqual(weather["source"], "Open-Meteo")

    def test_weather_labels_cover_clear_rain_and_unknown_codes(self) -> None:
        self.assertNotEqual(weather_label(0), weather_label(80))
        self.assertTrue(weather_label(999))

    def test_weather_labels_use_natural_readable_burmese(self) -> None:
        self.assertEqual(weather_label(0), "ကောင်းကင်ကြည်လင်")
        self.assertEqual(weather_label(1), "အများအားဖြင့် ကြည်လင်")
        self.assertEqual(weather_label(51), "မိုးဖွဲဖွဲ ရွာ")
        self.assertEqual(weather_label(80), "မိုးတစ်ခါတစ်ရံ ရွာ")
        self.assertEqual(weather_label(95), "မိုးကြိုးမုန်တိုင်း")
        for code in (0, 1, 2, 3, 45, 51, 61, 71, 80, 85, 95, 96):
            label = weather_label(code)
            self.assertNotIn("ကောင်းကင်သန်", label)
            self.assertNotIn("ရေဖျန်းသန်", label)
            self.assertNotIn("မိုးအချိန်အခါ", label)
            self.assertNotIn("လျှပ်စီးမိုးသဲလဲ့", label)

    def test_weatherapi_is_normalized_to_shared_weather_contract(self) -> None:
        weather = normalize_weatherapi(WEATHERAPI_FIXTURE)
        self.assertEqual(weather["location"], "臺中市北區")
        self.assertEqual(weather["current"]["temperature"], 28.0)
        self.assertEqual(weather["current"]["icon"], "sun")
        self.assertEqual(weather["daily"][1]["icon"], "rain")
        self.assertEqual(weather["daily"][1]["precipitation_probability"], 76)
        self.assertEqual(weather["source"], "WeatherAPI.com")

    def test_weatherapi_key_stays_on_backend_and_open_meteo_is_backup(self) -> None:
        import asyncio
        import copy

        import httpx

        weatherapi_payload = copy.deepcopy(WEATHERAPI_FIXTURE)
        weatherapi_payload["forecast"]["forecastday"] = [
            copy.deepcopy(WEATHERAPI_FIXTURE["forecast"]["forecastday"][0]) for _ in range(7)
        ]
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            if request.url.host == "api.weatherapi.com":
                if request.url.params.get("key") == "invalid-test-key":
                    return httpx.Response(401, json={"error": {"message": "invalid key"}})
                return httpx.Response(200, json=weatherapi_payload)
            return httpx.Response(200, json=WEATHER_FIXTURE)

        async def exercise() -> None:
            service = WeatherService()
            service.weather_api_key = "weather-test-secret"
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                primary = await service._fetch(client)
                self.assertEqual(primary["source"], "WeatherAPI.com")
                service.weather_api_key = "invalid-test-key"
                backup = await service._fetch(client)
                self.assertEqual(backup["source"], "Open-Meteo")
                self.assertIn("WeatherAPI.com", backup["notice"])

        asyncio.run(exercise())
        weatherapi_request = requests[0]
        self.assertEqual(weatherapi_request.url.params["key"], "weather-test-secret")
        self.assertEqual(weatherapi_request.url.params["days"], "7")
        self.assertNotIn("weather-test-secret", weatherapi_request.headers)


class TaiwanDailyApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(create_app(FakeNewsService(), FakeWeatherService()))

    def test_dashboard_is_burmese_and_contains_no_marketing_hero(self) -> None:
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("ထိုင်ဝမ် နေ့စဉ်သတင်း", response.text)
        self.assertIn('lang="my"', response.text)
        self.assertNotIn("<section class=\"hero\"", response.text)

    def test_news_api_returns_articles_and_does_not_invent_extra_stories(self) -> None:
        response = self.client.get("/api/news")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["total"], 1)
        self.assertEqual(len(payload["articles"]), 1)
        self.assertEqual(payload["articles"][0]["id"], "api-story")

    def test_weather_api_returns_taichung_north_district(self) -> None:
        response = self.client.get("/api/weather")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["location"], "臺中市北區")

    def test_health_endpoints_return_ok(self) -> None:
        for path in ("/health", "/api/health"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"status": "ok"})

    def test_translated_page_and_api_return_saved_posts(self) -> None:
        page = self.client.get("/translated")
        self.assertEqual(page.status_code, 200)
        self.assertIn("ဘာသာပြန်ပြီးသတင်းများ", page.text)
        self.assertIn("/static/translated.js", page.text)

        dashboard = self.client.get("/")
        self.assertIn('href="/translated"', dashboard.text)

        api_response = self.client.get("/api/news/translated?limit=20")
        self.assertEqual(api_response.status_code, 200)
        payload = api_response.json()
        self.assertEqual(payload["limit"], 20)
        self.assertEqual(payload["total"], len(payload["posts"]))
        self.assertGreaterEqual(payload["total"], 1)

    def test_static_frontend_saves_reading_and_schedules_eight_am_reminder(self) -> None:
        script = self.client.get("/static/app.js")
        self.assertEqual(script.status_code, 200)
        self.assertIn("localStorage", script.text)
        self.assertIn("Notification", script.text)
        self.assertIn("08:00", script.text)
        self.assertIn("Asia/Taipei", script.text)

    def test_weather_icons_are_animated_and_respect_reduced_motion(self) -> None:
        script = self.client.get("/static/app.js")
        styles = self.client.get("/static/styles.css")
        self.assertIn("createWeatherIcon", script.text)
        self.assertIn("weather-icon", styles.text)
        self.assertIn("@keyframes", styles.text)
        self.assertIn("prefers-reduced-motion", styles.text)

    def test_translate_page_endpoint_returns_translated_paragraphs(self) -> None:
        response = self.client.post(
            "/api/news/translate-page",
            json={"url": "https://example.com.tw/news/123", "title": "台灣科技新聞"},
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["url"], "https://example.com.tw/news/123")
        self.assertEqual(len(payload["paragraphs"]), 2)
        self.assertIn("မြန်မာ", payload["translated_title"])
        self.assertEqual(payload["translator_model"], "Hy-MT3-1.8B")

    def test_static_frontend_supports_source_page_translation_reader(self) -> None:
        script = self.client.get("/static/app.js")
        styles = self.client.get("/static/styles.css")
        self.assertIn("/api/news/translate-page", script.text)
        self.assertIn("translation-loader", script.text)
        self.assertIn("auto-translate-banner", script.text)
        self.assertIn("@keyframes translate-spin", styles.text)
        self.assertIn("@keyframes shimmer-slide", styles.text)

    def test_translate_status_endpoint_returns_auto_translate_progress(self) -> None:
        response = self.client.get("/api/news/translate-status")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertIn("in_progress", payload)
        self.assertIn("completed", payload)
        self.assertIn("total", payload)


class LocalLlamaAndSourcePageTests(unittest.TestCase):
    def test_local_llama_builds_hy_mt_prompt_and_strips_think_tags(self) -> None:
        import asyncio
        import json

        import httpx

        from taiwan_daily.local_translator import LocalLlamaTranslator

        captured: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/v1/models"):
                return httpx.Response(200, json={"data": [{"id": "Hy-MT3-1.8B-Q8_0.gguf"}]})
            captured["url"] = str(request.url)
            captured["payload"] = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": "<think>internal</think>ထိုင်ဝမ် ဉာဏ်ရည်တုသတင်း"
                            }
                        }
                    ]
                },
            )

        async def exercise() -> None:
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                translator = LocalLlamaTranslator(
                    client,
                    endpoint="http://127.0.0.1:9931/v1/chat/completions",
                )
                result = await translator("台灣人工智慧有新進展")
                self.assertEqual(result, "ထိုင်ဝမ် ဉာဏ်ရည်တုသတင်း")
                self.assertEqual(translator.active_model, "Hy-MT3-1.8B-Q8_0.gguf")

        asyncio.run(exercise())
        self.assertEqual(captured["url"], "http://127.0.0.1:9931/v1/chat/completions")
        prompt = captured["payload"]["messages"][0]["content"]
        self.assertIn("将以下文本翻译为缅甸语", prompt)
        self.assertEqual(captured["payload"]["temperature"], 0.7)

    def test_local_llama_supports_milmmt_completions_endpoint(self) -> None:
        import asyncio
        import json

        import httpx

        from taiwan_daily.local_translator import LocalLlamaTranslator

        captured: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/v1/models"):
                return httpx.Response(200, json={"data": [{"id": "MiLMMT-46-4B-v1.0.Q4_K_M.gguf"}]})
            captured["url"] = str(request.url)
            captured["payload"] = json.loads(request.content)
            return httpx.Response(
                200,
                json={"choices": [{"text": "ထိုင်ဝမ် သတင်း"}]},
            )

        async def exercise() -> None:
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                translator = LocalLlamaTranslator(client)
                result = await translator("台灣新聞")
                self.assertEqual(result, "ထိုင်ဝမ် သတင်း")

        asyncio.run(exercise())
        self.assertEqual(captured["url"], "http://127.0.0.1:9931/v1/completions")
        self.assertIn("Chinese (Traditional)", captured["payload"]["prompt"])

    def test_extract_source_page_paragraphs_ignores_scripts_nav_and_footer(self) -> None:
        from taiwan_daily.news import extract_source_page_paragraphs

        sample_html = """<!doctype html>
        <html><head><script>var secret = 1;</script><style>.a{color:red}</style></head>
        <body>
          <nav><p>首頁 政治 科技</p></nav>
          <article>
            <p>台灣研究團隊今日公布最新人工智慧語言模型研究成果，效能大幅提升。</p>
            <p>此計畫獲得多所大學與產業夥伴支持，預計明年開放學術界免費測試使用。</p>
            <p>短</p>
          </article>
          <footer><p>版權所有 翻印必究</p></footer>
        </body></html>"""
        paragraphs = extract_source_page_paragraphs(sample_html)
        self.assertEqual(len(paragraphs), 2)
        self.assertIn("最新人工智慧語言模型", paragraphs[0])
        self.assertNotIn("版權所有", " ".join(paragraphs))
        self.assertNotIn("var secret", " ".join(paragraphs))

    def test_source_page_translation_saves_to_sqlite_and_reuses_without_overwrite(self) -> None:
        import asyncio
        import tempfile
        from pathlib import Path

        import httpx

        from taiwan_daily.storage import SQLiteStorage

        fetch_calls = 0
        translate_calls = 0

        sample_html = """<html><body><article>
          <p>台灣科技產業今日宣布擴大投資半導體研發中心，創造更多就業機會。</p>
          <p>經濟部表示將持續協助在地企業進行數位轉型與國際合作交流。</p>
        </article></body></html>"""

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal fetch_calls, translate_calls
            if request.url.host == "127.0.0.1":
                if request.url.path.endswith("/v1/models"):
                    return httpx.Response(200, json={"data": [{"id": "Hy-MT3-1.8B"}]})
                translate_calls += 1
                return httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": f"မြန်မာ ဘာသာပြန် {translate_calls}"}}]},
                )
            fetch_calls += 1
            return httpx.Response(200, text=sample_html, headers={"content-type": "text/html"})

        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                db_path = Path(tmpdir) / "test.sqlite3"
                storage = SQLiteStorage(db_path)
                service = NewsService(storage=storage)
                async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                    first = await service.translate_source_page(
                        "https://news.example.com.tw/article/99?utm_source=test",
                        title="台灣科技新聞",
                        client=client,
                    )
                    second = await service.translate_source_page(
                        "https://news.example.com.tw/article/99",
                        title="台灣科技新聞",
                        client=client,
                    )
                self.assertFalse(first["cached"])
                self.assertTrue(second["cached"])
                self.assertEqual(first["translated_content"], second["translated_content"])
                self.assertEqual(len(first["paragraphs"]), 2)
                self.assertEqual(fetch_calls, 1)
                self.assertEqual(translate_calls, 3)  # title + 2 paragraphs
                saved = storage.get_translated_page("https://news.example.com.tw/article/99", "my")
                self.assertIsNotNone(saved)
                assert saved is not None
                self.assertIn("မြန်မာ ဘာသာပြန်", saved["translated_content"])

        asyncio.run(exercise())

    def test_local_llama_is_model_running_detects_hymt3_q8_only(self) -> None:
        import asyncio

        import httpx

        from taiwan_daily.local_translator import (
            AUTO_TRANSLATE_LLAMA_MODEL,
            LocalLlamaTranslator,
        )

        def running_hymt3(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"data": [{"id": f"/models/{AUTO_TRANSLATE_LLAMA_MODEL}"}]},
            )

        def running_other(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"data": [{"id": "Qwen3-4B-Q4_K_M.gguf"}]},
            )

        def offline(_request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("llama-server is not running")

        async def exercise() -> None:
            async with httpx.AsyncClient(transport=httpx.MockTransport(running_hymt3)) as c1:
                t1 = LocalLlamaTranslator(c1)
                self.assertTrue(await t1.is_model_running())
                self.assertEqual(t1.active_model, AUTO_TRANSLATE_LLAMA_MODEL)

            async with httpx.AsyncClient(transport=httpx.MockTransport(running_other)) as c2:
                t2 = LocalLlamaTranslator(c2)
                self.assertFalse(await t2.is_model_running())

            async with httpx.AsyncClient(transport=httpx.MockTransport(offline)) as c3:
                t3 = LocalLlamaTranslator(c3)
                self.assertFalse(await t3.is_model_running())

        asyncio.run(exercise())

    def test_news_service_auto_translates_all_posts_when_hymt3_running(self) -> None:
        import asyncio
        import tempfile
        from pathlib import Path

        import httpx

        from taiwan_daily.local_translator import AUTO_TRANSLATE_LLAMA_MODEL
        from taiwan_daily.storage import SQLiteStorage

        rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel>
          <item>
            <title>台灣晶片研發突破 - 中央社</title>
            <link>https://news.example.com.tw/post/1</link>
            <pubDate>Tue, 07 Apr 2026 09:00:00 GMT</pubDate>
            <source url="https://www.cna.com.tw">中央社</source>
          </item>
          <item>
            <title>台北音樂節週末登場 - 公視新聞</title>
            <link>https://news.example.com.tw/post/2</link>
            <pubDate>Tue, 07 Apr 2026 08:00:00 GMT</pubDate>
            <source url="https://news.pts.org.tw">公視新聞</source>
          </item>
        </channel></rss>"""

        page_html = """<html><body><article>
          <p>台灣研究團隊今日發布最新成果，未來將持續深化在地產業與國際合作。</p>
        </article></body></html>"""

        fallback_called = False
        llama_translate_calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal fallback_called, llama_translate_calls
            if request.url.host == "127.0.0.1":
                if request.url.path.endswith("/v1/models"):
                    return httpx.Response(
                        200, json={"data": [{"id": AUTO_TRANSLATE_LLAMA_MODEL}]}
                    )
                llama_translate_calls += 1
                return httpx.Response(
                    200,
                    json={
                        "choices": [
                            {"message": {"content": f"မြန်မာ ဘာသာပြန် {llama_translate_calls}"}}
                        ]
                    },
                )
            if "news.google.com" in request.url.host:
                return httpx.Response(200, text=rss_xml)
            if "news.example.com.tw" in request.url.host:
                return httpx.Response(200, text=page_html, headers={"content-type": "text/html"})
            if request.url.host and request.url.host.endswith("nutc.edu.tw"):
                return httpx.Response(200, text="<html><body></body></html>")
            fallback_called = True
            return httpx.Response(500)

        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                storage = SQLiteStorage(Path(tmpdir) / "test.sqlite3")
                service = NewsService(storage=storage)
                service.world_news_api_key = ""
                service.gemini_api_key = ""
                async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                    payload = await service._fetch(client=client)
                    self.assertTrue(payload["auto_translate"]["active"])
                    self.assertEqual(payload["auto_translate"]["model"], AUTO_TRANSLATE_LLAMA_MODEL)
                    self.assertEqual(len(payload["articles"]), 2)
                    self.assertIsNotNone(service._auto_translate_task)
                    assert service._auto_translate_task is not None
                    saved_count = await service._auto_translate_task
                    self.assertEqual(saved_count, 2)
                saved_pages = storage.has_translated_pages(
                    [
                        "https://news.example.com.tw/post/1",
                        "https://news.example.com.tw/post/2",
                    ],
                    "my",
                )
                self.assertEqual(len(saved_pages), 2)
                self.assertFalse(fallback_called)

        asyncio.run(exercise())

    def test_news_service_uses_default_fallback_when_hymt3_not_running(self) -> None:
        import asyncio
        import tempfile
        from pathlib import Path

        import httpx

        from taiwan_daily.storage import SQLiteStorage

        rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel>
          <item>
            <title>台灣資安防護升級 - 中央社</title>
            <link>https://news.example.com.tw/post/3</link>
            <pubDate>Tue, 07 Apr 2026 09:00:00 GMT</pubDate>
            <source url="https://www.cna.com.tw">中央社</source>
          </item>
        </channel></rss>"""

        llama_chat_called = False
        mymemory_called = False
        source_page_fetched = False

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal llama_chat_called, mymemory_called, source_page_fetched
            if request.url.host == "127.0.0.1":
                if request.url.path.endswith("/v1/chat/completions"):
                    llama_chat_called = True
                raise httpx.ConnectError("llama-server offline")
            if "news.google.com" in request.url.host:
                return httpx.Response(200, text=rss_xml)
            if "api.mymemory.translated.net" in request.url.host:
                mymemory_called = True
                return httpx.Response(
                    200,
                    json={
                        "responseStatus": 200,
                        "responseData": {"translatedText": "ထိုင်ဝမ် ဆိုက်ဘာလုံခြုံရေး အဆင့်မြှင့်တင်"},
                    },
                )
            if "news.example.com.tw" in request.url.host:
                source_page_fetched = True
                return httpx.Response(200, text="<html><body><p>unused</p></body></html>")
            return httpx.Response(404)

        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                storage = SQLiteStorage(Path(tmpdir) / "test.sqlite3")
                service = NewsService(storage=storage)
                service.world_news_api_key = ""
                service.gemini_api_key = ""
                async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                    payload = await service._fetch(client=client)
                self.assertFalse(payload["auto_translate"]["active"])
                self.assertIsNone(payload["auto_translate"]["model"])
                self.assertIsNone(service._auto_translate_task)
                self.assertFalse(llama_chat_called)
                self.assertTrue(mymemory_called)
                self.assertFalse(source_page_fetched)
                self.assertTrue(payload["articles"][0]["translated"])
                self.assertEqual(
                    payload["articles"][0]["title"],
                    "ထိုင်ဝမ် ဆိုက်ဘာလုံခြုံရေး အဆင့်မြှင့်တင်",
                )

        asyncio.run(exercise())

    def test_news_service_default_cache_is_ten_minutes_and_auto_cleans(self) -> None:
        import asyncio
        import tempfile
        from pathlib import Path
        from unittest.mock import AsyncMock

        from taiwan_daily.news import NewsService
        from taiwan_daily.storage import SQLiteStorage

        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                storage = SQLiteStorage(Path(tmpdir) / "cache.sqlite3")
                default_service = NewsService(storage=storage, postgres_store=False)
                self.assertEqual(default_service.cache_seconds, 600)

                short_service = NewsService(cache_seconds=0.05, storage=storage, postgres_store=False)
                fake_result = {
                    "articles": [],
                    "fetched_at": "2026-12-07T00:00:00+00:00",
                    "errors": [],
                    "total": 0,
                    "stale": False,
                }
                short_service._fetch = AsyncMock(return_value=fake_result)  # type: ignore[method-assign]

                first = await short_service.get_news()
                self.assertEqual(first, fake_result)
                self.assertIsNotNone(short_service._cached)
                # Second call within TTL hits cache
                second = await short_service.get_news()
                self.assertEqual(second, fake_result)
                self.assertEqual(short_service._fetch.await_count, 1)

                # Wait past TTL; background auto-clean should clear _cached automatically
                await asyncio.sleep(0.12)
                self.assertIsNone(short_service._cached)

                # Next call fetches fresh data
                await short_service.get_news()
                self.assertEqual(short_service._fetch.await_count, 2)

        asyncio.run(exercise())

    def test_news_service_blocks_reload_and_restart_within_ten_minutes(self) -> None:
        import asyncio
        import tempfile
        from pathlib import Path
        from unittest.mock import AsyncMock

        from taiwan_daily.news import NewsService
        from taiwan_daily.storage import SQLiteStorage

        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                storage = SQLiteStorage(Path(tmpdir) / "news_cooldown.sqlite3")
                fake_result = {
                    "articles": [{"id": "tw-1", "title": "ထိုင်ဝမ်သတင်း"}],
                    "fetched_at": "2026-12-09T00:00:00+00:00",
                    "errors": [],
                    "total": 1,
                    "stale": False,
                }
                service = NewsService(cache_seconds=600, storage=storage, postgres_store=False)
                service._fetch = AsyncMock(return_value=fake_result)  # type: ignore[method-assign]

                first = await service.get_news()
                self.assertEqual(first, fake_result)
                self.assertEqual(service._fetch.await_count, 1)

                # Even force_refresh / reload within 10 minutes must NOT re-fetch WorldNewsAPI
                reloaded = await service.get_news(force_refresh=True)
                self.assertEqual(reloaded, fake_result)
                self.assertEqual(service._fetch.await_count, 1)

                # A new service instance (simulating server restart) within 10 minutes
                # must reuse persistent SQLite cache without calling WorldNewsAPI
                restarted = NewsService(cache_seconds=600, storage=storage, postgres_store=False)
                restarted._fetch = AsyncMock(return_value={"articles": [], "total": 0})  # type: ignore[method-assign]
                from_disk = await restarted.get_news(force_refresh=True)
                self.assertEqual(from_disk, fake_result)
                self.assertEqual(restarted._fetch.await_count, 0)

        asyncio.run(exercise())


if __name__ == "__main__":
    unittest.main()

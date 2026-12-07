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
                self.assertEqual(len(articles), 7)

        asyncio.run(exercise())
        self.assertEqual(len(requests), 7)
        for request in requests:
            self.assertEqual(request.headers.get("x-api-key"), "world-test-secret")
            self.assertNotIn("api-key", request.url.params)
            self.assertEqual(request.url.params["source-country"], "tw")
            self.assertEqual(request.url.params["language"], "zh")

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
                self.assertEqual(len(articles), 14)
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


if __name__ == "__main__":
    unittest.main()

"""TDD tests for NUTC (國立臺中科技大學) school announcements page and API."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from taiwan_daily.app import create_app
from taiwan_daily.school import (
    SCHOOL_PROFILE,
    SchoolNewsService,
    classify_school_topics,
    parse_school_html,
)
from taiwan_daily.storage import SQLiteStorage

SAMPLE_NUTC_HTML = """<!doctype html>
<html lang="zh-tw">
<body>
  <nav><a href="/index.php">首頁</a><a href="/about">認識本校</a></nav>
  <main>
    <div class="mcont">
      <div class="d-item">
        <a href="/p/404-1000-12345.php" title="115學年度第1學期學生選課與加退選日程公告">
          115學年度第1學期學生選課與加退選日程公告
        </a>
        <span class="date">2026-12-07</span>
      </div>
      <div class="d-item">
        <a href="/p/404-1000-12346.php">115學年度學雜費繳費與減免申請通知</a>
        <span class="date">2026-12-06</span>
      </div>
      <div class="d-item">
        <a href="/p/404-1000-12347.php">學生宿舍生活點數加點與住宿申請注意事項</a>
        <span class="date">2026-12-05</span>
      </div>
      <div class="d-item">
        <a href="/p/404-1000-12348.php">國立臺中科技大學弱勢學生獎學金申請辦法</a>
        <span class="date">2026-12-04</span>
      </div>
      <div class="d-item">
        <a href="/p/404-1000-12349.php">資訊工程系大一新生程式設計競賽活動報名開始</a>
        <span class="date">2026-12-03</span>
      </div>
    </div>
  </main>
  <footer><a href="javascript:void(0)">隱私權政策</a></footer>
</body>
</html>"""


class FakeSchoolService:
    async def get_school_news(self, force_refresh: bool = False) -> dict[str, Any]:
        return {
            "school": SCHOOL_PROFILE,
            "topics": [
                {"key": "course", "label": "ဘာသာရပ် / သင်တန်း", "zh": "課程"},
                {"key": "tuition", "label": "ကျောင်းလခ", "zh": "學費"},
                {"key": "dorm", "label": "အဆောင်", "zh": "宿舍"},
                {"key": "dorm_points", "label": "အဆောင်အမှတ်", "zh": "宿舍加點"},
                {"key": "scholarship", "label": "ပညာသင်ဆု", "zh": "獎學金"},
                {"key": "activity", "label": "ကျောင်းလှုပ်ရှားမှု", "zh": "活動"},
            ],
            "announcements": [
                {
                    "id": "nutc-1",
                    "title": "ပညာသင်ဆု လျှောက်ထားရန် အသိပေးချက်",
                    "original_title": "國立臺中科技大學獎學金申請通知",
                    "url": "https://www.nutc.edu.tw/p/404-1000-12348.php",
                    "source": "國立臺中科技大學",
                    "date": "2026-12-07",
                    "topics": ["scholarship"],
                    "topic_labels": ["ပညာသင်ဆု"],
                    "translated": True,
                    "translation_error": None,
                }
            ],
            "total": 1,
            "provider": "NUTC Official",
            "fetched_at": "2026-12-07T09:00:00+00:00",
            "errors": [],
        }


class SchoolParsingTests(unittest.TestCase):
    def test_classify_school_topics_covers_all_requested_keywords(self) -> None:
        self.assertIn("course", classify_school_topics("115學年度選課與加退選通知"))
        self.assertIn("tuition", classify_school_topics("學雜費繳費與學費減免"))
        dorm_tags = classify_school_topics("學生宿舍生活點數加點說明")
        self.assertIn("dorm", dorm_tags)
        self.assertIn("dorm_points", dorm_tags)
        self.assertIn("scholarship", classify_school_topics("優秀學生獎學金申請"))
        self.assertIn("activity", classify_school_topics("校園音樂祭與社團活動"))

    def test_parse_school_html_extracts_announcements_and_resolves_urls(self) -> None:
        items = parse_school_html(
            SAMPLE_NUTC_HTML,
            base_url="https://www.nutc.edu.tw/",
            source_label="國立臺中科技大學",
        )
        self.assertEqual(len(items), 5)
        self.assertEqual(items[0].url, "https://www.nutc.edu.tw/p/404-1000-12345.php")
        self.assertIn("course", items[0].topics)
        self.assertIn("dorm", items[2].topics)
        self.assertIn("dorm_points", items[2].topics)
        self.assertIn("scholarship", items[3].topics)
        self.assertIn("activity", items[4].topics)

    def test_school_service_translates_and_caches_nutc_announcements(self) -> None:
        translate_calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal translate_calls
            if request.url.host == "127.0.0.1":
                raise httpx.ConnectError("llama-server offline")
            if request.url.host == "www.nutc.edu.tw":
                return httpx.Response(200, text=SAMPLE_NUTC_HTML)
            if request.url.host == "csie.nutc.edu.tw":
                return httpx.Response(200, text="<html><body></body></html>")
            if request.url.host == "oia.nutc.edu.tw":
                return httpx.Response(
                    200,
                    text=(
                        '<html><body><main>'
                        '<a href="/p/406-1012-99999.php">外籍生獎學金與宿舍申請說明會活動公告</a>'
                        '</main></body></html>'
                    ),
                )
            if request.url.host == "wit.nutc.edu.tw":
                return httpx.Response(
                    200,
                    text=(
                        '<html><body><main>'
                        '<a href="/p/406-1005-88888.php">學生宿舍加點服務學習活動公告</a>'
                        '</main></body></html>'
                    ),
                )
            if request.url.host == "aca.nutc.edu.tw":
                return httpx.Response(
                    200,
                    text=(
                        '<html><body><main>'
                        '<a href="/p/406-1004-77777.php">資工系大一上學期選課與學雜費註冊通知</a>'
                        '</main></body></html>'
                    ),
                )
            if "api.mymemory.translated.net" in request.url.host:
                translate_calls += 1
                return httpx.Response(
                    200,
                    json={
                        "responseStatus": 200,
                        "responseData": {"translatedText": f"ကျောင်းကြေငြာချက် {translate_calls}"},
                    },
                )
            return httpx.Response(404)

        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                storage = SQLiteStorage(Path(tmpdir) / "school.sqlite3")
                service = SchoolNewsService(storage=storage)
                service.gemini_api_key = ""
                async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                    payload = await service._fetch(client=client)
                self.assertEqual(payload["school"]["name"], "國立臺中科技大學")
                self.assertEqual(payload["school"]["major"], "資訊工程系")
                self.assertEqual(payload["school"]["year"], "大學一年級")
                self.assertEqual(
                    payload["school"]["oia_url"], "https://oia.nutc.edu.tw/index.php"
                )
                self.assertEqual(payload["school"]["wit_url"], "https://wit.nutc.edu.tw/")
                self.assertEqual(
                    payload["school"]["aca_url"], "https://aca.nutc.edu.tw/index.php"
                )
                self.assertEqual(
                    payload["school"]["course_list_url"],
                    "https://aisap.nutc.edu.tw/public/day/course_list.aspx",
                )
                self.assertEqual(payload["school"]["class_name"], "資工-2")
                self.assertEqual(payload["total"], 8)
                sources = {a["source"] for a in payload["announcements"]}
                self.assertIn("國際事務處 (OIA)", sources)
                self.assertIn("學務處 (WIT)", sources)
                self.assertIn("教務處 (ACA)", sources)
                self.assertTrue(all(item["translated"] for item in payload["announcements"]))

        asyncio.run(exercise())
        self.assertEqual(translate_calls, 8)


class SchoolApiTests(unittest.TestCase):
    def test_school_page_and_api_return_nutc_profile_and_announcements(self) -> None:
        client = TestClient(create_app(school_service=FakeSchoolService()))

        page = client.get("/school")
        self.assertEqual(page.status_code, 200)
        self.assertIn("國立臺中科技大學", page.text)
        self.assertIn("資訊工程系", page.text)
        self.assertIn("facebook.com/TaichungTech", page.text)
        self.assertIn("oia.nutc.edu.tw/index.php", page.text)
        self.assertIn("wit.nutc.edu.tw", page.text)
        self.assertIn("aca.nutc.edu.tw/index.php", page.text)
        self.assertIn("aisap.nutc.edu.tw/public/day/course_list.aspx", page.text)
        self.assertIn("資工-2", page.text)
        self.assertIn("/static/school.js", page.text)

        dashboard = client.get("/")
        self.assertIn('href="/school"', dashboard.text)

        api = client.get("/api/school/news")
        self.assertEqual(api.status_code, 200)
        payload = api.json()
        self.assertEqual(payload["school"]["name"], "國立臺中科技大學")
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["announcements"][0]["topics"], ["scholarship"])

    def test_extract_source_page_paragraphs_supports_nutc_li_td_headings(self) -> None:
        from taiwan_daily.news import extract_source_page_paragraphs

        nutc_notice_html = """<!doctype html>
        <html lang="zh-tw"><body>
          <nav><li>首頁導覽選單項目</li></nav>
          <main>
            <h2>115學年度第1學期學生宿舍加點與住宿申請公告</h2>
            <ul>
              <li>一、申請時間：自即日起至2026年12月20日止，請同學準時線上登錄。</li>
              <li>二、宿舍生活點數加點辦法請參閱學務處住宿服務組最新規定辦理。</li>
            </ul>
            <table><tr><td>承辦單位：國立臺中科技大學學務處住宿服務組（分機5220）</td></tr></table>
          </main>
        </body></html>"""

        paragraphs = extract_source_page_paragraphs(nutc_notice_html)
        self.assertGreaterEqual(len(paragraphs), 3)
        joined = "\n".join(paragraphs)
        self.assertIn("學生宿舍加點", joined)
        self.assertIn("2026年12月20日", joined)
        self.assertIn("住宿服務組", joined)
        self.assertNotIn("首頁導覽選單", joined)

    def test_translate_source_page_succeeds_on_nutc_html_with_partial_line_failure(self) -> None:
        from taiwan_daily.news import NewsService

        nutc_page = """<html><body><main>
          <h2>國立臺中科技大學獎學金申請公告</h2>
          <ul>
            <li>一、凡本校資訊工程系大學一年級在學學生均可提出申請補助。</li>
            <li>TEL: 04-2219-5678 / https://www.nutc.edu.tw</li>
          </ul>
        </main></body></html>"""

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.host == "127.0.0.1":
                if request.url.path.endswith("/v1/models"):
                    return httpx.Response(200, json={"data": [{"id": "Hy-MT3-1.8B-Q8_0.gguf"}]})
                body = request.content.decode("utf-8", errors="ignore")
                if "TEL: 04-2219-5678" in body:
                    return httpx.Response(
                        200, json={"choices": [{"message": {"content": "TEL: 04-2219-5678"}}]}
                    )
                return httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": "ထိုင်ချုံနည်းပညာတက္ကသိုလ် ကြေငြာချက်"}}]},
                )
            if request.url.host == "www.nutc.edu.tw":
                return httpx.Response(200, text=nutc_page, headers={"content-type": "text/html"})
            return httpx.Response(404)

        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                storage = SQLiteStorage(Path(tmpdir) / "nutc_page.sqlite3")
                service = NewsService(storage=storage)
                service.gemini_api_key = ""
                async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                    result = await service.translate_source_page(
                        "https://www.nutc.edu.tw/p/404-1000-12348.php",
                        title="國立臺中科技大學獎學金申請公告",
                        client=client,
                    )
                self.assertFalse(result["cached"])
                self.assertGreaterEqual(len(result["paragraphs"]), 2)
                self.assertIn("ထိုင်ချုံနည်းပညာတက္ကသိုလ်", result["translated_content"])

        asyncio.run(exercise())

    def test_parse_school_html_upgrades_nutc_http_to_https_and_skips_nav_links(self) -> None:
        html_sample = """<html><body><main>
          <a href="https://www.nutc.edu.tw/?Lang=zh-tw">國立臺中科技大學</a>
          <a href="https://www.nutc.edu.tw/p/412-1000-146.php">Click to go 學生</a>
          <a href="http://www.nutc.edu.tw/p/406-1000-138334,r17.php?Lang=zh-tw">
            【公告】116年度教育部選送優秀學生赴國外研修申請作業公告
          </a>
        </main></body></html>"""
        items = parse_school_html(
            html_sample,
            base_url="https://www.nutc.edu.tw/",
            source_label="國立臺中科技大學",
        )
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0].url.startswith("https://www.nutc.edu.tw/p/406-"))

    def test_translate_source_page_retries_https_when_http_times_out(self) -> None:
        from taiwan_daily.news import NewsService

        nutc_page = """<html><body><main>
          <h2>國立臺中科技大學獎學金申請公告</h2>
          <p>一、凡本校資訊工程系大學一年級在學學生均可提出申請補助。</p>
        </main></body></html>"""

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.host == "127.0.0.1":
                if request.url.path.endswith("/v1/models"):
                    return httpx.Response(200, json={"data": [{"id": "Hy-MT3-1.8B-Q8_0.gguf"}]})
                return httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": "ထိုင်ချုံနည်းပညာတက္ကသိုလ် ကြေငြာချက်"}}]},
                )
            if request.url.scheme == "http":
                raise httpx.ConnectTimeout("port 80 blocked")
            return httpx.Response(200, text=nutc_page, headers={"content-type": "text/html"})

        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                storage = SQLiteStorage(Path(tmpdir) / "retry_https.sqlite3")
                service = NewsService(storage=storage)
                service.gemini_api_key = ""
                async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                    result = await service.translate_source_page(
                        "http://www.nutc.edu.tw/p/406-1000-138334,r17.php?Lang=zh-tw",
                        title="國立臺中科技大學獎學金申請公告",
                        client=client,
                    )
                self.assertIn("ထိုင်ချုံနည်းပညာတက္ကသိုလ်", result["translated_content"])

        asyncio.run(exercise())

    def test_discover_rpage_category_urls_fetches_lazy_csie_announcements(self) -> None:
        from taiwan_daily.school import discover_rpage_category_urls

        csie_home = """<html><body>
          <a href="/p/412-1064-13831.php">系所簡介</a>
          <script>
            var u1 = "/app/index.php?Action=mobileloadmod&Type=mobile_rcg_mstr&Nbr=1233";
            var u2 = "/app/index.php?Action=mobileloadmod&Type=mobile_rcg_mstr&Nbr=1291";
          </script>
        </body></html>"""
        urls = discover_rpage_category_urls(csie_home, base_url="https://csie.nutc.edu.tw/")
        self.assertEqual(
            urls,
            [
                "https://csie.nutc.edu.tw/p/403-1064-1233.php",
                "https://csie.nutc.edu.tw/p/403-1064-1291.php",
            ],
        )


if __name__ == "__main__":
    unittest.main()

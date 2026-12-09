"""FastAPI entrypoint for Taiwan Daily Reading."""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from taiwan_daily.llama_manager import LlamaServerManager
from taiwan_daily.news import NewsService
from taiwan_daily.school import SchoolNewsService
from taiwan_daily.weather import WeatherService

logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).resolve().parent / "static"


class TranslatePageRequest(BaseModel):
    url: str
    title: str = ""
    kind: str = "news"
    source: str = ""
    category: str = ""
    published_at: str = ""


def _hy_mt_auto_enabled() -> bool:
    raw = os.getenv("TAIWAN_DAILY_ENABLE_HY_MT_AUTO", "true").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def create_app(
    news_service: Any | None = None,
    weather_service: Any | None = None,
    school_service: Any | None = None,
    llama_manager: Any | None = None,
) -> FastAPI:
    app = FastAPI(title="Taiwan Daily Reading", version="1.0.0")
    app.state.news_service = news_service or NewsService()
    app.state.weather_service = weather_service or WeatherService()
    app.state.school_service = school_service or SchoolNewsService()
    app.state.llama_manager = llama_manager or LlamaServerManager()

    @app.get("/", include_in_schema=False)
    async def dashboard() -> FileResponse:
        if _hy_mt_auto_enabled():
            app.state.llama_manager.ensure_running_soon()
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/translated", include_in_schema=False)
    async def translated_page() -> FileResponse:
        if _hy_mt_auto_enabled():
            app.state.llama_manager.ensure_running_soon()
        return FileResponse(STATIC_DIR / "translated.html")

    @app.get("/school", include_in_schema=False)
    async def school_page() -> FileResponse:
        if _hy_mt_auto_enabled():
            app.state.llama_manager.ensure_running_soon()
        return FileResponse(STATIC_DIR / "school.html")

    @app.get("/api/llama/status", response_model=None)
    async def llama_status() -> dict[str, Any]:
        return app.state.llama_manager.get_status()

    @app.get("/api/news", response_model=None)
    async def news(force_refresh: bool = False) -> dict[str, Any] | JSONResponse:
        try:
            return await app.state.news_service.get_news(force_refresh=force_refresh)
        except Exception:
            logger.exception("Unexpected news endpoint failure")
            return JSONResponse(
                status_code=503,
                content={
                    "articles": [],
                    "fetched_at": datetime.now(UTC).isoformat(),
                    "errors": ["သတင်းဝန်ဆောင်မှု ခဏမရနိုင်ပါ။ နောက်မှ ပြန်စမ်းပါ။"],
                    "total": 0,
                },
            )

    @app.get("/api/news/translated", response_model=None)
    async def translated_news(limit: int = 20) -> dict[str, Any] | JSONResponse:
        try:
            return app.state.news_service.get_translated_posts(limit=limit)
        except Exception:
            logger.exception("Unexpected translated archive endpoint failure")
            return JSONResponse(
                status_code=503,
                content={
                    "posts": [],
                    "total": 0,
                    "limit": max(1, min(int(limit), 100)),
                    "detail": "ဘာသာပြန်ပြီးသတင်းများကို ယခုအချိန်တွင် ဖတ်၍မရသေးပါ။",
                },
            )

    @app.get("/api/news/translate-status", response_model=None)
    async def translate_status() -> dict[str, Any]:
        getter = getattr(app.state.news_service, "get_translate_status", None)
        if callable(getter):
            return getter()
        return {"in_progress": False, "completed": 0, "total": 0, "model": None}

    @app.post("/api/news/translate-page", response_model=None)
    async def translate_page(body: TranslatePageRequest) -> dict[str, Any] | JSONResponse:
        try:
            return await app.state.news_service.translate_source_page(
                body.url,
                title=body.title,
                kind=body.kind,
                source=body.source,
                category=body.category,
                published_at=body.published_at,
                queue_if_untranslated=True,
            )
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"detail": str(exc)})
        except (httpx.HTTPError, OSError, TimeoutError) as exc:
            logger.warning("Source page translation failed: %s", type(exc).__name__)
            return JSONResponse(
                status_code=503,
                content={"detail": "မူရင်းသတင်းစာမျက်နှာကို ဘာသာပြန်၍မရသေးပါ။ နောက်မှ ပြန်စမ်းပါ။"},
            )

    @app.get("/api/school/translate-status", response_model=None)
    async def school_translate_status() -> dict[str, Any]:
        getter = getattr(app.state.school_service, "get_translate_status", None)
        if callable(getter):
            return getter()
        return {"in_progress": False, "completed": 0, "total": 0, "model": None}

    @app.get("/api/school/news", response_model=None)
    async def school_news(force_refresh: bool = False) -> dict[str, Any] | JSONResponse:
        try:
            return await app.state.school_service.get_school_news(force_refresh=force_refresh)
        except Exception:
            logger.exception("Unexpected school news endpoint failure")
            return JSONResponse(
                status_code=503,
                content={
                    "announcements": [],
                    "total": 0,
                    "fetched_at": datetime.now(UTC).isoformat(),
                    "errors": ["ကျောင်းသတင်း ဝန်ဆောင်မှု ခဏမရနိုင်ပါ။ နောက်မှ ပြန်စမ်းပါ။"],
                },
            )

    @app.get("/api/weather", response_model=None)
    async def weather() -> dict[str, Any] | JSONResponse:
        try:
            return await app.state.weather_service.get_weather()
        except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError, IndexError) as exc:
            logger.error("Weather endpoint failure: %s", type(exc).__name__)
            return JSONResponse(
                status_code=503,
                content={"detail": "မိုးလေဝသ အချက်အလက် ယခုအချိန်တွင် မရနိုင်ပါ။"},
            )

    @app.get("/health")
    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


app = create_app()

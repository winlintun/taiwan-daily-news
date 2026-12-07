"""WeatherAPI.com and Open-Meteo forecasts for 臺中市北區."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from harness.env_loader import load_dotenv_file

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
WEATHERAPI_URL = "https://api.weatherapi.com/v1/forecast.json"
CWA_TAICHUNG_URL = "https://www.cwa.gov.tw/V8/C/W/County/County.html?CID=66"
logger = logging.getLogger(__name__)


def weather_label(code: int) -> str:
    """Translate WMO weather codes into natural, readable Burmese labels."""

    if code == 0:
        return "ကောင်းကင်ကြည်လင်"
    if code == 1:
        return "အများအားဖြင့် ကြည်လင်"
    if code == 2:
        return "တိမ်အနည်းငယ်"
    if code == 3:
        return "တိမ်ထူထပ်"
    if code in (45, 48):
        return "မြူဆိုင်း"
    if 51 <= code <= 57:
        return "မိုးဖွဲဖွဲ ရွာ"
    if 61 <= code <= 67:
        return "မိုးရွာ"
    if 71 <= code <= 77:
        return "နှင်းကျ"
    if 80 <= code <= 82:
        return "မိုးတစ်ခါတစ်ရံ ရွာ"
    if code in (85, 86):
        return "နှင်းတစ်ခါတစ်ရံ ကျ"
    if code == 95:
        return "မိုးကြိုးမုန်တိုင်း"
    if code in (96, 99):
        return "မိုးကြိုးမုန်တိုင်းနှင့် မိုးသီးကြွေ"
    return "ရာသီဥတု အချက်အလက် မသိရပါ"


def weather_icon(code: int) -> str:
    """Map WMO codes to frontend CSS icon families."""

    if code == 0:
        return "sun"
    if code in (1, 2):
        return "cloud-sun"
    if code == 3:
        return "cloud"
    if code in (45, 48):
        return "fog"
    if 51 <= code <= 57:
        return "drizzle"
    if 61 <= code <= 67 or 80 <= code <= 82:
        return "rain"
    if 71 <= code <= 77 or code in (85, 86):
        return "snow"
    if code in (95, 96, 99):
        return "thunder"
    return "cloud"


def weatherapi_to_wmo(code: int) -> int:
    """Map WeatherAPI.com condition codes to the shared WMO contract."""

    if code == 1000:
        return 0
    if code == 1003:
        return 2
    if code in (1006, 1009):
        return 3
    if code in (1030, 1135, 1147):
        return 45
    if code in (1150, 1153, 1168, 1171):
        return 51
    if code in (1066, 1114, 1117, 1210, 1213, 1216, 1222, 1225, 1255, 1258):
        return 71
    if code in (1087, 1273, 1276, 1279, 1282):
        return 95
    if code in (
        1063,
        1072,
        1180,
        1183,
        1186,
        1189,
        1192,
        1195,
        1198,
        1201,
        1204,
        1207,
        1240,
        1243,
        1246,
        1249,
        1252,
    ):
        return 80
    return 3


def normalize_weather(payload: dict[str, Any]) -> dict[str, Any]:
    """Normalize Open-Meteo data with explicit units and icon families."""

    current = payload["current"]
    current_units = payload.get("current_units", {})
    daily = payload["daily"]
    days = []
    for index, date in enumerate(daily["time"]):
        code = int(daily["weather_code"][index])
        days.append(
            {
                "date": date,
                "weather_code": code,
                "condition": weather_label(code),
                "icon": weather_icon(code),
                "temperature_max": daily["temperature_2m_max"][index],
                "temperature_min": daily["temperature_2m_min"][index],
                "precipitation_probability": daily["precipitation_probability_max"][index],
                "temperature_unit": payload.get("daily_units", {}).get("temperature_2m_max", "°C"),
            }
        )
    current_code = int(current["weather_code"])
    return {
        "location": "臺中市北區",
        "latitude": payload["latitude"],
        "longitude": payload["longitude"],
        "timezone": payload["timezone"],
        "current": {
            "time": current["time"],
            "temperature": current["temperature_2m"],
            "temperature_unit": current_units.get("temperature_2m", "°C"),
            "apparent_temperature": current["apparent_temperature"],
            "humidity": current["relative_humidity_2m"],
            "humidity_unit": current_units.get("relative_humidity_2m", "%"),
            "wind_speed": current["wind_speed_10m"],
            "wind_unit": current_units.get("wind_speed_10m", "km/h"),
            "weather_code": current_code,
            "condition": weather_label(current_code),
            "icon": weather_icon(current_code),
        },
        "daily": days,
        "source": "Open-Meteo",
        "source_url": "https://open-meteo.com/",
        "official_url": CWA_TAICHUNG_URL,
        "fetched_at": datetime.now(UTC).isoformat(),
        "notice": "",
    }


def normalize_weatherapi(payload: dict[str, Any]) -> dict[str, Any]:
    """Normalize WeatherAPI.com data without exposing authentication details."""

    location = payload["location"]
    current = payload["current"]
    current_code = weatherapi_to_wmo(int(current["condition"]["code"]))
    days = []
    for item in payload["forecast"]["forecastday"]:
        day = item["day"]
        code = weatherapi_to_wmo(int(day["condition"]["code"]))
        days.append(
            {
                "date": item["date"],
                "weather_code": code,
                "condition": weather_label(code),
                "icon": weather_icon(code),
                "temperature_max": day["maxtemp_c"],
                "temperature_min": day["mintemp_c"],
                "precipitation_probability": day["daily_chance_of_rain"],
                "temperature_unit": "°C",
            }
        )
    return {
        "location": "臺中市北區",
        "latitude": location["lat"],
        "longitude": location["lon"],
        "timezone": location["tz_id"],
        "current": {
            "time": location["localtime"].replace(" ", "T"),
            "temperature": current["temp_c"],
            "temperature_unit": "°C",
            "apparent_temperature": current["feelslike_c"],
            "humidity": current["humidity"],
            "humidity_unit": "%",
            "wind_speed": current["wind_kph"],
            "wind_unit": "km/h",
            "weather_code": current_code,
            "condition": weather_label(current_code),
            "icon": weather_icon(current_code),
        },
        "daily": days,
        "source": "WeatherAPI.com",
        "source_url": "https://www.weatherapi.com/",
        "official_url": CWA_TAICHUNG_URL,
        "fetched_at": datetime.now(UTC).isoformat(),
        "notice": "",
    }


class WeatherService:
    """Use WeatherAPI.com first and retain Open-Meteo as an approved backup."""

    def __init__(self, cache_seconds: int = 1800) -> None:
        load_dotenv_file(Path(__file__).resolve().parents[1] / ".env")
        self.cache_seconds = cache_seconds
        self.weather_api_key = os.getenv("WEAHTER_API_KEY", "")
        self._cached: dict[str, Any] | None = None
        self._expires_at = 0.0
        self._lock = asyncio.Lock()

    async def get_weather(self) -> dict[str, Any]:
        if self._cached and time.monotonic() < self._expires_at:
            return self._cached
        async with self._lock:
            if self._cached and time.monotonic() < self._expires_at:
                return self._cached
            async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=8.0)) as client:
                result = await self._fetch(client)
            self._cached = result
            self._expires_at = time.monotonic() + self.cache_seconds
            return result

    async def _fetch(self, client: httpx.AsyncClient) -> dict[str, Any]:
        notice = ""
        if self.weather_api_key:
            try:
                return await self._fetch_weather_api(client)
            except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError, IndexError) as exc:
                # Never log the exception itself: WeatherAPI requires a query-string key.
                logger.warning("WeatherAPI failed, using Open-Meteo: %s", type(exc).__name__)
                notice = "WeatherAPI.com ချိတ်ဆက်မှု မရသဖြင့် Open-Meteo ခန့်မှန်းချက်ကို ပြထားပါသည်။"
        result = await self._fetch_open_meteo(client)
        result["notice"] = notice
        return result

    async def _fetch_weather_api(self, client: httpx.AsyncClient) -> dict[str, Any]:
        if not self.weather_api_key:
            raise OSError("Missing WEAHTER_API_KEY")
        response = await client.get(
            WEATHERAPI_URL,
            params={
                "key": self.weather_api_key,
                "q": "24.158,120.68",
                "days": 7,
                "aqi": "no",
                "alerts": "no",
            },
        )
        response.raise_for_status()
        result = normalize_weatherapi(response.json())
        if len(result["daily"]) < 7:
            raise ValueError("WeatherAPI plan returned fewer than seven forecast days")
        return result

    async def _fetch_open_meteo(self, client: httpx.AsyncClient) -> dict[str, Any]:
        response = await client.get(
            OPEN_METEO_URL,
            params={
                "latitude": 24.158,
                "longitude": 120.68,
                "current": (
                    "temperature_2m,relative_humidity_2m,apparent_temperature,"
                    "weather_code,wind_speed_10m"
                ),
                "daily": (
                    "weather_code,temperature_2m_max,temperature_2m_min,"
                    "precipitation_probability_max"
                ),
                "timezone": "Asia/Taipei",
                "forecast_days": 7,
            },
        )
        response.raise_for_status()
        return normalize_weather(response.json())

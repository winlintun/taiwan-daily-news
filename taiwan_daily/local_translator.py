"""Local llama-server Burmese translator ported from winlintun/my-news-reader."""

from __future__ import annotations

import asyncio
import logging
import math
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

logger = logging.getLogger(__name__)

DEFAULT_LLAMA_ENDPOINT = "http://127.0.0.1:9931/v1/chat/completions"
DEFAULT_LLAMA_MODEL = "Hy-MT3-1.8B"
AUTO_TRANSLATE_LLAMA_MODEL = "Hy-MT3-1.8B-Q8_0.gguf"

_TRADITIONAL_HINT_RE = re.compile(
    r"[體國臺臺灣灣學發會點時後這與為將說關機嚴壓廣網權護該個們來對開經產]"
)
_THINK_TAG_RE = re.compile(r"<think>[\s\S]*?</think>", re.IGNORECASE)
_BURMESE_SCRIPT_RE = re.compile(r"[\u1000-\u109f]")


@dataclass(frozen=True)
class SourceLang:
    """Detected source language metadata for model-specific prompts."""

    code: str
    name: str
    milmmt_name: str


def clean_translation(raw: str) -> str:
    """Strip reasoning tags and surrounding whitespace."""

    return _THINK_TAG_RE.sub("", str(raw or "")).strip()


def detect_source_lang(text: str) -> SourceLang:
    """Heuristically detect source language matching my-news-reader."""

    if re.search(r"[\u3040-\u30FF]", text):
        return SourceLang(code="ja", name="Japanese", milmmt_name="Japanese")
    if re.search(r"[\uAC00-\uD7AF]", text):
        return SourceLang(code="ko", name="Korean", milmmt_name="Korean")
    if re.search(r"[\u4E00-\u9FFF]", text):
        is_traditional = bool(_TRADITIONAL_HINT_RE.search(text))
        milmmt_name = "Chinese (Traditional)" if is_traditional else "Chinese (Simplified)"
        return SourceLang(code="zh", name="Chinese", milmmt_name=milmmt_name)
    return SourceLang(code="en", name="English", milmmt_name="English")


def estimate_max_tokens(text: str, src_code: str) -> int:
    """Estimate safe max_tokens for Burmese Unicode output."""

    if src_code in ("zh", "ja", "ko"):
        return min(2048, max(256, math.ceil(len(text) * 8)))
    return min(2048, max(192, math.ceil(len(text) * 3)))


def _replace_endpoint_suffix(endpoint: str, target_suffix: str) -> str:
    parts = urlsplit(endpoint.strip())
    base_path = re.sub(r"/v1/chat/completions/?$", "", parts.path)
    return urlunsplit((parts.scheme, parts.netloc, f"{base_path}{target_suffix}", "", ""))


def build_llama_request(
    endpoint: str, model_name: str, text: str
) -> tuple[str, dict[str, Any], bool]:
    """Build URL, JSON payload, and completion-mode flag for supported GGUF profiles."""

    lower = (model_name or "").lower()
    src = detect_source_lang(text)
    max_tokens = estimate_max_tokens(text, src.code)

    # 1. Tencent Hy-MT3 / HY-MT1.5 / Hunyuan-MT
    if "hy-mt" in lower or "hunyuan-mt" in lower:
        prompt = (
            f"将以下文本翻译为缅甸语，注意只需要输出翻译后的结果，不要额外解释：\n\n{text}"
            if src.code == "zh"
            else f"Translate the following segment into Burmese, without additional explanation.\n\n{text}"
        )
        return (
            endpoint,
            {
                "model": model_name,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.7,
                "top_p": 0.6,
                "top_k": 20,
                "repeat_penalty": 1.05,
                "max_tokens": max_tokens,
                "stream": False,
            },
            False,
        )

    # 2. Xiaomi MiLMMT-46-4B (raw /v1/completions)
    if "milmmt" in lower:
        prompt = (
            f"Translate this from {src.milmmt_name} to Burmese:\n"
            f"{src.milmmt_name}: {text}\n"
            "Burmese:"
        )
        return (
            _replace_endpoint_suffix(endpoint, "/v1/completions"),
            {
                "model": model_name,
                "prompt": prompt,
                "temperature": 0,
                "top_k": 1,
                "repeat_penalty": 1.05,
                "max_tokens": max_tokens,
                "stop": ["\n\n", "Translate this from", f"{src.milmmt_name}:"],
                "stream": False,
            },
            True,
        )

    # 3. Index-Translate-2B
    if "index-translate" in lower:
        prompt = (
            f"请将以下文本翻译为缅甸语，直接输出翻译结果，不要进行任何解释。\n{text}"
            if src.code == "zh"
            else f"Translate the following text into Burmese. Output the translation directly, without any explanation:\n{text}"
        )
        return (
            endpoint,
            {
                "model": model_name,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0,
                "chat_template_kwargs": {"enable_thinking": False},
                "max_tokens": max_tokens,
                "stream": False,
            },
            False,
        )

    # 4. Google TranslateGemma
    if "translategemma" in lower:
        prompt = (
            f"You are a professional {src.name} ({src.code}) to Burmese (my) translator. "
            f"Your goal is to accurately convey the meaning and nuances of the original {src.name} text "
            "while adhering to Burmese grammar, vocabulary, and cultural sensitivities. "
            "Produce only the Burmese translation, without any additional explanations or commentary. "
            f"Please translate the following {src.name} text into Burmese:\n\n{text}"
        )
        return (
            endpoint,
            {
                "model": model_name,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.2,
                "top_p": 0.9,
                "repeat_penalty": 1.05,
                "max_tokens": max_tokens,
                "stream": False,
            },
            False,
        )

    # 5. Google Gemma 4 (disable hidden thinking so Burmese text goes straight into message.content)
    if "gemma4" in lower or "gemma-4" in lower:
        return (
            endpoint,
            {
                "model": model_name,
                "messages": [
                    {
                        "role": "user",
                        "content": (
                            f"Translate the following {src.name} text into natural Myanmar (Burmese) "
                            "using Myanmar Unicode. Output ONLY the Burmese translation with no "
                            f"extra explanation.\n\n{text}"
                        ),
                    }
                ],
                "temperature": 0.2,
                "top_p": 0.9,
                "max_tokens": max(512, max_tokens),
                "think": False,
                "reasoning_effort": "none",
                "stream": False,
            },
            False,
        )

    # 6. Qwen3 (/no_think)
    if "qwen3" in lower:
        return (
            endpoint,
            {
                "model": model_name,
                "messages": [
                    {
                        "role": "user",
                        "content": (
                            "/no_think\n"
                            "Translate the following text into Myanmar (Burmese) using Myanmar Unicode. "
                            f"Output ONLY the Burmese translation with no extra explanation.\n\n{text}"
                        ),
                    }
                ],
                "temperature": 0.3,
                "top_p": 0.8,
                "repeat_penalty": 1.05,
                "max_tokens": max_tokens,
                "think": False,
                "reasoning_effort": "none",
                "stream": False,
            },
            False,
        )

    # 6. Generic GGUF fallback
    return (
        endpoint,
        {
            "model": model_name,
            "messages": [
                {
                    "role": "user",
                    "content": (
                        "Translate the following text into Myanmar (Burmese) using Myanmar Unicode. "
                        f"Output ONLY the Burmese translation, without additional explanation.\n\n{text}"
                    ),
                }
            ],
            "temperature": 0.3,
            "top_p": 0.9,
            "repeat_penalty": 1.05,
            "max_tokens": max_tokens,
            "stream": False,
        },
        False,
    )


class LocalLlamaTranslator:
    """Translate text via local llama-server with model auto-detection."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        endpoint: str = DEFAULT_LLAMA_ENDPOINT,
        model: str = DEFAULT_LLAMA_MODEL,
        auto_detect_model: bool = True,
        max_retries: int = 0,
        retry_delay_seconds: float = 1.5,
    ) -> None:
        self.client = client
        self.endpoint = endpoint.strip() or DEFAULT_LLAMA_ENDPOINT
        self.default_model = model.strip() or DEFAULT_LLAMA_MODEL
        self.active_model = self.default_model
        self._auto_detect_model = bool(auto_detect_model)
        self._model_checked = not self._auto_detect_model
        self.max_retries = max(0, int(max_retries))
        self.retry_delay_seconds = max(0.0, float(retry_delay_seconds))
        self._lock = asyncio.Lock()

    @staticmethod
    def _extract_model_names(data: Any) -> list[str]:
        if not isinstance(data, dict):
            return []
        items = data.get("data") or data.get("models") or []
        if not isinstance(items, list):
            return []
        names: list[str] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            raw_id = str(
                item.get("id") or item.get("model") or item.get("name") or ""
            ).strip()
            if raw_id:
                model_name = re.split(r"[\\/]", raw_id)[-1].strip()
                if model_name:
                    names.append(model_name)
        return names

    async def is_model_running(
        self, expected_model: str = AUTO_TRANSLATE_LLAMA_MODEL
    ) -> bool:
        """Return True only if llama-server is reachable and serving expected_model."""

        target = expected_model.strip().lower()
        if not target:
            return False
        models_url = _replace_endpoint_suffix(self.endpoint, "/v1/models")
        try:
            response = await self.client.get(models_url)
            response.raise_for_status()
            names = self._extract_model_names(response.json())
            for name in names:
                if name.lower() == target:
                    self.active_model = name
                    self._model_checked = True
                    return True
        except (httpx.HTTPError, OSError, TimeoutError, ValueError, TypeError, KeyError, IndexError):
            logger.debug("Local llama-server %s is not running", expected_model)
        return False

    async def _detect_model(self) -> str:
        if self._model_checked:
            return self.active_model
        self._model_checked = True
        models_url = _replace_endpoint_suffix(self.endpoint, "/v1/models")
        try:
            response = await self.client.get(models_url)
            response.raise_for_status()
            names = self._extract_model_names(response.json())
            if names:
                self.active_model = names[0]
        except (httpx.HTTPError, OSError, TimeoutError, ValueError, TypeError, KeyError, IndexError):
            logger.debug("Could not auto-detect llama-server model; using %s", self.default_model)
        return self.active_model

    async def __call__(self, text: str) -> str:
        cleaned_input = text.strip()
        if not cleaned_input:
            raise ValueError("Empty translation input")
        async with self._lock:
            model_name = await self._detect_model()
            url, payload, is_completion = build_llama_request(
                self.endpoint, model_name, cleaned_input
            )
            response: httpx.Response | None = None
            for attempt in range(self.max_retries + 1):
                try:
                    response = await self.client.post(
                        url,
                        headers={"Content-Type": "application/json"},
                        json=payload,
                    )
                    response.raise_for_status()
                    break
                except httpx.TimeoutException:
                    if attempt >= self.max_retries:
                        raise
                    if self.retry_delay_seconds > 0:
                        await asyncio.sleep(self.retry_delay_seconds * (attempt + 1))
                except httpx.HTTPStatusError as exc:
                    status_code = exc.response.status_code if exc.response is not None else 0
                    if status_code not in {429, 502, 503, 504} or attempt >= self.max_retries:
                        raise
                    if self.retry_delay_seconds > 0:
                        await asyncio.sleep(self.retry_delay_seconds * (attempt + 1))
            if response is None:
                raise RuntimeError("Local llama-server returned no response")
            data = response.json()
            choices = data.get("choices") or []
            if not choices or not isinstance(choices[0], dict):
                raise ValueError("Unexpected local llama-server response")
            raw_output = (
                choices[0].get("text", "")
                if is_completion
                else choices[0].get("message", {}).get("content", "")
            )
            translated = clean_translation(str(raw_output or ""))
            if not translated:
                raise ValueError("Local llama-server returned an empty translation")
            if not _BURMESE_SCRIPT_RE.search(translated):
                raise ValueError("Local llama-server response is not Burmese")
            if translated == cleaned_input:
                raise ValueError("Local llama-server returned the source text")
            return translated

"""
Researcher Tool: Live Multi-Provider Web Search (`tools/web_search_tool.py`)
- Priority 1: Tavily Search API (`TAVILY_API_KEY`)
- Priority 2: Brave Search API (`BRAVE_API_KEY`)
- Priority 3: DuckDuckGo Lite HTML search (`https://lite.duckduckgo.com/lite/`) — zero API key
- Safe Offline Fallback: Returns structured offline notice without crashing if network is unavailable.
"""

from __future__ import annotations

import html
import json
import os
import re
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

try:
    import httpx

    HAS_HTTPX = True
except ImportError:
    HAS_HTTPX = False

DDG_LINK_RE = re.compile(
    r'<a[^>]+class="result-link"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL
)
DDG_SNIP_RE = re.compile(
    r'<td[^>]+class="result-snippet"[^>]*>(.*?)</td>', re.IGNORECASE | re.DOTALL
)
TAG_RE = re.compile(r"<[^>]+>")


def _clean_html(raw: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(TAG_RE.sub("", raw))).strip()


def _http_get_text(url: str, headers: dict[str, str], timeout: int = 8) -> str:
    if HAS_HTTPX:
        with httpx.Client(timeout=timeout, follow_redirects=True) as client:
            r = client.get(url, headers=headers)
            r.raise_for_status()
            return r.text
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _http_post_json(
    url: str, headers: dict[str, str], payload: dict[str, Any], timeout: int = 8
) -> dict[str, Any]:
    if HAS_HTTPX:
        with httpx.Client(timeout=timeout) as client:
            r = client.post(url, headers=headers, json=payload)
            r.raise_for_status()
            return dict(r.json())
    raw = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=raw, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return dict(json.loads(resp.read().decode("utf-8")))


def parse_ddg_lite_html(html_text: str, max_results: int = 3) -> list[dict[str, str]]:
    links = DDG_LINK_RE.findall(html_text)
    snippets = [_clean_html(s) for s in DDG_SNIP_RE.findall(html_text)]
    results: list[dict[str, str]] = []
    for idx, (href, raw_title) in enumerate(links[:max_results]):
        title = _clean_html(raw_title)
        snip = snippets[idx] if idx < len(snippets) else ""
        if title:
            results.append({"title": title, "url": href, "snippet": snip})
    return results


def web_search(
    query: str,
    max_results: int = 3,
    *,
    http_get_fn: Callable[[str, dict[str, str]], str] | None = None,
    http_post_fn: Callable[[str, dict[str, str], dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    get_fn = http_get_fn or _http_get_text
    post_fn = http_post_fn or _http_post_json
    fallback_errors: list[str] = []

    tavily_key = os.getenv("TAVILY_API_KEY", "").strip()
    if tavily_key:
        try:
            data = post_fn(
                "https://api.tavily.com/search",
                {"Content-Type": "application/json"},
                {"api_key": tavily_key, "query": query, "max_results": max_results},
            )
            items = [
                {
                    "title": str(r.get("title", "")),
                    "url": str(r.get("url", "")),
                    "snippet": str(r.get("content", ""))[:300],
                }
                for r in data.get("results", [])[:max_results]
            ]
            return {"mode": "tavily_live", "query": query, "results": items}
        except Exception as exc:  # noqa: BLE001
            fallback_errors.append(f"tavily:{type(exc).__name__}")

    brave_key = os.getenv("BRAVE_API_KEY", "").strip()
    if brave_key:
        try:
            q_enc = urllib.parse.quote_plus(query)
            raw = get_fn(
                f"https://api.search.brave.com/res/v1/web/search?q={q_enc}&count={max_results}",
                {"Accept": "application/json", "X-Subscription-Token": brave_key},
            )
            data = json.loads(raw)
            web_items = data.get("web", {}).get("results", [])[:max_results]
            items = [
                {
                    "title": str(r.get("title", "")),
                    "url": str(r.get("url", "")),
                    "snippet": str(r.get("description", ""))[:300],
                }
                for r in web_items
            ]
            return {"mode": "brave_live", "query": query, "results": items}
        except Exception as exc:  # noqa: BLE001
            fallback_errors.append(f"brave:{type(exc).__name__}")

    try:
        q_enc = urllib.parse.quote_plus(query)
        html_body = get_fn(
            f"https://lite.duckduckgo.com/lite/?q={q_enc}",
            {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) PersonalAIWorkforce/13.0"},
        )
        ddg_items = parse_ddg_lite_html(html_body, max_results=max_results)
        if ddg_items:
            return {"mode": "duckduckgo_lite", "query": query, "results": ddg_items}
    except Exception as exc:  # noqa: BLE001
        fallback_errors.append(f"duckduckgo:{type(exc).__name__}")

    return {
        "mode": "offline_fallback",
        "query": query,
        "fallback_errors": fallback_errors,
        "results": [
            {
                "title": f"[Offline Fallback] {query}",
                "url": "",
                "snippet": "Live search unreachable; rely on local hybrid_rag primary sources.",
            }
        ],
    }

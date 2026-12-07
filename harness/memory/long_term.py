"""Long-Term Memory (Runtime Auto-Seeded JSON Store)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_USER_PREFERENCES: dict[str, Any] = {
    "primary_language": "Burmese (မြန်မာစာ)",
    "academic_language": "Traditional Chinese (繁體中文, TOCFL B1)",
    "english_level": "Basic (explain tech keywords in Burmese)",
    "preferred_stack": ["Python", "FastAPI", "Docker", "PostgreSQL"],
}


class LongTermMemory:
    def __init__(
        self, store_path: Path, *, fallback_preferences_path: Path | None = None
    ) -> None:
        self.store_path = store_path
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.store_path.exists():
            prefs = dict(DEFAULT_USER_PREFERENCES)
            if fallback_preferences_path is not None and fallback_preferences_path.is_file():
                try:
                    fallback = json.loads(fallback_preferences_path.read_text(encoding="utf-8"))
                    if isinstance(fallback, dict):
                        prefs = dict(fallback.get("preferences", prefs))
                except (OSError, json.JSONDecodeError):
                    prefs = dict(DEFAULT_USER_PREFERENCES)
            self._save_raw({"preferences": prefs, "episodes": []})

    def _load_raw(self) -> dict[str, Any]:
        return dict(json.loads(self.store_path.read_text(encoding="utf-8")))

    def _save_raw(self, data: dict[str, Any]) -> None:
        self.store_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def get_preferences(self) -> dict[str, Any]:
        return dict(self._load_raw().get("preferences", {}))

    def add_episode(
        self,
        topic: str,
        summary: str,
        tags: list[str] | None = None,
        *,
        workspace: str = "",
    ) -> dict[str, Any]:
        data = self._load_raw()
        episode: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "topic": topic,
            "summary": summary,
            "tags": tags or [],
        }
        if workspace:
            episode["workspace"] = workspace
        data.setdefault("episodes", []).append(episode)
        self._save_raw(data)
        return episode

    def list_episodes(self, limit: int | None = 20) -> list[dict[str, Any]]:
        episodes = list(self._load_raw().get("episodes", []))
        if limit is None or limit <= 0:
            return episodes
        return episodes[-limit:]

    def search_episodes(self, keyword: str) -> list[dict[str, Any]]:
        kw = keyword.lower()
        return [
            ep
            for ep in self._load_raw().get("episodes", [])
            if kw in ep.get("topic", "").lower()
            or kw in ep.get("summary", "").lower()
            or any(kw in t.lower() for t in ep.get("tags", []))
        ]

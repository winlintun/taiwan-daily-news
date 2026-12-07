"""Dynamic Language Profile Tool (`tools/language_profile_tool.py`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def make_language_profile_tool(wf_root: Path):
    def get_language_profile() -> dict[str, Any]:
        cfg = wf_root / "config" / "language_profile.yaml"
        raw = cfg.read_text(encoding="utf-8") if cfg.is_file() else ""
        return {
            "primary_language": "Burmese (မြန်မာစာ)",
            "academic_language": "Traditional Chinese (繁體中文, TOCFL B1)",
            "english_level": "Basic (explain tech keywords in Burmese)",
            "raw_yaml": raw,
        }

    return get_language_profile

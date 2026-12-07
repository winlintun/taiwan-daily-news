"""Zero-dependency `.env` loader: `export` prefix, inline comments, quoted escapes."""

from __future__ import annotations

import os
import re
from pathlib import Path

_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_EXPORT_RE = re.compile(r"^export\s+", re.IGNORECASE)
_ESCAPE_MAP = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}


def _strip_inline_comment(value: str) -> str:
    quote: str | None = None
    escaped = False
    for idx, ch in enumerate(value):
        if quote is not None:
            if quote == '"' and escaped:
                escaped = False
            elif quote == '"' and ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
        elif ch in {'"', "'"}:
            quote = ch
        elif ch == "#" and (idx == 0 or value[idx - 1].isspace()):
            return value[:idx].rstrip()
    return value.strip()


def _decode_value(raw: str) -> str:
    val = _strip_inline_comment(raw.strip())
    if len(val) >= 2 and val.startswith('"') and val.endswith('"'):
        inner = val[1:-1]
        out: list[str] = []
        i = 0
        while i < len(inner):
            ch = inner[i]
            if ch == "\\" and i + 1 < len(inner):
                mapped = _ESCAPE_MAP.get(inner[i + 1])
                if mapped is not None:
                    out.append(mapped)
                    i += 2
                    continue
            out.append(ch)
            i += 1
        return "".join(out)
    if len(val) >= 2 and val.startswith("'") and val.endswith("'"):
        return val[1:-1]
    return val


def load_dotenv_file(env_path: Path, *, override: bool = False) -> int:
    if not env_path.exists() or not env_path.is_file():
        return 0
    loaded = 0
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip().lstrip("\ufeff")
        if not line or line.startswith("#") or "=" not in line:
            continue
        line = _EXPORT_RE.sub("", line, count=1).strip()
        key, _, val = line.partition("=")
        key = key.strip()
        if not _KEY_RE.fullmatch(key):
            continue
        value = _decode_value(val)
        if override or key not in os.environ:
            os.environ[key] = value
            loaded += 1
    return loaded

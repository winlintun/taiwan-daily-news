"""
Optional VectorMemory Interface (`harness/memory/vector_store.py`)
- Default: `InMemoryCosineVectorStore` (zero external dependencies).
- Production option: implement `VectorMemoryBackend` with PostgreSQL + `pgvector` or ChromaDB.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any, Protocol

TOKEN_RE = re.compile(r"[\w\u1000-\u109F\u4e00-\u9fff]+", re.UNICODE)


class VectorMemoryBackend(Protocol):
    def upsert(self, doc_id: str, text: str, metadata: dict[str, Any] | None = None) -> None: ...
    def query(self, query_text: str, top_k: int = 5) -> list[dict[str, Any]]: ...


class InMemoryCosineVectorStore:
    """Stdlib TF-cosine vector store, optionally persisted as JSON for cross-session recall."""

    def __init__(self, persist_path: Path | None = None) -> None:
        self.persist_path = persist_path
        self._docs: dict[str, tuple[str, Counter[str], dict[str, Any]]] = {}
        if persist_path is not None and persist_path.is_file():
            try:
                raw = json.loads(persist_path.read_text(encoding="utf-8"))
                for doc_id, item in raw.items():
                    text = str(item.get("text", ""))
                    self._docs[doc_id] = (
                        text,
                        self._vec(text),
                        dict(item.get("metadata", {})),
                    )
            except (OSError, json.JSONDecodeError, AttributeError):
                self._docs = {}

    @staticmethod
    def _vec(text: str) -> Counter[str]:
        return Counter(t.lower() for t in TOKEN_RE.findall(text))

    @staticmethod
    def _cos(a: Counter[str], b: Counter[str]) -> float:
        if not a or not b:
            return 0.0
        dot = sum(a[k] * b[k] for k in (set(a) & set(b)))
        ma = math.sqrt(sum(v * v for v in a.values()))
        mb = math.sqrt(sum(v * v for v in b.values()))
        return dot / (ma * mb) if ma and mb else 0.0

    def _save(self) -> None:
        if self.persist_path is None:
            return
        self.persist_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            doc_id: {"text": text, "metadata": meta}
            for doc_id, (text, _vec, meta) in self._docs.items()
        }
        self.persist_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def count(self) -> int:
        return len(self._docs)

    def doc_ids(self) -> set[str]:
        return set(self._docs)

    def remove(self, doc_id: str) -> None:
        if self._docs.pop(doc_id, None) is not None:
            self._save()

    def upsert(self, doc_id: str, text: str, metadata: dict[str, Any] | None = None) -> None:
        self._docs[doc_id] = (text, self._vec(text), dict(metadata or {}))
        self._save()

    def query(self, query_text: str, top_k: int = 5) -> list[dict[str, Any]]:
        qv = self._vec(query_text)
        scored: list[dict[str, Any]] = []
        for doc_id, (text, dv, meta) in self._docs.items():
            score = round(self._cos(qv, dv), 4)
            if score > 0:
                scored.append({"id": doc_id, "score": score, "text": text, "metadata": meta})
        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:top_k]

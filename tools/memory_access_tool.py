"""Memory Read & CEO-Approved Write Tools (episode log + semantic index)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from harness.memory.long_term import LongTermMemory
from harness.memory.vector_store import InMemoryCosineVectorStore


def make_memory_read_tool(
    ltm: LongTermMemory,
    vector_store: InMemoryCosineVectorStore | None = None,
) -> Callable[..., dict[str, Any]]:
    def memory_read(keyword: str = "", *, top_k: int = 5) -> dict[str, Any]:
        if keyword:
            episodes = ltm.search_episodes(keyword)
            semantic_hits = vector_store.query(keyword, top_k=top_k) if vector_store else []
        else:
            episodes = ltm.list_episodes(limit=10)
            semantic_hits = []
        return {
            "preferences": ltm.get_preferences(),
            "episodes": episodes,
            "semantic_hits": semantic_hits,
        }

    return memory_read


def make_memory_write_tool(
    ltm: LongTermMemory,
    vector_store: InMemoryCosineVectorStore | None = None,
) -> Callable[..., dict[str, Any]]:
    def memory_write(
        topic: str,
        summary: str,
        tags: list[str] | None = None,
        *,
        ceo_approved: bool = False,
        workspace: str = "",
    ) -> dict[str, Any]:
        if not ceo_approved:
            raise PermissionError("Memory Write Blocked: ceo_approved=True required.")
        if not topic.strip() or not summary.strip():
            raise ValueError("topic and summary must be non-empty.")
        tag_list = tags or []
        episode = ltm.add_episode(
            topic=topic, summary=summary, tags=tag_list, workspace=workspace
        )
        doc_id = f"ep:{episode['timestamp']}"
        if vector_store is not None:
            vector_store.upsert(
                doc_id=doc_id,
                text=f"{topic}\n{summary}\n{' '.join(tag_list)}",
                metadata={"topic": topic, "tags": tag_list, "workspace": workspace},
            )
        return {
            "saved": True,
            "topic": topic,
            "doc_id": doc_id,
            "indexed": vector_store is not None,
        }

    return memory_write

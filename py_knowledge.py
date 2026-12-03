from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from py_config import settings

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokenize(text: str) -> set[str]:
    return {t for t in _TOKEN_RE.findall((text or "").lower()) if len(t) > 2}


def load_knowledge_base(path: str | None = None) -> list[dict[str, Any]]:
    target = Path(path or settings.knowledge_base_path)
    if not target.exists():
        return []
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def lookup_knowledge(query_text: str, top_k: int = 3, path: str | None = None) -> list[dict[str, str]]:
    """Return top_k knowledge snippets matching query_text by token/tag overlap."""
    entries = load_knowledge_base(path)
    if not entries or not query_text.strip():
        return []

    query_tokens = _tokenize(query_text)
    if not query_tokens:
        return []

    scored: list[tuple[int, dict[str, str]]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        title = str(entry.get("title") or "").strip()
        content = str(entry.get("content") or "").strip()
        tags = [str(t).lower() for t in (entry.get("tags") or [])]
        if not title or not content:
            continue

        entry_tokens = _tokenize(title + " " + content) | set(tags)
        score = len(query_tokens & entry_tokens)
        # Boost exact tag matches
        score += sum(2 for tag in tags if tag in query_tokens)
        if score > 0:
            scored.append((score, {"title": title, "content": content}))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in scored[:top_k]]
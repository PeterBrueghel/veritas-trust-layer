"""Festplatten-Cache für Web-Fetches (SPEC_SPRINT3 §4/§5).

Macht Re-Runs reproduzierbar: gleiche URL innerhalb der TTL → kein
erneuter Fetch, identisches Grounding. Ablage unter ``.cache/web/``
(oder ``VERITAS_WEB_CACHE_DIR``), Dateiname = SHA256 der URL.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

DEFAULT_CACHE_DIR = ".cache/web"
DEFAULT_TTL_HOURS = 168  # 1 Woche


@dataclass
class CachedFetch:
    url: str
    status: int
    text: str
    fetched_at: float  # Unix-Zeit
    content_sha256: str


def _cache_dir() -> Path:
    return Path(os.environ.get("VERITAS_WEB_CACHE_DIR", DEFAULT_CACHE_DIR))


def _ttl_seconds() -> float:
    return float(os.environ.get("VERITAS_WEB_CACHE_HOURS", str(DEFAULT_TTL_HOURS))) * 3600


def _key(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def get(url: str) -> CachedFetch | None:
    """Liefert den Cache-Eintrag, wenn vorhanden und nicht abgelaufen."""
    path = _cache_dir() / f"{_key(url)}.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if time.time() - data["fetched_at"] >= _ttl_seconds():
            return None
        return CachedFetch(
            url=data["url"],
            status=data["status"],
            text=data["text"],
            fetched_at=data["fetched_at"],
            content_sha256=data["content_sha256"],
        )
    except (OSError, json.JSONDecodeError, KeyError):
        return None


def put(url: str, status: int, text: str) -> CachedFetch:
    """Legt einen Fetch im Cache ab und liefert den Eintrag zurück."""
    entry = CachedFetch(
        url=url,
        status=status,
        text=text,
        fetched_at=time.time(),
        content_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
    )
    try:
        _cache_dir().mkdir(parents=True, exist_ok=True)
        (_cache_dir() / f"{_key(url)}.json").write_text(
            json.dumps(entry.__dict__, ensure_ascii=False), encoding="utf-8"
        )
    except OSError:
        pass  # Cache ist Komfort, kein kritischer Pfad
    return entry

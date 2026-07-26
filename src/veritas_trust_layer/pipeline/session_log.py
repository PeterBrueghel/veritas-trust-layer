"""Session-Log der Pipeline (SPEC_SPRINT2 §4 Schritt 6).

JSONL, atomarer Append (eine Zeile pro Lauf, flush + fsync).
Pfad via Env ``VERITAS_SESSION_LOG``, Default ``./session_log.jsonl``.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

from ..models import SessionEntry

DEFAULT_LOG_PATH = "./session_log.jsonl"


def session_log_path() -> Path:
    return Path(os.environ.get("VERITAS_SESSION_LOG", DEFAULT_LOG_PATH))


def new_entry(
    *,
    profile: str,
    draft_model: str,
    critic_model: str,
    question: str,
    marker_counts: dict[str, int],
    verified_ratio: float,
    had_conflict: bool,
    critic_issues: int,
    web_checks: int = 0,
    web_fetches: int = 0,
    sanitizer_hits: int = 0,
) -> SessionEntry:
    """Baut einen SessionEntry mit aktuellem ISO-8601-Zeitstempel."""
    return SessionEntry(
        ts=datetime.now(timezone.utc).isoformat(),
        profile=profile,
        draft_model=draft_model,
        critic_model=critic_model,
        question=question,
        marker_counts=marker_counts,
        verified_ratio=verified_ratio,
        had_conflict=had_conflict,
        critic_issues=critic_issues,
        web_checks=web_checks,
        web_fetches=web_fetches,
        sanitizer_hits=sanitizer_hits,
    )


def append_session(
    entry: SessionEntry, path: str | Path | None = None
) -> Path:
    """Hängt den Eintrag atomar als JSONL-Zeile an. Gibt den Pfad zurück."""
    p = Path(path) if path is not None else session_log_path()
    line = entry.model_dump_json() + "\n"
    with open(p, "a", encoding="utf-8") as fh:
        fh.write(line)
        fh.flush()
        os.fsync(fh.fileno())
    return p

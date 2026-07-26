"""LLMClient-Protokoll (für Sprint 2: Kritiker + LLM-Assistenz)."""

from __future__ import annotations

from typing import Protocol


class LLMClient(Protocol):
    def complete(self, system: str, prompt: str) -> str:
        """Sendet einen Prompt an das LLM und gibt die Antwort zurück."""
        ...

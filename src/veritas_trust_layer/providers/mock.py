"""MockLLMClient für Tests (offline, deterministisch)."""

from __future__ import annotations


class MockLLMClient:
    """Gibt vorkonfigurierte Antwort-Strings zurück.

    ``responses`` wird als Queue abgearbeitet; bei Erschöpfung wird die
    letzte Antwort wiederholt.
    """

    def __init__(self, responses: list[str] | str) -> None:
        if isinstance(responses, str):
            responses = [responses]
        if not responses:
            raise ValueError("mindestens eine Antwort erforderlich")
        self._responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, prompt: str) -> str:
        self.calls.append((system, prompt))
        if len(self._responses) > 1:
            return self._responses.pop(0)
        return self._responses[0]

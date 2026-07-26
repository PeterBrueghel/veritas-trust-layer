"""Beleg-Registry des Veritas Trust Layer (Sprint 1).

In-Memory, deterministisch, keine Netzwerkzugriffe.
"""

from __future__ import annotations

from .models import Source, SourceRank


class EvidenceRegistry:
    def __init__(self) -> None:
        self._sources: dict[str, Source] = {}

    def register(self, source: Source) -> None:
        self._sources[source.source_id] = source

    def get(self, source_id: str) -> Source | None:
        return self._sources.get(source_id)

    def all(self) -> list[Source]:
        return list(self._sources.values())

    def higher_rank_sources(self, rank: SourceRank) -> list[Source]:
        """Quellen mit niedrigerem SourceRank (höherrangig) als ``rank``."""
        return [s for s in self._sources.values() if s.rank.value < rank.value]

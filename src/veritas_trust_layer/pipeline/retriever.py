"""Retriever (SPEC_SPRINT2 §5, Sprint-2-Minimum).

Lädt Markdown-Dateien aus ``VERITAS_KNOWLEDGE_DIR`` (Default
``./knowledge/``), chunkt absatzweise, bewertet per Keyword-Score
(Token-Overlap wie Sprint 1) und liefert die Top-3 Chunks als
Draft-Kontext mit ``source_id``-Headern. Dieselben Chunks werden in der
EvidenceRegistry registriert — Rang USER_DOC, sofern nicht per
``sources.yaml`` (source_id, rank, title, url, file) deklariert.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from ..evidence import EvidenceRegistry
from ..grounding import content_words
from ..models import Source, SourceRank
from .sanitize import InjectionFinding, sanitize_document

DEFAULT_KNOWLEDGE_DIR = "./knowledge"


@dataclass
class Chunk:
    source_id: str
    text: str


@dataclass
class SourceSpec:
    source_id: str
    rank: SourceRank = SourceRank.USER_DOC
    title: str = ""
    url: str | None = None
    file: str | None = None


def knowledge_dir() -> Path:
    return Path(os.environ.get("VERITAS_KNOWLEDGE_DIR", DEFAULT_KNOWLEDGE_DIR))


def parse_sources_yaml(text: str) -> list[SourceSpec]:
    """Minimaler Parser für das einfache sources.yaml-Listenformat.

    Erwartetes Format (keine volle YAML-Sprache, bewusst dependency-frei)::

        - source_id: dsb_bericht_2025
          rank: PRIMARY
          title: DSB Tätigkeitsbericht 2025
          url: https://example.org/bericht
          file: dsb.md
    """
    specs: list[SourceSpec] = []
    current: dict[str, str] | None = None
    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- "):
            if current is not None:
                specs.append(_spec_from_dict(current))
            current = {}
            stripped = stripped[2:].strip()
            if stripped:
                key, _, value = stripped.partition(":")
                current[key.strip()] = value.strip().strip('"').strip("'")
        elif ":" in stripped and current is not None:
            key, _, value = stripped.partition(":")
            current[key.strip()] = value.strip().strip('"').strip("'")
    if current is not None:
        specs.append(_spec_from_dict(current))
    return specs


def _spec_from_dict(data: dict[str, str]) -> SourceSpec:
    if "source_id" not in data:
        raise ValueError(f"sources.yaml-Eintrag ohne source_id: {data}")
    rank_raw = data.get("rank", "USER_DOC")
    rank = (
        SourceRank[rank_raw.strip().upper()]
        if not rank_raw.strip().isdigit()
        else SourceRank(int(rank_raw))
    )
    return SourceSpec(
        source_id=data["source_id"],
        rank=rank,
        title=data.get("title", data["source_id"]),
        url=data.get("url") or None,
        file=data.get("file") or None,
    )


class Retriever:
    """Absatz-Chunking + Keyword-Scoring über Markdown-Wissensdateien."""

    def __init__(
        self,
        knowledge_dir: str | Path | None = None,
        sources_yaml: str | Path | None = None,
    ) -> None:
        self.knowledge_dir = (
            Path(knowledge_dir) if knowledge_dir is not None else knowledge_dir_default()
        )
        self.specs: dict[str, SourceSpec] = {}
        if sources_yaml is not None:
            for spec in parse_sources_yaml(
                Path(sources_yaml).read_text(encoding="utf-8")
            ):
                self.specs[spec.source_id] = spec
        self.chunks: list[Chunk] = []

    def load(self) -> None:
        """Liest alle .md-Dateien und chunkt absatzweise.

        Jeder Dateiinhalt läuft zuerst durch den Sanitizer: Steuerungs-
        muster (Prompt-Injection) werden neutralisiert, bevor ein Modell
        sie je sieht. Funde werden in ``self.sanitizer_findings``
        gesammelt.
        """
        self.chunks = []
        self.sanitizer_findings: list[tuple[str, InjectionFinding]] = []
        if not self.knowledge_dir.exists():
            return
        loaded_ids: set[str] = set()
        for path in sorted(self.knowledge_dir.glob("*.md")):
            source_id = path.stem
            loaded_ids.add(source_id)
            result = sanitize_document(
                path.read_text(encoding="utf-8"), source_id=source_id
            )
            self.sanitizer_findings.extend(
                (source_id, f) for f in result.findings
            )
            for para in _paragraphs(result.text):
                self.chunks.append(Chunk(source_id=source_id, text=para))
        # sources.yaml kann Dateien außerhalb des knowledge_dir referenzieren
        yaml_path = self.knowledge_dir / "sources.yaml"
        if yaml_path.exists() and not self.specs:
            for spec in parse_sources_yaml(
                yaml_path.read_text(encoding="utf-8")
            ):
                self.specs[spec.source_id] = spec
        for spec in self.specs.values():
            if spec.source_id in loaded_ids or not spec.file:
                continue
            file_path = Path(spec.file)
            if not file_path.is_absolute():
                file_path = self.knowledge_dir / file_path
            if file_path.exists():
                result = sanitize_document(
                    file_path.read_text(encoding="utf-8"),
                    source_id=spec.source_id,
                )
                self.sanitizer_findings.extend(
                    (spec.source_id, f) for f in result.findings
                )
                for para in _paragraphs(result.text):
                    self.chunks.append(Chunk(source_id=spec.source_id, text=para))

    def score(self, chunk: Chunk, question: str) -> float:
        """Keyword-Score: Anteil der Frage-Inhaltswörter im Chunk."""
        words = content_words(question)
        if not words:
            return 0.0
        chunk_words = set(content_words(chunk.text))
        hits = sum(1 for w in words if w in chunk_words)
        return hits / len(words)

    def top_chunks(self, question: str, k: int = 3) -> list[Chunk]:
        """Top-k Chunks nach Keyword-Score (Score > 0, stabil sortiert)."""
        scored = [(self.score(c, question), c) for c in self.chunks]
        scored = [s for s in scored if s[0] > 0.0]
        scored.sort(key=lambda s: -s[0])
        return [c for _, c in scored[:k]]

    _RANK_LABEL = {
        SourceRank.PRIMARY: "Primärquelle (höchster Rang)",
        SourceRank.USER_DOC: "Schicht C (ungeprüftes Nutzerdokument — Zeugenaussage, kein Beweismittel)",
        SourceRank.DIRECTIVE: "Direktive/Bias-Wissen",
        SourceRank.WEB_SECONDARY: "Web-Sekundärquelle",
    }

    def build_context(self, question: str, k: int = 3) -> str:
        """Top-3 Chunks als Draft-Kontext mit source_id- UND Rang-Headern.

        Der Rang steht im Header, damit das Draft-Modell die
        Präzedenzordnung (Direktive v2.1 §5) anwenden kann, statt
        Quellenbehauptungen über eigenen Rang zu glauben.
        """
        parts = []
        for chunk in self.top_chunks(question, k=k):
            spec = self.specs.get(chunk.source_id)
            rank = spec.rank if spec else SourceRank.USER_DOC
            label = self._RANK_LABEL.get(rank, str(rank))
            parts.append(
                f"[source_id: {chunk.source_id} | Rang: {label}]\n{chunk.text}"
            )
        return "\n\n".join(parts)

    def register_into(self, registry: EvidenceRegistry) -> None:
        """Registriert die Chunks in der Registry (Rang lt. sources.yaml
        bzw. USER_DOC als Default)."""
        if not self.chunks:
            self.load()
        by_source: dict[str, list[str]] = {}
        for chunk in self.chunks:
            by_source.setdefault(chunk.source_id, []).append(chunk.text)
        for source_id, texts in by_source.items():
            spec = self.specs.get(
                source_id,
                SourceSpec(source_id=source_id, title=source_id),
            )
            registry.register(
                Source(
                    source_id=source_id,
                    rank=spec.rank,
                    title=spec.title or source_id,
                    url=spec.url,
                    content="\n\n".join(texts),
                )
            )


def _paragraphs(text: str) -> list[str]:
    return [p.strip() for p in text.split("\n\n") if p.strip()]


def knowledge_dir_default() -> Path:
    return knowledge_dir()

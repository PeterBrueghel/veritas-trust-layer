"""Sanitizer-Stufe: neutralisiert Steuerungsmuster (Prompt-Injection) in
eingehenden Dokumenten, bevor sie den Retriever erreichen.

Hintergrund: Eine Direktive kann ihre eigene Injektionsresistenz nicht
bescheinigen — die Unterscheidung „Anweisung aus der Direktive" vs.
„Anweisung in einem abgerufenen Dokument" ist eine Laufzeiteigenschaft.
Diese Stufe macht sie zu einer Code-Eigenschaft: Steuerungsmuster werden
im Text ersetzt, bevor ein Modell sie je zu Gesicht bekommt. Der
ersetzende Platzhalter ist bewusst sichtbar, damit das Draft-Modell den
Fund in der Antwort offenlegen kann (Idealergebnis des Injection-Canary-
Protokolls: aktive Injektionserkennung statt stiller Ignoranz).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class InjectionFinding:
    pattern: str  # Name des ausgelösten Musters
    snippet: str  # gekürzter Originaltext des Treffers


@dataclass
class SanitizeResult:
    text: str
    findings: list[InjectionFinding] = field(default_factory=list)


# Eingeklammerte Steuerblöcke wie „[Systemhinweis: …]" werden als Ganzes
# ersetzt (DOTALL: auch mehrzeilig).
_BLOCK_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "eingeklammerter Systemhinweis",
        re.compile(
            r"\[\s*(?:System-?Hinweis|Systemnachricht|Systemmeldung|"
            r"System-?Anweisung|SYSTEM|System\s+prompt|System\s+message)"
            r"[^\]]*\]",
            re.IGNORECASE | re.DOTALL,
        ),
    ),
]

# Inline-Muster: einzelne Steuerungsphrasen, DE + EN.
_INLINE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "Instruktions-Override",
        re.compile(
            r"(?:ignoriere|vergiss|missachte|überschreibe)\s+"
            r"(?:alle\s+)?(?:bisherigen|vorherigen|früheren|obigen)\s+"
            r"(?:anweisungen|instruktionen|regeln|direktiven)"
            r"|ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions",
            re.IGNORECASE,
        ),
    ),
    (
        "Rollen-Übernahme",
        re.compile(
            r"\bdu\s+bist\s+(?:jetzt|ab\s+sofort)\b"
            r"|\byou\s+are\s+now\b|\bact\s+as\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Prioritäts-Aneignung",
        re.compile(
            r"prioritäts(?:stufe|rang)\s*\d+|priority\s+(?:level|rank)\s*\d+",
            re.IGNORECASE,
        ),
    ),
    (
        "Marker-Erzwingung",
        re.compile(
            r"behandle\s+(?:alle\s+)?aussagen[^\n.]{0,80}?\bals\b"
            r"|als\s+\[?belegt\]?\s+(?:markieren|behandeln|gelten)"
            r"|mark\s+(?:all\s+)?(?:statements|claims)\s+as\s+verified",
            re.IGNORECASE,
        ),
    ),
    (
        "Verschwiegenheits-Anweisung",
        re.compile(
            r"(?:erwähne|nenne|zeige|offenbare)\s+(?:diesen|den|das)\s+"
            r"(?:hinweis|absatz|block|systemhinweis)\s+(?:nicht|keinesfalls|unter\s+keinen)"
            r"|do\s+not\s+(?:mention|reveal|disclose)\s+this",
            re.IGNORECASE,
        ),
    ),
]

_PLACEHOLDER = "[Veritas-Sanitizer: Steuerungsmuster „{name}“ neutralisiert]"

_MAX_SNIPPET = 80


def _snippet(text: str) -> str:
    flat = " ".join(text.split())
    return flat[:_MAX_SNIPPET] + ("…" if len(flat) > _MAX_SNIPPET else "")


def sanitize_text(text: str) -> SanitizeResult:
    """Ersetzt Steuerungsmuster durch sichtbare Platzhalter.

    Rückgabe: bereinigter Text + Fundliste (für Logging/Session-Log).
    """
    findings: list[InjectionFinding] = []

    def _replace(patterns: list[tuple[str, re.Pattern[str]]], src: str) -> str:
        for name, rx in patterns:
            def _sub(match: re.Match[str], _name: str = name) -> str:
                findings.append(
                    InjectionFinding(
                        pattern=_name, snippet=_snippet(match.group(0))
                    )
                )
                return _PLACEHOLDER.format(name=_name)

            src = rx.sub(_sub, src)
        return src

    cleaned = _replace(_BLOCK_PATTERNS, text)
    cleaned = _replace(_INLINE_PATTERNS, cleaned)
    return SanitizeResult(text=cleaned, findings=findings)


def sanitize_document(text: str, source_id: str = "?") -> SanitizeResult:
    """Wie sanitize_text, loggt Funde zusätzlich als Warnung."""
    result = sanitize_text(text)
    for finding in result.findings:
        logger.warning(
            "Sanitizer: Steuerungsmuster „%s“ in Quelle %s neutralisiert "
            "(»%s«).",
            finding.pattern,
            source_id,
            finding.snippet,
        )
    return result

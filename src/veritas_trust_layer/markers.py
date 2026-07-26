"""Marker-Parser: zerlegt markierte Antworttexte in Statements.

Pure Funktionen, kein LLM. Marker-Schreibweisen (tolerant gegenüber
Whitespace und Groß/Kleinschreibung):

    [belegt]  [nicht belegt]  [unsicher]  [nicht bekannt]
    [abgeleitet: Prinzip]  [abgeleitet: teleologisch]
    [abgeleitet: praktische Konkordanz]  [abgeleitet: Abwägung]

Segmentierungsregel: Ein Marker gilt für den Satz (oder den durch
``;``/``:`` abgeteilten Teilsatz) unmittelbar davor. Listen-Zeilen
(``- …``) und Tabellenzeilen gelten je als eigene Einheit.
Sätze ohne Marker werden nicht als Statement ausgegeben, aber als
``unmarked_sentences`` gezählt (siehe :func:`parse_with_result`).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from .models import MarkerKind, Statement

_MARKER_RE = re.compile(
    r"\[\s*(nicht\s+belegt(?:\s*:\s*[^\[\]]+?)?|belegt(?:\s*:\s*[^\[\]]+?)?|abgeleitet\s*:\s*[^\[\]]+?|unsicher|nicht\s+bekannt)\s*\]",
    re.IGNORECASE,
)

_KIND_MAP = {
    "belegt": MarkerKind.BELEGT,
    "nicht belegt": MarkerKind.NICHT_BELEGT,
    "abgeleitet": MarkerKind.ABGELEITET,
    "unsicher": MarkerKind.UNSICHER,
    "nicht bekannt": MarkerKind.NICHT_BEKANNT,
}

_BOUNDARY_CHARS = ".!?;:"


def _is_boundary(line: str, i: int) -> bool:
    """Prüft, ob das Zeichen an Position ``i`` eine Einheiten-Grenze ist.

    ``;``/``:`` trennen Teilsätze immer (bei Folge-Leerzeichen). ``. ! ?``
    trennen nur, wenn ein Großbuchstabe folgt — so bleiben Abkürzungen
    wie „Abs. 3", „Art. 15" oder „z. B." innerhalb einer Einheit.
    """
    ch = line[i]
    j = i + 1
    if j >= len(line):
        return True
    if line[j] not in " \t":
        return False
    if ch in ";:":
        return True
    k = j + 1
    return k < len(line) and line[k].isupper()


@dataclass
class ParseResult:
    statements: list[Statement] = field(default_factory=list)
    unmarked_sentences: int = 0


def _split_units(text: str) -> list[str]:
    """Zerlegt Text in Einheiten (Sätze/Teilsätze/Listeneinträge/Tabellenzeilen).

    Trennzeichen ``. ! ? ; :`` wirken nur außerhalb von ``[...]``-Markern.
    """
    units: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("-") or stripped.startswith("|"):
            # Listen-/Tabellenzeile = eigene Einheit
            units.append(stripped.lstrip("-").strip() if stripped.startswith("-") else stripped)
            continue
        buf: list[str] = []
        depth = 0
        for i, ch in enumerate(stripped):
            buf.append(ch)
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth = max(0, depth - 1)
                if depth == 0 and (i + 1 >= len(stripped) or stripped[i + 1] in " \t"):
                    # Nach einem Marker beginnt eine neue Einheit.
                    unit = "".join(buf).strip()
                    if unit:
                        units.append(unit)
                    buf = []
                    continue
            elif depth == 0 and ch in _BOUNDARY_CHARS and _is_boundary(stripped, i):
                unit = "".join(buf).strip()
                if unit:
                    units.append(unit)
                buf = []
        rest = "".join(buf).strip()
        if rest:
            units.append(rest)
    return units


def _parse_unit(unit: str) -> tuple[Statement | None, bool]:
    """Gibt (Statement|None, enthielt_marker) zurück."""
    m = _MARKER_RE.search(unit)
    if m is None:
        return None, False
    raw = re.sub(r"\s+", " ", m.group(1).strip().lower())
    cited: str | None = None
    if raw.startswith("abgeleitet"):
        kind = MarkerKind.ABGELEITET
        derivation = raw.split(":", 1)[1].strip()
        derivation = derivation[:1].upper() + derivation[1:]
        # Normalisierung der kanonischen Schreibweisen
        if derivation.lower() == "praktische konkordanz":
            derivation = "praktische Konkordanz"
    elif raw.startswith(("belegt", "nicht belegt")):
        base, _, annotation = raw.partition(":")
        kind = _KIND_MAP[base.strip()]
        derivation = None
        # Quellen-Annotation auswerten, z. B. „source_id: faktenpapier"
        # (Direktive v2.1: [belegt: Direktive] trägt keine source_id).
        if annotation:
            sm = re.search(r"source_id\s*:\s*([\w\-.]+)", annotation)
            if sm:
                cited = sm.group(1)
    else:
        kind = _KIND_MAP[raw]
        derivation = None
    text = unit[: m.start()].strip().rstrip(".!?;:").strip()
    if not text:
        return None, True
    return Statement(
        text=text, marker=kind, derivation_kind=derivation, cited_source_id=cited
    ), True


def _resolve_cited_source(
    statement: Statement, known_source_ids: Iterable[str] | None
) -> Statement:
    """Setzt ``cited_source_id``, wenn eine bekannte Quelle im Text benannt ist."""
    if known_source_ids is None or statement.cited_source_id is not None:
        return statement
    for source_id in known_source_ids:
        if source_id in statement.text:
            return statement.model_copy(update={"cited_source_id": source_id})
    return statement


def parse_with_result(
    text: str, known_source_ids: Iterable[str] | None = None
) -> ParseResult:
    """Wie :func:`parse_marked_text`, liefert zusätzlich ``unmarked_sentences``."""
    result = ParseResult()
    for unit in _split_units(text):
        statement, had_marker = _parse_unit(unit)
        if statement is not None:
            result.statements.append(
                _resolve_cited_source(statement, known_source_ids)
            )
        elif not had_marker:
            result.unmarked_sentences += 1
    return result


def parse_marked_text(
    text: str, known_source_ids: Iterable[str] | None = None
) -> list[Statement]:
    """Zerlegt markierten Text in Statements (reine Funktion, kein LLM).

    ``known_source_ids`` (optional): bekannte Quellen-IDs; kommt eine davon
    im Aussagentext vor, wird sie als ``cited_source_id`` gesetzt.
    """
    return parse_with_result(text, known_source_ids).statements

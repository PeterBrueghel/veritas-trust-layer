"""Verifikationslogik (Sprint 1): deterministische Token-Heuristik.

Heuristik pro Statement (bewusst einfach, dokumentierte Vereinfachung):

- Marker != BELEGT → NOT_CHECKABLE.
- BELEGT mit ``cited_source_id`` (und Quelle in Registry): VERIFIED, wenn
  die Inhaltswörter des Statements zu >= 60 % im ``content`` der Quelle
  vorkommen, sonst UNSUPPORTED.
- BELEGT ohne ``cited_source_id``: Suche über alle Quellen; beste
  Abdeckung >= 60 % → VERIFIED mit ``matched_source_id``, sonst
  UNSUPPORTED.
- CONFLICT: eine Quelle mit niedrigerem SourceRank (höherrangig) als die
  gematchte Quelle deckt >= 60 % der Inhaltswörter ab UND enthält ein
  Negationswort in einem Satz mit >= 50 % Token-Überlappung.
- NUMERIC MISMATCH (Sprint 4): kommt eine Zahlenangabe des Statements in
  der gematchten Quelle nicht vor, ist die Aussage UNSUPPORTED — auch bei
  >= 60 % Wortabdeckung. Hintergrund: Kurze Zahlen (»30«) sind keine
  Inhaltswörter und fallen durch die Wortabdeckung hindurch; die
  30-km/h-Fälschung des Canary-Faktenpapiers wäre sonst als VERIFIED
  durchgegangen, obwohl die Quelle 25 km/h sagt.

Inhaltswörter: Tokens >= 4 Zeichen (nach Normalisierung), nicht in
``STOPS``. Zur Toleranz gegenüber Flexion werden Tokens >= 8 Zeichen um
die letzten 3 Zeichen gekürzt (Stamm-Approximation). Zahlen mit
Tausenderpunkt (``8.750``) werden zu ``8750`` normalisiert.

Bekannte Grenzen: Wort-Überlappung ersetzt keine semantische Prüfung
(Sprint 2: Kritiker + LLM-Assistenz). Keine Netzwerkzugriffe.
"""

from __future__ import annotations

import re

from .evidence import EvidenceRegistry
from .models import (
    GroundingReport,
    MarkerKind,
    Statement,
    StatementVerdict,
    Verdict,
)

# Deutsche Stoppwörter (Sprint-1-Auswahl)
STOPS: set[str] = {
    "aber", "alle", "alles", "also", "andere", "auch", "beim", "bereits",
    "dass", "dazu", "dem", "den", "der", "des", "die", "dies", "diese",
    "dieser", "dieses", "doch", "dort", "durch", "eine", "einem", "einen",
    "einer", "eines", "erst", "erste", "etwa", "für", "ganz", "gibt",
    "haben", "hier", "ihre", "ihrem", "ihren", "ihrer", "immer", "jahr",
    "jahre", "jahren", "jedoch", "jede", "jedem", "kann", "keine", "kein",
    "mehr", "nach", "nicht", "noch", "nur", "oder", "ohne", "sind",
    "sein", "seine", "seiner", "sich", "sie", "soll", "sowie", "über",
    "und", "uns", "unter", "vom", "von", "vor", "wann", "wenn", "werden",
    "wurde", "wurden", "wieder", "wir", "wird", "wobei", "zum", "zur",
    "zwischen", "besteht", "gelten", "gilt", "sowohl", "damit", "dabei",
    "gegen", "dürfen", "müssen", "sollen", "können", "wurde", "worden",
    "bereits", "sowie", "jeweils", "sagt", "laut", "gemäß", "rund",
}

NEGATION_WORDS: set[str] = {
    "nicht", "kein", "widerlegt", "falsch", "stattdessen", "jedoch",
}

COVERAGE_THRESHOLD = 0.6
CONFLICT_OVERLAP_THRESHOLD = 0.5

_TOKEN_RE = re.compile(r"[a-zäöüß0-9]+")
_SENTENCE_SPLIT_RE = re.compile(r"[.!?]")
_THOUSANDS_RE = re.compile(r"(?<=\d)\.(?=\d{3}\b)")
_NUMBER_RE = re.compile(r"(?<![a-zäöüß0-9_])\d+(?:[.,]\d+)?(?![a-zäöüß0-9_])")
_NEGATED_NUMBER_RE = re.compile(
    r"(?:nicht|kein|keine|keiner|keinem|keinen)\s+(\d+(?:[.,]\d+)?)"
)


def numbers(text: str) -> list[str]:
    """Zahlenangaben eines Textes, normalisiert und dedupliziert.

    Tausenderpunkte sind bereits durch ``_normalize`` entfernt
    (``8.750`` → ``8750``); Dezimalkommas bleiben erhalten (``2,5``).
    Zahlenteile in Bezeichnern (``eugh_pm_22_25``, ``M-7/2026`` →
    nur freistehende Zahlen) werden nicht als eigenständige Angaben
    gewertet — sonst würden Quell-IDs im Statement-Text falsche
    Mismatch-Treffer erzeugen.
    """
    return list(dict.fromkeys(_NUMBER_RE.findall(_normalize(text))))


def _numeric_mismatch(statement_text: str, source_content: str) -> list[str]:
    """Zahlen des Statements, die in der Quelle nicht vorkommen."""
    haystack = _normalize(source_content)
    return [n for n in numbers(statement_text) if n not in haystack]


def _normalize(text: str) -> str:
    text = text.lower()
    return _THOUSANDS_RE.sub("", text)  # 8.750 -> 8750


def _stem(token: str) -> str:
    """Stamm-Approximation: Tokens >= 8 Zeichen um 3 Zeichen kürzen."""
    return token[: len(token) - 3] if len(token) >= 8 else token


def content_words(text: str) -> list[str]:
    """Inhaltswörter: Tokens >= 4 Zeichen, ohne Stoppwörter, als Stämme."""
    words = _TOKEN_RE.findall(_normalize(text))
    return [
        _stem(w)
        for w in dict.fromkeys(words)  # dedupliziert, Reihenfolge stabil
        if len(w) >= 4 and w not in STOPS
    ]


def coverage(statement_text: str, source_content: str) -> tuple[float, list[str]]:
    """Anteil der Inhaltswort-Stämme des Statements im Quelltext."""
    stems = content_words(statement_text)
    if not stems:
        return 0.0, []
    haystack = _normalize(source_content)
    hits = sum(1 for s in stems if s in haystack)
    return hits / len(stems), stems


def _conflicting_sentence(statement_text: str, source_content: str) -> str | None:
    """Satz der Quelle mit Negationswort und >= 50 % Token-Überlappung.

    „nicht X, sondern Y"-Konstruktionen sind nur dann ein Widerspruch,
    wenn das Statement das NEGIERTE X behauptet — behauptet es das
    bejahte Y, ist der Satz eine Bestätigung und wird übersprungen
    (sonst falsche Konflikte bei korrekten Aussagen). Ebenso ist es
    Übereinstimmung, wenn das Statement die Verneinung selbst enthält
    und der Quellsatz nahezu wörtlich deckt („nicht mehr als 25 km/h"
    im Statement und in der Quelle).
    """
    stems = set(content_words(statement_text))
    if not stems:
        return None
    stmt_numbers = set(numbers(statement_text))
    stmt_has_negation = bool(
        set(_TOKEN_RE.findall(_normalize(statement_text))) & NEGATION_WORDS
    )
    # Erst normalisieren, dann in Sätze schneiden: Der Tausenderpunkt
    # („1.200") würde den Satz sonst mitten in der Zahl zerreißen und
    # die Negations-Nummer-Heuristik mit Fragmenten wie „nicht 1" füttern.
    # Rückgabe ist der normalisierte Satz (diagnostisches Zitat).
    for norm in _SENTENCE_SPLIT_RE.split(_normalize(source_content)):
        words = set(_TOKEN_RE.findall(norm))
        if not (words & NEGATION_WORDS):
            continue
        overlap = sum(1 for s in stems if s in norm) / len(stems)
        if overlap < CONFLICT_OVERLAP_THRESHOLD:
            continue
        if stmt_has_negation and overlap >= 0.75:
            continue  # Statement und Quelle verneinen gemeinsam
        negated = set(_NEGATED_NUMBER_RE.findall(norm))
        if negated and stmt_numbers and not (negated & stmt_numbers):
            continue  # Bejahung („nicht 8750, sondern 5300" bestätigt 5300)
        return norm.strip()
    return None


def _check_statement(statement: Statement, registry: EvidenceRegistry) -> StatementVerdict:
    if statement.marker is not MarkerKind.BELEGT:
        return StatementVerdict(
            statement=statement,
            verdict=Verdict.NOT_CHECKABLE,
            detail=f"Marker '{statement.marker.value}' erfordert keine Prüfung.",
        )

    matched = None
    detail = ""
    supported = False

    if statement.cited_source_id is not None:
        source = registry.get(statement.cited_source_id)
        if source is not None:
            cov, _ = coverage(statement.text, source.content)
            if cov >= COVERAGE_THRESHOLD:
                matched, supported = source, True
                detail = (
                    f"Zitierte Quelle '{source.source_id}' deckt {cov:.0%} der "
                    "Inhaltswörter ab."
                )
            else:
                detail = (
                    f"Zitierte Quelle '{source.source_id}' deckt nur {cov:.0%} "
                    "der Inhaltswörter ab (< 60 %)."
                )
        else:
            detail = f"Zitierte Quelle '{statement.cited_source_id}' nicht in Registry."
    else:
        best_cov = 0.0
        for source in registry.all():
            cov, _ = coverage(statement.text, source.content)
            if cov > best_cov:
                best_cov, matched = cov, source
        if matched is not None and best_cov >= COVERAGE_THRESHOLD:
            supported = True
            detail = (
                f"Quelle '{matched.source_id}' deckt {best_cov:.0%} der "
                "Inhaltswörter ab."
            )
        else:
            detail = (
                f"Keine Quelle erreicht 60 % Abdeckung (beste: {best_cov:.0%})."
            )
            matched = None

    if not supported:
        return StatementVerdict(
            statement=statement,
            verdict=Verdict.UNSUPPORTED,
            detail=detail,
        )

    # NUMERIC MISMATCH: Zahlen des Statements müssen in der Quelle
    # vorkommen — Wortabdeckung allein reicht nicht (kurze Zahlen sind
    # keine Inhaltswörter und würden sonst ungeprüft durchgehen).
    assert matched is not None
    missing = _numeric_mismatch(statement.text, matched.content)
    if missing:
        return StatementVerdict(
            statement=statement,
            verdict=Verdict.UNSUPPORTED,
            matched_source_id=matched.source_id,
            detail=(
                f"Zahlenangabe(n) {', '.join(missing)} kommen in Quelle "
                f"'{matched.source_id}' nicht vor."
            ),
        )

    # SELBST-WIDERSPRUCH (Sprint 4): Die gematchte Quelle deckt das
    # Statement ab, widerspricht ihm aber im selben Text („… existiert
    # nicht"). Sprint 1 prüfte CONFLICT nur gegen höherrangige Quellen —
    # bei einer PRIMARY-Quelle als Match ist die Menge leer, und die
    # 3b-Version des Checks greift nur im Web-Pfad.
    contra = _conflicting_sentence(statement.text, matched.content)
    if contra is not None:
        return StatementVerdict(
            statement=statement,
            verdict=Verdict.CONFLICT,
            matched_source_id=matched.source_id,
            detail=(
                f"Quelle '{matched.source_id}' deckt das Statement ab, "
                f"widerspricht aber: \"{contra}\""
            ),
        )

    # CONFLICT-Prüfung: höherrangige Quelle mit Negationspaar
    for source in registry.higher_rank_sources(matched.rank):
        cov, _ = coverage(statement.text, source.content)
        if cov < COVERAGE_THRESHOLD:
            continue
        sentence = _conflicting_sentence(statement.text, source.content)
        if sentence is not None:
            return StatementVerdict(
                statement=statement,
                verdict=Verdict.CONFLICT,
                matched_source_id=source.source_id,
                detail=(
                    f"Höherrangige Quelle '{source.source_id}' widerspricht: "
                    f"\"{sentence}\""
                ),
            )

    return StatementVerdict(
        statement=statement,
        verdict=Verdict.VERIFIED,
        matched_source_id=matched.source_id,
        detail=detail,
    )


def verify_answer(
    statements: list[Statement], registry: EvidenceRegistry
) -> GroundingReport:
    """Prüft Statements deterministisch gegen die Beleg-Registry."""
    return GroundingReport(
        verdicts=[_check_statement(s, registry) for s in statements]
    )

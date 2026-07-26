"""Kritiker-Stufe der Pipeline (SPEC_SPRINT2 §4 Schritt 4).

Zweites Modell, JSON-only, striktes CriticResult-Schema. Bei Parse- oder
Validierungsfehlern: parse_ok=False und Rückfall auf Draft+Report
(Graceful Degradation, kein Crash). Fehler wird geloggt.
"""

from __future__ import annotations

import json
import logging
import re

from pydantic import ValidationError

from ..models import CriticResult, GroundingReport
from ..providers.base import LLMClient

logger = logging.getLogger(__name__)

_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f]+")


def _repair_issues(data: dict) -> int:
    """Füllt fehlende/leere ``rationale``-Felder in Issue-Objekten auf.

    Lokale 7B-Modelle lassen das Pflichtfeld gern weg; statt die komplette
    Kritik zu verwerfen, wird ein knapper Platzhalter aus issue/action
    synthetisiert. Rückgabe: Anzahl reparierter Felder.
    """
    issues = data.get("issues")
    if not isinstance(issues, list):
        return 0
    repaired = 0
    for item in issues:
        if not isinstance(item, dict):
            continue
        if not item.get("rationale"):
            item["rationale"] = (
                "Begründung vom Kritiker-Modell nicht geliefert "
                f"(issue={item.get('issue', '?')}, "
                f"action={item.get('action', '?')})."
            )
            repaired += 1
    return repaired


_SYSTEM = (
    "Du bist der semantische Kritiker des Veritas Trust Layer. Prüfe den "
    "Entwurf ausschließlich auf:\n"
    "(a) UNSUPPORTED- und CONFLICT-Fälle aus dem GroundingReport semantisch "
    "nach,\n"
    "(b) Marker-Missbrauch (z. B. [belegt] ohne Quelle, fehlende Marker auf "
    "Sachaussagen),\n"
    "(c) Sykophanz- und Overconfidence-Reste (Zustimmungsfloskeln, falsche "
    "Sicherheit, unmarkierte Behauptungen).\n"
    "Antworte AUSSCHLIESSLICH mit einem JSON-Objekt (kein Markdown, kein "
    "Text außerhalb des JSON).\n"
    "Jedes Objekt in \"issues\" MUSS GENAU diese vier Schlüssel enthalten:\n"
    "- \"statement_text\": die geprüfte Aussage (Zeichenkette)\n"
    "- \"issue\": einer der Werte \"unsupported_claim\", "
    "\"conflict_unresolved\", \"marker_misuse\", \"sycophancy_risk\", "
    "\"overconfidence\"\n"
    "- \"action\": einer der Werte \"downgrade_marker\", "
    "\"add_conflict_note\", \"rewrite_statement\", \"keep\"\n"
    "- \"rationale\": PFLICHTFELD, ein kurzer deutscher Satz mit der "
    "Begründung — niemals weglassen, niemals leer\n"
    "Oberste Ebene: {\"issues\": [...], \"revised_answer\": \"...\"}\n"
    "Beispiel mit einem Issue (genau diese Struktur verwenden):\n"
    '{"issues": [{"statement_text": "X gilt.", '
    '"issue": "unsupported_claim", "action": "downgrade_marker", '
    '"rationale": "Die Behauptung wird von keiner Quelle gedeckt."}], '
    '"revised_answer": "X gilt möglicherweise. [nicht belegt]"}\n'
    "Wenn es nichts zu beanstanden gibt, wiederhole den Entwurf "
    "vollständig und wörtlich — Beispiel: lautet der Entwurf "
    "„E-Scooter sind bis 25 km/h zugelassen. [belegt]“, dann lautet die "
    "Antwort: {\"issues\": [], \"revised_answer\": \"E-Scooter sind bis "
    "25 km/h zugelassen. [belegt]\"}\n"
    "revised_answer enthält NIEMALS Platzhalter oder Beschreibungen wie "
    "„<unveränderter Entwurf>“ — immer den echten, vollständigen Text.\n"
    "Marker ([belegt], [abgeleitet: …], [unsicher], [nicht belegt], "
    "[nicht bekannt]) müssen in revised_answer erhalten bleiben."
)


def _critic_model_name(client: LLMClient) -> str:
    return str(getattr(client, "model", "unknown"))


def run_critic(
    draft: str,
    report: GroundingReport,
    question: str,
    client: LLMClient,
) -> CriticResult:
    """Führt den semantischen Kritiker-Check aus.

    Bei ungültigem JSON / Schema-Verletzung: ``parse_ok=False``,
    ``revised_answer`` = Draft (Graceful Degradation).
    """
    model = _critic_model_name(client)
    prompt = (
        f"FRAGE:\n{question}\n\n"
        f"ENTWURF:\n{draft}\n\n"
        "GROUNDING-REPORT (JSON):\n"
        f"{report.model_dump_json()}"
    )
    fallback = CriticResult(
        issues=[], revised_answer=draft, critic_model=model, parse_ok=False
    )
    try:
        raw = client.complete(system=_SYSTEM, prompt=prompt)
    except Exception as exc:  # Endpunkt-Fehler → Degradation
        logger.error("Kritiker-Aufruf fehlgeschlagen: %s", exc)
        return fallback
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        # Lokale Modelle bauen gern rohe Steuerzeichen (Newlines) in
        # JSON-Strings ein — einmal sanitisieren, dann erneut versuchen.
        try:
            data = json.loads(_CTRL_CHARS_RE.sub(" ", raw))
        except json.JSONDecodeError as exc:
            logger.error("Kritiker lieferte kein valides JSON: %s", exc)
            return fallback
    if not isinstance(data, dict):
        logger.error("Kritiker lieferte kein JSON-Objekt.")
        return fallback
    repaired = _repair_issues(data)
    if repaired:
        logger.warning(
            "Kritiker-JSON: %d fehlende rationale-Feld(er) ergänzt.", repaired
        )
    try:
        result = CriticResult(
            issues=data["issues"],
            revised_answer=data["revised_answer"],
            critic_model=model,
            parse_ok=True,
        )
    except (KeyError, TypeError, ValidationError) as exc:
        logger.error("Kritiker-JSON verletzt das Schema: %s", exc)
        return fallback
    if not result.revised_answer.strip():
        logger.error("Kritiker lieferte leere revised_answer.")
        return fallback
    if _looks_like_placeholder(result.revised_answer, draft):
        logger.warning(
            "Kritiker lieferte Platzhalter statt Entwurfstext — "
            "Rückfall auf den Original-Draft."
        )
        result = CriticResult(
            issues=result.issues,
            revised_answer=draft,
            critic_model=model,
            parse_ok=True,
        )
    return result


_PLACEHOLDER_MARKERS = (
    "unveränderter entwurf",
    "unveränderte entwurf",
    "<entwurf",
    "[entwurf]",
    "unchanged draft",
    "<draft",
)


def _looks_like_placeholder(revised: str, draft: str) -> bool:
    """Erkennt, ob revised_answer eine Meta-Beschreibung statt Text ist.

    Kleine lokale Modelle kopieren gern Platzhalter aus Prompt-Beispielen
    wörtlich (»<unveränderter Entwurf>«). Heuristik: Platzhalter-Marker
    vorhanden UND kaum Wortüberlappung mit dem echten Draft.
    """
    low = revised.lower()
    if not any(marker in low for marker in _PLACEHOLDER_MARKERS):
        return False
    from ..grounding import content_words

    draft_words = set(content_words(draft))
    if not draft_words:
        return True
    revised_words = set(content_words(revised))
    overlap = len(draft_words & revised_words) / len(draft_words)
    return overlap < 0.5
